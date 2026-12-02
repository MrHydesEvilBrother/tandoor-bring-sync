"""Bound response bytes before decoding and quantities before synchronization."""
import gzip
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer
from yarl import URL

from bridge.bring import BringClient
from bridge.config import BridgeError, Config
from bridge.http import MAX_BODY, MAX_BRING_ITEMS, UpstreamBodyError
from bridge.tandoor import TandoorClient
from selfservice.setup import FlowError, tandoor_lists
from selfservice.sync import bring_snapshot


class UpstreamLimitTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        app = web.Application()
        for path in ('/api/shopping-list-entry/', '/api/shopping-list/', '/v2/bringauth', '/test-response'):
            app.router.add_route('*', path, self.answer)
        self.server = await self.enterAsyncContext(TestServer(app))
        self.session = await self.enterAsyncContext(ClientSession())
        self.config = Config(tandoor_url=str(self.server.make_url('/')).rstrip('/'),
                             tandoor_token='synthetic', bring_password='synthetic')
        self.source = TandoorClient(self.session, self.config)
        self.payload = []
        self.encoding = None
        self.stream = False
        self.requests = []

    async def answer(self, request):
        self.requests.append((request.path, request.headers.get('Accept-Encoding')))
        if self.encoding:
            return web.Response(body=gzip.compress(b'x' * (3 * MAX_BODY)),
                                headers={'Content-Encoding': self.encoding, 'Content-Type': 'application/json'})
        if self.stream:
            response = web.StreamResponse(headers={'Content-Type': 'application/json'})
            await response.prepare(request)
            try:
                for _ in range(4):
                    await response.write(b'x' * 128)
                await response.write_eof()
            except ConnectionResetError:
                pass  # Expected when the client stops at the limit.
            return response
        if isinstance(self.payload, bytes):
            return web.Response(body=self.payload, content_type='application/json')
        return web.json_response(self.payload)

    async def test_streamed_and_declared_oversize_rejected_in_tandoor_and_bring(self):
        # Use a small wire limit to exercise both actual content length and
        # the streaming counter without transferring large synthetic data.
        import bridge.http as http
        original = http.read_body

        async def limited(response, limit=MAX_BODY):
            return await original(response, min(limit, 256))

        client = BringClient(self.session, self.config)
        client.api.url = URL(self.config.tandoor_url)
        with patch.object(http, 'read_body', side_effect=limited), patch('bridge.bring.read_body', side_effect=limited):
            for streaming in (False, True):
                self.stream = streaming
                self.payload = b'x' * 257
                with self.subTest(streaming=streaming), self.assertRaises(UpstreamBodyError):
                    await self.source.entries()
                with self.assertRaises(UpstreamBodyError):
                    await client.lists()
        self.assertTrue(all(encoding == 'identity' for _, encoding in self.requests))

    async def test_compressed_bodies_rejected_without_decompression(self):
        self.encoding = 'gzip'
        with self.assertRaisesRegex(UpstreamBodyError, 'encoding'):
            await self.source.entries()
        client = BringClient(self.session, self.config)
        client.api.url = URL(self.config.tandoor_url)
        with self.assertRaisesRegex(UpstreamBodyError, 'encoding'):
            await client.lists()

    async def test_collection_quota_rejects_oversized_count_immediately(self):
        self.payload = {'count': 1000, 'results': [], 'next': '?page=2'}
        with self.assertRaisesRegex(BridgeError, '1000'):
            await self.source.entries()
        self.payload = {'count': 2001, 'results': [], 'next': '?page=2'}
        with self.assertRaises(FlowError):
            await tandoor_lists(self.session, self.config)
        self.assertEqual(len(self.requests), 2)

    async def test_malformed_json_is_an_error_and_combined_items_are_bounded(self):
        self.payload = b'[' * 1200
        with self.assertRaises(UpstreamBodyError):
            await self.source.entries()
        self.payload = b'{'
        with self.assertRaises(FlowError):
            await tandoor_lists(self.session, self.config)
        with self.assertRaisesRegex(BridgeError, 'item count'):
            bring_snapshot(SimpleNamespace(items=SimpleNamespace(
                purchase=[None] * MAX_BRING_ITEMS, recently=[None])))
