"""B1 foundations use synthetic data only; no production source activation."""
from copy import deepcopy
import json
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
import uuid

from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer

from bridge.config import BridgeError, Config
from selfservice.connections import ConnectionConflict, collision, paused_connections, validate_document
from selfservice.identity import source_item_uuid
from selfservice.sources import (MAX_ID, MAX_SOURCES, SourceSelection, observed_overlap,
                                 preview_sources, select_entries, selection_for, tracked_membership)
from selfservice.sync import item_uuid, sync_profile
from selfservice.vault import STORAGE_VERSION, Vault
from selfservice.worker import run_cycle
from test_connections import state
from test_service import entry, profile


def row(identifier, lists, owner=1):
    return {**entry(identifier, owner=owner), 'shopping_lists': [{'id': value} for value in lists]}


def expanded(*, anchor=True, selection=None):
    result = {**state(), 'schema': 2, 'source_selection':
              (selection or SourceSelection((7, 8), True)).document()}
    if not anchor:
        result.pop('list_id')
    return result


class SelectionTests(unittest.TestCase):
    def test_source_combinations_and_one_logical_entry_per_id(self):
        rows = [row(1, [7]), row(2, [8]), row(3, []), row(4, [7, 8]), row(5, [9])]
        cases = [((7,), False, ['1', '4']), ((7, 8), False, ['1', '2', '4']),
                 ((), True, ['3']), ((7,), True, ['1', '3', '4']),
                 ((8, 7, 7), True, ['1', '2', '3', '4'])]
        for ids, unassigned, expected in cases:
            with self.subTest(ids=ids, unassigned=unassigned):
                selected = select_entries(rows, SourceSelection(ids, unassigned), user_id=1, mode='shared')
                self.assertEqual(list(selected), expected)

    def test_selection_is_immutable_normalized_and_round_trips(self):
        ids = [8, 7, 8]
        selection = SourceSelection(ids, True)
        ids.append(9)
        self.assertEqual(selection.list_ids, (7, 8))
        self.assertEqual(selection, SourceSelection.parse(selection.document()))
        self.assertEqual(selection.document(), {'list_ids': [7, 8], 'include_unassigned': True})
        self.assertEqual(SourceSelection.parse({'list_ids': [8, 7, 7], 'include_unassigned': False}),
                         SourceSelection((7, 8)))
        with self.assertRaises(AttributeError):
            selection.include_unassigned = False

    def test_no_sources_and_ambiguous_configuration_are_rejected(self):
        malformed = [None, [], {}, {'list_ids': [7]}, {'include_unassigned': True},
                     {'list_ids': [7], 'include_unassigned': False, 'all': True}]
        malformed += [{'list_ids': ids, 'include_unassigned': flag} for ids, flag in
                      [([], False), ([0], True), ([-1], False), ([True], False),
                       (['7'], False), ([7.0], False), ([None], True), ([MAX_ID + 1], False),
                       ('7', False), ({'id': 7}, True), ([7], 'false'), ([7], 0),
                       ([7] * (MAX_SOURCES + 1), False)]]
        for value in malformed:
            with self.subTest(value=value), self.assertRaises(ValueError):
                SourceSelection.parse(value)
        for ids in (None, '7', {7}, {'id': 7}):
            with self.assertRaises(ValueError):
                SourceSelection(ids, True)

    def test_own_shared_scope_is_independent_of_source_selection(self):
        rows = [row(1, [7], 1), row(2, [7], 2), row(3, [], 1), row(4, [], 2)]
        for selection in (SourceSelection((7,)), SourceSelection((), True), SourceSelection((7,), True)):
            shared = select_entries(rows, selection, user_id=1, mode='shared')
            own = select_entries(rows, selection, user_id=1, mode='own')
            self.assertEqual(set(own), set(shared) & {'1', '3'})
        for mode in ('all', None, ''):
            with self.assertRaises(ValueError):
                select_entries(rows, SourceSelection((7,)), user_id=1, mode=mode)
        with self.assertRaises(ValueError):
            select_entries(rows, SourceSelection((7,)), user_id=True, mode='own')

    def test_real_nested_mappings_and_numeric_mappings_ignore_names(self):
        rows = [row(1, [7]), {**row(2, []), 'shopping_lists': [7, 8]},
                {**row(3, [9]), 'shopping_lists': [{'id': 9, 'name': 'Selected list 7'}]}]
        self.assertEqual(list(select_entries(rows, SourceSelection((7,)), user_id=1, mode='shared')), ['1', '2'])

    def test_invalid_mapping_fails_closed_even_for_an_excluded_row(self):
        for lists in (None, {}, '', [0], [-1], [True], ['7'], [{'name': '7'}],
                      [{'id': None}], [{'id': '7'}], [7, {'id': 7}], [7] * 2001):
            with self.subTest(lists=str(lists)[:80]), self.assertRaises(BridgeError):
                select_entries([{**row(1, []), 'shopping_lists': lists}], SourceSelection((8,)),
                               user_id=1, mode='own')

    def test_invalid_creator_and_entry_identity_abort_the_snapshot(self):
        for field, values in [('created_by', [None, 1, {}, {'id': True}, {'id': '1'}, {'id': 0}, {'id': -1}]),
                              ('id', [None, True, '1', 0, -1, 1.5, MAX_ID + 1])]:
            for value in values:
                with self.subTest(field=field, value=value), self.assertRaises(BridgeError):
                    select_entries([row(1, [7]), {**row(2, [9]), field: value}],
                                   SourceSelection((7,)), user_id=1, mode='shared')

    def test_malformed_incomplete_duplicate_and_capped_snapshots_are_not_empty_sources(self):
        for rows in (None, {}, {'results': []}, [None], [row(1, [7]), row(1, [8])],
                     [row(i + 1, [7]) for i in range(1000)]):
            with self.subTest(rows=type(rows).__name__), self.assertRaises(BridgeError):
                select_entries(rows, SourceSelection((7,)), user_id=1, mode='shared')
        self.assertEqual(select_entries([], SourceSelection((7,)), user_id=1, mode='shared'), {})

    def test_selected_movement_and_scope_exit_never_authorize_deletion(self):
        selection = SourceSelection((7, 8), True)
        baseline = {'1': {'t': {'name': 'Milk', 'spec': '2 l', 'checked': False},
                          'b': {'name': 'Milk', 'spec': '2 l', 'status': 'purchase'},
                          'missing': 2, 'missing_since': 1000, 'notice': 'Keep conflict'}}
        before = deepcopy(baseline)
        for memberships in ([], [7], [8], [7, 8], [8]):
            rows = [row(1, memberships)]
            self.assertEqual(tracked_membership(rows, selection, baseline, user_id=1, mode='own'), {'1': 'selected'})
            self.assertEqual(select_entries(rows, selection, user_id=1, mode='own')['1'], baseline['1']['t'])
        self.assertEqual(tracked_membership([row(1, [9])], selection, baseline, user_id=1, mode='own'),
                         {'1': 'outside_sources'})
        self.assertEqual(tracked_membership([row(1, [7], 2)], selection, baseline, user_id=1, mode='own'),
                         {'1': 'owner_out_of_scope'})
        # API absence cannot distinguish deleted entries from hidden history or lost access.
        self.assertEqual(tracked_membership([], selection, baseline, user_id=1, mode='own'), {'1': 'unobserved'})
        self.assertEqual(baseline, before)
        with self.assertRaises(BridgeError):
            tracked_membership(None, selection, baseline, user_id=1, mode='own')


