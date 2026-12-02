"""Read-only guidance over existing state; no recovery or retry authority."""
from copy import deepcopy
from html.parser import HTMLParser
import time
import unittest
from unittest.mock import patch

from selfservice.coordination import SynchronizationCoordinator
from selfservice.i18n import translate
from selfservice.pages import PAUSE_MESSAGES, conflict_guidance, guidance_categories
from selfservice.reconciliation import approval
from selfservice.vault import STORAGE_TABLES
from test_service import profile as legacy_profile
import selfservice.__main__ as ui
import test_dashboard as dashboard
import test_mapping_review as mapping


class Links(HTMLParser):
    def __init__(self, text):
        super().__init__();self.hrefs=[];self.ids=set();self.forms=[];self.feed(text)
    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs)
        if 'id' in attrs:self.ids.add(attrs['id'])
        if tag=='a':self.hrefs.append(attrs.get('href'))
        if tag=='form':self.forms.append(attrs.get('action'))


def guidance(profile,language='en',quarantined=(),draft=None,origin='https://synthetic.invalid'):
    return str(conflict_guidance(language,origin,'/bring-sync',profile,quarantined,draft))


class GuidancePresentationTests(unittest.TestCase):
    def test_inventory_of_saved_conflicts_and_mapping_observations(self):
        cases=[({'notice':'Simultaneous changes: review manually'},'changes'),
               ({'notice':'Bring text changes cannot safely be applied to Tandoor'},'text'),
               ({'notice':'Historical private warning'},'other'),
               *[({'source_state':state},'mapping') for state in ('outside_sources','owner_out_of_scope','unobserved')],
               ({'suppression': {'blocked': 'target_present'}}, 'mapping')]
        for update,kind in cases:
            p=dashboard.dashboard_profile(active=1);p['links']['1'].pop('source_state');p['links']['1'].update(update)
            before=deepcopy(p)
            self.assertEqual(guidance_categories(p),[kind])
            for language in ('en','de'):
                text=guidance(p,language)
                self.assertIn(translate(language,'guidance_'+kind+'_title'),text)
                self.assertIn(translate(language,'guidance_'+kind+'_body'),text)
                self.assertNotIn('Historical private warning',text)
                self.assertEqual(Links(text).forms,[])
            self.assertEqual(p,before)

    def test_all_pause_reasons_and_unknown_ownership_state_have_guidance(self):
        for reason in (*PAUSE_MESSAGES,'unknown-private-pause'):
            p=dashboard.dashboard_profile(pause_reason=reason)
            kind='inactive' if reason=='source_selection_pending' else 'ownership'
            self.assertEqual(guidance_categories(p),[kind])
            for language in ('en','de'):
                text=guidance(p,language)
                self.assertIn(translate(language,'guidance_impact_connection'),text)
                self.assertNotIn('unknown-private-pause',text)
        self.assertEqual(guidance_categories(dashboard.dashboard_profile(last_error='ownership_conflict')),['ownership'])
        p=dashboard.dashboard_profile();p.pop('source_selection_active')
        self.assertEqual(guidance_categories(p),['inactive'])

    def test_live_journal_truth_and_combined_reconciliation_restrictions(self):
        now=time.time()
        p=dashboard.dashboard_profile(last_error='sync_warning',reconciliation={
            'deadline':now+100,'invalidated':True,'items':{'1':{'attempted':True}}})
        for language in ('en','de'):
            text=guidance(p,language,{'1'})
            self.assertIn('data-guidance="uncertain"',text)
            self.assertIn('data-guidance="approval_blocked"',text)
            self.assertIn(translate(language,'guidance_impact_items'),text)
            self.assertNotIn('#connection-source-edit',text)
            p['reconciliation']['items']['2']={'attempted':False}
            self.assertIn(translate(language,'guidance_impact_connection'),guidance(p,language,{'1'}))
            p['reconciliation']['items'].pop('2')
            p['pause_reason']='destination_in_use'
            self.assertIn(translate(language,'guidance_impact_connection'),guidance(p,language,{'1'}))
            p.pop('pause_reason')

    def test_reconciliation_inventory_distinguishes_approved_expired_and_unapproved(self):
        now=time.time();p=dashboard.dashboard_profile(reconciliation={'deadline':now+100,'items':{'1':{'attempted':False}}})
        self.assertEqual(guidance_categories(p),['approval_waiting'])
        self.assertNotIn('#connection-source-edit',guidance(p))
        with patch('selfservice.pages.time.time',return_value=now+101):
            self.assertEqual(guidance_categories(p),['approval_blocked'])
        p['reconciliation']['items']['1']['attempted']=True
        self.assertEqual(guidance_categories(p),['approval_blocked'])
        p.pop('reconciliation');p['last_error']='reconciliation_required'
        self.assertEqual(guidance_categories(p),['initial'])
        self.assertIn('#connection-source-edit',guidance(p))
        self.assertNotIn('#connection-source-edit',guidance(p,origin='https://different.invalid'))

    def test_actions_are_existing_views_and_controls_not_mutating_requests(self):
        p=dashboard.dashboard_profile(active=1,last_error='ownership_conflict')
        text=guidance(p,draft={'items':{'opaque':'1'}});links=Links(text)
        self.assertEqual(set(links.hrefs),{'#connection-activity','#mapping-review-heading',
            '#connection-source-edit','/bring-sync/connections'})
        self.assertEqual(links.forms,[])
        page=Links(dashboard.dashboard_html(p))
        self.assertTrue(all(href[1:] in page.ids for href in links.hrefs if href.startswith('#')))
        p['last_error']='operation_uncertain'
        self.assertNotIn('#connection-source-edit',guidance(p))
        self.assertIn('#connection-management-actions',guidance(p))

    def test_failures_and_unknown_warnings_are_sanitized_and_have_no_retry_action(self):
        for error,kind in (('sync_failed','failure'),('private token / exception','other')):
            p=dashboard.dashboard_profile(last_error=error)
            with self.assertNoLogs('selfservice',level='INFO'):
                text=guidance(p)
            self.assertIn('data-guidance="'+kind+'"',text)
            self.assertNotIn('private token / exception',text)
            self.assertEqual(Links(text).hrefs,['#connection-activity']+
                (['#connection-source-edit'] if kind=='other' else []))
        self.assertEqual(guidance_categories(dashboard.dashboard_profile(warnings=['Private warning'])),['other'])

    def test_no_new_guidance_for_healthy_archived_or_historical_diagnostic_states(self):
        for p in (dashboard.dashboard_profile(),dashboard.dashboard_profile(last_success=None),
                  dashboard.dashboard_profile(source_sync_pending=True),
                  dashboard.dashboard_profile(archived=2,last_error='sync_warning'),
                  dashboard.dashboard_profile(activity=[{'event':'sync_failed','at':0}])):
            self.assertEqual(guidance_categories(p),[]);self.assertEqual(guidance(p),'')
            self.assertNotIn('class="conflict-guidance"',dashboard.dashboard_html(p))


