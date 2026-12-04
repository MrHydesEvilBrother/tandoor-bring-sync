"""Mocked end-to-end setup flows. No external accounts or remote writes."""
import asyncio
import json
import re
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from cryptography.fernet import Fernet
from bridge.config import Config, BridgeError
from bridge.bring import BringAuthenticationError, BringUnavailableError
import selfservice.__main__ as ui
from selfservice.instance import InstanceBinding
import selfservice.setup as flow
from selfservice.setup import SetupStore, FlowError, SETUP_LIFETIME_SECONDS
from selfservice.sync import item_uuid
from selfservice.identity import source_item_uuid
from test_service import entry, profile


class DraftStorageTests(unittest.TestCase):
    def test_encryption_session_binding_expiry_and_capacity(self):
        store = SetupStore(Fernet(Fernet.generate_key()))
        draft = store.start(1, 'binding-1')
        draft['token'] = 'secret-token'
        store.put(1, 'binding-1', draft)
        self.assertNotIn(b'secret-token', store.records[1][2])
        self.assertIsNone(store.get(1, 'binding-2'))
        self.assertEqual(store.get(1, 'binding-1')['token'], 'secret-token')
        with self.assertRaises(FlowError):
            store.require(1, 'binding-1', 'stale')
        store.capacity = 1
        with self.assertRaises(FlowError):
            store.start(2, 'binding-2')
        with patch('selfservice.setup.time.monotonic', return_value=time.monotonic() + SETUP_LIFETIME_SECONDS + 1):
            self.assertIsNone(store.get(1, 'binding-1'))
            with self.assertRaises(FlowError):
                store.put(1, 'binding-1', draft)
        self.assertFalse(store.records)

    def test_sixty_minute_deadline_is_absolute_and_removes_credentials(self):
        self.assertEqual(SETUP_LIFETIME_SECONDS, 60 * 60)
        store = SetupStore(Fernet(Fernet.generate_key()))
        with patch('selfservice.setup.time.monotonic', return_value=1000):
            draft = store.start(1, 'session-binding')
            draft.update(token='secret-token', password='secret-password')
            store.put(1, 'session-binding', draft)
        deadline = 1000 + SETUP_LIFETIME_SECONDS
        self.assertEqual(store.records[1][0], deadline)
        with patch('selfservice.setup.time.monotonic', return_value=deadline - 1):
            current = store.require(1, 'session-binding', draft['revision'])
            self.assertEqual(current['password'], 'secret-password')
            store.put(1, 'session-binding', current)
            self.assertEqual(store.records[1][0], deadline)
        with patch('selfservice.setup.time.monotonic', return_value=deadline):
            with self.assertRaises(FlowError):
                store.require(1, 'session-binding', draft['revision'])
            self.assertEqual(store.records, {})
            with self.assertRaises(FlowError):
                store.put(1, 'session-binding', draft)
            self.assertEqual(store.records, {})

    def test_purge_discards_expired_draft_without_another_request(self):
        store = SetupStore(Fernet(Fernet.generate_key()))
        draft = store.start(1, 'binding')
        draft['password'] = 'temporary-password'
        store.put(1, 'binding', draft)
        with patch('selfservice.setup.time.monotonic', return_value=draft['deadline']):
            store.purge()
        self.assertFalse(store.records)


class WizardTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.sources = [{'id': 7, 'name': 'Weekly groceries'}, {'id': 8, 'name': 'Shared list'}]
        self.targets = [{'uuid': 'bring-one', 'name': 'Shopping'}, {'uuid': 'bring-two', 'name': 'Shopping'}]
        self.rows = [entry(), entry(2, checked=True), entry(3, owner=2)]
        self.bring_items = {}
        self.source = SimpleNamespace(current_user_id=AsyncMock(return_value=1), entries=AsyncMock(side_effect=lambda: self.rows))
        self.target = SimpleNamespace(lists=AsyncMock(side_effect=lambda: self.targets), api=SimpleNamespace(uuid="06d56ded-cdbc-4fe7-8ce4-6b87daebd31e"))
        self.target.api.get_list = AsyncMock(side_effect=self.snapshot)
        self.target.api.batch_update_list = AsyncMock()
        async def call(method, *args):
            return await method(*args)
        self.target._call = call
        self.patches = [patch.object(ui, 'DATA', Path(self.temp.name)),
            patch.object(ui, 'TandoorClient', return_value=self.source),
            patch.object(flow, 'TandoorClient', return_value=self.source),
            patch.object(flow, 'BringClient', return_value=self.target),
            patch.object(flow, 'tandoor_lists', AsyncMock(side_effect=lambda *_: self.sources)),
            patch.object(ui, 'tandoor_lists', AsyncMock(side_effect=lambda *_: self.sources)),
            patch.object(flow, 'Config', side_effect=lambda **kwargs: Config(**kwargs, allow_http=True)),
            patch.object(ui, 'worker', self.idle_worker)]
        for p in self.patches:
            p.start()
        self.prefs = web.Application()
        async def identity(request):
            cookie = request.cookies.get('sessionid')
            if cookie not in ('user-one', 'user-one-other-session', 'user-two'):
                raise web.HTTPUnauthorized()
            return web.json_response([{'user': {'id': 2 if cookie == 'user-two' else 1}}])
        self.prefs.router.add_get('/api/user-preference/', identity)
        self.upstream = TestServer(self.prefs)
        await self.upstream.start_server()
        self.base_patch = patch.object(ui, 'BASE', str(self.upstream.make_url('/')).rstrip('/'))
        self.base_patch.start()
        self.client = TestClient(TestServer(ui.make_app(InstanceBinding(ui.BASE, '00000000-0000-4000-8000-000000000001'))))
        await self.client.start_server()
        self.vault = self.client.server.app['vault']
        self.store = self.client.server.app['setup']

    async def idle_worker(self, _):
        await asyncio.Future()

    async def snapshot(self, uuid):
        def items(status):
            return [SimpleNamespace(uuid=k, itemId=v['name'], specification=v['spec'])
                    for k, v in self.bring_items.items() if v['status'] == status]
        return SimpleNamespace(uuid=uuid, status='REGISTERED', items=SimpleNamespace(purchase=items('purchase'), recently=items('recently')))

    async def asyncTearDown(self):
        await self.client.close()
        await self.upstream.close()
        self.base_patch.stop()
        for p in reversed(self.patches):
            p.stop()
        self.temp.cleanup()

    def headers(self, cookie='user-one'):
        return {'Cookie': 'sessionid=' + cookie, 'Origin': ui.BASE}

    async def get(self, cookie='user-one', language='en'):
        response = await self.client.get('/', headers={**self.headers(cookie), 'Accept-Language': language})
        body = await response.text()
        self.assertEqual(response.status, 200, body[:500])
        return body

    async def post(self, action, data=None, cookie='user-one', expected=303, *, language='en'):
        body = await self.get(cookie, language=language)
        csrf = re.search(r'name=csrf value="([^"]+)"', body).group(1)
        revision = re.search(r'name="revision" value="([^"]+)"', body)
        form = {'csrf': csrf, **({'revision': revision.group(1)} if revision else {}), **(data or {})}
        headers = {**self.headers(cookie), 'Accept-Language': language}
        response = await self.client.post('/setup/' + action, data=form, headers=headers, allow_redirects=False)
        text = await response.text()
        self.assertEqual(response.status, expected, text[:500])
        return response, form, text

    async def advance(self, until='preview', mode='own'):
        await self.post('start')
        if until == 'tandoor': return
        await self.post('tandoor', {'token': 'secret-tandoor-token'})
        if until == 'bring': return
        await self.post('bring', {'email': 'account@example.invalid', 'password': 'secret-bring-password'})
        if until == 'lists': return
        await self.post('lists', {'list_id': '7', 'bring_uuid': 'bring-two'})
        if until == 'scope': return
        await self.post('scope', {'mode': mode})

    def assert_read_only(self):
        self.target.api.batch_update_list.assert_not_awaited()
        self.assertIsNone(self.vault.get(1))

    async def test_full_flow_uuid_preview_confirmation_and_repeated_activation(self):
        await self.advance()
        body = await self.get()
        self.assertIn('One last look', body)
        binding = ui.csrf_token(self.vault, 'user-one')
        draft = self.store.get(1, binding)
        self.assertEqual(draft['bring_uuid'], 'bring-two')
        self.assertEqual(draft['preview']['eligible'], 1)
        self.assertEqual(draft['preview']['additions'], 1)
        self.assert_read_only()
        await self.post('activate', expected=400)
        self.assert_read_only()
        _, form, _ = await self.post('activate', {'confirm': 'yes'})
        saved = self.vault.list_connections(1)[0]
        self.assertEqual(saved['bring_list_uuid'], 'bring-two')
        self.assertEqual(saved['bring_list_name'], 'Shopping')
        self.assertEqual(saved['schema'], 2)
        self.assertEqual(saved['links'], {})
        self.assertIsNone(self.store.get(1, binding))
        replay = await self.client.post('/setup/activate', data=form, headers=self.headers(), allow_redirects=False)
        self.assertEqual(replay.status, 409)
        self.assertEqual(self.vault.all_ids(), [1])
        self.target.api.batch_update_list.assert_not_awaited()

    async def test_previews_are_refreshed_when_source_or_bring_changes(self):
        await self.advance()
        self.rows[0]['amount'] = '4'
        await self.post('activate', {'confirm': 'yes'}, expected=409)
        self.assert_read_only()
        self.bring_items['unmanaged'] = {'name': 'Other item', 'spec': '', 'status': 'purchase'}
        await self.post('activate', {'confirm': 'yes'}, expected=409)
        self.assert_read_only()
        await self.post('activate', {'confirm': 'yes'})
        self.assertEqual(self.vault.all_ids(), [1])

    async def test_deterministic_existing_items_are_not_added_twice(self):
        await self.advance('scope')
        draft=self.store.get(1,ui.csrf_token(self.vault,'user-one'))
        identifier=source_item_uuid(flow.setup_document(ui.BASE,1,{**draft,'mode':'own'}),'1')
        self.bring_items[identifier] = {'name': 'Milk', 'spec': '2 l', 'status': 'purchase'}
        await self.post('scope',{'mode':'own'})
        draft = self.store.get(1, ui.csrf_token(self.vault, 'user-one'))
        self.assertEqual(draft['preview']['eligible'], 1)
        self.assertEqual(draft['preview']['additions'], 0)
        self.assert_read_only()

    async def test_reconnection_preview_requires_explicit_exact_state_approval(self):
        await self.advance('scope')
        draft=self.store.get(1,ui.csrf_token(self.vault,'user-one'))
        ident=source_item_uuid(flow.setup_document(ui.BASE,1,{**draft,'mode':'own'}),'1')
        self.bring_items[ident]={'name':'<unsafe>','spec':'old quantity','status':'recently'}
        await self.post('scope',{'mode':'own'})
        for language in ('en','de'):
            body=await self.get(language=language)
            self.assertIn('&lt;unsafe&gt;',body)
            self.assertNotIn('<unsafe>',body)
            self.assertIn('name="reconcile"',body)
        await self.post('activate',{'confirm':'yes'},expected=409)
        self.assert_read_only()
        self.bring_items[ident]['spec']='changed after preview'
        await self.post('activate',{'confirm':'yes','reconcile':'yes'},expected=409)
        self.assert_read_only()
        await self.post('activate',{'confirm':'yes','reconcile':'yes'})
        self.assertIn('reconciliation',self.vault.list_connections(1)[0])
        self.target.api.batch_update_list.assert_not_awaited()

    async def test_every_step_requires_session_origin_and_csrf(self):
        await self.advance()
        for action in ('start', 'tandoor', 'bring', 'lists', 'refresh', 'scope', 'activate', 'back'):
            for headers, data, status in (({}, {}, 401), (self.headers(), {'csrf': 'wrong'}, 403),
                ({'Cookie': 'sessionid=user-one'}, {'csrf': ui.csrf_token(self.vault, 'user-one')}, 403),
                ({**self.headers(), 'Origin': 'null'}, {'csrf': ui.csrf_token(self.vault, 'user-one')}, 403),
                ({**self.headers(), 'Origin': 'https://evil.invalid'}, {}, 403)):
                response = await self.client.post('/setup/' + action, data=data, headers=headers, allow_redirects=False)
                self.assertEqual(response.status, status, action)
        self.assert_read_only()

    async def test_user_and_session_isolation(self):
        await self.advance()
        user_two = await self.get('user-two')
        self.assertNotIn('One last look', user_two)
        other_session = await self.get('user-one-other-session')
        self.assertNotIn('One last look', other_session)
        await self.post('activate', {'confirm': 'yes'}, cookie='user-two', expected=409)
        await self.post('activate', {'confirm': 'yes'}, cookie='user-one-other-session', expected=409)
        self.assert_read_only()
        self.assertEqual(self.store.get(1, ui.csrf_token(self.vault, 'user-one'))['step'], 'preview')

    async def test_token_ownership_and_write_permission_disclosure(self):
        await self.advance('tandoor')
        self.source.current_user_id.return_value = 2
        await self.post('tandoor', {'token': 'secret-token'}, expected=400)
        self.assert_read_only()
        self.source.current_user_id.return_value = 1
        await self.post('tandoor', {'token': 'secret-token'})
        self.assertIn('Write permissions have not been tested', await self.get())

    async def test_bring_failures_and_empty_lists(self):
        await self.advance('bring')
        for error, status in ((BringAuthenticationError('private-response'), 400), (BringUnavailableError('private-response'), 503)):
            self.target.lists.side_effect = error
            _, _, body = await self.post('bring', {'email': 'account@example.invalid', 'password': 'secret-bring-password'}, expected=status)
            self.assertNotIn('private-response', body)
            self.assertNotIn('secret-bring-password', body)
            self.assert_read_only()
        self.target.lists.side_effect = lambda: []
        await self.post('bring', {'email': 'account@example.invalid', 'password': 'secret-bring-password'})
        body = await self.get()
        self.assertIn('No shopping lists', body)
        self.assertIn('type="submit" disabled', body)
        await self.post('lists', {'list_id': '7', 'bring_uuid': 'forged'}, expected=400)

    async def test_duplicate_names_refresh_and_credential_changes(self):
        await self.advance('lists')
        body = await self.get()
        self.assertIn('Shopping · 1 of 2', body)
        self.assertIn('Shopping · 2 of 2', body)
        self.assertIn('value="bring-two"', body)
        await self.post('refresh')
        await self.post('back', {'target': 'bring'})
        draft = self.store.get(1, ui.csrf_token(self.vault, 'user-one'))
        self.assertNotIn('targets', draft)
        self.assertNotIn('password', draft)
        self.assertNotIn('bring_uuid', draft)
        await self.post('lists', {'list_id': '7', 'bring_uuid': 'bring-two'}, expected=409)

    async def test_removed_list_and_shared_exclusivity_rechecked_at_activation(self):
        await self.advance(mode='shared')
        other = {**profile(), 'user_id': 2, 'tandoor_url': ui.BASE, 'mode': 'own',
                 'bring_list_name': 'Private destination name'}
        self.vault.put(other)
        messages = {
            'en': ('when either connection syncs all visible items', 'Choose a separate named Tandoor list'),
            'de': ('eine der Verbindungen alle sichtbaren Artikel abgleicht', 'eine eigene Einkaufsliste in Tandoor'),
        }
        for language, (restriction, suggestion) in messages.items():
            with self.subTest(language=language):
                _, _, body = await self.post('activate', {'confirm': 'yes'}, expected=409, language=language)
                self.assertIn(restriction, body)
                self.assertIn(suggestion, body)
                for key in ('tandoor_token', 'bring_email', 'bring_password', 'bring_list_uuid', 'bring_list_name'):
                    self.assertNotIn(other[key], body)
                self.assertEqual(self.vault.get(2), other)
                self.assert_read_only()
        self.vault.delete(2)
        self.targets = [self.targets[0]]
        await self.post('activate', {'confirm': 'yes'}, expected=409)
        self.assertIsNone(self.vault.get(1))

    async def test_destination_claim_rechecked_at_activation_across_different_accounts(self):
        await self.advance()
        other = {**profile(), 'user_id': 2, 'tandoor_url': ui.BASE, 'list_id': 8,
                 'bring_list_uuid': 'bring-two', 'bring_email': 'other-account@example.invalid'}
        self.vault.put(other)
        _, _, body = await self.post('activate', {'confirm': 'yes'}, expected=409)
        self.assertIn('already controlled by another connection', body)
        self.assertIsNone(self.vault.get(1))
        self.assertEqual(self.vault.get(2), other)
        self.target.api.batch_update_list.assert_not_awaited()

    async def test_form_owner_and_connection_ids_cannot_change_authorization_or_persist_an_unreviewed_connection(self):
        await self.post('start', {'user_id': '2', 'connection_id': 'client-chosen'})
        self.assertIsNotNone(self.store.get(1, ui.csrf_token(self.vault, 'user-one')))
        self.assertIsNone(self.store.get(2, ui.csrf_token(self.vault, 'user-one')))
        await self.advance()
        await self.post('activate', {'confirm': 'yes', 'user_id': '2', 'connection_id': 'client-chosen'})
        self.assertEqual(len(self.vault.list_connections(1)),1)
        self.assertIsNone(self.vault.get(2))
        before=self.vault.list_connections(1)
        await self.post('start', {'user_id': '2'})
        self.assertEqual(self.vault.list_connections(1),before)
        self.assertIsNone(self.vault.get(2))
        self.assertEqual(len(self.vault.connection_refs()), 1)

    async def test_expired_draft_and_stale_repeated_forms(self):
        _, form, _ = await self.post('start')
        await self.post('tandoor', {'token': 'secret-token'})
        stale = await self.client.post('/setup/tandoor', data={**form, 'token': 'secret-token'}, headers=self.headers(), allow_redirects=False)
        self.assertEqual(stale.status, 409)
        uid = 1
        deadline, binding, encrypted = self.store.records[uid]
        self.store.records[uid] = (time.monotonic() - 1, binding, encrypted)
        await self.post('activate', {'confirm': 'yes'}, expected=409)
        self.assert_read_only()

    async def test_no_secrets_in_html_or_urls_and_xss_escaping(self):
        self.sources[0]['name'] = '<script>alert(1)</script>'
        self.targets[0]['name'] = '\"><img src=x onerror=alert(1)>'
        await self.advance('lists')
        for language in ('en', 'de'):
            body = await self.get(language=language)
            for secret in ('secret-tandoor-token', 'secret-bring-password', 'account@example.invalid'):
                self.assertNotIn(secret, body)
            self.assertNotIn('<script>', body)
            self.assertNotIn('<img src=x', body)
            self.assertIn('&lt;script&gt;', body)
        for record in self.store.records.values():
            self.assertNotIn(b'secret-bring-password', record[2])

    async def test_legacy_profile_dashboard_remains_usable_and_localized(self):
        old = profile()
        self.vault.put(old)
        for error, success, marker in (('', None, 'Waiting for first sync'), ('', 1000, 'Synchronization successful'),
            ('sync_failed', 1000, 'Synchronization paused'), ('Legacy German notice', 1000, 'Your attention')):
            old.update(last_error=error, last_success=success)
            self.vault.put(old)
            self.assertIn(marker, await self.get())
        self.assertIn('Deine Listen sind verbunden', await self.get(language='de'))
        self.assertEqual(self.vault.get(1)['bring_password'], old['bring_password'])

    async def test_assets_and_paths_use_same_origin_without_inline_script(self):
        body = await self.get()
        self.assertIn('/bring-sync/assets/style.css', body)
        response = await self.client.get('/assets/style.css')
        self.assertEqual(response.status, 200)
        self.assertIn("style-src 'self'", response.headers['Content-Security-Policy'])
        self.assertNotIn('unsafe-inline', response.headers['Content-Security-Policy'])
        self.assertEqual(re.findall(r'<script[^>]*>.*?</script>', body),
                         ['<script src="/bring-sync/assets/ui.js" defer></script>'])
        self.assertIn("script-src 'self'", response.headers['Content-Security-Policy'])
        script = await self.client.get('/assets/ui.js')
        self.assertEqual(script.status, 200)
        self.assertNotIn('onchange=', body)
        self.assertEqual((await self.client.get('/assets/../vault.key')).status, 404)

    async def test_activation_rechecks_session_after_remote_reads(self):
        await self.advance()
        body = await self.get()
        form = {'csrf': re.search(r'name=csrf value="([^"]+)"', body).group(1),
                'revision': re.search(r'name="revision" value="([^"]+)"', body).group(1), 'confirm': 'yes'}
        with patch.object(ui, 'identity', AsyncMock(side_effect=[(1, 'user-one'), web.HTTPUnauthorized(text='login_required')])):
            response = await self.client.post('/setup/activate', data=form, headers=self.headers(), allow_redirects=False)
        self.assertEqual(response.status, 401)
        self.assert_read_only()

    async def test_parallel_repeated_activation_creates_one_connection(self):
        await self.advance()
        body = await self.get()
        form = {'csrf': re.search(r'name=csrf value="([^"]+)"', body).group(1),
                'revision': re.search(r'name="revision" value="([^"]+)"', body).group(1), 'confirm': 'yes'}
        async def activate():
            return await self.client.post('/setup/activate', data=form, headers=self.headers(), allow_redirects=False)
        responses = await asyncio.gather(activate(), activate())
        self.assertEqual(sorted(response.status for response in responses), [303, 409])
        self.assertEqual(self.vault.all_ids(), [1])

    async def test_bilingual_rendering_through_every_wizard_step(self):
        for stage, action, data in (('tandoor', 'start', {}), ('bring', 'tandoor', {'token': 'secret-token'}),
            ('lists', 'bring', {'email': 'account@example.invalid', 'password': 'secret-password'}),
            ('scope', 'lists', {'list_id': '7', 'bring_uuid': 'bring-two'}), ('preview', 'scope', {'mode': 'shared'})):
            await self.post(action, data)
            for language in ('en', 'de'):
                body = await self.get(language=language)
                self.assertIn(f'<html lang="{language}">', body)
                self.assertNotIn('${', body)
                self.assertNotIn('secret-token', body)
                self.assertNotIn('secret-password', body)
                self.assertIn('aria-current="step"', body)

    async def test_changed_tandoor_ownership_and_preview_failure_block_activation(self):
        await self.advance()
        self.source.current_user_id.return_value = 2
        await self.post('activate', {'confirm': 'yes'}, expected=400)
        self.assert_read_only()
        self.source.current_user_id.return_value = 1
        self.source.entries.side_effect = BridgeError('secret-internal-error')
        _, _, body = await self.post('activate', {'confirm': 'yes'}, expected=400)
        self.assertNotIn('secret-internal-error', body)
        self.assert_read_only()

    async def test_legacy_list_labels_can_be_loaded_without_reconnecting(self):
        old = {**profile(), 'tandoor_url': ui.BASE}
        self.vault.put(old)
        self.targets.append({'uuid': old['bring_list_uuid'], 'name': 'Original destination'})
        body = await self.get()
        csrf = re.search(r'name=csrf value="([^"]+)"', body).group(1)
        with patch.object(ui, 'BringClient', return_value=self.target):
            response = await self.client.post('/profile/names', data={'csrf': csrf}, headers=self.headers(), allow_redirects=False)
        self.assertEqual(response.status, 303)
        self.assertIn('Original destination', await self.get())
        stored = self.vault.get(1)
        self.assertEqual(stored['bring_password'], old['bring_password'])
        self.assertEqual(stored['links'], old['links'])
        self.assertEqual(stored['schema'], 1)

    async def test_expiry_during_activation_cannot_revive_a_draft(self):
        await self.advance()
        body = await self.get()
        form = {'csrf': re.search(r'name=csrf value="([^"]+)"', body).group(1),
                'revision': re.search(r'name="revision" value="([^"]+)"', body).group(1), 'confirm': 'yes'}
        original = ui.build_preview
        async def expired_after_reads(*args):
            preview = await original(*args)
            deadline, binding, cipher = self.store.records[1]
            self.store.records[1] = (time.monotonic() - 1, binding, cipher)
            return preview
        with patch.object(ui, 'build_preview', side_effect=expired_after_reads):
            response = await self.client.post('/setup/activate', data=form, headers=self.headers(), allow_redirects=False)
        self.assertEqual(response.status, 409)
        self.assert_read_only()
        self.assertFalse(self.store.records)

    async def test_legacy_label_refresh_preserves_security_checks(self):
        old = {**profile(), 'tandoor_url': ui.BASE}
        self.vault.put(old)
        for headers, form, expected in (({}, {}, 401), (self.headers(), {'csrf': 'wrong'}, 403),
                ({**self.headers(), 'Origin': 'https://attacker.invalid'}, {}, 403)):
            response = await self.client.post('/profile/names', data=form, headers=headers, allow_redirects=False)
            self.assertEqual(response.status, expected)
        self.assertEqual(self.vault.get(1), old)


    async def test_provider_guides_and_lifetime_are_localized_without_state_changes(self):
        from selfservice.i18n import CATALOGS
        await self.advance('bring')
        binding = ui.csrf_token(self.vault, 'user-one')
        original = self.store.records[1]
        for language in ('en', 'de'):
            body = await self.get(language=language)
            self.assertEqual(body.count('class="social-guide"'), 3)
            self.assertLess(body.index('id="bring-provider-heading"'), body.index('id="email-login"'))
            self.assertIn(CATALOGS[language]['social_intro'], body)
            for provider in ('google', 'apple', 'facebook'):
                self.assertIn(CATALOGS[language]['social_' + provider], body)
            self.assertIn('60 Minuten' if language == 'de' else '60 minutes', body)
            self.assertIn('href="#email-login"', body)
            self.assertIn('name="bring-provider-guides"', body)
            self.assertNotIn('secret-tandoor-token', body)
        self.assertEqual(self.store.records[1], original)
        self.assertEqual(self.store.get(1, binding)['step'], 'bring')
        self.assert_read_only()

    async def test_token_fallback_keeps_origin_and_permission_disclosure(self):
        import html
        from selfservice.i18n import CATALOGS
        await self.advance('tandoor')
        for language in ('en', 'de'):
            body = await self.get(language=language)
            self.assertIn(f'href="{ui.BASE}/settings/api"', body)
            self.assertIn(html.escape(CATALOGS[language]['token_settings_fallback']), body)
            self.assertIn(html.escape(CATALOGS[language]['token_permissions']), body)
        self.assert_read_only()

    async def test_dashboard_distinguishes_content_from_completion_direction(self):
        import html
        from selfservice.i18n import CATALOGS
        self.vault.put(profile())
        for language in ('en', 'de'):
            body = await self.get(language=language)
            pair = re.search(r'<div class="list-pair">(.*?)</div>', body, re.S).group(1)
            self.assertIn('→', pair)
            self.assertNotIn('↔', pair)
            for key in ('direction_content', 'direction_status', 'direction_limit'):
                self.assertIn(html.escape(CATALOGS[language][key]), body)

    async def test_expired_activation_has_helpful_bilingual_explanation(self):
        await self.advance()
        body = await self.get()
        form = {'csrf': re.search(r'name=csrf value="([^"]+)"', body).group(1),
                'revision': re.search(r'name="revision" value="([^"]+)"', body).group(1), 'confirm': 'yes'}
        deadline, binding, cipher = self.store.records[1]
        self.store.records[1] = (time.monotonic() - 1, binding, cipher)
        for language in ('en', 'de'):
            response = await self.client.post('/setup/activate', data=form,
                headers={**self.headers(), 'Accept-Language': language}, allow_redirects=False)
            self.assertEqual(response.status, 409)
            self.assertIn('Starte die Einrichtung neu' if language == 'de' else 'Start setup again', await response.text())
        self.assertFalse(self.store.records)
        self.assert_read_only()

    async def test_delayed_and_queued_activations_cannot_revive_expired_setup(self):
        await self.advance()
        body = await self.get()
        form = {'csrf': re.search(r'name=csrf value="([^"]+)"', body).group(1),
                'revision': re.search(r'name="revision" value="([^"]+)"', body).group(1), 'confirm': 'yes'}
        original = ui.build_preview
        entered, release = asyncio.Event(), asyncio.Event()
        async def delayed_preview(*args):
            entered.set()
            await release.wait()
            return await original(*args)
        async def activate():
            return await self.client.post('/setup/activate', data=form, headers=self.headers(), allow_redirects=False)
        with patch.object(ui, 'build_preview', side_effect=delayed_preview):
            first = asyncio.create_task(activate())
            await asyncio.wait_for(entered.wait(), timeout=3)
            second = asyncio.create_task(activate())
            await asyncio.sleep(0)
            _, binding, cipher = self.store.records[1]
            self.store.records[1] = (time.monotonic() - 1, binding, cipher)
            release.set()
            responses = await asyncio.wait_for(asyncio.gather(first, second), timeout=5)
        self.assertEqual([response.status for response in responses], [409, 409])
        self.assertFalse(self.store.records)
        self.assert_read_only()

