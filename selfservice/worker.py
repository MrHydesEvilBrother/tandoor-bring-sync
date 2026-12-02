"""Serial, time-sliced synchronization with private scheduler progress."""
import asyncio
from bisect import bisect_right
from contextlib import AsyncExitStack
from copy import deepcopy
from dataclasses import dataclass, field
import sqlite3
import time

import aiohttp
from bridge.config import BridgeError
from bridge.bring import BringAuthenticationError, BringIdentityError

from .connections import pause_reason
from .coordination import SynchronizationCoordinator
from .ledger import LedgerError
from .ownership import MAX_CATALOG
from .instance import InstanceBindingError
from .sync import retain_detail_probes, sync_profile
from .reactivation import invalidate_baselines
from .diagnostics import operator_event
from .work_budget import VisitProgress, WorkLimit, checkpoint, visit_budget


WORKER_INTERVAL = 60
CONNECTION_SECONDS = 45
CYCLE_SECONDS = 180
CONNECTIONS_PER_CYCLE = 24
REQUESTS_PER_CONNECTION = 240
FAILURE_SAVE_SECONDS = 0.25
STALL_GRACE = 15


@dataclass
class WorkerState:
    cursor: tuple | None = None
    visits: dict[tuple[int, str], VisitProgress] = field(default_factory=dict)
    running: bool = False
    completed: bool = False
    storage_available: bool = True
    last_progress: float = 0

    def health(self, task):
        if task is None:
            return 'starting'
        if task.done():
            return 'stopped'
        limit = (CONNECTION_SECONDS if self.running else WORKER_INTERVAL) + STALL_GRACE
        if time.monotonic() - self.last_progress > limit:
            return 'stalled'
        if not self.storage_available:
            return 'unavailable'
        return 'ok' if self.completed else 'starting'

    def progress(self):
        self.last_progress = time.monotonic()


def failure_reason(error):
    if isinstance(error, LedgerError):
        code = str(error)
        return code if code in ('ledger_capacity', 'activation_capacity') else 'ownership_conflict'
    if isinstance(error, (BringAuthenticationError, BringIdentityError)):
        return 'access_denied'
    if isinstance(error, (WorkLimit, TimeoutError)):
        return 'work_limit'
    if isinstance(error, (BridgeError, aiohttp.ClientError)):
        return 'remote_read_error'
    return 'storage_unavailable' if isinstance(error, sqlite3.Error) else 'internal_error'


def unavailable(app, state):
    state.storage_available = False
    if not app.get('_diagnostics_unavailable'):
        operator_event('diagnostics_unavailable', 'storage_unavailable')
        app['_diagnostics_unavailable'] = True


def _catalog(vault, instance, cache):
    if instance is not None:
        vault.require_instance(instance)
    documents = vault.worker_documents(cache, limit=MAX_CATALOG)
    if instance is not None and any(row['tandoor_url'] != instance.origin for row in documents):
        raise InstanceBindingError('Worker catalog origin differs from the vault binding')
    return documents


def _clear_removal_timers(document, pending):
    for key, link in document['links'].items():
        if key not in pending:
            link.pop('deletion_candidate', None)


def _record_failure(vault, coordinator, uid, cid, error):
    # Never save the engine's mutable snapshot after interrupted delivery.
    with visit_budget(time.monotonic() + FAILURE_SAVE_SECONDS, REQUESTS_PER_CONNECTION):
        latest = vault.get_connection(uid, cid)
        if latest is None or latest.get('superseded_by'):
            return
        pending_keys = {op['entry_id'] for op in coordinator.pending()}
        _clear_removal_timers(latest, pending_keys)
        if isinstance(error, (WorkLimit, TimeoutError)):
            invalidate_baselines(latest, pending_keys)
        latest['last_error'] = ('operation_uncertain' if pending_keys else
                                'ownership_conflict' if isinstance(error, LedgerError) else 'sync_failed')
        vault.save_connection(uid, cid, latest, diagnostic_reason=failure_reason(error))


