"""Renew through real HTTP forms, pinned SDK and durable sync against loopback only."""
import asyncio
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from bridge.config import Config
import selfservice.__main__ as ui
from selfservice import renewal, setup, sync
from selfservice.connections import ConnectionConflict
from selfservice.coordination import SynchronizationCoordinator
from selfservice.identity import source_item_uuid
from selfservice.instance import InstanceBinding, InstanceBindingError
from selfservice.ledger import LedgerError, configuration_binding, pending_intents, validate_authority
from selfservice.vault import Vault
from selfservice.worker import run_cycle
from test_service import entry
import test_sync_authority as authority_fixtures


ACCOUNT = 'f9ec63d7-6c4e-4ad4-a433-23f6f59cebae'
OTHER = '823d40b7-325a-41cf-9f36-ba2dbadebe06'
OWNER = 'signed-in-owner'
EMAIL = 'synthetic@example.invalid'
OLD_TOKEN = 'original-token-synthetic'
NEW_TOKEN = 'rotated-token-synthetic'
OLD_PASSWORD = 'original-password-synthetic'
NEW_PASSWORD = 'rotated-password-synthetic'
TARGET = 'original-target'


class RenewalTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.tokens = {OLD_TOKEN: 1, NEW_TOKEN: 1, 'foreign-token': 2}
        self.credentials = {(EMAIL, OLD_PASSWORD): ACCOUNT, (EMAIL, NEW_PASSWORD): ACCOUNT}
        self.source_readable = True
        self.entries_readable = True
        self.list_visible = True
        self.list_readable = True
        self.list_status = 'SHARED'
        self.returned_target = TARGET
        self.attempts = []
        self.writes = []
        self.rows = [entry(1)]
        self.items = {}
        self.write_fault = None
        self.write_barrier = None
        app = web.Application()
        app.router.add_get('/api/user-preference/', self.identity)
        app.router.add_get('/api/shopping-list/', self.sources)
        app.router.add_get('/api/shopping-list-entry/', self.entries)
        app.router.add_get('/api/shopping-list-entry/{key}/', self.detail)
        app.router.add_post('/v2/bringauth', self.login)
        app.router.add_get('/v2/bringusers/{account}', self.account)
        app.router.add_get('/bringusersettings/{account}', self.settings)
        app.router.add_get('/bringusers/{account}/lists', self.lists)
        app.router.add_get('/v2/bringlists/{target}', self.snapshot)
        app.router.add_put('/v2/bringlists/{target}/items', self.update)
        self.remote = await self.enterAsyncContext(TestServer(app))
        origin = str(self.remote.make_url('/')).rstrip('/')
        self.binding = InstanceBinding(origin, 'd941a262-c8ab-499e-97f0-af075bfe810a')
        config_for = sync.config_for
        self.enterContext(patch.object(ui, 'BASE', origin))
        self.enterContext(patch.object(ui, 'DATA', self.temp))
        self.enterContext(patch.object(ui, 'worker', self.idle))
        self.enterContext(patch.object(setup, 'Config', side_effect=lambda **kw: Config(**kw, allow_http=True)))
        self.enterContext(patch.object(sync, 'config_for', side_effect=lambda d: replace(config_for(d), allow_http=True)))
        self.enterContext(patch.object(renewal, 'config_for', side_effect=lambda d: replace(config_for(d), allow_http=True)))
        self.enterContext(patch('bring_api.bring.API_BASE_URL', origin))
        self.enterContext(patch('bring_api.bring.LOCALES_BASE_URL', origin))
        await self.start_app()

    async def start_app(self):
        self.client = await self.enterAsyncContext(TestClient(TestServer(ui.make_app(self.binding))))
        self.app = self.client.server.app
        self.vault = self.app['vault']

    async def idle(self, _):
        await asyncio.Future()

    def token_owner(self, request):
        token = request.headers.get('Authorization', '').removeprefix('Bearer ')
        self.attempts.append(token)
        if token not in self.tokens:
            raise web.HTTPUnauthorized()
        return self.tokens[token]

    async def identity(self, request):
        cookie = request.cookies.get('sessionid')
        uid = {OWNER: 1, 'other-session': 1, 'foreign-owner': 2}.get(cookie) if cookie else self.token_owner(request)
        if uid is None:
            raise web.HTTPUnauthorized()
        return web.json_response([{'user': {'id': uid}}])

    async def sources(self, request):
        self.token_owner(request)
        return web.json_response([{'id': 7, 'name': 'Groceries'}] if self.source_readable else [])

    async def entries(self, request):
        self.token_owner(request)
        if not self.entries_readable:
            raise web.HTTPForbidden()
        return web.json_response(self.rows)

    async def detail(self, request):
        self.token_owner(request)
        for row in self.rows:
            if row['id'] == int(request.match_info['key']):
                return web.json_response(row)
        raise web.HTTPNotFound()

    async def login(self, request):
        form = await request.post()
        credentials = (form.get('email'), form.get('password'))
        self.attempts.append(credentials)
        uid = self.credentials.get(credentials)
        if uid is None:
            return web.json_response({'message': 'Synthetic login failure', 'error': 'denied',
                                      'error_description': 'denied', 'errorcode': 401}, status=401)
        return web.json_response({'uuid': uid, 'publicUuid': uid, 'bringListUUID': TARGET,
            'access_token': uid, 'refresh_token': 'synthetic-refresh', 'token_type': 'Bearer', 'expires_in': 7200})

    def authorize_bring(self, request):
        uid = request.headers.get('Authorization', '').removeprefix('Bearer ')
        if uid not in (ACCOUNT, OTHER) or request.match_info.get('account', uid) != uid:
            raise web.HTTPForbidden()
        return uid

    async def account(self, request):
        uid = self.authorize_bring(request)
        return web.json_response({'userUuid': uid, 'publicUserUuid': uid, 'email': EMAIL,
            'emailVerified': True, 'premiumConfiguration': {}, 'userLocale': {'language': 'de', 'country': 'CH'}})

    async def settings(self, request):
        self.authorize_bring(request)
        return web.json_response({'usersettings': [], 'userlistsettings': []})

    async def lists(self, request):
        self.authorize_bring(request)
        return web.json_response({'lists': [
            {'listUuid': TARGET if self.list_visible else 'other-target', 'name': 'Groceries', 'theme': 'default'}]})

    async def snapshot(self, request):
        self.authorize_bring(request)
        if not self.list_readable:
            raise web.HTTPForbidden()
        return web.json_response({'uuid': self.returned_target, 'status': self.list_status,
            'items': {kind: [{key: item[key] for key in ('uuid', 'itemId', 'specification')}
                             for item in self.items.values() if item['state'] == kind]
                      for kind in ('purchase', 'recently')}})

    async def update(self, request):
        self.authorize_bring(request)
        for change in (await request.json())['changes']:
            identifier = change['uuid']
            self.writes.append(identifier)
            if self.write_barrier:
                entered, proceed = self.write_barrier
                entered.set()
                await proceed.wait()
            if self.write_fault == 'before':
                request.transport.close()
                return web.Response()
            self.items[identifier] = {'uuid': identifier, 'itemId': change['itemId'], 'specification': change['spec'],
                'state': 'recently' if change['operation'] == 'TO_RECENTLY' else 'purchase'}
            if self.write_fault == 'after':
                request.transport.close()
                return web.Response()
        return web.Response(status=204)

    def draft(self, cookie=OWNER):
        return self.app['setup'].get(1, ui.csrf_token(self.vault, cookie))

    async def post(self, path, data=None, *, status=303, cookie=OWNER, origin=None, revision=None):
        draft = self.draft(cookie) or {}
        response = await self.client.post(path, data={'csrf': ui.csrf_token(self.vault, cookie),
            'revision': draft.get('revision', '') if revision is None else revision, **(data or {})},
            headers={'Cookie': 'sessionid=' + cookie, 'Origin': origin or self.binding.origin},
            allow_redirects=False)
        body = await response.text()
        self.assertEqual(response.status, status, body)
        for secret in (OLD_TOKEN, NEW_TOKEN, OLD_PASSWORD, NEW_PASSWORD):
            self.assertNotIn(secret, body)
            self.assertNotIn(secret, response.headers.get('Location', ''))
        return response

    async def connect(self):
        for action, fields in (
            ('start', {}),
            ('tandoor', {'token': OLD_TOKEN}),
            ('bring', {'email': EMAIL, 'password': OLD_PASSWORD}),
            ('lists', {'list_id': '7', 'bring_uuid': TARGET}),
            ('scope', {'mode': 'own'}),
            ('activate', {'confirm': 'yes'}),
        ):
            await self.post('/setup/' + action, fields)
        self.cid = self.vault.list_connections(1)[0]['connection_id']
        self.assertEqual(self.current()['bring_account_uuid'], ACCOUNT)

    def current(self):
        return self.vault.get_connection(1, self.cid)

    async def action(self, step, data=None, **kwargs):
        return await self.post('/connections/' + self.cid + '/renewal/' + step, data, **kwargs)

    async def preview(self, changes, *, status=303):
        await self.action('start')
        return await self.action('preview', changes, status=status)

    async def cycle(self):
        await run_cycle(self.app)

    async def test_revoked_token_then_changed_password_preserve_mapping_restart_and_resume(self):
        await self.connect()
        await self.cycle()
        before = self.current()
        identifier = source_item_uuid(before, '1')
        self.assertEqual(self.writes, [identifier])
        original_history = validate_authority(self.vault)
        del self.tokens[OLD_TOKEN]
        await self.cycle()
        self.assertEqual(self.current()['last_error'], 'sync_failed')
        self.attempts.clear()
        await self.preview({'tandoor_token': NEW_TOKEN})
        await self.action('confirm', {'confirm': 'yes'})
        self.assertNotIn(OLD_TOKEN, self.attempts)
        self.assertEqual(self.current()['tandoor_token'], NEW_TOKEN)
        del self.credentials[(EMAIL, OLD_PASSWORD)]
        await self.cycle()
        self.assertEqual(self.current()['last_error'], 'sync_failed')
        self.attempts.clear()
        await self.preview({'bring_password': NEW_PASSWORD})
        await self.action('confirm', {'confirm': 'yes'})
        self.assertNotIn((EMAIL, OLD_PASSWORD), self.attempts)
        after = self.current()
        self.assertEqual(after['bring_password'], NEW_PASSWORD)
        for field in ('links', 'connection_id', 'source_config_revision', 'independent_active'):
            self.assertEqual(after[field], before[field])
        self.assertEqual(validate_authority(self.vault), original_history)
        await self.client.close()
        await self.start_app()
        self.assertEqual(self.current(), after)
        await self.cycle()
        self.assertEqual(self.writes, [identifier])
        self.assertEqual(self.current()['last_error'], '')
        self.rows[0]['checked'] = True
        await self.cycle()
        self.assertEqual(self.writes, [identifier, identifier])
        self.assertEqual(set(self.items), {identifier})
        self.assertEqual(self.items[identifier]['state'], 'recently')

    async def test_both_obsolete_at_once_and_confirm_rejects_revocation(self):
        await self.connect()
        del self.tokens[OLD_TOKEN]
        del self.credentials[(EMAIL, OLD_PASSWORD)]
        before = self.current()
        changes = {'tandoor_token': NEW_TOKEN, 'bring_password': NEW_PASSWORD}
        await self.preview(changes)
        self.list_visible = False
        await self.action('confirm', {'confirm': 'yes'}, status=409)
        self.assertEqual(self.current(), before)
        self.list_visible = True
        await self.preview(changes)
        await self.action('confirm', {'confirm': 'yes'})
        self.assertEqual((self.current()['tandoor_token'], self.current()['bring_password']), (NEW_TOKEN, NEW_PASSWORD))

    async def test_reject_foreign_owner_same_email_account_and_wrong_or_inaccessible_lists(self):
        await self.connect()
        before = self.current()
        cases = ([('tandoor_token', 'foreign-token')], {}, 409), (
            [('bring_password', NEW_PASSWORD)], {'credentials': {**self.credentials, (EMAIL, NEW_PASSWORD): OTHER}}, 409), (
            [('tandoor_token', NEW_TOKEN)], {'source_readable': False}, 409), (
            [('tandoor_token', NEW_TOKEN)], {'entries_readable': False}, 409), (
            [('bring_password', NEW_PASSWORD)], {'list_visible': False}, 409), (
            [('bring_password', NEW_PASSWORD)], {'returned_target': 'other-target'}, 409), (
            [('bring_password', NEW_PASSWORD)], {'list_status': 'INVITATION'}, 409), (
            [('bring_password', NEW_PASSWORD)], {'list_readable': False}, 503)
        for fields, overrides, status in cases:
            with self.subTest(overrides=list(overrides)), patch.multiple(self, **overrides) if overrides else nullcontext():
                await self.preview(dict(fields), status=status)
                self.assertEqual(self.current(), before)
        self.assertEqual(self.writes, [])
        await self.action('start', cookie='foreign-owner', status=404)
        await self.action('start', origin='https://elsewhere.invalid', status=403)
        await self.action('start', data={'csrf': 'invalid'}, status=403)

    async def test_legacy_account_requires_live_previous_login_then_pins_stable_identity(self):
        await self.connect()
        previous = self.current()
        previous.pop('bring_account_uuid')
        self.vault.db.execute('UPDATE connections SET ciphertext=? WHERE id=?', (self.vault._encrypt(previous), self.cid))
        del self.credentials[(EMAIL, OLD_PASSWORD)]
        result = await self.preview({'bring_password': NEW_PASSWORD}, status=409)
        self.assertIn('no verified Bring!', await result.text())
        self.assertEqual(self.current(), previous)
        self.credentials[(EMAIL, OLD_PASSWORD)] = ACCOUNT
        await self.preview({'bring_password': NEW_PASSWORD})
        await self.action('confirm', {'confirm': 'yes'})
        self.assertEqual(self.current()['bring_account_uuid'], ACCOUNT)

    async def test_attempted_or_uncertain_operation_preserved_and_only_exact_outcome_verified(self):
        await self.connect()
        self.write_fault = 'after'
        await self.cycle()
        [uncertain] = pending_intents(self.vault, 1, self.cid)
        self.assertEqual(uncertain['state'], 'uncertain')
        self.rows.append(entry(2))
        self.write_fault = None
        # Simulate an interrupted process with a committed attempt on a second item.
        old = self.current()
        coordinator = SynchronizationCoordinator(self.vault, 1, self.cid)
        t = sync.snapshot_entry(self.rows[1])
        b = {'name': t['name'], 'spec': t['spec'], 'status': 'purchase'}
        coordinator.observe_scope(old, '2', self.rows[1])
        attempted = coordinator.begin(old, '2', 'bring_add', t, None, t, b)
        before = validate_authority(self.vault)
        del self.tokens[OLD_TOKEN]
        await self.preview({'tandoor_token': NEW_TOKEN})
        await self.action('confirm', {'confirm': 'yes'})
        self.assertEqual(validate_authority(self.vault), before)
        with self.assertRaisesRegex(LedgerError, 'operation_stale'):
            coordinator.delivery_fence(old, attempted)
        with self.assertRaisesRegex(LedgerError, 'operation_uncertain'):
            coordinator.delivery_fence(self.current(), attempted)
        await self.client.close()
        await self.start_app()
        await self.cycle()
        [still_pending] = pending_intents(self.vault, 1, self.cid)
        self.assertEqual(still_pending['operation_id'], attempted['operation_id'])
        self.assertEqual(still_pending['state'], 'uncertain')
        outcome = validate_authority(self.vault)[1][uncertain['identity_key']]
        self.assertEqual((outcome['state'], outcome['operation_id'], outcome['configuration']),
                         ('completed', uncertain['operation_id'], uncertain['configuration']))
        self.assertEqual(self.writes, [uncertain['identity']['bring_uuid']])
        self.assertEqual(set(self.current()['links']), {'1'})

    async def test_worker_lock_and_final_cas_block_stale_confirmation(self):
        await self.connect()
        await self.preview({'tandoor_token': NEW_TOKEN})
        entered, proceed = self.write_barrier = (asyncio.Event(), asyncio.Event())
        worker = asyncio.create_task(self.cycle())
        try:
            await asyncio.wait_for(entered.wait(), 5)
            confirm = asyncio.create_task(self.action('confirm', {'confirm': 'yes'}, status=409))
            await asyncio.sleep(0)
            self.assertFalse(confirm.done())
        finally:
            proceed.set()
            await worker
        await confirm
        self.assertEqual(self.current()['tandoor_token'], OLD_TOKEN)
        current = self.current()
        candidate, evidence = await renewal.preview(self.vault, self.app['http'], current,
            {'tandoor_token': NEW_TOKEN}, deadline=time.monotonic() + 5)
        other = Vault(self.temp, instance=self.binding)
        self.addCleanup(other.close)
        later = other.get_connection(1, self.cid)
        later['bring_list_name'] = 'changed-in-other-handle'
        other.save_connection(1, self.cid, later)
        with self.assertRaisesRegex(ConnectionConflict, 'renewal_changed'):
            renewal.renew(self.vault, 1, candidate, evidence)
        self.assertEqual(self.current()['tandoor_token'], OLD_TOKEN)

    async def test_review_is_session_bound_single_use_and_rechecks_installation(self):
        await self.connect()
        await self.preview({'tandoor_token': NEW_TOKEN})
        revision = self.draft()['revision']
        await self.action('confirm', {'confirm': 'yes'}, revision=revision, cookie='other-session', status=409)
        self.assertEqual(self.current()['tandoor_token'], OLD_TOKEN)
        await self.action('confirm', {'confirm': 'yes'}, status=303)
        await self.action('confirm', {'confirm': 'yes'}, revision=revision, status=409)
        with self.assertRaises(InstanceBindingError):
            Vault(self.temp, instance=InstanceBinding(self.binding.origin, '9dccb5dd-4f63-4696-8f4c-960fa4596253'))
        self.assertEqual(self.current()['tandoor_token'], NEW_TOKEN)

    async def test_confirmation_commit_failure_and_backup_are_consistent(self):
        await self.connect()
        await self.preview({'tandoor_token': NEW_TOKEN})
        previous = self.current()
        db = self.vault.db

        class BrokenCommit:
            def __getattr__(self, name):
                return getattr(db, name)

            def execute(self, sql, *args):
                if sql == 'COMMIT':
                    raise sqlite3.OperationalError('Synthetic failure at commit')
                return db.execute(sql, *args)

        with patch.object(self.vault, 'db', BrokenCommit()):
            await self.action('confirm', {'confirm': 'yes'}, status=500)
        self.assertEqual(self.current(), previous)
        await self.preview({'tandoor_token': NEW_TOKEN})
        await self.action('confirm', {'confirm': 'yes'})
        backup = self.temp / 'backup'
        backup.mkdir()
        key = backup / 'vault.key'
        key.write_bytes(self.vault.key_bytes)
        key.chmod(0o600)
        with sqlite3.connect(backup / 'profiles.sqlite3') as copy:
            db.backup(copy)
        restored = Vault(backup, instance=self.binding)
        self.addCleanup(restored.close)
        self.assertEqual(restored.get_connection(1, self.cid), self.current())
        self.assertEqual(validate_authority(restored), validate_authority(self.vault))
        self.assertNotIn(OLD_TOKEN, str(restored.get_connection(1, self.cid)))

    async def test_reverting_credentials_never_reuses_old_configuration(self):
        await self.connect()
        before = configuration_binding(self.vault, self.current())
        for token in (NEW_TOKEN, OLD_TOKEN):
            await self.preview({'tandoor_token': token})
            await self.action('confirm', {'confirm': 'yes'})
        self.assertNotEqual(configuration_binding(self.vault, self.current()), before)


class ReactivationRenewalTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = authority_fixtures.AuthorityWorkerTests.asyncSetUp
    asyncTearDown = authority_fixtures.AuthorityWorkerTests.asyncTearDown
    create = authority_fixtures.AuthorityWorkerTests.create
    intents = authority_fixtures.AuthorityWorkerTests.intents
    current = authority_fixtures.AuthorityWorkerTests.current
    restart = authority_fixtures.AuthorityWorkerTests.restart
    cycle = authority_fixtures.AuthorityWorkerTests.cycle
    suppress = authority_fixtures.AuthorityWorkerTests.suppress

    async def test_readback_after_renewal_preserves_reactivation_predecessor_and_target_uuid(self):
        original_uuid, source = await self.suppress(archived=True)
        source['amount'] = 4
        self.failure = 'after'
        await self.cycle()
        current = self.current()
        [pending] = pending_intents(self.vault, 1, current['connection_id'])
        successor_uuid = pending['identity']['bring_uuid']
        self.rows[NEW_TOKEN] = self.rows.pop(current['tandoor_token'])
        self.owners[NEW_TOKEN] = self.owners.pop(current['tandoor_token'])
        with patch.object(renewal, 'TandoorClient', sync.TandoorClient), \
             patch.object(renewal, 'tandoor_lists', AsyncMock(return_value=[{'id': 7, 'name': 'Groceries'}])), \
             patch.object(renewal, '_bring_read', AsyncMock(return_value=(ACCOUNT, self.items['bring-list']))):
            candidate, evidence = await renewal.preview(self.vault, None, current, {'tandoor_token': NEW_TOKEN},
                                                         deadline=time.monotonic() + 5)
        renewal.renew(self.vault, 1, candidate, evidence)
        self.assertEqual(pending_intents(self.vault, 1, current['connection_id']), [pending])
        self.assertEqual(source_item_uuid(self.current(), '1'), original_uuid)
        self.failure = None
        self.restart()
        await self.cycle()
        assignments, intents = validate_authority(self.vault)
        self.assertEqual(source_item_uuid(self.current(), '1'), successor_uuid)
        self.assertEqual(len(self.deliveries), 2)
        intent = intents[pending['identity_key']]
        self.assertEqual((intent['operation_id'], intent['configuration'], intent['state']),
                         (pending['operation_id'], pending['configuration'], 'completed'))
        [holder] = assignments[pending['identity_key']]['holders']
        self.assertEqual(holder['retained']['reactivations'][0]['previous_uuid'], original_uuid)
