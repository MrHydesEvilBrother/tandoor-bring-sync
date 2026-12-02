"""Actual encrypted reviews/POSTs and production single-delivery engine, fake services."""
from copy import deepcopy
from dataclasses import replace
import time
import unittest
from unittest.mock import AsyncMock, patch

from bring_api.types import BringItemOperation
from selfservice.coordination import SynchronizationCoordinator
from selfservice.identity import source_item_uuid
from selfservice.ledger import (_assignment,_identity_key,item_identity,_intent,_mac,finish_intent,validate_authority)
from selfservice.mapping_review import local_fingerprint
from selfservice.reconciliation import approval,expected
from selfservice.setup import SetupStore
from selfservice.sync import config_for
from selfservice.vault import Vault,STORAGE_TABLES
from test_sources import row
import selfservice.__main__ as ui
import selfservice.recovery as recovery
import test_mapping_review as fixtures


class RecoveryTests(unittest.IsolatedAsyncioTestCase):
    for method in ('asyncSetUp','asyncTearDown','idle_worker','snapshot','headers','get',
                   'setup_mapping','current','draft','send'):
        locals()[method]=getattr(fixtures.MappingReviewTests,method)

    async def prepare(self):
        await self.setup_mapping()
        d=self.current();coordinator=SynchronizationCoordinator(self.vault,1,d['connection_id'])
        coordinator.adoption=('1',d['links']['1']['t'],d['links']['1']['b']);coordinator.save(d)
        self.old_op=self.operation('1');self.failure=None
        self.vault.resolve_mapping(1,d['connection_id'],d['revision'],'3',local_fingerprint(d),
            {'eligible':True,'source_state':'unobserved','b':None})
        d=self.current();d['links']['1'].pop('review_reason');d['links']['1']['notice']='Simultaneous changes: review manually'
        self.vault.save_connection(1,d['connection_id'],d)
        self.rows[0]['food']['name']='Private Tandoor article';self.rows[0]['amount']='4'
        self.identifier=source_item_uuid(d,'1')
        self.bring_items[self.identifier]={'name':'Private Bring article','spec':'Organic','status':'recently'}
        self.target.validate_list=AsyncMock()
        async def batch(destination,item,action):
            self.assertFalse(self.vault.db.in_transaction)
            current=self.current()
            entry=next(str(r['id']) for r in self.rows if source_item_uuid(current,str(r['id']))==item['uuid'])
            self.assertEqual(self.operation(entry)['state'],'attempted')
            if self.failure=='before':raise TimeoutError('private password private article')
            self.bring_items[item['uuid']]={'name':item['itemId'],'spec':item['spec'],
                'status':'recently' if action==BringItemOperation.COMPLETE else 'purchase'}
            if self.failure=='after':raise TimeoutError('private password private article')
        self.target.api.batch_update_list.side_effect=batch
        async def write(session,cfg,key,method,payload=None):
            self.assertEqual(method,'PATCH');self.assertEqual(set(payload),{'checked'})
            self.assertEqual(self.operation(key)['state'],'attempted')
            next(r for r in self.rows if str(r['id'])==key).update(payload)
        self.remote_write=AsyncMock(side_effect=write)
        self.patches += [patch('selfservice.sync.config_for',side_effect=lambda d:replace(config_for(d),allow_http=True)),
            patch('selfservice.sync.TandoorClient',return_value=self.source),patch('selfservice.sync.BringClient',return_value=self.target),
            patch('selfservice.sync.tandoor_detail',return_value=None),patch('selfservice.sync.tandoor_write',self.remote_write),
            patch('selfservice.sync.reconciliation_source_access',return_value=True)]
        for p in self.patches[-6:]:p.start()
        return self.current()

    def operation(self,key):return _intent(self.vault,self.current(),key)
    def state(self):return {t:self.vault.db.execute('SELECT * FROM '+t+' ORDER BY 1').fetchall() for t in STORAGE_TABLES}

    async def start_resolution(self,choice='tandoor'):
        await self.get();d=self.draft();token=next(k for k,v in d['items'].items() if v=='1')
        await self.send('resolve',{'revision':d['revision'],'item':token})
        self.assertEqual(self.draft()['step'],'resolution')
        await self.send('choose',{'revision':self.draft()['revision'],'choice':choice})
        self.assertEqual(self.draft()['step'],'resolution-preview')
        return self.draft()

    async def apply(self,d,expected_status=303):
        return await self.send('apply',{'revision':d['revision'],'confirm':'yes'},expected=expected_status)

    async def start_verification(self,key='1'):
        await self.get();d=self.draft();token=next(k for k,v in d['operations'].items() if v==key)
        await self.send('verify',{'revision':d['revision'],'item':token})
        return self.draft()

    async def test_tandoor_resolution_uses_journal_and_preserves_archives_other_items_and_privacy(self):
        before=await self.prepare();d=await self.start_resolution()
        for language in ('en','de'):
            body=await self.get(language=language)
            self.assertTrue('Private Tandoor article' in body and 'Private Bring article' in body)
            self.assertTrue(all(secret not in body for secret in (before['tandoor_token'],before['bring_password'],before['bring_email'])),'Credential in review')
        with self.assertLogs('selfservice',level='INFO') as logs:await self.apply(d)
        self.assertTrue(all('Private Tandoor article' not in r.getMessage() and 'Private Bring article' not in r.getMessage() for r in logs.records),'Private log')
        after=self.current();self.assertEqual(after['links']['1']['b'],expected(after['links']['1']['t']))
        self.assertNotIn('notice',after['links']['1'])
        self.assertEqual(after['links']['2'],before['links']['2']);self.assertEqual(after['links']['3'],before['links']['3'])
        op=self.operation('1');self.assertEqual((op['kind'],op['state']),('bring_add','completed'))
        self.assertEqual(op['previous_digest'],_mac(self.vault.key_bytes,'sync.history.v1',self.old_op))
        self.remote_write.assert_not_awaited();self.assertEqual(self.target.api.batch_update_list.await_count,1)
        await self.apply(d,409);self.assertEqual(self.target.api.batch_update_list.await_count,1)

    async def test_bring_completion_never_reverse_maps_text(self):
        await self.prepare();d=await self.start_resolution('bring');await self.apply(d)
        t=self.current()['links']['1']['t'];self.assertEqual(t['name'],'Private Tandoor article')
        self.assertTrue(t['checked']);self.assertEqual(t['spec'],'4 l')
        self.assertEqual(self.current()['links']['1']['notice'],'Bring text changes cannot safely be applied to Tandoor')
        self.target.api.batch_update_list.assert_not_awaited();self.assertEqual(self.remote_write.await_count,1)

    async def test_tandoor_authority_can_complete_and_replace_reviewed_content(self):
        await self.prepare();self.rows[0]['checked']=True;self.bring_items[self.identifier]['status']='purchase'
        d=await self.start_resolution();self.assertEqual(d['plan']['kind'],'bring_complete')
        await self.apply(d);self.assertEqual(self.bring_items[self.identifier],expected(self.current()['links']['1']['t']))
        self.assertEqual(self.target.api.batch_update_list.await_count,1)

    async def test_already_equal_states_are_adopted_without_a_remote_write(self):
        await self.prepare();self.bring_items[self.identifier]={'name':'Private Tandoor article','spec':'4 l','status':'purchase'}
        d=await self.start_resolution();self.assertEqual(d['plan']['kind'],'adopt');await self.apply(d)
        self.target.api.batch_update_list.assert_not_awaited();self.remote_write.assert_not_awaited()
        self.assertEqual(self.operation('1')['state'],'completed');self.assertNotIn('notice',self.current()['links']['1'])

    async def test_stale_revision_and_concurrent_remote_changes_cannot_execute(self):
        await self.prepare();d=await self.start_resolution();p=self.current();p['last_success']=99
        self.vault.save_connection(1,p['connection_id'],p);await self.apply(d,409)
        d=await self.start_resolution();self.bring_items[self.identifier]['spec']='Concurrent change'
        before=self.state();await self.apply(d,409);self.assertEqual(self.state(),before)
        self.target.api.batch_update_list.assert_not_awaited();self.remote_write.assert_not_awaited()

    async def test_last_moment_membership_or_ownership_change_blocks_delivery(self):
        await self.prepare();d=await self.start_resolution();calls=0
        async def changed():
            nonlocal calls
            calls+=1
            if calls>=2:self.rows[0]['shopping_lists']=[{'id':8}]
            return self.rows
        self.source.entries.side_effect=changed
        await self.apply(d,409);self.target.api.batch_update_list.assert_not_awaited()

    async def test_session_origin_csrf_and_confirmation_requirements(self):
        await self.prepare();d=await self.start_resolution();before=self.state()
        await self.send('apply',{'revision':d['revision']},expected=400)
        await self.send('apply',{'revision':d['revision'],'confirm':'yes'},cookie='user-two',expected=409)
        await self.send('apply',{'revision':d['revision'],'confirm':'yes'},headers={'Cookie':'sessionid=user-one'},expected=403)
        await self.send('apply',{'revision':d['revision'],'confirm':'yes','csrf':'wrong'},expected=403)
        self.assertEqual(self.state(),before);await self.apply(d)

    async def test_session_is_rechecked_after_engine_reads_before_any_attempt(self):
        from aiohttp import web
        await self.prepare();d=await self.start_resolution();before=self.state();original=ui.recheck_read_session;calls=0
        async def expires(*args):
            nonlocal calls
            calls+=1
            if calls>1:raise web.HTTPUnauthorized(text='login_required')
            return await original(*args)
        with patch.object(ui,'recheck_read_session',side_effect=expires):await self.apply(d,401)
        self.assertEqual(self.state(),before);self.target.api.batch_update_list.assert_not_awaited()

    async def test_failed_reads_lost_access_and_invisible_entries_never_authorize_resolution(self):
        await self.prepare()
        for problem in ('owner','sources','destination','read','missing','out_of_scope'):
            with self.subTest(problem=problem):
                d=await self.start_resolution();before=self.state()
                saved_rows=deepcopy(self.rows);saved_sources=deepcopy(self.sources);saved_targets=deepcopy(self.targets)
                if problem=='owner':self.source.current_user_id.return_value=2
                if problem=='sources':self.sources=[]
                if problem=='destination':self.targets=[]
                if problem=='read':self.source.entries.side_effect=TimeoutError('token quantities private article')
                if problem=='missing':self.rows=self.rows[1:]
                if problem=='out_of_scope':self.rows[0]['shopping_lists']=[{'id':9}]
                await self.apply(d,409);self.assertEqual(self.state(),before)
                self.source.current_user_id.return_value=1
                self.rows=saved_rows;self.sources=saved_sources;self.targets=saved_targets
                self.source.entries.side_effect=lambda:self.rows
        self.target.api.batch_update_list.assert_not_awaited();self.remote_write.assert_not_awaited()

    async def test_expired_review_and_cross_connection_form_cannot_mutate_any_record(self):
        p=await self.prepare();d=await self.start_resolution();store=self.client.server.app['mapping_review']
        record=store.records[1];store.records[1]=(time.monotonic()-1,record[1],record[2])
        before=self.state();await self.apply(d,409);self.assertEqual(self.state(),before)
        foreign={k:deepcopy(v) for k,v in p.items() if k not in ('connection_id','revision')}
        foreign.update(user_id=2,tandoor_url='https://private.invalid',bring_list_uuid='private-target',links={})
        other=self.vault.create_connection(2,foreign)
        d=await self.start_resolution();before=self.state()
        response=await self.client.post('/connections/'+other['connection_id']+'/profile/mapping/apply',
            data={'csrf':ui.csrf_token(self.vault,'user-one'),'revision':d['revision'],'confirm':'yes'},
            headers=self.headers(),allow_redirects=False)
        self.assertEqual(response.status,404);self.assertEqual(self.state(),before)
        self.target.api.batch_update_list.assert_not_awaited()

    async def test_unknown_notice_is_not_remote_write_authority(self):
        await self.prepare();p=self.current();p['links']['1']['notice']='Unknown old exception'
        self.vault.save_connection(1,p['connection_id'],p)
        await self.get();token=next(k for k,v in self.draft()['items'].items() if v=='1')
        await self.send('resolve',{'revision':self.draft()['revision'],'item':token})
        self.assertFalse(self.draft()['eligible'])
        await self.send('choose',{'revision':self.draft()['revision'],'choice':'tandoor'},expected=409)
        self.target.api.batch_update_list.assert_not_awaited()

    async def test_lost_response_is_verified_after_restart_without_redelivery(self):
        await self.prepare();d=await self.start_resolution();self.failure='after';await self.apply(d,409)
        op=self.operation('1');self.assertEqual(op['state'],'uncertain')
        self.vault.close();self.vault=Vault(self.temp.name);self.client.server.app['vault']=self.vault
        self.client.server.app['mapping_review']=SetupStore(self.vault.key);self.client.server.app['mapping_review'].lifetime=300
        await self.apply(d,409);self.failure=None
        saved = self.current()
        now = time.time()
        saved['detail_probe_backoff'] = {'1': {'missing_since': now - 86400, 'checked_at': now, 'delay': None}}
        self.vault.save_connection(1, saved['connection_id'], saved)
        hidden = self.rows.pop(0)
        self.detail.return_value = hidden
        review = await self.start_verification()
        self.assertTrue(review['eligible'])
        self.detail.assert_awaited()
        with patch('selfservice.sync.tandoor_detail', return_value=hidden) as detail:
            await self.send('verify-confirm', {'revision': review['revision'], 'confirm': 'yes'})
            detail.assert_awaited_once()
        self.assertNotIn('detail_probe_backoff', self.current())
        self.assertEqual(self.operation('1')['operation_id'],op['operation_id'])
        self.assertEqual(self.operation('1')['state'],'completed')
        self.assertEqual(self.target.api.batch_update_list.await_count,1)
        self.assertEqual(self.current()['activity'][-1]['event'],'recovery_verified')

    async def test_unapplied_or_modified_uncertain_write_remains_quarantined(self):
        await self.prepare();d=await self.start_resolution();self.failure='before';await self.apply(d,409)
        before=self.state();review=await self.start_verification();self.assertFalse(review['eligible'])
        await self.send('verify-confirm',{'revision':review['revision'],'confirm':'yes'},expected=409)
        self.assertEqual(self.state(),before);self.assertEqual(self.target.api.batch_update_list.await_count,1)
        self.assertEqual(self.operation('1')['state'],'uncertain')

    async def test_uncertain_removal_is_never_recovered_from_absence(self):
        await self.prepare();p=self.current();coordinator=SynchronizationCoordinator(self.vault,1,p['connection_id'])
        op=coordinator.begin(p,'2','bring_remove',None,p['links']['2']['b'],None,None)
        coordinator.uncertain(p,op)
        self.rows=[r for r in self.rows if r['id']!=2]
        before=self.state();d=await self.start_verification('2');self.assertFalse(d['eligible'])
        await self.send('verify-confirm',{'revision':d['revision'],'confirm':'yes'},expected=409)
        self.assertEqual(self.state(),before);self.target.api.batch_update_list.assert_not_awaited()

    async def test_recovery_confirmation_rechecks_exact_states_and_preserves_original_intent(self):
        await self.prepare();d=await self.start_resolution();self.failure='after';await self.apply(d,409)
        d=await self.start_verification();op=self.operation('1');before=self.state()
        self.bring_items[self.identifier]['name']='Changed after verification preview'
        await self.send('verify-confirm',{'revision':d['revision'],'confirm':'yes'},expected=409)
        self.assertEqual(self.state(),before);self.assertEqual(self.operation('1'),op)
        self.assertEqual(self.target.api.batch_update_list.await_count,1)

    async def test_bring_resolution_lost_patch_response_keeps_text_warning_when_verified(self):
        await self.prepare();d=await self.start_resolution('bring');original=self.remote_write.side_effect
        async def lost(*args):
            await original(*args)
            raise TimeoutError('private exception')
        self.remote_write.side_effect=lost
        await self.apply(d,409);d=await self.start_verification();self.assertTrue(d['eligible'])
        await self.send('verify-confirm',{'revision':d['revision'],'confirm':'yes'})
        self.assertEqual(self.remote_write.await_count,1);self.assertTrue(self.current()['links']['1']['notice'])
        self.assertEqual(self.current()['last_error'],'sync_warning')

    async def reconciliation(self):
        await self.prepare();p=self.current();t={'name':'Old decision','spec':'','checked':False}
        b={'name':'Old Bring decision','spec':'','status':'purchase'}
        p['reconciliation']=approval(p,{'conflicts':{'99':{'t':t,'b':b}}},300)
        p['reconciliation']['invalidated']=True;p['last_error']='reconciliation_required'
        self.vault.save_connection(1,p['connection_id'],p)
        self.rows.append(row(99,[7]));self.bring_items[source_item_uuid(p,'99')]={'name':'Fresh Bring','spec':'new','status':'purchase'}
        return self.current()

    async def start_renewal(self):
        await self.get();await self.send('renew',{'revision':self.draft()['revision']});return self.draft()

    async def test_unused_reconciliation_renews_with_permanent_prior_decisions_and_no_remote_write(self):
        before=await self.reconciliation();old=deepcopy(before['reconciliation']);d=await self.start_renewal()
        for language in ('en','de'):
            body=await self.get(language=language)
            self.assertIn('Fresh Bring',body)
            self.assertIn('Proposed states after this action' if language=='en' else 'Vorgeschlagene Zustände nach dieser Aktion',body)
        await self.send('renew-confirm',{'revision':d['revision'],'confirm':'yes'})
        after=self.current();self.assertNotIn('invalidated',after['reconciliation'])
        index=_identity_key(self.vault,item_identity(after,'99'));holder=_assignment(self.vault,index)['holders'][0]
        self.assertEqual(holder['retained']['approval_history'],[old])
        self.assertEqual(after['links'],before['links']);self.assertEqual(after['revision'],before['revision']+1)
        self.target.api.batch_update_list.assert_not_awaited();self.remote_write.assert_not_awaited()
        self.vault.close();self.vault=Vault(self.temp.name);self.client.server.app['vault']=self.vault
        validate_authority(self.vault)
        self.vault.delete_connection(1,after['connection_id'])
        self.assertEqual(_assignment(self.vault,index)['holders'][0]['retained']['approval_history'],[old])

    async def test_consumed_or_journaled_approval_cannot_be_renewed_even_if_completed(self):
        before=await self.reconciliation();p=self.current();decision=p['reconciliation']['items']['99']
        decision['attempted']=True;self.vault.save_connection(1,p['connection_id'],p)
        await self.get();await self.send('renew',{'revision':self.draft()['revision']},expected=409)
        decision['attempted']=False;self.vault.save_connection(1,p['connection_id'],p)
        coordinator=SynchronizationCoordinator(self.vault,1,p['connection_id'])
        op=coordinator.begin(p,'99','bring_add',decision['t'],decision['b'],decision['t'],expected(decision['t']))
        for completed in (False,True):
            if completed:
                with self.vault._transaction():finish_intent(self.vault,p,op)
            before=self.state();await self.get();await self.send('renew',{'revision':self.draft()['revision']},expected=409)
            self.assertEqual(self.state(),before)

    async def test_renewed_approval_uses_original_worker_delivery_and_keeps_prior_history(self):
        from selfservice.sync import sync_profile
        await self.reconciliation();old=deepcopy(self.current()['reconciliation']);d=await self.start_renewal()
        await self.send('renew-confirm',{'revision':d['revision'],'confirm':'yes'})
        p=self.current();coordinator=SynchronizationCoordinator(self.vault,1,p['connection_id'])
        await sync_profile(p,None,coordinator.save,ownership=coordinator)
        after=self.current();self.assertNotIn('reconciliation',after)
        self.assertEqual(self.operation('99')['state'],'completed')
        holder=_assignment(self.vault,_identity_key(self.vault,item_identity(after,'99')))['holders'][0]
        self.assertEqual(holder['retained']['approval_history'],[old])
        self.assertEqual(self.target.api.batch_update_list.await_count,1)

    async def test_failed_renewal_commit_preserves_original_approval_and_all_history(self):
        await self.reconciliation();d=await self.start_renewal();before=self.state()
        with patch.object(self.vault,'_save',side_effect=RuntimeError('sensitive exception')):
            await self.send('renew-confirm',{'revision':d['revision'],'confirm':'yes'},expected=500)
        self.assertEqual(self.state(),before);validate_authority(self.vault)

    async def test_retained_approval_extension_remains_strictly_validated(self):
        await self.reconciliation();d=await self.start_renewal()
        await self.send('renew-confirm',{'revision':d['revision'],'confirm':'yes'})
        index=_identity_key(self.vault,item_identity(self.current(),'99'))
        raw=self.vault.db.execute('SELECT ciphertext FROM ownership_assignments WHERE identity_key=?',(index,)).fetchone()[0]
        for problem in ('owner','attempted','extra','items','capacity'):
            with self.subTest(problem=problem):
                value=_assignment(self.vault,index);history=value['holders'][0]['retained']['approval_history'];old=history[0]
                if problem=='owner':old['owner']=2
                if problem=='attempted':old['items']['99']['attempted']=True
                if problem=='extra':old['unsafe_override']=True
                if problem=='items':old['items']={}
                if problem=='capacity':history.extend([deepcopy(old)]*recovery.MAX_APPROVAL_HISTORY)
                try:
                    with self.vault._transaction():
                        self.vault.db.execute('UPDATE ownership_assignments SET ciphertext=? WHERE identity_key=?',
                            (self.vault._encrypt(value),index))
                    with self.assertRaisesRegex(RuntimeError,'ownership_corrupt'):validate_authority(self.vault)
                finally:
                    with self.vault._transaction():
                        self.vault.db.execute('UPDATE ownership_assignments SET ciphertext=? WHERE identity_key=?',(raw,index))
        validate_authority(self.vault)

    async def test_changed_renewal_evidence_and_history_capacity_fail_closed(self):
        await self.reconciliation();d=await self.start_renewal();self.rows[-1]['amount']='7'
        before=self.state();await self.send('renew-confirm',{'revision':d['revision'],'confirm':'yes'},expected=409)
        self.assertEqual(self.state(),before)
        d=await self.start_renewal();await self.send('renew-confirm',{'revision':d['revision'],'confirm':'yes'})
        p=self.current();p['reconciliation']['invalidated']=True;self.vault.save_connection(1,p['connection_id'],p)
        with patch.object(recovery,'MAX_APPROVAL_HISTORY',1):
            before=self.state();await self.get();await self.send('renew',{'revision':self.draft()['revision']},expected=409)
            self.assertEqual(self.state(),before)
