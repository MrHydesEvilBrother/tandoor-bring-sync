"""Presentation and cancellation regressions; disposable vaults and services."""
import unittest
from selfservice.i18n import translate
from selfservice.pages import connection_card
import selfservice.__main__ as ui
import test_credential_reuse as reuse
import test_collection as collection


class SetupCancellationTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = reuse.CredentialReuseTests.asyncSetUp
    asyncTearDown = reuse.CredentialReuseTests.asyncTearDown
    idle_worker = reuse.CredentialReuseTests.idle_worker
    snapshot = reuse.CredentialReuseTests.snapshot
    headers = reuse.CredentialReuseTests.headers
    get = reuse.CredentialReuseTests.get
    existing = reuse.CredentialReuseTests.existing
    expanded = reuse.CredentialReuseTests.expanded
    current = reuse.CredentialReuseTests.current
    installation = reuse.CredentialReuseTests.installation
    state_rows = reuse.CredentialReuseTests.state_rows
    request = reuse.CredentialReuseTests.request
    wizard = reuse.CredentialReuseTests.wizard
    draft = reuse.CredentialReuseTests.draft

    async def reach(self, step):
        await self.wizard('start')
        if step == 'tandoor': return
        await self.wizard('tandoor', {'token': 'manual-token'})
        if step == 'bring': return
        await self.wizard('bring', {'email': 'a@example.invalid', 'password': 'manual-password'})
        if step == 'lists': return
        await self.wizard('lists', {'list_id': '8', 'bring_uuid': 'bring-two'})
        if step == 'scope': return
        await self.wizard('scope', {'mode': 'own'})

    async def test_every_new_step_has_one_localized_cancel_and_preserves_all_stored_state(self):
        self.installation()  # Includes retained mappings and an archived identity.
        before = self.state_rows()
        for step in ('tandoor', 'bring', 'lists', 'scope', 'preview'):
            await self.reach(step)
            for language in ('en', 'de'):
                response = await self.client.get('/', headers={**self.headers(), 'Accept-Language': language})
                body = await response.text()
                self.assertEqual(body.count('/setup/cancel"'), 1)
                self.assertIn(translate(language, 'setup_cancel'), body)
            revision = self.draft()['revision']
            await self.request('/setup/cancel', {'revision': 'stale'}, status=409)
            self.assertIsNotNone(self.draft())
            response = await self.wizard('cancel')
            self.assertEqual(response.headers['Location'], ui.PUBLIC + '/connections')
            self.assertIsNone(self.draft())
            self.assertEqual(self.state_rows(), before)
            await self.request('/setup/cancel', {'revision': revision}, status=409)
        self.target.api.batch_update_list.assert_not_awaited()

    async def test_first_time_setup_can_cancel_at_every_step_and_rejects_bad_csrf(self):
        before = self.state_rows()
        for step in ('tandoor', 'bring', 'lists', 'scope', 'preview'):
            await self.reach(step)
            self.assertEqual((await self.get()).count('/setup/cancel"'), 1)
            await self.request('/setup/cancel', {'revision': self.draft()['revision'], 'csrf': 'bad'}, status=403)
            self.assertIsNotNone(self.draft())
            response = await self.wizard('cancel')
            self.assertEqual(response.headers['Location'], ui.PUBLIC + '/connections')
            self.assertEqual(self.state_rows(), before)
            self.assertFalse(self.store.records)

    async def test_existing_editor_keeps_cancel_return_to_selected_connection(self):
        original = self.installation()
        path = '/connections/' + original['connection_id']
        await self.request(path + '/setup/edit')
        before = self.state_rows()
        response = await self.request(path + '/setup/cancel', {'revision': self.draft()['revision']})
        self.assertEqual(response.headers['Location'], ui.PUBLIC + path)
        self.assertEqual(self.state_rows(), before)


class OverviewTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = collection.CollectionTests.asyncSetUp
    asyncTearDown = collection.CollectionTests.asyncTearDown
    idle_worker = collection.CollectionTests.idle_worker
    snapshot = collection.CollectionTests.snapshot
    headers = collection.CollectionTests.headers
    create = collection.CollectionTests.create
    fetch = collection.CollectionTests.fetch

    async def test_zero_one_two_three_connections_only_multiple_start_collapsed(self):
        for count in range(4):
            if count: self.create(count)
            for language in ('en', 'de'):
                body = await self.fetch('/connections', language=language)
                self.assertEqual(body.count('class="connection-disclosure"'), count if count > 1 else 0)
                self.assertNotIn('class="connection-disclosure" open', body)
                self.assertEqual(body.count('class="card connection-card"'), count)
                for index in range(1, count + 1):
                    self.assertIn('Destination ' + str(index), body)
                for summary in body.split('<summary>')[1:]:
                    content = summary.split('</summary>')[0]
                    for forbidden in ('<a ', '<button', '<input'):
                        self.assertNotIn(forbidden, content)

    async def test_collapsed_status_pending_warning_error_and_quarantine_are_visible(self):
        record = self.create(links={}, last_error='', last_success=None, warnings=[])
        cases = [({}, 'state_waiting'), ({'last_success': 123}, 'state_success'),
                 ({'last_error': 'sync_failed'}, 'state_failed'),
                 ({'warnings': ['review']}, 'state_conflict'),
                 ({'source_sync_pending': True}, 'state_waiting')]
        for changes, key in cases:
            for language in ('en', 'de'):
                html = connection_card(language, ui.PUBLIC, {**record, **changes}, multiple=False, compact=True)
                summary = html.split('</summary>')[0]
                self.assertIn(translate(language, key), summary)
                self.assertIn('Destination 1', summary)
                self.assertIn('Weekly 1', summary)
                self.assertIn('Tandoor', summary); self.assertIn('Bring!', summary)
                if changes.get('source_sync_pending'):
                    self.assertIn(translate(language, 'source_sync_pending'), summary)
                html = connection_card(language, ui.PUBLIC, record, multiple=False, compact=True, quarantine_count=1)
                self.assertIn(translate(language, 'state_partial'), html.split('</summary>')[0])
