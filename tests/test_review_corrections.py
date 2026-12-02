"""B1 edit bookkeeping, owner-bound disconnect and post-activation status."""
import asyncio
from copy import deepcopy
import html
import json
import re
import time
import unittest
from unittest.mock import AsyncMock, patch

from bridge.config import BridgeError
from selfservice.connections import ConnectionConflict, review_state, validate_document
from selfservice.i18n import translate
from selfservice.reconciliation import approval
from selfservice.sources import SourceSelection
from selfservice.worker import run_cycle
import selfservice.__main__ as ui
import test_activation as fixtures
from test_connections import state
from test_service import FakeTarget


class ReviewFlowTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.SourceWizardTests.asyncSetUp
    asyncTearDown = fixtures.SourceWizardTests.asyncTearDown
    idle_worker = fixtures.SourceWizardTests.idle_worker
    snapshot = fixtures.SourceWizardTests.snapshot
    headers = fixtures.SourceWizardTests.headers
    get = fixtures.SourceWizardTests.get
    post = fixtures.SourceWizardTests.post
    current = fixtures.SourceWizardTests.current
    draft = fixtures.SourceWizardTests.draft
    existing = fixtures.SourceWizardTests.existing

    def save(self, update):
        doc = self.current()
        update(doc)
        self.vault.save_connection(1, doc['connection_id'], doc)
        return doc

    async def editing_preview(self):
        doc = self.existing()
        await self.post('edit')
        await self.post('lists', {'list_id': '7', 'include_unassigned': 'yes', 'bring_uuid': doc['bring_list_uuid']})
        return doc

    def expanded(self):
        doc = self.existing()
        return self.vault.configure_sources(1, doc['connection_id'], doc['revision'], SourceSelection((7,), True), {'7': 'Weekly'})

    async def form(self, cookie='user-one'):
        body = await self.get(cookie)
        revision = re.search(r'name="revision" value="([^"]+)"', body)
        return {'csrf': ui.csrf_token(self.vault, cookie), **({'revision': revision.group(1)} if revision else {})}

    async def disconnect_post(self, action, data=None, *, expected=303, cookie='user-one'):
        form = {**await self.form(cookie), **(data or {})}
        response = await self.client.post('/profile/disconnect/' + action, data=form,
                                          headers=self.headers(cookie), allow_redirects=False)
        self.assertEqual(response.status, expected, (await response.text())[:500])
        return response, form

    async def test_bookkeeping_between_editor_and_preview_uses_latest_state_without_restart(self):
        self.existing()
        await self.post('edit')
        async def bookkeeping(document, _, save, **kwargs):
            document['last_success'] = 8888
            save(document)
        with patch('selfservice.worker.sync_profile', AsyncMock(side_effect=bookkeeping)) as sync:
            await run_cycle(self.client.server.app)
            sync.assert_awaited_once()  # Opening an edit never suspends normal worker cycles.
        current = self.current()
        await self.post('lists', {'list_id': '7', 'include_unassigned': 'yes', 'bring_uuid': current['bring_list_uuid']})
        self.assertEqual(self.draft()['connection']['revision'], current['revision'])
        self.assertEqual(self.draft()['connection']['last_success'], 8888)
        await self.post('activate', {'confirm': 'yes'})
        self.assertEqual(self.current()['last_success'], 8888)
        self.assertEqual(self.current()['links'], current['links'])

    async def test_success_bookkeeping_between_preview_and_activation_keeps_approval_but_uses_current_revision(self):
        before = self.expanded()
        await self.post('edit')
        await self.post('lists', {'list_id': '7', 'include_unassigned': 'yes', 'bring_uuid': before['bring_list_uuid']})
        current = self.save(lambda doc: (doc.update(last_success=9876), doc.pop('source_sync_pending')))
        await self.post('activate', {'confirm': 'yes'})
        self.assertEqual(self.current()['last_success'], 9876)
        self.assertEqual(self.current()['revision'], current['revision'] + 1)
        self.assertEqual(self.current()['links'], current['links'])

    async def test_configuration_revision_cannot_be_changed_by_worker_saves(self):
        doc = self.expanded()
        raw = self.vault.db.execute('SELECT * FROM connections').fetchall()
        for change in ('remove', 'increment'):
            modified = deepcopy(doc)
            if change == 'remove':
                modified.pop('source_config_revision')
            else:
                modified['source_config_revision'] += 1
            with self.assertRaises(ConnectionConflict):
                self.vault.save_connection(1, doc['connection_id'], modified)
            self.assertEqual(self.vault.db.execute('SELECT * FROM connections').fetchall(), raw)

    async def test_fingerprint_ignores_only_bookkeeping_and_preserves_relevant_bindings(self):
        original = state(schema=2, connection_id='12345678-1234-4234-8234-123456789012', revision=0)
        before = deepcopy(review_state(original))
        updated = {**original, 'revision': 99, 'last_success': 9999, 'source_sync_pending': True}
        self.assertEqual(review_state(updated), before)
        for field, value in (('list_id', 8), ('tandoor_token', 'changed'), ('mode', 'own'),
                             ('reconciliation', {'invalidated': True}), ('future_safety_state', True),
                             ('source_config_revision', 2),
                             ('last_error', 'reconciliation_required'), ('warnings', ['new warning'])):
            self.assertNotEqual(review_state({**updated, field: value}), before, field)
        for field, value in (('missing', 3), ('missing_since', 2222), ('notice', 'new conflict'),
                             ('source_state', 'unobserved'), ('review_reason', 'bring_missing')):
            changed = deepcopy(updated)
            changed['links']['1'][field] = value
            self.assertNotEqual(review_state(changed), before, field)

    async def test_mapping_or_deletion_evidence_change_refreshes_preview_and_requires_new_confirmation(self):
        await self.editing_preview()
        old_fingerprint = self.draft()['preview']['fingerprint']
        current = self.save(lambda doc: doc['links']['1'].update(missing=4, missing_since=2222))
        ciphertext = self.vault.db.execute('SELECT * FROM connections').fetchall()
        await self.post('activate', {'confirm': 'yes'}, expected=409)
        self.assertNotEqual(self.draft()['preview']['fingerprint'], old_fingerprint)
        self.assertEqual(self.vault.db.execute('SELECT * FROM connections').fetchall(), ciphertext)
        await self.post('activate', {'confirm': 'yes'})
        self.assertEqual(self.current()['links'], current['links'])

    async def test_concurrent_configuration_change_is_reviewed_without_silent_approval(self):
        await self.editing_preview()
        current = self.current()
        changed = self.vault.configure_sources(1, current['connection_id'], current['revision'], SourceSelection((8,)), {'8': 'Other'})
        await self.post('activate', {'confirm': 'yes'}, expected=409)
        self.assertEqual(self.current(), changed)
        self.assertEqual(self.draft()['preview']['previous_selection'], SourceSelection((8,)).document())
        await self.post('activate', {'confirm': 'yes'})
        self.assertEqual(self.current()['source_selection'], SourceSelection((7,), True).document())

    async def test_reconciliation_arriving_during_edit_is_never_overwritten(self):
        await self.editing_preview()
        def add_pending(doc):
            t = {'name': 'Milk', 'spec': '2 l', 'checked': True}
            b = {'name': 'Other', 'spec': '', 'status': 'purchase'}
            doc['reconciliation'] = approval(doc, {'conflicts': {'2': {'t': t, 'b': b}}}, 300)
        current = self.save(add_pending)
        ciphertext = self.vault.db.execute('SELECT * FROM connections').fetchall()
        await self.post('activate', {'confirm': 'yes', 'reconcile': 'yes'}, expected=409)
        self.assertEqual(self.current(), current)
        self.assertEqual(self.vault.db.execute('SELECT * FROM connections').fetchall(), ciphertext)
        self.assertEqual(self.draft()['connection']['reconciliation'], current['reconciliation'])

    async def test_revision_race_during_remote_reads_still_fails_the_atomic_save(self):
        await self.editing_preview()
        original = ui.build_preview
        async def concurrent_save(*args):
            result = await original(*args)
            self.save(lambda doc: doc.update(last_success=9876))
            return result
        with patch.object(ui, 'build_preview', concurrent_save):
            await self.post('activate', {'confirm': 'yes'}, expected=409)
        self.assertNotIn('source_selection', self.current())
        self.assertEqual(self.current()['last_success'], 9876)

    async def test_post_edit_waiting_status_preserves_historical_success_and_visible_warnings(self):
        before = await self.editing_preview()
        await self.post('activate', {'confirm': 'yes'})
        current = self.current()
        self.assertEqual(current['last_success'], before['last_success'])
        self.assertTrue(current['source_sync_pending'])
        for language in ('en', 'de'):
            body = await self.get(language=language)
            self.assertIn(html.escape(translate(language, 'source_sync_pending')), body)
            self.assertIn(html.escape(translate(language, 'source_previous_success')), body)
            self.assertIn(html.escape(translate(language, 'state_conflict')), body)
            self.assertNotIn(translate(language, 'state_success'), body)
        self.save(lambda doc: (doc.update(last_error=''), doc['links']['1'].pop('notice')))
        body = await self.get()
        self.assertIn(translate('en', 'state_waiting'), body)
        self.assertNotIn(translate('en', 'state_success'), body)

    async def test_disconnect_review_and_confirmation_are_local_owner_bound_and_bilingual(self):
        doc = self.expanded()
        other = self.vault.create_connection(2, {**state(2), 'schema': 2, 'tandoor_url': 'https://other.invalid'})
        raw = self.vault.db.execute('SELECT * FROM connections ORDER BY id').fetchall()
        changes = self.vault.db.total_changes
        await self.disconnect_post('start')
        for language in ('en', 'de'):
            body = await self.get(language=language)
            self.assertIn(html.escape(translate(language, 'disconnect_title')), body)
            self.assertIn(html.escape(translate(language, 'disconnect_local_help')), body)
            for secret in (doc['tandoor_token'], doc['bring_password'], doc['bring_email'], doc['connection_id']):
                self.assertNotIn(secret, body)
            self.assertNotIn('name="connection_id"', body)
        self.assertEqual(self.vault.db.total_changes, changes)
        self.assertEqual(self.vault.db.execute('SELECT * FROM connections ORDER BY id').fetchall(), raw)
        await self.disconnect_post('confirm', {'confirm': 'yes'})
        self.assertIsNone(self.vault.get_connection(1, doc['connection_id']))
        self.assertEqual(self.vault.get_connection(2, other['connection_id']), other)
        self.source.entries.assert_not_awaited()
        self.target.lists.assert_not_awaited()
        self.target.api.batch_update_list.assert_not_awaited()
        self.assertFalse(self.store.records.get(1))

    async def test_disconnect_requires_confirmation_and_valid_session_origin_and_csrf(self):
        doc = self.expanded()
        await self.disconnect_post('start')
        await self.disconnect_post('confirm', expected=400)
        for action in ('start', 'confirm', 'cancel'):
            for headers, form, status in (({}, {}, 401), (self.headers(), {'csrf': 'wrong'}, 403),
                ({'Cookie': 'sessionid=user-one'}, {'csrf': ui.csrf_token(self.vault, 'user-one')}, 403),
                ({**self.headers(), 'Origin': 'https://evil.invalid'}, {}, 403)):
                response = await self.client.post('/profile/disconnect/' + action, data=form,
                                                  headers=headers, allow_redirects=False)
                self.assertEqual(response.status, status)
        self.assertEqual(self.current(), doc)
        await self.disconnect_post('cancel')
        self.assertEqual(self.current(), doc)
        self.assertNotIn(1, self.client.server.app['disconnect'].records)

    async def test_stolen_disconnect_form_cannot_authorize_another_user_or_session(self):
        doc = self.expanded()
        await self.disconnect_post('start')
        form = await self.form()
        for cookie in ('user-two', 'user-one-other-session'):
            await self.disconnect_post('confirm', {'revision': form['revision'], 'confirm': 'yes',
                'connection_id': doc['connection_id'], 'user_id': '1'}, cookie=cookie, expected=409)
        self.assertEqual(self.current(), doc)
        await self.disconnect_post('confirm', {'confirm': 'yes'})
        self.assertEqual(self.vault.list_connections(1), [])

    async def test_expired_and_stale_disconnect_confirmations_cannot_delete(self):
        doc = self.expanded()
        await self.disconnect_post('start')
        form = await self.form()
        store = self.client.server.app['disconnect']
        _, binding, cipher = store.records[1]
        store.records[1] = (time.monotonic() - 1, binding, cipher)
        await self.disconnect_post('confirm', {**form, 'confirm': 'yes'}, expected=409)
        self.assertEqual(self.current(), doc)
        await self.disconnect_post('start')
        form = await self.form()
        current = self.save(lambda doc: doc['links']['1'].update(missing=5))
        raw = self.vault.db.execute('SELECT * FROM connections').fetchall()
        await self.disconnect_post('confirm', {**form, 'confirm': 'yes'}, expected=409)
        self.assertEqual(self.vault.db.execute('SELECT * FROM connections').fetchall(), raw)
        self.assertEqual(self.current(), current)
        await self.disconnect_post('confirm', {**form, 'confirm': 'yes'}, expected=409)

    async def test_disconnect_detects_configuration_changed_and_then_restored(self):
        doc = self.expanded()
        await self.disconnect_post('start')
        form = {**await self.form(), 'confirm': 'yes'}
        changed = self.vault.configure_sources(1, doc['connection_id'], doc['revision'], SourceSelection((8,)), {})
        restored = self.vault.configure_sources(1, changed['connection_id'], changed['revision'], SourceSelection((7,), True), {'7': 'Weekly'})
        await self.disconnect_post('confirm', form, expected=409)
        self.assertEqual(self.current(), restored)

    async def test_disconnect_rechecks_authentication_after_waiting_and_expiry_after_authentication(self):
        doc = self.expanded()
        await self.disconnect_post('start')
        form = {**await self.form(), 'confirm': 'yes'}
        with patch.object(ui, 'identity', AsyncMock(side_effect=[(1, 'user-one'), (2, 'user-one')])):
            response = await self.client.post('/profile/disconnect/confirm', data=form,
                                              headers=self.headers(), allow_redirects=False)
        self.assertEqual(response.status, 401)
        self.assertEqual(self.current(), doc)
        original = ui.identity
        calls = 0
        async def expire_after_authentication(request):
            nonlocal calls
            result = await original(request)
            calls += 1
            if calls == 2:
                store = self.client.server.app['disconnect']
                _, binding, ciphertext = store.records[1]
                store.records[1] = (time.monotonic() - 1, binding, ciphertext)
            return result
        with patch.object(ui, 'identity', expire_after_authentication):
            response = await self.client.post('/profile/disconnect/confirm', data=form,
                                              headers=self.headers(), allow_redirects=False)
        self.assertEqual(response.status, 409)
        self.assertEqual(self.current(), doc)

    async def test_repeated_concurrent_disconnect_and_replacement_connection_are_safe(self):
        self.expanded()
        await self.disconnect_post('start')
        form = {**await self.form(), 'confirm': 'yes'}
        async def send():
            return await self.client.post('/profile/disconnect/confirm', data=form,
                                          headers=self.headers(), allow_redirects=False)
        responses = await asyncio.gather(send(), send())
        self.assertEqual(sorted(response.status for response in responses), [303, 409])
        self.assertEqual(self.vault.list_connections(1), [])
        replacement = self.vault.create_connection(1, {**state(), 'schema': 2})
        await self.disconnect_post('confirm', form, expected=409)
        self.assertEqual(self.current(), replacement)

    async def test_disconnect_never_bypasses_multiple_connection_protection(self):
        self.expanded()
        self.vault.create_connection(1, {**state(), 'schema': 2, 'tandoor_url': 'https://other.invalid',
                                        'bring_list_uuid': 'other-destination'})
        raw = self.vault.db.execute('SELECT * FROM connections ORDER BY id').fetchall()
        response = await self.client.post('/profile/disconnect/start',
            data={'csrf': ui.csrf_token(self.vault, 'user-one')}, headers=self.headers(), allow_redirects=False)
        self.assertEqual(response.status, 409)
        self.assertEqual(self.vault.db.execute('SELECT * FROM connections ORDER BY id').fetchall(), raw)

    async def test_disconnect_requires_the_configured_tandoor_origin_as_well_as_numeric_owner(self):
        doc = self.expanded()
        with patch.object(ui, 'BASE', 'https://different.invalid'), patch.object(ui, 'identity', AsyncMock(return_value=(1, 'user-one'))):
            response = await self.client.post('/profile/disconnect/start',
                data={'csrf': ui.csrf_token(self.vault, 'user-one')},
                headers={'Cookie': 'sessionid=user-one', 'Origin': 'https://different.invalid'}, allow_redirects=False)
        self.assertEqual(response.status, 409)
        self.assertEqual(self.current(), doc)

    async def test_delete_revision_race_during_reauthentication_does_not_remove_current_record(self):
        self.expanded()
        await self.disconnect_post('start')
        form = {**await self.form(), 'confirm': 'yes'}
        original = ui.identity
        calls = 0
        async def concurrent_save(request):
            nonlocal calls
            result = await original(request)
            calls += 1
            if calls == 2:
                self.save(lambda doc: doc.update(last_success=11111))
            return result
        with patch.object(ui, 'identity', concurrent_save):
            response = await self.client.post('/profile/disconnect/confirm', data=form,
                                              headers=self.headers(), allow_redirects=False)
        self.assertEqual(response.status, 409)
        self.assertEqual(self.current()['last_success'], 11111)

    async def test_disconnect_waits_for_worker_bookkeeping_then_prevents_further_processing(self):
        self.expanded()
        await self.disconnect_post('start')
        form = {**await self.form(), 'confirm': 'yes'}
        entered, release = asyncio.Event(), asyncio.Event()
        async def processing(document, _, save, **kwargs):
            entered.set()
            await release.wait()
            document['last_success'] = 9999
            save(document)
        with patch('selfservice.worker.sync_profile', processing):
            worker = asyncio.create_task(run_cycle(self.client.server.app))
            await asyncio.wait_for(entered.wait(), 3)
            disconnect = asyncio.create_task(self.client.post('/profile/disconnect/confirm', data=form,
                                            headers=self.headers(), allow_redirects=False))
            await asyncio.sleep(0.02)
            self.assertFalse(disconnect.done())
            release.set()
            _, response = await asyncio.wait_for(asyncio.gather(worker, disconnect), 5)
            self.assertEqual(response.status, 303)
        with patch('selfservice.worker.sync_profile', AsyncMock()) as sync:
            await run_cycle(self.client.server.app)
            sync.assert_not_awaited()

    async def test_worker_relevant_change_during_disconnect_wait_requires_new_review(self):
        self.expanded()
        await self.disconnect_post('start')
        form = {**await self.form(), 'confirm': 'yes'}
        entered, release = asyncio.Event(), asyncio.Event()
        async def processing(document, _, save, **kwargs):
            entered.set()
            await release.wait()
            document['links']['1']['missing'] += 1
            save(document)
        with patch('selfservice.worker.sync_profile', processing):
            worker = asyncio.create_task(run_cycle(self.client.server.app))
            await asyncio.wait_for(entered.wait(), 3)
            disconnect = asyncio.create_task(self.client.post('/profile/disconnect/confirm', data=form,
                                            headers=self.headers(), allow_redirects=False))
            await asyncio.sleep(0.02)
            self.assertFalse(disconnect.done())
            release.set()
            _, response = await asyncio.wait_for(asyncio.gather(worker, disconnect), 5)
            self.assertEqual(response.status, 409)
        self.assertEqual(self.current()['links']['1']['missing'], 3)
        await self.disconnect_post('start')
        await self.disconnect_post('confirm', {'confirm': 'yes'})

    async def test_disconnect_start_waits_for_active_worker_before_creating_confirmation(self):
        self.expanded()
        entered, release = asyncio.Event(), asyncio.Event()
        async def processing(document, _, save, **kwargs):
            entered.set()
            await release.wait()
            document['links']['1']['notice'] = 'changed during worker'
            save(document)
        with patch('selfservice.worker.sync_profile', processing):
            worker = asyncio.create_task(run_cycle(self.client.server.app))
            await asyncio.wait_for(entered.wait(), 3)
            start = asyncio.create_task(self.disconnect_post('start'))
            await asyncio.sleep(0.02)
            self.assertFalse(start.done())
            release.set()
            await asyncio.wait_for(asyncio.gather(worker, start), 5)
        await self.disconnect_post('confirm', {'confirm': 'yes'})

    async def test_revision_checked_delete_api_preserves_ownership_and_rollback(self):
        doc = self.expanded()
        raw = self.vault.db.execute('SELECT * FROM connections').fetchall()
        for uid, revision in ((2, doc['revision']), (1, doc['revision'] + 1)):
            with self.assertRaises(ConnectionConflict):
                self.vault.delete_connection(uid, doc['connection_id'], expected_revision=revision)
            self.assertEqual(self.vault.db.execute('SELECT * FROM connections').fetchall(), raw)
        self.vault.delete_connection(2, doc['connection_id'])
        self.assertEqual(self.current(), doc)
        self.vault.delete_connection(1, doc['connection_id'], expected_revision=doc['revision'])
        self.assertEqual(self.vault.list_connections(1), [])


class PendingSyncTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.ExpandedSyncTests.asyncSetUp
    asyncTearDown = fixtures.ExpandedSyncTests.asyncTearDown
    run_sync = fixtures.ExpandedSyncTests.run_sync

    async def test_pending_flag_survives_failure_and_restart_then_clears_only_after_processing(self):
        self.profile.update(source_sync_pending=True, last_success=1234)
        self.access.return_value = False
        with self.assertRaises(BridgeError):
            await self.run_sync()
        self.profile = json.loads(json.dumps(self.profile))
        self.assertTrue(self.profile['source_sync_pending'])
        self.assertEqual(self.profile['last_success'], 1234)
        self.access.return_value = True
        await self.run_sync()
        self.assertNotIn('source_sync_pending', self.profile)
        self.assertGreater(self.profile['last_success'], 1234)

    async def test_reconciliation_pause_keeps_pending_flag_and_previous_success(self):
        self.profile.update(source_sync_pending=True, last_success=1234)
        from selfservice.identity import source_item_uuid
        FakeTarget.items[source_item_uuid(self.profile, '1')] = {'name': 'Different', 'spec': '', 'status': 'recently'}
        await self.run_sync()
        self.assertEqual(self.profile['last_error'], 'reconciliation_required')
        self.assertTrue(self.profile['source_sync_pending'])
        self.assertEqual(self.profile['last_success'], 1234)

    async def test_pending_flag_is_validated_strictly_without_changing_schema(self):
        for flag in (False, None, 'true', 1):
            with self.assertRaises(ValueError):
                validate_document({**self.profile, 'source_sync_pending': flag}, schema=2)
        validate_document({**self.profile, 'source_sync_pending': True}, schema=2)