class IdentityTests(unittest.TestCase):
    def test_deployed_legacy_uuid_is_exactly_preserved(self):
        expected = '1fc242aa-66c4-5554-b954-f9da02db53a2'
        self.assertEqual(item_uuid(profile(), '1'), expected)
        self.assertEqual(source_item_uuid(profile(), '1'), expected)
        doc = {**expanded(), 'connection_id': str(uuid.uuid4())}
        for selection in (SourceSelection((7,)), SourceSelection((8,), True), SourceSelection((), True)):
            doc['source_selection'] = selection.document()
            self.assertEqual(source_item_uuid(doc, 1), expected)

    def test_unassigned_only_uses_persisted_connection_namespace_without_fake_list(self):
        doc = {**expanded(anchor=False, selection=SourceSelection((), True)),
               'connection_id': '12345678-1234-4234-8234-123456789012', 'revision': 0}
        validate_document(doc, schema=2)
        expected = str(uuid.uuid5(uuid.NAMESPACE_URL,
            'tandoor-bring:connection-v1:12345678-1234-4234-8234-123456789012:1'))
        for memberships in ([], [7], [8], [7, 8]):
            doc['source_selection'] = SourceSelection((7, 8), True).document()
            selected = select_entries([row(1, memberships)], selection_for(doc), user_id=1, mode='own')
            self.assertEqual(list(selected), ['1'])
            self.assertEqual(source_item_uuid(doc, '1'), expected)
        doc['source_selection'] = SourceSelection((9,)).document()
        self.assertEqual(source_item_uuid(doc, '1'), expected)
        other = {**doc, 'connection_id': str(uuid.uuid4())}
        self.assertNotEqual(source_item_uuid(other, '1'), expected)

    def test_identity_survives_new_process_and_rejects_ambiguous_ids(self):
        doc = {**expanded(anchor=False), 'connection_id': str(uuid.uuid4())}
        script = ('import json,sys; from selfservice.identity import source_item_uuid; '
                  'print(source_item_uuid(json.loads(sys.stdin.read()), 1))')
        actual = subprocess.check_output([sys.executable, '-c', script], input=json.dumps(doc), text=True, timeout=10).strip()
        self.assertEqual(actual, source_item_uuid(doc, 1))
        for key in (True, 0, -1, '01', '-1', '１', '1.0', '', 1.5, MAX_ID + 1):
            with self.subTest(key=key), self.assertRaises(ValueError):
                source_item_uuid(doc, key)


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.vault = Vault(self.temp.name)
        self.addCleanup(self.vault.close)

    def test_encrypted_schema_two_restart_preserves_selection_credentials_links_and_identity(self):
        for anchor in (True, False):
            with self.subTest(anchor=anchor):
                doc = self.vault.create_connection(1, {**expanded(anchor=anchor), 'tandoor_url':'https://case-'+uuid.uuid4().hex+'.invalid'})
                expected = source_item_uuid(doc, '1')
                key = self.vault.key_bytes
                doc['last_success'] = 5678
                self.vault.save_connection(1, doc['connection_id'], doc)
                self.vault.close()
                self.vault = Vault(self.temp.name)
                actual = self.vault.get_connection(1, doc['connection_id'])
                self.assertEqual(actual, doc)
                self.assertEqual(self.vault.key_bytes, key)
                self.assertEqual(source_item_uuid(actual, '1'), expected)
                self.assertEqual(actual['links'], state()['links'])
                self.assertEqual(self.vault.db.execute('PRAGMA user_version').fetchone()[0], STORAGE_VERSION)
                ciphertext = self.vault.db.execute('SELECT ciphertext FROM connections').fetchone()[0]
                for secret in (b'source_selection', b'private-tandoor-token', b'private-bring-password', b'Milk'):
                    self.assertNotIn(secret, ciphertext)
                self.vault.delete_connection(1, doc['connection_id'])
        self.vault.close()

    def test_worker_saves_cannot_add_remove_change_or_redefine_source_configuration(self):
        doc = self.vault.create_connection(1, expanded())
        mutations = [lambda p: p.pop('source_selection'),
                     lambda p: p['source_selection']['list_ids'].append(9),
                     lambda p: p['source_selection'].update(include_unassigned=False),
                     lambda p: p.update(list_id=8), lambda p: p.pop('list_id')]
        for mutate in mutations:
            altered = deepcopy(doc)
            mutate(altered)
            with self.assertRaises(ConnectionConflict):
                self.vault.save_connection(1, doc['connection_id'], altered)
            self.assertEqual(self.vault.get_connection(1, doc['connection_id']), doc)
        self.vault.delete_connection(1, doc['connection_id'])
        old = self.vault.create_connection(1, {**state(), 'schema': 2, 'tandoor_url':'https://other-case.invalid'})
        modified = {**old, 'source_selection': SourceSelection((7,)).document()}
        with self.assertRaises(ConnectionConflict):
            self.vault.save_connection(1, old['connection_id'], modified)

    def test_legacy_delete_refuses_expanded_sources_before_any_database_mutation(self):
        for anchor in (True, False):
            for selection in (SourceSelection((7,)), SourceSelection((7, 8), True), SourceSelection((), True)):
                with self.subTest(anchor=anchor, selection=selection):
                    doc = self.vault.create_connection(1, {**expanded(anchor=anchor, selection=selection), 'tandoor_url':'https://case-'+uuid.uuid4().hex+'.invalid'})
                    before = self.vault.db.execute('SELECT * FROM connections').fetchall()
                    changes = self.vault.db.total_changes
                    with self.assertRaises(ConnectionConflict) as failure:
                        self.vault.delete(1)
                    self.assertEqual(failure.exception.key, 'internal_error')
                    self.assertEqual(self.vault.db.total_changes, changes)
                    self.assertEqual(self.vault.db.execute('SELECT * FROM connections').fetchall(), before)
                    self.assertEqual(self.vault.get_connection(1, doc['connection_id']), doc)
                    self.vault.delete_connection(1, doc['connection_id'])

    def test_expanded_connection_specific_deletion_still_requires_the_owner(self):
        doc = self.vault.create_connection(1, expanded(anchor=False))
        before = self.vault.db.execute('SELECT * FROM connections').fetchall()
        self.vault.delete_connection(2, doc['connection_id'])
        self.assertEqual(self.vault.db.execute('SELECT * FROM connections').fetchall(), before)
        self.assertEqual(self.vault.get_connection(1, doc['connection_id']), doc)
        self.vault.delete_connection(1, doc['connection_id'])
        self.assertIsNone(self.vault.get_connection(1, doc['connection_id']))

    def test_multiple_connections_still_refuse_legacy_deletion_before_any_mutation(self):
        self.vault.create_connection(1, expanded())
        self.vault.create_connection(1, {**state(), 'schema': 2, 'tandoor_url': 'https://other.invalid',
                                         'bring_list_uuid': 'other-destination'})
        before = self.vault.db.execute('SELECT * FROM connections ORDER BY id').fetchall()
        changes = self.vault.db.total_changes
        with self.assertRaisesRegex(RuntimeError, 'Multiple connections require the future connection interface'):
            self.vault.delete(1)
        self.assertEqual(self.vault.db.total_changes, changes)
        self.assertEqual(self.vault.db.execute('SELECT * FROM connections ORDER BY id').fetchall(), before)

    def test_strict_document_format_and_schema_one_adapter_cannot_activate_expanded_sources(self):
        doc = self.vault.create_connection(1, expanded())
        with self.assertRaisesRegex(RuntimeError, 'future source interface'):
            self.vault.get(1)
        with self.assertRaises(ValueError):
            self.vault.put({**expanded(), 'schema': 1})
        with self.assertRaises(ConnectionConflict):
            self.vault.put(state())
        malformed = [None, {'list_ids': [8, 7], 'include_unassigned': True},
                     {'list_ids': [7, 7], 'include_unassigned': True},
                     {'list_ids': [-1], 'include_unassigned': True}]
        for value in malformed:
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_document({**doc, 'source_selection': value}, schema=2)
        for anchor in (-1, 0, None, True, '7', MAX_ID + 1):
            with self.subTest(anchor=anchor), self.assertRaises(ValueError):
                validate_document({**doc, 'list_id': anchor}, schema=2)
        with self.assertRaises(ValueError):
            validate_document({**doc, 'reconciliation': {}}, schema=2)

    def test_single_list_adapter_does_not_change_source_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            original = state()
            vault = Vault(directory)
            vault.put(original)
            try:
                self.assertEqual(vault.get(1), original)
                uid, cid = vault.connection_refs()[0]
                doc = vault.get_connection(uid, cid)
                self.assertNotIn('source_selection', doc)
                self.assertEqual(selection_for(doc), SourceSelection((7,)))
                self.assertEqual(source_item_uuid(doc, 1), item_uuid(original, '1'))
                doc['last_success'] = 9999
                vault.save_connection(uid, cid, doc)
                self.assertEqual(vault.get(1), {**original, 'last_success': 9999})
            finally:
                vault.close()


