"""Isolated C2a transactions, crashes and encrypted startup.

All snapshots come from synthetic C1 services. No production writer is integrated.
"""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
import hashlib
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import AsyncMock, patch
import uuid

from selfservice import ledger as storage
from selfservice import ownership as evidence
from selfservice.identity import source_item_uuid
from selfservice.ledger import LedgerError, OwnershipLedger
from selfservice.sources import SourceSelection
from selfservice.vault import STORAGE_TABLES, STORAGE_VERSION, Vault
from selfservice.worker import run_cycle
import test_ownership as fixtures
from test_connections import state
from test_service import FakeSource, FakeTarget
from test_sources import row


def synthetic_snapshot(vault, document):
    """Trusted synthetic service view for subprocess crash injection only."""
    snapshot = evidence.OwnershipSnapshot(document['connection_id'], document['user_id'],
        evidence._binding(vault.key_bytes, document), SourceSelection((7,)),
        (evidence.Observation('1', 1, (7,), 'selected', True),), frozenset(),
        time.monotonic(), evidence._PROCESS)
    return replace(snapshot, seal=evidence._mac(vault.key_bytes, 'ownership.snapshot.v1', evidence._payload(snapshot)))


class LedgerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.services = fixtures.OwnershipTests()
        await self.services.asyncSetUp()
        self.vault = self.services.vault
        self.ledger = OwnershipLedger(self.vault)
        self.document = self.services.create()

    async def asyncTearDown(self):
        await self.services.asyncTearDown()

    async def views(self, *documents):
        return [await self.services.snapshot(document) for document in (documents or (self.document,))]

    async def propose(self, keys=('1',), document=None):
        document = self.document if document is None else document
        return self.ledger.propose(document['user_id'], document['connection_id'], keys, await self.views(document),
                                   connection_revision=document['revision'], generation=document.get('source_config_revision', 0))

    def args(self, operation, document=None):
        document = self.document if document is None else document
        return {'operation_revision': operation.revision, 'connection_revision': document['revision'],
                'generation': document.get('source_config_revision', 0)}

    async def acquire(self, operation=None):
        operation = await self.propose() if operation is None else operation
        return self.ledger.acquire(1, self.document['connection_id'], operation.operation_id, await self.views(), **self.args(operation))

    def rows(self):
        return {table: self.vault.db.execute(f'SELECT * FROM {table} ORDER BY 1').fetchall() for table in STORAGE_TABLES}

    def restart(self):
        directory = self.vault.directory
        self.vault.close()
        self.vault = self.services.vault = Vault(directory)
        self.ledger = OwnershipLedger(self.vault)

    def assert_read_only_remotes(self):
        self.services.assert_no_writes()

    async def test_proposal_acquisition_and_validation_are_local_only(self):
        original = self.services.current(self.document)
        proposed = await self.propose()
        self.assertEqual(proposed.state, 'proposed')
        self.assertEqual(self.vault.db.execute('SELECT count(*) FROM ownership_claims').fetchone()[0], 0)
        reserved = await self.acquire(proposed)
        self.assertEqual((reserved.state, reserved.revision, reserved.attempted), ('reserved', 1, False))
        self.assertEqual(len(reserved.identities), 2)
        checked = self.ledger.validate(1, self.document['connection_id'], reserved.operation_id, await self.views(), **self.args(reserved))
        self.assertEqual(checked, reserved)
        self.assertFalse(checked.authorizes_remote_writes)
        self.assertEqual(self.services.current(self.document), original)
        self.assert_read_only_remotes()

    async def test_one_entry_in_two_lists_is_one_claim_equal_names_are_distinct(self):
        self.services.rows[self.document['tandoor_token']] = [row(1, [7, 8]), row(2, [7])]
        proposed = await self.propose(('1', '2'))
        reserved = await self.acquire(proposed)
        items = [identity for identity in reserved.identities if identity['kind'] == 'item']
        self.assertEqual({i['entry_id'] for i in items}, {'1', '2'})
        self.assertEqual(len({i['bring_uuid'] for i in items}), 2)
        for identity in items:
            self.assertEqual(identity['bring_uuid'], source_item_uuid(self.document, identity['entry_id']))

    async def test_two_competing_transactions_have_exactly_one_winner(self):
        proposals = [await self.propose(), await self.propose()]
        views = await self.views()
        barrier = threading.Barrier(2)
        def compete(proposal):
            vault = Vault(self.vault.directory)
            try:
                barrier.wait(timeout=10)
                try:
                    result = OwnershipLedger(vault).acquire(1, self.document['connection_id'], proposal.operation_id,
                                                           views, **self.args(proposal))
                    return result.state
                except LedgerError as error:
                    return str(error)
            finally:
                vault.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            result = await asyncio.to_thread(lambda: list(pool.map(compete, proposals)))
        self.assertCountEqual(result, ['reserved', 'ledger_claim_conflict'])
        operations, claims = storage.validate_storage(self.vault)
        self.assertEqual(sorted(value['state'] for value in operations.values()), ['proposed', 'reserved'])
        self.assertEqual(len(claims), 2)

    async def test_competing_destination_only_claims_are_exclusive(self):
        first = await self.propose(())
        second = await self.propose(())
        await self.acquire(first)
        with self.assertRaisesRegex(LedgerError, 'ledger_claim_conflict'):
            await self.acquire(second)
        self.assertEqual(self.vault.db.execute('SELECT count(*) FROM ownership_claims').fetchone()[0], 1)

    async def test_cross_user_shared_claim_cannot_reuse_disconnected_item(self):
        first = await self.acquire()
        self.vault.delete_connection(1, self.document['connection_id'])
        other = self.services.create(2, owner=2, source=8, mode='shared', origin='https://TANDOOR.invalid:443')
        proposal = await self.propose(document=other)
        before = self.rows()
        with self.assertRaisesRegex(LedgerError, 'ledger_claim_conflict'):
            self.ledger.acquire(2, other['connection_id'], proposal.operation_id, await self.views(other), **self.args(proposal, other))
        self.assertEqual(self.rows(), before)
        self.assertEqual(self.ledger.inspect(1, self.document['connection_id'], first.operation_id), first)

    async def test_global_canonical_destination_protection_survives_disconnect_and_new_account(self):
        # A production disconnect is intentionally not ledger-aware yet.
        identifier = str(uuid.uuid4())
        self.vault.delete_connection(1, self.document['connection_id'])
        self.document = self.services.create(bring_list_uuid=identifier)
        await self.acquire()
        self.vault.delete_connection(1, self.document['connection_id'])
        other = self.services.create(2, owner=2, origin='https://other.invalid', bring_list_uuid=identifier.upper())
        proposal = await self.propose(document=other)
        with self.assertRaisesRegex(LedgerError, 'ledger_claim_conflict'):
            self.ledger.acquire(2, other['connection_id'], proposal.operation_id, await self.views(other), **self.args(proposal, other))

    async def test_different_origins_keep_equal_entry_ids_independent(self):
        await self.acquire()
        other = self.services.create(2, owner=2, origin='https://other.invalid')
        proposal = await self.propose(document=other)
        acquired = self.ledger.acquire(2, other['connection_id'], proposal.operation_id, await self.views(other), **self.args(proposal, other))
        self.assertEqual(acquired.state, 'reserved')
        self.assertEqual(self.vault.db.execute('SELECT count(*) FROM ownership_claims').fetchone()[0], 4)

    async def test_existing_mapping_is_retained_with_exact_legacy_uuid(self):
        self.document = self.services.link(self.document)
        # A missing/review flag is not needed for this ordinary retained baseline.
        current = self.services.current(self.document)
        current['links']['1'].pop('review_reason')
        self.vault.save_connection(1, current['connection_id'], current)
        self.document = self.services.current(current)
        claims, operations = self.ledger.inspect_retained(1, current['connection_id'])
        self.assertEqual(len(claims), 1)
        self.assertEqual(operations, ())
        reserved = await self.acquire()
        item = next(i for i in reserved.identities if i['kind'] == 'item')
        self.assertEqual(item['basis'], 'mapping')
        self.assertEqual(item['bring_uuid'], source_item_uuid(current, '1'))

    async def test_archive_cannot_be_reacquired_even_by_its_owner(self):
        self.vault.delete_connection(1, self.document['connection_id'])
        self.document = self.services.link(self.services.create(expanded=True), archived=True)
        before = self.rows()
        with self.assertRaisesRegex(LedgerError, 'ledger_archive_protected'):
            await self.propose()
        self.assertEqual(self.rows(), before)
        self.assertTrue(self.services.current(self.document)['links']['1']['resolved'])

    async def test_reconciliation_approval_attempt_expiry_and_invalidation_block_acquisition(self):
        for changes in ({}, {'attempted': True}, {'expired': True}, {'invalidated': True}):
            self.document = self.services.pending(self.document, **changes)
            with self.assertRaisesRegex(LedgerError, 'ledger_reconciliation_uncertain'):
                await self.propose()
            current = self.services.current(self.document)
            current.pop('reconciliation')
            self.vault.save_connection(1, current['connection_id'], current)
            self.document = self.services.current(current)
        self.assertEqual(self.vault.db.execute('SELECT count(*) FROM ownership_operations').fetchone()[0], 0)

    async def test_current_legacy_mapping_change_after_proposal_invalidates_without_backfill(self):
        proposal = await self.propose()
        self.document = self.services.link(self.document)
        before = self.rows()
        with self.assertRaisesRegex(LedgerError, 'ledger_stale'):
            await self.acquire(proposal)
        self.assertEqual(self.rows(), before)

    async def test_same_revision_document_change_and_invalid_generation_cannot_acquire(self):
        proposal = await self.propose()
        views = await self.views()
        for generation in (True, -1, 1, 9223372036854775808):
            with self.assertRaisesRegex(LedgerError, 'ledger_stale'):
                self.ledger.acquire(1, self.document['connection_id'], proposal.operation_id, views,
                                    operation_revision=0, connection_revision=0, generation=generation)
        current = self.services.current(self.document)
        current['last_success'] = 42
        self.vault.db.execute('UPDATE connections SET ciphertext=? WHERE id=?',
                              (self.vault._encrypt(current), current['connection_id']))
        with self.assertRaisesRegex(LedgerError, 'ledger_stale'):
            await self.acquire(proposal)

    async def test_changed_catalog_and_destination_conflict_roll_back_entire_bundle(self):
        proposal = await self.propose()
        other = self.services.create(2, owner=2, origin='https://other.invalid')
        before = self.rows()
        with self.assertRaisesRegex(LedgerError, 'ledger_stale_catalog'):
            await self.acquire(proposal)
        self.assertEqual(self.rows(), before)
        self.vault.delete_connection(2, other['connection_id'])
        destination = await self.propose(())
        bundle = await self.propose()
        await self.acquire(destination)
        before = self.rows()
        with self.assertRaisesRegex(LedgerError, 'ledger_claim_conflict'):
            await self.acquire(bundle)
        self.assertEqual(self.rows(), before)

    async def test_foreign_archived_identity_remains_protected_without_ledger_backfill(self):
        other = self.services.link(self.services.create(2, owner=2, source=8, expanded=True, restored=True), archived=True)
        claims, operations = self.ledger.inspect_retained(2, other['connection_id'])
        self.assertEqual((claims[0].basis, claims[0].state), ('archive', evidence.ClaimState.RETAINED))
        self.assertEqual(operations, ())
        before = self.rows()
        with self.assertRaisesRegex(LedgerError, 'ledger_activation_guard'):
            await self.propose()
        self.assertEqual(self.rows(), before)

    async def test_foreign_mapping_or_archival_added_after_proposal_is_not_ignored(self):
        proposal = await self.propose()
        other = self.services.create(2, owner=2, source=8)
        # Synthetic historical conflict, never a production guard bypass.
        current = self.services.current(other)
        current['links']['1'] = deepcopy(state()['links']['1'])
        self.vault.save_connection(2, current['connection_id'], current)
        views = await self.views(self.document, current)
        before = self.rows()
        with self.assertRaisesRegex(LedgerError, 'ledger_activation_guard|ledger_evidence_unverified'):
            self.ledger.acquire(1, self.document['connection_id'], proposal.operation_id, views, **self.args(proposal))
        self.assertEqual(self.rows(), before)

    async def test_source_generation_and_change_restore_cannot_reuse_proposal(self):
        proposal = await self.propose()
        current = self.vault.configure_sources(1, self.document['connection_id'], 0, SourceSelection((7, 8)), {'7': 'A', '8': 'B'})
        current = self.vault.configure_sources(1, current['connection_id'], current['revision'], SourceSelection((7,)), {'7': 'A'})
        self.document = current
        with self.assertRaisesRegex(LedgerError, 'ledger_stale'):
            await self.acquire(proposal)
        self.assertEqual(self.ledger.inspect(1, current['connection_id'], proposal.operation_id).state, 'proposed')

    async def test_stale_operation_revision_rejects_repeated_acquire_or_attempt(self):
        proposal = await self.propose()
        reserved = await self.acquire(proposal)
        with self.assertRaisesRegex(LedgerError, 'ledger_stale_operation'):
            await self.acquire(proposal)
        attempted = self.ledger.mark_attempted(1, self.document['connection_id'], reserved.operation_id, await self.views(), **self.args(reserved))
        with self.assertRaisesRegex(LedgerError, 'ledger_stale_operation'):
            self.ledger.mark_attempted(1, self.document['connection_id'], reserved.operation_id, await self.views(), **self.args(reserved))
        self.assertTrue(attempted.attempted)

    async def test_expired_or_clock_reversed_proposal_never_acquires_or_auto_releases(self):
        proposal = await self.propose()
        for now in (time.time() + 600, 0, float('nan')):
            with patch.object(storage, '_now', return_value=now), self.assertRaises(LedgerError):
                await self.acquire(proposal)
        self.assertEqual(self.ledger.inspect(1, self.document['connection_id'], proposal.operation_id).state, 'proposed')
        abandoned = self.ledger.abandon(1, self.document['connection_id'], proposal.operation_id, operation_revision=0)
        self.assertEqual(abandoned.state, 'abandoned')
        with self.assertRaisesRegex(LedgerError, 'ledger_transition_invalid'):
            await self.acquire(abandoned)

    async def test_abandoning_unacquired_proposal_never_removes_existing_mapping(self):
        self.document = self.services.link(self.document)
        proposal = await self.propose()
        before = self.services.current(self.document)
        self.ledger.abandon(1, self.document['connection_id'], proposal.operation_id, operation_revision=0)
        self.assertEqual(self.services.current(self.document), before)
        self.assertEqual(len(self.ledger.inspect_retained(1, self.document['connection_id'])[0]), 1)

    async def test_reserved_attempted_uncertain_and_completed_holds_are_never_abandoned(self):
        reserved = await self.acquire()
        with self.assertRaisesRegex(LedgerError, 'ledger_release_prohibited'):
            self.ledger.abandon(1, self.document['connection_id'], reserved.operation_id, operation_revision=1)
        attempted = self.ledger.mark_attempted(1, self.document['connection_id'], reserved.operation_id, await self.views(), **self.args(reserved))
        uncertain = self.ledger.mark_uncertain(1, self.document['connection_id'], attempted.operation_id, operation_revision=2)
        completed = self.ledger.complete_local(1, self.document['connection_id'], uncertain.operation_id, await self.views(),
                                              **self.args(uncertain), verification_digest=hashlib.sha256(b'synthetic receipt').hexdigest())
        self.assertEqual((completed.state, completed.revision, completed.attempted), ('completed', 4, True))
        with self.assertRaisesRegex(LedgerError, 'ledger_release_prohibited'):
            self.ledger.abandon(1, self.document['connection_id'], completed.operation_id, operation_revision=4)
        self.assertFalse(completed.authorizes_remote_writes)
        self.assertEqual(len(storage.validate_storage(self.vault)[1]), 2)
        self.assert_read_only_remotes()

    async def test_invalidation_is_persisted_without_releasing_reserved_identities(self):
        reserved = await self.acquire()
        invalidated = self.ledger.invalidate(1, self.document['connection_id'], reserved.operation_id, operation_revision=1)
        self.assertEqual(invalidated.state, 'invalidated')
        self.restart()
        self.assertEqual(self.ledger.inspect(1, self.document['connection_id'], invalidated.operation_id), invalidated)
        with self.assertRaisesRegex(LedgerError, 'ledger_transition_invalid'):
            self.ledger.mark_attempted(1, self.document['connection_id'], invalidated.operation_id, await self.views(), **self.args(invalidated))
        self.assertEqual(len(storage.validate_storage(self.vault)[1]), 2)

    async def test_restart_preserves_reserved_and_never_refreshes_its_deadline(self):
        reserved = await self.acquire()
        before = self.rows()
        self.restart()
        self.assertEqual(self.rows(), before)
        self.assertEqual(self.ledger.inspect(1, self.document['connection_id'], reserved.operation_id), reserved)
        with patch.object(storage, '_now', return_value=time.time() + 600), self.assertRaisesRegex(LedgerError, 'ledger_expired'):
            self.ledger.validate(1, self.document['connection_id'], reserved.operation_id, await self.views(), **self.args(reserved))
        self.assertEqual(self.rows(), before)

    async def test_attempted_and_uncertain_survive_restart_no_retry_is_possible(self):
        reserved = await self.acquire()
        attempted = self.ledger.mark_attempted(1, self.document['connection_id'], reserved.operation_id, await self.views(), **self.args(reserved))
        self.restart()
        self.assertEqual(self.ledger.inspect(1, self.document['connection_id'], attempted.operation_id), attempted)
        with self.assertRaisesRegex(LedgerError, 'ledger_transition_invalid'):
            self.ledger.mark_attempted(1, self.document['connection_id'], attempted.operation_id, await self.views(), **self.args(attempted))
        uncertain = self.ledger.mark_uncertain(1, self.document['connection_id'], attempted.operation_id, operation_revision=2)
        self.restart()
        self.assertEqual(self.ledger.inspect(1, self.document['connection_id'], uncertain.operation_id), uncertain)

    async def test_uncertainty_can_be_recorded_after_disconnect_without_recreating_connection(self):
        reserved = await self.acquire()
        attempted = self.ledger.mark_attempted(1, self.document['connection_id'], reserved.operation_id, await self.views(), **self.args(reserved))
        self.vault.delete_connection(1, self.document['connection_id'])
        uncertain = self.ledger.mark_uncertain(1, self.document['connection_id'], attempted.operation_id, operation_revision=2)
        self.restart()
        self.assertEqual(self.vault.connection_refs(), [])
        self.assertEqual(self.ledger.inspect(1, self.document['connection_id'], uncertain.operation_id), uncertain)
        with self.assertRaisesRegex(LedgerError, 'ledger_stale'):
            self.ledger.complete_local(1, self.document['connection_id'], uncertain.operation_id, [], **self.args(uncertain), verification_digest='a' * 64)

    async def test_mid_acquisition_exception_rolls_back_all_partial_claims(self):
        proposal = await self.propose()
        views = await self.views()
        before = self.rows()
        encrypt = self.vault._encrypt
        count = 0
        def fail(value):
            nonlocal count
            count += 1
            if count == 2:
                raise RuntimeError('injected synthetic failure')
            return encrypt(value)
        with patch.object(self.vault, '_encrypt', side_effect=fail), self.assertRaisesRegex(LedgerError, 'ledger_unavailable'):
            self.ledger.acquire(1, self.document['connection_id'], proposal.operation_id, views, **self.args(proposal))
        self.assertEqual(self.rows(), before)
        self.assertEqual((await self.acquire(proposal)).state, 'reserved')

    async def test_process_exit_during_and_after_acquisition_and_attempt_preserves_uncertainty(self):
        proposal = await self.propose()
        script = '''
import os,sys,socket
sys.path.insert(0,'tests')
from unittest.mock import patch
from selfservice.vault import Vault
from selfservice.ledger import OwnershipLedger
from test_ledger import synthetic_snapshot
v=Vault(sys.argv[1]); l=OwnershipLedger(v); cid=sys.argv[2]; oid=sys.argv[3]; action=sys.argv[4]
doc=v.get_connection(1,cid); args={'connection_revision':0,'generation':0}
view=[synthetic_snapshot(v,doc)]
if action.endswith('crash'):
    def crash(*a,**k): os._exit(72)
    l._update=crash
with patch.object(socket.socket,'connect',side_effect=AssertionError('No remote calls')):
    if action.startswith('acquire'): l.acquire(1,cid,oid,view,operation_revision=0,**args)
    elif action.startswith('attempt'): l.mark_attempted(1,cid,oid,view,operation_revision=1,**args)
    else: l.mark_uncertain(1,cid,oid,operation_revision=2)
os._exit(73)
'''
        for action, expected, code in (('acquire_crash', 'proposed', 72), ('acquire_commit', 'reserved', 73),
                                       ('attempt_crash', 'reserved', 72), ('attempt_commit', 'attempted', 73),
                                       ('uncertain_commit', 'uncertain', 73)):
            with self.subTest(action=action):
                result = await asyncio.to_thread(subprocess.run, [sys.executable, '-c', script,
                    str(self.vault.directory), self.document['connection_id'], proposal.operation_id, action],
                    capture_output=True, text=True, timeout=20)
                self.assertEqual(result.returncode, code, result.stderr)
                self.restart()
                operation = self.ledger.inspect(1, self.document['connection_id'], proposal.operation_id)
                self.assertEqual(operation.state, expected)
                self.assertEqual(len(storage.validate_storage(self.vault)[1]), 0 if expected == 'proposed' else 2)

    async def test_concurrent_source_edit_and_disconnect_serialize_but_do_not_consult_ledger(self):
        for action in ('sources', 'disconnect'):
            # Each schedule gets a fresh connection and catalog binding.
            if action == 'disconnect':
                self.vault.delete_connection(1, self.document['connection_id'])
                self.document = self.services.create(bring_list_uuid='new-target', origin='https://new.invalid')
            proposal = await self.propose()
            views = await self.views()
            inside = threading.Event()
            waiting = threading.Event()
            original = OwnershipLedger._evidence
            def held(ledger, *args):
                result = original(ledger, *args)
                inside.set()
                if not waiting.wait(10):
                    raise AssertionError('Writer never reached BEGIN IMMEDIATE')
                return result
            def acquire():
                vault = Vault(self.vault.directory)
                try:
                    with patch.object(OwnershipLedger, '_evidence', held):
                        return OwnershipLedger(vault).acquire(1, self.document['connection_id'], proposal.operation_id,
                                                             views, **self.args(proposal))
                finally:
                    vault.close()
            # Open the other handle before holding the acquisition transaction:
            # startup itself uses BEGIN IMMEDIATE for validation.
            ready = threading.Event()
            def mutate():
                vault = Vault(self.vault.directory)
                ready.set()
                try:
                    if not inside.wait(10):
                        raise AssertionError('Acquisition did not start')
                    vault.db.set_trace_callback(lambda sql: waiting.set() if sql == 'BEGIN IMMEDIATE' else None)
                    if action == 'sources':
                        return vault.configure_sources(1, self.document['connection_id'], 0, SourceSelection((7, 8)), {'7': 'A', '8': 'B'})
                    vault.delete_connection(1, self.document['connection_id'], expected_revision=0)
                finally:
                    vault.close()
            with ThreadPoolExecutor(max_workers=2) as pool:
                mutation = pool.submit(mutate)
                self.assertTrue(await asyncio.to_thread(ready.wait, 10))
                acquisition = pool.submit(acquire)
                reserved = await asyncio.to_thread(acquisition.result, 15)
                updated = await asyncio.to_thread(mutation.result, 15)
            self.assertEqual(reserved.state, 'reserved')
            self.assertEqual(self.ledger.inspect(1, self.document['connection_id'], reserved.operation_id), reserved)
            with self.assertRaisesRegex(LedgerError, 'ledger_stale'):
                self.ledger.validate(1, self.document['connection_id'], reserved.operation_id, [],
                                     **self.args(reserved, updated if action == 'sources' else self.document))

    async def test_corrupt_operation_claim_or_graph_blocks_reads_and_restart(self):
        reserved = await self.acquire()
        original = self.rows()
        operations, claims = storage.validate_storage(self.vault)
        operation = operations[reserved.operation_id]
        index = next(iter(claims))
        for corruption in ('operation_ciphertext', 'owner_index', 'operation_binding', 'operation_revision',
                           'state', 'version', 'claim_ciphertext', 'claim_binding', 'missing_claim', 'duplicate_json'):
            with self.subTest(corruption=corruption):
                if corruption == 'operation_ciphertext':
                    self.vault.db.execute('UPDATE ownership_operations SET ciphertext=?', (b'corrupt',))
                elif corruption == 'owner_index':
                    self.vault.db.execute('UPDATE ownership_operations SET owner_key=?', ('0' * 64,))
                elif corruption == 'operation_revision':
                    self.vault.db.execute('UPDATE ownership_operations SET revision=99')
                elif corruption == 'claim_ciphertext':
                    self.vault.db.execute('UPDATE ownership_claims SET ciphertext=? WHERE identity_key=?', (b'corrupt', index))
                elif corruption == 'claim_binding':
                    self.vault.db.execute('UPDATE ownership_claims SET identity_key=? WHERE identity_key=?', ('0' * 64, index))
                elif corruption == 'missing_claim':
                    self.vault.db.execute('DELETE FROM ownership_claims WHERE identity_key=?', (index,))
                elif corruption == 'duplicate_json':
                    raw = self.vault.key.encrypt(b'{"version":1,"version":1}')
                    self.vault.db.execute('UPDATE ownership_operations SET ciphertext=?', (raw,))
                else:
                    changed = deepcopy(operation)
                    changed[{'operation_binding': 'id', 'state': 'state', 'version': 'version'}[corruption]] = (
                        str(uuid.uuid4()) if corruption == 'operation_binding' else 'unknown' if corruption == 'state' else True)
                    self.vault.db.execute('UPDATE ownership_operations SET ciphertext=?', (self.vault._encrypt(changed),))
                with self.assertRaises(LedgerError):
                    self.ledger.inspect(1, self.document['connection_id'], reserved.operation_id)
                with self.assertRaisesRegex(RuntimeError, 'ledger_corrupt'):
                    Vault(self.vault.directory)
                # Restore only this disposable synthetic DB, never product repair.
                self.vault.db.execute('DELETE FROM ownership_claims')
                self.vault.db.execute('DELETE FROM ownership_operations')
                for table in ('ownership_operations', 'ownership_claims'):
                    marks = ','.join('?' for _ in original[table][0])
                    self.vault.db.executemany(f'INSERT INTO {table} VALUES ({marks})', original[table])

    async def test_invalid_transitions_cannot_complete_or_release_unattempted_holds(self):
        reserved = await self.acquire()
        before = self.rows()
        for digest in (None, '', 'x' * 64, True):
            with self.assertRaisesRegex(LedgerError, 'ledger_verification_invalid'):
                self.ledger.complete_local(1, self.document['connection_id'], reserved.operation_id, [],
                                          **self.args(reserved), verification_digest=digest)
        with self.assertRaisesRegex(LedgerError, 'ledger_transition_invalid'):
            self.ledger.complete_local(1, self.document['connection_id'], reserved.operation_id, [],
                                      **self.args(reserved), verification_digest='a' * 64)
        self.assertEqual(self.rows(), before)

    async def test_commit_failure_rolls_back_reservation_state_and_claims(self):
        proposal = await self.propose()
        views = await self.views()
        before = self.rows()
        db = self.vault.db
        class FailingCommit:
            def __getattr__(self, key):
                return getattr(db, key)
            def execute(self, sql, *args):
                if sql == 'COMMIT':
                    raise sqlite3.OperationalError('injected commit failure')
                return db.execute(sql, *args)
        self.vault.db = FailingCommit()
        try:
            with self.assertRaisesRegex(LedgerError, 'ledger_unavailable'):
                self.ledger.acquire(1, self.document['connection_id'], proposal.operation_id, views, **self.args(proposal))
        finally:
            self.vault.db = db
        self.assertFalse(db.in_transaction)
        self.assertEqual(self.rows(), before)

    async def test_owner_and_identifier_checks_precede_global_scan(self):
        proposal = await self.propose()
        for owner, cid, oid in ((2, self.document['connection_id'], proposal.operation_id),
                                (1, str(uuid.uuid4()), proposal.operation_id),
                                (True, self.document['connection_id'], proposal.operation_id),
                                (1, self.document['connection_id'], 'not-an-id')):
            with patch.object(storage, 'validate_storage', side_effect=AssertionError('unauthorized scan')):
                with self.assertRaisesRegex(LedgerError, '^ledger_unavailable$'):
                    self.ledger.inspect(owner, cid, oid)
        for value in (None, True, 1, '01', '0', '-1', '１', '9' * 30):
            with self.assertRaises(LedgerError):
                await self.propose((value,))

    async def test_encrypted_indexes_and_safe_representations_do_not_expose_identity_or_credentials(self):
        reserved = await self.acquire()
        raw = self.rows()
        for table in ('ownership_operations', 'ownership_claims'):
            for record in raw[table]:
                for value in record:
                    for secret in (self.document['connection_id'], self.document['bring_list_uuid'], self.document['tandoor_token'],
                                   self.document['bring_password'], self.document['bring_email'], 'tandoor.invalid'):
                        self.assertNotIn(secret, str(value))
        self.assertNotIn('tandoor.invalid', repr(reserved))
        self.assertNotIn(reserved.operation_id, repr(reserved))
        indexes = [r[0] for r in raw['ownership_claims']]
        self.assertTrue(all(len(index) == 64 for index in indexes))
        self.assertNotEqual(indexes[0], indexes[1])
        self.assert_read_only_remotes()

    async def test_incomplete_or_stale_c1_snapshots_never_acquire(self):
        proposal = await self.propose()
        before = self.rows()
        with self.assertRaisesRegex(LedgerError, 'ledger_evidence_unverified'):
            self.ledger.acquire(1, self.document['connection_id'], proposal.operation_id, [], **self.args(proposal))
        snapshot = (await self.views())[0]
        with patch('selfservice.ownership._monotonic', return_value=snapshot.started + 61), self.assertRaises(LedgerError):
            self.ledger.acquire(1, self.document['connection_id'], proposal.operation_id, [snapshot], **self.args(proposal))
        self.assertEqual(self.rows(), before)

    async def test_existing_activation_gates_are_not_overridden(self):
        second = self.services.create(2, owner=1, source=8)
        with self.assertRaisesRegex(LedgerError, 'ledger_activation_guard'):
            await self.propose()
        app = {'vault': self.vault, 'connection_locks': {}, 'locks': {}, 'http': None}
        with patch('selfservice.worker.sync_profile', AsyncMock()) as sync:
            await run_cycle(app)
            sync.assert_not_awaited()
        self.assertEqual(self.services.current(second)['pause_reason'], 'phase_a_multiple')
        self.vault.delete_connection(1, second['connection_id'])
        self.document = self.services.current(self.document)
        self.services.create(2, owner=2, source=8, expanded=True, restored=True)
        with self.assertRaisesRegex(LedgerError, 'ledger_activation_guard'):
            await self.propose()

    async def test_single_worker_blocks_legacy_ledger_holds_without_remote_authority(self):
        self.vault.delete_connection(1, self.document['connection_id'])
        self.document = self.services.create(bring_list_uuid='bring-list')
        reserved = await self.acquire()
        token = self.document['tandoor_token']
        FakeSource.rows = deepcopy(self.services.rows[token])
        FakeTarget.items = {}
        FakeTarget.operations = []
        app = {'vault': self.vault, 'connection_locks': {}, 'locks': {}, 'http': None}
        with patch('selfservice.sync.TandoorClient', FakeSource), patch('selfservice.sync.BringClient', FakeTarget), \
                patch.object(OwnershipLedger, 'validate', side_effect=AssertionError('worker not integrated')):
            await run_cycle(app)
        self.assertEqual(FakeTarget.items, {})
        self.assertEqual(FakeTarget.operations, [])
        self.assertEqual(self.services.current(self.document)['last_error'], 'ownership_conflict')
        self.assertEqual(self.ledger.inspect(1, self.document['connection_id'], reserved.operation_id), reserved)
        with self.assertRaisesRegex(LedgerError, 'ledger_stale'):
            self.ledger.validate(1, self.document['connection_id'], reserved.operation_id, await self.views(),
                                 **self.args(reserved, self.services.current(self.document)))


