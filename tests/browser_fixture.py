"""Local mocked UI for browser checks/screenshots; never deploy this fixture."""
import asyncio
import sys
import tempfile
import time
import uuid
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer

# Allow running this fixture directly from the repository root.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import selfservice.__main__ as ui
from selfservice.instance import InstanceBinding
import selfservice.setup as setup
import selfservice.mapping_review as mapping_review
from bridge.config import Config
from selfservice.sync import item_uuid
from selfservice.identity import source_item_uuid
from selfservice.diagnostics import observation
import selfservice.sync as sync
from dataclasses import replace


async def main():
    with tempfile.TemporaryDirectory() as directory:
        ui.DATA = Path(directory)
        ui.BASE = 'http://127.0.0.1:8765'
        source = SimpleNamespace(current_user_id=AsyncMock(return_value=1), entries=AsyncMock(return_value=[
            {'id': index, 'food': {'name': name}, 'unit': None, 'amount': '1', 'checked': False,
             'created_by': {'id': 1}, 'shopping_lists': [{'id': 7}]}
            for index, name in enumerate(('Oat milk', 'Tomatoes', 'Sourdough bread', 'Olive oil', 'Apples'), 1)] + [
            {'id':6,'food':{'name':'Independent synthetic item'},'unit':None,'amount':'1','checked':False,
             'created_by':{'id':1},'shopping_lists':[{'id':9}]}]))
        original_entries = deepcopy(source.entries.return_value)
        recovery_items = None
        async def api_json(_, url, *, cookie=None):
            if cookie != 'browser-test-session':
                raise web.HTTPUnauthorized(text='login_required')
            return [{'user': {'id': 1}}]
        ui.api_json = api_json
        ui.TandoorClient = setup.TandoorClient = lambda *_: source
        mapping_review.TandoorClient = lambda *_: source
        mapping_review.tandoor_detail = AsyncMock(return_value=None)
        async def lists(*_):
            return [{'id': 7, 'name': 'Weekly meal plan'}, {'id': 8, 'name': 'Weekend baking'}, {'id':9,'name':'Independent errands'}]
        ui.tandoor_lists = setup.tandoor_lists = lists
        target = SimpleNamespace(lists=AsyncMock(return_value=[{'uuid': 'weekly', 'name': 'Family groceries'},
            {'uuid': 'weekend', 'name': 'Weekend shopping'}]), api=SimpleNamespace(uuid="06d56ded-cdbc-4fe7-8ce4-6b87daebd31e"))
        target.api.get_list = AsyncMock(return_value=SimpleNamespace(uuid='weekly',
            items=SimpleNamespace(purchase=[SimpleNamespace(uuid=item_uuid({'tandoor_url': 'http://127.0.0.1:8765', 'list_id': 7}, '1'),
                itemId='<Older oat milk>', specification='old amount')], recently=[])))
        initial_items = target.api.get_list.return_value.items
        def initial_snapshot(destination):
            if recovery_items is not None:
                return SimpleNamespace(uuid=destination,status='REGISTERED',items=SimpleNamespace(**{
                    status:[SimpleNamespace(uuid=key,itemId=value['name'],specification=value['spec'])
                            for key,value in recovery_items.items() if value['status']==status]
                    for status in ('purchase','recently')}))
            items=deepcopy(initial_items)
            draft=internal.app['setup'].get(1,ui.csrf_token(internal.app['vault'],'browser-test-session'))
            # Seed an unequal deterministic match for new setup; source-edit
            # scenarios retain the unrelated legacy UUID from initial_items.
            if draft and not draft.get('editing') and 'source_selection' in draft and 'bring_uuid' in draft:
                items.purchase[0].uuid=source_item_uuid(setup.setup_document(ui.BASE,1,
                    {**draft,'mode':draft.get('mode','own')}),'1')
            return SimpleNamespace(uuid=destination,status='REGISTERED',
                items=items if destination=='weekly' else SimpleNamespace(purchase=[],recently=[]))
        target.api.get_list.side_effect = initial_snapshot
        async def call(method, *args):
            return await method(*args)
        target._call = call
        setup.BringClient = lambda *_: target
        mapping_review.BringClient = lambda *_: target
        from selfservice import renewal
        renewal.BringClient = lambda *_: target
        renewal.TandoorClient = lambda *_: source
        renewal.tandoor_lists = lists
        target.api.batch_update_list = AsyncMock(side_effect=AssertionError('Review must not write remotely'))
        target.validate_list = AsyncMock()
        target.reactivation_name = lambda name: (name, name)
        sync.TandoorClient = lambda *_: source
        sync.BringClient = lambda *_: target
        original_config = sync.config_for
        sync.config_for = renewal.config_for = lambda document: replace(original_config(document),allow_http=True)
        sync.reconciliation_source_access = AsyncMock(return_value=True)
        sync.tandoor_detail = AsyncMock(return_value=None)
        async def recovery_write(session,cfg,key,method,payload):
            assert method=='PATCH' and set(payload)=={'checked'}
            from selfservice.ledger import _intent
            current=internal.app['vault'].list_connections(1)[0]
            assert _intent(internal.app['vault'],current,key)['state']=='attempted'
            next(row for row in source.entries.return_value if str(row['id'])==key).update(payload)
        sync.tandoor_write = AsyncMock(side_effect=recovery_write)
        setup.Config = lambda **kwargs: Config(**kwargs, allow_http=True)
        async def idle(_):
            await asyncio.Future()
        ui.worker = idle
        internal = TestServer(ui.make_app(InstanceBinding(ui.BASE, '00000000-0000-4000-8000-000000000001')))
        await internal.start_server()
        async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as proxy:
            async def route(request):
                tail = request.match_info['tail']
                headers = {key: request.headers[key] for key in ('Cookie', 'Origin', 'Content-Type', 'Accept-Language') if key in request.headers}
                async with proxy.request(request.method, internal.make_url('/' + tail), headers=headers,
                                         data=await request.read() if request.can_read_body else None,
                                         allow_redirects=False) as response:
                    outgoing = web.Response(body=await response.read(), status=response.status)
                    # Match the production response policy, including redirect cookies.
                    # Omitting Referrer-Policy hides browser-generated Origin: null.
                    for key in ('Content-Type', 'Content-Language', 'Content-Security-Policy', 'Cache-Control',
                                'Referrer-Policy', 'X-Content-Type-Options', 'X-Frame-Options',
                                'Strict-Transport-Security', 'Permissions-Policy', 'Vary', 'Location', 'Set-Cookie'):
                        if key in response.headers:
                            outgoing.headers.popall(key, None)
                            for value in response.headers.getall(key):
                                outgoing.headers.add(key, value)
                    return outgoing
            front = web.Application()
            async def fresh_installation(request):
                if request.cookies.get('sessionid') != 'browser-test-session':
                    raise web.HTTPUnauthorized()
                from selfservice.vault import Vault
                internal.app['vault'].close()
                internal.app['vault'] = Vault(Path(directory) / uuid.uuid4().hex, instance=internal.app['instance_binding'])
                for key in ('setup','mapping_review','disconnect'):
                    internal.app[key] = setup.SetupStore(internal.app['vault'].key)
                return web.Response(text='new disposable installation; previous history untouched')
            async def seed_mapping(request):
                nonlocal recovery_items
                # Test-only loopback fixture, never part of make_app or the image.
                if request.cookies.get('sessionid') != 'browser-test-session':
                    raise web.HTTPUnauthorized()
                vault = internal.app['vault']
                scenario = request.query.get('scenario', 'review')
                scenarios = {'replacement': (0,2), 'review': (2,0), 'empty': (0,0), 'single': (1,0), 'mixed': (3,4), 'long': (3,4),
                             'archived': (0,4), 'visible': (0,4), 'failure': (0,4), 'pending': (0,0), 'uncertain': (0,0), 'quarantine': (0,0), 'ownership': (0,0), 'multi': (1,1), 'activity': (0,0),
                             'guide_changes':(1,0),'guide_text':(1,0),'guide_initial':(0,0),
                             'guide_approved':(0,0),'guide_expired':(0,0),'guide_invalidated':(0,0),
                             'guide_attempted':(0,0),'guide_inactive':(0,0),'guide_overlap':(0,0),'guide_other':(1,0),
                             'recovery':(0,0),'recovery_renew':(0,0),'recovery_verify':(0,0),'recovery_blocked':(0,0),
                             'reactivate':(0,1), 'layout_paused':(1,0), 'layout_archive':(0,4)}
                if scenario not in scenarios:
                    raise web.HTTPBadRequest()
                active, archived = scenarios[scenario]
                archive_names = ('Oat milk', 'Sourdough bread', 'Extra virgin olive oil',
                                 'WholegrainSpeltFlourForWeekendBaking' * 3)
                recovery_items=None
                source.entries.return_value=deepcopy(original_entries)
                target.api.batch_update_list.reset_mock()
                target.api.batch_update_list.side_effect=AssertionError('Review must not write remotely')
                sync.tandoor_write.reset_mock()
                # Each UI scenario is a distinct disposable installation. Do
                # not erase/reassign protected historical identities to reseed it.
                from selfservice.vault import Vault
                vault.close()
                vault = Vault(Path(directory) / uuid.uuid4().hex, instance=internal.app['instance_binding'])
                internal.app['vault'] = vault
                for store in ('setup', 'mapping_review', 'disconnect'):
                    internal.app[store] = setup.SetupStore(vault.key)
                current = vault.create_connection(1, {
                    'schema': 2, 'user_id': 1, 'tandoor_url': ui.BASE, 'tandoor_token': 'synthetic-token',
                    'bring_email': 'synthetic@example.invalid', 'bring_password': 'synthetic-password',
                    'bring_list_uuid': 'weekly', 'list_id': 7, 'mode': 'own',
                    'source_selection': {'list_ids': [7, 8], 'include_unassigned': True},
                    **({'source_selection_active': True} if scenario!='guide_inactive' else {}), 'source_config_revision': 1,
                    'source_names': {'7': 'Weekly meal plan', '8': 'Weekend baking'},
                    'bring_list_name': 'Family groceries', 'last_error': 'sync_warning' if active or archived else '',
                    'last_success': 1234,
                    **({'activity':[observation({'links':{'90':{'t':{'name':'<b>Private synthetic article</b>'+'LongName'*16}}}},
                         code,reason,'90',at=time.time()-600+index*300,since=time.time()-600)
                         for index,(code,reason) in enumerate((('candidate_started','source_not_visible'),
                             ('removal_attempted','attempted'),('removal_verified','verified')))]} if scenario=='activity' else {}),
                    'links': {str(key): {'t': {'name': ('UnbrokenArticleName' * 12 if scenario == 'long' and key in (90, 93)
                                               else archive_names[index-1] if scenario == 'layout_archive'
                                               else 'Synthetic missing ' + str(index)), 'spec': '', 'checked': False},
                        'b': {'name': 'Synthetic missing ' + str(index), 'spec': '', 'status': 'purchase'},
                        'missing': 0, 'review_reason': 'bring_missing'}
                        for index, key in enumerate(range(90,90+active+archived),1)}})
                evidence = {'eligible': True, 'source_state': 'unobserved', 'snapshot_state': 'unobserved',
                            'detail_state': 'not_found', 't': None, 'b': None, 'membership': None,
                            'reasons': ['unobserved','bring_missing']}
                for key in list(current['links'])[active:]:
                    vault.resolve_mapping(1, current['connection_id'], current['revision'], key,
                                          mapping_review.local_fingerprint(current), evidence)
                    current = vault.list_connections(1)[0]
                if scenario in ('visible', 'layout_archive'):
                    current['links']['90']['resolved_visible'] = True
                if scenario == 'layout_paused':
                    link = current['links']['90']
                    link['t'].update(name='Steinkohle', spec='2 kg')
                    link['b'].update(name='Steinkohle', spec='2 kg')
                    current['last_error'] = ''
                    source.entries.return_value = [
                        {**deepcopy(original_entries[0]), 'id': 90, 'food': {'name': 'Steinkohle'},
                         'amount': '2', 'unit': {'name': 'kg'}}
                    ]
                if scenario in ('single', 'mixed', 'long', 'guide_mapping'):
                    for key in list(current['links'])[:active]:
                        current['links'][key].pop('review_reason')
                        current['links'][key]['source_state'] = 'outside_sources'
                if scenario == 'failure':
                    current['last_error'] = 'sync_failed'
                if scenario in ('uncertain', 'ownership'):
                    current['last_error'] = 'operation_uncertain' if scenario == 'uncertain' else 'ownership_conflict'
                if scenario == 'pending':
                    current['source_sync_pending'] = True
                if scenario in ('guide_changes','guide_text','guide_other'):
                    current['links']['90'].pop('review_reason')
                    current['links']['90']['notice']={
                        'guide_changes':'Simultaneous changes: review manually',
                        'guide_text':'Bring text changes cannot safely be applied to Tandoor',
                        'guide_other':'Synthetic private exception token'}[scenario]
                if scenario=='guide_initial':current['last_error']='reconciliation_required'
                if scenario=='guide_overlap':current['pause_reason']='duplicate_source'
                if scenario in ('guide_approved','guide_expired','guide_invalidated','guide_attempted'):
                    from selfservice.reconciliation import approval
                    t={'name':'Synthetic reviewed article','spec':'','checked':False}
                    b={'name':'Synthetic prior article','spec':'','status':'purchase'}
                    current['reconciliation']=approval(current,{'conflicts':{'99':{'t':t,'b':b}}},300)
                    if scenario=='guide_expired':
                        for key in ('created_at','deadline'):current['reconciliation'][key]-=400
                    if scenario=='guide_invalidated':current['reconciliation']['invalidated']=True
                    if scenario=='guide_attempted':current['reconciliation']['items']['99']['attempted']=True
                vault.save_connection(1, current['connection_id'], current)
                if scenario.startswith('recovery'):
                    from selfservice.coordination import SynchronizationCoordinator
                    from selfservice.reconciliation import approval, expected
                    from selfservice.ledger import _intent
                    t={'name':'Oat milk','spec':'4','checked':False}
                    b={'name':'Changed Bring article','spec':'organic','status':'recently'}
                    source.entries.return_value[0]['amount']='4'
                    key=source_item_uuid(current,'1')
                    recovery_items={key:deepcopy(b)}
                    current['links']={'1':{'t':{'name':'Old article','spec':'1','checked':False},
                        'b':{'name':'Old article','spec':'1','status':'purchase'},'missing':0,
                        'notice':'Simultaneous changes: review manually'}}
                    current['last_error']='sync_warning'
                    if scenario=='recovery_renew':
                        current['links']={}
                        current['reconciliation']=approval(current,{'conflicts':{'1':{'t':t,'b':b}}},300)
                        current['reconciliation']['invalidated']=True
                        current['last_error']='reconciliation_required'
                    vault.save_connection(1,current['connection_id'],current)
                    if scenario in ('recovery_verify','recovery_blocked'):
                        coordinator=SynchronizationCoordinator(vault,1,current['connection_id'])
                        op=coordinator.begin(current,'1','bring_add',t,b,t,expected(t))
                        coordinator.uncertain(current,op)
                        if scenario=='recovery_verify':recovery_items[key]=expected(t)
                    async def recovery_batch(destination,item,action):
                        from bring_api.types import BringItemOperation
                        now=internal.app['vault'].list_connections(1)[0]
                        assert _intent(internal.app['vault'],now,'1')['state']=='attempted'
                        recovery_items[item['uuid']]={'name':item['itemId'],'spec':item['spec'],
                            'status':'recently' if action==BringItemOperation.COMPLETE else 'purchase'}
                    target.api.batch_update_list.side_effect=recovery_batch
                if scenario == 'reactivate':
                    from selfservice.ledger import _intent
                    row = {**deepcopy(original_entries[0]), 'id': 90, 'food': {'name': 'Synthetic reopen'}}
                    source.entries.return_value = [row]
                    recovery_items = {}
                    original = source_item_uuid(current, '90')

                    async def resume_batch(destination, item, action):
                        operation = _intent(vault, vault.list_connections(1)[0], '90')
                        assert operation['state'] == 'attempted'
                        assert operation['identity']['bring_uuid'] == item['uuid'] != original
                        assert str(action) == 'TO_PURCHASE'
                        recovery_items[item['uuid']] = {'name': item['itemId'], 'spec': item['spec'], 'status': 'purchase'}

                    target.api.batch_update_list.side_effect = resume_batch
                if scenario == 'quarantine':
                    from selfservice.coordination import SynchronizationCoordinator
                    coordinator = SynchronizationCoordinator(vault, 1, current['connection_id'])
                    t = {'name': 'Synthetic uncertain item', 'spec': '', 'checked': False}
                    b = {'name': 'Synthetic uncertain item', 'spec': '', 'status': 'purchase'}
                    coordinator.begin(current, '90', 'bring_add', t, None, t, b)
                    internal.app['retirement_before'] = vault.db.execute('SELECT * FROM sync_intents').fetchall()
                if scenario == 'multi':
                    # Synthetic internal storage records exercise the existing
                    # unreviewed multi-record pause; reviewed B2 setup can add one.
                    extra = {key:deepcopy(value) for key,value in current.items() if key not in ('connection_id','revision')}
                    extra.update(tandoor_url='https://second.synthetic.invalid',bring_list_uuid='weekend',
                                 bring_list_name='Weekend shopping',mode='shared',links={},last_error='sync_failed',
                                 last_success=2345,source_names={'7':'Shared weekly','8':'Shared weekend'})
                    second = vault.create_connection(1,extra)
                    if request.query.get('three') == '1':
                        third = deepcopy(extra)
                        third.update(tandoor_url='https://third.synthetic.invalid', bring_list_uuid='third-synthetic')
                        vault.create_connection(1, third)
                    foreign={key:deepcopy(value) for key,value in extra.items()}
                    foreign.update(user_id=2,tandoor_url='https://foreign.synthetic.invalid',
                                   bring_list_uuid='foreign-target',bring_list_name='PRIVATE OTHER OWNER')
                    other = vault.create_connection(2,foreign)
                    return web.json_response({'first':current['connection_id'],'second':second['connection_id'],
                                              'foreign':other['connection_id']})
                return web.Response(text='seeded')
            async def assert_mapping(request):
                target.api.batch_update_list.assert_not_awaited()
                assert sum(bool(link.get('resolved')) for link in internal.app['vault'].list_connections(1)[0]['links'].values()) == 2
                return web.Response(text='no remote writes; both archived')
            async def assert_recovery(request):
                from selfservice.ledger import _intent,validate_authority,_assignment,_identity_key,item_identity
                v=internal.app['vault'];current=v.list_connections(1)[0]
                validate_authority(v)
                op=_intent(v,current,'1')
                holder=_assignment(v,_identity_key(v,item_identity(current,'1')))['holders'][0]
                return web.json_response({'bring_writes':target.api.batch_update_list.await_count,
                    'tandoor_writes':sync.tandoor_write.await_count,'operation':op['state'] if op else None,
                    'renewed':bool(holder['retained'].get('approval_history')),
                    'text_warning':bool(current['links'].get('1',{}).get('notice'))})
            async def assert_retirement(request):
                from selfservice.ledger import validate_authority
                vault = internal.app['vault']
                assert not vault.list_connections(1)
                assert vault.db.execute('SELECT * FROM sync_intents').fetchall() == internal.app['retirement_before']
                assignments, intents = validate_authority(vault)
                assert len(assignments) == 2 and len(intents) == 1
                assert all(h['disconnected'] for a in assignments.values() for h in a['holders'])
                assert next(iter(intents.values()))['state'] == 'attempted'
                target.api.batch_update_list.assert_not_awaited()
                return web.Response(text='original intent and item/destination tombstones retained')
            async def b2_before(request):
                v=internal.app['vault']
                internal.app['b2_first']=deepcopy(v.get_connection(1,request.query['cid']) if 'cid' in request.query else v.list_connections(1)[0])
                return web.Response(text='captured original connection')
            async def b2_assert(request):
                v=internal.app['vault'];original=internal.app['b2_first']
                assert v.get_connection(1,original['connection_id'])==original
                assert len(v.list_connections(1))==int(request.query.get('count','2'))
                from selfservice.ledger import validate_authority
                validate_authority(v)
                target.api.batch_update_list.assert_not_awaited()
                return web.Response(text='original connection unchanged; no remote writes')
            async def replacement_assert(request):
                v = internal.app['vault']; original = internal.app['b2_first']
                old = v.get_connection(1, original['connection_id'])
                assert old['links'] == original['links']
                successor = v.get_connection(1, old['superseded_by'])
                assert successor['replacement'] == {'predecessor': old['connection_id'], 'excluded_entry_ids': ['90', '91']}
                assert successor['links'] == {} and len(v.list_connections(1)) == 2
                from selfservice.ledger import validate_authority
                validate_authority(v)
                target.api.batch_update_list.assert_not_awaited()
                sync.tandoor_write.assert_not_awaited()
                return web.json_response({'original': old['connection_id'], 'successor': successor['connection_id']})
            async def renewal_assert(request):
                v = internal.app['vault']
                original = internal.app['b2_first']
                db_row = v.get_connection(1, original['connection_id'])
                assert db_row['tandoor_token'] == 'browser-renewed-token'
                assert db_row['bring_password'] == 'browser-renewed-password'
                assert db_row['bring_account_uuid'] == original['bring_account_uuid']
                assert db_row['links'] == original['links'] and len(v.list_connections(1)) == 2
                target.api.batch_update_list.assert_not_awaited()
                sync.tandoor_write.assert_not_awaited()
                return web.Response(text='renewed the same connection without remote writes')
            front.router.add_get('/__renewal_assert', renewal_assert)
            front.router.add_post('/__b2_before', b2_before)
            front.router.add_post('/__fresh_installation', fresh_installation)
            front.router.add_get('/__b2_assert', b2_assert)
            front.router.add_get('/__replacement_assert', replacement_assert)
            front.router.add_post('/__mapping_fixture', seed_mapping)
            front.router.add_get('/__mapping_assert', assert_mapping)
            front.router.add_get('/__recovery_assert', assert_recovery)
            front.router.add_get('/__retirement_assert', assert_retirement)
            front.router.add_route('*', '/bring-sync/{tail:.*}', route)
            runner = web.AppRunner(front, access_log=None)
            await runner.setup()
            await web.TCPSite(runner, '127.0.0.1', 8765).start()
            print('Mocked browser fixture ready on http://127.0.0.1:8765/bring-sync/', flush=True)
            try:
                await asyncio.Future()
            finally:
                await runner.cleanup()
                await internal.close()


if __name__ == '__main__':
    asyncio.run(main())