async def _visit(app, uid, cid, deadline, cache, state):
    lock = app['connection_locks'].setdefault(cid, asyncio.Lock())
    async with AsyncExitStack() as locks:
        # Count lock contention against the visit, using the same lock order as
        # configuration and recovery forms. No failure write before both locks.
        async with asyncio.timeout(max(0, deadline - time.monotonic())):
            await locks.enter_async_context(lock)
            await locks.enter_async_context(app['locks'].setdefault(uid, asyncio.Lock()))
        vault = app['vault']
        current = None
        coordinator = SynchronizationCoordinator(vault, uid, cid)
        visit_timeout = asyncio.timeout(max(0, deadline - time.monotonic()))
        try:
            progress = state.visits.setdefault((uid, cid), VisitProgress())
            with visit_budget(deadline, REQUESTS_PER_CONNECTION, progress=progress):
                async with visit_timeout:
                    checkpoint()
                    live = _catalog(vault, app.get('instance_binding'), cache)
                    current = next((deepcopy(row) for row in live
                                    if (row['user_id'], row['connection_id']) == (uid, cid)), None)
                    if current is None or current.get('superseded_by'):
                        return
                    reason = pause_reason(current, live)
                    if reason:
                        pending_keys = {op['entry_id'] for op in coordinator.pending()}
                        _clear_removal_timers(current, pending_keys)
                        retain_detail_probes(current, pending_keys)
                        invalidate_baselines(current, pending_keys)
                        current['pause_reason'] = reason
                        vault.save_connection(uid, cid, current)
                        return
                    current.pop('pause_reason', None)
                    await sync_profile(current, app['http'], coordinator.save, ownership=coordinator)
        except InstanceBindingError:
            raise
        except Exception as error:
            if not isinstance(error, WorkLimit) and not visit_timeout.expired():
                state.visits.pop((uid, cid), None)
            if current is None:
                if not isinstance(error, (WorkLimit, TimeoutError)):
                    unavailable(app, state)
                return
            try:
                _record_failure(vault, coordinator, uid, cid, error)
            except InstanceBindingError:
                raise
            except Exception:
                # A committed attempt still fences the operation if even
                # this bounded status update cannot be saved.
                unavailable(app, state)


async def run_cycle(app):
    state = app.setdefault('worker_state', WorkerState())
    if state.running:
        return
    state.running = True
    state.progress()
    deadline = state.last_progress + CYCLE_SECONDS
    vault = app['vault']
    cache = {}
    try:
        documents = _catalog(vault, app.get('instance_binding'), cache)
        state.storage_available = True
        keys = [(d['user_id'], d['connection_id']) for d in documents if not d.get('superseded_by')]
        state.visits = {key: state.visits[key] for key in keys if key in state.visits}
        start = bisect_right(keys, state.cursor) if state.cursor is not None else 0
        for uid, cid in (keys[start:] + keys[:start])[:CONNECTIONS_PER_CYCLE]:
            if time.monotonic() >= deadline:
                break
            state.cursor = (uid, cid)
            try:
                await _visit(app, uid, cid, min(deadline, time.monotonic() + CONNECTION_SECONDS), cache, state)
            except TimeoutError:
                # Only lock acquisition can time out before entering _visit's
                # error boundary. Neither lock grants a synchronization right.
                operator_event('worker_limited', 'work_limit')
            state.progress()
        live_ids = set(cache)  # The next cycle refetches the catalog; locks cannot confer ownership.
        for cid, lock in list(app['connection_locks'].items()):
            if cid not in live_ids and not lock.locked():
                app['connection_locks'].pop(cid, None)
        if state.storage_available:
            app.pop('_diagnostics_unavailable', None)
    except Exception:
        # Unknown ownership cannot be omitted from the catalog.
        unavailable(app, state)
    finally:
        state.running = False
        state.completed = True
        state.progress()