class LedgerStartupTests(unittest.TestCase):
    def test_fresh_installation_creates_verified_empty_ledger(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch('socket.socket.connect', side_effect=AssertionError('offline initialization')):
                vault = Vault(directory)
            try:
                self.assertEqual(vault.db.execute('PRAGMA user_version').fetchone()[0], STORAGE_VERSION)
                self.assertEqual(storage.validate_storage(vault), ({}, {}))
            finally:
                vault.close()

    def test_unexpected_ledger_tables_indexes_triggers_and_columns_fail_closed(self):
        definitions = (
            'CREATE TABLE unexpected (id TEXT)',
            'DROP TABLE ownership_claims',
            'DROP INDEX ownership_operations_owner',
            'CREATE INDEX surprise ON ownership_claims(operation_id)',
            'ALTER TABLE ownership_claims ADD COLUMN unexpected TEXT',
            'CREATE TRIGGER surprise AFTER DELETE ON ownership_claims BEGIN DELETE FROM ownership_operations; END',
            'CREATE VIEW surprise AS SELECT * FROM ownership_claims',
        )
        for statement in definitions:
            with self.subTest(statement=statement), tempfile.TemporaryDirectory() as directory:
                vault = Vault(directory)
                key = vault.key_bytes
                vault.db.execute(statement)
                vault.close()
                with self.assertRaisesRegex(RuntimeError, 'schema|layout'):
                    Vault(directory)
                self.assertEqual(Path(directory, 'vault.key').read_bytes(), key)

    def test_missing_key_or_database_never_initializes_replacement_after_upgrade(self):
        for name in ('vault.key', 'profiles.sqlite3'):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                vault = Vault(directory)
                vault.close()
                Path(directory, name).unlink()
                with self.assertRaisesRegex(RuntimeError, 'missing'):
                    Vault(directory)
                self.assertFalse(Path(directory, name).exists())

    def test_replaced_ledger_indexes_and_modified_ddl_fail_closed(self):
        for definition in (
            'CREATE UNIQUE INDEX ownership_operations_owner ON ownership_operations(owner_key)',
            'CREATE INDEX ownership_operations_owner ON ownership_operations(owner_key COLLATE NOCASE)',
            'CREATE INDEX ownership_operations_owner ON ownership_operations(owner_key) WHERE revision=0',
        ):
            with self.subTest(definition=definition), tempfile.TemporaryDirectory() as directory:
                vault = Vault(directory)
                vault.db.execute('DROP INDEX ownership_operations_owner')
                vault.db.execute(definition)
                vault.close()
                with self.assertRaisesRegex(RuntimeError, 'layout'):
                    Vault(directory)
