"""B2 real HTTP lifecycle, production worker, disposable SQLite and synthetic services."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
from dataclasses import asdict, replace
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

from bring_api.types import BringItemOperation
from bridge.bring import BringAuthenticationError
from bridge.config import BridgeError
import selfservice.__main__ as ui
from selfservice import activation, setup
from selfservice.activation import read_activation
from selfservice.connections import ConnectionConflict
from selfservice.identity import source_item_uuid
from selfservice.ledger import pending_intents, retirement_review, validate_authority
from selfservice.mapping_review import local_fingerprint
from selfservice.sources import SourceSelection
from selfservice.vault import Vault, STORAGE_TABLES
from selfservice.worker import run_cycle
from test_sources import row
import test_review_corrections as fixtures


class MultiConnectionTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.ReviewFlowTests.asyncSetUp
    asyncTearDown = fixtures.ReviewFlowTests.asyncTearDown
    idle_worker = fixtures.ReviewFlowTests.idle_worker
    snapshot = fixtures.ReviewFlowTests.snapshot
    headers = fixtures.ReviewFlowTests.headers
    get = fixtures.ReviewFlowTests.get
    existing = fixtures.ReviewFlowTests.existing
    current = fixtures.ReviewFlowTests.current
    expanded = fixtures.ReviewFlowTests.expanded

    def installation(self):
        d = self.expanded()
        d['links']['30'] = {**deepcopy(d['links']['1']), 'review_reason':'bring_missing'}
        self.vault.save_connection(1,d['connection_id'],d)
        self.vault.resolve_mapping(1,d['connection_id'],d['revision'],'30',local_fingerprint(d),
            {'eligible':True,'source_state':'unobserved','b':None})
        self.first = self.vault.get_connection(1,d['connection_id'])
        self.rows = [row(1,[7]),row(2,[]),row(3,[8])]
        return deepcopy(self.first)

    def state_rows(self):
        return {t:self.vault.db.execute('SELECT * FROM '+t+' ORDER BY 1').fetchall() for t in STORAGE_TABLES}

    async def request(self,path,data=None,*,cookie='user-one',status=303,headers=None):
        form={'csrf':ui.csrf_token(self.vault,cookie),**(data or {})}
        response=await self.client.post(path,data=form,headers=headers if headers is not None else self.headers(cookie),allow_redirects=False)
        self.assertEqual(response.status,status,(await response.text())[:500])
        return response

    async def wizard(self,action,data=None,*,status=303):
        draft=self.store.get(1,ui.csrf_token(self.vault,'user-one'))
        return await self.request('/setup/'+action,{**({'revision':draft['revision']} if draft else {}),**(data or {})},status=status)

    async def second_preview(self):
        await self.wizard('start')
        self.assertEqual(len(self.vault.list_connections(1)),1)
        await self.wizard('tandoor',{'token':'second-synthetic-token'})
        await self.wizard('bring',{'email':'second@example.invalid','password':'second-synthetic-password'})
        await self.wizard('lists',{'list_id':'8','bring_uuid':'bring-two'})
        await self.wizard('scope',{'mode':'own'})
        return self.store.get(1,ui.csrf_token(self.vault,'user-one'))

    async def second(self):
        await self.second_preview()
        response=await self.wizard('activate',{'confirm':'yes'})
        self.assertIn('/connections/',response.headers['Location'])
        return next(d for d in self.vault.list_connections(1) if d['connection_id']!=self.first['connection_id'])

    async def cycle(self,*,fail_destination=None,fail_item=None,fail_source=None):
        test=self
        # Both clients are purely synthetic. Every mutation must still have its
        # actual C2 attempted intent committed before this transport is called.
        if not hasattr(self,'remote'):
            self.remote={d['bring_list_uuid']:{} for d in self.vault.list_connections(1)}
            for d in self.vault.list_connections(1):
                for key,link in d['links'].items():
                    if not link.get('resolved'):self.remote[d['bring_list_uuid']][source_item_uuid(d,key)]=deepcopy(link['b'])
            self.deliveries=[]
        class Source:
            def __init__(self,session,cfg):self.cfg=cfg
            async def current_user_id(self):return getattr(test,'owner_by_token',{}).get(self.cfg.tandoor_token,1)
            async def entries(self):
                if self.cfg.tandoor_token==fail_source:raise BridgeError('synthetic unavailable scope')
                return deepcopy(test.rows)
        class Target:
            def __init__(self,session,cfg):self.cfg=cfg;self.api=self
            async def validate_list(self):
                if self.cfg.bring_list_uuid==fail_destination:raise BringAuthenticationError('synthetic denied')
            async def _call(self,method,*args):return await method(*args)
            async def get_list(self,destination):
                values=test.remote.setdefault(destination,{})
                def group(state):return [SimpleNamespace(uuid=k,itemId=v['name'],specification=v['spec']) for k,v in values.items() if v['status']==state]
                return SimpleNamespace(uuid=destination,items=SimpleNamespace(purchase=group('purchase'),recently=group('recently')))
            async def batch_update_list(self,destination,item,action):
                test.assertFalse(test.vault.db.in_transaction)
                intents=validate_authority(test.vault)[1]
                test.assertTrue(any(o['state']=='attempted' and o['identity']['bring_uuid']==item['uuid'] for o in intents.values()))
                test.deliveries.append((destination,item['uuid'],str(action)))
                if item['uuid']==fail_item:raise TimeoutError('synthetic request never delivered')
                if action==BringItemOperation.REMOVE:test.remote[destination].pop(item['uuid'],None)
                else:test.remote[destination][item['uuid']]={'name':item['itemId'],'spec':item['spec'],
                    'status':'recently' if action==BringItemOperation.COMPLETE else 'purchase'}
        async def detail(session,cfg,key):return next((deepcopy(r) for r in test.rows if str(r['id'])==key),None)
        async def write(session,cfg,key,method,payload=None):
            test.assertEqual(method,'PATCH')
            next(r for r in test.rows if str(r['id'])==key).update(payload)
        from selfservice.sync import config_for
        with patch('selfservice.sync.config_for',side_effect=lambda d:replace(config_for(d),allow_http=True)),patch('selfservice.sync.TandoorClient',Source),patch('selfservice.sync.BringClient',Target),\
             patch('selfservice.sync.tandoor_detail',side_effect=detail),patch('selfservice.sync.tandoor_write',side_effect=write),\
             patch('selfservice.sync.reconciliation_source_access',return_value=True):
            await run_cycle(self.client.server.app)

    async def review_disconnect(self, document):
        path='/connections/'+document['connection_id']
        response=await self.request(path+'/profile/disconnect/start')
        self.assertEqual(response.headers['Location'],ui.PUBLIC+path)
        page=await self.client.get(path,headers=self.headers())
        self.assertEqual(page.status,200)
        self.assertIn(path+'/profile/disconnect/confirm',await page.text())
        return self.client.server.app['disconnect'].get(1,ui.csrf_token(self.vault,'user-one'))

    async def test_new_single_list_default_off_preserves_two_removed_tandoor_items(self):
        self.rows=[row(1,[7]),row(2,[7])]
        await self.wizard('start')
        await self.wizard('tandoor',{'token':'single-synthetic-token'})
        await self.wizard('bring',{'email':'single@example.invalid','password':'single-synthetic-password'})
        await self.wizard('lists',{'list_id':'7','bring_uuid':'bring-two'})
        await self.wizard('scope',{'mode':'own'})
        await self.wizard('activate',{'confirm':'yes'})
        saved=self.vault.list_connections(1)[0]
        self.assertEqual(saved['source_selection'],SourceSelection((7,)).document())
        self.assertNotIn('auto_tandoor_delete',saved);self.assertNotIn('list_id',saved)
        await self.cycle()
        before=self.vault.get_connection(1,saved['connection_id']);remote=deepcopy(self.remote)
        self.assertEqual(set(before['links']),{'1','2'})
        self.rows=[];count=len(self.deliveries);now=time.time()
        for stamp in (now,now+599,now+1201):
            with patch('selfservice.sync.time.time',return_value=stamp):await self.cycle()
        self.assertEqual(self.remote,remote);self.assertEqual(len(self.deliveries),count)
        for key in before['links']:
            for field in ('t','b'):
                self.assertEqual(self.vault.get_connection(1,saved['connection_id'])['links'][key][field],before['links'][key][field])

    async def test_opt_in_second_connection_removes_only_its_own_missing_item(self):
        import time
        before=self.installation()
        await self.wizard('start')
        await self.wizard('tandoor',{'token':'second-synthetic-token'})
        await self.wizard('bring',{'email':'second@example.invalid','password':'second-synthetic-password'})
        await self.wizard('lists',{'list_id':'8','bring_uuid':'bring-two'})
        await self.wizard('scope',{'mode':'own','auto_tandoor_delete':'yes','deletion_consent':'yes'})
        await self.wizard('activate',{'confirm':'yes'})
        second=next(d for d in self.vault.list_connections(1) if d['connection_id']!=before['connection_id'])
        await self.cycle()
        first=deepcopy(self.vault.get_connection(1,before['connection_id']))
        remote=deepcopy(self.remote[first['bring_list_uuid']])
        self.rows=[r for r in self.rows if r['id']!=3]
        now=time.time()
        with patch('selfservice.sync.time.time',return_value=now):await self.cycle()
        with patch('selfservice.sync.time.time',return_value=now+601):await self.cycle()
        self.assertNotIn(source_item_uuid(second,'3'),self.remote[second['bring_list_uuid']])
        self.assertEqual(self.remote[first['bring_list_uuid']],remote)
        self.assertEqual(self.vault.get_connection(1,first['connection_id'])['links'],first['links'])
        self.assertEqual(len(self.vault.list_connections(1)),2)

    async def test_existing_multi_source_installation_adds_second_through_http_and_both_sync(self):
        before=self.installation();second=await self.second()
        after=self.vault.get_connection(1,before['connection_id'])
        self.assertEqual({k:v for k,v in after.items() if k not in ('revision','independent_active')},
                         {k:v for k,v in before.items() if k!='revision'})
        self.assertTrue(after['independent_active']);self.assertTrue(second['independent_active'])
        body=await self.get()
        self.assertEqual(body.count('class="card connection-card"'),2)
        self.assertLess(body.index('class="connection-management"'),body.index('class="card connection-card"'))
        self.assertEqual(len(validate_authority(self.vault)[1]),0)  # Activation reserves, never attempts.
        await self.cycle()
        a=self.vault.get_connection(1,before['connection_id']);b=self.vault.get_connection(1,second['connection_id'])
        self.assertEqual(set(a['links']),{'1','2','30'});self.assertEqual(set(b['links']),{'3'})
        self.assertEqual(a['links']['30'],before['links']['30'])
        self.assertIsNotNone(a['last_success']);self.assertIsNotNone(b['last_success'])
        self.assertFalse(a.get('pause_reason'));self.assertFalse(b.get('pause_reason'))
        self.rows[0]['amount']='5';self.rows[2]['amount']='4';await self.cycle()
        self.assertEqual(self.vault.get_connection(1,a['connection_id'])['links']['1']['t']['spec'],'5 l')
        self.assertEqual(self.vault.get_connection(1,b['connection_id'])['links']['3']['t']['spec'],'4 l')
        for language in ('en','de'):
            r=await self.client.get('/connections',headers={**self.headers(),'Accept-Language':language});body=await r.text()
            self.assertEqual(r.status,200);self.assertEqual(body.count('class="card connection-card"'),2)
            self.assertNotIn('Synchronization paused',body)
            for d in (a,b):
                detail=await self.client.get('/connections/'+d['connection_id'],headers=self.headers())
                html=await detail.text();self.assertEqual(detail.status,200)
                self.assertIn('/connections/'+d['connection_id']+'/setup/edit',html)
                for secret in (d['tandoor_token'],d['bring_password'],d['bring_email']):self.assertNotIn(secret,html)

    async def test_new_overlap_reserves_neither_candidate_nor_changes_first(self):
        self.installation();await self.second_preview();before=self.state_rows()
        self.rows[2]['shopping_lists']=[{'id':7},{'id':8}]
        await self.wizard('activate',{'confirm':'yes'},status=409)
        self.assertEqual(self.state_rows(),before)
        await self.cycle();self.assertIsNotNone(self.vault.get_connection(1,self.first['connection_id'])['last_success'])

    async def test_failed_second_activation_commit_leaves_first_ciphertext_claims_and_worker_intact(self):
        self.installation();await self.second_preview();before=self.state_rows();db=self.vault.db
        class FailCommit:
            def __getattr__(self,k):return getattr(db,k)
            def execute(self,sql,*args):
                if sql=='COMMIT':raise sqlite3.OperationalError('synthetic failed commit')
                return db.execute(sql,*args)
        self.vault.db=FailCommit()
        try:await self.wizard('activate',{'confirm':'yes'},status=500)
        finally:self.vault.db=db
        self.assertEqual(self.state_rows(),before);await self.cycle()
        self.assertIsNotNone(self.vault.get_connection(1,self.first['connection_id'])['last_success'])

    async def test_authentication_source_failure_and_quarantine_in_second_do_not_pause_first(self):
        self.installation();second=await self.second()
        await self.cycle(fail_destination=second['bring_list_uuid'])
        self.assertEqual(self.vault.get_connection(1,second['connection_id'])['last_error'],'sync_failed')
        for failure in ('source','quarantine'):
            self.rows[0]['amount']=str(int(self.rows[0]['amount'])+1)
            await self.cycle(fail_source=second['tandoor_token'] if failure=='source' else None,
                fail_item=source_item_uuid(second,'3') if failure=='quarantine' else None)
            first=self.vault.get_connection(1,self.first['connection_id'])
            self.assertFalse(first.get('pause_reason'));self.assertEqual(first['last_error'],'')
            self.assertEqual(first['links']['1']['t']['spec'],self.rows[0]['amount']+' l')
        self.assertEqual(len(pending_intents(self.vault,1,second['connection_id'])),1)
        calls=len(self.deliveries);self.vault.close();self.vault=Vault(self.temp.name);self.client.server.app['vault']=self.vault
        self.rows[0]['amount']='9';await self.cycle()
        self.assertEqual(len(self.deliveries),calls+1)
        self.assertEqual(self.vault.get_connection(1,self.first['connection_id'])['links']['1']['t']['spec'],'9 l')
        self.assertEqual(self.vault.get_connection(1,second['connection_id'])['last_error'],'operation_uncertain')

    async def test_dynamic_new_overlap_and_moved_retained_item_cannot_be_written_by_successor(self):
        self.installation();second=await self.second();await self.cycle();calls=list(self.deliveries)
        self.rows.append(row(4,[7,8]));await self.cycle()
        self.assertFalse(any(d[1] in (source_item_uuid(self.first,'4'),source_item_uuid(second,'4')) for d in self.deliveries))
        self.rows.pop();self.rows[0]['shopping_lists']=[{'id':8}];await self.cycle()
        self.assertFalse(any(d[0]==second['bring_list_uuid'] and d[1]==source_item_uuid(second,'1') for d in self.deliveries))
        self.assertEqual(self.vault.get_connection(1,second['connection_id'])['last_error'],'ownership_conflict')
        self.assertEqual(self.vault.get_connection(1,self.first['connection_id'])['links']['30'],self.first['links']['30'])
        validate_authority(self.vault)

    async def test_dynamic_overlap_in_two_connections_does_not_pause_a_third_independent_connection(self):
        self.installation();second=await self.second()
        self.sources.append({'id':9,'name':'Third independent source'})
        self.targets.append({'uuid':'bring-three','name':'Third independent destination'})
        self.rows.append(row(5,[9]))
        await self.wizard('start');await self.wizard('tandoor',{'token':'third-synthetic-token'})
        await self.wizard('bring',{'email':'third@example.invalid','password':'third-password'})
        await self.wizard('lists',{'list_id':'9','bring_uuid':'bring-three'})
        await self.wizard('scope',{'mode':'own'});await self.wizard('activate',{'confirm':'yes'})
        third=next(d for d in self.vault.list_connections(1) if d['bring_list_uuid']=='bring-three')
        self.assertTrue(all(d.get('independent_active') for d in self.vault.list_connections(1)))
        body=await self.get()
        self.assertEqual(body.count('class="card connection-card"'),3)
        self.assertLess(body.index('class="connection-management"'),body.index('class="card connection-card"'))
        await self.cycle()
        self.rows.append(row(6,[7,8]));self.rows[-2]['amount']='6'
        await self.cycle()
        current=self.vault.get_connection(1,third['connection_id'])
        self.assertEqual(current['links']['5']['t']['spec'],'6 l')
        self.assertEqual(current['last_error'],'');self.assertFalse(current.get('pause_reason'))
        for d in (self.first,second):
            self.assertFalse(any(call[1]==source_item_uuid(d,'6') for call in self.deliveries))

    async def test_selected_connection_source_edit_and_disconnect_preserve_other_connection(self):
        self.installation();second=await self.second();await self.cycle()
        first=deepcopy(self.vault.get_connection(1,self.first['connection_id']))
        self.sources.append({'id':9,'name':'Extra synthetic source'})
        path='/connections/'+second['connection_id']
        await self.request(path+'/setup/edit')
        draft=self.store.get(1,ui.csrf_token(self.vault,'user-one'))
        await self.request(path+'/setup/lists',{'revision':draft['revision'],'list_id':['8','9'],'bring_uuid':second['bring_list_uuid']})
        draft=self.store.get(1,ui.csrf_token(self.vault,'user-one'))
        await self.request(path+'/setup/activate',{'revision':draft['revision'],'confirm':'yes'})
        updated=self.vault.get_connection(1,second['connection_id'])
        self.assertEqual(selection_for_document(updated),SourceSelection((8,9)))
        self.assertEqual(updated['bring_list_uuid'],second['bring_list_uuid'])
        self.assertEqual(self.vault.get_connection(1,self.first['connection_id']),first)
        draft=await self.review_disconnect(second)
        await self.request(path+'/profile/disconnect/confirm',{'revision':draft['revision'],'confirm':'yes'})
        self.assertIsNone(self.vault.get_connection(1,second['connection_id']))
        self.assertEqual(self.vault.get_connection(1,self.first['connection_id']),first)
        self.rows[0]['amount']='7';await self.cycle()
        self.assertEqual(self.vault.get_connection(1,self.first['connection_id'])['links']['1']['t']['spec'],'7 l')

    async def test_foreign_or_wrong_selected_connection_cannot_retarget_any_confirmation(self):
        self.installation();second=await self.second();before=self.state_rows()
        path='/connections/'+second['connection_id']
        for cookie in ('user-two',):
            response=await self.client.get(path,headers=self.headers(cookie));self.assertEqual(response.status,404)
            for endpoint in ('/setup/edit','/profile/names','/profile/disconnect/start','/profile/disconnect/confirm','/profile/mapping/start'):
                await self.request(path+endpoint,{'confirm':'yes','connection_id':self.first['connection_id'],'user_id':'1'},cookie=cookie,status=404)
        self.assertEqual(self.state_rows(),before)
        draft=await self.review_disconnect(second)
        await self.request('/connections/'+self.first['connection_id']+'/profile/disconnect/confirm',
            {'revision':draft['revision'],'confirm':'yes'},status=409)
        self.assertEqual(self.state_rows(),before)

    async def test_stale_edit_tab_cannot_save_after_another_target_replaces_its_draft(self):
        self.installation();second=await self.second()
        a='/connections/'+self.first['connection_id'];b='/connections/'+second['connection_id']
        await self.request(a+'/setup/edit');stale=self.store.get(1,ui.csrf_token(self.vault,'user-one'))
        await self.request(b+'/setup/edit');before=self.state_rows()
        await self.request(a+'/setup/lists',{'revision':stale['revision'],'list_id':'7','bring_uuid':self.first['bring_list_uuid']},status=409)
        self.assertEqual(self.state_rows(),before)

    async def test_stale_catalog_or_evidence_and_two_handles_reject_without_partial_claims(self):
        self.installation();draft=await self.second_preview()
        from selfservice.setup import setup_document
        candidate=setup_document(ui.BASE,1,draft)
        evidence=await read_activation(self.vault,candidate,self.client.server.app['http'])
        data={k:v for k,v in candidate.items() if k not in ('connection_id','revision')}
        barrier=threading.Barrier(2);cid=candidate['connection_id']
        def activate(_):
            v=Vault(self.temp.name)
            try:
                barrier.wait(timeout=10)
                try:v.activate_connection(1,deepcopy(data),cid=cid,evidence=evidence);return 'created'
                except ConnectionConflict:return 'rejected'
            finally:v.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=await asyncio.to_thread(lambda:list(pool.map(activate,range(2))))
        self.assertCountEqual(results,['created','rejected']);self.assertEqual(len(self.vault.list_connections(1)),2)
        self.assertEqual(len(validate_authority(self.vault)[1]),0)
        before=self.state_rows()
        with self.assertRaises(ConnectionConflict):self.vault.activate_connection(1,data,cid=str(uuid.uuid4()),evidence=evidence)
        self.assertEqual(self.state_rows(),before)

    async def test_two_users_can_activate_own_scopes_on_same_lists_without_foreign_visibility(self):
        first=self.installation();self.rows.append(row(5,[7],owner=2));test=self
        self.owner_by_token={'owner-two-token':2}
        class Source:
            def __init__(self,session,cfg):self.cfg=cfg
            async def current_user_id(self):return test.owner_by_token.get(self.cfg.tandoor_token,1)
            async def entries(self):return deepcopy(test.rows)
        async def wizard(action,data=None):
            d=self.store.get(2,ui.csrf_token(self.vault,'user-two'))
            return await self.request('/setup/'+action,{**({'revision':d['revision']} if d else {}),**(data or {})},cookie='user-two')
        with patch('selfservice.setup.TandoorClient',Source),patch.object(ui,'TandoorClient',Source):
            await wizard('start');await wizard('tandoor',{'token':'owner-two-token'})
            await wizard('bring',{'email':'second-owner@example.invalid','password':'second-owner-password'})
            await wizard('lists',{'list_id':'7','bring_uuid':'bring-two'});await wizard('scope',{'mode':'own'})
            await wizard('activate',{'confirm':'yes'})
        self.assertEqual(self.vault.get_connection(1,first['connection_id']),first)
        second=self.vault.list_connections(2)[0]
        await self.cycle()
        self.assertEqual(set(self.vault.get_connection(2,second['connection_id'])['links']),{'5'})
        for cookie,foreign in [('user-one',second),('user-two',first)]:
            response=await self.client.get('/connections/'+foreign['connection_id'],headers=self.headers(cookie))
            self.assertEqual(response.status,404)
            response=await self.client.get('/connections',headers=self.headers(cookie));body=await response.text()
            self.assertNotIn(foreign['connection_id'],body)
        validate_authority(self.vault)

    async def other_wizard(self, action, data=None, *, status=303, path=''):
        draft = self.store.get(2, ui.csrf_token(self.vault, 'user-two'))
        form = {'revision': draft['revision']} if draft else {}
        return await self.request(path + '/setup/' + action, {**form, **(data or {})},
                                  cookie='user-two', status=status)

    async def other_preview(self, mode, list_id='8'):
        await self.other_wizard('start')
        await self.other_wizard('tandoor', {'token': 'owner-two-token'})
        await self.other_wizard('bring', {'email': 'owner-two@example.invalid', 'password': 'fixture-password'})
        selection = {'include_unassigned': 'yes'} if list_id is None else {'list_id': list_id}
        await self.other_wizard('lists', {**selection, 'bring_uuid': 'bring-two'})
        await self.other_wizard('scope', {'mode': mode})
        return self.store.get(2, ui.csrf_token(self.vault, 'user-two'))

    async def test_revoked_and_unavailable_disjoint_peer_keeps_pending_and_archived_ownership(self):
        first = self.installation()
        self.rows.append(row(4, [7]))
        await self.cycle(fail_item=source_item_uuid(first, '4'))
        claims, intents = validate_authority(self.vault)
        self.assertTrue(any(h['archive'] for a in claims.values() for h in a['holders']))
        self.assertEqual(len(pending_intents(self.vault, 1, first['connection_id'])), 1)
        original_peer = self.vault.get_connection(1, first['connection_id'])
        self.rows.extend([row(5, [8], owner=2), row(6, [7], owner=2)])
        self.owner_by_token = {'owner-two-token': 2}
        self.source.current_user_id.return_value = 2
        peer_requests = []
        peer_status = 'revoked'

        async def peer_identity():
            if peer_status == 'revoked':
                raise BridgeError('synthetic revoked token')
            return 1

        def source(_, cfg):
            if cfg.tandoor_token == first['tandoor_token']:
                peer_requests.append('identity')
                return SimpleNamespace(current_user_id=peer_identity)
            self.assertEqual(cfg.tandoor_token, 'owner-two-token')
            return self.source

        async def lists(_, cfg):
            if cfg.tandoor_token == first['tandoor_token']:
                peer_requests.append('lists')
                raise setup.TandoorListAccessError('token_failed')
            return self.sources

        with patch.object(setup, 'TandoorClient', side_effect=source), patch.object(ui, 'TandoorClient', side_effect=source), \
                patch.object(setup, 'tandoor_lists', side_effect=lists), patch.object(ui, 'tandoor_lists', side_effect=lists):
            draft = await self.other_preview('own')
            self.assertNotIn('ownership_issue', draft['preview'])
            await self.other_wizard('activate', {'confirm': 'yes'})
            second, = self.vault.list_connections(2)
            path = '/connections/' + second['connection_id']
            peer_status = 'list unavailable'
            await self.other_wizard('edit', path=path)
            await self.other_wizard('lists', {'list_id': '7', 'bring_uuid': 'bring-two'}, path=path)
            await self.other_wizard('activate', {'confirm': 'yes'}, path=path)

        self.assertEqual(peer_requests, [])
        self.assertEqual(self.vault.get_connection(1, first['connection_id']), original_peer)
        updated_claims, updated_intents = validate_authority(self.vault)
        self.assertEqual({k: updated_claims[k] for k in claims}, claims)
        self.assertEqual(updated_intents, intents)
        saved, = self.vault.list_connections(2)
        self.assertEqual(saved['source_selection'], SourceSelection((7,)).document())
        self.target.api.batch_update_list.assert_not_awaited()
        await self.cycle(fail_source=first['tandoor_token'])
        self.assertEqual(set(self.vault.get_connection(2, saved['connection_id'])['links']), {'6'})

    async def test_shared_scope_requires_peer_visibility_and_rejects_membership_and_access_changes(self):
        first = self.installation()
        self.source.current_user_id.return_value = 2
        peer_rows = [row(1, [7])]
        self.rows = [row(5, [8], owner=2)]
        peer_unavailable = None
        deny_candidate_after_peer_read = False
        candidate_unavailable = False

        async def peer_identity():
            if peer_unavailable == 'token':
                raise BridgeError('private peer failure')
            return 1

        async def peer_entries():
            nonlocal candidate_unavailable
            if deny_candidate_after_peer_read:
                candidate_unavailable = True
            return peer_rows

        def source(_, cfg):
            if cfg.tandoor_token == first['tandoor_token']:
                return SimpleNamespace(current_user_id=peer_identity, entries=peer_entries)
            return self.source

        async def lists(_, cfg):
            if cfg.tandoor_token == first['tandoor_token'] and peer_unavailable == 'list':
                return [{'id': 8, 'name': 'Still visible'}]
            if cfg.tandoor_token == 'owner-two-token' and candidate_unavailable:
                return []
            return self.sources

        with patch.object(setup, 'TandoorClient', side_effect=source), patch.object(ui, 'TandoorClient', side_effect=source), \
                patch.object(setup, 'tandoor_lists', side_effect=lists), patch.object(ui, 'tandoor_lists', side_effect=lists):
            draft = await self.other_preview('shared')
            self.assertNotIn('ownership_issue', draft['preview'])
            before = self.state_rows()
            peer_unavailable = 'list'
            response = await self.other_wizard('activate', {'confirm': 'yes'}, status=409)
            self.assertIn('Independent ownership could not be verified', await response.text())
            self.assertEqual(self.state_rows(), before)

            peer_unavailable = None
            await self.other_preview('shared')
            deny_candidate_after_peer_read = True
            await self.other_wizard('activate', {'confirm': 'yes'}, status=409)
            self.assertTrue(candidate_unavailable)
            self.assertEqual(self.state_rows(), before)
            deny_candidate_after_peer_read = candidate_unavailable = False

            for visible_to_candidate in (False, True):
                with self.subTest(visible_to_candidate=visible_to_candidate):
                    peer_unavailable = None
                    peer_rows = [row(1, [7])]
                    self.rows = [row(5, [8], owner=2)]
                    await self.other_preview('shared')
                    crossed = row(1, [7, 8])
                    peer_rows = [crossed]
                    if visible_to_candidate:
                        self.rows.append(crossed)
                        peer_unavailable = 'token'
                    response = await self.other_wizard('activate', {'confirm': 'yes'}, status=409)
                    body = await response.text()
                    issue = ('Independent ownership could not be verified' if visible_to_candidate else
                             'Selected entries overlap another connection')
                    self.assertIn(issue, body)
                    self.assertNotIn(first['tandoor_token'], body)
                    self.assertNotIn(first['connection_id'], body)
                    self.assertEqual(self.state_rows(), before)

            peer_unavailable = None
            peer_rows = [row(1, [7])]
            self.rows = [row(5, [8], owner=2)]
            await self.other_preview('shared')
            await self.other_wizard('activate', {'confirm': 'yes'})
        second, = self.vault.list_connections(2)
        self.assertTrue(second['independent_active'])
        self.target.api.batch_update_list.assert_not_awaited()

    async def test_unassigned_and_named_shared_scopes_are_disjoint_with_revoked_peer(self):
        first = self.installation()
        self.vault.configure_sources(1, first['connection_id'], first['revision'], SourceSelection((7,)), {})
        self.rows = [row(5, [], owner=2)]
        self.source.current_user_id.return_value = 2

        def source(_, cfg):
            self.assertEqual(cfg.tandoor_token, 'owner-two-token')
            return self.source

        with patch.object(setup, 'TandoorClient', side_effect=source), patch.object(ui, 'TandoorClient', side_effect=source):
            draft = await self.other_preview('shared', list_id=None)
            self.assertNotIn('ownership_issue', draft['preview'])
            await self.other_wizard('activate', {'confirm': 'yes'})
        saved, = self.vault.list_connections(2)
        self.assertEqual(saved['source_selection'], SourceSelection((), True).document())
        self.target.api.batch_update_list.assert_not_awaited()

    async def test_disjoint_scope_cannot_reassign_an_archived_entry_after_creator_changes(self):
        first = self.installation()
        self.rows = [row(30, [8], owner=2)]
        self.source.current_user_id.return_value = 2
        before = self.state_rows()
        draft = await self.other_preview('own')
        self.assertEqual(draft['preview']['ownership_issue'], 'ownership_conflict')
        await self.other_wizard('activate', {'confirm': 'yes'}, status=409)
        self.assertEqual(self.state_rows(), before)
        self.assertTrue(self.vault.get_connection(1, first['connection_id'])['links']['30']['resolved'])
        self.target.api.batch_update_list.assert_not_awaited()

    async def test_worker_diagnostics_after_evidence_allow_activation_and_preserve_cas(self):
        first = self.installation()
        self.rows.append(row(5, [8], owner=2))
        self.source.current_user_id.return_value = 2
        await self.other_preview('own')

        async def update_diagnostics(document, _, save, **kwargs):
            self.assertEqual(document['connection_id'], first['connection_id'])
            document.update(last_success=8888, last_error='sync_failed')
            save(document)

        async def read_and_run_worker(*args, **kwargs):
            evidence = await read_activation(*args, **kwargs)
            with patch('selfservice.worker.sync_profile', side_effect=update_diagnostics):
                await run_cycle(self.client.server.app)
            return evidence

        with patch.object(ui, 'read_activation', side_effect=read_and_run_worker):
            await self.other_wizard('activate', {'confirm': 'yes'})
        second, = self.vault.list_connections(2)
        self.assertEqual(self.vault.get_connection(1, first['connection_id'])['last_error'], 'sync_failed')
        path = '/connections/' + second['connection_id']
        await self.other_wizard('edit', path=path)
        await self.other_wizard('lists', {'list_id': '7', 'bring_uuid': 'bring-two'}, path=path)
        with closing(Vault(self.temp.name, instance=self.client.server.app['instance_binding'])) as other:
            fresh = other.get_connection(2, second['connection_id'])
            fresh.update(last_success=9999, last_error='sync_failed')
            other.save_connection(2, second['connection_id'], fresh)
        await self.other_wizard('activate', {'confirm': 'yes'}, path=path)
        saved = self.vault.get_connection(2, second['connection_id'])
        self.assertEqual(saved['revision'], second['revision'] + 2)
        self.assertEqual(saved['last_success'], 9999)
        self.assertEqual(saved['source_selection'], SourceSelection((7,)).document())
        self.target.api.batch_update_list.assert_not_awaited()

    async def test_peer_source_configuration_change_after_evidence_rejects_confirmation(self):
        first = self.installation()
        self.rows.append(row(5, [8], owner=2))
        self.source.current_user_id.return_value = 2
        await self.other_preview('own')
        before = self.state_rows()

        async def read_and_configure_peer(*args, **kwargs):
            evidence = await read_activation(*args, **kwargs)
            self.vault.configure_sources(1, first['connection_id'], first['revision'], SourceSelection((8,)), {})
            return evidence

        with patch.object(ui, 'read_activation', side_effect=read_and_configure_peer):
            response = await self.other_wizard('activate', {'confirm': 'yes'}, status=409)
        self.assertIn('catalog or source evidence changed', await response.text())
        self.assertEqual(self.vault.list_connections(2), [])
        self.assertEqual(self.vault.get_connection(1, first['connection_id'])['source_selection'],
                         SourceSelection((8,)).document())
        remaining = self.state_rows()
        self.assertEqual({k: v for k, v in remaining.items() if k != 'connections'},
                         {k: v for k, v in before.items() if k != 'connections'})
        self.target.api.batch_update_list.assert_not_awaited()

    async def test_instance_binding_change_after_evidence_rejects_confirmation(self):
        self.installation()
        await self.second_preview()
        before = self.state_rows()

        async def read_and_change_binding(*args, **kwargs):
            evidence = await read_activation(*args, **kwargs)
            other_instance = {'version': 1, 'origin': ui.BASE, 'instance_id': str(uuid.uuid4())}
            self.vault.db.execute('UPDATE tandoor_binding SET ciphertext=?', (self.vault._encrypt(other_instance),))
            return evidence

        with patch.object(ui, 'read_activation', side_effect=read_and_change_binding):
            response = await self.wizard('activate', {'confirm': 'yes'}, status=409)
        self.assertIn('Tandoor installation', await response.text())
        self.assertEqual(self.vault.db.execute('PRAGMA user_version').fetchone(), (6,))
        self.assertEqual(self.state_rows(), before)
        self.target.api.batch_update_list.assert_not_awaited()

    async def test_activation_deadline_includes_owner_lock_and_confirm_reads(self):
        self.installation()
        await self.second_preview()
        before = self.state_rows()
        entered, cancelled = asyncio.Event(), asyncio.Event()
        check_post, build_preview = ui.check_post, ui.build_preview

        async def verified_form(request):
            result = await check_post(request)
            entered.set()
            return result

        async def slow_preview(*args):
            try:
                await asyncio.sleep(0.4)
                return await build_preview(*args)
            except asyncio.CancelledError:
                cancelled.set()
                raise

        lock = self.client.server.app['locks'][1]
        with patch.object(activation, 'LIFETIME', 0.6), patch.object(ui, 'check_post', side_effect=verified_form), \
                patch.object(ui, 'build_preview', side_effect=slow_preview):
            async with lock:
                confirm = asyncio.create_task(self.wizard('activate', {'confirm': 'yes'}, status=409))
                await asyncio.wait_for(entered.wait(), 2)
                await asyncio.sleep(0.32)
            response = await asyncio.wait_for(confirm, 2)
        self.assertTrue(cancelled.is_set())
        self.assertIn('review ran out of time', await response.text())
        self.assertEqual(self.state_rows(), before)
        self.assertFalse(lock.locked())

    async def test_required_peer_request_deadline_cancels_before_any_write(self):
        first = self.installation()
        await self.second_preview()
        before = self.state_rows()
        cancelled = asyncio.Event()

        async def stalled_identity():
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                cancelled.set()
                raise

        def source(_, cfg):
            if cfg.tandoor_token == first['tandoor_token']:
                return SimpleNamespace(current_user_id=stalled_identity)
            return self.source

        with patch.object(activation, 'LIFETIME', 0.3), patch.object(setup, 'TandoorClient', side_effect=source):
            response = await asyncio.wait_for(self.wizard('activate', {'confirm': 'yes'}, status=409), 2)
        self.assertTrue(cancelled.is_set())
        self.assertIn('review ran out of time', await response.text())
        self.assertEqual(self.state_rows(), before)

    async def test_sqlite_writer_lock_cannot_outlive_activation_budget(self):
        self.installation()
        draft = await self.second_preview()
        candidate = setup.setup_document(ui.BASE, 1, draft)
        data = {k: v for k, v in candidate.items() if k not in ('connection_id', 'revision')}
        cid = candidate['connection_id']
        before = self.state_rows()
        busy_timeout = self.vault.db.execute('PRAGMA busy_timeout').fetchone()
        with patch.object(activation, 'LIFETIME', 0.4):
            evidence = await read_activation(self.vault, candidate, self.client.server.app['http'])
            with closing(sqlite3.connect(self.vault.directory / 'profiles.sqlite3')) as other:
                other.execute('BEGIN IMMEDIATE')
                started = time.monotonic()
                with self.assertRaisesRegex(ConnectionConflict, 'activation_timeout'):
                    self.vault.activate_connection(1, data, cid=cid, evidence=evidence)
                self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(self.vault.db.execute('PRAGMA busy_timeout').fetchone(), busy_timeout)
        self.assertEqual(self.state_rows(), before)
        evidence = await read_activation(self.vault, candidate, self.client.server.app['http'])
        self.assertEqual(self.vault.activate_connection(1, data, cid=cid, evidence=evidence)['connection_id'], cid)

    async def test_selected_source_edit_conflict_leaves_both_working_configurations_exact(self):
        self.installation();second=await self.second();await self.cycle()
        path='/connections/'+second['connection_id'];before=self.state_rows()
        await self.request(path+'/setup/edit')
        draft=self.store.get(1,ui.csrf_token(self.vault,'user-one'))
        await self.request(path+'/setup/lists',{'revision':draft['revision'],'list_id':['7','8'],
            'bring_uuid':second['bring_list_uuid']},status=409)
        self.assertEqual(self.state_rows(),before)
        self.rows[0]['amount']='6';await self.cycle()
        self.assertEqual(self.vault.get_connection(1,self.first['connection_id'])['links']['1']['t']['spec'],'6 l')

    async def test_reviewed_uncertain_retirement_of_second_keeps_first_and_all_claims(self):
        self.installation();second=await self.second()
        await self.cycle(fail_item=source_item_uuid(second,'3'))
        first=deepcopy(self.vault.get_connection(1,self.first['connection_id']))
        original=self.vault.db.execute('SELECT * FROM sync_intents ORDER BY 1').fetchall()
        path='/connections/'+second['connection_id']
        draft=await self.review_disconnect(second)
        form={'revision':draft['revision'],'confirm':'yes'}
        await self.request(path+'/profile/disconnect/confirm',form,status=409)
        self.assertIsNotNone(self.vault.get_connection(1,second['connection_id']))
        draft=await self.review_disconnect(second)
        await self.request(path+'/profile/disconnect/confirm',{'revision':draft['revision'],'confirm':'yes','retain_uncertain':'yes'})
        self.assertEqual(self.vault.get_connection(1,self.first['connection_id']),first)
        self.assertEqual(self.vault.db.execute('SELECT * FROM sync_intents ORDER BY 1').fetchall(),original)
        self.assertEqual(len(pending_intents(self.vault,1,second['connection_id'])),1)
        validate_authority(self.vault)
        replacement={k:v for k,v in second.items() if k not in ('connection_id','revision','independent_active')}
        with self.assertRaisesRegex(RuntimeError,'ownership_conflict'):self.vault.create_connection(1,replacement)

    async def test_every_selected_management_route_retains_origin_csrf_and_session_checks(self):
        self.installation();second=await self.second();before=self.state_rows()
        for endpoint in ('/language','/setup/edit','/setup/activate','/profile/names','/disconnect',
                         '/profile/disconnect/start','/profile/disconnect/confirm','/profile/mapping/confirm'):
            path='/connections/'+second['connection_id']+endpoint
            for headers,status in [({},401),({'Cookie':'sessionid=user-one'},403),
                ({**self.headers(),'Origin':'null'},403),({**self.headers(),'Origin':'https://attacker.invalid'},403)]:
                await self.request(path,{'confirm':'yes'},headers=headers,status=status)
            await self.request(path,{'csrf':'wrong','confirm':'yes'},status=403)
            self.assertEqual(self.state_rows(),before)

    async def test_incomplete_peer_evidence_and_expired_seal_cannot_activate_or_modify_first(self):
        self.installation();draft=await self.second_preview()
        from selfservice.setup import setup_document
        candidate=setup_document(ui.BASE,1,draft);before=self.state_rows()
        original=deepcopy(self.rows);self.rows[0].pop('created_by')
        await self.wizard('activate',{'confirm':'yes'},status=400)
        self.assertEqual(self.state_rows(),before);self.rows=original
        evidence=await read_activation(self.vault,candidate,self.client.server.app['http'])
        data={k:v for k,v in candidate.items() if k not in ('connection_id','revision')}
        with patch('selfservice.activation.time.monotonic',return_value=evidence.started+61):
            with self.assertRaises(ConnectionConflict):
                self.vault.activate_connection(1,data,cid=candidate['connection_id'],evidence=evidence)
        self.assertEqual(self.state_rows(),before)

    async def test_process_exit_during_activation_rolls_back_reservations_and_after_commit_survives(self):
        self.installation();draft=await self.second_preview()
        from selfservice.setup import setup_document
        candidate=setup_document(ui.BASE,1,draft)
        evidence=await read_activation(self.vault,candidate,self.client.server.app['http'])
        payload=Path(self.temp.name)/'synthetic-activation.json'
        payload.write_text(json.dumps({'candidate':candidate,'evidence':asdict(evidence)}))
        before=self.state_rows()
        script=r'''
import json,os,sys
from selfservice.activation import ActivationEvidence
from selfservice.vault import Vault
p=json.load(open(sys.argv[2]));d=p['candidate'];e=ActivationEvidence(**p['evidence']);v=Vault(sys.argv[1]);db=v.db
class Crash:
    def __getattr__(self,k):return getattr(db,k)
    def execute(self,sql,*args):
        if sys.argv[3]=='before_insert' and sql.startswith('INSERT INTO connections'):os._exit(81)
        result=db.execute(sql,*args)
        if sys.argv[3]=='after_commit' and sql=='COMMIT':os._exit(82)
        return result
v.db=Crash()
v.activate_connection(1,{k:x for k,x in d.items() if k not in ('connection_id','revision')},cid=d['connection_id'],evidence=e)
'''
        for stage,code in [('before_insert',81),('after_commit',82)]:
            result=await asyncio.to_thread(subprocess.run,[sys.executable,'-c',script,self.temp.name,str(payload),stage],capture_output=True,timeout=15)
            self.assertEqual(result.returncode,code,result.stderr.decode())
            self.vault.close();self.vault=Vault(self.temp.name);self.client.server.app['vault']=self.vault
            if stage=='before_insert':self.assertEqual(self.state_rows(),before)
            else:
                self.assertEqual(len(self.vault.list_connections(1)),2)
                self.assertEqual(len(validate_authority(self.vault)[1]),0)
                self.assertEqual(self.vault.get_connection(1,self.first['connection_id'])['links'],self.first['links'])


def selection_for_document(document):
    from selfservice.sources import selection_for
    return selection_for(document)