class OverlapTests(unittest.TestCase):
    def test_different_named_lists_can_overlap_before_any_mapping_exists(self):
        left = {**expanded(), 'mode': 'own', 'links': {}, 'source_selection': SourceSelection((7,)).document()}
        right = {**left, 'source_selection': SourceSelection((8,)).document(), 'bring_list_uuid': 'other'}
        self.assertEqual(observed_overlap([row(1, [7, 8]), row(2, [7])], left, right), ('1',))
        self.assertEqual(collision(left, [right]), 'source_overlap_unverified')
        self.assertEqual(observed_overlap([], left, right), ())
        self.assertEqual(collision(left, [right]), 'source_overlap_unverified')
        with self.assertRaises(BridgeError):
            observed_overlap(None, left, right)

    def test_unassigned_scope_and_origins_are_checked_without_list_name_inference(self):
        left = {**expanded(selection=SourceSelection((), True)), 'mode': 'own'}
        right = {**left, 'user_id': 2, 'mode': 'shared', 'bring_list_uuid': 'other', 'links': {}}
        self.assertEqual(collision(left, [right]), 'list_in_use')
        self.assertEqual(observed_overlap([row(1, [])], left, right), ('1',))
        right['mode'] = 'own'
        self.assertEqual(observed_overlap([row(1, [])], left, right), ())
        right['tandoor_url'] = 'https://another.invalid'
        self.assertEqual(collision(left, [right]), '')
        with self.assertRaises(ValueError):
            observed_overlap([], left, right)

    def test_destination_ownership_remains_global(self):
        left = expanded(anchor=False)
        right = {**left, 'user_id': 2, 'tandoor_url': 'https://another.invalid'}
        self.assertEqual(collision(left, [right]), 'destination_in_use')
        with tempfile.TemporaryDirectory() as directory:
            vault = Vault(directory)
            try:
                vault.create_connection(1, left)
                with self.assertRaises(ConnectionConflict) as failure:
                    vault.create_connection(2, right)
                self.assertEqual(failure.exception.key, 'destination_in_use')
            finally:
                vault.close()

    def test_storage_blocks_unproven_overlap_before_initial_sync(self):
        with tempfile.TemporaryDirectory() as directory:
            vault = Vault(directory)
            try:
                left = {**expanded(selection=SourceSelection((7,))), 'links': {}}
                vault.create_connection(1, left)
                for right in ({**state(2), 'schema': 2, 'list_id': 8, 'links': {}},
                              {**expanded(selection=SourceSelection((8,))), 'user_id': 2,
                               'bring_list_uuid': 'other', 'links': {}}):
                    with self.assertRaisesRegex(ConnectionConflict, 'source_overlap_unverified'):
                        vault.create_connection(2, right)
                self.assertEqual(len(vault.connection_refs()), 1)
            finally:
                vault.close()


class ActivationBoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def test_worker_and_direct_engine_never_use_expanded_documents(self):
        with tempfile.TemporaryDirectory() as directory:
            vault = Vault(directory)
            try:
                doc = vault.create_connection(1, expanded(anchor=False))
                before = deepcopy(doc)
                app = {'vault': vault, 'locks': {}, 'connection_locks': {}, 'http': object()}
                with patch('selfservice.worker.sync_profile', AsyncMock()) as sync:
                    await run_cycle(app)
                    sync.assert_not_awaited()
                saved = vault.get_connection(1, doc['connection_id'])
                self.assertEqual(saved.pop('pause_reason'), 'source_selection_pending')
                self.assertEqual(saved.pop('activity')[-1]['event'],'connection_paused')
                self.assertEqual(saved, {**before, 'revision': before['revision'] + 1})
                with patch('selfservice.sync.TandoorClient') as source, patch('selfservice.sync.BringClient') as target:
                    with self.assertRaises(BridgeError):
                        await sync_profile(doc, object(), lambda _: self.fail('Unexpected state save'))
                    source.assert_not_called()
                    target.assert_not_called()
                # Phase A's multiple-owner pause still takes precedence.
                other = {**doc, 'connection_id': str(uuid.uuid4())}
                self.assertEqual(set(paused_connections([doc, other]).values()), {'phase_a_multiple'})
            finally:
                vault.close()


class ReadOnlyPreviewTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.requests = []
        self.rows = [row(1, []), row(2, [7, 8]), row(3, [8], 2)]
        self.owner = 1
        self.available = [{'id': 7, 'name': 'A'}, {'id': 8, 'name': 'B'}]
        self.payload = None
        async def handler(request):
            self.requests.append((request.method, request.path, request.headers.get('Authorization')))
            if request.path == '/api/user-preference/':
                return web.json_response([{'user': {'id': self.owner}}])
            if request.path == '/api/shopping-list/':
                return web.json_response(self.available)
            if self.payload is not None:
                return web.json_response(self.payload)
            if request.query.get('page') == '2':
                return web.json_response({'count': 3, 'results': self.rows[1:], 'next': None})
            return web.json_response({'count': 3, 'results': self.rows[:1], 'next': '?page=2'})
        app = web.Application()
        app.router.add_route('*', '/api/{resource}/', handler)
        self.server = TestServer(app)
        await self.server.start_server()
        self.addAsyncCleanup(self.server.close)
        self.session = ClientSession()
        self.addAsyncCleanup(self.session.close)
        self.config = Config(tandoor_url=str(self.server.make_url('/')).rstrip('/'), allow_http=True,
                             tandoor_token='synthetic-token', bring_email='unused@example.invalid', bring_password='unused')

    async def test_preview_reads_all_pages_verifies_access_and_never_writes(self):
        selected = await preview_sources(self.session, self.config, SourceSelection((7, 8), True), user_id=1, mode='own')
        self.assertEqual(list(selected), ['1', '2'])
        self.assertEqual(len(self.requests), 4)
        self.assertTrue(all(method == 'GET' and token == 'Bearer synthetic-token' for method, _, token in self.requests))

    async def test_unassigned_only_needs_no_named_list_or_fake_identifier(self):
        self.available = []
        selected = await preview_sources(self.session, self.config, SourceSelection((), True), user_id=1, mode='shared')
        self.assertEqual(list(selected), ['1'])

    async def test_lost_access_or_token_owner_aborts_preview(self):
        self.owner = 2
        with self.assertRaises(BridgeError):
            await preview_sources(self.session, self.config, SourceSelection((7,)), user_id=1, mode='own')
        self.assertEqual(len(self.requests), 1)
        self.owner, self.available = 1, []
        with self.assertRaises(BridgeError):
            await preview_sources(self.session, self.config, SourceSelection((7,)), user_id=1, mode='shared')
        self.assertFalse(any(path == '/api/shopping-list-entry/' for _, path, _ in self.requests))

    async def test_incomplete_or_inconsistent_api_responses_cannot_become_empty_previews(self):
        for payload in ({}, {'results': []}, {'count': 1, 'results': [], 'next': None},
                        {'count': 2, 'results': [row(1, []), row(1, [])], 'next': None},
                        {'count': 0, 'results': [], 'next': 'https://attacker.invalid/api/shopping-list-entry/'}):
            self.payload = payload
            with self.subTest(payload=payload), self.assertRaises(BridgeError):
                await preview_sources(self.session, self.config, SourceSelection((), True), user_id=1, mode='shared')
