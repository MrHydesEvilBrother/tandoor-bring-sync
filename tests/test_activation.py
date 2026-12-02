"""Disposable B1 setup, configuration, worker and reconciliation regressions."""
import asyncio
from copy import deepcopy
import json
import re
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, patch
import uuid
from pathlib import Path

from bridge.config import BridgeError
from bring_api.types import BringItemOperation
from selfservice.connections import ConnectionConflict, paused_connections, validate_document
from selfservice.identity import source_item_uuid
from selfservice.reconciliation import approval, expected
from selfservice.sources import SourceSelection, selection_for
from selfservice.sync import item_uuid
from selfservice.vault import STORAGE_VERSION, Vault
from selfservice.worker import run_cycle
import selfservice.__main__ as ui
from test_connections import state
from test_service import FakeSource, FakeTarget, entry, profile
import test_service as service_fixtures
from test_sources import row
import test_wizard as wizard_fixtures


class SourceWizardTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = wizard_fixtures.WizardTests.asyncSetUp
    asyncTearDown = wizard_fixtures.WizardTests.asyncTearDown
    idle_worker = wizard_fixtures.WizardTests.idle_worker
    snapshot = wizard_fixtures.WizardTests.snapshot
    headers = wizard_fixtures.WizardTests.headers
    get = wizard_fixtures.WizardTests.get
    post = wizard_fixtures.WizardTests.post
    advance = wizard_fixtures.WizardTests.advance

    def current(self):
        return self.vault.list_connections(1)[0]

    def draft(self):
        return self.store.get(1, ui.csrf_token(self.vault, 'user-one'))

    async def prepare(self, ids, unassigned=False):
        await self.advance('lists')
        await self.post('lists', {'list_id': list(ids), 'include_unassigned': 'yes' if unassigned else [],
                                  'bring_uuid': 'bring-two'})
        await self.post('scope', {'mode': 'own'})

    def existing(self):
        value = state(tandoor_url=ui.BASE, mode='own')
        self.vault.put(value)
        self.targets.append({'uuid': value['bring_list_uuid'], 'name': 'Existing destination'})
        self.bring_items[item_uuid(value, '1')] = deepcopy(value['links']['1']['b'])
        return self.current()

    async def test_opt_in_requires_consent_and_is_bound_to_preview_then_manageable(self):
        await self.advance('scope')
        await self.post('scope', {'mode':'own','auto_tandoor_delete':'yes'}, expected=400)
        self.assertEqual(self.vault.list_connections(1),[])
        self.assertNotIn('auto_tandoor_delete',self.draft())
        await self.post('scope', {'mode':'own','auto_tandoor_delete':'yes','deletion_consent':'yes'})
        self.assertTrue(self.draft()['auto_tandoor_delete'])
        self.assertIn('Opt-in automatic Tandoor',await self.get())
        await self.post('activate',{'confirm':'yes'})
        saved=self.current()
        self.assertTrue(saved['auto_tandoor_delete']);self.assertIn('source_selection',saved)
        changed={k:v for k,v in saved.items() if k!='auto_tandoor_delete'}
        with self.assertRaises(ConnectionConflict):
            self.vault.save_connection(1,saved['connection_id'],changed)
        await self.post('edit')
        await self.post('lists',{'list_id':'7','bring_uuid':saved['bring_list_uuid']})
        await self.post('activate',{'confirm':'yes'})
        self.assertNotIn('auto_tandoor_delete',self.current())
        self.assertEqual(self.current()['connection_id'],saved['connection_id'])

    async def test_stale_editor_cannot_reenable_a_disabled_mode_without_fresh_consent(self):
        from selfservice.activation import read_activation
        await self.advance('scope')
        await self.post('scope',{'mode':'own','auto_tandoor_delete':'yes','deletion_consent':'yes'})
        await self.post('activate',{'confirm':'yes'})
        await self.post('edit')
        saved=self.current()
        await self.post('lists',{'list_id':'7','bring_uuid':saved['bring_list_uuid'],'auto_tandoor_delete':'yes'})
        proposed={k:v for k,v in saved.items() if k!='auto_tandoor_delete'}
        evidence=await read_activation(self.vault,proposed,self.client.server.app['http'])
        self.vault.configure_sources(1,saved['connection_id'],saved['revision'],selection_for(saved),
            saved.get('source_names',{}),auto_delete=False,activation=evidence)
        await self.post('activate',{'confirm':'yes'},expected=400)
        self.assertNotIn('auto_tandoor_delete',self.current())

    async def test_new_setup_defaults_off_and_cannot_enable_with_duplicate_or_forged_inputs(self):
        await self.advance('scope')
        body=await self.get()
        self.assertIn('name="auto_tandoor_delete"',body)
        self.assertNotIn('value="yes" checked aria-describedby="deletion-risk"',body)
        await self.post('scope',{'mode':'own','auto_tandoor_delete':['yes','yes'],'deletion_consent':'yes'},expected=400)
        await self.post('scope',{'mode':'own'})
        await self.post('activate',{'confirm':'yes','auto_tandoor_delete':'yes','deletion_consent':'yes'})
        self.assertNotIn('auto_tandoor_delete',self.current())
        self.assertEqual(self.current()['source_selection'], SourceSelection((7,)).document())
        self.assertNotIn('list_id', self.current())

    async def test_all_source_combinations_activate_one_connection_with_no_preview_writes(self):
        self.rows = [row(1, [7]), row(2, [8]), row(3, []), row(4, [7, 8]), row(5, [], owner=2)]
        cases = [(('7',), False, 2), (('7', '8'), False, 3), ((), True, 1),
                 (('7',), True, 3), (('8', '7', '7'), True, 4)]
        for case_index,(ids, unassigned, count) in enumerate(cases):
            if case_index:
                # Activation now reserves all selected identities, including
                # unmapped entries. Each unrelated case needs its own disposable
                # installation; disconnect must not erase the old claims.
                self.vault.close()
                self.vault=Vault(Path(self.temp.name)/str(case_index), instance=self.client.server.app['instance_binding'])
                self.client.server.app['vault']=self.vault
                for key in ('setup','mapping_review','disconnect'):
                    self.client.server.app[key]=wizard_fixtures.SetupStore(self.vault.key)
                self.store=self.client.server.app['setup']
            with self.subTest(ids=ids, unassigned=unassigned):
                await self.prepare(ids, unassigned)
                preview = self.draft()['preview']
                self.assertEqual(preview['eligible'], count)
                self.assertEqual(preview['additions'], count)
                self.assertEqual(self.vault.list_connections(1), [])
                self.target.api.batch_update_list.assert_not_awaited()
                await self.post('activate', {'confirm': 'yes'})
                doc = self.current()
                self.assertEqual(selection_for(doc), SourceSelection(tuple(int(x) for x in ids), unassigned))
                if len(set(ids)) != 1 or unassigned:
                    self.assertIs(doc['source_selection_active'], True)
                    self.assertNotIn('list_id', doc)
                self.assertEqual(len(self.vault.list_connections(1)), 1)
                self.vault.delete_connection(1, doc['connection_id'])

    async def test_empty_malformed_and_unavailable_sources_cannot_advance(self):
        await self.advance('lists')
        for values in ({}, {'list_id': '-1'}, {'list_id': '0'}, {'list_id': '07'}, {'list_id': '999'},
                       {'list_id': ['7', 'bad']}, {'include_unassigned': 'true'},
                       {'include_unassigned': ['yes', 'yes']}, {'list_id': ['7'] * 101}):
            with self.subTest(values=values):
                await self.post('lists', {**values, 'bring_uuid': 'bring-two'}, expected=400)
                self.assertEqual(self.vault.list_connections(1), [])
        self.target.api.batch_update_list.assert_not_awaited()

    async def test_unassigned_setup_works_without_any_named_lists(self):
        self.sources = []
        self.rows = [row(1, [])]
        await self.prepare((), True)
        self.assertEqual(self.draft()['preview']['eligible'], 1)
        await self.post('activate', {'confirm': 'yes'})
        self.assertEqual(self.current()['source_selection'], SourceSelection((), True).document())
        self.assertNotIn('list_id', self.current())

    async def test_shared_scope_in_multi_source_setup_remains_independent(self):
        self.rows = [row(1, [7]), row(2, [], owner=2)]
        await self.advance('lists')
        await self.post('lists', {'list_id': '7', 'include_unassigned': 'yes', 'bring_uuid': 'bring-two'})
        await self.post('scope', {'mode': 'shared'})
        self.assertEqual(self.draft()['preview']['eligible'], 2)
        await self.post('back', {'target': 'scope'})
        self.assertIn('name="mode" value="shared" checked', await self.get())
        await self.post('scope', {'mode': 'shared'})
        await self.post('activate', {'confirm': 'yes'})
        self.assertEqual(self.current()['mode'], 'shared')

    async def test_checkboxes_are_bilingual_and_preserved_when_going_back(self):
        await self.prepare(('7', '8'), True)
        await self.post('back', {'target': 'lists'})
        for language, label in (('en', 'Without list assignment'), ('de', 'Ohne Listenzuordnung')):
            body = await self.get(language=language)
            self.assertIn(label, body)
            for value in ('7', '8'):
                self.assertRegex(body, rf'name="list_id" value="{value}" checked')
            self.assertIn('name="include_unassigned" value="yes" checked', body)
            self.assertNotIn('value="-1"', body)
            self.assertNotIn('secret-bring-password', body)

    async def test_expanded_preview_staleness_and_access_changes_block_activation(self):
        await self.prepare(('7',), True)
        self.rows.append(row(4, []))
        await self.post('activate', {'confirm': 'yes'}, expected=409)
        self.assertEqual(self.vault.list_connections(1), [])
        self.sources = [self.sources[1]]
        await self.post('activate', {'confirm': 'yes'}, expected=409)
        self.target.api.batch_update_list.assert_not_awaited()

    async def test_edit_upgrades_existing_connection_without_credentials_or_baseline_replacement(self):
        before = self.existing()
        from selfservice.coordination import SynchronizationCoordinator
        from selfservice.ledger import validate_authority
        coordinator = SynchronizationCoordinator(self.vault,1,before['connection_id'])
        link = before['links']['1']
        operation = coordinator.begin(before,'1','adopt',link['t'],link['b'],link['t'],link['b'])
        coordinator.verified = operation; coordinator.save(before)
        intents = self.vault.db.execute('SELECT * FROM sync_intents').fetchall()
        assignments = validate_authority(self.vault)[0]
        self.rows.append(row(4, []))
        await self.post('edit')
        for language in ('en', 'de'):
            body = await self.get(language=language)
            for field in ('name="token"', 'name="email"', 'name="password"'):
                self.assertNotIn(field, body)
        await self.post('lists', {'list_id': '7', 'include_unassigned': 'yes',
                                  'bring_uuid': before['bring_list_uuid']})
        self.assertEqual(self.draft()['preview']['additions'], 1)
        self.assertEqual(self.draft()['preview']['tracked_reviews']['1']['state'], 'conflict')
        self.assertEqual(self.current(), before)
        await self.post('activate', {'confirm': 'yes'})
        after = self.current()
        for key, value in before.items():
            self.assertEqual(after[key], value if key != 'revision' else value + 1, key)
        self.assertEqual(source_item_uuid(after, '1'), item_uuid(before, '1'))
        self.assertTrue(after['source_selection_active'])
        self.assertEqual(after['source_selection'], SourceSelection((7,), True).document())
        self.assertNotIn('auto_tandoor_delete',after)
        self.assertEqual(self.vault.db.execute('SELECT * FROM sync_intents').fetchall(),intents)
        upgraded_assignments=validate_authority(self.vault)[0]
        self.assertEqual({key:upgraded_assignments[key] for key in assignments},assignments)
        self.target.api.batch_update_list.assert_not_awaited()
        self.assertIn('Without list assignment', await self.get())

    async def test_removing_source_is_previewed_without_deleting_or_dropping_history(self):
        before = self.existing()
        await self.post('edit')
        await self.post('lists', {'include_unassigned': 'yes', 'bring_uuid': before['bring_list_uuid']})
        self.assertEqual(self.draft()['preview']['outside']['1']['state'], 'outside_sources')
        for language in ('en', 'de'):
            body = await self.get(language=language)
            self.assertIn('Weekly food', body)
            self.assertIn('Without list assignment' if language == 'en' else 'Ohne Listenzuordnung', body)
        await self.post('activate', {'confirm': 'yes'})
        self.assertEqual(self.current()['links'], before['links'])
        self.assertEqual(self.current()['list_id'], before['list_id'])
        self.target.api.batch_update_list.assert_not_awaited()

    async def test_edit_cannot_change_destination_or_authorize_another_owner(self):
        before = self.existing()
        await self.post('edit', cookie='user-two', expected=409)
        await self.post('edit')
        await self.post('lists', {'list_id': '7', 'bring_uuid': 'bring-two',
                                 'user_id': '2', 'connection_id': str(uuid.uuid4())}, expected=400)
        self.assertEqual(self.current(), before)

    async def test_all_edit_actions_require_session_origin_and_csrf(self):
        self.existing()
        for action in ('edit', 'lists', 'activate', 'back', 'cancel'):
            for headers, data, status in (({}, {}, 401), (self.headers(), {'csrf': 'wrong'}, 403),
                    ({**self.headers(), 'Origin': 'https://evil.invalid'}, {}, 403)):
                response = await self.client.post('/setup/' + action, data=data, headers=headers, allow_redirects=False)
                self.assertEqual(response.status, status)

    async def test_bookkeeping_revision_change_preserves_review_and_uses_current_row(self):
        before = self.existing()
        await self.post('edit')
        await self.post('lists', {'list_id': '7', 'include_unassigned': 'yes', 'bring_uuid': before['bring_list_uuid']})
        current = self.current()
        current['last_success'] = 8888
        self.vault.save_connection(1, current['connection_id'], current)
        await self.post('activate', {'confirm': 'yes'})
        self.assertEqual(self.current()['last_success'], 8888)
        self.assertEqual(self.current()['links'], current['links'])
        self.assertTrue(self.current()['source_sync_pending'])
        self.assertIsNone(self.draft())

    async def test_edit_waits_for_inflight_worker_and_captures_fresh_revision(self):
        before = self.existing()
        entered, release = asyncio.Event(), asyncio.Event()
        async def running(document, _, save, **kwargs):
            entered.set()
            await release.wait()
            document['last_success'] = 9999
            save(document)
        with patch('selfservice.worker.sync_profile', running):
            worker = asyncio.create_task(run_cycle(self.client.server.app))
            await asyncio.wait_for(entered.wait(), 3)
            edit = asyncio.create_task(self.post('edit'))
            await asyncio.sleep(0.02)
            self.assertFalse(edit.done())
            release.set()
            await asyncio.wait_for(asyncio.gather(worker, edit), 5)
        self.assertEqual(self.draft()['connection']['revision'], before['revision'] + 1)
        self.assertEqual(self.draft()['connection']['last_success'], 9999)

    async def test_activation_serializes_concurrent_forms_and_worker_uses_committed_sources(self):
        before = self.existing()
        await self.post('edit')
        await self.post('lists', {'list_id': '7', 'include_unassigned': 'yes', 'bring_uuid': before['bring_list_uuid']})
        draft = self.draft()
        form = {'csrf': ui.csrf_token(self.vault, 'user-one'), 'revision': draft['revision'], 'confirm': 'yes'}
        entered, release = asyncio.Event(), asyncio.Event()
        original = ui.build_preview
        async def delayed(*args):
            entered.set()
            await release.wait()
            return await original(*args)
        async def activate():
            return await self.client.post('/setup/activate', data=form, headers=self.headers(), allow_redirects=False)
        with patch.object(ui, 'build_preview', delayed), patch('selfservice.worker.sync_profile', AsyncMock()) as sync:
            first = asyncio.create_task(activate())
            await asyncio.wait_for(entered.wait(), 3)
            second = asyncio.create_task(activate())
            await run_cycle(self.client.server.app)
            sync.assert_not_awaited()
            release.set()
            responses = await asyncio.wait_for(asyncio.gather(first, second), 5)
        self.assertEqual([r.status for r in responses], [303, 409])
        with patch('selfservice.worker.sync_profile', AsyncMock()) as sync:
            await run_cycle(self.client.server.app)
            sync.assert_awaited_once()
            self.assertEqual(sync.call_args.args[0]['source_selection'], SourceSelection((7,), True).document())

    async def test_expanded_reconciliation_preview_is_explicit_selection_bound_and_single_attempt(self):
        self.rows = [row(1, [])]
        await self.prepare((), True)
        draft = self.draft()
        from selfservice.setup import setup_document
        ident = source_item_uuid(setup_document(ui.BASE, 1, draft), '1')
        self.bring_items[ident] = {'name': 'Different', 'spec': '', 'status': 'recently'}
        await self.post('activate', {'confirm': 'yes'}, expected=409)
        await self.post('activate', {'confirm': 'yes'}, expected=409)
        await self.post('activate', {'confirm': 'yes', 'reconcile': 'yes'})
        doc = self.current()
        self.assertEqual(doc['reconciliation']['source'], doc['source_selection'])
        self.assertEqual(doc['reconciliation']['connection_id'], doc['connection_id'])
        self.assertFalse(doc['reconciliation']['items']['1']['attempted'])
        self.target.api.batch_update_list.assert_not_awaited()
        before = deepcopy(doc)
        await self.post('edit', expected=409)
        self.assertEqual(self.current(), before)

    async def test_expanded_names_refresh_keeps_all_configuration_and_history(self):
        before = self.existing()
        await self.post('edit')
        await self.post('lists', {'list_id': ['7', '8'], 'include_unassigned': 'yes', 'bring_uuid': before['bring_list_uuid']})
        await self.post('activate', {'confirm': 'yes'})
        current = self.current()
        self.sources[0]['name'] = '<Fresh name>'
        with patch.object(ui, 'BringClient', return_value=self.target):
            response = await self.client.post('/profile/names', data={'csrf': ui.csrf_token(self.vault, 'user-one')},
                                              headers=self.headers(), allow_redirects=False)
        self.assertEqual(response.status, 303)
        fresh = self.current()
        self.assertEqual(fresh['links'], current['links'])
        self.assertEqual(fresh['source_selection'], current['source_selection'])
        self.assertEqual(fresh['source_names']['7'], '<Fresh name>')
        body = await self.get()
        self.assertIn('&lt;Fresh name&gt;', body)
        self.assertNotIn('<Fresh name>', body)
        self.assertNotIn('action="/bring-sync/disconnect"', body)

    async def test_foundation_record_stays_inactive_until_owner_reviews_a_fresh_preview(self):
        original = state(tandoor_url=ui.BASE, mode='own', schema=2,
                         source_selection=SourceSelection((7,), True).document())
        doc = self.vault.create_connection(1, original)
        self.targets.append({'uuid': doc['bring_list_uuid'], 'name': 'Existing destination'})
        self.assertIn('saved but inactive', await self.get())
        with patch('selfservice.worker.sync_profile', AsyncMock()) as sync:
            await run_cycle(self.client.server.app)
            sync.assert_not_awaited()
        await self.post('edit')
        await self.post('lists', {'list_id': '7', 'include_unassigned': 'yes', 'bring_uuid': doc['bring_list_uuid']})
        self.assertNotIn('source_selection_active', self.current())
        await self.post('activate', {'confirm': 'yes'})
        upgraded = self.current()
        self.assertTrue(upgraded['source_selection_active'])
        self.assertEqual(upgraded['links'], doc['links'])
        self.assertEqual(source_item_uuid(upgraded, '1'), source_item_uuid(doc, '1'))

    async def test_edit_preview_cannot_be_reused_by_another_session_or_after_expiry(self):
        before = self.existing()
        await self.post('edit')
        await self.post('lists', {'list_id': '7', 'include_unassigned': 'yes', 'bring_uuid': before['bring_list_uuid']})
        await self.post('activate', {'confirm': 'yes'}, cookie='user-one-other-session', expected=409)
        _, binding, cipher = self.store.records[1]
        self.store.records[1] = (time.monotonic() - 1, binding, cipher)
        await self.post('activate', {'confirm': 'yes'}, expected=409)
        self.assertEqual(self.current(), before)


