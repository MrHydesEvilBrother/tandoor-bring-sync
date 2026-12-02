"""Exercise the application boundary and offline migration with synthetic state."""
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

import selfservice.__main__ as ui
from selfservice.identity import source_item_uuid
from selfservice.instance import InstanceBinding, InstanceBindingError
from selfservice.vault import BOUND_STORAGE_VERSION, STORAGE_TABLES, STORAGE_VERSION, Vault
from selfservice.worker import run_cycle
from test_service import profile


ORIGIN = 'https://tandoor.example.invalid'


def pairing(origin=ORIGIN):
    return InstanceBinding(origin, str(uuid4()))


def content(vault):
    return {table: vault.db.execute(f'SELECT * FROM {table} ORDER BY 1').fetchall()
            for table in STORAGE_TABLES}


def add_connection(vault, origin=ORIGIN):
    return vault.create_connection(1, {**profile(), 'schema': 2, 'tandoor_url': origin})


class StorageBindingTests(unittest.TestCase):
    def test_upgrade_requires_explicit_adoption_and_preserves_ciphertexts(self):
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as backup:
            instance = pairing()
            vault = Vault(directory)
            original = add_connection(vault)
            rows = content(vault)
            original_uuid = source_item_uuid(original, '1')
            vault.close()
            with self.assertRaisesRegex(InstanceBindingError, 'unbound'):
                Vault(directory, instance=instance)
            with self.assertRaisesRegex(InstanceBindingError, 'different Tandoor origin'):
                Vault(directory, instance=pairing('https://new.example.invalid'), adopt=True)
            vault = Vault(directory, instance=instance, adopt=True)
            self.assertEqual(content(vault), rows)
            self.assertEqual(vault.db.execute('PRAGMA user_version').fetchone()[0], BOUND_STORAGE_VERSION)
            ciphertext = vault.db.execute('SELECT ciphertext FROM tandoor_binding').fetchone()[0]
            self.assertNotIn(instance.instance_id.encode(), ciphertext)
            vault.close()
            shutil.copytree(directory, backup, dirs_exist_ok=True)

            for location in (directory, backup):
                vault = Vault(location, instance=instance, adopt=True)
                self.assertEqual(vault.db.execute('SELECT ciphertext FROM tandoor_binding').fetchone()[0], ciphertext)
                saved = vault.get_connection(1, original['connection_id'])
                self.assertEqual(saved, original)
                self.assertEqual(source_item_uuid(saved, '1'), original_uuid)
                vault.close()
                for wrong in (pairing(), InstanceBinding('https://new.example.invalid', instance.instance_id)):
                    with self.assertRaises(InstanceBindingError):
                        Vault(location, instance=wrong)
                    with self.assertRaises(InstanceBindingError):
                        Vault(location, instance=wrong, adopt=True)

    def test_mixed_origins_and_missing_existing_vault_are_never_adopted(self):
        with tempfile.TemporaryDirectory() as directory:
            instance = pairing()
            with self.assertRaises(InstanceBindingError):
                Vault(directory, instance=instance, adopt=True)
            self.assertEqual(list(Path(directory).iterdir()), [])
            vault = Vault(directory)
            add_connection(vault)
            vault.create_connection(2, {**profile(), 'schema': 2, 'user_id': 2,
                                       'tandoor_url': 'https://other.example.invalid', 'bring_list_uuid': 'other'})
            before = content(vault)
            vault.close()
            with self.assertRaises(InstanceBindingError):
                Vault(directory, instance=instance, adopt=True)
            vault = Vault(directory)
            self.assertEqual(content(vault), before)
            self.assertEqual(vault.db.execute('PRAGMA user_version').fetchone()[0], STORAGE_VERSION)
            vault.close()

    def test_interrupted_adoption_and_corrupt_binding_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            instance = pairing()
            vault = Vault(directory)
            add_connection(vault)
            before = content(vault)
            vault.close()
            original_check = Vault._check_schema

            def interrupted(vault):
                version = original_check(vault)
                if version == BOUND_STORAGE_VERSION:
                    raise OSError('synthetic interruption before commit')
                return version

            with patch.object(Vault, '_check_schema', interrupted), self.assertRaises(OSError):
                Vault(directory, instance=instance, adopt=True)
            vault = Vault(directory)
            self.assertEqual(content(vault), before)
            self.assertEqual(vault.db.execute('PRAGMA user_version').fetchone()[0], STORAGE_VERSION)
            vault.close()
            vault = Vault(directory, instance=instance, adopt=True)
            saved = vault.db.execute('SELECT ciphertext FROM tandoor_binding').fetchone()[0]
            vault.close()
            with sqlite3.connect(Path(directory, 'profiles.sqlite3')) as db:
                for change in ('UPDATE tandoor_binding SET ciphertext=x\'00\'', 'DELETE FROM tandoor_binding'):
                    db.execute(change)
                    db.commit()
                    for adopt in (False, True):
                        with self.assertRaises(InstanceBindingError):
                            Vault(directory, instance=instance, adopt=adopt)
                    db.execute('INSERT OR REPLACE INTO tandoor_binding VALUES(1, ?)', (saved,))
                    db.commit()
            vault = Vault(directory, instance=instance)
            self.assertEqual(content(vault), before)
            vault.close()


