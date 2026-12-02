"""Owner-bound credential references through the real setup HTTP lifecycle."""
from copy import deepcopy
import logging
from unittest.mock import patch
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import selfservice.setup as flow
from selfservice.activation import read_activation

from bridge.bring import BringAuthenticationError
from bridge.config import BridgeError
import selfservice.__main__ as ui
from selfservice.ledger import pending_intents
from selfservice.setup import credential_sources
from test_connections import state
import test_multi_connection as fixtures


class CredentialReuseTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.MultiConnectionTests.asyncSetUp
    asyncTearDown = fixtures.MultiConnectionTests.asyncTearDown
    idle_worker = fixtures.MultiConnectionTests.idle_worker
    snapshot = fixtures.MultiConnectionTests.snapshot
    headers = fixtures.MultiConnectionTests.headers
    get = fixtures.MultiConnectionTests.get
    existing = fixtures.MultiConnectionTests.existing
    expanded = fixtures.MultiConnectionTests.expanded
    current = fixtures.MultiConnectionTests.current
    installation = fixtures.MultiConnectionTests.installation
    state_rows = fixtures.MultiConnectionTests.state_rows
    request = fixtures.MultiConnectionTests.request
    wizard = fixtures.MultiConnectionTests.wizard

    def draft(self):
        return self.store.get(1, ui.csrf_token(self.vault, 'user-one'))

    async def reuse(self, service, cid, *, status=303):
        return await self.wizard(service, {'credential_mode': 'reuse', 'credential_source': cid}, status=status)

    async def additional(self, uid=1, **changes):
        data = state(uid, **{'schema': 2, 'tandoor_url': ui.BASE, 'list_id': 8,
            'bring_list_uuid': 'another-destination-' + str(uid), 'links': {}, 'mode': 'own',
            'tandoor_token': 'another-private-token', 'bring_email': 'another@example.invalid',
            'bring_password': 'another-private-password', **changes})
        cid = str(uuid.uuid4())
        candidate = {**data, 'connection_id': cid, 'revision': 0}
        def source(_session, cfg):
            return SimpleNamespace(entries=self.source.entries,
                current_user_id=AsyncMock(return_value=uid if cfg.tandoor_token == data['tandoor_token'] else 1))
        with patch.object(flow, 'TandoorClient', side_effect=source):
            evidence = await read_activation(self.vault, candidate, self.client.server.app['http'])
        self.vault.activate_connection(uid, data, cid=cid, evidence=evidence)
        return self.vault.get_connection(uid, cid)

    async def test_one_source_is_default_both_services_and_activation_copies_only_credentials(self):
        before = self.installation()
        old_rows = self.state_rows()
        await self.wizard('start')
        body = await self.get()
        self.assertIn('class="credential-reuse"', body)
        self.assertIn('value="' + before['connection_id'] + '" selected', body)
        self.assertIn('Enter a different Tandoor API token', body)
        await self.reuse('tandoor', before['connection_id'])
        body = await self.get()
        self.assertIn(before['bring_email'], body)
        self.assertIn('value="' + before['connection_id'] + '" selected', body)
        await self.reuse('bring', before['connection_id'])
        self.assertEqual(self.draft()['token'], before['tandoor_token'])
        self.assertEqual(self.draft()['password'], before['bring_password'])
        self.assertEqual(self.state_rows(), old_rows)
        await self.wizard('lists', {'list_id': '8', 'bring_uuid': 'bring-two'})
        await self.wizard('scope', {'mode': 'own'})
        self.assertEqual(self.state_rows(), old_rows)  # Read-only preview.
        candidate = self.draft()
        self.assertNotIn('connection', candidate)
        await self.wizard('activate', {'confirm': 'yes'})
        saved = self.vault.get_connection(1, candidate['connection_id'])
        for field in ('tandoor_token', 'bring_email', 'bring_password'):
            self.assertEqual(saved[field], before[field])
        self.assertEqual(saved['links'], {})
        self.assertEqual(saved['last_error'], '')
        self.assertIsNone(saved['last_success'])
        self.assertNotIn('reconciliation', saved)
        self.assertNotIn('archived', saved)
        self.assertEqual(pending_intents(self.vault, 1, saved['connection_id']), [])
        old = self.vault.get_connection(1, before['connection_id'])
        self.assertEqual(old['links'], before['links'])  # Includes an archived identity.
        for field in ('tandoor_token', 'bring_email', 'bring_password', 'last_error', 'last_success'):
            self.assertEqual(old[field], before[field])
        self.target.api.batch_update_list.assert_not_awaited()

    async def test_independent_reused_tandoor_and_manual_bring(self):
        original = self.installation(); before = self.state_rows()
        await self.wizard('start'); await self.reuse('tandoor', original['connection_id'])
        await self.wizard('bring', {'email': 'different@example.invalid', 'password': 'manual-password'})
        self.assertEqual((self.draft()['token'], self.draft()['email'], self.draft()['password']),
                         (original['tandoor_token'], 'different@example.invalid', 'manual-password'))
        self.assertEqual(self.state_rows(), before)

    async def test_independent_manual_tandoor_and_reused_bring(self):
        original = self.installation(); before = self.state_rows()
        await self.wizard('start'); await self.wizard('tandoor', {'token': 'manual-token'})
        await self.reuse('bring', original['connection_id'])
        self.assertEqual((self.draft()['token'], self.draft()['email'], self.draft()['password']),
                         ('manual-token', original['bring_email'], original['bring_password']))
        self.assertEqual(self.state_rows(), before)

    async def test_multiple_sources_need_selection_and_services_can_use_different_connections(self):
        first = self.installation(); second = await self.additional()
        before = self.state_rows()
        await self.wizard('start')
        body = await self.get()
        self.assertIn('selected disabled', body)
        for document in (first, second):
            self.assertIn('value="' + document['connection_id'] + '"', body)
        await self.reuse('tandoor', '', status=409)
        await self.reuse('tandoor', second['connection_id'])
        body = await self.get()
        for document in (first, second):
            self.assertIn(document['bring_email'], body)
            self.assertIn(document['connection_id'], body)
        await self.reuse('bring', first['connection_id'])
        self.assertEqual(self.draft()['token'], second['tandoor_token'])
        self.assertEqual(self.draft()['password'], first['bring_password'])
        self.assertEqual(self.state_rows(), before)

    async def test_identical_credentials_are_grouped_independently_without_secret_identifiers(self):
        first = self.installation()
        second = await self.additional(tandoor_token=first['tandoor_token'],
            bring_email=first['bring_email'], bring_password=first['bring_password'])
        self.assertEqual(len(credential_sources(self.vault, 1, ui.BASE, 'tandoor')), 1)
        self.assertEqual(len(credential_sources(self.vault, 1, ui.BASE, 'bring')), 1)
        second['bring_password'] = 'new-private-password'
        with patch.object(self.vault, 'list_connections', return_value=[first, second]):
            self.assertEqual(len(credential_sources(self.vault, 1, ui.BASE, 'tandoor')), 1)
            self.assertEqual(len(credential_sources(self.vault, 1, ui.BASE, 'bring')), 2)

    async def test_cross_user_references_rejected_even_for_same_account_label(self):
        first = self.installation()
        foreign = await self.additional(uid=2, bring_email=first['bring_email'])
        before = self.state_rows()
        await self.wizard('start')
        body = await self.get()
        self.assertNotIn(foreign['connection_id'], body)
        with patch.object(ui, 'TandoorClient', side_effect=AssertionError('Must reject before using a token')):
            await self.reuse('tandoor', foreign['connection_id'], status=409)
        self.assertNotIn('token', self.draft())
        await self.reuse('tandoor', first['connection_id'])
        body = await self.get(); self.assertNotIn(foreign['connection_id'], body)
        with patch.object(ui, 'discover', side_effect=AssertionError('Must reject before using Bring credentials')):
            await self.reuse('bring', foreign['connection_id'], status=409)
        self.assertNotIn('password', self.draft())
        self.assertEqual(self.state_rows(), before)

    async def test_first_connection_and_foreign_origin_keep_manual_flow(self):
        await self.additional(uid=2)
        await self.additional(tandoor_url='https://other-tandoor.invalid')
        await self.wizard('start')
        self.assertNotIn('class="credential-reuse"', await self.get())
        await self.wizard('tandoor', {'token': 'manual-token'})
        self.assertNotIn('class="credential-reuse"', await self.get())
        await self.wizard('bring', {'email': 'manual@example.invalid', 'password': 'manual-password'})
        self.assertEqual(self.draft()['step'], 'lists')

    async def test_deleted_source_is_safe_and_can_be_replaced_manually(self):
        first = self.installation()
        await self.wizard('start')
        await self.get()  # Display the reference before deletion.
        self.vault.delete_connection(1, first['connection_id'])
        before = self.state_rows()
        response = await self.reuse('tandoor', first['connection_id'], status=409)
        self.assertIn('no longer available', await response.text())
        await self.wizard('tandoor', {'token': 'manual-token'})
        await self.reuse('bring', first['connection_id'], status=409)
        await self.wizard('bring', {'email': 'manual@example.invalid', 'password': 'manual-password'})
        self.assertEqual(self.state_rows(), before)

    async def test_token_owner_rechecked_and_revoked_tokens_allow_manual_replacement(self):
        first = self.installation(); before = self.state_rows()
        await self.wizard('start')
        self.source.current_user_id.return_value = 2
        await self.reuse('tandoor', first['connection_id'], status=400)
        self.assertNotIn('token', self.draft())
        self.source.current_user_id.side_effect = BridgeError(first['tandoor_token'])
        response = await self.reuse('tandoor', first['connection_id'], status=400)
        self.assertNotIn(first['tandoor_token'], await response.text())
        self.source.current_user_id.side_effect = None
        self.source.current_user_id.return_value = 1
        await self.wizard('tandoor', {'token': 'replacement-token'})
        self.assertEqual(self.draft()['token'], 'replacement-token')
        self.assertEqual(self.state_rows(), before)

    async def test_revoked_bring_credentials_safe_error_no_logs_or_secret_disclosure(self):
        first = self.installation(); before = self.state_rows()
        await self.wizard('start'); await self.reuse('tandoor', first['connection_id'])
        records = []
        class Capture(logging.Handler):
            def emit(self, record): records.append(record.getMessage())
        handler = Capture(); logging.getLogger().addHandler(handler)
        try:
            self.target.lists.side_effect = BringAuthenticationError(first['bring_password'])
            response = await self.reuse('bring', first['connection_id'], status=400)
            body = await response.text()
        finally:
            logging.getLogger().removeHandler(handler)
        for secret in (first['tandoor_token'], first['bring_password']):
            self.assertNotIn(secret, body + '\n'.join(records))
            self.assertNotIn(secret, str(response.url))
            for asset in ('ui.js', 'style.css'):
                result = await self.client.get('/assets/' + asset)
                self.assertNotIn(secret, await result.text())
        self.assertNotIn('password', self.draft())
        self.target.lists.side_effect = lambda: self.targets
        await self.wizard('bring', {'email': 'replacement@example.invalid', 'password': 'replacement-password'})
        self.assertEqual(self.state_rows(), before)

    async def test_reused_draft_is_encrypted_session_bound_cancelled_and_expired(self):
        first = self.installation(); before = self.state_rows()
        for ending in ('cancel', 'expire'):
            await self.wizard('start'); await self.reuse('tandoor', first['connection_id']); await self.reuse('bring', first['connection_id'])
            draft = self.draft()
            ciphertext = self.store.records[1][2]
            for secret in (first['tandoor_token'], first['bring_password']):
                self.assertNotIn(secret.encode(), ciphertext)
                self.assertNotIn(secret, await self.get())
            self.assertIsNone(self.store.get(1, ui.csrf_token(self.vault, 'user-one-other-session')))
            await self.request('/setup/lists', {'revision': draft['revision']}, cookie='user-one-other-session', status=409)
            if ending == 'cancel':
                await self.wizard('cancel')
            else:
                with patch('selfservice.setup.time.monotonic', return_value=draft['deadline'] + 1):
                    self.store.purge()
                await self.request('/setup/lists', {'revision': draft['revision']}, status=409)
            self.assertIsNone(self.draft()); self.assertEqual(self.state_rows(), before)

    async def test_duplicate_destination_and_overlapping_sources_still_rejected(self):
        first = self.installation(); before = self.state_rows()
        for source, destination in [('8', first['bring_list_uuid']), ('7', 'bring-two')]:
            await self.wizard('start'); await self.reuse('tandoor', first['connection_id']); await self.reuse('bring', first['connection_id'])
            await self.wizard('lists', {'list_id': source, 'bring_uuid': destination})
            await self.wizard('scope', {'mode': 'own'}, status=409)
            self.assertEqual(self.state_rows(), before)

    async def test_selected_lists_and_token_are_revalidated_after_reuse(self):
        first = self.installation(); before = self.state_rows()
        for revoked in ('source-list', 'target-list', 'token'):
            await self.wizard('start'); await self.reuse('tandoor', first['connection_id']); await self.reuse('bring', first['connection_id'])
            await self.wizard('lists', {'list_id': '8', 'bring_uuid': 'bring-two'})
            original_sources, original_targets = deepcopy(self.sources), deepcopy(self.targets)
            if revoked == 'source-list': self.sources = [x for x in self.sources if x['id'] != 8]
            if revoked == 'target-list': self.targets = [x for x in self.targets if x['uuid'] != 'bring-two']
            if revoked == 'token': self.source.current_user_id.return_value = 2
            await self.wizard('scope', {'mode': 'own'}, status=400 if revoked == 'token' else 409)
            self.sources, self.targets = original_sources, original_targets
            self.source.current_user_id.return_value = 1
            self.assertEqual(self.state_rows(), before)

    async def test_revocation_between_preview_and_activation_preserves_every_existing_row(self):
        first = self.installation(); before = self.state_rows()
        await self.wizard('start'); await self.reuse('tandoor', first['connection_id']); await self.reuse('bring', first['connection_id'])
        await self.wizard('lists', {'list_id': '8', 'bring_uuid': 'bring-two'})
        await self.wizard('scope', {'mode': 'own'})
        self.target.lists.side_effect = BringAuthenticationError('revoked')
        await self.wizard('activate', {'confirm': 'yes'}, status=400)
        self.assertEqual(self.state_rows(), before)
        self.assertEqual(len(self.vault.list_connections(1)), 1)
        await self.wizard('back', {'target': 'bring'})
        self.target.lists.side_effect = lambda: self.targets
        await self.wizard('bring', {'email': 'replacement@example.invalid', 'password': 'replacement-password'})
        self.assertEqual(self.draft()['step'], 'lists')