class GuidanceAuthorizationTests(unittest.IsolatedAsyncioTestCase):
    for method in ('asyncSetUp','asyncTearDown','idle_worker','snapshot','headers','get',
                   'setup_mapping','current','draft','send','assert_no_writes'):
        locals()[method]=getattr(mapping.MappingReviewTests,method)

    def state(self):
        return {table:self.vault.db.execute('SELECT * FROM '+table+' ORDER BY 1').fetchall() for table in STORAGE_TABLES}

    async def test_journal_guidance_is_owner_bound_and_keeps_all_state_and_workflows_protected(self):
        await self.setup_mapping()
        d=self.current()
        self.vault.resolve_mapping(1,d['connection_id'],d['revision'],'3',mapping.local_fingerprint(d),
            {'eligible':True,'source_state':'unobserved','b':None})
        d=self.current();link=d['links']['1']
        SynchronizationCoordinator(self.vault,1,d['connection_id']).begin(d,'1','bring_add',link['t'],None,link['t'],link['b'])
        other=self.vault.create_connection(2,{**legacy_profile(),'schema':2,'user_id':2,
            'tandoor_url':'https://other.invalid','bring_list_uuid':'other-private-destination',
            'links':{'91':{'t':{'name':'Other private article','spec':'','checked':False},
                'b':{'name':'Other private article','spec':'','status':'purchase'},'notice':'Saved private warning'}}})
        before=self.state()
        for language in ('en','de'):
            with self.assertNoLogs('selfservice',level='INFO'):
                response=await self.client.get('/connections/'+d['connection_id'],headers={**self.headers(),'Accept-Language':language})
                text=await response.text()
            self.assertEqual(response.status,200)
            self.assertTrue('Other private article' not in text and 'other-private-destination' not in text,'Foreign connection disclosed')
            self.assertIn('data-guidance="uncertain"',text)
            panel=text[text.index('<details class="conflict-guidance"'):].split('</details>',1)[0]
            self.assertNotIn('#connection-source-edit',panel)
            self.assertEqual(response.headers['Cache-Control'],'no-store')
            for secret in (d['tandoor_token'],d['bring_password'],d['bring_email']):
                self.assertTrue(secret not in panel,'Sensitive guidance')
        for headers in ({},self.headers('user-two'),self.headers('expired-session')):
            response=await self.client.get('/connections/'+d['connection_id'],headers=headers)
            self.assertIn(response.status,(401,404))
            self.assertNotIn('class="conflict-guidance"',await response.text())
        own=await self.client.get('/connections/'+other['connection_id'],headers=self.headers('user-two'))
        self.assertEqual(own.status,200)
        self.assertTrue('Other private article' in await own.text(),'Owner cannot inspect own warning')
        review=await mapping.MappingReviewTests.start(self,'1')
        await mapping.MappingReviewTests.confirm(self,review,expected=409)
        self.assertEqual(self.state(),before);self.assert_no_writes()

    async def test_fresh_source_preview_link_does_not_bypass_session_origin_or_csrf(self):
        await self.setup_mapping();d=self.current();d['last_error']='reconciliation_required'
        self.vault.save_connection(1,d['connection_id'],d)
        text=await self.get();self.assertIn('href="#connection-source-edit"',text)
        before=self.state();path='/connections/'+d['connection_id']+'/setup/edit'
        form={'csrf':ui.csrf_token(self.vault,'user-one')}
        for headers,data,status in ((self.headers(),{'csrf':'wrong'},403),
                ({'Cookie':'sessionid=user-one'},form,403),(self.headers('user-two'),form,403),
                (self.headers('user-two'),{'csrf':ui.csrf_token(self.vault,'user-two')},404),({},form,401)):
            response=await self.client.post(path,data=data,headers=headers,allow_redirects=False)
            self.assertEqual(response.status,status)
        response=await self.client.post(path,data=form,headers=self.headers(),allow_redirects=False)
        self.assertEqual(response.status,303)
        self.assertEqual(self.state(),before);self.assert_no_writes()

    async def test_own_unreviewed_records_display_restriction_before_the_next_worker_cycle(self):
        await self.setup_mapping();d=self.current()
        self.vault.create_connection(1,{**legacy_profile(),'schema':2,
            'tandoor_url':'https://second.invalid','bring_list_uuid':'second-destination','links':{}})
        self.assertNotIn('pause_reason',self.vault.get_connection(1,d['connection_id']))
        before=self.state()
        response=await self.client.get('/connections/'+d['connection_id'],headers=self.headers())
        text=await response.text();self.assertEqual(response.status,200)
        self.assertIn('data-guidance="ownership"',text)
        self.assertIn(translate('en','guidance_impact_connection'),text)
        self.assertEqual(self.state(),before);self.assert_no_writes()

    async def test_stored_reconciliation_guidance_does_not_offer_replacement_approval(self):
        await self.setup_mapping();d=self.current();t=d['links']['1']['t'];b={**d['links']['1']['b'],'spec':'Other'}
        d['reconciliation']=approval(d,{'conflicts':{'99':{'t':t,'b':b}}},300)
        d['reconciliation']['invalidated']=True
        self.vault.save_connection(1,d['connection_id'],d);before=self.state()
        text=await self.get()
        self.assertIn('data-guidance="approval_blocked"',text)
        panel=text[text.index('<details class="conflict-guidance"'):].split('</details>',1)[0]
        self.assertNotIn('#connection-source-edit',panel)
        response=await self.client.post('/setup/edit',data={'csrf':ui.csrf_token(self.vault,'user-one')},
            headers=self.headers(),allow_redirects=False)
        self.assertEqual(response.status,409);self.assertEqual(self.state(),before);self.assert_no_writes()
