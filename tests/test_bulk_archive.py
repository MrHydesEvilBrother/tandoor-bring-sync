"""Disposable bulk reviews: exact-set binding, atomic failures, durable guards."""
import asyncio
from copy import deepcopy
import time
import unittest
from unittest.mock import patch
import test_mapping_review as single
from selfservice.connections import ConnectionConflict
from selfservice.mapping_review import local_fingerprint
from selfservice.vault import Vault
from selfservice.setup import SetupStore
from selfservice.ledger import validate_authority
import selfservice.__main__ as ui
import selfservice.mapping_review as review

class BulkArchiveTests(unittest.IsolatedAsyncioTestCase):
    for _method in ('asyncSetUp','asyncTearDown','idle_worker','snapshot','headers','get',
                    'setup_mapping','current','draft','send','assert_no_writes'):
        locals()[_method] = getattr(single.MappingReviewTests, _method)

    async def start(self):
        await self.get()
        await self.send('bulk-start', {'revision':self.draft()['revision']})
        return self.draft()

    async def confirm(self, draft, expected=303, **extra):
        return await self.send('bulk-confirm', {'revision':draft['revision'], 'confirm':'yes', 'uncertainty':'yes', **extra}, expected=expected)

    def unchanged(self):
        self.assertFalse(any(link.get('resolved') for link in self.current()['links'].values()))
        self.assert_no_writes()

    async def test_all_archive_and_restart_preserves_ownership(self):
        await self.setup_mapping()
        d=await self.start(); self.assertEqual(d['keys'],['1','2','3']);self.assertTrue(d['eligible'])
        body=await self.get();self.assertIn('Tandoor ID: 1',body);self.assertIn('&lt;script&gt;',body)
        await self.confirm(d)
        self.assertTrue(all(link.get('resolved') for link in self.current()['links'].values()))
        self.assert_no_writes()
        self.vault.close();self.vault=Vault(self.temp.name);self.client.server.app['vault']=self.vault
        assignments,_=validate_authority(self.vault)
        self.assertTrue(any(h['archive'] for a in assignments.values() for h in a['holders']))
        body=await self.get();self.assertNotIn('/mapping/bulk-start',body)
        await self.confirm(d,expected=409)

    async def test_archived_excluded_and_replay_rejected(self):
        await self.setup_mapping()
        d=await self.start();await self.confirm(d)
        await self.confirm(d,expected=409)
        await self.get();self.assertFalse(self.draft()['items'])

    def complete_intent(self, key):
        from selfservice.coordination import SynchronizationCoordinator
        p=self.current();link=p['links'][key]
        link['b']['name']=link['t']['name']
        self.vault.save_connection(1,p['connection_id'],p)
        coordinator=SynchronizationCoordinator(self.vault,1,p['connection_id'])
        coordinator.observe_scope(p,key,{'id':int(key),'created_by':{'id':1},'shopping_lists':[{'id':7}]})
        operation=coordinator.begin(p,key,'bring_add',link['t'],None,link['t'],link['b'])
        coordinator.verified=operation
        coordinator.save(p)

    async def test_completed_intents_with_28_archives_match_single_item_rules(self):
        await self.setup_mapping(absent=True)
        from test_service import profile
        from selfservice.activation import mark_reviewed_owner
        from selfservice.sources import SourceSelection
        with patch.object(self.vault, 'check_candidate'):
            # Seed an unrelated pre-existing compatibility record on this instance.
            other=self.vault.create_connection(2,{**profile(),'schema':2,'user_id':2,'mode':'own',
                'tandoor_url':ui.BASE,'bring_list_uuid':'other-destination',
                'source_selection':SourceSelection((99,)).document(),'source_selection_active':True})
        with self.vault._transaction():
            mark_reviewed_owner(self.vault, 2)
        other = self.vault.get_connection(2, other['connection_id'])
        p=self.current()
        for key in range(10,38):p['links'][str(key)]=deepcopy(p['links']['1'])
        self.vault.save_connection(1,p['connection_id'],p)
        for key in range(10,38):
            p=self.current()
            self.vault.resolve_mapping(1,p['connection_id'],p['revision'],str(key),local_fingerprint(p),
                {'eligible':True,'source_state':'unobserved','b':None})
        for key in ('1','2','3'):self.complete_intent(key)
        intents=self.vault.db.execute('SELECT * FROM sync_intents ORDER BY 1').fetchall()
        before=deepcopy(self.current())
        # The ordinary single-item transition permits this exact completed history.
        d=await single.MappingReviewTests.start(self,'1')
        await single.MappingReviewTests.confirm(self,d)
        d=await self.start();self.assertTrue(d['eligible']);self.assertEqual(d['keys'],['2','3'])
        await self.confirm(d)
        after=self.current()
        self.assertEqual(sum(bool(link.get('resolved')) for link in after['links'].values()),31)
        for key,link in before['links'].items():
            for field in link:self.assertEqual(after['links'][key][field],link[field])
        self.assertEqual(self.vault.db.execute('SELECT * FROM sync_intents ORDER BY 1').fetchall(),intents)
        self.assertEqual(self.vault.get_connection(2,other['connection_id']),other)
        self.vault.close();self.vault=Vault(self.temp.name);self.client.server.app['vault']=self.vault
        assignments,_=validate_authority(self.vault)
        self.assertEqual(sum(any(h['archive'] for h in a['holders']) for a in assignments.values()),31)
        self.assert_no_writes()

    async def test_checkboxes_session_origin_and_csrf(self):
        await self.setup_mapping();d=await self.start()
        for fields in ({'confirm':''},{'uncertainty':''}):
            await self.confirm(d,expected=400,**fields)
        await self.send('bulk-confirm',{'revision':d['revision'],'confirm':'yes','uncertainty':'yes'},cookie='user-two',expected=409)
        await self.confirm(d,expected=403,csrf='forged')
        await self.send('bulk-confirm',{'revision':d['revision']},headers={'Cookie':'sessionid=user-one','Origin':'https://foreign.invalid'},expected=403)
        self.unchanged()

    async def test_expired_and_restart_review(self):
        await self.setup_mapping();d=await self.start()
        store=self.client.server.app['mapping_review'];d['deadline']=time.monotonic()+0.02
        store.put(1,ui.csrf_token(self.vault,'user-one'),d)
        await asyncio.sleep(0.03)
        await self.confirm(d,expected=409);self.unchanged()
        d=await self.start();self.client.server.app['mapping_review']=SetupStore(self.vault.key)
        await self.confirm(d,expected=409);self.unchanged()

    async def test_remote_change_rejects_whole_set(self):
        await self.setup_mapping();d=await self.start()
        self.rows[1]['amount']='999'
        await self.confirm(d,expected=409);self.unchanged()

    async def test_worker_revision_change_rejects_all(self):
        await self.setup_mapping();d=await self.start()
        p=self.current();p['links']['2']['missing']=4
        self.vault.save_connection(1,p['connection_id'],p)
        await self.confirm(d,expected=409);self.unchanged()

    async def test_parallel_submission_consumes_once(self):
        await self.setup_mapping();d=await self.start()
        values={'csrf':ui.csrf_token(self.vault,'user-one'),'revision':d['revision'],'confirm':'yes','uncertainty':'yes'}
        replies=await asyncio.gather(*(self.client.post('/profile/mapping/bulk-confirm',data=values,headers=self.headers(),allow_redirects=False) for _ in range(2)))
        self.assertEqual(sorted(r.status for r in replies),[303,409]);self.assert_no_writes()

    async def test_second_transition_interruption_rolls_back(self):
        await self.setup_mapping();self.complete_intent('1')
        d=await self.start();before=self.current()
        history={table:self.vault.db.execute('SELECT * FROM '+table+' ORDER BY 1').fetchall()
                 for table in ('sync_intents','ownership_assignments')}
        original=self.vault._resolve_mapping;calls=0
        def interrupted(*args):
            nonlocal calls
            calls+=1
            if calls==2:raise RuntimeError('simulated interruption')
            return original(*args)
        with patch.object(self.vault,'_resolve_mapping',side_effect=interrupted):
            await self.confirm(d,expected=500)
        self.assertEqual(self.current(),before);self.unchanged()
        self.assertEqual({table:self.vault.db.execute('SELECT * FROM '+table+' ORDER BY 1').fetchall()
                          for table in history},history)
        validate_authority(self.vault)

    async def test_commit_failure_rolls_back(self):
        await self.setup_mapping();d=await self.start();before=self.current();db=self.vault.db
        class FailCommit:
            def __getattr__(self,name): return getattr(db,name)
            def execute(self,sql,*args):
                if sql=='COMMIT':raise RuntimeError('simulated commit failure')
                return db.execute(sql,*args)
        self.vault.db=FailCommit()
        try: await self.confirm(d,expected=500)
        finally:self.vault.db=db
        self.assertEqual(self.current(),before);self.unchanged();validate_authority(self.vault)

    async def test_mixed_eligibility_disables_all(self):
        await self.setup_mapping();self.complete_intent('1')
        from selfservice.identity import source_item_uuid
        self.bring_items[source_item_uuid(self.current(),'2')]=deepcopy(self.current()['links']['2']['b'])
        d=await self.start();self.assertFalse(d['eligible'])
        self.assertEqual(d['blocked_reason'],'bulk_archive_unsafe')
        from selfservice.i18n import translate
        for language in ('en','de'):
            self.assertIn(translate(language,'bulk_archive_unsafe'),await self.get(language=language))
        self.assertTrue(d['evidence']['1']['eligible'])
        self.assertFalse(d['evidence']['2']['eligible'])
        p=self.current()
        with self.assertRaises(ConnectionConflict):
            self.vault.resolve_mappings(1,p['connection_id'],p['revision'],d['keys'],local_fingerprint(p),d['evidence'])
        await self.confirm(d,expected=409);self.unchanged()

    async def test_foreign_connection_and_bounded_set(self):
        await self.setup_mapping();self.complete_intent('1')
        with patch.object(review,'MAX_BATCH',2):
            d=await self.start();self.assertEqual(d['keys'],['1','2']);await self.confirm(d)
        await self.get();self.assertEqual(list(self.draft()['items'].values()),['3'])
        p=self.current()
        with self.assertRaises(ConnectionConflict):
            self.vault.resolve_mappings(2,p['connection_id'],p['revision'],['3'],local_fingerprint(p),{'3':{}})
        self.assertNotIn('resolved',p['links']['3']);self.assert_no_writes()

    async def test_attempted_intent_blocks_entire_review(self):
        await self.setup_mapping();self.complete_intent('1')
        from selfservice.coordination import SynchronizationCoordinator
        p=self.current();link=p['links']['2']
        coordinator=SynchronizationCoordinator(self.vault,1,p['connection_id'])
        operation=coordinator.begin(p,'2','bring_add',link['t'],None,link['t'],link['b'])
        before=self.vault.db.execute('SELECT * FROM sync_intents').fetchall()
        d=await self.start();self.assertFalse(d['eligible'])
        self.assertEqual(d['blocked_reason'],'operation_uncertain')
        p=self.current()
        with self.assertRaises(ConnectionConflict):
            self.vault.resolve_mappings(1,p['connection_id'],p['revision'],d['keys'],local_fingerprint(p),d['evidence'])
        await self.confirm(d,expected=409);self.unchanged()
        self.assertEqual(self.vault.db.execute('SELECT * FROM sync_intents').fetchall(),before)
        coordinator.uncertain(p,operation)
        d=await self.start();self.assertFalse(d['eligible'])
        p=self.current()
        with self.assertRaises(ConnectionConflict):
            self.vault.resolve_mappings(1,p['connection_id'],p['revision'],d['keys'],local_fingerprint(p),d['evidence'])
        await self.confirm(d,expected=409);self.unchanged()

    async def test_limit_and_no_network_inside_transaction(self):
        await self.setup_mapping();original=review.evidence
        async def checked(*args):
            self.assertFalse(self.vault.db.in_transaction)
            return await original(*args)
        with patch.object(review,'evidence',side_effect=checked),patch.object(review,'MAX_ARCHIVES',2):
            d=await self.start();self.assertFalse(d['eligible']);self.assertEqual(d['blocked_reason'],'bulk_archive_limit')
            await self.confirm(d,expected=409)
        self.unchanged()

    async def test_changes_during_reads_and_deadline_during_io(self):
        await self.setup_mapping();d=await self.start();original=review.evidence
        async def changed(*args):
            result=await original(*args)
            p=self.current();p['links']['2']['missing']+=1
            self.vault.save_connection(1,p['connection_id'],p)
            return result
        with patch.object(review,'evidence',side_effect=changed):
            await self.confirm(d,expected=409)
        self.unchanged()
        d=await self.start();d['deadline']=time.monotonic()+0.05
        self.client.server.app['mapping_review'].put(1,ui.csrf_token(self.vault,'user-one'),d)
        async def delayed(*args):
            result=await original(*args);await asyncio.sleep(0.06);return result
        with patch.object(review,'evidence',side_effect=delayed):
            await self.confirm(d,expected=409)
        self.unchanged()
