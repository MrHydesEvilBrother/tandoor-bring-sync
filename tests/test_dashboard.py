"""Presentation-only dashboard regressions; no service or storage writes."""
from copy import deepcopy
import unittest

from selfservice.i18n import translate
from selfservice.pages import dashboard_status, page


def dashboard_profile(active=0, archived=0, visible=False, **updates):
    profile = {'schema': 2, 'user_id': 1, 'connection_id': '00000000-0000-4000-8000-000000000001',
               'list_id': 7, 'tandoor_url': 'https://synthetic.invalid', 'bring_list_uuid': 'synthetic-target',
               'source_selection': {'list_ids': [7,8], 'include_unassigned': True},
               'source_selection_active': True, 'source_names': {'7':'Weekly', '8':'Weekend'},
               'bring_list_name': 'Home', 'mode': 'own', 'last_success': 1234, 'last_error': '', 'links': {}}
    for index in range(active + archived):
        key = str(index+1)
        link = {'t': {'name': 'Article '+key, 'spec': '', 'checked': False},
                'b': {'name': 'Article '+key, 'spec': '', 'status': 'purchase'},
                'missing': 3, 'missing_since': 123, 'source_state': 'outside_sources'}
        if index >= active:
            link.update(resolved={'owner':1, 'entry_id':key}, resolved_visible=visible)
        profile['links'][key] = link
    profile.update(updates)
    return profile


def dashboard_html(profile, language='en'):
    draft = {'revision':'opaque-revision', 'items': {'opaque-choice-'+key:key
             for key,link in profile['links'].items() if not link.get('resolved')}}
    return page({'language':language}, 'https://synthetic.invalid', '/bring-sync', 'opaque-csrf',
                profile=profile, mapping_draft=draft).text


