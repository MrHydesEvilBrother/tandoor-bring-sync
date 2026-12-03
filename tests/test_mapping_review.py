"""Synthetic per-item reviews, identity quarantine and security regressions."""
import asyncio
from copy import deepcopy
from dataclasses import replace
import re
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, patch

from aiohttp import web
from bring_api.types import BringItemOperation
from bridge.config import BridgeError
from selfservice.connections import ConnectionConflict, validate_document
from selfservice.identity import source_item_uuid
from selfservice.mapping_review import evidence, local_fingerprint
from selfservice.ledger import _intent
from selfservice.sources import SourceSelection
from selfservice.sync import config_for, sync_profile
from selfservice.coordination import SynchronizationCoordinator
from selfservice.vault import Vault
from selfservice.worker import run_cycle
import selfservice.__main__ as ui
import selfservice.mapping_review as review
import test_wizard as wizard_fixtures
from test_sources import row
from test_service import profile


class MappingReviewTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = wizard_fixtures.WizardTests.asyncSetUp
    asyncTearDown = wizard_fixtures.WizardTests.asyncTearDown
    idle_worker = wizard_fixtures.WizardTests.idle_worker
    snapshot = wizard_fixtures.WizardTests.snapshot
    headers = wizard_fixtures.WizardTests.headers
    get = wizard_fixtures.WizardTests.get

    async def setup_mapping(self, *, absent=False):
        p = profile()
        p.update(schema=2, tandoor_url=ui.BASE, mode='own', source_selection=SourceSelection((7, 8), True).document(),
                 source_selection_active=True, source_config_revision=1, source_names={'7':'Weekly groceries','8':'Shared list'},
                 bring_list_name='Shopping', last_error='sync_warning')
        p['links'] = {str(key): {'t': {'name':'Milk' if key < 3 else '<script>secret</script>', 'spec':'2 l', 'checked':False},
                               'b': {'name':'Milk','spec':'2 l','status':'purchase'},
                               'missing':3, 'missing_since':123, 'review_reason':'bring_missing'} for key in (1,2,3)}
        self.document = self.vault.create_connection(1, p)
        self.targets.append({'uuid':p['bring_list_uuid'],'name':'Shopping'})
        self.rows = [] if absent else [row(1,[7,8]), row(2,[7]), row(3,[])]
        self.detail = AsyncMock(return_value=None)
        self.remote_write = AsyncMock()
        self.patches += [patch.object(review, 'TandoorClient', return_value=self.source),
                         patch.object(review, 'BringClient', return_value=self.target),
                         patch.object(review, 'tandoor_detail', self.detail),
                         patch('selfservice.sync.tandoor_write', self.remote_write)]
        for p in self.patches[-4:]: p.start()

    def current(self):
        return self.vault.list_connections(1)[0]

    def draft(self, cookie='user-one'):
        return self.client.server.app['mapping_review'].get(1, ui.csrf_token(self.vault,cookie))

    async def send(self, action, values, *, expected=303, cookie='user-one', headers=None):
        values = {'csrf':ui.csrf_token(self.vault,cookie), **values}
        response = await self.client.post('/profile/mapping/'+action, data=values,
                                          headers=headers if headers is not None else self.headers(cookie), allow_redirects=False)
        body = await response.text()
        self.assertEqual(response.status, expected, body[:500])
        return body

    async def start(self, key='1', expected=303):
        await self.get()
        draft = self.draft()
        token = next(token for token, entry in draft['items'].items() if entry==key)
        await self.send('start', {'revision':draft['revision'], 'item':token}, expected=expected)
        return self.draft()

    async def confirm(self, draft, expected=303, **extra):
        return await self.send('confirm', {'revision':draft['revision'], 'confirm':'yes','uncertainty':'yes', **extra}, expected=expected)

    def assert_no_writes(self):
        self.target.api.batch_update_list.assert_not_awaited()
        self.remote_write.assert_not_awaited()

    async def setup_reactivation(self):
        await self.setup_mapping()
        draft = await self.start()
        await self.confirm(draft)
        self.target.validate_list = AsyncMock()
        self.target.reactivation_name = lambda name: (name, name)
        self.patches += [
            patch('selfservice.sync.config_for', side_effect=lambda document: replace(config_for(document), allow_http=True)),
            patch('selfservice.sync.TandoorClient', return_value=self.source),
            patch('selfservice.sync.BringClient', return_value=self.target),
            patch('selfservice.sync.reconciliation_source_access', return_value=True),
        ]
        for patcher in self.patches[-4:]:
            patcher.start()

    async def preview_reactivation(self):
        await self.get()
        draft = self.draft()
        item = next(token for token, key in draft['archives'].items() if key == '1')
        await self.send('reactivate', {'revision': draft['revision'], 'item': item})
        return self.draft()

    async def test_archive_resume_requires_exact_owner_confirm_and_journals_fresh_uuid(self):
        await self.setup_reactivation()
        document = self.current()
        previous = source_item_uuid(document, '1')

        async def deliver(destination, item, action):
            self.assertEqual(action, BringItemOperation.ADD)
            self.assertEqual(destination, document['bring_list_uuid'])
            self.assertNotEqual(item['uuid'], previous)
            at_delivery = self.current()
            operation = _intent(self.vault, at_delivery, '1')
            self.assertEqual(operation['state'], 'attempted')
            self.assertEqual(operation['identity']['bring_uuid'], item['uuid'])
            self.assertIn('resolved', at_delivery['links']['1'])
            self.bring_items[item['uuid']] = {'name': item['itemId'], 'spec': item['spec'], 'status': 'purchase'}

        self.target.api.batch_update_list.side_effect = deliver
        draft = await self.preview_reactivation()
        self.assertEqual(draft['step'], 'reactivate-review')
        self.assertTrue(draft['eligible'])
        for locale, label in [('en', 'Resume sync'), ('de', 'Abgleich fortsetzen')]:
            body = await self.get(language=locale)
            self.assertIn(label, body)
            self.assertNotIn(previous, body)
        fields = {'revision': draft['revision'], 'confirm': 'yes'}
        await self.send('reactivate-confirm', fields, cookie='user-one-other-session', expected=409)
        await self.send('reactivate-confirm', fields, headers={'Cookie': 'sessionid=user-one',
                       'Origin': 'https://foreign.invalid'}, expected=403)
        self.assert_no_writes()
        await self.send('reactivate-confirm', fields)
        current = self.current()
        self.assertNotIn('resolved', current['links']['1'])
        self.assertEqual(set(self.bring_items), {source_item_uuid(current, '1')})
        self.assertEqual(_intent(self.vault, current, '1')['state'], 'completed')
        await self.send('reactivate-confirm', fields, expected=409)
        self.target.api.batch_update_list.assert_awaited_once()
        self.remote_write.assert_not_awaited()

    async def test_archive_resume_cannot_confirm_after_remote_changes_or_collision(self):
        await self.setup_reactivation()
        draft = await self.preview_reactivation()
        self.rows[0]['amount'] = '8'
        await self.send('reactivate-confirm', {'revision': draft['revision'], 'confirm': 'yes'}, expected=409)
        self.bring_items['unmanaged'] = {'name': 'Milk', 'spec': 'mine', 'status': 'recently'}
        conflict = await self.preview_reactivation()
        self.assertFalse(conflict['eligible'])
        self.assertEqual(conflict['evidence']['reactivation_blocker'], 'name_collision')
        await self.send('reactivate-confirm', {'revision': conflict['revision'], 'confirm': 'yes'}, expected=409)
        self.assert_no_writes()
        self.assertIn('resolved', self.current()['links']['1'])

    async def test_uncertain_archive_resume_can_be_verified_without_another_write(self):
        await self.setup_reactivation()

        async def lose_response(_, item, __):
            self.bring_items[item['uuid']] = {'name': item['itemId'], 'spec': item['spec'], 'status': 'purchase'}
            raise TimeoutError('synthetic lost response')

        self.target.api.batch_update_list.side_effect = lose_response
        draft = await self.preview_reactivation()
        await self.send('reactivate-confirm', {'revision': draft['revision'], 'confirm': 'yes'}, expected=409)
        self.assertIn('resolved', self.current()['links']['1'])
        await self.get()
        review_draft = self.draft()
        token = next(token for token, entry in review_draft['operations'].items() if entry == '1')
        await self.send('verify', {'revision': review_draft['revision'], 'item': token})
        verification = self.draft()
        self.assertTrue(verification['eligible'])
        await self.send('verify-confirm', {'revision': verification['revision'], 'confirm': 'yes'})
        current = self.current()
        self.assertNotIn('resolved', current['links']['1'])
        self.assertEqual(_intent(self.vault, current, '1')['state'], 'completed')
        self.target.api.batch_update_list.assert_awaited_once()

    async def test_missing_bring_review_and_resolution_only_archive_one_identity(self):
        await self.setup_mapping()
        before = self.current()
        draft = await self.start()
        self.assertEqual(draft['evidence']['reasons'],['bring_missing'])
        self.assertTrue(draft['evidence']['eligible'])
        for language, words in [('de',('Zuordnung abschließen','Letzter bekannter Stand in Tandoor')),('en',('Resolve mapping','Last known Tandoor state'))]:
            body = await self.get(language=language)
            for word in words: self.assertIn(word,body)
            self.assertNotIn('private-tandoor-token',body)
            self.assertNotIn('private-bring-password',body)
            self.assertNotIn(self.document['connection_id'],body)
            self.assertNotIn('name="entry_id"',body)
        await self.confirm(draft, entry_id='2', connection_id='forged', user_id='2')
        after = self.current()
        self.assertEqual(after['links']['2'], before['links']['2'])
        self.assertEqual(after['links']['3'], before['links']['3'])
        archived = after['links']['1'].pop('resolved')
        after['links']['1'].pop('resolved_visible')
        self.assertEqual(after['links']['1'].pop('suppression')['baseline']['amount'], '2')
        after['revision'] = before['revision']
        self.assertEqual(after,before)
        self.assertEqual(archived['entry_id'],'1')
        self.assertEqual(archived['bring_uuid'],source_item_uuid(before,'1'))
        self.assertEqual(archived['generation'],1)
        self.assert_no_writes()
        await self.confirm(draft,expected=409)

    async def test_source_exit_ownership_exit_absence_and_404_are_distinct(self):
        await self.setup_mapping()
        for rows, state in [([row(1,[9])],'outside_sources'),([row(1,[7],owner=2)],'owner_out_of_scope'),([], 'unobserved')]:
            with self.subTest(state=state):
                self.rows=rows
                draft=await self.start()
                self.assertEqual(draft['evidence']['source_state'],state)
                self.assertEqual(draft['evidence']['detail_state'],'not_found' if not rows else 'not_needed')
                self.assertTrue(draft['evidence']['eligible'])
                await self.send('cancel',{'revision':draft['revision']})
        self.assert_no_writes()

    async def test_real_detail_404_is_unknown_not_deleted(self):
        await self.setup_mapping(absent=True)
        from selfservice.sync import tandoor_detail
        with patch.object(review,'tandoor_detail', tandoor_detail):
            draft=await self.start()
        self.assertEqual(draft['evidence']['detail_state'],'not_found')
        self.assertEqual(draft['evidence']['source_state'],'unobserved')
        self.assertIn('does not establish permanent deletion', (await self.get()).replace('do not establish','does not establish'))
        self.assert_no_writes()

    async def test_hidden_completed_detail_and_truncated_bring_history(self):
        await self.setup_mapping(absent=True)
        self.detail.return_value=row(1,[7],)
        self.detail.return_value['checked']=True
        identifier=source_item_uuid(self.current(),'1')
        self.bring_items[identifier]={'name':'Milk','spec':'2 l','status':'recently'}
        draft=await self.start()
        self.assertEqual(draft['evidence']['snapshot_state'],'unobserved')
        self.assertEqual(draft['evidence']['source_state'],'selected')
        self.assertFalse(draft['evidence']['eligible'])
        self.assertIn('disabled',await self.get())
        await self.confirm(draft,expected=409)
        self.bring_items.clear()
        draft=await self.start()
        self.assertTrue(draft['evidence']['t']['checked'])
        self.assertTrue(draft['evidence']['eligible'])
        await self.confirm(draft)
        self.assert_no_writes()

    async def test_active_and_conflicting_mappings_cannot_be_discarded(self):
        await self.setup_mapping()
        identifier=source_item_uuid(self.current(),'1')
        self.bring_items[identifier]={'name':'Changed Bring','spec':'2 l','status':'purchase'}
        self.rows[0]['amount']='4'
        draft=await self.start()
        self.assertIn('conflict',draft['evidence']['reasons'])
        self.assertFalse(draft['evidence']['eligible'])
        await self.confirm(draft,expected=409)
        self.assertNotIn('resolved',self.current()['links']['1'])
        self.assert_no_writes()

    async def test_upstream_failures_and_partial_responses_disable_resolution(self):
        await self.setup_mapping()
        failures = [patch.object(self.source,'entries',AsyncMock(side_effect=BridgeError('private upstream exception'))),
                    patch.object(self.source,'entries',AsyncMock(return_value={'results':[]})),
                    patch.object(self.source,'entries',AsyncMock(return_value=[row(1,[7])]*1000)),
                    patch.object(self.target.api,'get_list',AsyncMock(return_value=None)),
                    patch.object(self.target.api,'get_list',AsyncMock(side_effect=TimeoutError())),
                    patch.object(self.source,'current_user_id',AsyncMock(return_value=2))]
        for failure in failures:
            with failure:
                body=await self.start(expected=503)
                self.assertIsNone(body)
                self.assertIsNone(self.draft())
        self.assertNotIn('resolved',self.current()['links']['1'])
        self.assert_no_writes()

    async def test_failed_confirmation_consumes_challenge_without_archiving(self):
        await self.setup_mapping()
        draft=await self.start()
        with patch.object(self.target.api,'get_list',AsyncMock(side_effect=TimeoutError())):
            await self.confirm(draft,expected=503)
        await self.confirm(draft,expected=409)
        self.assertNotIn('resolved',self.current()['links']['1'])
        self.assert_no_writes()

    async def test_security_owner_session_csrf_and_origin_for_all_actions(self):
        await self.setup_mapping()
        draft=await self.start()
        for action in ('start','confirm','cancel'):
            data={'revision':draft['revision'],'confirm':'yes','uncertainty':'yes'}
            for cookie in ('user-two','user-one-other-session'):
                await self.send(action,data,cookie=cookie,expected=409)
            await self.send(action,data,cookie='expired',expected=401)
            await self.send(action,{**data,'csrf':'invalid'},expected=403)
            for origin in ('null','https://evil.invalid',''):
                headers=self.headers()
                if origin: headers['Origin']=origin
                else: headers.pop('Origin')
                await self.send(action,data,headers=headers,expected=403)
        self.assertNotIn('resolved',self.current()['links']['1'])
        self.assert_no_writes()

    async def test_opaque_item_selector_cannot_select_another_mapping(self):
        await self.setup_mapping()
        await self.get()
        draft=self.draft()
        for item in ('1','2',self.document['connection_id'],'random'):
            await self.send('start',{'revision':draft['revision'],'item':item},expected=409)
        self.assert_no_writes()

    async def test_expiry_stale_tokens_and_two_explicit_confirmations(self):
        await self.setup_mapping()
        draft=await self.start()
        for values in ({'confirm':'','uncertainty':'yes'}, {'confirm':'yes','uncertainty':''}):
            await self.confirm(draft,expected=400,**values)
        await self.confirm({**draft,'revision':'stale'},expected=409)
        store=self.client.server.app['mapping_review']
        expires,binding,ciphertext=store.records[1]
        store.records[1]=(time.monotonic()-1,binding,ciphertext)
        await self.confirm(draft,expected=409)
        self.assertNotIn('resolved',self.current()['links']['1'])
        self.assert_no_writes()

    async def test_bookkeeping_does_not_invalidate_but_item_evidence_does(self):
        await self.setup_mapping()
        draft=await self.start()
        current=self.current(); current.update(last_success=time.time(),last_error='',source_sync_pending=True)
        self.vault.save_connection(1,current['connection_id'],current)
        await self.confirm(draft)
        for field in ('t','b','missing_since','notice'):
            draft=await self.start('2')
            current=self.current()
            if field in ('t','b'): current['links']['2'][field]['spec']='changed'
            elif field=='notice': current['links']['2'][field]='changed'
            else: current['links']['2'][field]+=1
            self.vault.save_connection(1,current['connection_id'],current)
            await self.confirm(draft,expected=409)
        self.assertNotIn('resolved',self.current()['links']['2'])
        self.assert_no_writes()

    async def test_fresh_remote_values_and_membership_changes_require_new_review(self):
        await self.setup_mapping()
        for field in ('amount','shopping_lists','checked'):
            draft=await self.start()
            self.rows[0][field]={'amount':'3','shopping_lists':[{'id':8}],'checked':True}[field]
            await self.confirm(draft,expected=409)
        self.bring_items[source_item_uuid(self.current(),'1')]={'name':'Milk','spec':'2 l','status':'purchase'}
        draft=await self.start()
        self.assertFalse(draft['evidence']['eligible'])
        await self.confirm(draft,expected=409)
        self.assert_no_writes()

    async def test_config_change_and_change_restore_require_fresh_confirmation(self):
        await self.setup_mapping()
        draft=await self.start()
        for ids in ((7,), (7,8)):
            current=self.current()
            self.vault.configure_sources(1,current['connection_id'],current['revision'],SourceSelection(ids,True),{str(i):str(i) for i in ids})
        await self.confirm(draft,expected=409)
        self.assert_no_writes()

    async def test_sqlite_race_and_transaction_failure_roll_back_archive(self):
        await self.setup_mapping()
        draft=await self.start()
        original=self.vault.resolve_mapping
        def race(*args):
            current=self.current(); current['links']['1']['missing']+=1
            self.vault.save_connection(1,current['connection_id'],current)
            return original(*args)
        with patch.object(self.vault,'resolve_mapping',side_effect=race):
            await self.confirm(draft,expected=409)
        draft=await self.start()
        with patch.object(self.vault,'_encrypt',side_effect=RuntimeError('synthetic storage failure')):
            await self.confirm(draft,expected=500)
        self.assertNotIn('resolved',self.current()['links']['1'])
        self.assert_no_writes()

    async def test_worker_lock_then_owner_lock_and_new_evidence_after_wait(self):
        await self.setup_mapping()
        draft=await self.start()
        app=self.client.server.app
        entered, release=asyncio.Event(),asyncio.Event()
        async def process(document,session,save,**kwargs):
            entered.set(); await release.wait()
            document['links']['1']['missing']+=1;save(document)
        with patch('selfservice.worker.sync_profile',process):
            worker=asyncio.create_task(run_cycle(app));await entered.wait()
            request=asyncio.create_task(self.confirm(draft,expected=409))
            await asyncio.sleep(0.02);self.assertFalse(request.done())
            release.set();await worker;await request
        self.assertNotIn('resolved',self.current()['links']['1'])
        self.assert_no_writes()

    async def test_expiration_and_session_revalidated_after_upstream_awaits(self):
        await self.setup_mapping()
        draft=await self.start()
        with patch.object(ui,'identity',AsyncMock(side_effect=[(1,'user-one'),(2,'user-two')])):
            await self.confirm(draft,expected=401)
        self.assert_no_writes()

    async def test_restart_encryption_and_durable_quarantine_for_reappearing_entries(self):
        await self.setup_mapping(absent=True)
        draft=await self.start();await self.confirm(draft)
        current=self.current()
        reopened=Vault(self.temp.name)
        try:
            self.assertEqual(reopened.get_connection(1,current['connection_id']),current)
        finally: reopened.close()
        raw=self.vault.db.execute('SELECT ciphertext FROM connections').fetchone()[0]
        for value in (b'private-tandoor-token',b'private-bring-password',b'resolved',b'Milk'):
            self.assertNotIn(value,raw)
        self.rows=[row(1,[7,8]),row(9,[7])]
        # Same name, distinct ID: only the fresh identity can create an item.
        p=current; p['links']={'1':p['links']['1']}
        self.patches += [patch('selfservice.sync.TandoorClient',return_value=self.source),
                         patch('selfservice.sync.BringClient',return_value=self.target),
                         patch('selfservice.sync.reconciliation_source_access',AsyncMock(return_value=True))]
        for patcher in self.patches[-3:]:patcher.start()
        self.target.validate_list=AsyncMock()
        async def acknowledge(destination,item,operation):
            self.bring_items[item['uuid']]={'name':item['itemId'],'spec':item['spec'],'status':'purchase'}
        self.target.api.batch_update_list.side_effect=acknowledge
        coordinator=SynchronizationCoordinator(self.vault,1,p['connection_id'])
        save=coordinator.save
        with patch('selfservice.sync.Config.validate'):
            await sync_profile(p,None,save,ownership=coordinator)
        self.assertIn('resolved',p['links']['1'])
        self.assertTrue(p['links']['1']['resolved_visible'])
        self.assertEqual(self.target.api.batch_update_list.await_count,1)
        item=self.target.api.batch_update_list.await_args.args[1]
        self.assertEqual(item['uuid'],source_item_uuid(p,'9'))
        self.assertNotEqual(item['uuid'],source_item_uuid(p,'1'))
        self.remote_write.assert_not_awaited()

    async def test_source_edits_and_worker_saves_cannot_remove_archive(self):
        await self.setup_mapping()
        draft=await self.start();await self.confirm(draft)
        current=self.current();archive=deepcopy(current['links']['1']['resolved'])
        for ids in ((8,), (7,8)):
            current=self.vault.configure_sources(1,current['connection_id'],current['revision'],SourceSelection(ids),{})
            self.assertEqual(current['links']['1']['resolved'],archive)
        for change in ('remove_link','remove_marker','alter_marker'):
            modified=deepcopy(current)
            if change=='remove_link':modified['links'].pop('1')
            elif change=='remove_marker':
                modified['links']['1'].pop('resolved')
                modified['links']['1'].pop('resolved_visible',None)
            else:modified['links']['1']['resolved']['at']+=1
            with self.assertRaises(ConnectionConflict):
                self.vault.save_connection(1,current['connection_id'],modified)
        self.assert_no_writes()

    async def test_archive_capacity_fails_closed_without_identity_cleanup(self):
        await self.setup_mapping()
        with patch.object(review,'MAX_ARCHIVES',0):
            draft=await self.start()
            self.assertFalse(draft['evidence']['eligible'])
            await self.confirm(draft,expected=409)
        self.assertNotIn('resolved',self.current()['links']['1'])
        self.assert_no_writes()

    async def test_names_hint_and_deletion_wording_follow_configuration(self):
        await self.setup_mapping()
        for language, enabled, disabled in [('en','Opt-in automatic Tandoor → Bring! removal is off','Recover saved list names'),('de','Optionales automatisches Entfernen Tandoor → Bring! ist aus','Gespeicherte Listennamen wiederherstellen')]:
            body=await self.get(language=language)
            self.assertIn(enabled,body)
            self.assertNotIn('action="/bring-sync/profile/names"',body)
            self.assertNotIn('<script>secret</script>',body)
        current=self.current();current['source_names'].pop('8');self.vault.save_connection(1,current['connection_id'],current)
        self.assertIn('action="/bring-sync/profile/names"',await self.get())
        self.assert_no_writes()

    async def test_config_change_during_upstream_checks_fails_closed(self):
        await self.setup_mapping()
        draft=await self.start()
        original=review.evidence
        async def change(*args):
            result=await original(*args)
            current=self.current()
            self.vault.configure_sources(1,current['connection_id'],current['revision'],SourceSelection((8,)),{'8':'Shared list'})
            return result
        with patch.object(review,'evidence',side_effect=change):
            await self.confirm(draft,expected=409)
        self.assertNotIn('resolved',self.current()['links']['1'])
        self.assert_no_writes()

    async def test_challenge_expires_during_upstream_checks(self):
        await self.setup_mapping()
        draft=await self.start()
        store=self.client.server.app['mapping_review']
        draft['deadline']=time.monotonic()+0.1
        store.put(1,ui.csrf_token(self.vault,'user-one'),draft)
        original=review.evidence
        async def delayed(*args):
            result=await original(*args)
            await asyncio.sleep(0.12)
            return result
        with patch.object(review,'evidence',side_effect=delayed):
            await self.confirm(draft,expected=409)
        self.assertNotIn('resolved',self.current()['links']['1'])
        self.assert_no_writes()

    async def test_concurrent_confirmations_archive_once(self):
        await self.setup_mapping()
        draft=await self.start()
        values={'csrf':ui.csrf_token(self.vault,'user-one'),'revision':draft['revision'],'confirm':'yes','uncertainty':'yes'}
        results=await asyncio.gather(*(self.client.post('/profile/mapping/confirm',data=values,headers=self.headers(),allow_redirects=False) for _ in range(2)))
        self.assertEqual(sorted(response.status for response in results),[303,409])
        for response in results: await response.read()
        self.assertEqual(sum(bool(link.get('resolved')) for link in self.current()['links'].values()),1)
        self.assert_no_writes()

    async def test_reconciliation_changes_invalidate_without_consuming_other_decisions(self):
        await self.setup_mapping()
        from selfservice.reconciliation import approval
        draft=await self.start()
        current=self.current()
        pending=approval(current,{'conflicts':{'99':{'t':{'name':'Other','spec':'','checked':False},
                      'b':{'name':'Older','spec':'','status':'purchase'}}}},300)
        current['reconciliation']=pending
        self.vault.save_connection(1,current['connection_id'],current)
        await self.confirm(draft,expected=409)
        self.assertEqual(self.current()['reconciliation'],pending)
        draft=await self.start()
        self.assertFalse(draft['evidence']['eligible'])
        await self.confirm(draft,expected=409)
        self.assertEqual(self.current()['reconciliation'],pending)
        self.assert_no_writes()

    async def test_worker_never_writes_archived_identity_on_repeated_reappearance(self):
        await self.setup_mapping(absent=True)
        draft=await self.start();await self.confirm(draft)
        self.rows=[row(1,[7,8])]
        self.target.validate_list=AsyncMock()
        with patch('selfservice.sync.TandoorClient',return_value=self.source), \
             patch('selfservice.sync.BringClient',return_value=self.target), \
             patch('selfservice.sync.reconciliation_source_access',AsyncMock(return_value=True)), \
             patch('selfservice.sync.tandoor_detail',AsyncMock(return_value=None)), \
             patch('selfservice.sync.Config.validate'):
            for iteration in range(3):
                current=self.current()
                archive=deepcopy(current['links']['1']['resolved'])
                self.rows[0]['amount']=str(iteration+10)
                self.bring_items.clear()
                if iteration==1:
                    self.bring_items[source_item_uuid(current,'1')]={'name':'Conflicting remote','spec':'wrong','status':'recently'}
                coordinator=SynchronizationCoordinator(self.vault,1,current['connection_id'])
                await sync_profile(current,None,coordinator.save,ownership=coordinator)
                self.assertEqual(self.current()['links']['1']['resolved'],archive)
                self.assertEqual(self.current()['links']['2']['missing_since'],123)
        self.assertTrue(self.current()['links']['1']['resolved_visible'])
        self.assert_no_writes()

    async def test_archived_item_leaves_paused_panel_only_after_commit(self):
        await self.setup_mapping()
        await self.get()
        self.assertEqual(len(self.draft()['items']),3)
        draft=await self.start()
        await self.send('cancel',{'revision':draft['revision']})
        await self.get();self.assertEqual(len(self.draft()['items']),3)
        draft=await self.start();await self.confirm(draft)
        body=await self.get()
        self.assertEqual(len(self.draft()['items']),2)
        self.assertNotIn('1',self.draft()['items'].values())
        self.assertIn('Archived mappings',body)
        self.assertIn('Items paused after disappearing from Bring!', body)
        self.assertNotIn('mappings need review', body)
        self.assert_no_writes()

    async def test_replacement_connection_and_restart_reject_old_challenges(self):
        await self.setup_mapping()
        draft=await self.start()
        previous=self.current()
        self.vault.delete_connection(1,previous['connection_id'])
        replacement={key:value for key,value in previous.items() if key not in ('connection_id','revision')}
        with self.assertRaisesRegex(RuntimeError, 'ownership_conflict'):
            self.vault.create_connection(1,replacement)
        # Use a distinct entry for the stale-form isolation scenario; the original
        # historical identities cannot be transferred into the successor.
        replacement['links']={'99':deepcopy(previous['links']['1'])}
        replacement=self.vault.create_connection(1,replacement)
        await self.confirm(draft,expected=409)
        self.assertNotEqual(previous['connection_id'],replacement['connection_id'])
        self.assertNotIn('resolved',self.current()['links']['99'])
        draft=await self.start('99')
        from selfservice.setup import SetupStore
        self.client.server.app['mapping_review']=SetupStore(self.vault.key)
        await self.confirm(draft,expected=409)
        self.assert_no_writes()

    async def test_source_or_destination_lost_access_and_invalid_detail_block_review(self):
        await self.setup_mapping(absent=True)
        for scenario in ('source','destination','detail'):
            with self.subTest(scenario=scenario):
                if scenario=='source':
                    with patch('selfservice.setup.tandoor_lists',AsyncMock(return_value=[])):
                        await self.start(expected=503)
                elif scenario=='destination':
                    with patch.object(self.target,'lists',AsyncMock(return_value=[])):
                        await self.start(expected=503)
                else:
                    self.detail.return_value=row(2,[7])
                    await self.start(expected=503)
        self.assert_no_writes()

    async def test_archive_validation_rejects_changed_identity_or_legacy_markers(self):
        await self.setup_mapping()
        draft=await self.start();await self.confirm(draft)
        current=self.current()
        for field,value in [('entry_id','2'),('owner',2),('connection_id','forged'),('bring_uuid','wrong'),('generation',-1)]:
            changed=deepcopy(current);changed['links']['1']['resolved'][field]=value
            with self.assertRaises(ValueError): validate_document(changed,schema=2)
        current.pop('source_selection')
        with self.assertRaises(ValueError): validate_document(current,schema=2)
        self.assert_no_writes()

    async def test_unapproved_reconciliation_pause_remains_bound_without_pending_decision(self):
        await self.setup_mapping()
        draft=await self.start()
        current=self.current();current['last_error']='reconciliation_required'
        self.vault.save_connection(1,current['connection_id'],current)
        await self.confirm(draft,expected=409)
        draft=await self.start();self.assertFalse(draft['evidence']['eligible'])
        await self.confirm(draft,expected=409)
        self.assertEqual(self.current()['last_error'],'reconciliation_required')
        self.assertNotIn('resolved',self.current()['links']['1'])
        self.assert_no_writes()
