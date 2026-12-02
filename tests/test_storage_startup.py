"""Startup must distinguish a new volume from lost or incompatible storage."""
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from cryptography.fernet import Fernet

import selfservice.__main__ as ui
from selfservice.instance import InstanceBinding
from selfservice.vault import STORAGE_VERSION, Vault
from test_connections import legacy, state


def existing_key(directory):
    key = Fernet.generate_key()
    keyfile = Path(directory) / 'vault.key'
    keyfile.write_bytes(key)
    keyfile.chmod(0o600)
    return key


def damaged_database(directory, kind):
    database = Path(directory) / 'profiles.sqlite3'
    if kind == 'zero-byte':
        database.touch()
    elif kind == 'malformed':
        database.write_bytes(b'not a SQLite database')
    elif kind in ('no-tables', 'lost-v2-table', 'stats-only'):
        db = sqlite3.connect(database)
        db.execute('PRAGMA user_version=' + ('2' if kind == 'lost-v2-table' else '0'))
        if kind == 'stats-only':
            db.execute('ANALYZE')
        db.close()
    elif kind == 'orphaned-wal':
        Path(str(database) + '-wal').write_bytes(b'orphaned state')
    elif kind != 'missing':
        raise AssertionError(kind)


class StartupStorageTests(unittest.TestCase):
    def test_genuine_fresh_installation_and_empty_current_storage_reopen_succeed(self):
        with tempfile.TemporaryDirectory() as directory:
            vault = Vault(directory)
            key = vault.key_bytes
            self.assertEqual(vault.connection_refs(), [])
            self.assertEqual(vault.db.execute('PRAGMA user_version').fetchone()[0], STORAGE_VERSION)
            vault.close()
            reopened = Vault(directory)
            self.assertEqual(reopened.key_bytes, key)
            self.assertEqual(reopened.connection_refs(), [])
            reopened.put(state())
            self.assertEqual(reopened.get(1), state())
            reopened.close()

    def test_existing_key_never_reinitializes_missing_empty_or_malformed_database(self):
        for kind in ('missing', 'zero-byte', 'malformed', 'no-tables', 'lost-v2-table', 'stats-only', 'orphaned-wal'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as directory:
                key = existing_key(directory)
                damaged_database(directory, kind)
                before = {p.name: p.read_bytes() for p in Path(directory).iterdir()}
                with self.assertRaisesRegex(RuntimeError, 'restore.*backup'):
                    Vault(directory)
                self.assertEqual({p.name: p.read_bytes() for p in Path(directory).iterdir()}, before)
                self.assertEqual(Path(directory, 'vault.key').read_bytes(), key)

    def test_database_disappearing_before_connect_is_not_recreated(self):
        with tempfile.TemporaryDirectory() as directory:
            key, _ = legacy(directory, [(1, state())])
            connect = sqlite3.connect
            def missing(*args, **kwargs):
                Path(directory, 'profiles.sqlite3').unlink()
                return connect(*args, **kwargs)
            with patch('selfservice.vault.sqlite3.connect', side_effect=missing), \
                    self.assertRaisesRegex(RuntimeError, 'restore.*backup'):
                Vault(directory)
            self.assertFalse(Path(directory, 'profiles.sqlite3').exists())
            self.assertEqual(Path(directory, 'vault.key').read_bytes(), key)

    def test_interrupted_fresh_installation_requires_explicit_storage_review(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(Vault, '_initialize', side_effect=OSError('injected disk failure')), self.assertRaises(OSError):
                Vault(directory)
            key = Path(directory, 'vault.key').read_bytes()
            with self.assertRaisesRegex(RuntimeError, 'empty vault storage schema'):
                Vault(directory)
            self.assertEqual(Path(directory, 'vault.key').read_bytes(), key)

    def test_old_profile_tables_are_rejected_without_modifying_them(self):
        for version in (0, 1):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as directory:
                legacy(directory, [(1, state())])
                db = sqlite3.connect(Path(directory) / 'profiles.sqlite3')
                db.execute(f'PRAGMA user_version={version}')
                db.execute('ANALYZE')
                db.close()
                before = {p.name: p.read_bytes() for p in Path(directory).iterdir()}
                with self.assertRaisesRegex(RuntimeError, 'clean installation'):
                    Vault(directory)
                self.assertEqual({p.name: p.read_bytes() for p in Path(directory).iterdir()}, before)

    def test_analyze_preserves_records_ciphertext_and_key_on_reopen(self):
        with tempfile.TemporaryDirectory() as directory:
            vault = Vault(directory)
            vault.put(state())
            vault.db.execute('ANALYZE')
            self.assertIsNotNone(vault.db.execute("SELECT 1 FROM sqlite_master WHERE name='sqlite_stat1'").fetchone())
            key = vault.key_bytes
            rows = vault.db.execute('SELECT * FROM connections').fetchall()
            vault.close()
            reopened = Vault(directory)
            self.assertEqual(reopened.key_bytes, key)
            self.assertEqual(reopened.db.execute('SELECT * FROM connections').fetchall(), rows)
            self.assertEqual(reopened.get(1), state())
            reopened.close()

    def test_analyze_does_not_hide_unexpected_application_tables_or_layouts(self):
        for sql in ('CREATE TABLE unexpected (uid INTEGER)', 'DROP INDEX connections_owner',
                    'ALTER TABLE connections ADD COLUMN extra TEXT',
                    'ALTER TABLE connections ADD COLUMN hidden TEXT GENERATED ALWAYS AS (id) VIRTUAL',
                    'CREATE TRIGGER unexpected AFTER DELETE ON connections BEGIN DELETE FROM connections; END'):
            with self.subTest(sql=sql), tempfile.TemporaryDirectory() as directory:
                vault = Vault(directory)
                vault.put(state())
                vault.db.execute(sql)
                vault.db.execute('ANALYZE')
                vault.close()
                with self.assertRaisesRegex(RuntimeError, 'schema|layout'):
                    Vault(directory)

    def test_replaced_owner_index_cannot_change_storage_invariants(self):
        for definition in ('CREATE UNIQUE INDEX connections_owner ON connections(uid)',
                           'CREATE INDEX connections_owner ON connections(uid COLLATE NOCASE)',
                           'CREATE INDEX connections_owner ON connections(uid) WHERE uid=1'):
            with self.subTest(definition=definition), tempfile.TemporaryDirectory() as directory:
                vault = Vault(directory)
                vault.db.execute('DROP INDEX connections_owner')
                vault.db.execute(definition)
                vault.close()
                with self.assertRaisesRegex(RuntimeError, 'index layout'):
                    Vault(directory)


class StartupWorkerTests(unittest.IsolatedAsyncioTestCase):
    async def test_damaged_storage_never_starts_http_session_or_worker(self):
        for kind in ('missing', 'zero-byte', 'malformed', 'no-tables', 'lost-v2-table', 'stats-only', 'orphaned-wal'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as directory:
                existing_key(directory)
                damaged_database(directory, kind)
                with patch.object(ui, 'DATA', Path(directory)), patch.object(ui, 'worker', AsyncMock()) as worker, \
                        patch.object(ui.aiohttp, 'ClientSession') as session:
                    context = ui.context({'instance_binding': InstanceBinding(ui.BASE, '00000000-0000-4000-8000-000000000001')})
                    with self.assertRaises(RuntimeError):
                        await anext(context)
                    worker.assert_not_called()
                    session.assert_not_called()

    async def test_unexpected_initialization_error_cannot_start_worker(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(ui, 'DATA', Path(directory)), patch.object(Vault, '_initialize', side_effect=OSError('disk failure')), \
                    patch.object(ui, 'worker', AsyncMock()) as worker, patch.object(ui.aiohttp, 'ClientSession') as session:
                with self.assertRaises(OSError):
                    await anext(ui.context({'instance_binding': InstanceBinding(ui.BASE, '00000000-0000-4000-8000-000000000001')}))
                worker.assert_not_called()
                session.assert_not_called()