class ConfigurationStorageTests(unittest.TestCase):
    def test_atomic_revision_checks_rollback_identity_and_activation_immutability(self):
        with tempfile.TemporaryDirectory() as directory:
            vault = Vault(directory)
            try:
                old = vault.create_connection(1, {**state(), 'schema': 2})
                args = (1, old['connection_id'], old['revision'], SourceSelection((7,), True), {'7': 'Weekly'})
                raw = vault.db.execute('SELECT * FROM connections').fetchall()
                with patch.object(vault, '_encrypt', side_effect=RuntimeError('Injected failure')), self.assertRaises(RuntimeError):
                    vault.configure_sources(*args)
                self.assertEqual(vault.db.execute('SELECT * FROM connections').fetchall(), raw)
                with self.assertRaises(ConnectionConflict):
                    vault.configure_sources(2, *args[1:])
                upgraded = vault.configure_sources(*args)
                with self.assertRaises(ConnectionConflict):
                    vault.configure_sources(*args)
                for key, value in old.items():
                    self.assertEqual(upgraded[key], value if key != 'revision' else value + 1)
                self.assertEqual(source_item_uuid(upgraded, 1), item_uuid(old, '1'))
                changed = deepcopy(upgraded)
                changed.pop('source_selection_active')
                changed.pop('source_sync_pending')
                with self.assertRaises(ConnectionConflict):
                    vault.save_connection(1, old['connection_id'], changed)
                vault.close()
                vault = Vault(directory)
                self.assertEqual(vault.get_connection(1, old['connection_id']), upgraded)
                self.assertEqual(vault.db.execute('PRAGMA user_version').fetchone()[0], STORAGE_VERSION)
            finally:
                vault.close()

    def test_pending_reconciliation_and_cross_connection_overlap_block_configuration_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            vault = Vault(directory)
            try:
                original = {**state(), 'schema': 2, 'mode': 'own', 'links': {}}
                first = vault.create_connection(1, original)
                vault.create_connection(2, {**original, 'user_id': 2, 'bring_list_uuid': 'other', 'list_id': 8})
                raw = vault.db.execute('SELECT * FROM connections ORDER BY id').fetchall()
                with self.assertRaisesRegex(ConnectionConflict, 'source_overlap_unverified'):
                    vault.configure_sources(1, first['connection_id'], first['revision'], SourceSelection((7,), True), {})
                self.assertEqual(vault.db.execute('SELECT * FROM connections ORDER BY id').fetchall(), raw)
            finally:
                vault.close()

    def test_existing_pending_decision_is_never_replaced_and_activation_flag_is_strict(self):
        with tempfile.TemporaryDirectory() as directory:
            vault = Vault(directory)
            try:
                original = {**state(), 'schema': 2, 'links': {}}
                doc = vault.create_connection(1, original)
                t = {'name': 'Milk', 'spec': '2 l', 'checked': False}
                b = {'name': 'Old', 'spec': '', 'status': 'recently'}
                doc['reconciliation'] = approval(doc, {'conflicts': {'1': {'t': t, 'b': b}}}, 300)
                vault.save_connection(1, doc['connection_id'], doc)
                raw = vault.db.execute('SELECT * FROM connections').fetchall()
                with self.assertRaisesRegex(ConnectionConflict, 'source_edit_pending'):
                    vault.configure_sources(1, doc['connection_id'], doc['revision'], SourceSelection((7,), True), {})
                self.assertEqual(vault.db.execute('SELECT * FROM connections').fetchall(), raw)
                self.assertEqual(vault.get_connection(1, doc['connection_id']), doc)
                for flag in (False, 0, 1, 'true', None):
                    with self.assertRaises(ValueError):
                        validate_document({**doc, 'source_selection': SourceSelection((7,), True).document(),
                                           'source_selection_active': flag}, schema=2)
            finally:
                vault.close()

    def test_new_explicit_approval_can_replace_an_unapproved_item_pause_without_resetting_links(self):
        with tempfile.TemporaryDirectory() as directory:
            vault = Vault(directory)
            try:
                doc = vault.create_connection(1, {**state(), 'schema': 2, 'last_error': 'reconciliation_required'})
                candidate = {**doc, 'source_selection': SourceSelection((7,), True).document()}
                t = {'name': 'New item', 'spec': '', 'checked': False}
                b = {'name': 'Old item', 'spec': '', 'status': 'recently'}
                pending = approval(candidate, {'conflicts': {'2': {'t': t, 'b': b}}}, 300)
                saved = vault.configure_sources(1, doc['connection_id'], doc['revision'], SourceSelection((7,), True),
                                                 {}, pending=pending)
                self.assertEqual(saved['reconciliation'], pending)
                self.assertEqual(saved['last_error'], '')
                self.assertEqual(saved['links'], doc['links'])
            finally:
                vault.close()


class ExpandedSyncTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await service_fixtures.SyncTests.asyncSetUp(self)
        self.profile.update(schema=2, connection_id=str(uuid.uuid4()), revision=0,
                            source_selection=SourceSelection((7, 8), True).document(), source_selection_active=True)
        access = patch('selfservice.sync.reconciliation_source_access', AsyncMock(return_value=True))
        self.access = access.start()
        self.patches.append(access)
    asyncTearDown = service_fixtures.SyncTests.asyncTearDown
    run_sync = service_fixtures.SyncTests.run_sync

    async def test_initial_addition_and_membership_changes_keep_one_item_and_exact_legacy_uuid(self):
        ident = item_uuid(self.profile, '1')
        for memberships in ([], [7], [8], [7, 8], [8]):
            FakeSource.rows = [row(1, memberships)]
            await self.run_sync()
            self.assertEqual(set(FakeTarget.items), {ident})
            self.assertEqual(set(self.profile['links']), {'1'})
        self.assertEqual(FakeTarget.operations, [BringItemOperation.ADD])

    async def test_bidirectional_completion_and_reopening_reuse_the_engine(self):
        await self.run_sync()
        ident = source_item_uuid(self.profile, '1')
        for checked in (True, False):
            FakeSource.rows = [entry(checked=checked)]
            await self.run_sync()
            self.assertEqual(FakeTarget.items[ident]['status'], 'recently' if checked else 'purchase')
        for status, checked in (('recently', True), ('purchase', False)):
            FakeTarget.items[ident]['status'] = status
            await self.run_sync()
            self.mocks[3].assert_awaited_with(None, unittest.mock.ANY, '1', 'PATCH', {'checked': checked})
            FakeSource.rows = [entry(checked=checked)]

    async def test_outside_scope_lost_ownership_and_absence_never_delete_or_drop_mapping(self):
        self.profile['mode'] = 'own'
        await self.run_sync()
        before = deepcopy(self.profile['links']['1'])
        operations = list(FakeTarget.operations)
        cases = [(row(1, [9]), 'outside_sources'), (row(1, [7], owner=2), 'owner_out_of_scope'),
                 (None, 'unobserved')]
        for detail, state in cases:
            FakeSource.rows = [] if detail is None else [detail]
            self.mocks[2].return_value = detail
            await self.run_sync()
            self.assertEqual(self.profile['links']['1'], {**before, 'source_state': state})
            self.assertEqual(FakeTarget.operations, operations)
            self.mocks[3].assert_not_awaited()
            self.assertEqual(self.profile['last_error'], 'sync_warning')
            writes = len(self.writes)
            await self.run_sync()
            self.assertEqual(len(self.writes) - writes, 1)  # Only the processing timestamp, no repeated item-state save.

    async def test_detail_recovers_hidden_completed_entry_without_deletion(self):
        await self.run_sync()
        FakeSource.rows = []
        self.mocks[2].return_value = entry(checked=True)
        await self.run_sync()
        self.assertEqual(self.profile['links']['1']['t']['checked'], True)
        self.assertNotIn('source_state', self.profile['links']['1'])
        self.mocks[3].assert_not_awaited()

    async def test_bring_missing_never_enables_expanded_delete_even_after_600_seconds_or_restore(self):
        await self.run_sync()
        self.profile['links']['1'].update(missing=99, missing_since=time.time() - 10000)
        before = deepcopy(self.profile['links']['1'])
        FakeTarget.items.clear()
        for _ in range(3):
            await self.run_sync()
            self.profile = json.loads(json.dumps(self.profile))
        retained = self.profile['links']['1'].copy()
        self.assertEqual(retained.pop('suppression')['baseline']['amount'], '2')
        self.assertEqual(retained, {**before, 'review_reason': 'bring_missing'})
        self.assertEqual(self.profile['last_error'], '')
        self.mocks[3].assert_not_awaited()
        self.assertNotIn(BringItemOperation.REMOVE, FakeTarget.operations)

    async def test_unknown_access_invalid_identity_partial_response_and_failed_details_fail_closed(self):
        await self.run_sync()
        before = deepcopy(self.profile['links'])
        operations = list(FakeTarget.operations)
        self.access.return_value = False
        with self.assertRaises(BridgeError):
            await self.run_sync()
        self.access.return_value = True
        for rows in (None, {}, [row(1, [7]), row(1, [8])], [{**row(1, [7]), 'created_by': None}],
                     [{**row(1, [7]), 'shopping_lists': None}]):
            FakeSource.rows = rows
            with self.assertRaises(BridgeError):
                await self.run_sync()
        FakeSource.rows = []
        self.mocks[2].side_effect = BridgeError('Unavailable detail')
        with self.assertRaises(BridgeError):
            await self.run_sync()
        self.assertEqual(self.profile['links'], before)
        self.assertEqual(FakeTarget.operations, operations)
        self.mocks[3].assert_not_awaited()

    async def test_expanded_equivalent_adoption_and_explicit_reconciliation_preserve_pr5_rules(self):
        self.profile.pop('list_id')
        ident = source_item_uuid(self.profile, '1')
        FakeTarget.items[ident] = {'name': 'Milk', 'spec': '2 l', 'status': 'purchase'}
        await self.run_sync()
        self.assertEqual(FakeTarget.operations, [])
        self.profile['links'] = {}
        FakeTarget.items[ident] = {'name': 'Old name', 'spec': 'old', 'status': 'recently'}
        await self.run_sync()
        self.assertEqual(self.profile['last_error'], 'reconciliation_required')
        self.assertEqual(self.profile['links'], {})
        self.profile['last_error'] = ''
        t = {'name': 'Milk', 'spec': '2 l', 'checked': False}
        self.profile['reconciliation'] = approval(self.profile, {'conflicts': {'1': {'t': t, 'b': deepcopy(FakeTarget.items[ident])}}}, 300)
        validate_document(self.profile, schema=2)
        await self.run_sync()
        self.assertEqual(FakeTarget.items[ident], expected(t))
        self.assertEqual(len(FakeTarget.operations), 1)
        self.assertNotIn('reconciliation', self.profile)

    async def test_expanded_lost_reconciliation_response_is_consumed_and_never_unsafely_retried(self):
        ident = source_item_uuid(self.profile, '1')
        remote = {'name': 'Old', 'spec': '', 'status': 'recently'}
        FakeTarget.items[ident] = deepcopy(remote)
        t = {'name': 'Milk', 'spec': '2 l', 'checked': False}
        self.profile['reconciliation'] = approval(self.profile, {'conflicts': {'1': {'t': t, 'b': remote}}}, 300)
        with patch.object(FakeTarget, 'batch_update_list', AsyncMock(side_effect=RuntimeError('Lost response'))) as write:
            await self.run_sync()
            self.assertEqual(self.profile['last_error'], 'operation_uncertain')
            self.assertTrue(json.loads(self.writes[-1])['reconciliation']['items']['1']['attempted'])
            self.profile = self.sync_vault.get_connection(1,self.profile['connection_id'])
            await self.run_sync()
            self.assertEqual(write.await_count, 1)
            self.assertEqual(self.profile['last_error'], 'operation_uncertain')

    async def test_selection_changes_invalidate_expanded_reconciliation_binding(self):
        t = {'name': 'Milk', 'spec': '2 l', 'checked': False}
        b = {'name': 'Old', 'spec': '', 'status': 'recently'}
        self.profile['reconciliation'] = approval(self.profile, {'conflicts': {'1': {'t': t, 'b': b}}}, 300)
        self.profile['source_selection'] = SourceSelection((7,)).document()
        with self.assertRaises(ValueError):
            validate_document(self.profile, schema=2)

    async def test_membership_or_creator_changes_during_reconciliation_reads_block_the_write(self):
        self.profile['mode'] = 'own'
        ident = source_item_uuid(self.profile, '1')
        t = {'name': 'Milk', 'spec': '2 l', 'checked': False}
        b = {'name': 'Old', 'spec': '', 'status': 'recently'}
        for changed in (row(1, [9]), row(1, [7], owner=2)):
            self.profile['last_error'] = ''
            self.profile['reconciliation'] = approval(self.profile, {'conflicts': {'1': {'t': t, 'b': deepcopy(b)}}}, 300)
            FakeTarget.items = {ident: deepcopy(b)}
            with patch.object(FakeSource, 'entries', AsyncMock(side_effect=[[entry()], [changed]])):
                await self.run_sync()
            self.assertEqual(FakeTarget.operations, [])
            self.assertEqual(self.profile['links'], {})
            self.assertTrue(self.profile['reconciliation']['items']['1']['attempted'])
            self.assertTrue(self.profile['reconciliation']['invalidated'])

    async def test_phase_a_and_overlap_pauses_remain_after_expanded_activation(self):
        other = {**deepcopy(self.profile), 'connection_id': str(uuid.uuid4())}
        self.assertEqual(set(paused_connections([self.profile, other]).values()), {'phase_a_multiple'})
        other.update(user_id=2, bring_list_uuid='other-destination', source_selection=SourceSelection((9,)).document())
        reasons = paused_connections([self.profile, other])
        self.assertEqual(set(reasons.values()), {'source_overlap_unverified'})

    async def test_changed_or_expired_approval_and_reconciliation_access_changes_never_write(self):
        ident = source_item_uuid(self.profile, '1')
        t = {'name': 'Milk', 'spec': '2 l', 'checked': False}
        b = {'name': 'Old', 'spec': '', 'status': 'recently'}
        for reason in ('expiry', 'source', 'destination', 'access'):
            with self.subTest(reason=reason):
                self.profile.pop('reconciliation', None)
                self.profile['last_error'] = ''
                self.profile['links'] = {}
                FakeSource.rows = [entry()]
                FakeTarget.items = {ident: deepcopy(b)}
                self.profile['reconciliation'] = approval(self.profile, {'conflicts': {'1': {'t': t, 'b': deepcopy(b)}}}, 300)
                self.access.side_effect = None
                if reason == 'expiry':
                    self.profile['reconciliation']['created_at'] -= 400; self.profile['reconciliation']['deadline'] -= 400
                elif reason == 'source':
                    FakeSource.rows = [entry(amount='5')]
                elif reason == 'destination':
                    FakeTarget.items[ident]['spec'] = 'changed'
                else:
                    self.access.side_effect = [True, False]
                await self.run_sync()
                self.assertEqual(self.profile['last_error'], 'reconciliation_required')
                self.assertEqual(self.profile['links'], {})
                self.assertEqual(FakeTarget.operations, [])
