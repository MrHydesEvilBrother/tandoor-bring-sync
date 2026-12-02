"""Exercise the pinned real SDK against local HTTP; never contact Bring."""
import unittest
import uuid
from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer
from yarl import URL
from bring_api.types import BringItemOperation
from bridge.bring import BringClient, BringUnavailableError, BringAuthenticationError
from bridge.config import Config


class BringDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_client_supplied_fresh_uuid_survives_sdk_and_locale_round_trip(self):
        old_uuid, new_uuid = str(uuid.uuid4()), str(uuid.uuid4())
        hidden = {'uuid': old_uuid, 'itemId': 'Milch', 'specification': '1 l'}
        items = {old_uuid: hidden.copy()}

        async def add(request):
            changes = (await request.json())['changes']
            self.assertEqual(len(changes), 1)
            change = changes[0]
            self.assertEqual(change['operation'], 'TO_PURCHASE')
            self.assertEqual(change['uuid'], new_uuid)
            self.assertEqual(change['itemId'], 'Milch')
            items[change['uuid']] = {'uuid': change['uuid'], 'itemId': change['itemId'],
                                      'specification': change['spec']}
            return web.Response(status=204)

        async def read(_):
            return web.json_response({'uuid': 'list', 'status': 'REGISTERED',
                                      'items': {'purchase': [item for key, item in items.items() if key != old_uuid],
                                                'recently': []}})

        app = web.Application()
        app.router.add_put('/v2/bringlists/list/items', add)
        app.router.add_get('/v2/bringlists/list', read)
        async with TestServer(app) as server, ClientSession() as session:
            client = BringClient(session, Config(bring_email='synthetic@example.invalid',
                                                bring_password='synthetic', bring_list_uuid='list'))
            client.logged_in = True
            client.api.url = URL(str(server.make_url('/')).rstrip('/'))
            client.api._expires_at = 3600
            client.api.user_locale = 'en-US'
            client.api._Bring__translations = {'en-US': {'Milch': 'Milk'}}
            self.assertEqual(client.reactivation_name('Milk'), ('Milch', 'Milk'))
            self.assertEqual(client.reactivation_name('Milch'), ('Milch', 'Milk'))
            await client.add({'uuid': new_uuid, 'itemId': 'Milk', 'spec': '2 l'})
            loaded = await client._call(client.api.get_list, 'list')
            [(item_id, name, spec)] = [(item.uuid, item.itemId, item.specification)
                                      for item in loaded.items.purchase]
            self.assertEqual((item_id, name, spec), (new_uuid, 'Milk', '2 l'))
            self.assertEqual(items[old_uuid], hidden)

    async def test_gateway_and_auth_errors_send_one_shopping_write_only(self):
        for status in (401,502,503,504):
            with self.subTest(status=status):
                received=[]
                async def mutate(request):
                    received.append((request.method,await request.json()))
                    return web.json_response({'message':'synthetic gateway failure','error':'synthetic','error_description':'synthetic','errorcode':status},status=status)
                app=web.Application();app.router.add_put('/v2/bringlists/list/items',mutate)
                async with TestServer(app) as server,ClientSession() as session:
                    client=BringClient(session,Config(bring_email='synthetic@example.invalid',bring_password='synthetic'))
                    client.logged_in=True;client.api.url=URL(str(server.make_url('/')).rstrip('/'))
                    client.api._expires_at=3600
                    with self.assertRaises((BringUnavailableError,BringAuthenticationError)):
                        await client._call(client.api.batch_update_list,'list',
                            {'uuid':'synthetic-item','itemId':'Milk','spec':'2 l'},BringItemOperation.ADD)
                    self.assertEqual(len(received),1)
                    self.assertEqual(received[0][0],'PUT')
                    self.assertEqual(received[0][1]['changes'][0]['uuid'],'synthetic-item')

    async def test_verification_get_does_not_send_cached_etag(self):
        conditional=[]
        async def read(request):
            conditional.append(request.headers.get('If-None-Match'))
            return web.Response(text='fresh',headers={'ETag':'synthetic-etag'})
        app=web.Application();app.router.add_get('/observed',read)
        async with TestServer(app) as server,ClientSession() as session:
            client=BringClient(session,Config(bring_email='synthetic@example.invalid',bring_password='synthetic'))
            client.api._expires_at=3600
            for _ in range(2):
                self.assertEqual(await client.api._request('GET',URL(str(server.make_url('/observed')))),'fresh')
            self.assertEqual(conditional,[None,None])


    async def test_lost_put_response_is_not_retried_by_aiohttp(self):
        calls=[]
        async def lost(request):
            calls.append(await request.json())
            request.transport.close()
            return web.Response()
        app=web.Application();app.router.add_put('/v2/bringlists/list/items',lost)
        async with TestServer(app) as server,ClientSession() as session:
            client=BringClient(session,Config(bring_email='synthetic@example.invalid',bring_password='synthetic'))
            client.logged_in=True;client.api.url=URL(str(server.make_url('/')).rstrip('/'));client.api._expires_at=3600
            with self.assertRaises(BringUnavailableError):
                await client._call(client.api.batch_update_list,'list',
                    {'uuid':'synthetic-item','itemId':'Milk','spec':'2 l'},BringItemOperation.ADD)
            self.assertEqual(len(calls),1)

    async def test_write_redirect_is_not_followed(self):
        calls=[]
        async def redirect(request):
            calls.append('original')
            raise web.HTTPTemporaryRedirect('/redirected')
        async def redirected(request):
            calls.append('redirected')
            return web.Response()
        app=web.Application();app.router.add_put('/v2/bringlists/list/items',redirect)
        app.router.add_put('/redirected',redirected)
        async with TestServer(app) as server,ClientSession() as session:
            client=BringClient(session,Config(bring_email='synthetic@example.invalid',bring_password='synthetic'))
            client.logged_in=True;client.api.url=URL(str(server.make_url('/')).rstrip('/'));client.api._expires_at=3600
            await client._call(client.api.batch_update_list,'list',
                {'uuid':'synthetic-item','itemId':'Milk','spec':'2 l'},BringItemOperation.ADD)
            self.assertEqual(calls,['original'])

    async def test_login_does_not_follow_a_credential_bearing_redirect(self):
        calls = []

        async def redirect(request):
            calls.append(request.path)
            raise web.HTTPTemporaryRedirect('/other-endpoint')

        async def other(request):
            calls.append(request.path)
            return web.Response()

        app = web.Application()
        app.router.add_post('/v2/bringauth', redirect)
        app.router.add_post('/other-endpoint', other)
        async with TestServer(app) as server, ClientSession() as session:
            client = BringClient(session, Config(bring_email='synthetic@example.invalid', bring_password='synthetic'))
            client.api.url = URL(str(server.make_url('/')).rstrip('/'))
            with self.assertRaises(BringUnavailableError):
                await client.lists()
            self.assertEqual(calls, ['/v2/bringauth'])

    async def test_tandoor_delete_uses_the_same_no_retry_session_policy(self):
        import aiohttp
        from selfservice.sync import tandoor_write
        calls=[]
        async def lost(request):
            calls.append(request.method);request.transport.close();return web.Response()
        app=web.Application();app.router.add_delete('/api/shopping-list-entry/1/',lost)
        async with TestServer(app) as server,ClientSession() as session:
            config=Config(tandoor_url=str(server.make_url('/')).rstrip('/'),tandoor_token='synthetic',
                          bring_email='synthetic@example.invalid',bring_password='synthetic')
            BringClient(session,config) # the engine constructs both clients before delivery
            with self.assertRaises(aiohttp.ClientError):await tandoor_write(session,config,'1','DELETE')
            self.assertEqual(calls,['DELETE'])
