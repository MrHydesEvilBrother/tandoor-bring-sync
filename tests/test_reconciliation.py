"""Read-only decisions, single-attempt writes and exact-state baseline adoption."""
from copy import deepcopy
import json
import tempfile
import time
import unittest
from unittest.mock import patch

from selfservice.reconciliation import approval, expected
from selfservice.sync import item_uuid
from selfservice.vault import Vault
from selfservice.coordination import SynchronizationCoordinator
from test_service import FakeTarget, FakeSource, entry, profile
import test_service as fixtures


class ReconciliationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await fixtures.SyncTests.asyncSetUp(self)
        access = patch('selfservice.sync.reconciliation_source_access', return_value=True)
        self.access = access.start()
        self.patches.append(access)
    asyncTearDown = fixtures.SyncTests.asyncTearDown
    run_sync = fixtures.SyncTests.run_sync
    # Reuse fixture setup, without inheriting the existing suite a second time.
    async def test_existing_equivalent_checked_and_open_items_adopt_without_write(self):
        for checked in (False, True):
            self.profile = profile()
            FakeSource.rows = [entry(checked=checked)]
            ident = item_uuid(self.profile, '1')
            FakeTarget.items = {ident: {'name':'Milk','spec':'2 l','status':'recently' if checked else 'purchase'}}
            FakeTarget.operations = []
            await self.run_sync()
            self.assertIn('1', self.profile['links'])
            self.assertEqual(FakeTarget.operations, [])

    def approve(self):
        row = FakeSource.rows[0]
        t = {'name':row['food']['name'], 'spec':str(row['amount'])+' '+row['unit']['name'], 'checked':row['checked']}
        b = deepcopy(FakeTarget.items[item_uuid(self.profile,'1')])
        self.profile['reconciliation'] = approval(self.profile, {'conflicts':{'1':{'t':t,'b':b}}}, 300)

    async def test_all_initial_differences_require_approval_including_checked_entries(self):
        for row in (entry(amount='5'), entry(checked=True), entry(checked=False)):
            for remote in ({'name':'Old milk','spec':'2 l','status':'purchase'},
                           {'name':'Milk','spec':'wrong unit','status':'recently'}):
                self.profile = profile()
                FakeSource.rows = [row]
                FakeTarget.items = {item_uuid(self.profile,'1'):deepcopy(remote)}
                FakeTarget.operations = []
                await self.run_sync()
                self.assertEqual(self.profile['links'], {})
                self.assertEqual(self.profile['last_error'], 'reconciliation_required')
                self.assertEqual(FakeTarget.operations, [])

    async def test_approved_content_and_status_reconciled_verified_once(self):
        for checked in (False, True):
            self.profile = profile()
            FakeSource.rows = [entry(amount='5', checked=checked)]
            ident=item_uuid(self.profile,'1')
            FakeTarget.items={ident:{'name':'Old milk','spec':'2 l','status':'purchase' if checked else 'recently'},
                              'unmanaged':{'name':'Untouched','spec':'','status':'purchase'}}
            FakeTarget.operations=[]
            self.approve()
            await self.run_sync()
            self.assertEqual(FakeTarget.items[ident], expected(self.profile['links']['1']['t']))
            self.assertEqual(len(FakeTarget.operations),1)
            self.assertIn('unmanaged', FakeTarget.items)
            self.assertNotIn('reconciliation',self.profile)
            await self.run_sync()
            self.assertEqual(len(FakeTarget.operations),1)

    async def test_changes_or_expired_approval_block_writes_after_confirmation(self):
        for change in ('source','destination','expiry','missing'):
            self.profile=profile();FakeSource.rows=[entry(amount='5')]
            ident=item_uuid(self.profile,'1')
            FakeTarget.items={ident:{'name':'Milk','spec':'2 l','status':'purchase'}}
            FakeTarget.operations=[];self.approve()
            if change=='source': FakeSource.rows=[entry(amount='6')]
            if change=='destination': FakeTarget.items[ident]['spec']='3 l'
            if change=='expiry': self.profile['reconciliation']['created_at']-=400;self.profile['reconciliation']['deadline']-=400
            if change=='missing': FakeTarget.items.clear()
            await self.run_sync()
            self.assertEqual(FakeTarget.operations,[])
            self.assertEqual(self.profile['links'],{})
            self.assertEqual(self.profile['last_error'],'reconciliation_required')

    async def test_lost_response_recovers_only_if_remote_result_is_equivalent(self):
        for delivered in (False,True):
            self.profile=profile();FakeSource.rows=[entry(amount='5')]
            ident=item_uuid(self.profile,'1');FakeTarget.items={ident:{'name':'Milk','spec':'2 l','status':'purchase'}}
            FakeTarget.operations=[];self.approve()
            original=FakeTarget.batch_update_list
            async def uncertain(target,*args):
                if delivered: await original(target,*args)
                raise RuntimeError('lost response')
            with patch.object(FakeTarget,'batch_update_list',uncertain):
                await self.run_sync()
            self.assertEqual(self.profile['last_error'],'operation_uncertain')
            # A process restart loads the consumed decision from persisted JSON.
            self.profile=self.sync_vault.get_connection(1,self.profile['connection_id'])
            await self.run_sync()
            if delivered:
                self.assertIn('1',self.profile['links'])
            else:
                self.assertEqual(self.profile['links'],{})
                self.assertEqual(self.profile['last_error'],'operation_uncertain')
            self.assertEqual(len(FakeTarget.operations),int(delivered))

    async def test_missing_completed_history_is_not_a_deletion_or_initial_add(self):
        FakeSource.rows=[entry(checked=True)]
        await self.run_sync()
        self.assertEqual(FakeTarget.operations,[])
        self.assertEqual(self.profile['links'],{})
        self.mocks[3].assert_not_awaited()

    async def test_approval_binding_survives_encrypted_restart_and_rejects_corruption(self):
        self.profile=profile();FakeSource.rows=[entry(amount='5')]
        FakeTarget.items={item_uuid(self.profile,'1'):{'name':'Milk','spec':'2 l','status':'purchase'}}
        self.approve()
        with tempfile.TemporaryDirectory() as directory:
            vault=Vault(directory);vault.put(self.profile)
            cid=vault.connection_refs()[0][1];vault.close()
            vault=Vault(directory)
            document=vault.get_connection(1,cid)
            self.assertEqual(document['reconciliation']['connection_id'],cid)
            for field,value in (('owner',2),('connection_id','wrong'),('items',{})):
                bad=deepcopy(document);bad['reconciliation'][field]=value
                with self.assertRaises(ValueError): vault.save_connection(1,cid,bad)
            coordinator=SynchronizationCoordinator(vault,1,cid)
            await fixtures.sync_profile(document, None, coordinator.save, ownership=coordinator)
            self.assertEqual(vault.get(1)['links']['1']['t']['spec'], '5 l')
            vault.delete_connection(1,cid)
            with self.assertRaises(RuntimeError): vault.save_connection(1,cid,document)
            vault.close()

    async def test_stale_or_deleted_save_consumes_no_remote_write(self):
        for deleted in (False, True):
            self.profile=profile();FakeSource.rows=[entry(amount='5')]
            FakeTarget.items={item_uuid(self.profile,'1'):{'name':'Milk','spec':'2 l','status':'purchase'}}
            FakeTarget.operations=[];self.approve()
            with tempfile.TemporaryDirectory() as directory:
                vault=Vault(directory);vault.put(self.profile)
                uid,cid=vault.connection_refs()[0];document=vault.get_connection(uid,cid)
                if deleted: vault.delete_connection(uid,cid)
                else: vault.save_connection(uid,cid,deepcopy(document))
                with self.assertRaises(RuntimeError):
                    coordinator=SynchronizationCoordinator(vault,uid,cid)
                    await fixtures.sync_profile(document,None,coordinator.save,ownership=coordinator)
                self.assertEqual(FakeTarget.operations,[])
                vault.close()

    async def test_lost_source_list_or_unverifiable_write_pauses_without_retry(self):
        for unavailable in (False,True):
            self.profile=profile();FakeSource.rows=[entry(amount='5')]
            FakeTarget.items={item_uuid(self.profile,'1'):{'name':'Milk','spec':'2 l','status':'purchase'}}
            FakeTarget.operations=[];self.approve()
            self.access.return_value=not unavailable
            with patch.object(FakeTarget,'batch_update_list',return_value=None) as write:
                await self.run_sync()
                self.assertEqual(self.profile['links'],{})
                await self.run_sync()
                self.assertEqual(write.call_count,0 if unavailable else 1)

    async def test_source_changed_during_final_reads_or_after_write_never_adopts_baseline(self):
        from unittest.mock import AsyncMock
        for after_write in (False, True):
            self.profile=profile();FakeSource.rows=[entry(amount='5')]
            FakeTarget.items={item_uuid(self.profile,'1'):{'name':'Milk','spec':'2 l','status':'purchase'}}
            FakeTarget.operations=[];self.approve()
            if after_write:
                original=FakeTarget.batch_update_list
                async def changed(target,*args):
                    await original(target,*args)
                    FakeSource.rows=[entry(amount='6')]
                with patch.object(FakeTarget,'batch_update_list',changed): await self.run_sync()
            else:
                with patch.object(FakeSource,'entries',AsyncMock(side_effect=[[entry(amount='5')],[entry(amount='6')]])):
                    await self.run_sync()
                self.assertEqual(FakeTarget.operations,[])
            self.assertEqual(self.profile['links'],{})
            self.assertEqual(self.profile['last_error'],'operation_uncertain' if after_write else 'reconciliation_required')

    async def test_stale_approval_cannot_rearm_when_reviewed_state_returns(self):
        from selfservice.worker import run_cycle
        for changed in ('destination', 'source', 'missing_destination', 'missing_source', 'destination_equal', 'expired'):
            with self.subTest(changed=changed), tempfile.TemporaryDirectory() as directory:
                self.profile = profile()
                FakeSource.rows = [entry(amount='5')]
                ident = item_uuid(self.profile, '1')
                original_b = {'name': 'Milk', 'spec': '2 l', 'status': 'purchase'}
                FakeTarget.items = {ident: deepcopy(original_b)}
                FakeTarget.operations = []
                self.approve()
                deadline = self.profile['reconciliation']['deadline']
                vault = Vault(directory)
                try:
                    vault.put(self.profile)
                    uid, cid = vault.connection_refs()[0]
                    original_document = vault.get_connection(uid, cid)
                    app = {'vault': vault, 'http': None, 'locks': {}, 'connection_locks': {}}
                    if changed == 'destination': FakeTarget.items[ident]['spec'] = '3 l'
                    if changed == 'source': FakeSource.rows = [entry(amount='6')]
                    if changed == 'missing_destination': FakeTarget.items.clear()
                    if changed == 'missing_source': FakeSource.rows = []
                    if changed == 'destination_equal': FakeTarget.items[ident]['spec'] = '5 l'
                    if changed == 'expired':
                        with patch('selfservice.sync.time.time', return_value=deadline + 1):
                            await run_cycle(app)
                    else:
                        await run_cycle(app)
                    paused = vault.get_connection(uid, cid)
                    self.assertEqual(paused['last_error'], 'reconciliation_required')
                    self.assertTrue(paused['reconciliation'].get('invalidated'))
                    self.assertFalse(paused['reconciliation']['items']['1']['attempted'])
                    self.assertGreater(paused['revision'], original_document['revision'])
                    self.assertEqual(paused['links'], {})
                    self.assertEqual(FakeTarget.operations, [])
                    # Restore the exact approved values while the approval deadline is still live.
                    FakeSource.rows = [entry(amount='5')]
                    FakeTarget.items = {ident: deepcopy(original_b)}
                    self.assertLess(time.time(), deadline)
                    vault.close()
                    vault = Vault(directory)
                    app['vault'] = vault
                    for _ in range(2):
                        await run_cycle(app)
                    restored = vault.get_connection(uid, cid)
                    self.assertTrue(restored['reconciliation']['invalidated'])
                    self.assertEqual(restored['last_error'], 'reconciliation_required')
                    self.assertEqual(restored['links'], {})
                    self.assertEqual(FakeTarget.operations, [])
                finally:
                    vault.close()

    async def test_partial_progress_and_consumed_recovery_do_not_rearm_other_items(self):
        from selfservice.worker import run_cycle
        from selfservice.sync import snapshot_entry
        for changed in ('destination', 'source'):
            with self.subTest(changed=changed), tempfile.TemporaryDirectory() as directory:
                self.profile = profile()
                original_rows = [entry(i, amount='5') for i in (1, 2, 3)]
                FakeSource.rows = deepcopy(original_rows)
                original_b = {'name': 'Milk', 'spec': '2 l', 'status': 'purchase'}
                identifiers = {str(i): item_uuid(self.profile, str(i)) for i in (1, 2, 3)}
                FakeTarget.items = {identifier: deepcopy(original_b) for identifier in identifiers.values()}
                FakeTarget.operations = []
                self.profile['reconciliation'] = approval(self.profile, {'conflicts': {
                    str(row['id']): {'t': snapshot_entry(row), 'b': deepcopy(original_b)} for row in original_rows}}, 300)
                original_write = FakeTarget.batch_update_list
                async def change_after_first_write(target, destination, item, operation):
                    await original_write(target, destination, item, operation)
                    if item['uuid'] == identifiers['1']:
                        if changed == 'destination': FakeTarget.items[identifiers['2']]['spec'] = '3 l'
                        else: FakeSource.rows[1]['amount'] = '6'
                vault = Vault(directory)
                try:
                    vault.put(self.profile)
                    uid, cid = vault.connection_refs()[0]
                    app = {'vault': vault, 'http': None, 'locks': {}, 'connection_locks': {}}
                    with patch.object(FakeTarget, 'batch_update_list', change_after_first_write):
                        await run_cycle(app)
                    paused = vault.get_connection(uid, cid)
                    self.assertEqual(set(paused['links']), {'1'})
                    self.assertTrue(paused['reconciliation']['items']['2']['attempted'])
                    self.assertFalse(paused['reconciliation']['items']['3']['attempted'])
                    self.assertTrue(paused['reconciliation'].get('invalidated'))
                    self.assertEqual(len(FakeTarget.operations), 1)
                    FakeSource.rows = deepcopy(original_rows)
                    FakeTarget.items[identifiers['2']] = deepcopy(original_b)
                    vault.close()
                    vault = Vault(directory)
                    app['vault'] = vault
                    await run_cycle(app)
                    self.assertEqual(set(vault.get_connection(uid, cid)['links']), {'1'})
                    # The durably consumed second decision may recover on equality only.
                    FakeTarget.items[identifiers['2']]['spec'] = '5 l'
                    await run_cycle(app)
                    recovered = vault.get_connection(uid, cid)
                    self.assertEqual(set(recovered['links']), {'1', '2'})
                    self.assertEqual(set(recovered['reconciliation']['items']), {'3'})
                    self.assertTrue(recovered['reconciliation']['invalidated'])
                    self.assertEqual(recovered['last_error'], 'reconciliation_required')
                    vault.close()
                    vault = Vault(directory)
                    app['vault'] = vault
                    await run_cycle(app)
                    self.assertEqual(set(vault.get_connection(uid, cid)['links']), {'1', '2'})
                    self.assertEqual(len(FakeTarget.operations), 1)
                    self.assertEqual(FakeTarget.items[identifiers['3']], original_b)
                finally:
                    vault.close()

    async def test_uncertain_delivery_recovers_after_terminal_pause_by_equality_only(self):
        from selfservice.worker import run_cycle
        for delivered in (False, True):
            with self.subTest(delivered=delivered), tempfile.TemporaryDirectory() as directory:
                self.profile = profile()
                FakeSource.rows = [entry(amount='5')]
                ident = item_uuid(self.profile, '1')
                FakeTarget.items = {ident: {'name': 'Milk', 'spec': '2 l', 'status': 'purchase'}}
                FakeTarget.operations = []
                self.approve()
                original_write = FakeTarget.batch_update_list
                attempts = []
                async def uncertain(target, *args):
                    attempts.append(True)
                    if delivered:
                        await original_write(target, *args)
                    raise RuntimeError('Lost reconciliation response')
                vault = Vault(directory)
                try:
                    vault.put(self.profile)
                    uid, cid = vault.connection_refs()[0]
                    app = {'vault': vault, 'http': None, 'locks': {}, 'connection_locks': {}}
                    with patch.object(FakeTarget, 'batch_update_list', uncertain):
                        await run_cycle(app)
                        self.assertTrue(vault.get_connection(uid, cid)['reconciliation']['items']['1']['attempted'])
                        FakeTarget.items[ident]['spec'] = '3 l'
                        await run_cycle(app)
                        # Item quarantine preserves its original consumed approval;
                        # it does not invalidate independent approvals globally.
                        saved = vault.get_connection(uid, cid)
                        self.assertEqual(saved['last_error'], 'operation_uncertain')
                        self.assertTrue(saved['reconciliation']['items']['1']['attempted'])
                        vault.close()
                        vault = Vault(directory)
                        app['vault'] = vault
                        FakeTarget.items[ident]['spec'] = '5 l'
                        await run_cycle(app)
                        recovered = vault.get_connection(uid, cid)
                        self.assertEqual(recovered['links']['1']['b'], expected(recovered['links']['1']['t']))
                        self.assertNotIn('reconciliation', recovered)
                        self.assertEqual(attempts, [True])
                        self.assertEqual(len(FakeTarget.operations), int(delivered))
                finally:
                    vault.close()

    async def test_invalidated_unattempted_decision_cannot_adopt_later_equality(self):
        self.profile = profile()
        FakeSource.rows = [entry(amount='5')]
        ident = item_uuid(self.profile, '1')
        FakeTarget.items = {ident: {'name': 'Milk', 'spec': '2 l', 'status': 'purchase'}}
        self.approve()
        FakeTarget.items[ident]['spec'] = '3 l'
        await self.run_sync()
        self.profile = self.sync_vault.get_connection(1,self.profile['connection_id'])
        FakeTarget.items[ident]['spec'] = '5 l'
        await self.run_sync()
        self.assertEqual(self.profile['links'], {})
        self.assertEqual(self.profile['last_error'], 'reconciliation_required')
        self.assertEqual(FakeTarget.operations, [])

    async def test_terminal_marker_is_validated_and_stale_revisions_cannot_clear_it(self):
        from selfservice.connections import ConnectionConflict
        self.profile = profile()
        FakeSource.rows = [entry(amount='5')]
        FakeTarget.items = {item_uuid(self.profile, '1'): {'name': 'Milk', 'spec': '2 l', 'status': 'purchase'}}
        self.approve()
        with tempfile.TemporaryDirectory() as directory:
            vault = Vault(directory)
            try:
                vault.put(self.profile)
                uid, cid = vault.connection_refs()[0]
                original = vault.get_connection(uid, cid)
                invalid = deepcopy(original)
                invalid['reconciliation']['invalidated'] = True
                vault.save_connection(uid, cid, invalid)
                with self.assertRaises(ConnectionConflict):
                    vault.save_connection(uid, cid, original)
                for value in (False, 0, 1, 'true', None):
                    bad = deepcopy(invalid)
                    bad['reconciliation']['invalidated'] = value
                    with self.assertRaises(ValueError):
                        vault.save_connection(uid, cid, bad)
                vault.close()
                vault = Vault(directory)
                stored = vault.get_connection(uid, cid)
                self.assertTrue(stored['reconciliation']['invalidated'])
                self.assertEqual(stored['revision'], invalid['revision'])
            finally:
                vault.close()

    async def test_existing_unmarked_pause_is_persisted_before_upstream_failure(self):
        from selfservice.worker import run_cycle
        self.profile = profile()
        FakeSource.rows = [entry(amount='5')]
        FakeTarget.items = {item_uuid(self.profile, '1'): {'name': 'Milk', 'spec': '2 l', 'status': 'purchase'}}
        self.approve()
        # Model the document produced by the previous worker when it detected staleness.
        self.profile['last_error'] = 'reconciliation_required'
        with tempfile.TemporaryDirectory() as directory:
            vault = Vault(directory)
            try:
                vault.put(self.profile)
                uid, cid = vault.connection_refs()[0]
                app = {'vault': vault, 'http': None, 'locks': {}, 'connection_locks': {}}
                with patch.object(FakeSource, 'current_user_id', side_effect=RuntimeError('upstream unavailable')):
                    await run_cycle(app)
                stored = vault.get_connection(uid, cid)
                self.assertTrue(stored['reconciliation']['invalidated'])
                self.assertEqual(stored['last_error'], 'sync_failed')
                vault.close()
                vault = Vault(directory)
                app['vault'] = vault
                await run_cycle(app)
                self.assertEqual(vault.get_connection(uid, cid)['last_error'], 'reconciliation_required')
                self.assertEqual(vault.get_connection(uid, cid)['links'], {})
                self.assertEqual(FakeTarget.operations, [])
            finally:
                vault.close()
