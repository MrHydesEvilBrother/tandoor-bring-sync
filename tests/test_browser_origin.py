"""Keep browser serialization separate from AUTH-01's stored identity."""
import asyncio
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
from urllib.parse import urlsplit

from aiohttp.test_utils import TestClient, TestServer
from multidict import CIMultiDict

from bridge.tandoor import same_endpoint
import selfservice.__main__ as ui
from selfservice.identity import source_item_uuid
from selfservice.instance import InstanceBinding, InstanceBindingError
from selfservice.origin import browser_https_origin
from selfservice.vault import Vault
from test_connections import state


INSTALLATION = '26a2bd81-a969-484f-869e-efbdf60f9491'


class BrowserOriginTests(unittest.IsolatedAsyncioTestCase):
    async def idle(self, _):
        await asyncio.Future()

    async def test_strict_posts_with_normalized_origin_preserve_storage_and_uuids(self):
        for configured, canonical in (
            ('https://Tandoor.Example.Invalid:443', 'https://tandoor.example.invalid'),
            ('https://Tandoor.Example.Invalid:8443', 'https://tandoor.example.invalid:8443'),
        ):
            with self.subTest(configured=configured), tempfile.TemporaryDirectory() as directory, \
                    patch.object(ui, 'BASE', configured), patch.object(ui, 'DATA', Path(directory)), \
                    patch.object(ui, 'worker', self.idle), \
                    patch.object(ui, 'api_json', AsyncMock(return_value=[{'user': {'id': 1}}])):
                ui.validate_runtime()
                binding = InstanceBinding(configured, INSTALLATION)
                vault = Vault(directory, instance=binding)
                original = vault.create_connection(1, {**state(), 'schema': 2, 'tandoor_url': configured})
                expected = source_item_uuid(original, '1')
                vault.close()
                async with TestClient(TestServer(ui.make_app(binding))) as client:
                    vault = client.server.app['vault']
                    csrf = ui.csrf_token(vault, 'synthetic')
                    for origins, token, status in (
                        ([canonical], csrf, 303),
                        ([canonical], 'invalid', 403),
                        ([configured], csrf, 403),
                        (['https://tandoor.example.invalid:9443'], csrf, 403),
                        (['https://foreign.example.invalid'], csrf, 403),
                        ([canonical, canonical], csrf, 403),
                        (['null'], csrf, 403),
                        ([], csrf, 403),
                    ):
                        headers = CIMultiDict([('Cookie', 'sessionid=synthetic')] +
                                              [('Origin', origin) for origin in origins])
                        response = await client.post('/language', headers=headers,
                            data={'csrf': token, 'language': 'de'}, allow_redirects=False)
                        self.assertEqual(response.status, status)
                        await response.read()
                    document = vault.get_connection(1, original['connection_id'])
                    self.assertEqual(document, original)
                    self.assertEqual(source_item_uuid(document, '1'), expected)
                # Even the canonical browser alias cannot replace the original
                # installation string when opening the existing storage.
                with self.assertRaises(InstanceBindingError):
                    Vault(directory, instance=InstanceBinding(canonical, INSTALLATION))

    def test_ambiguous_syntax_is_rejected_and_ipv6_is_serialized(self):
        self.assertEqual(browser_https_origin('https://[2001:0DB8:0000::1]:443'), 'https://[2001:db8::1]')
        for invalid in ('https://host.invalid?', 'https://host.invalid#', 'https://host.invalid:',
                        'https://host.invalid:0', 'https://host.invalid:65536', 'https://tandoor.invalid\n',
                        'https://127.1', 'https://0x7f000001', 'https://[::1]junk',
                        'https://user@host.invalid', 'https://host.invalid\\other'):
            with self.subTest(invalid=invalid), self.assertRaises(RuntimeError):
                browser_https_origin(invalid)

    def test_pagination_accepts_the_browser_alias_and_rejects_other_targets(self):
        expected = urlsplit('https://TANDOOR.example.invalid:443/api/shopping-list/')
        for url, valid in (('https://tandoor.example.invalid/api/shopping-list/?page=2', True),
                           ('https://tandoor.example.invalid:8443/api/shopping-list/', False),
                           ('https://user@tandoor.example.invalid/api/shopping-list/', False),
                           ('https://foreign.example.invalid/api/shopping-list/', False),
                           ('https://tandoor.example.invalid/api/user-preference/', False)):
            self.assertEqual(same_endpoint(urlsplit(url), expected), valid)
