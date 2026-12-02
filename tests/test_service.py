import json
from copy import deepcopy
import time
import tempfile
import unittest
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from bring_api.types import BringItemOperation
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from selfservice.sync import sync_profile
from selfservice.coordination import SynchronizationCoordinator
from bridge.config import BridgeError
from selfservice.vault import Vault
import selfservice.__main__ as ui
from selfservice.instance import InstanceBinding


def entry(i=1, *, checked=False, amount="2", owner=1):
    return {"id": i, "food": {"name": "Milk"}, "unit": {"name": "l"}, "amount": amount,
            "checked": checked, "created_by": {"id": owner}, "shopping_lists": [{"id": 7}]}


def profile():
    return {"schema": 1, "user_id": 1, "tandoor_url": "https://tandoor.invalid",
            "tandoor_token": "private-tandoor-token", "bring_email": "a@example.invalid",
            "bring_password": "private-bring-password", "bring_list_uuid": "bring-list",
            "list_id": 7, "mode": "shared", "links": {}}


class FakeSource:
    rows = []

    def __init__(self, *_):
        pass

    async def current_user_id(self):
        return 1

    async def entries(self):
        return self.rows


class FakeTarget:
    items = {}
    operations = []

    def __init__(self, *_):
        self.api = self

    async def validate_list(self):
        pass

    async def _call(self, method, *args):
        return await method(*args)

    async def get_list(self, _):
        def convert(status):
            return [SimpleNamespace(uuid=k, itemId=v["name"], specification=v["spec"])
                    for k, v in self.items.items() if v["status"] == status]
        return SimpleNamespace(uuid="bring-list", items=SimpleNamespace(
            purchase=convert("purchase"), recently=convert("recently")))

    async def batch_update_list(self, _, item, operation):
        self.operations.append(operation)
        if operation == BringItemOperation.REMOVE:
            self.items.pop(item["uuid"], None)
        else:
            self.items[item["uuid"]] = {"name": item["itemId"], "spec": item["spec"],
                                        "status": "recently" if operation == BringItemOperation.COMPLETE else "purchase"}


class VaultTests(unittest.TestCase):
    def test_secrets_and_grocery_state_are_encrypted_at_rest(self):
        with tempfile.TemporaryDirectory() as directory:
            vault = Vault(directory)
            data = profile()
            data["links"] = {"1": {"t": {"name": "Sensitive food", "spec": "", "checked": False},
                                   "b": {"name": "Sensitive food", "spec": "", "status": "purchase"}}}
            vault.put(data)
            vault.close()
            db = (Path(directory) / "profiles.sqlite3").read_bytes()
            self.assertNotIn(b"private-bring-password", db)
            self.assertNotIn(b"private-tandoor-token", db)
            self.assertNotIn(b"Sensitive food", db)
            vault = Vault(directory)
            self.assertEqual(vault.get(1), data)
            vault.close()


class WebAuthTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.tandoor = web.Application()
        async def prefs(request):
            if request.cookies.get("sessionid") != "valid-session":
                raise web.HTTPUnauthorized()
            return web.json_response([{"user": {"id": 1}}])
        async def lists(request):
            if request.cookies.get("sessionid") != "valid-session":
                raise web.HTTPUnauthorized()
            return web.json_response([{"id": 7, "name": "Privat"}])
        self.tandoor.router.add_get("/api/user-preference/", prefs)
        self.tandoor.router.add_get("/api/shopping-list/", lists)
        async def detail(request):
            if request.headers.get("Authorization") != "Bearer test-token":
                raise web.HTTPUnauthorized()
            return web.json_response({"id": 7})
        self.tandoor.router.add_get("/api/shopping-list/{list_id}/", detail)
        self.source = TestServer(self.tandoor)
        await self.source.start_server()
        self.old_base, self.old_data = ui.BASE, ui.DATA
        ui.BASE = str(self.source.make_url("/")).rstrip("/")
        ui.DATA = Path(self.temp.name)
        self.client = TestClient(TestServer(ui.make_app(InstanceBinding(ui.BASE, '00000000-0000-4000-8000-000000000001'))))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()
        await self.source.close()
        ui.BASE, ui.DATA = self.old_base, self.old_data
        self.temp.cleanup()

    async def test_existing_tandoor_session_only_and_csrf(self):
        anon = await self.client.get("/")
        self.assertEqual(anon.status, 401)
        signed = await self.client.get("/", headers={"Cookie": "sessionid=valid-session"})
        self.assertEqual(signed.status, 200)
        self.assertEqual(signed.headers['Referrer-Policy'], 'same-origin')
        body = await signed.text()
        self.assertIn("Set up connection", body)
        csrf = re.search(r'name=csrf value="([^"]+)"', body).group(1)
        cross = await self.client.post("/disconnect", data={"csrf": csrf},
                                       headers={"Cookie": "sessionid=valid-session", "Origin": "https://other.invalid"})
        self.assertEqual(cross.status, 403)
        invalid = await self.client.post("/disconnect", data={"csrf": "wrong"},
                                         headers={"Cookie": "sessionid=valid-session", "Origin": ui.BASE})
        self.assertEqual(invalid.status, 403)


    async def test_language_selection_and_security(self):
        from selfservice.i18n import LANGUAGE_COOKIE
        for header, expected in (("de-DE,de;q=0.9", "de"), ("en-GB", "en"), ("fr", "en")):
            response = await self.client.get("/", headers={"Cookie": "sessionid=valid-session", "Accept-Language": header})
            self.assertEqual(response.headers["Content-Language"], expected)
            self.assertIn(f'<html lang="{expected}">', await response.text())
        page = await self.client.get("/", headers={"Cookie": "sessionid=valid-session"})
        csrf = re.search(r'name=csrf value="([^"]+)"', await page.text()).group(1)
        headers = {"Cookie": "sessionid=valid-session", "Origin": ui.BASE}
        for invalid_headers, form, expected in (
            ({"Origin": ui.BASE}, {"csrf": csrf, "language": "de"}, 401),
            ({**headers, "Origin": "https://attacker.invalid"}, {"csrf": csrf, "language": "de"}, 403),
            ({"Cookie": "sessionid=valid-session"}, {"csrf": csrf, "language": "de"}, 403),
            ({**headers, "Origin": "null"}, {"csrf": csrf, "language": "de"}, 403),
            ({**headers, "Origin": "https://attacker.invalid", "X-Forwarded-Origin": ui.BASE}, {"csrf": csrf, "language": "de"}, 403),
            ({**headers, "Cookie": "sessionid=expired-session"}, {"csrf": csrf, "language": "de"}, 401),
            (headers, {"language": "de"}, 403),
            (headers, {"csrf": "wrong", "language": "de"}, 403),
            (headers, {"csrf": csrf, "language": "fr"}, 400),
        ):
            response = await self.client.post("/language", data=form, headers=invalid_headers, allow_redirects=False)
            self.assertEqual(response.status, expected)
            self.assertNotIn(LANGUAGE_COOKIE, response.cookies)
        response = await self.client.post("/language", data={"csrf": csrf, "language": "de"}, headers=headers, allow_redirects=False)
        self.assertEqual(response.status, 303)
        preference = response.cookies[LANGUAGE_COOKIE]
        self.assertTrue(preference["secure"])
        self.assertTrue(preference["httponly"])
        self.assertEqual(preference["samesite"], "Lax")
        self.assertEqual(preference["path"], ui.PUBLIC + "/")
        # Model a later HTTPS browser visit; the local test server itself uses HTTP.
        cookies = f"sessionid=valid-session; {LANGUAGE_COOKIE}={preference.value}"
        later = await self.client.get("/", headers={"Cookie": cookies, "Accept-Language": "en-US"})
        self.assertIn("Verbindung", await later.text())
        self.assertEqual(later.headers["Content-Language"], "de")
        anon = await self.client.get("/", headers={"Cookie": f"{LANGUAGE_COOKIE}=de"})
        self.assertEqual(anon.status, 401)
        self.assertIn("anmelden", await anon.text())
        denied = await self.client.post("/disconnect", data={"csrf": "wrong"}, headers={**headers, "Cookie": cookies})
        self.assertEqual(denied.status, 403)

    async def test_old_connect_form_cannot_bypass_preview(self):
        page = await self.client.get("/", headers={"Cookie": "sessionid=valid-session"})
        csrf = re.search(r'name=csrf value="([^"]+)"', await page.text()).group(1)
        response = await self.client.post("/connect", data={"csrf": csrf},
            headers={"Cookie": "sessionid=valid-session", "Origin": ui.BASE}, allow_redirects=False)
        self.assertEqual(response.status, 409)
        self.assertIsNone(self.client.server.app["vault"].get(1))

    async def test_malformed_identity_fails_closed(self):
        for payload in ([None], [{"user": None}], [{"user": {"id": True}}], []):
            with patch.object(ui, "api_json", AsyncMock(return_value=payload)):
                response = await self.client.get("/", headers={"Cookie": "sessionid=valid-session"})
                self.assertEqual(response.status, 401)

    async def test_profile_isolation_disconnect_and_output_escaping(self):
        first, second = profile(), {**profile(), "user_id": 2, "list_id": 8, "bring_list_uuid": "other-list"}
        first["last_error"] = "private-password <script>alert(1)</script>"
        self.client.server.app["vault"].put(first)
        self.client.server.app["vault"].put(second)
        response = await self.client.get("/", headers={"Cookie": "sessionid=valid-session"})
        body = await response.text()
        self.assertNotIn("private-password", body)
        self.assertNotIn("<script>", body)
        csrf = re.search(r'name=csrf value="([^"]+)"', body).group(1)
        revision = re.search(r'action="/bring-sync/disconnect".*?name="revision" value="([^"]+)"', body, re.S).group(1)
        response = await self.client.post("/disconnect", data={"csrf": csrf, "confirm": "yes", "revision": revision},
                                          headers={"Cookie": "sessionid=valid-session", "Origin": ui.BASE}, allow_redirects=False)
        self.assertEqual(response.status, 303)
        self.assertEqual(response.headers["Location"], ui.PUBLIC + "/")
        self.assertIsNone(self.client.server.app["vault"].get(1))
        self.assertEqual(self.client.server.app["vault"].get(2), second)

    async def test_upstream_failure_does_not_expose_exception(self):
        with patch.object(ui, "api_json", AsyncMock(side_effect=RuntimeError("secret-token"))):
            response = await self.client.get("/", headers={"Cookie": "sessionid=valid-session"})
            self.assertEqual(response.status, 500)
            self.assertNotIn("secret-token", await response.text())
            self.assertEqual(response.headers["Cache-Control"], "no-store")

    async def test_disconnect_rejects_expanded_connection_with_localized_conflict_and_keeps_ciphertext(self):
        from selfservice.i18n import translate
        vault = self.client.server.app['vault']
        page = await self.client.get('/', headers={'Cookie': 'sessionid=valid-session'})
        csrf = re.search(r'name=csrf value="([^"]+)"', await page.text()).group(1)
        document = {**profile(), 'schema': 2,
                    'source_selection': {'list_ids': [7, 8], 'include_unassigned': True},
                    'links': {'1': {'t': {'name': 'Private food', 'spec': '2 l', 'checked': False},
                                    'b': {'name': 'Private food', 'spec': '2 l', 'status': 'purchase'},
                                    'missing': 2, 'missing_since': 1000, 'notice': 'Private conflict'}},
                    'last_success': 1234, 'last_error': 'sync_warning'}
        saved = vault.create_connection(1, document)
        before = vault.db.execute('SELECT * FROM connections').fetchall()
        changes = vault.db.total_changes
        with patch.object(self.client.server.app['setup'], 'discard') as discard:
            for language in ('en', 'de'):
                with self.subTest(language=language):
                    response = await self.client.post('/disconnect',
                        data={'csrf': csrf, 'confirm': 'yes'},
                        headers={'Cookie': 'sessionid=valid-session', 'Origin': ui.BASE,
                                 'Accept-Language': language}, allow_redirects=False)
                    self.assertEqual(response.status, 409)
                    self.assertEqual(response.headers['Content-Language'], language)
                    self.assertEqual(response.headers['Cache-Control'], 'no-store')
                    body = await response.text()
                    self.assertIn(translate(language, 'disconnect_changed'), body)
                    for secret in (saved['tandoor_token'], saved['bring_password'], saved['bring_email'],
                                   saved['bring_list_uuid'], saved['connection_id'], 'Private food', 'Private conflict'):
                        self.assertNotIn(secret, body)
                    self.assertEqual(vault.db.total_changes, changes)
                    self.assertEqual(vault.db.execute('SELECT * FROM connections').fetchall(), before)
                    self.assertEqual(vault.get_connection(1, saved['connection_id']), saved)
            discard.assert_not_called()


class SyncTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.profile = profile()
        FakeSource.rows = [entry()]
        FakeTarget.items = {}
        FakeTarget.operations = []
        self.writes = []
        self.sync_vault = None
        self.sync_temp = None
        self.patches = [patch("selfservice.sync.TandoorClient", FakeSource),
                        patch("selfservice.sync.BringClient", FakeTarget),
                        patch("selfservice.sync.tandoor_detail", new_callable=AsyncMock, return_value=None),
                        patch("selfservice.sync.tandoor_write", new_callable=AsyncMock)]
        self.patches.append(patch('selfservice.sync.reconciliation_source_access', AsyncMock(return_value=True)))
        self.mocks = [p.start() for p in self.patches]
        async def mutate_source(session, config, key, method, payload=None):
            if method == 'DELETE':
                FakeSource.rows = [r for r in FakeSource.rows if str(r['id']) != key]
                self.mocks[2].return_value = None
            else:
                for r in FakeSource.rows:
                    if str(r['id']) == key:
                        r.update(payload)
                detail = self.mocks[2].return_value
                if isinstance(detail, dict) and str(detail.get('id')) == key:
                    detail.update(payload)
        self.mocks[3].side_effect = mutate_source

    async def asyncTearDown(self):
        if self.sync_vault is not None:
            self.sync_vault.close()
            self.sync_temp.cleanup()
        for p in self.patches:
            p.stop()

    async def run_sync(self):
        # Every engine regression now exercises the real durable adapter. A
        # schema-1 replacement fixture denotes a fresh local setup, retaining the
        # remote state for the original reconnection assertions.
        if self.profile['schema'] == 1 or self.sync_vault is None:
            if self.sync_vault is not None:
                self.sync_vault.close(); self.sync_temp.cleanup()
            self.sync_temp = tempfile.TemporaryDirectory()
            self.sync_vault = Vault(self.sync_temp.name)
            if self.profile['schema'] == 1:
                self.sync_vault.put(self.profile)
            else:
                data = {k:v for k,v in self.profile.items() if k not in ('connection_id','revision')}
                self.sync_vault.create_connection(1, data, cid=self.profile['connection_id'])
            self.profile = self.sync_vault.list_connections(1)[0]
        else:
            # Persist intentional synthetic fixture edits before the worker reads.
            self.sync_vault.save_connection(1, self.profile['connection_id'], self.profile)
        coordinator = SynchronizationCoordinator(self.sync_vault, 1, self.profile['connection_id'])
        def save(data):
            coordinator.save(data)
            self.writes.append(json.dumps(data))
        await sync_profile(self.profile, None, save, ownership=coordinator)

    async def test_bidirectional_status_and_source_edit(self):
        await self.run_sync()
        self.assertEqual(len(FakeTarget.items), 1)
        ident = next(iter(FakeTarget.items))
        FakeTarget.items[ident]["status"] = "recently"
        await self.run_sync()
        self.mocks[3].assert_awaited_with(None, unittest.mock.ANY, "1", "PATCH", {"checked": True})
        FakeSource.rows = [entry(checked=True)]
        await self.run_sync()
        FakeSource.rows = [entry(checked=False, amount="3")]
        await self.run_sync()
        self.assertEqual(FakeTarget.items[ident], {"name": "Milk", "spec": "3 l", "status": "purchase"})

    async def test_legacy_bring_removal_never_deletes_tandoor(self):
        await self.run_sync()
        FakeTarget.items.clear()
        self.profile['links']['1'].update(missing=2,missing_since=time.time()-601)
        await self.run_sync()
        self.mocks[3].assert_not_awaited()
        await self.run_sync()
        self.mocks[3].assert_not_awaited()
        self.assertIn('1',self.profile['links'])

    async def test_old_checked_entry_not_interpreted_as_deleted(self):
        await self.run_sync()
        FakeSource.rows = []
        self.mocks[2].return_value = entry(checked=True)
        await self.run_sync()
        self.assertEqual(len(FakeTarget.items), 1)
        self.mocks[3].assert_not_awaited()

    async def test_simultaneous_edits_pause_without_overwriting(self):
        await self.run_sync()
        ident = next(iter(FakeTarget.items))
        FakeSource.rows = [entry(amount="4")]
        FakeTarget.items[ident]["spec"] = "Organic please"
        await self.run_sync()
        self.assertEqual(FakeTarget.items[ident]["spec"], "Organic please")
        self.assertIn("sync_warning", self.profile["last_error"])

    async def test_unmanaged_items_and_other_users_are_untouched(self):
        self.profile["mode"] = "own"
        FakeSource.rows = [entry(owner=2)]
        FakeTarget.items = {"unmanaged": {"name": "Unmanaged", "spec": "", "status": "purchase"}}
        await self.run_sync()
        self.assertEqual(set(FakeTarget.items), {"unmanaged"})
        self.assertEqual(FakeTarget.operations, [])
        self.mocks[3].assert_not_awaited()

    async def test_recent_history_truncation_never_deletes_tandoor(self):
        await self.run_sync()
        link = self.profile["links"]["1"]
        link["b"]["status"] = "recently"
        FakeTarget.items.clear()
        for _ in range(3):
            await self.run_sync()
        self.mocks[3].assert_not_awaited()

    async def test_reappearance_resets_deletion_confirmation(self):
        await self.run_sync()
        items = dict(FakeTarget.items)
        FakeTarget.items.clear()
        await self.run_sync()
        FakeTarget.items = items
        await self.run_sync()
        self.assertEqual(self.profile["links"]["1"]["missing"], 0)
        self.assertNotIn("missing_since", self.profile["links"]["1"])
        FakeTarget.items.clear()
        await self.run_sync()
        self.mocks[3].assert_not_awaited()

    async def test_malformed_detail_cannot_trigger_deletion(self):
        await self.run_sync()
        FakeSource.rows = []
        operations = list(FakeTarget.operations)
        now = time.time()
        malformed = ({"id": 1}, {"id": 99}, {"id": 1, "shopping_lists": [None]})
        for offset, detail in zip((0, 120, 360), malformed, strict=True):
            self.mocks[2].return_value = detail
            with patch('selfservice.sync.time.time', return_value=now + offset), self.assertRaises(BridgeError):
                await self.run_sync()
            self.assertEqual(FakeTarget.operations, operations)
            self.mocks[3].assert_not_awaited()

    async def test_legacy_tandoor_absence_preserves_tracked_and_unmanaged_items(self):
        await self.run_sync()
        FakeTarget.items["unmanaged"] = {"name": "Other", "spec": "", "status": "purchase"}
        FakeSource.rows = []
        before=deepcopy(self.profile['links']);items=deepcopy(FakeTarget.items)
        await self.run_sync()
        self.assertEqual(FakeTarget.items,items)
        self.assertEqual(self.profile['links'],before)

    async def test_reconnection_rejects_stale_bring_content_without_writes(self):
        await self.run_sync()
        identifier = next(iter(FakeTarget.items))
        old = dict(FakeTarget.items[identifier])
        count = len(FakeTarget.operations)
        self.profile = profile()
        FakeSource.rows = [entry(amount='5')]
        for _ in range(2):
            await self.run_sync()
            self.assertEqual(self.profile['links'], {})
            self.assertEqual(self.profile['last_error'], 'reconciliation_required')
            self.assertEqual(FakeTarget.items[identifier], old)
            self.assertEqual(len(FakeTarget.operations), count)
        self.mocks[3].assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
