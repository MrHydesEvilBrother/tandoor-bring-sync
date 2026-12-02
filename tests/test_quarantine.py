"""Item-scoped uncertainty and owner-reviewed retirement, with real SQLite."""
import asyncio
from copy import deepcopy
import sqlite3
import subprocess
import sys
import unittest
from unittest.mock import patch

from selfservice.coordination import SynchronizationCoordinator
from selfservice.ledger import (_identity_key, item_identity, pending_intents, retirement_review, validate_authority)
from selfservice.pages import dashboard_status
from selfservice.reconciliation import approval
from selfservice.sources import SourceSelection
from selfservice.vault import STORAGE_TABLES, Vault
from test_sources import row
import test_sync_authority as worker_fixtures
import test_coordination as atomic_fixtures


class QuarantineTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = worker_fixtures.AuthorityWorkerTests.asyncSetUp
    asyncTearDown = worker_fixtures.AuthorityWorkerTests.asyncTearDown
    create = worker_fixtures.AuthorityWorkerTests.create
    current = worker_fixtures.AuthorityWorkerTests.current
    cycle = worker_fixtures.AuthorityWorkerTests.cycle
    intents = worker_fixtures.AuthorityWorkerTests.intents
    restart = worker_fixtures.AuthorityWorkerTests.restart

    def state_rows(self):
        return {table:self.vault.db.execute('SELECT * FROM '+table+' ORDER BY 1').fetchall() for table in STORAGE_TABLES}

    def protected_bytes(self, key='1'):
        index=_identity_key(self.vault,item_identity(self.document,key))
        return (self.vault.db.execute('SELECT * FROM sync_intents WHERE identity_key=?',(index,)).fetchone(),
                self.vault.db.execute('SELECT * FROM ownership_assignments WHERE identity_key=?',(index,)).fetchone())

    async def partial(self, expanded=False):
        if expanded:
            self.vault.delete_connection(1,self.document['connection_id'])
            self.document=self.create(expanded=True)
        self.rows[self.document['tandoor_token']]=[row(1,[7]),row(2,[] if expanded else [7])]
        self.failure='before';self.failure_key='1'
        await self.cycle()
        self.assertEqual({op['entry_id']:op['state'] for op in self.intents().values()},
                         {'1':'uncertain','2':'completed'})
        self.assertEqual(set(self.current()['links']),{'2'})
        self.assertEqual(self.current()['last_error'],'operation_uncertain')
        self.assertIsNone(self.current().get('last_success'))
        return self.protected_bytes()

    async def assert_restart_independence(self, expanded):
        protected=await self.partial(expanded)
        self.restart();self.failure=None
        self.rows[self.document['tandoor_token']][1]['amount']='3'
        for _ in range(2):await self.cycle()
        self.assertEqual(len([d for d in self.deliveries if d[1]==worker_fixtures.source_item_uuid(self.document,'1')]),1)
        self.assertEqual(self.protected_bytes(),protected)
        self.assertEqual(self.current()['links']['2']['t']['spec'],'3 l')
        self.assertEqual(self.current()['last_error'],'operation_uncertain')
        self.assertIsNone(self.current().get('last_success'))
        self.assertEqual(dashboard_status(self.current()),'partial')
        self.assertEqual(len(validate_authority(self.vault)[1]),2)

    async def test_failed_before_delivery_quarantines_only_item_and_survives_legacy_restart(self):
        await self.assert_restart_independence(False)

    async def test_expanded_unassigned_item_continues_with_quarantined_named_item(self):
        await self.assert_restart_independence(True)

    async def test_quarantined_mapping_is_never_changed_by_absence_or_scope_observation(self):
        self.rows[self.document['tandoor_token']]=[row(1,[7]),row(2,[7])]
        await self.cycle();success=self.current()['last_success']
        self.failure='before';self.failure_key='1'
        self.rows[self.document['tandoor_token']][0]['amount']='4'
        await self.cycle();protected=self.protected_bytes();baseline=deepcopy(self.current()['links']['1'])
        self.restart();self.failure=None
        self.rows[self.document['tandoor_token']]=[row(2,[7])]
        self.items['bring-list'].pop(worker_fixtures.source_item_uuid(self.document,'1'),None)
        for _ in range(3):await self.cycle()
        self.assertEqual(self.current()['links']['1'],baseline)
        self.assertEqual(self.protected_bytes(),protected)
        self.assertEqual(self.current()['last_success'],success)
        self.assertFalse(any(d[2]=='DELETE' for d in self.deliveries))

    async def test_item_inspection_timeout_does_not_block_other_verified_entries(self):
        protected=await self.partial()
        self.rows[self.document['tandoor_token']]=[row(2,[7])]
        self.rows[self.document['tandoor_token']][0]['amount']='4'
        self.failure=None
        with patch('selfservice.sync.tandoor_detail',side_effect=TimeoutError('synthetic hidden item')):
            await self.cycle()
        self.assertEqual(self.current()['links']['2']['t']['spec'],'4 l')
        self.assertEqual(self.protected_bytes(),protected)

    async def test_historical_legacy_removal_stays_quarantined_despite_absence_and_other_item_progress(self):
        self.rows[self.document['tandoor_token']]=[row(1,[7]),row(2,[7])]
        await self.cycle();success=self.current()['last_success']
        self.rows[self.document['tandoor_token']]=[row(2,[7])]
        self.rows[self.document['tandoor_token']][0]['amount']='3'
        # Retain an unresolved removal written by an older worker. The retired
        # legacy path must neither deliver it nor infer success from absence.
        d=self.current();coordinator=SynchronizationCoordinator(self.vault,1,d['connection_id'])
        operation=coordinator.begin(d,'1','bring_remove',None,d['links']['1']['b'],None,None)
        coordinator.uncertain(d,operation);await self.cycle()
        original=next(op for op in self.intents().values() if op['entry_id']=='1')
        self.assertEqual((original['kind'],original['state']),('bring_remove','uncertain'))
        protected=self.protected_bytes();calls=len(self.deliveries)
        self.items['bring-list'].pop(worker_fixtures.source_item_uuid(self.document,'1'))
        self.restart();self.failure=None
        self.rows[self.document['tandoor_token']][0]['amount']='4'
        for _ in range(2):await self.cycle()
        self.assertEqual(len(self.deliveries),calls+1)  # Only the independent update.
        self.assertEqual(self.protected_bytes(),protected)
        self.assertIn('1',self.current()['links'])
        self.assertEqual(self.current()['links']['2']['t']['spec'],'4 l')
        self.assertEqual(self.current()['last_success'],success)

    async def test_exact_equality_recovers_original_item_without_redelivery(self):
        self.rows[self.document['tandoor_token']]=[row(1,[7]),row(2,[7])]
        self.failure='after';self.failure_key='1';await self.cycle()
        self.assertEqual(set(self.current()['links']),{'2'})
        self.assertIsNone(self.current().get('last_success'))
        original=next(op for op in self.intents().values() if op['entry_id']=='1')
        self.restart();self.failure=None;await self.cycle()
        recovered=next(op for op in self.intents().values() if op['entry_id']=='1')
        self.assertEqual(recovered['operation_id'],original['operation_id'])
        self.assertEqual(recovered['state'],'completed')
        self.assertEqual(len([d for d in self.deliveries if d[1]==original['identity']['bring_uuid']]),1)
        self.assertFalse(pending_intents(self.vault,1,self.document['connection_id']))
        self.assertIsNotNone(self.current().get('last_success'))

    async def test_independent_approval_can_complete_while_original_approval_stays_quarantined(self):
        self.rows[self.document['tandoor_token']]=[row(1,[7]),row(2,[7])]
        t={'name':'Milk','spec':'2 l','checked':False};b={'name':'Old','spec':'old','status':'purchase'}
        d=self.current()
        d['reconciliation']=approval(d,{'conflicts':{key:{'t':deepcopy(t),'b':deepcopy(b)} for key in ('1','2')}},300)
        for key in ('1','2'):self.items['bring-list'][worker_fixtures.source_item_uuid(d,key)]=deepcopy(b)
        self.vault.save_connection(1,d['connection_id'],d)
        header={k:v for k,v in d['reconciliation'].items() if k!='items'}
        self.failure='before';self.failure_key='1';await self.cycle()
        current=self.current()
        self.assertEqual(set(current['links']),{'2'})
        self.assertEqual(set(current['reconciliation']['items']),{'1'})
        self.assertTrue(current['reconciliation']['items']['1']['attempted'])
        self.assertEqual({k:v for k,v in current['reconciliation'].items() if k!='items'},header)
        protected=self.protected_bytes();self.restart();self.failure=None;await self.cycle()
        self.assertEqual(self.protected_bytes(),protected)
        self.assertEqual(set(self.current()['links']),{'2'})

    async def test_source_edit_and_direct_baseline_replacement_cannot_discard_quarantine(self):
        await self.partial(expanded=True);d=self.current();before=self.state_rows()
        with self.assertRaisesRegex(RuntimeError,'operation_uncertain'):
            self.vault.configure_sources(1,d['connection_id'],d['revision'],SourceSelection((8,)),{'8':'Other'})
        changed=deepcopy(d);changed['links']['1']=deepcopy(d['links']['2'])
        with self.assertRaisesRegex(RuntimeError,'operation_uncertain'):
            self.vault.save_connection(1,d['connection_id'],changed)
        with self.assertRaisesRegex(RuntimeError,'operation_uncertain'):
            self.vault.delete_connection(1,d['connection_id'])
        self.assertEqual(self.state_rows(),before)

    async def test_reviewed_retirement_keeps_original_intents_items_and_destination_fenced(self):
        await self.partial();d=self.current()
        original=self.vault.db.execute('SELECT * FROM sync_intents ORDER BY 1').fetchall()
        binding,count=retirement_review(self.vault,1,d['connection_id']);self.assertEqual(count,1)
        self.vault.retire_connection(1,d['connection_id'],expected_revision=d['revision'],expected_retirement=binding)
        self.restart();self.assertIsNone(self.current())
        self.assertEqual(self.vault.db.execute('SELECT * FROM sync_intents ORDER BY 1').fetchall(),original)
        self.assertEqual(len(pending_intents(self.vault,1,d['connection_id'])),1)
        assignments,_=validate_authority(self.vault)
        self.assertTrue(all(h['disconnected'] for a in assignments.values() for h in a['holders']))
        before=self.state_rows()
        with self.assertRaisesRegex(RuntimeError,'ownership_conflict'):self.create()
        self.assertEqual(self.state_rows(),before)
        replacement=self.create(destination='replacement-destination')
        coordinator=SynchronizationCoordinator(self.vault,1,replacement['connection_id'])
        t={'name':'Milk','spec':'2 l','checked':False};b={'name':'Milk','spec':'2 l','status':'purchase'}
        with self.assertRaisesRegex(RuntimeError,'ownership_conflict'):
            coordinator.begin(replacement,'1','bring_add',t,None,t,b)
        self.assertEqual(self.vault.db.execute('SELECT * FROM sync_intents ORDER BY 1').fetchall(),original)

    async def test_owner_invalid_binding_and_stale_intent_review_cannot_retire(self):
        await self.partial();d=self.current();binding,_=retirement_review(self.vault,1,d['connection_id'])
        before=self.state_rows()
        for owner,revision,evidence in ((2,d['revision'],binding),(1,d['revision']-1,binding),(1,d['revision'],'forged')):
            with self.assertRaises(RuntimeError):
                self.vault.retire_connection(owner,d['connection_id'],expected_revision=revision,expected_retirement=evidence)
            self.assertEqual(self.state_rows(),before)
        coordinator=SynchronizationCoordinator(self.vault,1,d['connection_id'])
        t={'name':'Milk','spec':'2 l','checked':False};b={'name':'Milk','spec':'2 l','status':'purchase'}
        coordinator.begin(d,'3','bring_add',t,None,t,b)
        before=self.state_rows()
        with self.assertRaisesRegex(RuntimeError,'disconnect_changed'):
            self.vault.retire_connection(1,d['connection_id'],expected_revision=d['revision'],expected_retirement=binding)
        self.assertEqual(self.state_rows(),before)

    async def test_retirement_cannot_release_claims_when_an_old_request_is_still_inflight(self):
        entered,release=asyncio.Event(),asyncio.Event();self.barrier=(entered,release)
        task=asyncio.create_task(self.cycle());await asyncio.wait_for(entered.wait(),3)
        other=Vault(self.temp.name)
        try:
            d=other.get_connection(1,self.document['connection_id'])
            binding,count=retirement_review(other,1,d['connection_id']);self.assertEqual(count,1)
            original=other.db.execute('SELECT * FROM sync_intents').fetchall()
            other.retire_connection(1,d['connection_id'],expected_revision=d['revision'],expected_retirement=binding)
        finally:other.close();release.set()
        await task;self.restart()
        self.assertIsNone(self.current())
        self.assertEqual(self.vault.db.execute('SELECT * FROM sync_intents').fetchall(),original)
        self.assertEqual(len(self.deliveries),1)
        validate_authority(self.vault)
        with self.assertRaisesRegex(RuntimeError,'ownership_conflict'):self.create()

    async def test_failed_retirement_commit_rolls_back_connection_and_tombstones(self):
        await self.partial();d=self.current();binding,_=retirement_review(self.vault,1,d['connection_id'])
        before=self.state_rows();db=self.vault.db;self.vault.db=atomic_fixtures.CommitFailure(db)
        try:
            with self.assertRaises(sqlite3.OperationalError):
                self.vault.retire_connection(1,d['connection_id'],expected_revision=d['revision'],expected_retirement=binding)
        finally:self.vault.db=db
        self.assertEqual(self.state_rows(),before)
        self.restart();self.assertEqual(self.state_rows(),before)

    async def test_retirement_process_exit_preserves_atomic_retained_history(self):
        await self.partial();before=self.state_rows();cid=self.document['connection_id']
        script=r'''
import os,sys
from selfservice.vault import Vault
from selfservice.ledger import retirement_review
v=Vault(sys.argv[1]);d=v.get_connection(1,sys.argv[2]);stage=sys.argv[3]
binding,_=retirement_review(v,1,d['connection_id']);db=v.db
class Crash:
    def __getattr__(self,k):return getattr(db,k)
    def execute(self,sql,*args):
        if stage=='before_delete' and sql.startswith('DELETE FROM connections'):os._exit(78)
        result=db.execute(sql,*args)
        if stage=='after_commit' and sql=='COMMIT':os._exit(79)
        return result
v.db=Crash()
v.retire_connection(1,d['connection_id'],expected_revision=d['revision'],expected_retirement=binding)
'''
        for stage,code in (('before_delete',78),('after_commit',79)):
            result=await asyncio.to_thread(subprocess.run,[sys.executable,'-c',script,self.temp.name,cid,stage],capture_output=True,timeout=15)
            self.assertEqual(result.returncode,code,result.stderr.decode());self.restart()
            if stage=='before_delete':self.assertEqual(self.state_rows(),before)
            else:
                self.assertIsNone(self.current())
                self.assertEqual(self.state_rows()['sync_intents'],before['sync_intents'])
                self.assertEqual(len(pending_intents(self.vault,1,cid)),1)
                validate_authority(self.vault)
