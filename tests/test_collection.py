"""Owner-bound B2 reads and unchanged activation/mutation safety boundaries."""
import asyncio
from copy import deepcopy
import re
import unittest
from unittest.mock import AsyncMock, patch
import uuid

from selfservice.connections import ConnectionConflict
from selfservice.lifecycle import owner_connections, owner_connection, single_connection, owner_read_lock
from selfservice.setup import editing_connection, FlowError
from selfservice.worker import run_cycle
from selfservice.mapping_review import local_fingerprint
from selfservice.i18n import translate
from selfservice.pages import PAUSE_MESSAGES
import selfservice.__main__ as ui
import test_wizard as wizard_fixtures
from test_connections import state


class CollectionTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = wizard_fixtures.WizardTests.asyncSetUp
    asyncTearDown = wizard_fixtures.WizardTests.asyncTearDown
    idle_worker = wizard_fixtures.WizardTests.idle_worker
    snapshot = wizard_fixtures.WizardTests.snapshot
    headers = wizard_fixtures.WizardTests.headers
    get = wizard_fixtures.WizardTests.get

    def create(self, index=1, *, uid=1, expanded=True, **updates):
        document = state(uid, schema=2, mode='own', tandoor_url=ui.BASE if index==1 else 'https://other-'+str(index)+'.example.invalid',
                         bring_list_uuid='destination-'+str(index), bring_list_name='Destination '+str(index),
                         tandoor_list_name='Source '+str(index), warnings=[], last_error='',
                         links={str(index): {'t':{'name':'Article '+str(index),'spec':'','checked':False},
                                             'b':{'name':'Article '+str(index),'spec':'','status':'purchase'},'missing':2,'missing_since':123}})
        if expanded:
            document.update(source_selection={'list_ids':[7,8],'include_unassigned':True},source_selection_active=True,
                            source_names={'7':'Weekly '+str(index),'8':'Weekend '+str(index)},source_config_revision=1)
        document.update(updates)
        return self.vault.create_connection(uid,document)

    async def fetch(self,path='/',*,cookie='user-one',language='en',expected=200):
        response=await self.client.get(path,headers={**self.headers(cookie),'Accept-Language':language})
        body=await response.text()
        self.assertEqual(response.status,expected,body[:600])
        return body

    async def post(self,path,*,cookie='user-one',values=None,expected=409,headers=None):
        response=await self.client.post(path,headers=headers or self.headers(cookie),
            data={'csrf':ui.csrf_token(self.vault,cookie),'confirm':'yes','uncertainty':'yes',**(values or {})},allow_redirects=False)
        body=await response.text();self.assertEqual(response.status,expected,body[:500]);return body

    def detail(self,record):
        return '/connections/'+record['connection_id']

    def assert_no_shopping_reads_or_writes(self):
        self.source.entries.assert_not_awaited()
        self.target.lists.assert_not_awaited()
        self.target.api.get_list.assert_not_awaited()
        self.target.api.batch_update_list.assert_not_awaited()

    async def test_owner_collection_handles_zero_one_multiple_and_separate_owners(self):
        self.assertEqual(owner_connections(self.vault,1),[])
        first=self.create();second=self.create(2);other=self.create(3,uid=2)
        self.assertEqual([row['connection_id'] for row in owner_connections(self.vault,1)],sorted([first['connection_id'],second['connection_id']]))
        self.assertEqual(owner_connection(self.vault,1,first['connection_id']),first)
        self.assertIsNone(owner_connection(self.vault,2,first['connection_id']))
        self.assertEqual(owner_connections(self.vault,2),[other])
        with self.assertRaises(ConnectionConflict):single_connection(self.vault,1)
        for uid in (0,-1,True,'1'):
            with self.assertRaises(ValueError):owner_connections(self.vault,uid)
        for cid in ('bad','1','../secret','',first['connection_id'].upper()):
            if cid==first['connection_id']:continue
            with self.assertRaises(ValueError):owner_connection(self.vault,1,cid)

    async def test_no_connection_keeps_existing_first_setup_without_collection(self):
        body=await self.fetch()
        self.assertIn('Set up connection',body)
        self.assertNotIn('connection-card',body)
        await self.post('/setup/start',expected=303)
        self.assertIn('Personal Tandoor API token',await self.fetch())
        self.assertEqual(owner_connections(self.vault,1),[])
        self.assert_no_shopping_reads_or_writes()

    async def test_single_dashboard_keeps_existing_controls_and_archives(self):
        record=self.create()
        record['links']['1']['review_reason']='bring_missing'
        self.vault.save_connection(1,record['connection_id'],record)
        body=await self.fetch()
        for endpoint in ('/setup/edit','/profile/mapping/start','/profile/disconnect/start'):
            self.assertIn(endpoint,body)
        self.assertIn('Add another connection',body)
        self.assertIn('/connections/'+record['connection_id'],body)
        self.assertNotIn('connection-card',body)
        self.assert_no_shopping_reads_or_writes()

    async def test_multiple_records_render_independent_paused_bilingual_cards(self):
        first=self.create(last_success=1000)
        second=self.create(2,mode='shared',last_success=2000,last_error='sync_failed')
        other=self.create(3,uid=2)
        for language,heading,paused in [('en','My connections','Synchronization paused'),('de','Meine Verbindungen','Abgleich pausiert')]:
            body=await self.fetch(language=language)
            self.assertIn(heading,body);self.assertEqual(body.count('class="card connection-card"'),2)
            self.assertEqual(body.count(paused),2)
            for name in ('Destination 1','Destination 2','Weekly 1','Weekend 2'):
                self.assertIn(name,body)
            self.assertIn(translate(language,'connections_multiple_paused'),body)
            self.assertIn(translate(language,'connection_previous_failure'),body)
            self.assertNotIn('Destination 3',body)
            self.assertNotIn(translate(language,'state_success'),body)
            self.assertIn('1970-01-01 00:16 UTC',body);self.assertIn('1970-01-01 00:33 UTC',body)
            self.assertIn(translate(language,'own_sources'),body);self.assertIn(translate(language,'shared_sources'),body)
            for forbidden in ('/setup/edit','/disconnect/','/mapping/start','name="password"','name="token"'):
                self.assertNotIn(forbidden,body)
        self.assert_no_shopping_reads_or_writes()

    async def test_listing_and_details_never_decrypt_another_owner_or_scan_global_catalog(self):
        first=self.create();self.create(2);self.create(3,uid=2)
        with patch.object(self.vault,'_decrypt',wraps=self.vault._decrypt) as decrypt, \
             patch.object(self.vault,'connection_refs',side_effect=AssertionError('No global UI scan')), \
             patch.object(self.vault,'worker_documents',side_effect=AssertionError('No worker UI scan')):
            await self.fetch();await self.fetch(self.detail(first))
            self.assertTrue(decrypt.call_count)
            self.assertTrue(all(call.args[1]==1 for call in decrypt.call_args_list))
        self.assert_no_shopping_reads_or_writes()

    async def test_details_are_owner_bound_and_offer_only_the_selected_connections_controls(self):
        first=self.create();self.create(2)
        body=await self.fetch(self.detail(first))
        self.assertIn('Connection details',body);self.assertIn('Destination 1',body)
        self.assertNotIn('Destination 2',body)
        self.assertIn('/connections/'+first['connection_id']+'/setup/edit',body)
        self.assertIn('/connections/'+first['connection_id']+'/profile/disconnect/start',body)
        for mutation in ('/mapping/','/disconnect','/profile/names'):
            self.assertNotIn('action="/bring-sync'+mutation,body)
        for user in ('user-two','expired'):
            await self.fetch(self.detail(first),cookie=user,expected=404 if user=='user-two' else 401)
        self.assert_no_shopping_reads_or_writes()

    async def test_unknown_malformed_and_foreign_identifiers_have_same_safe_404(self):
        first=self.create();foreign=self.create(2,uid=2)
        bodies=[]
        for cid in ('malformed','123',str(uuid.uuid4()),foreign['connection_id'],first['connection_id'].upper()):
            if cid==first['connection_id']:continue
            bodies.append(await self.fetch('/connections/'+cid,expected=404))
        self.assertTrue(all(body==bodies[0] for body in bodies))
        self.assertTrue(all('Destination' not in body for body in bodies))
        self.assert_no_shopping_reads_or_writes()

    async def test_form_and_query_owner_or_connection_ids_never_authorize_access(self):
        first=self.create();foreign=self.create(2,uid=2)
        body=await self.fetch(self.detail(first)+'?user_id=2&connection_id='+foreign['connection_id'])
        self.assertIn('Destination 1',body);self.assertNotIn('Destination 2',body)
        await self.fetch(self.detail(foreign)+'?user_id=1',expected=404)
        await self.post(self.detail(first),values={'user_id':'2'},expected=405)
        self.assert_no_shopping_reads_or_writes()

    async def test_missing_labels_are_safe_and_internal_ids_are_not_display_names(self):
        record=self.create(source_names={},tandoor_list_name='',bring_list_name='')
        body=await self.fetch(self.detail(record))
        self.assertIn('Saved Tandoor source',body);self.assertIn('Saved Bring! destination',body)
        self.assertNotIn(record['bring_list_uuid'],body)
        self.assertNotIn(record['connection_id'],re.sub(r'<[^>]+>', '', body))
        self.assert_no_shopping_reads_or_writes()

    async def test_credentials_and_arbitrary_status_text_never_render(self):
        first=self.create(last_error='private status exception: token=secret')
        second=self.create(2,bring_list_name='<script>Destination</script>')
        for path in ('/',self.detail(first),self.detail(second)):
            body=await self.fetch(path)
            for value in ('private-tandoor-token','private-bring-password','a@example.invalid','private status exception: token=secret'):
                self.assertNotIn(value,body)
            self.assertNotIn('<script>Destination</script>',body)
        self.assertIn('&lt;script&gt;Destination&lt;/script&gt;',await self.fetch())
        self.assert_no_shopping_reads_or_writes()

    async def test_known_and_unknown_pause_reasons_have_localized_safe_explanations(self):
        record=self.create()
        for reason,message in {**PAUSE_MESSAGES,'phase_a_multiple':'connection_pause_revalidation','untrusted private error':'connection_unknown_pause'}.items():
            current=owner_connection(self.vault,1,record['connection_id']);current['pause_reason']=reason
            self.vault.save_connection(1,current['connection_id'],current)
            for language in ('en','de'):
                body=await self.fetch(self.detail(record),language=language)
                self.assertIn(translate(language,message),body)
                self.assertNotIn('untrusted private error',body)
                self.assertNotIn(translate(language,'internal_error'),body)
        self.assert_no_shopping_reads_or_writes()

    async def test_second_setup_start_keeps_first_running_and_stale_forms_cannot_collect_credentials(self):
        first=self.create();before=deepcopy(first)
        await self.post('/setup/start',expected=303)
        for action in ('tandoor','bring','scope','activate'):
            await self.post('/setup/'+action,values={'token':'unusable-token','email':'extra@example.invalid','password':'unusable-password'})
        self.assertEqual(owner_connections(self.vault,1),[before])
        draft=self.client.server.app['setup'].get(1,ui.csrf_token(self.vault,'user-one'))
        self.assertIsNotNone(draft)
        for key in ('token','email','password'):self.assertNotIn(key,draft)
        async def bookkeeping(document,session,save,**kwargs):save(document)
        with patch('selfservice.worker.sync_profile',AsyncMock(side_effect=bookkeeping)) as sync:
            await run_cycle(self.client.server.app);sync.assert_awaited_once()
        self.assertNotIn('pause_reason',owner_connections(self.vault,1)[0])
        self.assert_no_shopping_reads_or_writes()

    async def test_unbound_management_mutations_cannot_select_a_record_through_form_fields(self):
        self.create();self.create(2)
        before=owner_connections(self.vault,1)
        for path in ('/setup/edit','/setup/tandoor','/setup/bring','/setup/lists','/setup/activate',
                     '/profile/names','/disconnect','/profile/disconnect/start','/profile/disconnect/confirm',
                     '/profile/mapping/start','/profile/mapping/confirm'):
            await self.post(path,values={'connection_id':before[1]['connection_id'],'user_id':'2'})
        self.assertEqual(owner_connections(self.vault,1),before)
        self.assert_no_shopping_reads_or_writes()

    async def test_origin_csrf_and_session_checks_precede_collection_mutation_gates(self):
        self.create();self.create(2)
        for path in ('/setup/start','/disconnect','/profile/mapping/start','/profile/disconnect/start'):
            await self.post(path,values={'csrf':'invalid'},expected=403)
            await self.post(path,headers={**self.headers(),'Origin':'https://attacker.invalid'},expected=403)
            await self.post(path,cookie='expired',expected=401)
        self.assertEqual(len(owner_connections(self.vault,1)),2)
        self.assert_no_shopping_reads_or_writes()

    async def test_multiple_records_stay_paused_in_sequential_worker(self):
        self.create()
        with patch.object(self.vault, 'check_candidate'):
            # Legacy rows predate reviewed multi-connection activation.
            self.create(2, tandoor_url=ui.BASE,
                        source_selection={'list_ids': [99], 'include_unassigned': False}, source_names={'99': 'Second list'})
        before=owner_connections(self.vault,1)
        with patch('selfservice.worker.sync_profile',AsyncMock()) as sync:
            await run_cycle(self.client.server.app);sync.assert_not_awaited()
        after=owner_connections(self.vault,1)
        for original,current in zip(before,after):
            self.assertEqual(current['pause_reason'],'phase_a_multiple')
            self.assertEqual(current['links'],original['links'])
            self.assertEqual(current['bring_list_uuid'],original['bring_list_uuid'])
        self.assert_no_shopping_reads_or_writes()

    async def test_existing_overlap_and_global_destination_guards_remain_enforced(self):
        first=self.create()
        for updates in ({'tandoor_url':ui.BASE},{'bring_list_uuid':first['bring_list_uuid']}):
            with self.assertRaises(ConnectionConflict):self.create(2,**updates)
        self.assertEqual(owner_connections(self.vault,1),[first])
        self.assert_no_shopping_reads_or_writes()

    async def test_edit_target_is_owner_bound_and_gate_protected(self):
        first=self.create();foreign=self.create(2,uid=2)
        self.assertEqual(editing_connection(self.vault,1,first['connection_id'],ui.BASE),first)
        for cid in (str(uuid.uuid4()),foreign['connection_id']):
            with self.assertRaises(FlowError):editing_connection(self.vault,1,cid,ui.BASE)
        self.create(3)
        self.assertEqual(editing_connection(self.vault,1,first['connection_id'],ui.BASE),first)
        self.assert_no_shopping_reads_or_writes()

    async def test_deleted_and_replaced_ids_never_select_the_replacement(self):
        first=self.create();self.vault.delete_connection(1,first['connection_id'])
        replacement=self.create(links={})
        self.assertNotEqual(first['connection_id'],replacement['connection_id'])
        await self.fetch(self.detail(first),expected=404)
        body=await self.fetch(self.detail(replacement));self.assertIn('Destination 1',body)
        self.assertIsNone(owner_connection(self.vault,1,first['connection_id']))
        self.assert_no_shopping_reads_or_writes()

    async def test_details_reload_after_wait_and_reject_deleted_or_replaced_connection(self):
        first=self.create();app=self.client.server.app
        lock=app['locks'].setdefault(1,asyncio.Lock())
        await lock.acquire()
        request=asyncio.create_task(self.fetch(self.detail(first),expected=404))
        await asyncio.sleep(0.02);self.assertFalse(request.done())
        self.vault.delete_connection(1,first['connection_id']);self.create(links={})
        lock.release();await asyncio.wait_for(request,2)
        self.assert_no_shopping_reads_or_writes()

    async def test_session_is_revalidated_after_a_read_lock_wait(self):
        first=self.create();lock=self.client.server.app['locks'].setdefault(1,asyncio.Lock())
        await lock.acquire()
        with patch.object(ui,'identity',AsyncMock(side_effect=[(1,'user-one'),(2,'user-two')])):
            request=asyncio.create_task(self.fetch(self.detail(first),expected=401))
            await asyncio.sleep(0.02);self.assertFalse(request.done())
            lock.release();await asyncio.wait_for(request,2)
        self.assert_no_shopping_reads_or_writes()

    async def test_collection_refreshes_cardinality_after_a_concurrent_removal(self):
        first=self.create();second=self.create(2);lock=self.client.server.app['locks'].setdefault(1,asyncio.Lock())
        await lock.acquire()
        request=asyncio.create_task(self.fetch())
        await asyncio.sleep(0.02);self.assertFalse(request.done())
        self.vault.delete_connection(1,second['connection_id']);lock.release()
        body=await asyncio.wait_for(request,2)
        self.assertIn('/setup/edit',body);self.assertNotIn('Destination 2',body)
        self.assert_no_shopping_reads_or_writes()

    async def test_concurrent_disconnect_and_read_do_not_deadlock_or_resurrect(self):
        first=self.create(expanded=False)
        await self.fetch()
        draft=self.client.server.app['disconnect'].get(1,ui.csrf_token(self.vault,'user-one'))
        results=await asyncio.wait_for(asyncio.gather(
            self.client.get(self.detail(first),headers=self.headers()),
            self.client.post('/disconnect',headers=self.headers(),data={'csrf':ui.csrf_token(self.vault,'user-one'),'confirm':'yes','revision':draft['revision']},allow_redirects=False)),3)
        self.assertIn(results[0].status,(200,404));self.assertEqual(results[1].status,303)
        for response in results:await response.read()
        self.assertEqual(owner_connections(self.vault,1),[])
        self.assert_no_shopping_reads_or_writes()

    async def test_legacy_disconnect_refuses_replacement_after_connection_lock_wait(self):
        first=self.create(expanded=False)
        await self.fetch()
        draft=self.client.server.app['disconnect'].get(1,ui.csrf_token(self.vault,'user-one'))
        lock=self.client.server.app['connection_locks'].setdefault(first['connection_id'],asyncio.Lock())
        await lock.acquire()
        request=asyncio.create_task(self.post('/disconnect',values={'revision':draft['revision']}))
        await asyncio.sleep(0.02);self.assertFalse(request.done())
        self.vault.delete_connection(1,first['connection_id']);replacement=self.create(expanded=False,links={})
        lock.release();await asyncio.wait_for(request,2)
        self.assertEqual(owner_connections(self.vault,1),[replacement])
        self.assert_no_shopping_reads_or_writes()

    async def test_archival_and_reconciliation_state_is_never_modified_by_reads(self):
        first=self.create();current=owner_connection(self.vault,1,first['connection_id'])
        current['links']['1']['review_reason']='bring_missing';self.vault.save_connection(1,current['connection_id'],current)
        evidence={'eligible':True,'source_state':'unobserved','b':None}
        self.vault.resolve_mapping(1,current['connection_id'],current['revision'],'1',local_fingerprint(current),evidence)
        from selfservice.reconciliation import approval
        current=owner_connection(self.vault,1,current['connection_id'])
        current['reconciliation']=approval(current,{'conflicts':{'99':{'t':{'name':'Pending','spec':'','checked':False},
            'b':{'name':'Old','spec':'','status':'purchase'}}}},300)
        self.vault.save_connection(1,current['connection_id'],current)
        self.create(2)
        before=owner_connections(self.vault,1)
        for language in ('en','de'):
            await self.fetch(language=language);body=await self.fetch(self.detail(first),language=language)
            self.assertIn(translate(language,'mapping_archived_heading')+' (1)',body)
            self.assertIn(translate(language,'connection_reconciliation'),body)
            self.assertNotIn('/mapping/confirm',body)
        self.assertEqual(owner_connections(self.vault,1),before)
        self.assert_no_shopping_reads_or_writes()

    async def test_review_confirmation_cannot_cross_a_new_collection_boundary(self):
        import test_mapping_review as mapping_fixtures
        await mapping_fixtures.MappingReviewTests.setup_mapping(self)
        await self.fetch()
        store=self.client.server.app['mapping_review'];binding=ui.csrf_token(self.vault,'user-one')
        choices=store.get(1,binding);token=next(token for token,key in choices['items'].items() if key=='1')
        await self.post('/profile/mapping/start',values={'revision':choices['revision'],'item':token},expected=303)
        draft=store.get(1,binding)
        second=self.create(2)
        before=owner_connections(self.vault,1)
        await self.post('/profile/mapping/confirm',values={'revision':draft['revision'],'connection_id':second['connection_id']})
        self.assertEqual(owner_connections(self.vault,1),before)
        self.target.api.batch_update_list.assert_not_awaited();self.remote_write.assert_not_awaited()

    async def test_source_edit_draft_cannot_target_another_connection_after_collection_changes(self):
        first=self.create();self.targets.append({'uuid':first['bring_list_uuid'],'name':'Destination 1'})
        await self.post('/setup/edit',expected=303)
        binding=ui.csrf_token(self.vault,'user-one');draft=self.client.server.app['setup'].get(1,binding)
        self.assertEqual(draft['editing'],first['connection_id'])
        second=self.create(2);before=owner_connections(self.vault,1)
        await self.post('/setup/lists',values={'revision':draft['revision'],'list_id':'7',
                      'bring_uuid':second['bring_list_uuid'],'connection_id':second['connection_id']},expected=400)
        self.assertEqual(owner_connections(self.vault,1),before)
        self.target.api.batch_update_list.assert_not_awaited()

    async def test_collection_read_revalidates_session_and_preserves_all_records_after_wait(self):
        self.create();self.create(2);before=owner_connections(self.vault,1)
        lock=self.client.server.app['locks'].setdefault(1,asyncio.Lock());await lock.acquire()
        with patch.object(ui,'identity',AsyncMock(side_effect=[(1,'user-one'),(2,'user-two')])):
            request=asyncio.create_task(self.fetch(expected=401))
            await asyncio.sleep(0.02);self.assertFalse(request.done());lock.release()
            await asyncio.wait_for(request,2)
        self.assertEqual(owner_connections(self.vault,1),before)
        self.assert_no_shopping_reads_or_writes()

    async def test_management_detail_preserves_setup_draft_and_binds_mapping_choices_to_selected_owner(self):
        first=self.create();binding=ui.csrf_token(self.vault,'user-one')
        stores=[self.client.server.app[key] for key in ('setup','mapping_review','disconnect')]
        for store in stores:store.start(1,binding)
        before=[deepcopy(store.records) for store in stores]
        original=deepcopy(owner_connections(self.vault,1))
        await self.fetch(self.detail(first))
        self.assertEqual(stores[0].records,before[0])
        self.assertEqual(stores[1].get(1,binding)['connection_id'],first['connection_id'])
        self.assertEqual(owner_connections(self.vault,1),original)
        after=[deepcopy(store.records) for store in stores]
        self.create(2)
        await self.fetch()
        self.assertEqual([store.records for store in stores],after)
        self.assert_no_shopping_reads_or_writes()

    async def test_legacy_confirmation_is_bound_to_displayed_id_before_any_lock_wait(self):
        first=self.create(expanded=False);await self.fetch()
        store=self.client.server.app['disconnect'];binding=ui.csrf_token(self.vault,'user-one');draft=store.get(1,binding)
        self.vault.delete_connection(1,first['connection_id']);replacement=self.create(expanded=False,links={})
        await self.post('/disconnect',values={'revision':draft['revision']})
        self.assertEqual(owner_connections(self.vault,1),[replacement])
        self.assert_no_shopping_reads_or_writes()

    async def test_legacy_confirmation_expires_and_cannot_replay_against_a_new_record(self):
        first=self.create(expanded=False);await self.fetch()
        store=self.client.server.app['disconnect'];binding=ui.csrf_token(self.vault,'user-one');draft=store.get(1,binding)
        import time
        deadline,session,ciphertext=store.records[1];store.records[1]=(time.monotonic()-1,session,ciphertext)
        await self.post('/disconnect',values={'revision':draft['revision']})
        self.assertEqual(owner_connections(self.vault,1),[first])
        await self.fetch();draft=store.get(1,binding)
        await self.post('/disconnect',values={'revision':draft['revision']},expected=303)
        replacement=self.create(expanded=False,links={})
        await self.post('/disconnect',values={'revision':draft['revision']})
        self.assertEqual(owner_connections(self.vault,1),[replacement])
        self.assert_no_shopping_reads_or_writes()

    async def test_legacy_confirmation_binds_owner_session_and_revalidates_evidence(self):
        first=self.create(expanded=False);await self.fetch()
        store=self.client.server.app['disconnect'];binding=ui.csrf_token(self.vault,'user-one');draft=store.get(1,binding)
        await self.post('/disconnect',cookie='user-two',values={'revision':draft['revision']})
        await self.post('/disconnect',cookie='user-one-other-session',values={'revision':draft['revision']})
        current=owner_connection(self.vault,1,first['connection_id']);current['links']['1']['missing']+=1
        self.vault.save_connection(1,current['connection_id'],current)
        await self.post('/disconnect',values={'revision':draft['revision']})
        self.assertEqual(owner_connections(self.vault,1),[current])
        self.assert_no_shopping_reads_or_writes()
