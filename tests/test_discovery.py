"""Exercise list retrieval boundaries with local HTTP responses and fake clients."""
import unittest
from unittest.mock import AsyncMock
from types import SimpleNamespace
from aiohttp import web, ClientSession
from aiohttp.test_utils import TestServer
from bridge.config import Config
from bridge.bring import BringClient, BringAuthenticationError, BringUnavailableError
from bring_api.exceptions import BringAuthException, BringException
from selfservice.setup import tandoor_lists, validate_bring_lists, FlowError


class DiscoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_tandoor_list_pagination_and_external_next_link(self):
        calls = []
        next_link = '?page=2'
        async def handler(request):
            calls.append(request.headers.get('Authorization'))
            if request.query.get('page') == '2':
                return web.json_response({'count': 2, 'results': [{'id': 8, 'name': 'Second'}], 'next': None})
            return web.json_response({'count': 2, 'results': [{'id': 7, 'name': 'First'}], 'next': next_link})
        app = web.Application()
        app.router.add_get('/api/shopping-list/', handler)
        async with TestServer(app) as server, ClientSession() as session:
            cfg = Config(tandoor_url=str(server.make_url('/')).rstrip('/'), tandoor_token='test-token')
            rows = await tandoor_lists(session, cfg)
            self.assertEqual([row['id'] for row in rows], [7, 8])
            self.assertEqual(calls, ['Bearer test-token'] * 2)
            next_link = 'https://attacker.invalid/api/shopping-list/'
            with self.assertRaises(FlowError):
                await tandoor_lists(session, cfg)
            self.assertEqual(len(calls), 3)

    async def test_invalid_or_incomplete_tandoor_list_response_fails_closed(self):
        payloads = [None, [{'id': True, 'name': 'Invalid'}], {'count': 2, 'results': [{'id': 1, 'name': 'Missing'}], 'next': None},
                    [{'id': 1, 'name': 'A'}, {'id': 1, 'name': 'B'}]]
        async def handler(_):
            return web.json_response(payloads[0])
        app = web.Application()
        app.router.add_get('/api/shopping-list/', handler)
        async with TestServer(app) as server, ClientSession() as session:
            cfg = Config(tandoor_url=str(server.make_url('/')).rstrip('/'), tandoor_token='test-token')
            while payloads:
                with self.assertRaises(FlowError):
                    await tandoor_lists(session, cfg)
                payloads.pop(0)

    async def test_bring_login_and_service_failures_are_distinguished(self):
        client = BringClient(None, Config(bring_email='test@example.invalid', bring_password='test'))
        client.api = SimpleNamespace(login=AsyncMock(side_effect=BringAuthException('private')), load_lists=AsyncMock())
        with self.assertRaises(BringAuthenticationError):
            await client.lists()
        client.api.login.side_effect = None
        client.api.load_lists.side_effect = BringException('private')
        with self.assertRaises(BringUnavailableError):
            await client.lists()

    def test_duplicate_names_are_allowed_but_duplicate_uuids_are_rejected(self):
        rows = [{'name': 'Shared', 'uuid': 'first'}, {'name': 'Shared', 'uuid': 'second'}]
        self.assertEqual(validate_bring_lists(rows), rows)
        with self.assertRaises(FlowError):
            validate_bring_lists([rows[0], rows[0]])
        with self.assertRaises(FlowError):
            validate_bring_lists([{'name': 'Missing UUID'}])
