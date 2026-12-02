"""Successor lifecycle against real encrypted SQLite and synthetic services only."""
import asyncio
from copy import deepcopy
import os
import sqlite3
import time
from types import SimpleNamespace
import unittest
import uuid
from unittest.mock import AsyncMock, patch

import selfservice.__main__ as ui
from bridge.config import BridgeError
from selfservice import replacement, setup
from selfservice.connections import ConnectionConflict, pause_reason
from selfservice.coordination import SynchronizationCoordinator
from selfservice.identity import source_item_uuid
from selfservice.ledger import LedgerError, _intent, validate_authority
from selfservice.mapping_review import local_fingerprint
from selfservice.reconciliation import expected
from selfservice.setup import SetupStore, setup_document
from selfservice.sources import SourceSelection, select_entries, selection_for
from selfservice.vault import Vault
from selfservice.worker import run_cycle
from test_service import profile
import test_wizard as wizard_fixtures
import test_sync_authority as authority_fixtures


class ReplacementTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await wizard_fixtures.WizardTests.asyncSetUp(self)

        def bring_client(_session, config):
            self.target.api.uuid = str(uuid.uuid5(uuid.NAMESPACE_URL, config.bring_email))
            return self.target

        patcher = patch.object(setup, 'BringClient', side_effect=bring_client)
        patcher.start()
        self.patches.append(patcher)

    asyncTearDown = wizard_fixtures.WizardTests.asyncTearDown
    idle_worker = wizard_fixtures.WizardTests.idle_worker
    snapshot = wizard_fixtures.WizardTests.snapshot
    headers = wizard_fixtures.WizardTests.headers

    def seed(self, *, owner=1, source=7, target='bring-one', mapped=True):
        value = {**profile(), 'schema': 2, 'user_id': owner, 'tandoor_url': ui.BASE,
            'source_selection': SourceSelection((source,)).document(), 'source_selection_active': True,
            'source_config_revision': 1, 'bring_list_uuid': target, 'mode': 'own'}
        if owner != 1:
            value['tandoor_url'] = 'https://other-owner.example.invalid'
        if mapped:
            selected = select_entries(self.rows, SourceSelection((7,)), user_id=owner, mode='own')
            value['links'] = {k: {'t': t, 'b': expected(t), 'missing': 0} for k, t in selected.items()}
        result = self.vault.create_connection(owner, value)
        if owner == 1:
            self.old = result
        return result

    def current(self):
        return self.vault.get_connection(1, self.old['connection_id'])

    def draft(self, cookie='user-one'):
        return self.store.get(1, ui.csrf_token(self.vault, cookie))

    async def send(self, action, data=None, *, expected_status=303, cookie='user-one', cid=None, headers=None):
        draft = self.draft(cookie) or {}
        fields = {'csrf': ui.csrf_token(self.vault, cookie), 'revision': draft.get('revision', ''), **(data or {})}
        response = await self.client.post('/connections/' + (cid or self.old['connection_id']) +
            '/replacement/setup/' + action, data=fields, headers=headers or self.headers(cookie), allow_redirects=False)
        body = await response.text()
        self.assertEqual(response.status, expected_status, body)
        return response

    async def review(self, *, account=None, target='bring-two'):
        await self.send('start')
        if account:
            await self.send('bring', {'email': account, 'password': 'new-private-password'})
        else:
            await self.send('bring', {'credential_mode': 'reuse', 'credential_source': self.old['connection_id']})
        await self.send('lists', {'bring_uuid': target})
        return self.draft()

    async def confirm(self, draft=None, **kwargs):
        return await self.send('activate', {'confirm': 'yes', 'replacement_ack': 'yes',
            **({'revision': draft['revision']} if draft else {})}, **kwargs)

    def restart(self):
        self.vault.close()
        self.vault = Vault(self.temp.name)
        self.client.server.app['vault'] = self.vault

    def complete(self, key='1', *, uncertain=False):
        p = self.current()
        link = p['links'][key]
        coordinator = SynchronizationCoordinator(self.vault, 1, p['connection_id'])
        op = coordinator.begin(p, key, 'bring_complete' if link['t']['checked'] else 'bring_add',
                               link['t'], None, link['t'], link['b'])
        if uncertain:
            coordinator.uncertain(p, op)
        else:
            coordinator.verified = op
            coordinator.save(p)
        return _intent(self.vault, self.current(), key)

    def raw(self):
        return {table: self.vault.db.execute('SELECT * FROM ' + table + ' ORDER BY 1').fetchall()
                for table in ('connections', 'sync_intents', 'ownership_assignments', 'ownership_claims', 'ownership_operations')}

    def no_writes(self):
        self.target.api.batch_update_list.assert_not_called()

    async def test_success_preserves_mappings_and_completed_history_and_stops_old_worker(self):
        self.seed()
        operation = self.complete()
        old = self.current()
        draft = await self.review()
        self.assertEqual(self.current(), old)
        candidate = setup_document(ui.BASE, 1, draft)
        self.assertNotEqual(source_item_uuid(old, '1'), source_item_uuid(candidate, '1'))
        await self.confirm()
        successor = self.vault.get_connection(1, draft['connection_id'])
        self.assertEqual(successor['links'], {})
        self.assertEqual(self.current()['links'], old['links'])
        self.assertEqual(self.current()['superseded_by'], successor['connection_id'])
        from selfservice.setup import FlowError, credential_sources, reused_credentials
        for field in ('tandoor_token', 'bring_email', 'bring_password'):
            self.assertNotIn(field, self.current())
        for service in ('tandoor', 'bring'):
            self.assertNotIn(old['connection_id'], {x['id'] for x in credential_sources(self.vault, 1, ui.BASE, service)})
            with self.assertRaisesRegex(FlowError, 'credential_source_stale'):
                reused_credentials(self.vault, 1, ui.BASE, old['connection_id'], service)
        assignments, intents = validate_authority(self.vault)
        self.assertFalse(intents)
        retained = [h['retained']['handoff']['completed_intent'] for a in assignments.values()
                    for h in a['holders'] if h['retained'].get('handoff', {}).get('completed_intent')]
        self.assertEqual(retained, [operation])
        self.no_writes()
        self.restart()
        old_after = self.current()
        with patch('selfservice.worker.sync_profile', new_callable=AsyncMock) as sync:
            await run_cycle(self.client.server.app)
        self.assertEqual(sync.await_count, 1)
        self.assertEqual(sync.await_args.args[0]['connection_id'], successor['connection_id'])
        self.assertEqual(self.current(), old_after)
        # The normal durable coordinator now owns the new identity and slot.
        c = SynchronizationCoordinator(self.vault, 1, successor['connection_id'])
        c.observe_scope(successor, '1', self.rows[0])
        t = old['links']['1']['t']; b = expected(t)
        op = c.begin(successor, '1', 'bring_add', t, None, t, b)
        successor['links']['1'] = {'t': t, 'b': b, 'missing': 0}
        c.verified = op; c.save(successor)
        self.assertEqual(_intent(self.vault, successor, '1')['state'], 'completed')
        self.restart(); validate_authority(self.vault)
        await self.confirm(draft, expected_status=409)

    async def test_startup_scrubs_legacy_superseded_rows_and_preserves_owner_and_journal(self):
        self.seed()
        self.complete()
        old = self.current()
        await self.review()
        await self.confirm()
        scrubbed = self.current()
        secrets = {key: old[key] for key in ('tandoor_token', 'bring_email', 'bring_password')}
        legacy = self.vault._encrypt({**scrubbed, **secrets})
        self.vault.db.execute('UPDATE connections SET ciphertext=? WHERE id=?', (legacy, old['connection_id']))
        path = self.vault.directory
        db = self.vault.db
        with patch('selfservice.ledger.validate_authority', side_effect=RuntimeError('Synthetic migration failure')):
            with self.assertRaisesRegex(RuntimeError, 'Synthetic migration failure'):
                Vault(path, instance=self.client.server.app['instance_binding'])
        self.assertEqual(db.execute('SELECT ciphertext FROM connections WHERE id=?', (old['connection_id'],)).fetchone(),
                         (legacy,))
        before = self.raw()
        self.restart()
        after = self.raw()
        self.assertEqual(self.current(), scrubbed)
        for table in before.keys() - {'connections'}:
            self.assertEqual(after[table], before[table])
        self.assertEqual([r[:3] for r in after['connections']], [r[:3] for r in before['connections']])
        self.restart()
        self.assertEqual(self.raw(), after)
        validate_authority(self.vault)
        with self.assertRaisesRegex(ConnectionConflict, 'destination_in_use'):
            self.vault.create_connection(2, {**profile(), 'schema': 2, 'user_id': 2, 'list_id': 8, 'mode': 'own',
                                             'tandoor_url': ui.BASE, 'bring_list_uuid': old['bring_list_uuid']})
        self.no_writes()

    async def test_same_account_and_target_with_changed_password_uses_renewal(self):
        self.seed()
        before = self.raw()
        await self.send('start')
        await self.send('bring', {'email': self.old['bring_email'], 'password': 'new-private-password'})
        response = await self.send('lists', {'bring_uuid': self.old['bring_list_uuid']}, expected_status=409)
        self.assertIn('Use Renew credentials', await response.text())
        self.assertEqual(before, self.raw())
        self.no_writes()

    async def test_archives_are_exact_and_sticky_across_two_successors_and_source_edit(self):
        self.seed(); archived_intent = self.complete('2'); old = self.current()
        old['links']['2']['review_reason'] = 'bring_missing'
        self.vault.save_connection(1, old['connection_id'], old)
        self.vault.resolve_mapping(1, old['connection_id'], old['revision'], '2', local_fingerprint(old),
            {'eligible': True, 'source_state': 'unobserved', 'b': None})
        archived = deepcopy(self.current()['links']['2'])
        draft = await self.review(); self.assertNotIn('2', draft['preview']['selected_ids'])
        await self.confirm()
        first = self.vault.get_connection(1, draft['connection_id'])
        self.assertEqual(first['replacement']['excluded_entry_ids'], ['2'])
        from selfservice.activation import read_activation
        evidence = await read_activation(self.vault, first, self.client.server.app['http'])
        first = self.vault.configure_sources(1, first['connection_id'], first['revision'],
            SourceSelection((7,)), {}, activation=evidence)
        self.assertEqual(first['replacement']['excluded_entry_ids'], ['2'])
        self.old = first
        self.targets.append({'uuid': 'bring-three', 'name': 'Third destination'})
        draft = await self.review(target='bring-three'); await self.confirm()
        self.assertEqual(self.vault.get_connection(1, draft['connection_id'])['replacement']['excluded_entry_ids'], ['2'])
        self.restart(); assignments, _ = validate_authority(self.vault)
        archives = [h for a in assignments.values() for h in a['holders'] if h['archive']]
        self.assertEqual(len(archives), 1); self.assertEqual(archives[0]['retained']['link'], archived)
        archived_owner = self.vault.get_connection(1, archives[0]['connection_id'])
        self.assertEqual(_intent(self.vault, archived_owner, '2'), archived_intent)
        self.no_writes()

    async def test_known_uuid_difference_requires_explicit_approval_and_matching_names_do_not_adopt(self):
        self.seed(); await self.send('start')
        await self.send('bring', {'email': 'new@example.invalid', 'password': 'secret'})
        d = {**self.draft(), 'bring_uuid': 'bring-two'}
        candidate = setup_document(ui.BASE, 1, d)
        self.bring_items[source_item_uuid(candidate, '1')] = {'name': 'Different', 'spec': '', 'status': 'recently'}
        self.bring_items['unmanaged-same-name'] = expected(self.current()['links']['1']['t'])
        await self.send('lists', {'bring_uuid': 'bring-two'})
        self.assertEqual(set(self.draft()['preview']['conflicts']), {'1'})
        self.assertEqual(self.draft()['preview']['equivalent'], 0)
        before = self.raw()
        await self.confirm(expected_status=409)
        self.assertEqual(before, self.raw())
        # A new review has its own reserved identity, then a new exact difference.
        await self.send('start'); await self.send('bring', {'email': 'new@example.invalid', 'password': 'secret'})
        candidate = setup_document(ui.BASE, 1, {**self.draft(), 'bring_uuid': 'bring-two'})
        self.bring_items[source_item_uuid(candidate, '1')] = {'name': 'Different', 'spec': '', 'status': 'recently'}
        await self.send('lists', {'bring_uuid': 'bring-two'})
        draft = self.draft()
        await self.send('activate', {'confirm': 'yes', 'replacement_ack': 'yes', 'reconcile': 'yes'})
        new = self.vault.get_connection(1, draft['connection_id'])
        self.assertFalse(new['reconciliation']['items']['1']['attempted'])
        self.assertLessEqual(new['reconciliation']['deadline'], time.time() + 300)
        self.no_writes()

    async def test_origin_csrf_owner_and_duplicate_destination_inputs(self):
        self.seed(); before = self.raw()
        await self.send('start', data={'csrf': 'forged'}, expected_status=403)
        await self.send('start', headers={'Cookie': 'sessionid=user-one', 'Origin': 'https://foreign.invalid'}, expected_status=403)
        await self.send('start', cookie='user-two', expected_status=404)
        await self.send('start'); await self.send('bring', {'credential_mode': 'reuse', 'credential_source': self.old['connection_id']})
        await self.send('lists', {'bring_uuid': ['bring-one', 'bring-two']}, expected_status=400)
        self.assertEqual(before, self.raw()); self.no_writes()

    async def test_incomplete_and_failed_remote_reads_leave_original_and_history_exact(self):
        self.seed(); draft = await self.review(); before = self.raw()
        self.target.api.get_list.side_effect = TimeoutError()
        await self.confirm(draft, expected_status=503)
        self.assertEqual(before, self.raw()); self.no_writes()

    async def test_change_only_at_original_destination_rejects_confirmation(self):
        from types import SimpleNamespace
        self.seed(); draft = await self.review(); before = self.raw()
        original_snapshot = self.target.api.get_list.side_effect
        async def changed(destination):
            snapshot = await original_snapshot(destination)
            if destination == self.old['bring_list_uuid']:
                snapshot.items.recently.append(SimpleNamespace(uuid='old-only-change', itemId='Historical', specification=''))
            return snapshot
        self.target.api.get_list.side_effect = changed
        await self.confirm(draft, expected_status=409)
        self.assertEqual(before, self.raw()); self.no_writes()

    async def test_second_handle_change_between_evidence_and_transaction_fails_cas(self):
        self.seed(); draft = await self.review(); original_replace = replacement.replace
        other = Vault(self.temp.name)
        def concurrent(*args, **kwargs):
            current = other.get_connection(1, self.old['connection_id'])
            current['links']['1']['missing'] += 1
            other.save_connection(1, current['connection_id'], current)
            return original_replace(*args, **kwargs)
        try:
            with patch.object(replacement, 'replace', side_effect=concurrent):
                await self.confirm(draft, expected_status=409)
            self.assertEqual(len(self.vault.list_connections(1)), 1)
            self.assertNotIn('superseded_by', self.current())
            validate_authority(self.vault); self.no_writes()
        finally:
            other.close()

    async def test_return_to_different_historical_destination_is_explicitly_blocked(self):
        self.seed(); draft = await self.review(); await self.confirm()
        self.old = self.vault.get_connection(1, draft['connection_id'])
        await self.send('start')
        await self.send('bring', {'credential_mode': 'reuse', 'credential_source': self.old['connection_id']})
        before = self.raw()
        await self.send('lists', {'bring_uuid': 'bring-one'}, expected_status=409)
        self.assertEqual(before, self.raw()); self.no_writes()

    async def test_bilingual_preview_hides_secrets_and_contains_effects_and_acknowledgement(self):
        self.seed(); await self.review()
        for language, label in (('en', 'Review destination replacement'), ('de', 'Zielwechsel prüfen')):
            response = await self.client.get('/connections/' + self.old['connection_id'],
                headers={**self.headers(), 'Accept-Language': language})
            body = await response.text(); self.assertEqual(response.status, 200, body)
            self.assertIn(label, body); self.assertIn('name="replacement_ack"', body)
            self.assertIn('/replacement/setup/activate', body)
            self.assertNotIn('private-bring-password', body); self.assertNotIn('private-tandoor-token', body)

    async def test_new_source_overlap_with_another_owner_is_rejected(self):
        self.seed(); draft = await self.review()
        # An independently reviewed disjoint peer develops shared membership
        # after preview. Read-only activation must reject its positive overlap.
        from selfservice.activation import mark_reviewed_owner
        from types import SimpleNamespace
        with self.vault._transaction(): mark_reviewed_owner(self.vault, 1)
        other = self.vault.create_connection(2, {**profile(), 'schema': 2, 'user_id': 2, 'mode': 'shared',
            'tandoor_url': ui.BASE, 'tandoor_token': 'owner-two-token', 'list_id': 8,
            'source_selection': SourceSelection((8,)).document(), 'source_selection_active': True,
            'bring_list_uuid': 'other-target'})
        self.rows[0]['shopping_lists'].append({'id': 8})
        def source(_, cfg):
            return SimpleNamespace(current_user_id=AsyncMock(return_value=2 if cfg.tandoor_token == 'owner-two-token' else 1),
                entries=AsyncMock(side_effect=lambda: self.rows))
        before = self.raw()
        with patch('selfservice.setup.TandoorClient', side_effect=source):
            await self.confirm(draft, expected_status=409)
        self.assertEqual(before, self.raw()); self.no_writes()

    async def test_replacement_completes_with_revoked_disjoint_peer_and_predecessor_diagnostics(self):
        from selfservice.activation import mark_reviewed_owner

        self.seed()
        with self.vault._transaction():
            mark_reviewed_owner(self.vault, 1)
        peer = self.vault.create_connection(2, {**profile(), 'schema': 2, 'user_id': 2, 'mode': 'own',
            'tandoor_url': ui.BASE, 'tandoor_token': 'revoked-fixture-token', 'list_id': 7,
            'bring_list_uuid': 'other-target'})
        revoked = AsyncMock(side_effect=BridgeError('synthetic revoked token'))

        def source(_, cfg):
            if cfg.tandoor_token == peer['tandoor_token']:
                return SimpleNamespace(current_user_id=revoked)
            return self.source

        with patch.object(setup, 'TandoorClient', side_effect=source):
            draft = await self.review()
            old = self.current()
            old.update(last_success=8888, last_error='sync_failed')
            self.vault.save_connection(1, old['connection_id'], old)
            await self.confirm(draft)
        self.assertEqual(self.current()['superseded_by'], draft['connection_id'])
        self.assertEqual(self.current()['last_success'], 8888)
        self.assertEqual(self.vault.get_connection(2, peer['connection_id']), peer)
        revoked.assert_not_awaited()
        validate_authority(self.vault)
        self.no_writes()

    async def test_old_source_editor_disconnect_and_worker_saves_cannot_reactivate_history(self):
        self.seed(); draft = await self.review(); await self.confirm()
        old = self.current()
        with self.assertRaises(ConnectionConflict): self.vault.delete_connection(1, old['connection_id'])
        edited = deepcopy(old); edited.pop('superseded_by')
        with self.assertRaises(ConnectionConflict): self.vault.save_connection(1, old['connection_id'], edited)
        with self.assertRaises(ConnectionConflict):
            self.vault.configure_sources(1, old['connection_id'], old['revision'], SourceSelection((8,)), {})
        new = self.vault.get_connection(1, draft['connection_id'])
        self.vault.delete_connection(1, new['connection_id'], expected_revision=new['revision'])
        self.restart(); self.assertTrue(self.current()['superseded_by'])
        with patch('selfservice.worker.sync_profile', new_callable=AsyncMock) as sync:
            await run_cycle(self.client.server.app)
        sync.assert_not_called()

    async def test_account_change_same_destination_supported_with_fresh_ids_and_no_remote_cleanup(self):
        self.seed(); draft = await self.review(account='new@example.invalid', target='bring-one')
        await self.confirm()
        new = self.vault.get_connection(1, draft['connection_id'])
        self.assertEqual(new['bring_email'], 'new@example.invalid')
        self.assertEqual(new['bring_list_uuid'], self.current()['bring_list_uuid'])
        self.assertFalse(pause_reason(new, self.vault.worker_documents({})))
        self.restart(); self.no_writes()
        self.old = self.vault.get_connection(1, new['connection_id'])
        next_draft = await self.review(account='third@example.invalid', target='bring-one')
        await self.confirm()
        latest = self.vault.get_connection(1, next_draft['connection_id'])
        self.assertFalse(pause_reason(latest, self.vault.worker_documents({})))
        self.restart(); self.no_writes()

    async def test_two_owners_and_unrelated_connection_remain_exact(self):
        self.seed()
        other = self.seed(owner=2, source=8, target='foreign-target', mapped=False)
        before = self.vault.get_connection(2, other['connection_id'])
        await self.review(); await self.confirm()
        self.assertEqual(self.vault.get_connection(2, other['connection_id']), before)
        await self.send('start', cookie='user-two', expected_status=404)
        self.no_writes()


    async def test_destination_collision_blocks_preview_and_preserves_every_row(self):
        self.seed(); self.seed(owner=2, source=8, target='bring-two', mapped=False)
        before = self.raw()
        await self.send('start'); await self.send('bring', {'email': 'new@example.invalid', 'password': 'secret'})
        await self.send('lists', {'bring_uuid': 'bring-two'}, expected_status=409)
        self.assertEqual(before, self.raw()); self.no_writes()

    async def test_pending_and_uncertain_operations_cannot_be_bypassed(self):
        self.seed(); self.complete(uncertain=True)
        before = self.raw()
        await self.send('start', expected_status=409)
        self.assertEqual(before, self.raw()); self.no_writes()

    async def test_new_pending_operation_after_preview_blocks_confirmation(self):
        self.seed(); draft = await self.review(); self.complete(uncertain=True)
        before = self.raw()
        await self.confirm(draft, expected_status=409)
        self.assertEqual(before, self.raw()); self.no_writes()

    async def test_stale_scope_and_both_destination_snapshots_reject_confirmation(self):
        self.seed()
        for change in ('source', 'target', 'local'):
            draft = await self.review()
            if change == 'source': self.rows[0]['amount'] = '123'
            elif change == 'target': self.bring_items['unmanaged'] = {'name': 'Unmanaged', 'spec': '', 'status': 'purchase'}
            else:
                p = self.current(); p['links']['1']['missing'] += 1
                self.vault.save_connection(1, p['connection_id'], p)
            before = self.raw()
            await self.confirm(draft, expected_status=409)
            self.assertEqual(before, self.raw())
        self.no_writes()

    async def test_cancel_expiry_restart_and_session_rebinding_leave_original_exact(self):
        self.seed(); before = self.raw()
        draft = await self.review(); await self.send('cancel')
        await self.confirm(draft, expected_status=409)
        draft = await self.review()
        await self.confirm(draft, cookie='user-one-other-session', expected_status=409)
        self.store.records.clear()
        await self.confirm(draft, expected_status=409)
        draft = await self.review()
        with patch('selfservice.setup.time.monotonic', return_value=draft['deadline'] + 1):
            await self.confirm(draft, expected_status=409)
        self.assertEqual(before, self.raw()); self.no_writes()

    async def test_parallel_confirmations_and_lost_response_commit_only_once(self):
        self.seed(); draft = await self.review()
        results = await asyncio.gather(*(self.client.post('/connections/' + self.old['connection_id'] + '/replacement/setup/activate',
            data={'csrf': ui.csrf_token(self.vault, 'user-one'), 'revision': draft['revision'],
                  'confirm': 'yes', 'replacement_ack': 'yes'}, headers=self.headers(), allow_redirects=False) for _ in range(2)))
        self.assertEqual(sorted(r.status for r in results), [303, 409])
        self.restart(); self.assertEqual(len(self.vault.list_connections(1)), 2)
        await self.confirm(draft, expected_status=409); self.no_writes()

    async def test_commit_failure_rolls_back_ciphertext_history_and_claims(self):
        self.seed(); self.complete(); draft = await self.review(); before = self.raw()
        db = self.vault.db
        class BrokenCommit:
            def __getattr__(self, name): return getattr(db, name)
            def execute(self, sql, *args):
                if sql == 'COMMIT': raise sqlite3.OperationalError('synthetic commit failure')
                return db.execute(sql, *args)
        with patch.object(self.vault, 'db', BrokenCommit()):
            await self.confirm(draft, expected_status=500)
        self.assertEqual(before, self.raw())
        self.restart(); self.assertEqual(len(self.vault.list_connections(1)), 1); self.no_writes()

    async def test_crash_before_and_after_commit_is_all_or_nothing(self):
        self.seed(); self.complete(); draft = await self.review()
        # Fork preserves process-local monotonic evidence. No network runs in child.
        candidate = setup_document(ui.BASE, 1, draft)
        _, evidence = await replacement.preview(self.vault, self.client.server.app['http'], ui.BASE, 1, draft)
        revision = self.current()['revision']
        for boundary in ('before', 'after'):
            pid = os.fork()
            if pid == 0:
                try:
                    self.vault.db.close()
                    child = Vault(self.temp.name)
                    db = child.db
                    class CrashCommit:
                        def __getattr__(self, name): return getattr(db, name)
                        def execute(self, sql, *args):
                            if sql == 'COMMIT':
                                if boundary == 'after': db.execute(sql, *args)
                                os._exit(77)
                            return db.execute(sql, *args)
                    child.db = CrashCommit()
                    replacement.replace(child, 1, candidate, expected_revision=revision, evidence=evidence)
                except BaseException:
                    os._exit(78)
            _, status = os.waitpid(pid, 0)
            self.assertEqual(os.waitstatus_to_exitcode(status), 77)
            self.restart()
            self.assertEqual(len(self.vault.list_connections(1)), 1 if boundary == 'before' else 2)
            validate_authority(self.vault)
        self.no_writes()




class ReplacementWorkerTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = authority_fixtures.AuthorityWorkerTests.asyncSetUp
    asyncTearDown = authority_fixtures.AuthorityWorkerTests.asyncTearDown
    create = authority_fixtures.AuthorityWorkerTests.create
    intents = authority_fixtures.AuthorityWorkerTests.intents
    current = authority_fixtures.AuthorityWorkerTests.current
    restart = authority_fixtures.AuthorityWorkerTests.restart
    cycle = authority_fixtures.AuthorityWorkerTests.cycle

    async def transition(self, *, same_list=False):
        import uuid
        import selfservice.sync as sync
        from selfservice.setup import setup_document
        old = self.current()
        destination = old['bring_list_uuid'] if same_list else 'replacement-list'
        if not same_list: self.items[destination] = {}
        draft = {'connection_id': str(uuid.uuid4()), 'replacing': old['connection_id'], 'connection': old,
            'token': old['tandoor_token'], 'email': 'replacement@example.invalid', 'password': 'replacement-secret',
            'bring_uuid': destination, 'mode': old['mode'], 'source_selection': selection_for(old).document(),
            'excluded_entry_ids': replacement.exclusions(self.vault, old)}
        async def lists(client):
            client.uuid = str(uuid.uuid5(uuid.NAMESPACE_URL, client.cfg.bring_email))
            return [{'uuid': k, 'name': k} for k in self.items]
        with patch('selfservice.setup.TandoorClient', sync.TandoorClient), \
             patch('selfservice.setup.BringClient', sync.BringClient), \
             patch.object(sync.BringClient, 'lists', lists, create=True), \
             patch('selfservice.setup.tandoor_lists', AsyncMock(return_value=[{'id': 7, 'name': 'Source'}, {'id': 8, 'name': 'Shared'}])):
            preview, evidence = await replacement.preview(self.vault, None, old['tandoor_url'], 1, draft)
        self.assertFalse(preview['conflicts'])
        candidate = setup_document(old['tandoor_url'], 1, {**draft, 'preview': preview})
        new = replacement.replace(self.vault, 1, candidate, expected_revision=old['revision'], evidence=evidence)
        self.document = new
        return old, new

    async def test_real_engine_after_replacement_keeps_old_list_and_durable_operations(self):
        await self.cycle()
        old_items = deepcopy(self.items['bring-list'])
        old, new = await self.transition()
        before = len(self.deliveries)
        await self.cycle()
        self.assertEqual(self.items['bring-list'], old_items)
        self.assertEqual(len(self.deliveries), before + 1)
        self.assertEqual(self.current()['links']['1']['b'], expected(old['links']['1']['t']))
        self.assertEqual(next(iter(self.intents().values()))['connection_id'], new['connection_id'])
        self.rows[new['tandoor_token']][0]['checked'] = True
        await self.cycle(); self.restart(); await self.cycle()
        self.assertEqual(self.items['bring-list'], old_items)
        self.assertEqual(self.items['replacement-list'][source_item_uuid(new, '1')]['status'], 'recently')
        validate_authority(self.vault)

    async def test_lost_successor_write_response_never_retries_and_old_stays_paused(self):
        await self.cycle(); old, new = await self.transition()
        self.failure = 'after'; await self.cycle()
        count = len(self.deliveries); self.restart(); self.failure = None
        await self.cycle()
        self.assertEqual(len(self.deliveries), count)
        self.assertEqual(next(iter(self.intents().values()))['state'], 'completed')
        self.assertEqual(self.vault.get_connection(1, old['connection_id'])['links'], old['links'])

    async def test_successor_mapping_can_be_archived_without_losing_ancestor_intent(self):
        await self.cycle(); old, new = await self.transition(); await self.cycle()
        current = self.current(); current['links']['1']['review_reason'] = 'bring_missing'
        self.vault.save_connection(1, current['connection_id'], current)
        self.vault.resolve_mapping(1, current['connection_id'], current['revision'], '1', local_fingerprint(current),
            {'eligible': True, 'source_state': 'unobserved', 'b': None})
        before = len(self.deliveries); self.restart(); await self.cycle()
        self.assertEqual(len(self.deliveries), before)
        self.assertTrue(self.current()['links']['1']['resolved'])
        validate_authority(self.vault)

    async def test_legacy_acquired_holds_reject_replacement_without_rewriting_evidence(self):
        from selfservice.ledger import OwnershipLedger
        from test_ledger import synthetic_snapshot
        old = self.current(); ledger = OwnershipLedger(self.vault)
        snapshots = [synthetic_snapshot(self.vault, old)]
        proposed = ledger.propose(1, old['connection_id'], ['1'], snapshots,
            connection_revision=old['revision'], generation=0)
        ledger.acquire(1, old['connection_id'], proposed.operation_id, snapshots,
            operation_revision=proposed.revision, connection_revision=old['revision'], generation=0)
        before = self.vault.db.execute('SELECT * FROM ownership_claims ORDER BY 1').fetchall()
        with self.assertRaises(ConnectionConflict): replacement.exclusions(self.vault, old)
        self.restart()
        self.assertEqual(self.vault.db.execute('SELECT * FROM ownership_claims ORDER BY 1').fetchall(), before)

    async def test_same_list_account_change_creates_fresh_identity_without_adopting_same_name(self):
        await self.cycle(); old, new = await self.transition(same_list=True)
        original = deepcopy(self.items['bring-list'][source_item_uuid(old, '1')])
        await self.cycle()
        self.assertEqual(len(self.items['bring-list']), 2)
        self.assertEqual(self.items['bring-list'][source_item_uuid(old, '1')], original)
        self.assertEqual(self.items['bring-list'][source_item_uuid(new, '1')], original)
        self.restart(); validate_authority(self.vault)

    async def test_shared_multi_source_and_unassigned_scope_survives_replacement_without_duplicates(self):
        from test_sources import row
        old = self.current()
        self.vault.configure_sources(1, old['connection_id'], old['revision'], SourceSelection((7, 8), True), {})
        self.rows[old['tandoor_token']] = [row(1, [7, 8]), row(2, []), row(3, [8], owner=2)]
        await self.cycle(); original_items = deepcopy(self.items['bring-list'])
        old, new = await self.transition(); await self.cycle()
        self.assertEqual(self.current()['source_selection'], old['source_selection'])
        self.assertEqual(self.current()['mode'], 'shared')
        self.assertEqual(set(self.current()['links']), {'1', '2', '3'})
        self.assertEqual(len(self.items['replacement-list']), 3)
        self.assertEqual(self.items['bring-list'], original_items)

