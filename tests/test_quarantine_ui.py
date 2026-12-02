"""Owner/session-bound retirement over the real HTTP routes and disposable SQLite."""
import html
import unittest

import selfservice.__main__ as ui
from selfservice.coordination import SynchronizationCoordinator
from selfservice.i18n import translate
from selfservice.ledger import pending_intents, validate_authority
from selfservice.vault import STORAGE_TABLES
import test_review_corrections as fixtures


class QuarantineUITests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.ReviewFlowTests.asyncSetUp
    asyncTearDown = fixtures.ReviewFlowTests.asyncTearDown
    idle_worker = fixtures.ReviewFlowTests.idle_worker
    snapshot = fixtures.ReviewFlowTests.snapshot
    headers = fixtures.ReviewFlowTests.headers
    get = fixtures.ReviewFlowTests.get
    existing = fixtures.ReviewFlowTests.existing
    expanded = fixtures.ReviewFlowTests.expanded
    current = fixtures.ReviewFlowTests.current

    def seed(self, expanded):
        d = self.expanded() if expanded else self.existing()
        coordinator = SynchronizationCoordinator(self.vault, 1, d['connection_id'])
        t = {'name': 'Synthetic quarantine', 'spec': '', 'checked': False}
        b = {'name': 'Synthetic quarantine', 'spec': '', 'status': 'purchase'}
        operation = coordinator.begin(d, '90', 'bring_add', t, None, t, b)
        coordinator.uncertain(d, operation)
        # Deliberately leave the cached last_error empty and an old success: the
        # actual dashboard must consult the durable owner-qualified intent index.
        return d

    def state_rows(self):
        return {table: self.vault.db.execute('SELECT * FROM ' + table + ' ORDER BY 1').fetchall()
                for table in STORAGE_TABLES}

    async def review(self, expanded):
        binding = ui.csrf_token(self.vault, 'user-one')
        if expanded:
            response = await self.client.post('/profile/disconnect/start', data={'csrf': binding},
                                             headers=self.headers(), allow_redirects=False)
            self.assertEqual(response.status, 303, await response.text())
        await self.get()
        draft = self.client.server.app['disconnect'].get(1, binding)
        self.assertEqual(draft['quarantine_count'], 1)
        return {'csrf': binding, 'revision': draft['revision'], 'confirm': 'yes', 'retain_uncertain': 'yes'}

    async def submit(self, expanded, form, cookie='user-one', headers=None):
        return await self.client.post('/profile/disconnect/confirm' if expanded else '/disconnect',
            data=form, headers=headers if headers is not None else self.headers(cookie), allow_redirects=False)

    async def test_dashboard_uses_durable_count_in_both_languages_without_cached_warning(self):
        d = self.seed(True)
        before = self.state_rows()
        for language in ('de', 'en'):
            body = await self.get(language=language)
            self.assertIn(html.escape(translate(language, 'state_partial')), body)
            self.assertIn(html.escape(translate(language, 'quarantine_count', count=1)), body)
            self.assertNotIn(html.escape(translate(language, 'state_success')), body)
            self.assertIn('role="alert"', body)
            for secret in (d['tandoor_token'], d['bring_password']):
                self.assertNotIn(secret, body)
        self.assertEqual(self.state_rows(), before)

    async def retirement_flow(self, expanded):
        d = self.seed(expanded)
        before = self.state_rows()
        form = await self.review(expanded)
        for language in ('de', 'en'):
            body = await self.get(language=language)
            self.assertIn(html.escape(translate(language, 'retirement_help')), body)
            self.assertIn('name="retain_uncertain" value="yes" required', body)
        missing = {k: v for k, v in form.items() if k != 'retain_uncertain'}
        denied = await self.submit(expanded, missing)
        self.assertEqual(denied.status, 409, await denied.text())
        self.assertEqual(self.state_rows(), before)
        # The rejected confirmation is one-use. A fresh review is required.
        self.assertEqual((await self.submit(expanded, form)).status, 409)
        form = await self.review(expanded)
        self.assertEqual((await self.submit(expanded, form)).status, 303)
        self.assertIsNone(self.vault.get_connection(1, d['connection_id']))
        self.assertEqual(self.state_rows()['sync_intents'], before['sync_intents'])
        assignments, _ = validate_authority(self.vault)
        self.assertTrue(all(h['disconnected'] for a in assignments.values() for h in a['holders']))
        self.assertEqual(len(pending_intents(self.vault, 1, d['connection_id'])), 1)
        self.assertEqual((await self.submit(expanded, form)).status, 409)
        self.target.api.batch_update_list.assert_not_awaited()

    async def test_expanded_reviewed_retirement_requires_new_ack_and_preserves_history(self):
        await self.retirement_flow(True)

    async def test_legacy_reviewed_retirement_requires_new_ack_and_preserves_history(self):
        await self.retirement_flow(False)

    async def test_retirement_keeps_session_origin_csrf_owner_and_server_held_identity_checks(self):
        d = self.seed(True)
        form = await self.review(True)
        before = self.state_rows()
        attacks = [({}, form, 401),
                   (self.headers(), {**form, 'csrf': 'wrong'}, 403),
                   ({'Cookie': 'sessionid=user-one'}, form, 403),
                   ({**self.headers(), 'Origin': 'null'}, form, 403),
                   ({**self.headers(), 'Origin': 'https://attacker.invalid'}, form, 403)]
        for headers, data, status in attacks:
            self.assertEqual((await self.submit(True, data, headers=headers)).status, status)
            self.assertEqual(self.state_rows(), before)
        for cookie in ('user-two', 'user-one-other-session'):
            stolen = {**form, 'csrf': ui.csrf_token(self.vault, cookie), 'user_id': '1',
                      'connection_id': d['connection_id']}
            self.assertEqual((await self.submit(True, stolen, cookie)).status, 409)
            self.assertEqual(self.state_rows(), before)
        self.assertEqual((await self.submit(True, form)).status, 303)

    async def test_new_pending_intent_requires_fresh_review_even_when_dashboard_fields_unchanged(self):
        d = self.seed(True)
        form = await self.review(True)
        coordinator = SynchronizationCoordinator(self.vault, 1, d['connection_id'])
        t = {'name': 'Another synthetic item', 'spec': '', 'checked': False}
        b = {'name': 'Another synthetic item', 'spec': '', 'status': 'purchase'}
        coordinator.begin(d, '91', 'bring_add', t, None, t, b)
        before = self.state_rows()
        self.assertEqual((await self.submit(True, form)).status, 409)
        self.assertEqual(self.state_rows(), before)

    async def test_old_normal_disconnect_form_cannot_silently_retire_new_uncertainty(self):
        d = self.expanded()
        binding = ui.csrf_token(self.vault, 'user-one')
        response = await self.client.post('/profile/disconnect/start', data={'csrf': binding},
                                         headers=self.headers(), allow_redirects=False)
        self.assertEqual(response.status, 303)
        draft = self.client.server.app['disconnect'].get(1, binding)
        coordinator = SynchronizationCoordinator(self.vault, 1, d['connection_id'])
        t = {'name': 'New attempt', 'spec': '', 'checked': False}
        b = {'name': 'New attempt', 'spec': '', 'status': 'purchase'}
        coordinator.begin(d, '90', 'bring_add', t, None, t, b)
        before = self.state_rows()
        form = {'csrf': binding, 'revision': draft['revision'], 'confirm': 'yes', 'retain_uncertain': 'yes'}
        self.assertEqual((await self.submit(True, form)).status, 409)
        self.assertEqual(self.state_rows(), before)
