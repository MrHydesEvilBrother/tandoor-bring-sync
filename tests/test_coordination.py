"""C2b1 local atomicity; synthetic C1 reads only, never remote delivery."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import unittest
from unittest.mock import patch

from selfservice.coordination import ConnectionLedgerCoordinator
from selfservice.identity import source_item_uuid
from selfservice.ledger import LedgerError, OwnershipLedger, validate_storage
from selfservice.sources import SourceSelection
from selfservice.vault import Vault
import test_ledger as fixtures
from test_sources import row


class CommitFailure:
    def __init__(self, db, before=None):
        self.db, self.before = db, before

    def __getattr__(self, name):
        return getattr(self.db, name)

    def execute(self, sql, *args):
        if sql == 'COMMIT':
            if self.before:
                self.before()
            raise sqlite3.OperationalError('synthetic commit failure')
        return self.db.execute(sql, *args)


class CoordinationTests(unittest.IsolatedAsyncioTestCase):
    # Share disposable services/utilities, without rediscovering C2a test cases.
    asyncSetUp = fixtures.LedgerTests.asyncSetUp
    asyncTearDown = fixtures.LedgerTests.asyncTearDown
    views = fixtures.LedgerTests.views
    propose = fixtures.LedgerTests.propose
    args = fixtures.LedgerTests.args
    rows = fixtures.LedgerTests.rows

    def coordinator(self):
        return ConnectionLedgerCoordinator(self.vault)

    async def reserve(self, proposal=None, *, labels=None, document=None, **overrides):
        document = self.document if document is None else document
        proposal = await self.propose(document=document) if proposal is None else proposal
        arguments = {**self.args(proposal, document), **overrides}
        return self.coordinator().reserve_with_labels(document['user_id'], document['connection_id'],
            proposal.operation_id, await self.views(document),
            labels={'bring_list_name': 'Reviewed display label'} if labels is None else labels, **arguments)

    def restart(self):
        directory = self.vault.directory
        self.vault.close()
        self.vault = self.services.vault = Vault(directory)
        self.ledger = OwnershipLedger(self.vault)

    async def test_success_preserves_every_other_field_and_binds_final_revision(self):
        self.document = self.services.link(self.document)
        original = deepcopy(self.document)
        proposal = await self.propose()
        key = (self.vault.directory / 'vault.key').read_bytes()
        result = await self.reserve(proposal)
        self.assertEqual(result.connection, {**original, 'revision': original['revision'] + 1,
                                            'bring_list_name': 'Reviewed display label'})
        self.assertEqual(self.document, original)
        self.assertEqual(self.services.current(self.document), result.connection)
        self.assertEqual(result.reservation.connection_revision, result.connection['revision'])
        self.assertEqual((result.reservation.state, result.reservation.revision), ('reserved', 1))
        self.assertEqual(result.reservation.generation, 0)
        self.assertFalse(result.authorizes_remote_writes)
        self.assertFalse(result.reservation.authorizes_remote_writes)
        self.assertEqual(source_item_uuid(original, '1'), source_item_uuid(result.connection, '1'))
        fresh = await self.views(result.connection)
        checked = self.ledger.validate(1, original['connection_id'], proposal.operation_id, fresh,
                                      **self.args(result.reservation, result.connection))
        self.assertEqual(checked, result.reservation)
        self.restart()
        self.assertEqual(self.services.current(original), result.connection)
        self.assertEqual(self.ledger.inspect(1, original['connection_id'], proposal.operation_id), checked)
        self.assertEqual((self.vault.directory / 'vault.key').read_bytes(), key)
        self.services.assert_no_writes()
        raw = (self.vault.directory / 'profiles.sqlite3').read_bytes()
        for secret in (original['tandoor_token'], original['bring_password'], original['bring_email']):
            self.assertNotIn(secret.encode(), raw)
            self.assertNotIn(secret, repr(result))

    async def test_exactly_one_transaction_and_no_service_calls_inside_it(self):
        proposal = await self.propose()
        views = await self.views()
        statements = []
        # All observations were obtained before this point.
        with patch.object(self.services.sources[self.document['tandoor_token']], 'entries',
                          side_effect=AssertionError('network inside transaction')):
            self.vault.db.set_trace_callback(statements.append)
            try:
                self.coordinator().reserve_with_labels(1, self.document['connection_id'], proposal.operation_id,
                    views, labels={'tandoor_list_name': 'Source label'}, **self.args(proposal))
            finally:
                self.vault.db.set_trace_callback(None)
        self.assertEqual([s for s in statements if s in ('BEGIN IMMEDIATE', 'COMMIT', 'ROLLBACK')],
                         ['BEGIN IMMEDIATE', 'COMMIT'])
        self.services.assert_no_writes()

    async def test_two_handles_compete_for_connection_and_claim_bundle(self):
        proposals = [await self.propose(), await self.propose()]
        views = await self.views()
        barrier = threading.Barrier(2)
        def compete(proposal):
            vault = Vault(self.vault.directory)
            try:
                barrier.wait(timeout=10)
                try:
                    return ConnectionLedgerCoordinator(vault).reserve_with_labels(1, self.document['connection_id'],
                        proposal.operation_id, views, labels={'bring_list_name': proposal.operation_id},
                        **self.args(proposal)).reservation.state
                except LedgerError as error:
                    return str(error)
            finally:
                vault.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = await asyncio.to_thread(lambda: list(pool.map(compete, proposals)))
        self.assertCountEqual(results, ['reserved', 'ledger_stale'])
        operations, claims = validate_storage(self.vault)
        winner = next(value for value in operations.values() if value['state'] == 'reserved')
        current = self.services.current(self.document)
        self.assertEqual(current['revision'], self.document['revision'] + 1)
        self.assertEqual(current['bring_list_name'], winner['id'])
        self.assertEqual(len(claims), 2)

    async def test_competing_c2a_claim_rejects_without_changing_connection(self):
        winner, loser = await self.propose(), await self.propose()
        other = Vault(self.vault.directory)
        try:
            OwnershipLedger(other).acquire(1, self.document['connection_id'], winner.operation_id,
                                          await self.views(), **self.args(winner))
        finally:
            other.close()
        before = self.rows()
        with self.assertRaisesRegex(LedgerError, 'ledger_claim_conflict'):
            await self.reserve(loser)
        self.assertEqual(self.rows(), before)

    async def test_stale_connection_and_operation_revisions(self):
        proposal = await self.propose()
        for arguments, code in (({'connection_revision': 1}, 'ledger_stale'),
                                ({'operation_revision': 1}, 'ledger_stale_operation')):
            before = self.rows()
            with self.assertRaisesRegex(LedgerError, code):
                await self.reserve(proposal, **arguments)
            self.assertEqual(self.rows(), before)
        current = self.services.current(self.document)
        self.vault.save_connection(1, current['connection_id'], current)
        before = self.rows()
        with self.assertRaisesRegex(LedgerError, 'ledger_stale'):
            await self.reserve(proposal)
        self.assertEqual(self.rows(), before)

    async def test_source_change_invalidates_original_generation_and_proposal(self):
        proposal = await self.propose()
        current = self.vault.configure_sources(1, self.document['connection_id'], self.document['revision'],
                                               SourceSelection((7, 8)), {'7': 'First', '8': 'Second'})
        before = self.rows()
        # Even a caller with the latest row revision cannot refresh the proposal.
        with self.assertRaisesRegex(LedgerError, 'ledger_stale'):
            await self.reserve(proposal, document=current)
        self.assertEqual(self.rows(), before)
        fresh = await self.propose(document=current)
        with self.assertRaisesRegex(LedgerError, 'ledger_stale'):
            await self.reserve(fresh, document=current, generation=current['source_config_revision'] - 1)
        self.assertEqual(self.vault.get_connection(1, current['connection_id']), current)

    async def test_same_revision_document_change_fails_closed(self):
        proposal = await self.propose()
        current = self.services.current(self.document)
        current['last_success'] = 42
        self.vault.db.execute('UPDATE connections SET ciphertext=? WHERE id=?',
                              (self.vault._encrypt(current), current['connection_id']))
        before = self.rows()
        with self.assertRaisesRegex(LedgerError, 'ledger_stale'):
            await self.reserve(proposal)
        self.assertEqual(self.rows(), before)

    async def test_stale_catalog_including_other_owners_labels(self):
        other = self.services.create(2, owner=2, origin='https://elsewhere.invalid')
        proposal = await self.propose()
        other['bring_list_name'] = 'Changed catalog'
        self.vault.save_connection(2, other['connection_id'], other)
        before = self.rows()
        with self.assertRaisesRegex(LedgerError, 'ledger_stale_catalog'):
            await self.reserve(proposal)
        self.assertEqual(self.rows(), before)

    async def test_connection_first_exception_and_cancellation_roll_back_all_rows(self):
        proposal = await self.propose()
        before, original = self.rows(), deepcopy(self.document)
        for error in (ValueError('private-password-1'), asyncio.CancelledError()):
            coordinator = self.coordinator()
            def fail(*args):
                self.assertEqual(self.services.current(original)['revision'], original['revision'] + 1)
                raise error
            with patch.object(coordinator.ledger, '_reserve_prepared', side_effect=fail):
                expected = asyncio.CancelledError if isinstance(error, asyncio.CancelledError) else LedgerError
                with self.assertRaises(expected) as caught:
                    coordinator.reserve_with_labels(1, original['connection_id'], proposal.operation_id,
                        await self.views(), labels={'bring_list_name': 'Uncommitted'}, **self.args(proposal))
                self.assertNotIn('private-password', str(caught.exception))
            self.assertEqual(self.rows(), before)
            self.assertEqual(self.document, original)
            self.assertFalse(self.vault.db.in_transaction)
            self.assertFalse(self.vault._transaction_active)

    async def test_ledger_first_failure_before_connection_uses_same_outer_rollback(self):
        proposal = await self.propose()
        views, before = await self.views(), self.rows()
        with self.assertRaisesRegex(RuntimeError, 'injected after ledger'):
            with self.vault._transaction():
                with self.ledger._scope(1, self.document['connection_id'], proposal.operation_id) as (document, op, _, claims):
                    now = self.ledger._prepare_acquisition(document, op, claims, views, **self.args(proposal))
                    self.ledger._reserve_prepared(now, document)
                    self.assertEqual(validate_storage(self.vault)[0][proposal.operation_id]['state'], 'reserved')
                    self.assertEqual(self.services.current(document), document)
                    raise RuntimeError('injected after ledger, before connection save')
        self.assertEqual(self.rows(), before)

    async def test_failure_after_both_writes_and_partial_claim_insertion(self):
        proposal = await self.propose()
        before = self.rows()
        coordinator = self.coordinator()
        original_update = coordinator.ledger._update
        def fail_after_update(*args, **kwargs):
            original_update(*args, **kwargs)
            raise RuntimeError('after both writes')
        with patch.object(coordinator.ledger, '_update', side_effect=fail_after_update):
            with self.assertRaisesRegex(LedgerError, 'ledger_unavailable'):
                coordinator.reserve_with_labels(1, self.document['connection_id'], proposal.operation_id,
                    await self.views(), labels={'bring_list_name': 'Changed'}, **self.args(proposal))
        self.assertEqual(self.rows(), before)
        original_encrypt = self.vault._encrypt
        calls = 0
        def fail_second_claim(value):
            nonlocal calls
            if 'identity_key' in value:
                calls += 1
                if calls == 2:
                    raise ValueError('second claim')
            return original_encrypt(value)
        with patch.object(self.vault, '_encrypt', side_effect=fail_second_claim):
            with self.assertRaises(LedgerError):
                await self.reserve(proposal)
        self.assertEqual(calls, 2)
        self.assertEqual(self.rows(), before)

    async def test_commit_failure_has_no_visible_intermediate_state_and_can_retry(self):
        proposal = await self.propose()
        before, db = self.rows(), self.vault.db
        reader = Vault(self.vault.directory)
        def observe():
            self.assertEqual(reader.get_connection(1, self.document['connection_id']), self.document)
            self.assertEqual(reader.db.execute('SELECT count(*) FROM ownership_claims').fetchone()[0], 0)
        self.vault.db = CommitFailure(db, observe)
        try:
            with self.assertRaisesRegex(LedgerError, 'ledger_unavailable'):
                await self.reserve(proposal)
        finally:
            self.vault.db = db
            reader.close()
        self.assertEqual(self.rows(), before)
        self.restart()
        self.assertEqual(self.rows(), before)
        self.assertEqual((await self.reserve(proposal)).reservation.state, 'reserved')

    async def test_process_exit_at_each_boundary_then_restart(self):
        proposal = await self.propose()
        before = self.rows()
        script = r'''
import os, sys
sys.path.insert(0, 'tests')
from unittest.mock import patch
from test_ledger import synthetic_snapshot
from selfservice.vault import Vault
from selfservice.coordination import ConnectionLedgerCoordinator
v = Vault(sys.argv[1]); stage, cid, oid = sys.argv[2:]
c = ConnectionLedgerCoordinator(v); d = v.get_connection(1, cid)
views = [synthetic_snapshot(v, d)]
args = dict(operation_revision=0, connection_revision=d['revision'], generation=0)
if stage == 'ledger_first':
    with v._transaction():
        with c.ledger._scope(1, cid, oid) as (document, op, _, claims):
            now = c.ledger._prepare_acquisition(document, op, claims, views, **args)
            c.ledger._reserve_prepared(now, document)
            os._exit(72)
if stage == 'connection_first':
    c.ledger._reserve_prepared = lambda *a: os._exit(72)
if stage in ('commit_entry', 'commit_done'):
    class CrashCommit:
        def __getattr__(self, key): return getattr(db, key)
        def execute(self, sql, *args):
            if sql == 'COMMIT' and stage == 'commit_entry': os._exit(72)
            result = db.execute(sql, *args)
            if sql == 'COMMIT': os._exit(73)
            return result
    db = v.db; v.db = CrashCommit()
c.reserve_with_labels(1, cid, oid, views, labels={'bring_list_name': 'Committed label'}, **args)
os._exit(74)
'''
        for stage in ('connection_first', 'ledger_first', 'commit_entry', 'commit_done'):
            with self.subTest(stage=stage):
                process = await asyncio.to_thread(subprocess.run, [sys.executable, '-c', script,
                    str(self.vault.directory), stage, self.document['connection_id'], proposal.operation_id],
                    capture_output=True, timeout=20)
                self.assertEqual(process.returncode, 73 if stage == 'commit_done' else 72, process.stderr.decode())
                self.restart()
                if stage != 'commit_done':
                    self.assertEqual(self.rows(), before)
                else:
                    current = self.services.current(self.document)
                    self.assertEqual(current['revision'], self.document['revision'] + 1)
                    self.assertEqual(current['bring_list_name'], 'Committed label')
                    op = self.ledger.inspect(1, current['connection_id'], proposal.operation_id)
                    self.assertEqual((op.state, op.connection_revision), ('reserved', current['revision']))
                    self.assertEqual(len(validate_storage(self.vault)[1]), 2)

    async def test_owner_qualified_access_and_invalid_ids_are_sanitized(self):
        proposal = await self.propose()
        before, views = self.rows(), await self.views()
        for owner, cid, oid in ((2, self.document['connection_id'], proposal.operation_id),
                                (True, self.document['connection_id'], proposal.operation_id),
                                (1, 'invalid-private-token', proposal.operation_id),
                                (1, self.document['connection_id'], 'invalid-private-token')):
            with self.assertRaisesRegex(LedgerError, '^ledger_unavailable$'):
                self.coordinator().reserve_with_labels(owner, cid, oid, views,
                    labels={'bring_list_name': 'Changed'}, **self.args(proposal))
            self.assertEqual(self.rows(), before)

    async def test_only_bounded_display_labels_can_change(self):
        proposal = await self.propose()
        before = self.rows()
        for labels in ({}, {'links': {}}, {'revision': 99}, {'source_config_revision': 1},
                       {'last_success': 42}, {'last_error': ''}, {'bring_list_uuid': 'elsewhere'},
                       {'tandoor_token': 'changed'}, {'bring_list_name': 1}, {'bring_list_name': 'x' * 1001}):
            with self.assertRaisesRegex(LedgerError, 'ledger_local_change_invalid'):
                await self.reserve(proposal, labels=labels)
            self.assertEqual(self.rows(), before)

    async def test_public_nested_methods_cannot_commit_or_join_outer_work(self):
        proposal = await self.propose()
        before = self.rows()
        views = await self.views()
        with self.assertRaisesRegex(RuntimeError, 'outer abort'):
            with self.vault._transaction():
                current = self.services.current(self.document)
                current['bring_list_name'] = 'Outer work'
                self.vault._save(1, current['connection_id'], current)
                for call in (
                    lambda: self.ledger.acquire(1, current['connection_id'], proposal.operation_id, views, **self.args(proposal)),
                    lambda: self.vault.save_connection(1, current['connection_id'], current),
                    lambda: self.coordinator().reserve_with_labels(1, current['connection_id'], proposal.operation_id,
                        views, labels={'bring_list_name': 'Nested'}, **self.args(proposal))):
                    with self.assertRaises(RuntimeError):
                        call()
                    self.assertTrue(self.vault.db.in_transaction)
                raise RuntimeError('outer abort')
        self.assertEqual(self.rows(), before)

    async def test_internal_helpers_refuse_autocommit_and_manual_begin(self):
        proposal = await self.propose()
        views = await self.views()
        before = self.rows()
        for manual_begin in (False, True):
            if manual_begin:
                self.vault.db.execute('BEGIN IMMEDIATE')
            try:
                with self.assertRaisesRegex(RuntimeError, 'Vault transaction required'):
                    self.vault._save(1, self.document['connection_id'], deepcopy(self.document))
                with self.assertRaisesRegex(RuntimeError, 'Vault transaction required'):
                    with self.ledger._scope(1, self.document['connection_id'], proposal.operation_id):
                        self.fail('scope opened without managed transaction')
                with self.assertRaisesRegex(RuntimeError, 'Vault transaction required'):
                    self.ledger._prepare_acquisition(self.document, {}, {}, views, **self.args(proposal))
                with self.assertRaisesRegex(RuntimeError, 'Vault transaction required'):
                    self.ledger._reserve_prepared({}, self.document)
                with self.assertRaisesRegex(RuntimeError, 'Vault transaction required'):
                    self.ledger._update({}, 'reserved', 0)
            finally:
                if manual_begin:
                    self.vault.db.execute('ROLLBACK')
            self.assertEqual(self.rows(), before)

    async def test_multisource_identity_and_equal_names_keep_distinct_uuids(self):
        self.vault.delete_connection(1, self.document['connection_id'])
        self.document = self.services.create(expanded=True, source_selection=SourceSelection((7, 8)).document())
        self.services.rows[self.document['tandoor_token']] = [row(1, [7, 8]), row(2, [7])]
        proposal = await self.propose(('1', '2'))
        result = await self.reserve(proposal)
        items = [identity for identity in result.reservation.identities if identity['kind'] == 'item']
        self.assertEqual({item['entry_id'] for item in items}, {'1', '2'})
        self.assertEqual(len({item['bring_uuid'] for item in items}), 2)
        self.assertEqual(result.reservation.generation, 1)
        self.services.assert_no_writes()

    async def test_archive_cannot_be_requested_or_modified_by_label_transition(self):
        self.vault.delete_connection(1, self.document['connection_id'])
        self.document = self.services.link(self.services.create(expanded=True), archived=True)
        self.services.rows[self.document['tandoor_token']].append(row(2, [7]))
        archive = deepcopy(self.document['links']['1'])
        before = self.rows()
        with self.assertRaisesRegex(LedgerError, 'ledger_archive_protected'):
            await self.propose()
        self.assertEqual(self.rows(), before)
        proposal = await self.propose(('2',))
        result = await self.reserve(proposal)
        self.assertEqual(result.connection['links']['1'], archive)
        self.restart()
        self.assertEqual(self.services.current(self.document)['links']['1'], archive)

    async def test_pending_reconciliation_refuses_local_acquisition(self):
        proposal = await self.propose()
        self.document = self.services.pending(self.document, attempted=True)
        before = self.rows()
        with self.assertRaises(LedgerError):
            await self.reserve(proposal)
        self.assertEqual(self.rows(), before)
        with self.assertRaisesRegex(LedgerError, 'ledger_reconciliation_uncertain'):
            await self.reserve()
        self.assertEqual(self.rows(), before)

    async def test_attempted_uncertain_holds_survive_source_change_disconnect_and_replacement(self):
        result = await self.reserve()
        current = result.connection
        attempted = self.ledger.mark_attempted(1, current['connection_id'], result.reservation.operation_id,
            await self.views(current), **self.args(result.reservation, current))
        self.restart()
        self.assertEqual(self.ledger.inspect(1, current['connection_id'], attempted.operation_id).state, 'attempted')
        self.vault.configure_sources(1, current['connection_id'], current['revision'], SourceSelection((8,)), {'8': 'Next'})
        self.vault.delete_connection(1, current['connection_id'])
        uncertain = self.ledger.mark_uncertain(1, current['connection_id'], attempted.operation_id,
                                              operation_revision=attempted.revision)
        self.restart()
        self.assertEqual(self.ledger.inspect(1, current['connection_id'], attempted.operation_id), uncertain)
        replacement = self.services.create(2, owner=2, source=8, mode='shared', origin='https://TANDOOR.invalid:443')
        proposal = await self.propose(document=replacement)
        before = self.rows()
        with self.assertRaisesRegex(LedgerError, 'ledger_claim_conflict'):
            await self.reserve(proposal, document=replacement)
        self.assertEqual(self.rows(), before)
        for action in (self.ledger.abandon, self.ledger.invalidate):
            with self.assertRaises(LedgerError):
                action(1, current['connection_id'], attempted.operation_id, operation_revision=uncertain.revision)
        self.assertEqual(self.rows(), before)

    async def test_global_destination_hold_survives_connection_deletion(self):
        result = await self.reserve()
        self.vault.delete_connection(1, self.document['connection_id'])
        replacement = self.services.create(2, owner=2, origin='https://different.invalid',
                                            bring_list_uuid=self.document['bring_list_uuid'])
        proposal = await self.propose(document=replacement)
        before = self.rows()
        with self.assertRaisesRegex(LedgerError, 'ledger_claim_conflict'):
            await self.reserve(proposal, document=replacement)
        self.assertEqual(self.rows(), before)
        self.assertEqual(self.ledger.inspect(1, self.document['connection_id'], result.reservation.operation_id),
                         result.reservation)

    async def test_activation_gates_and_foreign_archives_stay_closed(self):
        proposal = await self.propose()
        other = self.services.link(self.services.create(2, owner=2, source=8, expanded=True, restored=True), archived=True)
        before = self.rows()
        with self.assertRaises(LedgerError):
            await self.reserve(proposal)
        self.assertEqual(self.rows(), before)
        self.assertTrue(self.services.current(other)['links']['1']['resolved'])
        self.vault.delete_connection(2, other['connection_id'])
        self.services.create(2, owner=1, origin='https://elsewhere.invalid', restored=True)
        before = self.rows()
        with self.assertRaisesRegex(LedgerError, 'ledger_activation_guard'):
            await self.reserve(proposal)
        self.assertEqual(self.rows(), before)

    async def test_preparation_cannot_cross_transactions_or_permit_other_state_changes(self):
        proposal = await self.propose()
        views, before = await self.views(), self.rows()
        with self.vault._transaction():
            with self.ledger._scope(1, self.document['connection_id'], proposal.operation_id) as (document, op, _, claims):
                prepared = self.ledger._prepare_acquisition(document, op, claims, views, **self.args(proposal))
        with self.assertRaisesRegex(LedgerError, 'ledger_stale_transaction'):
            with self.vault._transaction():
                self.ledger._reserve_prepared(prepared, self.document)
        self.assertEqual(self.rows(), before)
        with self.assertRaisesRegex(LedgerError, 'ledger_local_change_invalid'):
            with self.vault._transaction():
                with self.ledger._scope(1, self.document['connection_id'], proposal.operation_id) as (document, op, _, claims):
                    prepared = self.ledger._prepare_acquisition(document, op, claims, views, **self.args(proposal))
                    document['last_success'] = 99
                    document['revision'] = self.vault._save(1, document['connection_id'], document)
                    self.ledger._reserve_prepared(prepared, document)
        self.assertEqual(self.rows(), before)

    async def test_projected_active_claim_remains_protected_after_archival_and_disconnect(self):
        self.vault.delete_connection(1, self.document['connection_id'])
        self.document = self.services.link(self.services.create(expanded=True))
        result = await self.reserve()
        current = result.connection
        from selfservice.mapping_review import local_fingerprint
        self.vault.resolve_mapping(1, current['connection_id'], current['revision'], '1',
            local_fingerprint(current), {'eligible': True, 'source_state': 'unobserved', 'b': None})
        self.assertTrue(self.services.current(current)['links']['1']['resolved'])
        self.vault.delete_connection(1, current['connection_id'])
        self.restart()
        self.assertEqual(self.ledger.inspect(1, current['connection_id'], result.reservation.operation_id), result.reservation)
        other = self.services.create(2, owner=2, source=8, mode='shared')
        proposal = await self.propose(document=other)
        before = self.rows()
        with self.assertRaisesRegex(LedgerError, 'ledger_claim_conflict'):
            await self.reserve(proposal, document=other)
        self.assertEqual(self.rows(), before)