class RuntimeBindingTests(unittest.IsolatedAsyncioTestCase):
    async def test_unresolved_startup_never_opens_network_or_worker(self):
        with tempfile.TemporaryDirectory() as directory:
            instance = pairing()
            vault = Vault(directory)
            add_connection(vault)
            vault.close()
            with patch.object(ui, 'DATA', Path(directory)), patch.object(ui.aiohttp, 'ClientSession') as session, \
                    patch.object(ui, 'worker') as worker:
                with self.assertRaises(InstanceBindingError):
                    await anext(ui.context({'instance_binding': instance}))
                Vault(directory, instance=instance, adopt=True).close()
                with self.assertRaises(InstanceBindingError):
                    await anext(ui.context({'instance_binding': pairing()}))
                session.assert_not_called()
                worker.assert_not_called()

    async def test_http_routes_and_transport_stop_on_lost_binding(self):
        identity_calls = []

        async def same_numeric_user(request):
            identity_calls.append(request.method)
            return web.json_response([{'user': {'id': 1}}])

        upstream = web.Application()
        upstream.router.add_route('*', '/api/user-preference/', same_numeric_user)
        async with TestServer(upstream) as server:
            origin = str(server.make_url('/')).rstrip('/')
            instance = pairing(origin)
            with tempfile.TemporaryDirectory() as directory, patch.object(ui, 'DATA', Path(directory)), \
                    patch.object(ui, 'BASE', origin), patch.object(ui, 'worker', AsyncMock()):
                async with TestClient(TestServer(ui.make_app(instance))) as client:
                    vault = client.app['vault']
                    saved = add_connection(vault, origin)
                    cid = saved['connection_id']
                    cookie = 'synthetic-session'
                    headers = {'Cookie': f'sessionid={cookie}', 'Origin': origin}
                    response = await client.get('/connections/' + cid, headers=headers)
                    self.assertEqual(response.status, 200)
                    before = content(vault)
                    identity_calls.clear()
                    vault.db.execute('UPDATE tandoor_binding SET ciphertext=? WHERE singleton=1',
                                     (vault._encrypt(pairing(origin).document()),))
                    destinations = (
                        ('GET', '/'), ('GET', '/connections'), ('GET', f'/connections/{cid}'),
                        ('POST', '/connect'), ('POST', '/disconnect'), ('POST', '/profile/disconnect/confirm'),
                        ('POST', '/setup/start'), ('POST', '/setup/tandoor'), ('POST', '/setup/bring'),
                        ('POST', '/setup/activate'), ('POST', '/profile/mapping/verify-confirm'),
                        ('POST', f'/connections/{cid}/profile/names'),
                        ('POST', f'/connections/{cid}/replacement/setup/activate'),
                    )
                    for method, path in destinations:
                        options = {'data': {'csrf': ui.csrf_token(vault, cookie), 'credential_mode': 'reuse',
                                            'credential_source': cid, 'confirm': 'yes'}} if method == 'POST' else {}
                        with self.subTest(path=path):
                            response = await client.request(method, path, headers=headers, allow_redirects=False, **options)
                            self.assertEqual(response.status, 409)
                            self.assertNotIn(saved['bring_list_uuid'], await response.text())
                    with patch('selfservice.worker.sync_profile', new_callable=AsyncMock) as sync:
                        await run_cycle(client.app)
                        sync.assert_not_awaited()
                    with self.assertRaises(InstanceBindingError):
                        await client.app['http'].patch(origin + '/api/user-preference/')
                    self.assertEqual(identity_calls, [])
                    self.assertEqual(content(vault), before)
