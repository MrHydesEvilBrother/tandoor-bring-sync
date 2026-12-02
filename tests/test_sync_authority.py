"""Production worker, real SQLite, simulated services; no production accounts."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from copy import deepcopy
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from unittest.mock import AsyncMock, patch

from bring_api.types import BringItemOperation
from bridge.tandoor import TandoorClient
from types import SimpleNamespace
from selfservice.coordination import SynchronizationCoordinator
from selfservice.identity import source_item_uuid
from selfservice.ledger import (LedgerError, _decrypt, _identity_key, item_identity,
                                pending_intents, validate_authority)
from selfservice.mapping_review import local_fingerprint
from selfservice.sources import SourceSelection
from selfservice.sync import tandoor_detail
from selfservice.vault import Vault
from selfservice.worker import run_cycle
from test_service import profile, entry
from test_sources import row


def synthetic_http_response(status, payload):
    from multidict import CIMultiDict

    async def body(_):
        yield payload

    return SimpleNamespace(status=status, content_type='application/json', content_length=len(payload),
                           headers=CIMultiDict(), content=SimpleNamespace(iter_chunked=body))


class AuthorityWorkerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.vault = Vault(self.temp.name)
        self.rows = {}; self.items = {}; self.owners = {}; self.deliveries = []
        self.collection_reads = 0
        self.reactivation_names = {}
        self.before_target_read = None
        self.failure = None; self.failure_key = None; self.barrier = None
        test = self
        class Source:
            def __init__(self, session, cfg): self.cfg = cfg
            async def current_user_id(self): return test.owners[self.cfg.tandoor_token]
            async def entries(self):
                test.collection_reads += 1
                return deepcopy(test.rows[self.cfg.tandoor_token])
        class Target:
            def __init__(self, session, cfg): self.cfg = cfg; self.api = self
            async def validate_list(self): pass
            def reactivation_name(self, name):
                return test.reactivation_names.get(name, (name, name))
            async def _call(self, method, *args): return await method(*args)
            async def get_list(self, destination):
                if test.before_target_read is not None:
                    test.before_target_read()
                if test.failure=='verify' and test.deliveries and test.deliveries[-1][2]==str(BringItemOperation.REMOVE):
                    raise TimeoutError('synthetic failed removal verification')
                values = test.items[destination]
                def group(status):
                    return [SimpleNamespace(uuid=k,itemId=v['name'],specification=v['spec'])
                            for k,v in values.items() if v['status']==status]
                return SimpleNamespace(uuid=destination,items=SimpleNamespace(purchase=group('purchase'),recently=group('recently')))
            async def batch_update_list(self, destination, item, action):
                test.assertFalse(test.vault.db.in_transaction)
                operations = [v for v in test.intents().values() if v['state']=='attempted' and v['identity']['bring_uuid']==item['uuid']]
                test.assertEqual(len(operations),1)
                test.assertEqual(operations[0]['identity']['bring_uuid'],item['uuid'])
                test.deliveries.append((destination,item['uuid'],str(action)))
                if test.barrier:
                    entered, release = test.barrier; entered.set(); await release.wait()
                failing = test.failure_key is None or item['uuid'] == source_item_uuid(test.document, test.failure_key)
                if test.failure == 'before' and failing: raise TimeoutError('synthetic lost connection')
                if action == BringItemOperation.REMOVE:
                    test.items[destination].pop(item['uuid'],None)
                else:
                    test.items[destination][item['uuid']]={'name':item['itemId'],'spec':item['spec'],
                        'status':'recently' if action==BringItemOperation.COMPLETE else 'purchase'}
                if test.failure == 'after' and failing: raise TimeoutError('synthetic response lost')
        async def detail(session,cfg,key):
            return next((deepcopy(r) for r in self.rows[cfg.tandoor_token] if str(r['id'])==key),None)
        async def write(session,cfg,key,method,payload=None):
            self.assertFalse(self.vault.db.in_transaction)
            operation=next(v for v in self.intents().values() if v['state']=='attempted')
            self.assertEqual(operation['entry_id'],key)
            self.deliveries.append((cfg.tandoor_token,key,method))
            if self.failure=='before': raise TimeoutError('synthetic lost connection')
            if method=='DELETE':
                self.rows[cfg.tandoor_token]=[r for r in self.rows[cfg.tandoor_token] if str(r['id'])!=key]
            else:
                for r in self.rows[cfg.tandoor_token]:
                    if str(r['id'])==key:r.update(payload)
            if self.failure=='after': raise TimeoutError('synthetic lost response')
        self.patches=[patch('selfservice.sync.TandoorClient',Source),patch('selfservice.sync.BringClient',Target),
            patch('selfservice.sync.tandoor_detail',side_effect=detail),patch('selfservice.sync.tandoor_write',side_effect=write),
            patch('selfservice.sync.reconciliation_source_access',return_value=True)]
        for p in self.patches:p.start()
        self.app={'vault':self.vault,'connection_locks':{},'locks':{},'http':None}
        self.document=self.create()

    async def asyncTearDown(self):
        for p in reversed(self.patches):p.stop()
        self.vault.close();self.temp.cleanup()

    def create(self, owner=1, source=7, destination='bring-list', expanded=False, mode='shared', auto_delete=False, origin=None):
        d=profile();d.update(schema=2,user_id=owner,list_id=source,bring_list_uuid=destination,mode=mode,
            tandoor_token='synthetic-'+str(owner),links={})
        if expanded:d.update(source_selection=SourceSelection((source,),True).document(),source_selection_active=True,source_config_revision=1)
        if origin:d['tandoor_url']=origin
        if auto_delete:d['auto_tandoor_delete']=True
        d=self.vault.create_connection(owner,d)
        self.rows[d['tandoor_token']]=[row(1,[source],owner=owner)]
        self.owners[d['tandoor_token']]=owner;self.items[destination]={}
        return d

    def intents(self):
        return {index:_decrypt(self.vault,raw) for index,_,_,raw in self.vault.db.execute('SELECT * FROM sync_intents')}

    def current(self):return self.vault.get_connection(1,self.document['connection_id'])

    def restart(self):
        self.vault.close();self.vault=Vault(self.temp.name);self.app['vault']=self.vault

    async def cycle(self):await run_cycle(self.app)

    async def suppress(self, *, archived=False, opt_in=False):
        if archived or opt_in:
            self.vault.delete_connection(1, self.document['connection_id'])
            self.document = self.create(expanded=True, auto_delete=opt_in)
        await self.cycle()
        original = source_item_uuid(self.current(), '1')
        self.items['bring-list'].pop(original)
        await self.cycle()
        if archived:
            document = self.current()
            self.vault.resolve_mapping(1, document['connection_id'], document['revision'], '1',
                local_fingerprint(document), {'eligible': True, 'source_state': 'selected', 'b': None})
        return original, self.rows[self.document['tandoor_token']][0]

    def reactivation_history(self):
        document = self.current()
        identity = _identity_key(self.vault, item_identity(document, '1'))
        assignments, _ = validate_authority(self.vault)
        return assignments[identity]['holders'][0]['retained'].get('reactivations', [])

    async def test_missing_item_reactivates_on_quantity_unit_and_name_and_never_reuses_uuid(self):
        old, source = await self.suppress(opt_in=True)
        with self.subTest('formatting and restart'):
            source['amount'] = '2.00'
            source['unit']['name'] = ' l '
            self.restart()
            await self.cycle()
            self.assertEqual(len(self.deliveries), 1)
            self.assertEqual(self.current()['last_error'], '')
        used = {old}
        for field, change in [('amount', '3.5'), ('unit', {'name': 'bottles'}), ('food', {'name': 'Oat milk'})]:
            with self.subTest(field=field):
                source[field] = change
                await self.cycle()
                document = self.current()
                active = source_item_uuid(document, '1')
                self.assertNotIn(active, used)
                self.assertEqual(uuid.UUID(active).version, 4)
                self.assertEqual(set(self.items['bring-list']), {active})
                self.assertNotIn('suppression', document['links']['1'])
                self.assertEqual(document['last_error'], '')
                used.add(active)
                self.items['bring-list'].pop(active)
                await self.cycle()
                self.restart()
                await self.cycle()
                self.assertEqual(self.items['bring-list'], {})
        self.assertEqual(len(self.deliveries), 4)
        self.assertEqual(len(self.reactivation_history()), 3)
        self.assertEqual(self.reactivation_history()[0]['previous_uuid'], old)

    async def test_archived_observed_check_and_same_id_reopen_resume_and_keep_exact_archive(self):
        old, source = await self.suppress(archived=True)
        archived = deepcopy(self.current()['links']['1']['resolved'])
        source['checked'] = True
        await self.cycle()
        self.assertTrue(self.current()['links']['1']['suppression']['seen_checked'])
        self.assertEqual(len(self.deliveries), 1)
        self.restart()
        source['checked'] = False
        await self.cycle()
        current = self.current()
        fresh = source_item_uuid(current, '1')
        self.assertNotEqual(fresh, old)
        self.assertEqual(self.reactivation_history()[0]['link']['resolved'], archived)
        self.assertEqual(self.reactivation_history()[0]['completed_intent']['state'], 'completed')
        self.items['bring-list'][fresh]['status'] = 'recently'
        await self.cycle()
        self.assertTrue(source['checked'])
        self.assertEqual(self.deliveries[-1][2], 'PATCH')

    async def test_target_reappearance_and_locale_name_collision_hold_without_adoption(self):
        old, source = await self.suppress()
        target = self.items['bring-list']
        self.reactivation_names = {'Milk': ('Milch', 'Milk'), 'Milch': ('Milch', 'Milk')}
        target['unrelated'] = {'name': 'Milch', 'spec': 'another item', 'status': 'recently'}
        source['amount'] = 4
        await self.cycle()
        self.assertEqual(self.current()['links']['1']['suppression']['blocked'], 'name_collision')
        self.assertEqual(len(self.deliveries), 1)
        target[old] = deepcopy(self.current()['links']['1']['b'])
        await self.cycle()
        self.assertEqual(self.current()['links']['1']['suppression']['blocked'], 'target_present')
        target.clear()
        await self.cycle()
        self.assertEqual(len(self.deliveries), 1)
        self.assertEqual(self.current()['links']['1']['suppression']['baseline']['amount'], '4')
        source['amount'] = 5
        await self.cycle()
        self.assertEqual(len(self.deliveries), 2)

    async def test_historical_target_reappearance_reseeds_unchanged_suppression(self):
        original, source = await self.suppress()
        source['amount'] = 3
        await self.cycle()
        successor = source_item_uuid(self.current(), '1')
        self.assertNotEqual(successor, original)
        target = self.items['bring-list']
        target.pop(successor)
        await self.cycle()

        target[original] = {'name': 'Milk', 'spec': '2 l', 'status': 'recently'}
        await self.cycle()  # Tandoor is still unchanged while the original UUID is visible.
        self.assertEqual(len(self.deliveries), 2)
        self.restart()

        target.pop(original)
        source['amount'] = 4
        await self.cycle()  # The disappearance and edit were first seen together.
        self.assertEqual(len(self.deliveries), 2)
        self.assertEqual(target, {})
        self.assertEqual(self.current()['links']['1']['suppression']['baseline']['amount'], '4')

        source['amount'] = 5
        await self.cycle()
        [active] = target
        self.assertNotIn(active, (original, successor))
        self.assertEqual(target[active]['spec'], '5 l')

    async def test_candidate_uuid_collision_does_not_overwrite_other_item(self):
        _, source = await self.suppress()
        target = self.items['bring-list']
        collision = str(uuid.uuid4())
        target[collision.upper()] = {'name': 'Bread', 'spec': '', 'status': 'purchase'}
        source['amount'] = 4
        with patch('selfservice.sync.uuid.uuid4', return_value=uuid.UUID(collision)):
            await self.cycle()
        self.assertEqual(target, {collision.upper(): {'name': 'Bread', 'spec': '', 'status': 'purchase'}})
        self.assertEqual(len(self.deliveries), 1)
        self.assertEqual(self.current()['links']['1']['suppression']['blocked'], 'target_present')

    async def test_reactivation_response_loss_verifies_same_fresh_uuid_after_restart(self):
        old, source = await self.suppress(archived=True)
        source['amount'] = 4
        self.failure = 'after'
        await self.cycle()
        [pending] = pending_intents(self.vault, 1, self.document['connection_id'])
        candidate = pending['identity']['bring_uuid']
        self.assertEqual(pending['state'], 'uncertain')
        self.assertEqual(source_item_uuid(self.current(), '1'), old)
        self.assertIn('resolved', self.current()['links']['1'])
        self.assertEqual(set(self.items['bring-list']), {candidate})
        self.failure = None
        self.restart()
        await self.cycle()
        self.assertEqual(len(self.deliveries), 2)
        self.assertEqual(source_item_uuid(self.current(), '1'), candidate)
        self.assertFalse(pending_intents(self.vault, 1, self.document['connection_id']))

    async def test_reactivation_absent_after_uncertain_write_does_not_retry_or_block_other_items(self):
        old, source = await self.suppress()
        source['amount'] = 4
        self.failure = 'before'
        await self.cycle()
        self.failure = None
        self.restart()
        self.rows[self.document['tandoor_token']].append(row(2, [7]))
        source['amount'] = 5
        await self.cycle()
        self.assertEqual(source_item_uuid(self.current(), '1'), old)
        [pending] = pending_intents(self.vault, 1, self.document['connection_id'])
        self.assertEqual(pending['kind'], 'bring_reactivate')
        self.assertEqual(len(self.deliveries), 3)
        self.assertEqual(self.current()['last_error'], 'operation_uncertain')
        self.assertNotIn(pending['identity']['bring_uuid'], self.items['bring-list'])
        self.assertIn(source_item_uuid(self.current(), '2'), self.items['bring-list'])

    async def test_reactivation_rechecks_open_source_and_target_before_attempt(self):
        old, source = await self.suppress()
        source['amount'] = 4
        calls = 0

        def close_source_during_poll():
            nonlocal calls
            calls += 1
            if calls == 1:
                source['checked'] = True

        self.before_target_read = close_source_during_poll
        await self.cycle()
        self.assertEqual(len(self.deliveries), 1)
        self.assertFalse(pending_intents(self.vault, 1, self.document['connection_id']))
        self.before_target_read = None
        await self.cycle()
        source['checked'] = False
        calls = 0

        def restore_target_during_preflight():
            nonlocal calls
            calls += 1
            if calls == 2:
                self.items['bring-list'][old] = deepcopy(self.current()['links']['1']['b'])

        self.before_target_read = restore_target_during_preflight
        await self.cycle()
        self.assertEqual(len(self.deliveries), 1)
        self.assertEqual(set(self.items['bring-list']), {old})
        self.assertFalse(pending_intents(self.vault, 1, self.document['connection_id']))

    async def test_observed_scope_exit_and_access_loss_discard_older_edit_proof(self):
        _, source = await self.suppress(opt_in=True)
        source['shopping_lists'] = [{'id': 9}]
        source['amount'] = 4
        await self.cycle()
        source['shopping_lists'] = [{'id': 7}]
        await self.cycle()
        self.assertEqual(len(self.deliveries), 1)
        self.assertEqual(self.current()['links']['1']['suppression']['baseline']['amount'], '4')
        self.owners[self.document['tandoor_token']] = 2
        source['amount'] = 5
        await self.cycle()
        self.owners[self.document['tandoor_token']] = 1
        await self.cycle()
        self.assertEqual(len(self.deliveries), 1)
        self.assertEqual(self.current()['links']['1']['suppression']['baseline']['amount'], '5')
        source['amount'] = 6
        await self.cycle()
        self.assertEqual(len(self.deliveries), 2)

    async def test_reused_source_id_with_changed_creation_marker_stays_in_review(self):
        self.rows[self.document['tandoor_token']][0]['created_at'] = '2026-11-24T12:00:00Z'
        _, source = await self.suppress()
        source.update(created_at='2026-11-25T12:00:00+00:00', amount=3)
        await self.cycle()
        self.assertEqual(self.current()['links']['1']['suppression']['blocked'], 'source_identity')
        self.assertEqual(self.current()['last_error'], 'sync_warning')
        self.assertEqual(len(self.deliveries), 1)

    async def test_unresolved_bridge_check_is_never_evidence_of_reopening(self):
        await self.cycle()
        old = source_item_uuid(self.current(), '1')
        self.items['bring-list'][old]['status'] = 'recently'
        self.failure = 'after'
        await self.cycle()
        source = self.rows[self.document['tandoor_token']][0]
        self.assertTrue(source['checked'])
        self.items['bring-list'].clear()
        self.failure = None
        self.restart()
        await self.cycle()
        source['checked'] = False
        await self.cycle()
        self.assertEqual([op['kind'] for op in pending_intents(self.vault, 1, self.document['connection_id'])],
                         ['tandoor_patch'])
        self.assertEqual(len(self.deliveries), 2)
        self.assertFalse(self.items['bring-list'])

    async def test_reactivation_completed_local_commit_rolls_back_and_recovers_read_only(self):
        old, source = await self.suppress(archived=True)
        source['amount'] = '3'
        from selfservice import ledger
        finish = ledger.finish_intent

        def interrupt(vault, document, operation, *, uncertain=False):
            if operation['kind'] == 'bring_reactivate' and not uncertain:
                raise sqlite3.OperationalError('synthetic completion failure after projecting new assignment')
            return finish(vault, document, operation, uncertain=uncertain)

        with patch.object(ledger, 'finish_intent', side_effect=interrupt):
            await self.cycle()
        self.assertEqual(source_item_uuid(self.current(), '1'), old)
        self.assertIn('resolved', self.current()['links']['1'])
        [operation] = pending_intents(self.vault, 1, self.document['connection_id'])
        self.assertIn(operation['identity']['bring_uuid'], self.items['bring-list'])
        self.restart()
        await self.cycle()
        self.assertEqual(source_item_uuid(self.current(), '1'), operation['identity']['bring_uuid'])
        self.assertEqual(len(self.deliveries), 2)

    async def test_single_item_history_capacity_holds_without_overwriting_history(self):
        _, source = await self.suppress()
        source['amount'] = 3
        await self.cycle()
        active = source_item_uuid(self.current(), '1')
        history = self.reactivation_history()
        self.items['bring-list'].clear()
        await self.cycle()
        source['amount'] = 4
        with patch('selfservice.ledger.MAX_REACTIVATIONS', 1):
            await self.cycle()
        self.assertEqual(self.reactivation_history(), history)
        self.assertEqual(source_item_uuid(self.current(), '1'), active)
        self.assertEqual(self.current()['links']['1']['suppression']['blocked'], 'capacity')
        self.assertEqual(len(self.deliveries), 2)

    async def test_forward_removal_after_reactivation_uses_only_current_uuid(self):
        old, source = await self.suppress(opt_in=True)
        source['amount'] = 3
        await self.cycle()
        active = source_item_uuid(self.current(), '1')
        self.assertNotEqual(active, old)
        self.items['bring-list'][old] = {'name': 'old history', 'spec': '', 'status': 'recently'}
        self.rows[self.document['tandoor_token']].clear()
        now = time.time()
        with patch('selfservice.sync.time.time', return_value=now):
            await self.cycle()
        with patch('selfservice.sync.time.time', return_value=now + 601):
            await self.cycle()
        self.assertEqual(self.deliveries[-1], ('bring-list', active, str(BringItemOperation.REMOVE)))
        self.assertEqual(set(self.items['bring-list']), {old})
        self.restart()
        self.assertNotIn('1', self.current()['links'])
        self.assertEqual(source_item_uuid(self.current(), '1'), active)

    async def test_two_handles_cannot_prepare_competing_reactivation_uuids(self):
        _, source = await self.suppress()
        source['amount'] = 3
        document = self.current()
        barrier = threading.Barrier(2)
        from selfservice.reactivation import source_evidence
        from selfservice.sync import snapshot_entry
        from selfservice.reconciliation import expected
        t = snapshot_entry(source)

        def attempt(_):
            vault = Vault(self.temp.name)
            try:
                candidate = deepcopy(document)
                owner = SynchronizationCoordinator(vault, 1, document['connection_id'])
                owner.observe_scope(candidate, '1', source)
                barrier.wait(timeout=10)
                try:
                    return owner.begin(candidate, '1', 'bring_reactivate', t, None, t, expected(t),
                        reactivation={'uuid': str(uuid.uuid4()), 'source': source_evidence(source), 'manual': False})
                except LedgerError:
                    return None
            finally:
                vault.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = await asyncio.to_thread(lambda: list(pool.map(attempt, range(2))))
        [attempted] = [result for result in results if result is not None]
        self.assertEqual(pending_intents(self.vault, 1, document['connection_id']), [attempted])
        self.restart()
        await self.cycle()
        self.assertEqual(len(self.deliveries), 1)
        self.assertEqual(self.current()['last_error'], 'operation_uncertain')

    async def test_overlapping_connection_cannot_acquire_a_reactivated_source(self):
        old, source = await self.suppress()
        source['amount'] = 3
        second = self.create(owner=2, source=8, destination='other')
        self.rows[second['tandoor_token']] = [{**row(1, [7, 8]), 'amount': 3}, row(2, [8], owner=2)]
        await self.cycle()
        current = self.current()
        self.assertNotEqual(source_item_uuid(current, '1'), old)
        assignment = validate_authority(self.vault)[0][_identity_key(self.vault, item_identity(current, '1'))]
        self.assertEqual([holder['connection_id'] for holder in assignment['holders']], [current['connection_id']])
        self.assertFalse(self.items['other'])
        self.rows[second['tandoor_token']].pop(0)
        await self.cycle()
        self.assertEqual(set(self.items['other']), {source_item_uuid(second, '2')})

    async def test_many_operations_share_destination_and_preserve_exact_identities(self):
        await self.cycle()
        identifier=source_item_uuid(self.document,'1')
        first=next(iter(self.intents().values()))
        self.assertEqual(first['state'],'completed')
        for checked in (True,False):
            self.rows[self.document['tandoor_token']][0]['checked']=checked
            await self.cycle()
            self.assertEqual(self.items['bring-list'][identifier]['status'],'recently' if checked else 'purchase')
        self.rows[self.document['tandoor_token']].append(row(2,[7,8]))
        await self.cycle()
        self.assertEqual(len(self.items['bring-list']),2)
        self.assertEqual(len(self.intents()),2)
        current=next(v for v in self.intents().values() if v['entry_id']=='1')
        self.assertNotEqual(current['operation_id'],first['operation_id'])
        self.assertTrue(current['previous_digest'])
        self.assertEqual(len(validate_authority(self.vault)[0]),3) # one destination, two entries
        self.assertEqual(set(self.current()['links']),{'1','2'})
        self.assertEqual(self.current()['tandoor_token'],self.document['tandoor_token'])
        self.assertEqual(self.current()['bring_password'],self.document['bring_password'])

    async def test_bring_checked_and_reopened_are_verified_before_baseline_commit(self):
        await self.cycle();identifier=source_item_uuid(self.document,'1')
        for status in ('recently','purchase'):
            self.items['bring-list'][identifier]['status']=status
            await self.cycle()
            self.assertEqual(self.rows[self.document['tandoor_token']][0]['checked'],status=='recently')
            self.assertEqual(self.current()['links']['1']['b']['status'],status)
            self.assertEqual(next(iter(self.intents().values()))['state'],'completed')
        self.assertEqual([d[2] for d in self.deliveries].count('PATCH'),2)

    async def test_expanded_named_and_unassigned_sources_keep_archives_and_never_delete(self):
        self.vault.delete_connection(1,self.document['connection_id'])
        self.document=self.create(expanded=True)
        self.rows[self.document['tandoor_token']]=[row(1,[7,8]),row(2,[])]
        await self.cycle();before=deepcopy(self.current())
        d=self.current();d['links']['1']['review_reason']='bring_missing';self.vault.save_connection(1,d['connection_id'],d)
        self.vault.resolve_mapping(1,d['connection_id'],d['revision'],'1',local_fingerprint(d),
            {'eligible':True,'source_state':'unobserved','b':None})
        archived=deepcopy(self.current()['links']['1']['resolved'])
        count=len(self.deliveries)
        token = self.document['tandoor_token']
        self.rows[token] = []
        self.items['bring-list'].clear()
        now = time.time()
        with patch('selfservice.sync.tandoor_detail', return_value=None) as detail:
            with patch('selfservice.sync.time.time', return_value=now):
                await self.cycle()
            self.restart()
            self.rows[token] = [row(1, [7, 8])]
            with patch('selfservice.sync.time.time', return_value=now + 60):
                await self.cycle()
            self.assertEqual([call.args[-1] for call in detail.await_args_list], ['1', '2'])
        self.assertTrue(self.current()['links']['1']['resolved_visible'])
        self.assertNotIn('1', self.current()['detail_probe_backoff'])
        self.assertEqual(len(self.deliveries),count)
        self.assertEqual(self.current()['links']['1']['resolved'],archived)
        self.assertEqual(set(self.current()['links']),set(before['links']))
        self.assertEqual(source_item_uuid(before,'1'),source_item_uuid(self.current(),'1'))

    async def prepare_deletion_review(self, enabled=False):
        # Replace only the unused initial fixture; retained identities are never erased.
        self.vault.delete_connection(1,self.document['connection_id'])
        self.document=self.create(expanded=True,mode='own',auto_delete=enabled)
        d=self.current()
        self.document=self.vault.configure_sources(1,d['connection_id'],d['revision'],
            SourceSelection((7,8),True),{'7':'Weekly','8':'Weekend'})
        await self.cycle()
        return deepcopy(self.current()), deepcopy(self.intents()), len(self.deliveries)

    async def test_routine_404_stops_at_24_hours_and_survives_restarts(self):
        before, intents, writes = await self.prepare_deletion_review()
        self.rows[before['tandoor_token']] = []
        now = time.time()
        calls = []
        expected = (0, 120, 360, 840, 1800, 3720, 7560, 15240, 30600, 61320)
        cutoff = 24 * 3600
        cycles = sorted(set(expected) | {offset - 60 for offset in expected[1:]} |
                        {60, cutoff - 60, cutoff, cutoff + 60, 7 * cutoff, 30 * cutoff})
        reads_before = self.collection_reads

        async def missing(*args):
            calls.append((round(time.time() - now), args[-1]))
            return None

        with patch('selfservice.sync.tandoor_detail', side_effect=missing):
            for offset in cycles:
                if offset in (60, cutoff, cutoff + 60):
                    self.restart()
                with patch('selfservice.sync.time.time', return_value=now + offset):
                    await self.cycle()
                if offset >= cutoff:
                    self.assertIsNone(self.current()['detail_probe_backoff']['1']['delay'])

        self.assertEqual(calls, [(offset, '1') for offset in expected])
        self.assertEqual(self.collection_reads - reads_before, len(cycles))
        saved = self.current()
        self.assertEqual(saved['detail_probe_backoff'], {
            '1': {'missing_since': now, 'checked_at': now + expected[-1], 'delay': None}})
        self.assertEqual(saved['links']['1']['source_state'], 'unobserved')
        self.assertEqual(saved['links']['1']['t'], before['links']['1']['t'])
        self.assertEqual(saved['links']['1']['b'], before['links']['1']['b'])
        self.assertNotIn('deletion_candidate', saved['links']['1'])
        self.assertEqual(saved.get('activity', []), [])
        self.assertEqual(self.intents(), intents)
        self.assertEqual(len(self.deliveries), writes)
        without_backoff = {k: v for k, v in saved.items() if k != 'detail_probe_backoff'}
        self.assertEqual(local_fingerprint(saved), local_fingerprint(without_backoff))

    async def test_old_missing_entries_add_no_detail_traffic_for_new_absences(self):
        before, _, _ = await self.prepare_deletion_review()
        token = before['tandoor_token']
        self.rows[token] = [row(key, [7]) for key in range(1, 13)]
        await self.cycle()
        now = time.time()
        day = 24 * 3600
        with patch('selfservice.sync.tandoor_detail', return_value=None) as detail:
            for index in range(4):
                first_visible = 4 * (index + 1) + 1
                self.rows[token] = [r for r in self.rows[token] if r['id'] >= first_visible]
                with patch('selfservice.sync.time.time', return_value=now + index * day):
                    await self.cycle()
                new_missing = range(first_visible - 4, min(first_visible, 13))
                self.assertEqual([c.args[-1] for c in detail.await_args_list],
                                 [str(key) for key in new_missing])
                detail.reset_mock()
        saved = self.current()
        self.assertEqual(set(saved['links']), {str(key) for key in range(1, 13)})
        self.assertTrue(all(probe['delay'] is None for probe in saved['detail_probe_backoff'].values()))

    async def test_inactive_entries_reappear_or_exit_scope_without_a_routine_probe(self):
        before, _, writes = await self.prepare_deletion_review()
        token = before['tandoor_token']
        now = time.time()
        for index, (visible, state) in enumerate([
                (row(1, [99]), 'outside_sources'),
                (row(1, [7], owner=2), 'owner_out_of_scope'),
                (row(1, [7, 8]), None)]):
            with self.subTest(state=state):
                started = now + index * 2 * 86400
                self.rows[token] = []
                with patch('selfservice.sync.tandoor_detail', return_value=None) as detail:
                    with patch('selfservice.sync.time.time', return_value=started):
                        await self.cycle()
                    self.assertEqual(detail.await_count, 1)
                    self.assertEqual(self.current()['detail_probe_backoff']['1']['delay'], 120)
                    with patch('selfservice.sync.time.time', return_value=started + 86400):
                        await self.cycle()
                    self.assertIsNone(self.current()['detail_probe_backoff']['1']['delay'])
                    self.restart()
                    self.rows[token] = [visible]
                    with patch('selfservice.sync.time.time', return_value=started + 86460):
                        await self.cycle()
                    self.assertEqual(detail.await_count, 1)
                saved = self.current()
                self.assertNotIn('detail_probe_backoff', saved)
                self.assertEqual(saved['links']['1'].get('source_state'), state)
        self.assertEqual(len(self.deliveries), writes)

    async def test_source_edit_and_lost_access_reopen_inactive_entries(self):
        before, _, writes = await self.prepare_deletion_review()
        self.rows[before['tandoor_token']] = []
        now = time.time()
        day = 24 * 3600
        with patch('selfservice.sync.tandoor_detail', return_value=None) as detail:
            for offset in (0, day):
                with patch('selfservice.sync.time.time', return_value=now + offset):
                    await self.cycle()
            self.assertIsNone(self.current()['detail_probe_backoff']['1']['delay'])
            saved = self.current()
            self.vault.configure_sources(1, saved['connection_id'], saved['revision'],
                                         SourceSelection((7, 8), True), {'7': 'Renamed', '8': 'Weekend'})
            self.assertEqual(self.current()['detail_probe_backoff'], saved['detail_probe_backoff'])
            saved = self.current()
            self.vault.configure_sources(1, saved['connection_id'], saved['revision'],
                                         SourceSelection((7,), True), {'7': 'Renamed'})
            self.assertNotIn('detail_probe_backoff', self.current())
            for offset in (day + 60, 2 * day + 60):
                with patch('selfservice.sync.time.time', return_value=now + offset):
                    await self.cycle()
            self.assertIsNone(self.current()['detail_probe_backoff']['1']['delay'])
            with patch('selfservice.sync.reconciliation_source_access', return_value=False):
                await self.cycle()
            self.assertNotIn('detail_probe_backoff', self.current())
            self.assertEqual(self.current()['last_error'], 'sync_failed')
            self.restart()
            with patch('selfservice.sync.time.time', return_value=now + 2 * day + 120):
                await self.cycle()
            self.assertEqual(detail.await_count, 3)
            self.assertEqual(self.current()['detail_probe_backoff']['1']['delay'], 120)
        self.assertEqual(len(self.deliveries), writes)

    async def test_collection_forbidden_reopens_inactive_entries_but_outage_does_not(self):
        await self.cycle()
        self.rows[self.document['tandoor_token']] = []
        now = time.time()
        status = 503

        @asynccontextmanager
        async def get(*args, **kwargs):
            yield synthetic_http_response(status, b'[]')

        # Use the production collection client for the HTTP status distinction.
        source = TandoorClient(SimpleNamespace(get=get), SimpleNamespace(tandoor_url='https://tandoor.invalid',
                               tandoor_auth_scheme='Bearer', tandoor_token='fixture'))
        source.current_user_id = AsyncMock(return_value=1)
        with patch('selfservice.sync.tandoor_detail', return_value=None) as detail:
            for offset in (0, 86400):
                with patch('selfservice.sync.time.time', return_value=now + offset):
                    await self.cycle()
            state = self.current()['detail_probe_backoff']
            self.assertIsNone(state['1']['delay'])
            with patch('selfservice.sync.TandoorClient', return_value=source):
                await self.cycle()
                self.assertEqual(self.current()['detail_probe_backoff'], state)
                status = 403
                await self.cycle()
                self.assertNotIn('detail_probe_backoff', self.current())
                self.restart()
                status = 200
                await self.cycle()
            self.assertEqual(detail.await_count, 2)

    async def test_legacy_retry_record_expires_from_last_known_404(self):
        await self.cycle()
        self.rows[self.document['tandoor_token']] = []
        now = time.time()
        saved = self.current()
        saved['detail_probe_backoff'] = {'1': {'checked_at': now, 'delay': 900}}
        self.vault.save_connection(1, saved['connection_id'], saved)
        self.restart()
        with patch('selfservice.sync.tandoor_detail', return_value=None) as detail:
            with patch('selfservice.sync.time.time', return_value=now + 899):
                await self.cycle()
            with patch('selfservice.sync.time.time', return_value=now + 86400):
                await self.cycle()
            detail.assert_not_awaited()
        self.assertEqual(self.current()['detail_probe_backoff'], {
            '1': {'missing_since': now, 'checked_at': now, 'delay': None}})

    async def test_detail_errors_do_not_reset_known_absence_in_legacy_connection(self):
        await self.cycle()
        self.rows[self.document['tandoor_token']] = []
        now = time.time()
        writes = len(self.deliveries)
        status = 404
        requests = []

        @asynccontextmanager
        async def get(url, **kwargs):
            requests.append(url)
            yield synthetic_http_response(status, b'null')

        self.app['http'] = SimpleNamespace(get=get)
        with patch('selfservice.sync.tandoor_detail', tandoor_detail):
            with patch('selfservice.sync.time.time', return_value=now):
                await self.cycle()
            self.restart()
            with patch('selfservice.sync.time.time', return_value=now + 60):
                await self.cycle()
            self.assertEqual(len(requests), 1)
            for offset, code in ((120, 503), (360, 403), (840, 200)):
                status = code  # A successful HTTP response with JSON null is malformed.
                with patch('selfservice.sync.time.time', return_value=now + offset):
                    await self.cycle()
                self.assertEqual(self.current()['detail_probe_backoff']['1']['missing_since'], now)
                self.assertEqual(self.current()['last_error'], 'sync_failed')
            status = 404
            for offset in (900, 86400, 172800):
                with patch('selfservice.sync.time.time', return_value=now + offset):
                    await self.cycle()
        self.assertEqual(requests, [self.document['tandoor_url'] + '/api/shopping-list-entry/1/'] * 4)
        self.assertIsNone(self.current()['detail_probe_backoff']['1']['delay'])
        self.assertEqual(len(self.deliveries), writes)

    async def test_unrelated_detail_failure_preserves_other_entries_backoff(self):
        token = self.document['tandoor_token']
        self.rows[token].append(row(2, [7]))
        await self.cycle()
        self.rows[token] = []
        now = time.time()

        async def detail_result(session, config, key):
            if key == '2':
                raise TimeoutError
            return None

        with patch('selfservice.sync.tandoor_detail', side_effect=detail_result) as detail:
            for offset in (0, 60, 120, 180, 86400, 172800):
                with patch('selfservice.sync.time.time', return_value=now + offset):
                    await self.cycle()
            self.assertEqual([call.args[-1] for call in detail.await_args_list], ['1', '2', '1', '2'])
        saved = self.current()
        self.assertEqual(saved['detail_probe_backoff'], {
            key: {'missing_since': now, 'checked_at': now + 120, 'delay': None} for key in ('1', '2')})
        self.assertIn('sync_failed', [event['event'] for event in saved['activity']])

    async def test_due_probe_recovers_completed_item_omitted_from_collection(self):
        before, _, writes = await self.prepare_deletion_review()
        self.rows[before['tandoor_token']] = []
        now = time.time()
        complete = row(1, [7, 8])
        complete['checked'] = True
        with patch('selfservice.sync.tandoor_detail', return_value=None) as detail:
            with patch('selfservice.sync.time.time', return_value=now):
                await self.cycle()
            detail.return_value = complete
            with patch('selfservice.sync.time.time', return_value=now + 60):
                await self.cycle()
            self.assertEqual(detail.await_count, 1)
            with patch('selfservice.sync.time.time', return_value=now + 120):
                await self.cycle()
            # Routine lookup plus fresh before/after verification.
            self.assertEqual(detail.await_count, 4)
        saved = self.current()
        self.assertNotIn('detail_probe_backoff', saved)
        self.assertTrue(saved['links']['1']['t']['checked'])
        self.assertEqual(saved['links']['1']['b']['status'], 'recently')
        self.assertEqual(len(self.deliveries), writes + 1)

    async def test_opt_in_bypasses_inactivity_and_keeps_full_wait(self):
        before, _, writes = await self.prepare_deletion_review(enabled=True)
        entry = source_item_uuid(before, '1')
        item = self.items['bring-list'][entry]
        item['spec'] = 'Changed in Bring!'
        self.rows[before['tandoor_token']] = []
        now = time.time()
        with patch('selfservice.sync.tandoor_detail', return_value=None) as detail:
            with patch('selfservice.sync.time.time', return_value=now):
                await self.cycle()
            self.assertIn('1', self.current()['detail_probe_backoff'])
            self.assertNotIn('deletion_candidate', self.current()['links']['1'])
            with patch('selfservice.sync.time.time', return_value=now + 86400):
                await self.cycle()
            self.assertIsNone(self.current()['detail_probe_backoff']['1']['delay'])
            self.restart()
            now += 86400
            item.update(before['links']['1']['b'])
            with patch('selfservice.sync.time.time', return_value=now + 60):
                await self.cycle()
            self.assertEqual(detail.await_count, 2)
            self.assertIsNone(self.current()['detail_probe_backoff']['1']['delay'])
            self.assertEqual(self.current()['links']['1']['deletion_candidate']['since'], now + 60)
            with patch('selfservice.sync.time.time', return_value=now + 659):
                await self.cycle()
            self.assertEqual(detail.await_count, 3)
            self.assertEqual(len(self.deliveries), writes)
            with patch('selfservice.sync.time.time', return_value=now + 660):
                await self.cycle()
            self.assertEqual(detail.await_count, 6)
        self.assertEqual(len(self.deliveries), writes + 1)
        self.assertEqual(self.deliveries[-1][2], str(BringItemOperation.REMOVE))
        self.assertNotIn('1', self.current()['links'])
        self.assertNotIn('detail_probe_backoff', self.current())

    async def test_automatic_recovery_stops_detail_probes_but_recovers_collection_reappearance(self):
        await self.cycle()
        token = self.document['tandoor_token']
        row_after_write = self.rows[token][0]
        row_after_write['amount'] = '4'
        self.failure = 'after'
        await self.cycle()
        self.failure = None
        writes = len(self.deliveries)
        original = next(iter(self.intents().values()))
        self.assertEqual(original['state'], 'uncertain')
        before = self.current()
        authority = validate_authority(self.vault)
        self.rows[token] = []
        now = time.time()
        day = 24 * 3600
        with patch('selfservice.sync.tandoor_detail', return_value=None) as detail:
            for offset, probes in ((0, 1), (60, 1), (120, 2), (360, 3), (day, 3),
                                   (day + 60, 3), (30 * day, 3)):
                if offset in (60, day + 60):
                    self.restart()
                with patch('selfservice.sync.time.time', return_value=now + offset):
                    await self.cycle()
                self.assertEqual(detail.await_count, probes)
                self.assertEqual(next(iter(self.intents().values())), original)
                self.assertEqual(self.current()['links'], before['links'])
                self.assertEqual(validate_authority(self.vault), authority)
                if offset <= day:
                    self.assertEqual(self.current()['activity'], before['activity'])
                self.assertEqual(self.current()['last_error'], 'operation_uncertain')
                self.assertEqual(len(self.deliveries), writes)

            inactive = self.current()['detail_probe_backoff']
            self.assertEqual(inactive['1'], {'missing_since': now, 'checked_at': now + 360, 'delay': None})
            self.owners[token] = 2
            with patch('selfservice.sync.time.time', return_value=now + 30 * day + 60):
                await self.cycle()
            self.owners[token] = 1
            with patch('selfservice.sync.time.time', return_value=now + 30 * day + 120):
                await self.cycle()
            self.assertEqual(self.current()['detail_probe_backoff'], inactive)
            self.assertEqual(detail.await_count, 3)

            self.rows[token] = [row_after_write]
            with patch('selfservice.sync.time.time', return_value=now + 30 * day + 180):
                await self.cycle()
            self.assertEqual(detail.await_count, 3)
        operation = next(iter(self.intents().values()))
        self.assertEqual(operation['operation_id'], original['operation_id'])
        self.assertEqual(operation['state'], 'completed')
        self.assertEqual(len(self.deliveries), writes)
        self.assertNotIn('detail_probe_backoff', self.current())
        self.assertEqual(self.current()['links']['1']['t']['spec'], '4 l')

    async def test_unmapped_uncertain_create_keeps_automatic_probe_cutoff_after_restart(self):
        self.failure = 'after'
        await self.cycle()
        self.failure = None
        token = self.document['tandoor_token']
        self.rows[token] = []
        original = self.intents()
        self.assertEqual(next(iter(original.values()))['state'], 'uncertain')
        self.assertEqual(self.current()['links'], {})
        writes = list(self.deliveries)
        now = time.time()
        day = 24 * 3600
        with patch('selfservice.sync.tandoor_detail', return_value=None) as detail:
            for offset in (0, day, day + 60, 90 * day):
                self.restart()
                with patch('selfservice.sync.time.time', return_value=now + offset):
                    await self.cycle()
                self.assertEqual(self.current()['links'], {})
                self.assertEqual(self.intents(), original)
                self.assertEqual(self.deliveries, writes)
            detail.assert_awaited_once()
        self.assertEqual(self.current()['detail_probe_backoff'], {
            '1': {'missing_since': now, 'checked_at': now, 'delay': None}})

    async def test_automatic_recovery_can_verify_visible_detail_before_cutoff(self):
        self.failure = 'after'
        await self.cycle()
        self.failure = None
        token = self.document['tandoor_token']
        hidden = self.rows[token].pop()
        now = time.time()
        with patch('selfservice.sync.tandoor_detail', return_value=None) as detail:
            with patch('selfservice.sync.time.time', return_value=now):
                await self.cycle()
            detail.return_value = hidden
            with patch('selfservice.sync.time.time', return_value=now + 120):
                await self.cycle()
            # The recovered mapping is also checked by normal sync on this cycle.
            self.assertEqual(detail.await_count, 3)
        self.assertEqual(next(iter(self.intents().values()))['state'], 'completed')
        self.assertEqual(len(self.deliveries), 1)
        self.assertNotIn('detail_probe_backoff', self.current())

    async def test_legacy_collection_scope_exit_uses_visible_row_without_detail_404(self):
        await self.cycle()
        token = self.document['tandoor_token']
        self.rows[token] = [row(1, [99])]
        before, writes = self.current()['links'], list(self.deliveries)
        with patch('selfservice.sync.tandoor_detail', return_value=None) as detail:
            await self.cycle()
            self.restart()
            await self.cycle()
            detail.assert_not_awaited()
        self.assertEqual(self.current()['links'], before)
        self.assertEqual(self.deliveries, writes)

    async def test_persistent_404_never_becomes_deletion_authority_after_600_seconds_and_restart(self):
        before,intents,count=await self.prepare_deletion_review()
        identifier=source_item_uuid(before,'1');baseline=deepcopy(self.items['bring-list'][identifier])
        self.items['bring-list']['unmanaged']=deepcopy(baseline)
        self.rows[before['tandoor_token']]=[]
        now=time.time()
        # Genuine deletion and persistent access filtering have this same observable
        # trace. Even a valid token/list and two complete reads cannot separate them.
        with patch('selfservice.sync.tandoor_detail',return_value=None) as detail:
            with patch('selfservice.sync.time.time',return_value=now):await self.cycle()
            self.assertTrue(detail.await_count)
            self.assertEqual(self.current()['links']['1']['source_state'],'unobserved')
            self.restart()
            for state in ('purchase','recently','modified','absent'):
                with self.subTest(bring_state=state):
                    self.items['bring-list'].pop(identifier,None)
                    if state!='absent':
                        self.items['bring-list'][identifier]={**baseline,
                            'name':'Edited' if state=='modified' else baseline['name'],
                            'status':'recently' if state=='recently' else 'purchase'}
                    remote=deepcopy(self.items)
                    with patch('selfservice.sync.time.time',return_value=now+601):await self.cycle()
                    link=self.current()['links']['1']
                    self.assertEqual((link['t'],link['b']),(before['links']['1']['t'],before['links']['1']['b']))
                    self.assertNotIn('missing_since',link)
                    self.assertEqual(self.items,remote);self.assertEqual(len(self.deliveries),count)
                    self.assertEqual(self.intents(),intents);validate_authority(self.vault)
            self.rows[before['tandoor_token']]=[row(1,[7,8])]
            self.items['bring-list'][identifier]=baseline
            with patch('selfservice.sync.time.time',return_value=now+1202):await self.cycle()
            self.assertNotIn('source_state',self.current()['links']['1'])
            self.assertEqual(len(self.deliveries),count)

    async def test_detail_scope_or_owner_exit_never_authorizes_removal(self):
        before,intents,count=await self.prepare_deletion_review()
        self.rows[before['tandoor_token']]=[]
        remote=deepcopy(self.items)
        for detail,expected in [(row(1,[99]),'outside_sources'),(row(1,[7,8],owner=2),'owner_out_of_scope')]:
            with self.subTest(state=expected),patch('selfservice.sync.tandoor_detail',return_value=detail):
                for stamp in (time.time(),time.time()+601):
                    with patch('selfservice.sync.time.time',return_value=stamp):await self.cycle()
                self.assertEqual(self.current()['links']['1']['source_state'],expected)
                self.assertEqual(self.current()['links']['1']['t'],before['links']['1']['t'])
                self.assertEqual(self.current()['links']['1']['b'],before['links']['1']['b'])
                self.assertEqual(self.items,remote);self.assertEqual(self.intents(),intents)
                self.assertEqual(len(self.deliveries),count)

    async def test_hidden_completed_entry_uses_detail_then_preserves_missing_history(self):
        before,_,_=await self.prepare_deletion_review()
        hidden=row(1,[7,8]);hidden['checked']=True
        self.rows[before['tandoor_token']]=[]
        with patch('selfservice.sync.tandoor_detail',return_value=hidden):await self.cycle()
        identifier=source_item_uuid(before,'1')
        self.assertEqual(self.items['bring-list'][identifier]['status'],'recently')
        saved=deepcopy(self.current()['links']['1']);count=len(self.deliveries)
        self.restart()
        with patch('selfservice.sync.tandoor_detail',return_value=None),patch('selfservice.sync.time.time',return_value=time.time()+601):
            await self.cycle()
        self.assertEqual(self.current()['links']['1']['t'],saved['t'])
        self.assertEqual(self.current()['links']['1']['b'],saved['b'])
        self.assertEqual(len(self.deliveries),count)
        self.assertFalse(any(d[2]==str(BringItemOperation.REMOVE) for d in self.deliveries))

    async def test_failed_or_malformed_detail_preserves_baselines_and_intents(self):
        from bridge.config import BridgeError
        before,intents,count=await self.prepare_deletion_review()
        self.rows[before['tandoor_token']]=[];remote=deepcopy(self.items)
        for failure in (BridgeError('synthetic permission failure'),TimeoutError(),{'id':1}):
            kwargs={'side_effect':failure} if isinstance(failure,Exception) else {'return_value':failure}
            with self.subTest(failure=type(failure).__name__),patch('selfservice.sync.tandoor_detail',**kwargs):
                await self.cycle()
                self.restart()
                with patch('selfservice.sync.time.time',return_value=time.time()+601):await self.cycle()
            self.assertEqual(self.current()['links']['1']['t'],before['links']['1']['t'])
            self.assertEqual(self.current()['links']['1']['b'],before['links']['1']['b'])
            self.assertEqual(self.items,remote);self.assertEqual(self.intents(),intents)
            self.assertEqual(len(self.deliveries),count)

    async def test_opted_in_removal_waits_600_seconds_and_survives_restart(self):
        before,_,count=await self.prepare_deletion_review(enabled=True)
        key=source_item_uuid(before,'1');self.rows[before['tandoor_token']]=[]
        now=time.time()
        with patch('selfservice.sync.time.time',return_value=now):await self.cycle()
        self.assertEqual(self.current()['links']['1']['deletion_candidate']['since'],now)
        with patch('selfservice.sync.time.time',return_value=now+599):await self.cycle()
        self.assertEqual(len(self.deliveries),count)
        self.restart()
        with patch('selfservice.sync.time.time',return_value=now+601):await self.cycle()
        self.assertNotIn(key,self.items['bring-list']);self.assertNotIn('1',self.current()['links'])
        self.assertEqual(len(self.deliveries),count+1)
        self.assertEqual(self.deliveries[-1][2],str(BringItemOperation.REMOVE))
        self.assertEqual(next(iter(self.intents().values()))['state'],'completed')
        self.assertTrue(validate_authority(self.vault)[0])
        self.restart();await self.cycle();self.assertEqual(len(self.deliveries),count+1)

    async def test_opted_in_reappearance_and_scope_change_cancel_candidates(self):
        before,_,count=await self.prepare_deletion_review(enabled=True)
        now=time.time();token=before['tandoor_token'];self.rows[token]=[]
        with patch('selfservice.sync.time.time',return_value=now):await self.cycle()
        self.rows[token]=[row(1,[99])]
        with patch('selfservice.sync.time.time',return_value=now+601):await self.cycle()
        self.assertNotIn('deletion_candidate',self.current()['links']['1'])
        self.rows[token]=[row(1,[7])];await self.cycle()
        self.rows[token]=[]
        with patch('selfservice.sync.time.time',return_value=now+602):await self.cycle()
        self.assertEqual(len(self.deliveries),count)
        d=self.current();self.vault.configure_sources(1,d['connection_id'],d['revision'],SourceSelection((7,),True),{'7':'Weekly'},auto_delete=False)
        self.assertNotIn('deletion_candidate',self.current()['links']['1'])
        self.assertNotIn('auto_tandoor_delete',self.current())
        with patch('selfservice.sync.time.time',return_value=now+1800):await self.cycle()
        self.assertEqual(len(self.deliveries),count)

    async def test_opted_in_bring_completed_modified_absent_and_unmanaged_are_preserved(self):
        before,_,count=await self.prepare_deletion_review(enabled=True)
        key=source_item_uuid(before,'1');baseline=deepcopy(self.items['bring-list'][key]);token=before['tandoor_token']
        self.items['bring-list']['unmanaged']=deepcopy(baseline);self.rows[token]=[]
        now=time.time()
        for index,state in enumerate(('recently','modified','absent')):
            self.items['bring-list'][key]=deepcopy(baseline)
            with patch('selfservice.sync.time.time',return_value=now+index*2000):await self.cycle()
            if state=='absent':self.items['bring-list'].pop(key)
            elif state=='modified':self.items['bring-list'][key]['spec']='Edited'
            else:self.items['bring-list'][key]['status']='recently'
            remote=deepcopy(self.items)
            with patch('selfservice.sync.time.time',return_value=now+index*2000+601):await self.cycle()
            self.assertEqual(self.items,remote);self.assertEqual(len(self.deliveries),count)
            self.assertNotIn('deletion_candidate',self.current()['links']['1'])
            self.assertIn('1',self.current()['links'])

    async def test_opted_in_read_failure_resets_wait_and_ownership_conflict_cannot_remove(self):
        before,_,count=await self.prepare_deletion_review(enabled=True)
        now=time.time();self.rows[before['tandoor_token']]=[]
        with patch('selfservice.sync.time.time',return_value=now):await self.cycle()
        with patch('selfservice.sync.tandoor_detail',side_effect=TimeoutError()):await self.cycle()
        self.assertNotIn('deletion_candidate',self.current()['links']['1'])
        with patch('selfservice.sync.time.time',return_value=now+601):await self.cycle()
        self.assertEqual(len(self.deliveries),count)
        with (patch.object(SynchronizationCoordinator, 'deletion_eligible',
                           side_effect=LedgerError('ownership_conflict')),
              patch('selfservice.sync.tandoor_detail', return_value=None) as detail):
            for offset in (1202, 86400, 30 * 86400):
                with patch('selfservice.sync.time.time', return_value=now + offset):
                    await self.cycle()
                self.assertNotIn('deletion_candidate', self.current()['links']['1'])
            detail.assert_not_awaited()
        self.assertEqual(len(self.deliveries),count)
        self.assertEqual(self.current()['last_error'],'ownership_conflict')

    async def test_opted_in_fresh_prewrite_checks_reject_racing_source_or_bring_changes(self):
        before,intents,count=await self.prepare_deletion_review(enabled=True)
        token=before['tandoor_token'];key=source_item_uuid(before,'1')
        baseline=deepcopy(self.items['bring-list'][key]);now=time.time()
        for index,race in enumerate(('bring','source','owner')):
            self.rows[token]=[];self.items['bring-list'][key]=deepcopy(baseline)
            with patch('selfservice.sync.time.time',return_value=now+index*2000):await self.cycle()
            original=SynchronizationCoordinator.deletion_eligible
            def change(adapter, document, entry):
                if race=='bring':self.items['bring-list'][key]['spec']='Concurrent edit'
                elif race=='source':self.rows[token]=[row(1,[99])]
                else:self.rows[token]=[row(1,[7],owner=2)]
                return original(adapter,document,entry)
            with patch.object(SynchronizationCoordinator,'deletion_eligible',change):
                with patch('selfservice.sync.time.time',return_value=now+index*2000+601):await self.cycle()
            self.assertEqual(len(self.deliveries),count);self.assertEqual(self.intents(),intents)
            self.assertIn(key,self.items['bring-list']);self.assertIn('1',self.current()['links'])

    async def test_opted_in_other_user_and_destination_remain_isolated(self):
        before,_,_=await self.prepare_deletion_review(enabled=True)
        other=self.create(owner=2,source=8,destination='other',expanded=True,mode='own',auto_delete=True,origin='https://other.invalid')
        await self.cycle();remote=deepcopy(self.items['other'])
        saved=deepcopy(self.vault.get_connection(2,other['connection_id'])['links'])
        adapter=SynchronizationCoordinator(self.vault,1,before['connection_id'])
        with self.assertRaises(LedgerError):adapter.deletion_eligible(other,'1')
        self.rows[before['tandoor_token']]=[];now=time.time()
        with patch('selfservice.sync.time.time',return_value=now):await self.cycle()
        with patch('selfservice.sync.time.time',return_value=now+601):await self.cycle()
        self.assertEqual(self.items['other'],remote)
        self.assertEqual(self.vault.get_connection(2,other['connection_id'])['links'],saved)
        self.assertNotIn('1',self.current()['links'])

    async def test_opted_in_permission_loss_cancels_candidate(self):
        before,_,count=await self.prepare_deletion_review(enabled=True)
        self.rows[before['tandoor_token']]=[];now=time.time()
        with patch('selfservice.sync.time.time',return_value=now):await self.cycle()
        with patch('selfservice.sync.reconciliation_source_access',return_value=False):await self.cycle()
        self.assertNotIn('deletion_candidate',self.current()['links']['1'])
        with patch('selfservice.sync.time.time',return_value=now+601):await self.cycle()
        self.assertEqual(len(self.deliveries),count)

    async def check_uncertain_remove(self, failure):
        before,_,count=await self.prepare_deletion_review(enabled=True)
        self.rows[before['tandoor_token']]=[];now=time.time()
        with patch('selfservice.sync.time.time',return_value=now):await self.cycle()
        self.failure=failure
        with patch('selfservice.sync.time.time',return_value=now+601):await self.cycle()
        self.assertEqual(self.current()['last_error'],'operation_uncertain')
        self.assertIn('1',self.current()['links']);self.assertEqual(len(self.deliveries),count+1)
        self.restart();self.failure=None
        for stamp in (now+1202,now+1803):
            with patch('selfservice.sync.time.time',return_value=stamp):await self.cycle()
        self.assertEqual(len(self.deliveries),count+1)
        self.assertEqual(next(iter(self.intents().values()))['state'],'uncertain')

    async def test_opted_in_lost_remove_response_is_never_retried_after_restart(self):
        await self.check_uncertain_remove('after')

    async def test_opted_in_failed_remove_delivery_is_never_retried_after_restart(self):
        await self.check_uncertain_remove('before')

    async def test_opted_in_failed_remove_verification_is_never_retried_after_restart(self):
        await self.check_uncertain_remove('verify')

    async def test_response_loss_recovers_by_reads_without_redelivery(self):
        self.failure='after';await self.cycle()
        self.assertEqual(self.current()['last_error'],'operation_uncertain')
        self.assertEqual(next(iter(self.intents().values()))['state'],'uncertain')
        self.assertEqual(self.current()['links'],{})
        self.restart();self.failure=None;await self.cycle()
        self.assertEqual(len(self.deliveries),1)
        self.assertEqual(next(iter(self.intents().values()))['state'],'completed')
        self.assertIn('1',self.current()['links'])
        self.assertEqual(self.current()['last_error'],'')

    async def test_adoption_preserves_attempt_and_recovers_without_redelivery(self):
        from selfservice.instance import InstanceBinding

        self.failure = 'after'
        await self.cycle()
        document = self.current()
        [operation] = self.intents().values()
        self.assertEqual(operation['state'], 'uncertain')
        before = [self.vault.db.execute('SELECT * FROM ' + table + ' ORDER BY 1').fetchall()
                  for table in ('sync_intents', 'ownership_assignments', 'ownership_operations', 'ownership_claims')]
        instance = InstanceBinding(document['tandoor_url'], str(uuid.uuid4()))
        self.vault.close()
        self.vault = Vault(self.temp.name, instance=instance, adopt=True)
        self.app.update(vault=self.vault, instance_binding=instance)
        self.assertEqual(self.current(), document)
        self.assertEqual(before, [self.vault.db.execute('SELECT * FROM ' + table + ' ORDER BY 1').fetchall()
                                  for table in ('sync_intents', 'ownership_assignments', 'ownership_operations', 'ownership_claims')])

        self.failure = None
        await self.cycle()
        self.assertEqual(len(self.deliveries), 1)
        [recovered] = self.intents().values()
        self.assertEqual(recovered['state'], 'completed')
        self.assertEqual(recovered['identity'], operation['identity'])
        self.assertEqual(source_item_uuid(self.current(), '1'), operation['identity']['bring_uuid'])

    async def test_unattempted_delivery_is_still_uncertain_and_cannot_retry_or_disconnect(self):
        self.failure='before';await self.cycle();self.restart();self.failure=None
        for _ in range(2):await self.cycle()
        self.assertEqual(len(self.deliveries),1)
        self.assertEqual(self.items['bring-list'],{})
        self.assertEqual(next(iter(self.intents().values()))['state'],'uncertain')
        d=self.current()
        for action in (lambda:self.vault.configure_sources(1,d['connection_id'],d['revision'],SourceSelection((8,)),{'8':'Next'}),
                       lambda:self.vault.delete_connection(1,d['connection_id'])):
            with self.assertRaisesRegex(RuntimeError,'operation_uncertain'):action()
        d['bring_list_name']='Safe metadata';self.vault.save_connection(1,d['connection_id'],d)
        self.assertEqual(self.current()['bring_list_name'],'Safe metadata')
        self.assertTrue(pending_intents(self.vault,1,d['connection_id']))

    async def test_verified_response_then_failed_local_completion_recovers_after_restart(self):
        original=SynchronizationCoordinator.save
        def fail(coordinator,document):
            if coordinator.verified:raise RuntimeError('synthetic exit before completion')
            return original(coordinator,document)
        with patch.object(SynchronizationCoordinator,'save',fail):await self.cycle()
        self.assertEqual(next(iter(self.intents().values()))['state'],'attempted')
        self.restart();await self.cycle()
        self.assertEqual(len(self.deliveries),1)
        self.assertEqual(next(iter(self.intents().values()))['state'],'completed')

    async def test_commit_failure_before_delivery_has_no_remote_effect(self):
        db=self.vault.db
        class FailOnce:
            fired=False
            def __getattr__(self,k):return getattr(db,k)
            def execute(self,sql,*args):
                if sql=='COMMIT' and not self.fired:
                    self.fired=True;raise sqlite3.OperationalError('synthetic failed commit')
                return db.execute(sql,*args)
        self.vault.db=FailOnce()
        try:await self.cycle()
        finally:self.vault.db=db
        self.assertEqual(self.deliveries,[]);self.assertEqual(self.intents(),{})
        await self.cycle();self.assertEqual(len(self.deliveries),1)

    async def test_two_handles_cannot_record_competing_attempts(self):
        d=self.current();barrier=threading.Barrier(2)
        t={'name':'Milk','spec':'','checked':False};b={'name':'Milk','spec':'','status':'purchase'}
        def attempt(_):
            v=Vault(self.temp.name)
            try:
                barrier.wait(timeout=10)
                try:return SynchronizationCoordinator(v,1,d['connection_id']).begin(deepcopy(d),'1','bring_add',t,None,t,b)['state']
                except RuntimeError:return 'blocked'
            finally:v.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=await asyncio.to_thread(lambda:list(pool.map(attempt,range(2))))
        self.assertCountEqual(results,['attempted','blocked'])
        self.assertEqual(len(self.intents()),1)

    async def test_cross_user_overlap_cannot_compete_for_same_entry(self):
        second=self.create(owner=2,source=8,destination='other')
        self.rows[self.document['tandoor_token']]=[row(1,[7,8],owner=1)]
        self.rows[second['tandoor_token']]=[row(1,[7,8],owner=1)]
        await self.cycle()
        self.assertEqual(len(self.deliveries),1)
        self.assertEqual(self.items['other'],{})
        self.assertEqual(self.vault.get_connection(2,second['connection_id'])['links'],{})
        assignment=validate_authority(self.vault)[0][_identity_key(self.vault,item_identity(self.document,'1'))]
        self.assertEqual(len(assignment['holders']),1)
        self.assertEqual(assignment['holders'][0]['connection_id'],self.document['connection_id'])

    async def test_source_change_and_disconnect_cannot_overtake_inflight_delivery(self):
        entered,release=asyncio.Event(),asyncio.Event();self.barrier=(entered,release)
        task=asyncio.create_task(self.cycle());await asyncio.wait_for(entered.wait(),3)
        other=Vault(self.temp.name)
        try:
            d=other.get_connection(1,self.document['connection_id'])
            with self.assertRaisesRegex(RuntimeError,'operation_uncertain'):
                other.configure_sources(1,d['connection_id'],d['revision'],SourceSelection((8,)),{'8':'Next'})
            with self.assertRaisesRegex(RuntimeError,'operation_uncertain'):
                other.delete_connection(1,d['connection_id'])
        finally:other.close();release.set()
        await task
        self.assertEqual(next(iter(self.intents().values()))['state'],'completed')

    async def test_archive_tombstone_survives_disconnect_and_blocks_replacement(self):
        self.vault.delete_connection(1,self.document['connection_id']);self.document=self.create(expanded=True)
        await self.cycle();d=self.current();d['links']['1']['review_reason']='bring_missing'
        self.vault.save_connection(1,d['connection_id'],d)
        self.vault.resolve_mapping(1,d['connection_id'],d['revision'],'1',local_fingerprint(d),
            {'eligible':True,'source_state':'unobserved','b':None})
        self.vault.delete_connection(1,d['connection_id']);self.restart()
        self.document=self.create(expanded=True)
        await self.cycle()
        self.assertEqual(self.current()['last_error'],'ownership_conflict')
        self.assertEqual(self.current()['links'],{})
        self.assertEqual(len(self.deliveries),1)
        holders=validate_authority(self.vault)[0][_identity_key(self.vault,item_identity(self.document,'1'))]['holders']
        self.assertTrue(holders[0]['archive']);self.assertTrue(holders[0]['disconnected'])

    async def test_legacy_reverse_deletion_stays_disabled_with_an_expired_historical_timer(self):
        await self.cycle()
        d=self.current();d['links']['1'].update(missing=2,missing_since=time.time()-601)
        self.vault.save_connection(1,d['connection_id'],d)
        before=deepcopy(d);intents=self.intents();claims=validate_authority(self.vault)[0]
        count=len(self.deliveries);self.items['bring-list'].clear();now=time.time()
        for stamp in (now,now+601,now+1202):
            self.restart()
            with patch('selfservice.sync.time.time',return_value=stamp):await self.cycle()
        self.assertEqual(len(self.deliveries),count)
        self.assertEqual(self.rows[d['tandoor_token']],[row(1,[7])])
        for field in before['links']['1']:
            self.assertEqual(self.current()['links']['1'][field],before['links']['1'][field])
        self.assertEqual(self.intents(),intents)
        after_claims=validate_authority(self.vault)[0]
        for assignment in after_claims.values():
            for holder in assignment['holders']:
                retained = holder['retained'].get('link', {})
                retained.pop('review_reason', None)
                retained.pop('suppression', None)
        self.assertEqual(after_claims, claims)

    async def test_legacy_two_removed_tandoor_items_keep_original_mappings_and_history(self):
        token=self.document['tandoor_token'];self.rows[token].append(row(2,[7]))
        await self.cycle()
        before=self.current();remote=deepcopy(self.items);intents=self.intents()
        self.assertEqual(set(before['links']),{'1','2'})
        count=len(self.deliveries);self.rows[token]=[];now=time.time()
        for stamp in (now,now+599,now+1201):
            self.restart()
            with patch('selfservice.sync.time.time',return_value=stamp):await self.cycle()
        self.assertEqual(self.items,remote);self.assertEqual(len(self.deliveries),count)
        self.assertEqual(self.current()['links'],before['links']);self.assertEqual(self.intents(),intents)

    async def test_local_adoption_claim_and_completion_commit_together(self):
        identifier=source_item_uuid(self.document,'1')
        self.items['bring-list'][identifier]={'name':'Milk','spec':'2 l','status':'purchase'}
        await self.cycle()
        self.assertEqual(self.deliveries,[])
        op=next(iter(self.intents().values()));self.assertEqual((op['kind'],op['state']),('adopt','completed'))
        self.assertEqual(self.current()['links']['1']['b'],self.items['bring-list'][identifier])

    async def test_direct_engine_without_durable_authority_fails_before_network(self):
        from selfservice.sync import sync_profile
        with self.assertRaisesRegex(Exception,'Durable ownership'):
            await sync_profile(self.current(),None,lambda _:None)
        self.assertEqual(self.deliveries,[])

    async def test_attempt_and_credentials_remain_encrypted_on_restart(self):
        self.failure='before';await self.cycle();self.vault.db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        for path in Path(self.temp.name).glob('profiles.sqlite3*'):
            data=path.read_bytes()
            for secret in (b'synthetic-1',b'private-bring-password',b'Milk',b'tandoor.invalid',next(iter(self.intents().values()))['operation_id'].encode()):
                self.assertFalse(secret in data, "sensitive payload appeared in SQLite")
        self.restart();self.assertEqual(next(iter(self.intents().values()))['state'],'uncertain')

    async def test_abrupt_process_exit_at_worker_boundaries_and_read_only_recovery(self):
        stages=('before_claim','after_claim','after_attempt','after_delivery','before_verification',
                'after_verification','completion_commit','after_commit')
        for stage in stages:
            with self.subTest(stage=stage),tempfile.TemporaryDirectory() as directory:
                v=Vault(directory)
                d=profile();d.update(schema=2,links={});d=v.create_connection(1,d);v.close()
                import json
                remote=Path(directory)/'synthetic-remote.json'
                remote.write_text(json.dumps({'rows':[entry()], 'items':{},'calls':0}))
                script="import sys,asyncio;sys.path.insert(0,'tests');from test_sync_authority import crash_worker;asyncio.run(crash_worker(*sys.argv[1:]))"
                crashed=await asyncio.to_thread(subprocess.run,[sys.executable,'-c',script,directory,stage,str(remote)],
                                                capture_output=True,timeout=20)
                self.assertEqual(crashed.returncode,77,crashed.stderr.decode())
                v=Vault(directory)
                try:
                    assignments,intents=validate_authority(v)
                    if stage in ('before_claim','after_claim'):
                        self.assertEqual(intents,{})
                        self.assertEqual(len(assignments),1)
                    else:
                        operation=next(iter(intents.values()))
                        self.assertEqual(operation['state'],'completed' if stage=='after_commit' else 'attempted')
                        self.assertEqual(len(assignments),2)
                finally:v.close()
                recovery=await asyncio.to_thread(subprocess.run,[sys.executable,'-c',script,directory,'recover',str(remote)],
                                                 capture_output=True,timeout=20)
                self.assertEqual(recovery.returncode,0,recovery.stderr.decode())
                v=Vault(directory)
                try:
                    operation=next(iter(validate_authority(v)[1].values()))
                    state=json.loads(remote.read_text())
                    if stage=='after_attempt':
                        self.assertEqual(operation['state'],'uncertain')
                        self.assertEqual(state['calls'],0)
                    else:
                        self.assertEqual(operation['state'],'completed')
                        self.assertEqual(state['calls'],1)
                        self.assertIn('1',v.list_connections(1)[0]['links'])
                finally:v.close()


    async def test_missing_intent_graph_cannot_rearm_a_prior_attempt(self):
        self.failure='before';await self.cycle()
        count=len(self.deliveries)
        self.vault.db.execute('DELETE FROM sync_intents')
        self.failure=None;await self.cycle()
        self.assertEqual(len(self.deliveries),count)
        self.assertEqual(self.items['bring-list'],{})
        with self.assertRaisesRegex(RuntimeError,'ownership_corrupt'):
            validate_authority(self.vault)
        other=deepcopy(self.current());other['links']['2']={'t':{'name':'New','spec':'','checked':False},
            'b':{'name':'New','spec':'','status':'purchase'},'missing':0}
        with self.assertRaisesRegex(RuntimeError,'ownership_corrupt'):
            self.vault.save_connection(1,other['connection_id'],other)

    async def test_foreign_owner_cannot_begin_or_inspect_another_owners_intent(self):
        d=self.current();before=self.vault.db.total_changes
        coordinator=SynchronizationCoordinator(self.vault,2,d['connection_id'])
        with self.assertRaisesRegex(RuntimeError,'ownership_unavailable'):
            coordinator.begin(d,'1','bring_add',None,None,None,None)
        self.assertEqual(coordinator.pending(),[])
        self.assertEqual(self.vault.db.total_changes,before)
        self.assertEqual(self.deliveries,[])

    async def test_nonoverlapping_users_and_destinations_sync_independently(self):
        second=self.create(owner=2,source=8,destination='other')
        self.rows[second['tandoor_token']]=[row(2,[8],owner=2)]
        await self.cycle()
        self.assertEqual(len(self.deliveries),2)
        self.assertEqual(set(self.current()['links']),{'1'})
        self.assertEqual(set(self.vault.get_connection(2,second['connection_id'])['links']),{'2'})
        self.assertEqual({v['state'] for v in self.intents().values()},{'completed'})


    async def test_legacy_source_access_loss_authorizes_no_attempt_or_write(self):
        with patch('selfservice.sync.reconciliation_source_access',return_value=False):
            await self.cycle()
        self.assertEqual(self.deliveries,[])
        self.assertEqual(self.intents(),{})


    async def test_retired_destination_history_exhaustion_never_evicts_protection(self):
        self.vault.delete_connection(1,self.document['connection_id'])
        before=self.vault.db.execute('SELECT * FROM ownership_assignments').fetchall()
        with patch('selfservice.ledger.MAX_OPERATIONS',1):
            with self.assertRaisesRegex(RuntimeError,'ledger_capacity'):
                self.create()
        self.assertEqual(self.vault.connection_refs(),[])
        self.assertEqual(self.vault.db.execute('SELECT * FROM ownership_assignments').fetchall(),before)


    async def test_retired_legacy_delete_intent_remains_quarantined_without_retry(self):
        await self.cycle();self.items['bring-list'].clear()
        d=self.current();coordinator=SynchronizationCoordinator(self.vault,1,d['connection_id'])
        coordinator.begin(d,'1','tandoor_delete',d['links']['1']['t'],None,None,None)
        count=len(self.deliveries)
        for _ in range(2):
            self.restart();await self.cycle()
        self.assertEqual(len(self.deliveries),count)
        self.assertIn('1',self.current()['links'])
        self.assertEqual(next(iter(self.intents().values()))['state'],'uncertain')
        self.assertEqual(self.current()['last_error'],'operation_uncertain')


async def crash_worker(directory,stage,remote_path):
    """Subprocess-only persisted synthetic services. Never connects to a service."""
    import json,os
    from selfservice import ledger as storage
    v=Vault(directory);remote_path=Path(remote_path);state=json.loads(remote_path.read_text())
    delivered=False
    class Source:
        def __init__(self,*args):pass
        async def current_user_id(self):return 1
        async def entries(self):return deepcopy(state['rows'])
    class Target:
        def __init__(self,*args):self.api=self
        async def validate_list(self):pass
        async def _call(self,method,*args):return await method(*args)
        async def get_list(self,destination):
            if delivered and stage=='before_verification':os._exit(77)
            def group(status):return [SimpleNamespace(uuid=k,itemId=x['name'],specification=x['spec'])
                                     for k,x in state['items'].items() if x['status']==status]
            return SimpleNamespace(uuid=destination,items=SimpleNamespace(purchase=group('purchase'),recently=group('recently')))
        async def batch_update_list(self,destination,item,action):
            nonlocal delivered
            assert not v.db.in_transaction
            assert next(iter(validate_authority(v)[1].values()))['state']=='attempted'
            state['items'][item['uuid']]={'name':item['itemId'],'spec':item['spec'],'status':'purchase'}
            state['calls']+=1
            with remote_path.open('w') as stream:
                json.dump(state,stream);stream.flush();os.fsync(stream.fileno())
            delivered=True
            if stage=='after_delivery':os._exit(77)
    async def detail(*args):return None
    original_save=SynchronizationCoordinator.save
    def save(coordinator,document):
        if coordinator.verified and stage=='after_verification':os._exit(77)
        return original_save(coordinator,document)
    def stop(*a,**k):os._exit(77)
    patches=[patch('selfservice.sync.TandoorClient',Source),patch('selfservice.sync.BringClient',Target),
             patch('selfservice.sync.tandoor_detail',side_effect=detail),patch.object(SynchronizationCoordinator,'save',save),
             patch('selfservice.sync.reconciliation_source_access',return_value=True)]
    if stage=='before_claim':patches.append(patch.object(storage,'record_attempt',stop))
    if stage=='after_claim':patches.append(patch.object(storage,'_write_intent',stop))
    if stage=='after_attempt':patches.append(patch.object(SynchronizationCoordinator,'delivery_fence',stop))
    if stage in ('completion_commit','after_commit'):
        db=v.db
        class CrashCommit:
            def __getattr__(self,k):return getattr(db,k)
            def execute(self,sql,*args):
                complete=False
                if sql=='COMMIT':
                    complete=any(storage._decrypt(v,r[0])['state']=='completed' for r in db.execute('SELECT ciphertext FROM sync_intents'))
                    if complete and stage=='completion_commit':os._exit(77)
                result=db.execute(sql,*args)
                if complete and stage=='after_commit':os._exit(77)
                return result
        v.db=CrashCommit()
    for p in patches:p.start()
    try:await run_cycle({'vault':v,'http':None,'locks':{},'connection_locks':{}})
    finally:
        for p in reversed(patches):p.stop()
        v.close()