class DashboardTests(unittest.TestCase):
    def test_zero_one_and_multiple_active_warnings_are_counted_and_localized(self):
        cases = [('en',1,'1 mapping needs review'),('en',3,'3 mappings need review'),
                 ('de',1,'1 Zuordnung erfordert eine Prüfung'),('de',3,'3 Zuordnungen erfordern eine Prüfung')]
        for language,count,heading in cases:
            with self.subTest(language=language,count=count):
                html=dashboard_html(dashboard_profile(active=count),language)
                self.assertIn(heading,html)
                self.assertEqual(html.count('class="mapping-row"'),count)
                self.assertEqual(html.count('/profile/mapping/start'),count)
                self.assertIn('class="notice warning mapping-warnings"',html)
                self.assertNotIn('class="mapping-archive-panel"',html)
        empty=dashboard_html(dashboard_profile())
        self.assertNotIn('mapping-warnings',empty)
        self.assertNotIn('id="archived-mappings"',empty)
        self.assertIn('Synchronization successful',empty)

    def test_missing_target_is_informational_but_collision_keeps_warning(self):
        profile = dashboard_profile(active=1)
        link = profile['links']['1']
        link.pop('source_state')
        link['review_reason'] = 'bring_missing'
        for language in ('en', 'de'):
            html = dashboard_html(profile, language)
            self.assertIn(translate(language, 'mapping_paused_heading'), html)
            self.assertIn(translate(language, 'state_success'), html)
            self.assertNotIn('class="notice warning mapping-warnings"', html)
        link['suppression'] = {'blocked': 'name_collision'}
        self.assertEqual(dashboard_status(profile), 'conflict')
        self.assertIn(translate('en', 'reactivation_name_collision'), dashboard_html(profile))

    def test_archive_is_neutral_counted_collapsed_and_separate_from_active_warnings(self):
        for language,title in [('en','Archived mappings'),('de','Archivierte Zuordnungen')]:
            with self.subTest(language=language):
                profile=dashboard_profile(active=3,archived=4)
                html=dashboard_html(profile,language)
                self.assertIn(title+' (4)',html)
                self.assertIn('<details class="mapping-archive-panel" id="archived-mappings">',html)
                self.assertEqual(html.count('class="mapping-archive-row"'),4)
                self.assertEqual(html.count('class="mapping-row"'),3)
                self.assertNotIn('class="notice warning mapping-archive',html)
                self.assertLess(html.index('mapping-warnings'),html.index('mapping-archive-panel'))
                archived=dashboard_html(dashboard_profile(archived=4,last_error='sync_warning'),language)
                self.assertNotIn('mapping-warnings',archived)
                self.assertIn(translate(language,'state_success'),archived)
                self.assertNotIn('/profile/mapping/start',archived)

    def test_archive_visibility_has_information_without_an_active_error(self):
        for language in ('en','de'):
            html=dashboard_html(dashboard_profile(archived=2,visible=True),language)
            self.assertIn('class="notice info mapping-archive-notice"',html)
            self.assertIn(translate(language,'mapping_archived_visible'),html)
            self.assertIn(translate(language,'state_success'),html)
            self.assertNotIn('mapping-warnings',html)
            self.assertNotIn('status warning',html)
            self.assertIn('href="#archived-mappings"',html)
            html=dashboard_html(dashboard_profile(archived=2),language)
            self.assertIn(translate(language,'mapping_archived_unobserved'),html)
            self.assertNotIn('class="notice info mapping-archive-notice"',html)

    def test_status_precedence_preserves_errors_warnings_reconciliation_and_waiting(self):
        cases=[({},'success'),({'active':1},'conflict'),({'active':3,'archived':4},'conflict'),
               ({'archived':4,'last_error':'sync_warning'},'success'),
               ({'archived':4,'visible':True},'success'),
               ({'archived':4,'last_error':'sync_failed'},'failed'),
               ({'archived':4,'last_error':'reconciliation_required'},'conflict'),
               ({'archived':4,'reconciliation':{'invalidated':True,'items':{'99':{}}}},'conflict'),
               ({'reconciliation':{'items':{'99':{'attempted':True}}}},'conflict'),
               ({'reconciliation':{'items':{'99':{'attempted':False}}}},'waiting'),
               ({'archived':4,'warnings':['Real global warning'],'last_error':'sync_warning'},'conflict'),
               ({'archived':4,'last_error':'unknown_error'},'conflict'),
               ({'last_error':'sync_warning'},'conflict'),
               ({'source_sync_pending':True},'waiting'),
               ({'archived':4,'visible':True,'source_sync_pending':True},'waiting'),
               ({'active':1,'source_sync_pending':True},'conflict'),
               ({'last_success':None},'waiting'),
               ({'pause_reason':'source_overlap_unverified'},'failed'),
               ({'source_selection_active':False},'failed')]
        for values,status in cases:
            with self.subTest(values=values):
                profile=dashboard_profile(**values)
                self.assertEqual(dashboard_status(profile),status)
                self.assertIn(translate('en','state_'+status),dashboard_html(profile))

    def test_stored_reconciliation_remains_visible_without_error_text(self):
        profile=dashboard_profile(reconciliation={'invalidated':True,'items':{'99':{}}})
        for language in ('en','de'):
            html=dashboard_html(profile,language)
            self.assertIn(translate(language,'reconciliation_required'),html)
            self.assertNotIn(translate(language,'state_success_body'),html)

    def test_expanded_and_legacy_scope_wording_remains_configuration_aware(self):
        for language in ('en','de'):
            for mode in ('own','shared'):
                profile=dashboard_profile(mode=mode)
                self.assertIn(translate(language,mode+'_sources'),dashboard_html(profile,language))
                profile.pop('source_selection');profile['tandoor_list_name']='Weekly'
                html=dashboard_html(profile,language)
                self.assertIn(translate(language,mode),html)
                self.assertNotIn(translate(language,mode+'_sources'),html)
                self.assertIn(translate(language,'direction_content'),html)

    def test_reasons_and_review_actions_are_concise_item_specific_and_escaped(self):
        profile=dashboard_profile(active=5)
        states=['bring_missing','outside_sources','owner_out_of_scope','unobserved','conflict']
        for link,state in zip(profile['links'].values(),states):
            link.pop('source_state')
            if state=='bring_missing':link['review_reason']=state
            elif state=='conflict':link['notice']='internal marker'
            else:link['source_state']=state
        profile['links']['1']['t']['name']='<script>article</script>'
        for language in ('en','de'):
            html=dashboard_html(profile,language)
            for state in states:self.assertIn(translate(language,'mapping_summary_'+state),html)
            self.assertIn('&lt;script&gt;article&lt;/script&gt;',html)
            self.assertNotIn('<script>article</script>',html)
            self.assertNotIn('internal marker',html)
            self.assertIn('name=csrf value="opaque-csrf"',html)
            self.assertIn('name="revision" value="opaque-revision"',html)
            self.assertIn('value="opaque-choice-1"',html)
            self.assertIn('class="visually-hidden">: &lt;script&gt;article',html)
            self.assertNotIn('name="entry_id"',html)
            self.assertNotIn('name="connection_id"',html)

    def test_information_order_and_expandable_limitations(self):
        html=dashboard_html(dashboard_profile(active=3,archived=4))
        parts=['dashboard-header','list-pair','connection-details','mapping-warnings','connection-actions','dashboard-help']
        self.assertEqual([html.index(part) for part in parts],sorted(html.index(part) for part in parts))
        self.assertIn('<details class="dashboard-help">',html)
        self.assertIn('New Bring! items are not imported into Tandoor.',html)
        self.assertIn('Opt-in automatic Tandoor → Bring! removal is off',html)
        self.assertIn('Bring! → Tandoor deletion is disabled',html)
        self.assertIn('Identical article names are not merged',html)
        self.assertIn('name="confirm"',page({'language':'en'},'https://synthetic.invalid','/bring-sync','csrf',
                           profile=dashboard_profile(),disconnect_draft={'revision':'disconnect-revision'}).text)

    def test_rendering_does_not_modify_archived_identity_or_any_saved_status(self):
        profile=dashboard_profile(active=1,archived=4,visible=True,last_error='sync_failed',source_sync_pending=True)
        before=deepcopy(profile)
        for language in ('en','de'):dashboard_html(profile,language)
        self.assertEqual(profile,before)
