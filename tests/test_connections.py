"""Offline encrypted storage, ownership, lifecycle and worker regressions."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import AsyncMock, patch
import uuid

from cryptography.fernet import Fernet

from selfservice.connections import ConnectionConflict
from selfservice.vault import STORAGE_VERSION, Vault
from selfservice.worker import run_cycle
from selfservice.sync import item_uuid, sync_profile
from test_service import profile, entry, FakeSource, FakeTarget


def state(uid=1, **changes):
    value = {**profile(), 'user_id': uid, 'list_id': uid + 6, 'bring_list_uuid': f'destination-{uid}',
             'last_error': 'sync_warning', 'last_success': 1234.5, 'warnings': ['retain warning'],
             'tandoor_list_name': 'Weekly food', 'bring_list_name': 'Family list',
             'links': {'1': {'t': {'name': 'Milk', 'spec': '2 l', 'checked': False},
                             'b': {'name': 'Milk', 'spec': '2 l', 'status': 'purchase'},
                             'missing': 2, 'missing_since': 1000.25, 'notice': 'Existing conflict'}}}
    value.update(changes)
    if uid != 1 and 'links' not in changes:
        value['links'] = {str(uid): value['links']['1']}
    return value


def legacy(directory, documents, *, key=None):
    """The exact pre-Phase-A table format, without running the new writer."""
    key = key or Fernet.generate_key()
    path = Path(directory)
    (path / 'vault.key').write_bytes(key)
    (path / 'vault.key').chmod(0o600)
    db = sqlite3.connect(path / 'profiles.sqlite3')
    db.execute('CREATE TABLE profiles (uid INTEGER PRIMARY KEY, ciphertext BLOB NOT NULL)')
    cipher = Fernet(key)
    rows = [(uid, cipher.encrypt(json.dumps(p, ensure_ascii=False).encode())) for uid, p in documents]
    db.executemany('INSERT INTO profiles VALUES (?,?)', rows)
    db.commit()
    db.close()
    return key, rows


class StorageVersionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)

    def open(self):
        vault = Vault(self.directory)
        self.addCleanup(vault.close)
        return vault

    def test_previous_beta_volume_is_rejected_without_modifying_it(self):
        vault = Vault(self.directory)
        vault.put(state())
        vault.db.execute('PRAGMA user_version=4')
        vault.close()
        before = {p.name: p.read_bytes() for p in self.directory.iterdir()}
        with patch('socket.socket.connect', side_effect=AssertionError('Startup must be offline')):
            with self.assertRaisesRegex(RuntimeError, 'clean installation on a new data volume'):
                Vault(self.directory)
        self.assertEqual({p.name: p.read_bytes() for p in self.directory.iterdir()}, before)

    def test_multiple_users_and_restarts_keep_exact_encrypted_state(self):
        originals = [(i, state(i)) for i in (1, 2, 3)]
        first = Vault(self.directory)
        for _, original in originals:
            first.put(original)
        key, ids = first.key_bytes, first.connection_refs()
        ciphertext = first.db.execute('SELECT * FROM connections ORDER BY id').fetchall()
        first.close()
        second = self.open()
        self.assertEqual(second.key_bytes, key)
        self.assertEqual(second.connection_refs(), ids)
        self.assertEqual(second.db.execute('SELECT * FROM connections ORDER BY id').fetchall(), ciphertext)
        for uid, original in originals:
            self.assertEqual(second.get(uid), original)

    def test_corrupt_document_version_owner_and_baseline_fail_closed(self):
        for changes in ({'schema': 99}, {'schema': True}, {'user_id': 2}, {'user_id': True},
                        {'links': {'1': {'t': {}}}}, {'last_success': float('nan')}):
            with self.subTest(changes=changes), tempfile.TemporaryDirectory() as directory:
                vault = Vault(directory)
                vault.put(state())
                uid, cid = vault.connection_refs()[0]
                corrupt = {**vault.get_connection(uid, cid), **changes}
                encrypted = vault.key.encrypt(json.dumps(corrupt).encode())
                vault.db.execute('UPDATE connections SET ciphertext=? WHERE id=?', (encrypted, cid))
                vault.close()
                with self.assertRaisesRegex(RuntimeError, 'corrupt'):
                    Vault(directory)

    def test_missing_key_and_wrong_key_never_generate_a_replacement(self):
        vault = Vault(self.directory)
        vault.put(state())
        original_key = vault.key_bytes
        vault.close()
        keyfile = self.directory / 'vault.key'
        keyfile.unlink()
        with self.assertRaisesRegex(RuntimeError, 'missing'):
            Vault(self.directory)
        self.assertFalse(keyfile.exists())
        wrong_key = Fernet.generate_key()
        keyfile.write_bytes(wrong_key)
        keyfile.chmod(0o600)
        with self.assertRaisesRegex(RuntimeError, 'corrupt'):
            Vault(self.directory)
        self.assertEqual(keyfile.read_bytes(), wrong_key)
        keyfile.write_bytes(original_key)
        self.assertEqual(self.open().get(1), state())

    def test_orphaned_sidecar_also_prevents_new_key_generation(self):
        (self.directory / 'profiles.sqlite3-wal').write_bytes(b'existing state')
        with self.assertRaisesRegex(RuntimeError, 'missing'):
            Vault(self.directory)
        self.assertFalse((self.directory / 'vault.key').exists())

class ConnectionStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.vault = Vault(self.temp.name)
        self.addCleanup(self.vault.close)

    def create(self, uid=1, **changes):
        return self.vault.create_connection(uid, {**state(uid, **changes), 'schema': 2})

    def test_independent_records_are_deep_copies_with_stable_identity(self):
        first = self.create()
        second = self.create(list_id=8, bring_list_uuid='independent-destination', links={'2': state()['links']['1']})
        first['links']['1']['notice'] = 'only first'
        first['last_error'] = 'sync_failed'
        first['warnings'] = ['only first warning']
        self.vault.save_connection(1, first['connection_id'], first)
        stored = self.vault.list_connections(1)
        self.assertEqual(len(stored), 2)
        self.assertEqual(self.vault.get_connection(1, first['connection_id'])['revision'], 1)
        self.assertEqual(self.vault.get_connection(1, second['connection_id']), second)
        fresh = self.vault.get_connection(1, first['connection_id'])
        fresh['links'].clear()
        self.assertTrue(self.vault.get_connection(1, first['connection_id'])['links'])
        for operation in (lambda: self.vault.get(1), lambda: self.vault.put(state()), lambda: self.vault.delete(1)):
            with self.assertRaises(RuntimeError):
                operation()
        self.assertEqual(len(self.vault.list_connections(1)), 2)

    def test_identifier_alone_never_authorizes_read_write_or_delete(self):
        first = self.create()
        cid = first['connection_id']
        self.assertIsNone(self.vault.get_connection(2, cid))
        self.assertEqual(self.vault.list_connections(2), [])
        with self.assertRaises(PermissionError):
            self.vault.save_connection(2, cid, first)
        self.vault.delete_connection(2, cid)
        self.assertEqual(self.vault.get_connection(1, cid), first)
        with self.assertRaises(PermissionError):
            self.vault.create_connection(2, {**state(), 'schema': 2})
        with self.assertRaises(ValueError):
            self.vault.list_connections(True)

    def test_duplicate_connection_id_is_rejected_without_overwriting(self):
        first = self.create()
        with patch('selfservice.vault.uuid.uuid4', return_value=uuid.UUID(first['connection_id'])), \
                self.assertRaisesRegex(ConnectionConflict, 'duplicate_connection'):
            self.vault.create_connection(2, {**state(2), 'schema': 2})
        self.assertEqual(self.vault.get_connection(1, first['connection_id']), first)

    def test_duplicate_source_and_global_destination_are_rejected(self):
        self.create()
        with self.assertRaisesRegex(ConnectionConflict, 'duplicate_source'):
            self.create(bring_list_uuid='other')
        with self.assertRaisesRegex(ConnectionConflict, 'destination_in_use'):
            self.create(2, bring_list_uuid='destination-1', bring_email='another-account@example.invalid')
        with self.assertRaisesRegex(ConnectionConflict, 'duplicate_source'):
            self.create(tandoor_url='https://TANDOOR.invalid:443', bring_list_uuid='other')
        self.assertEqual(len(self.vault.connection_refs()), 1)

    def test_uuid_aliases_cannot_bypass_global_destination_reservation(self):
        destination = str(uuid.uuid4())
        self.create(bring_list_uuid=destination)
        with self.assertRaisesRegex(ConnectionConflict, 'destination_in_use'):
            self.create(2, bring_list_uuid=destination.upper())

    def test_known_entry_overlap_is_rejected_even_for_different_source_lists(self):
        original = self.create()
        with self.assertRaisesRegex(ConnectionConflict, 'entry_in_use'):
            self.create(2, links=original['links'])
        self.assertEqual(len(self.vault.connection_refs()), 1)

    def test_shared_exclusivity_and_separate_own_scopes(self):
        self.create(mode='own')
        self.create(2, list_id=7, mode='own')
        with self.assertRaisesRegex(ConnectionConflict, 'list_in_use'):
            self.create(3, list_id=7, mode='shared')
        self.create(list_id=10, mode='shared', bring_list_uuid='shared', links={})
        with self.assertRaisesRegex(ConnectionConflict, 'list_in_use'):
            self.create(4, list_id=10, mode='own')

    def test_optimistic_revision_and_deleted_connection_cannot_be_resurrected(self):
        current = self.create()
        cid = current['connection_id']
        stale = deepcopy(current)
        current['last_error'] = ''
        self.vault.save_connection(1, cid, current)
        with self.assertRaisesRegex(ConnectionConflict, 'stale_connection'):
            self.vault.save_connection(1, cid, stale)
        self.assertEqual(stale['revision'], 0)
        self.assertEqual(self.vault.get_connection(1, cid), current)
        self.vault.delete_connection(1, cid)
        with self.assertRaises(RuntimeError):
            self.vault.save_connection(1, cid, current)
        self.assertEqual(self.vault.connection_refs(), [])

    def test_scope_and_identity_are_immutable_on_worker_saves(self):
        first = self.create()
        for field, value in (('user_id', 2), ('connection_id', str(uuid.uuid4())), ('list_id', 8),
                             ('bring_list_uuid', 'changed'), ('mode', 'own'), ('tandoor_url', 'https://other.invalid'),
                             ('tandoor_token', 'changed-token'), ('bring_email', 'changed@example.invalid'),
                             ('bring_password', 'changed-password')):
            with self.subTest(field=field), self.assertRaises((PermissionError, ConnectionConflict)):
                self.vault.save_connection(1, first['connection_id'], {**first, field: value})
        self.assertEqual(self.vault.get_connection(1, first['connection_id']), first)

    def test_ciphertext_is_bound_to_owner_identifier_and_revision_at_startup(self):
        first = self.create()
        for column, value in (('uid', 2), ('id', str(uuid.uuid4())), ('revision', 10), ('ciphertext', b'tampered')):
            with self.subTest(column=column):
                old = self.vault.db.execute(f'SELECT {column} FROM connections').fetchone()[0]
                self.vault.db.execute(f'UPDATE connections SET {column}=?', (value,))
                with self.assertRaisesRegex(RuntimeError, 'corrupt'):
                    Vault(self.temp.name)
                self.vault.db.execute(f'UPDATE connections SET {column}=?', (old,))
        self.assertEqual(self.vault.get_connection(1, first['connection_id']), first)

    def test_concurrent_database_clients_cannot_claim_the_same_destination(self):
        ready = threading.Barrier(2)
        def create(uid):
            other = Vault(self.temp.name)
            try:
                ready.wait(timeout=10)
                try:
                    other.create_connection(uid, {**state(uid, bring_list_uuid='shared-destination'), 'schema': 2})
                    return 'created'
                except ConnectionConflict as error:
                    return error.key
            finally:
                other.close()
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(create, (1, 2)))
        self.assertCountEqual(results, ['created', 'destination_in_use'])
        self.assertEqual(len(self.vault.connection_refs()), 1)


class WorkerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.vault = Vault(self.temp.name)
        self.addCleanup(self.vault.close)
        self.app = {'vault': self.vault, 'locks': {}, 'connection_locks': {}, 'http': object()}

    def create(self, uid, **changes):
        return self.vault.create_connection(uid, {**state(uid, **changes), 'schema': 2})

    async def test_failures_credentials_mappings_and_status_are_independent(self):
        first = self.create(1)
        second = self.create(2, tandoor_token='second-user-token', bring_password='second-user-password')
        calls = []
        async def sync(document, session, save, **kwargs):
            calls.append((document['user_id'], document['tandoor_token'], document['bring_password']))
            if document['user_id'] == 1:
                document['links']['1']['notice'] = 'only first changed'
                save(document)
                raise RuntimeError('secret-that-must-not-be-logged')
            self.assertEqual(document['links'], second['links'])
            document.update(last_error='', last_success=2000)
            save(document)
        with patch('selfservice.worker.sync_profile', sync), self.assertLogs('selfservice', level='WARNING') as logs:
            await run_cycle(self.app)
        self.assertEqual(calls, [(1, first['tandoor_token'], first['bring_password']), (2, 'second-user-token', 'second-user-password')])
        self.assertNotIn('secret-that-must-not-be-logged', str(logs.output))
        self.assertEqual(self.vault.get(1)['last_error'], 'sync_failed')
        self.assertEqual(self.vault.get(2)['last_error'], '')
        self.assertEqual(self.vault.get(2)['last_success'], 2000)
        self.assertEqual(self.vault.get(2)['warnings'], second['warnings'])
        self.assertEqual(self.vault.get(2)['links'], second['links'])

    async def test_overlapping_cycles_do_not_process_one_connection_concurrently(self):
        self.create(1)
        entered, release = asyncio.Event(), asyncio.Event()
        calls = []
        async def sync(document, session, save, **kwargs):
            calls.append(document['connection_id'])
            entered.set()
            await release.wait()
        with patch('selfservice.worker.sync_profile', sync):
            task = asyncio.create_task(run_cycle(self.app))
            await entered.wait()
            await run_cycle(self.app)
            release.set()
            await task
        self.assertEqual(len(calls), 1)

    async def test_phase_a_multiple_owner_connections_do_not_make_api_calls(self):
        first = self.create(1)
        self.create(1, list_id=8, bring_list_uuid='second-list', links={})
        healthy = self.create(2, list_id=9)
        sync = AsyncMock()
        with patch('selfservice.worker.sync_profile', sync):
            await run_cycle(self.app)
        sync.assert_awaited_once()
        self.assertEqual(sync.await_args.args[0]['connection_id'], healthy['connection_id'])
        self.assertEqual(self.vault.get_connection(1, first['connection_id'])['pause_reason'], 'phase_a_multiple')

    async def test_deleted_while_waiting_for_owner_lock_is_skipped(self):
        record = self.create(1)
        lock = self.app['locks'].setdefault(1, asyncio.Lock())
        await lock.acquire()
        sync = AsyncMock()
        with patch('selfservice.worker.sync_profile', sync):
            task = asyncio.create_task(run_cycle(self.app))
            await asyncio.sleep(0)
            self.vault.delete_connection(1, record['connection_id'])
            lock.release()
            await task
        sync.assert_not_awaited()
        self.assertEqual(self.app['connection_locks'], {})

    async def test_reopened_connection_is_processed_once_without_duplicate_remote_additions(self):
        self.vault.close()
        with tempfile.TemporaryDirectory() as directory:
            original = state(links={}, last_error='', warnings=[])
            identifier = item_uuid(original, '1')
            original['links'] = {'1': {'t': {'name': 'Milk', 'spec': '2 l', 'checked': False},
                                       'b': {'name': 'Milk', 'spec': '2 l', 'status': 'purchase'}, 'missing': 0}}
            seed = Vault(directory)
            seed.put(original)
            seed.close()
            reopened = Vault(directory)
            try:
                self.app['vault'] = reopened
                FakeSource.rows = [entry()]
                FakeTarget.items = {identifier: {'name': 'Milk', 'spec': '2 l', 'status': 'purchase'}}
                FakeTarget.operations = []
                with patch('selfservice.sync.TandoorClient', FakeSource), patch('selfservice.sync.BringClient', FakeTarget), \
                        patch('selfservice.worker.sync_profile', wraps=sync_profile) as sync:
                    await run_cycle(self.app)
                    sync.assert_awaited_once()
                self.assertEqual(FakeTarget.operations, [])
                self.assertEqual(len(reopened.connection_refs()), 1)
                self.assertEqual(reopened.get(1)['links'], original['links'])
            finally:
                reopened.close()

    async def test_unreadable_state_blocks_unknown_global_ownership_without_api_calls(self):
        self.create(1)
        self.create(2)
        self.vault.db.execute('UPDATE connections SET ciphertext=? WHERE uid=1', (b'corrupt',))
        sync = AsyncMock()
        with patch('selfservice.worker.sync_profile', sync), self.assertLogs('selfservice', level='WARNING'):
            await run_cycle(self.app)
        sync.assert_not_awaited()

    async def test_worker_reuses_only_unchanged_ciphertext_without_quadratic_decryption(self):
        count = 20
        for uid in range(1, count + 1):
            self.create(uid)
        async def sync(document, session, save, **kwargs):
            document['last_error'] = ''
            save(document)
        with patch.object(self.vault, '_decrypt', wraps=self.vault._decrypt) as decrypt, \
                patch('selfservice.worker.sync_profile', wraps=sync) as reconcile:
            await run_cycle(self.app)
        self.assertEqual(reconcile.await_count, count)
        # Include state saves/revalidation, not just a no-op worker benchmark.
        self.assertLessEqual(decrypt.call_count, 4 * count)

    async def test_connection_deleted_during_previous_sync_is_not_resurrected(self):
        self.create(1)
        second = self.create(2)
        called = []
        async def sync(document, session, save, **kwargs):
            called.append(document['user_id'])
            await asyncio.sleep(0)
            self.vault.delete_connection(2, second['connection_id'])
        with patch('selfservice.worker.sync_profile', sync):
            await run_cycle(self.app)
        self.assertEqual(called, [1])
        self.assertIsNone(self.vault.get(2))

    async def test_updated_connection_state_is_read_after_previous_sync(self):
        self.create(1)
        second = self.create(2)
        called = []
        async def sync(document, session, save, **kwargs):
            called.append(document['user_id'])
            if document['user_id'] == 1:
                await asyncio.sleep(0)
                fresh = self.vault.get_connection(2, second['connection_id'])
                fresh.update(last_error='updated while awaiting', warnings=['new warning'])
                self.vault.save_connection(2, second['connection_id'], fresh)
            else:
                self.assertEqual(document['last_error'], 'updated while awaiting')
                self.assertEqual(document['warnings'], ['new warning'])
                self.assertEqual(document['revision'], 1)
        with patch('selfservice.worker.sync_profile', sync):
            await run_cycle(self.app)
        self.assertEqual(called, [1, 2])

    async def test_new_overlapping_mapping_invalidates_cached_ownership_even_at_same_revision(self):
        for same_revision in (False, True):
            with self.subTest(same_revision=same_revision):
                with tempfile.TemporaryDirectory() as directory:
                    vault = Vault(directory)
                    app = {**self.app, 'vault': vault, 'locks': {}, 'connection_locks': {}}
                    try:
                        vault.put(state(1))
                        vault.put(state(2))
                        called = []
                        async def sync(document, session, save, **kwargs):
                            called.append(document['user_id'])
                            await asyncio.sleep(0)
                            cid = vault.list_connections(2)[0]['connection_id']
                            other = vault.get_connection(2, cid)
                            other['links']['1'] = deepcopy(document['links']['1'])
                            if same_revision:
                                # Check ciphertext too, even if a writer failed to advance revision.
                                vault.db.execute('UPDATE connections SET ciphertext=? WHERE id=?', (vault._encrypt(other), cid))
                            else:
                                with self.assertRaisesRegex(RuntimeError, 'ownership_conflict'):
                                    vault.save_connection(2, cid, other)
                        with patch('selfservice.worker.sync_profile', sync):
                            await run_cycle(app)
                        self.assertEqual(called, [1] if same_revision else [1, 2])
                        if same_revision:
                            self.assertEqual(vault.get(2)['pause_reason'], 'entry_in_use')
                            self.assertIn('1', vault.get(2)['links'])
                        else:
                            self.assertNotIn('1', vault.get(2)['links'])
                    finally:
                        vault.close()

    async def test_new_owner_connection_during_sync_preserves_phase_a_suspension(self):
        self.create(1)
        self.create(2)
        called = []
        async def sync(document, session, save, **kwargs):
            called.append(document['user_id'])
            await asyncio.sleep(0)
            self.create(2, list_id=99, bring_list_uuid='new-owner-destination', links={})
        with patch('selfservice.worker.sync_profile', sync):
            await run_cycle(self.app)
        self.assertEqual(called, [1])
        second = self.vault.list_connections(2)
        self.assertEqual(len(second), 2)
        self.assertTrue(any(p.get('pause_reason') == 'phase_a_multiple' for p in second))

    async def test_new_corruption_cannot_authorize_remote_calls_from_cached_ownership(self):
        self.create(1)
        self.create(2)
        self.create(3)
        called = []
        async def sync(document, session, save, **kwargs):
            called.append(document['user_id'])
            await asyncio.sleep(0)
            self.vault.db.execute('UPDATE connections SET ciphertext=? WHERE uid=2', (b'corrupt',))
        with patch('selfservice.worker.sync_profile', sync), self.assertLogs('selfservice', level='WARNING'):
            await run_cycle(self.app)
        self.assertEqual(called, [1])
