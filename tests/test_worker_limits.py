"""Exercise serial budgets and health using synthetic services and real vaults."""
import asyncio
from pathlib import Path
from copy import deepcopy
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from bridge.config import BridgeError
import selfservice.__main__ as ui
from selfservice import worker
from selfservice.instance import InstanceBinding
from selfservice.ledger import pending_intents
from selfservice.work_budget import WorkLimit, charge_request, current_budget, visit_budget
from selfservice.coordination import SynchronizationCoordinator
from selfservice.identity import source_item_uuid
from selfservice.reconciliation import expected
from selfservice.sync import snapshot_entry
from test_sources import row
import test_connections as connections_fixture
import test_sync_authority as authority_fixture


class SchedulingTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = connections_fixture.WorkerTests.asyncSetUp
    create = connections_fixture.WorkerTests.create

    async def test_slow_first_user_does_not_hold_up_the_second_and_recovers(self):
        self.create(1)
        second = self.create(2, list_id=8)
        calls = []

        async def sync(document, session, save, **kwargs):
            calls.append(document['user_id'])
            if document['user_id'] == 1:
                await asyncio.Future()
            document['last_success'] = 100
            save(document)

        with patch.object(worker, 'sync_profile', side_effect=sync), patch.object(worker, 'CONNECTION_SECONDS', .05):
            await asyncio.wait_for(worker.run_cycle(self.app), 2)
        self.assertEqual(calls, [1, 2])
        self.assertEqual(self.vault.get_connection(2, second['connection_id'])['last_success'], 100)
        self.assertEqual(self.vault.get(1)['last_error'], 'sync_failed')
        self.assertTrue(self.app['worker_state'].storage_available)
        self.assertIsNone(current_budget.get())

    async def test_cycle_deadline_and_visit_limit_resume_at_the_next_user(self):
        for uid in (1, 2, 3):
            self.create(uid, list_id=uid)
        calls = []

        async def slow(document, *args, **kwargs):
            calls.append(document['user_id'])
            await asyncio.Future()

        with patch.object(worker, 'sync_profile', side_effect=slow), patch.object(worker, 'CYCLE_SECONDS', .04):
            await worker.run_cycle(self.app)
        self.assertEqual(calls, [1])
        async def record(document, *args, **kwargs):
            calls.append(document['user_id'])
        with patch.object(worker, 'sync_profile', side_effect=record), patch.object(worker, 'CONNECTIONS_PER_CYCLE', 1):
            for _ in range(4):
                await worker.run_cycle(self.app)
        self.assertEqual(calls, [1, 2, 3, 1, 2])

    async def test_owner_lock_wait_counts_against_the_slot(self):
        self.create(1)
        self.create(2, list_id=8)
        lock = self.app['locks'][1] = asyncio.Lock()
        async with lock:
            with patch.object(worker, 'sync_profile', new_callable=AsyncMock) as sync, \
                    patch.object(worker, 'CONNECTION_SECONDS', .035):
                await asyncio.wait_for(worker.run_cycle(self.app), 2)
        sync.assert_awaited_once()
        self.assertEqual(sync.await_args.args[0]['user_id'], 2)
        self.assertFalse(any(lock.locked() for lock in self.app['connection_locks'].values()))


class InterruptedWriteTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = authority_fixture.AuthorityWorkerTests.asyncSetUp
    asyncTearDown = authority_fixture.AuthorityWorkerTests.asyncTearDown
    create = authority_fixture.AuthorityWorkerTests.create
    intents = authority_fixture.AuthorityWorkerTests.intents
    current = authority_fixture.AuthorityWorkerTests.current
    restart = authority_fixture.AuthorityWorkerTests.restart
    cycle = authority_fixture.AuthorityWorkerTests.cycle

    async def test_deadline_after_delivery_fence_leaves_durable_quarantine_across_restart(self):
        entered = asyncio.Event()
        self.barrier = (entered, asyncio.Event())
        timeouts = []

        def track_timeout(delay):
            timeout = asyncio.timeout(delay)
            timeouts.append(timeout)
            return timeout

        with patch.object(worker, 'asyncio', wraps=asyncio) as worker_asyncio:
            worker_asyncio.timeout.side_effect = track_timeout
            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(self.cycle())
                await asyncio.wait_for(entered.wait(), 10)
                # The first timeout covers locks. Expire the real visit
                # timeout only after delivery reaches the durable fence.
                _, visit_timeout = timeouts
                visit_timeout.reschedule(asyncio.get_running_loop().time())
        self.assertTrue(entered.is_set())
        self.assertTrue(visit_timeout.expired())
        self.assertEqual(len(self.deliveries), 1)
        document = self.current()
        [intent] = pending_intents(self.vault, document['user_id'], document['connection_id'])
        self.assertIn(intent['state'], ('attempted', 'uncertain'))
        self.barrier = None
        self.restart()
        await self.cycle()
        self.assertEqual(len(self.deliveries), 1)
        self.assertFalse(self.current()['links'])
        [pending] = pending_intents(self.vault, document['user_id'], document['connection_id'])
        self.assertEqual(pending['operation_id'], intent['operation_id'])
        self.assertEqual(pending['state'], 'uncertain')


    async def test_pending_backlog_does_not_starve_normal_sync_across_visits(self):
        token = self.current()['tandoor_token']
        pending_rows = [row(key, [7]) for key in range(1, 13)]
        normal_ids = (100, 101, 102)
        self.rows[token] = (pending_rows + [row(key, [7]) for key in normal_ids] +
                            [{**row(key, [7]), 'checked': True} for key in range(200, 400)])
        document = self.current()
        owner = SynchronizationCoordinator(self.vault, 1, document['connection_id'])
        for entry in pending_rows:
            t = snapshot_entry(entry)
            op = owner.begin(document, str(entry['id']), 'bring_add', t, None, t, expected(t))
            owner.uncertain(document, op)
        original_intents = self.intents()
        # One later intent is verifiable by exact readback. The others stay quarantined.
        verified = next(op for op in original_intents.values() if op['entry_id'] == '12')
        self.items['bring-list'][verified['identity']['bring_uuid']] = verified['after_b']
        collections = []

        async def entries(client):
            collections.append(len(self.rows[token]))
            for _ in range(3):
                charge_request()  # A synthetic paginated collection, including per-item revalidation.
            return deepcopy(self.rows[token])

        from selfservice import sync
        with patch.object(sync.TandoorClient, 'entries', entries), patch.object(worker, 'REQUESTS_PER_CONNECTION', 22):
            for _ in range(7):
                await self.cycle()
        self.assertTrue(all(size > 200 for size in collections))
        self.assertTrue(set(map(str, normal_ids)) <= self.current()['links'].keys())
        self.assertEqual({item for _, item, _ in self.deliveries},
                         {source_item_uuid(document, str(key)) for key in normal_ids})
        self.assertEqual(len(self.deliveries), len(normal_ids))
        self.assertEqual(self.current()['last_error'], 'operation_uncertain')
        pending = pending_intents(self.vault, 1, document['connection_id'])
        self.assertEqual({op['operation_id'] for op in pending},
                         {op['operation_id'] for op in original_intents.values()} - {verified['operation_id']})

    async def test_repeated_readback_deadline_leaves_turns_for_normal_sync(self):
        from selfservice import ledger, sync
        document = self.current()
        token = document['tandoor_token']
        self.rows[token] = [row(key, [7]) for key in (1, 100)]
        owner = SynchronizationCoordinator(self.vault, 1, document['connection_id'])
        t = snapshot_entry(self.rows[token][0])
        op = owner.begin(document, '1', 'bring_add', t, None, t, expected(t))
        owner.uncertain(document, op)
        inspecting = False
        timed_out = 0
        matches = ledger.recovery_configuration_matches

        def mark_readback(*args):
            nonlocal inspecting
            inspecting = matches(*args)
            return inspecting

        async def entries(client):
            nonlocal inspecting, timed_out
            if inspecting:
                inspecting = False
                timed_out += 1
                await asyncio.Future()
            return deepcopy(self.rows[token])

        with patch.object(ledger, 'recovery_configuration_matches', side_effect=mark_readback), \
                patch.object(sync.TandoorClient, 'entries', entries), patch.object(worker, 'CONNECTION_SECONDS', .25):
            await self.cycle()
            self.assertFalse(self.deliveries)
            await self.cycle()
            self.rows[token].append(row(101, [7]))
            await self.cycle()
            await self.cycle()
        self.assertEqual(timed_out, 2)
        self.assertEqual(set(self.current()['links']), {'100', '101'})
        self.assertEqual(len(self.deliveries), 2)
        [pending] = pending_intents(self.vault, 1, document['connection_id'])
        self.assertEqual(pending['operation_id'], op['operation_id'])
        self.assertEqual(pending['state'], 'uncertain')

    async def test_missing_detail_backlog_does_not_starve_normal_sync_across_visits(self):
        document = self.current()
        token = document['tandoor_token']
        for key in range(1, 61):
            t = snapshot_entry(row(key, [7]))
            document['links'][str(key)] = {'t': t, 'b': expected(t), 'missing': 0}
            self.items['bring-list'][source_item_uuid(document, str(key))] = expected(t)
        self.vault.save_connection(1, document['connection_id'], document)
        normal_ids = (100, 101, 102)
        self.rows[token] = ([row(key, [7]) for key in normal_ids] +
                            [{**row(key, [7]), 'checked': True} for key in range(200, 400)])
        detail_keys = set()

        async def missing(_, __, key):
            charge_request()
            detail_keys.add(key)
            return None

        with patch('selfservice.sync.tandoor_detail', side_effect=missing), patch.object(worker, 'REQUESTS_PER_CONNECTION', 18):
            for _ in range(7):
                await self.cycle()
        self.assertTrue(set(map(str, normal_ids)) <= self.current()['links'].keys())
        self.assertEqual({item for _, item, _ in self.deliveries},
                         {source_item_uuid(document, str(key)) for key in normal_ids})
        self.assertEqual(len(self.deliveries), len(normal_ids))
        self.assertIn('60', detail_keys)
        self.assertTrue(detail_keys <= self.current()['detail_probe_backoff'].keys())


class HealthTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.calls = 0
        remote = web.Application()

        async def identity(_):
            self.calls += 1
            return web.json_response([{'user': {'id': 123456789}}])
        remote.router.add_get('/api/user-preference/', identity)
        self.remote = await self.enterAsyncContext(TestServer(remote))
        self.origin = str(self.remote.make_url('/')).rstrip('/')
        self.enterContext(patch.object(ui, 'BASE', self.origin))
        self.enterContext(patch.object(ui, 'DATA', self.directory))
        self.enterContext(patch.object(ui, 'worker', self.idle))
        binding = InstanceBinding(self.origin, 'efd401d9-b193-4119-b1dd-178cd5c76869')
        self.client = await self.enterAsyncContext(TestClient(TestServer(ui.make_app(binding))))
        self.app = self.client.server.app

    async def idle(self, _):
        await asyncio.Future()

    async def status(self, path):
        response = await self.client.get(path, headers={'Cookie': 'sessionid=synthetic-private-cookie'})
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        return response.status, await response.text()

    async def test_health_distinguishes_progress_stall_and_stopped_without_private_data(self):
        self.assertEqual(await self.status('/health'), (200, 'ok'))
        self.assertEqual(await self.status('/health/worker'), (503, 'starting'))
        state = self.app['worker_state']
        await worker.run_cycle(self.app)
        self.assertEqual(await self.status('/health/worker'), (200, 'ok'))
        state.storage_available = False
        self.assertEqual(await self.status('/health/worker'), (503, 'unavailable'))
        state.running = True
        state.last_progress -= worker.CONNECTION_SECONDS + worker.STALL_GRACE + 1
        self.assertEqual(await self.status('/health/worker'), (503, 'stalled'))
        self.assertEqual(await self.status('/health'), (200, 'ok'))
        task = self.app['worker_task']
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        self.assertEqual(await self.status('/health/worker'), (503, 'stopped'))
        self.assertEqual(self.calls, 0)

    async def test_transient_upstream_failure_does_not_change_health_contract(self):
        from test_connections import state
        vault = self.app['vault']
        vault.create_connection(1, {**state(), 'schema': 2, 'tandoor_url': self.origin})
        with patch.object(worker, 'sync_profile', side_effect=BridgeError('synthetic remote error')):
            await worker.run_cycle(self.app)
        self.assertEqual(await self.status('/health/worker'), (200, 'ok'))
        self.assertEqual(vault.get(1)['last_error'], 'sync_failed')

    async def test_real_shared_transport_charges_each_request_and_restores_ui_access(self):
        url = self.origin + '/api/user-preference/'
        with visit_budget(time.monotonic() + 3, 2):
            for _ in range(2):
                await ui.api_json(self.app['http'], url)
            with self.assertRaises(WorkLimit):
                await ui.api_json(self.app['http'], url)
        self.assertEqual(self.calls, 2)
        await ui.api_json(self.app['http'], url)
        self.assertEqual(self.calls, 3)
