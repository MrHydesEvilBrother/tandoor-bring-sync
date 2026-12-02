"""Owner-bound reads, selected-connection writes and owner-only creation locks."""
import asyncio
from contextlib import asynccontextmanager

from .connections import ConnectionConflict, connection_id, user_id


def owner_connections(vault, uid):
    """Read only this owner's encrypted documents; never use a global scan."""
    user_id(uid)
    rows = vault.list_connections(uid)
    for row in rows:
        connection_id(row['connection_id'])
        if row['user_id'] != uid:
            raise PermissionError('Connection owner mismatch')
    return rows


def owner_connection(vault, uid, cid):
    user_id(uid)
    connection_id(cid)
    return vault.get_connection(uid, cid)


def single_connection(vault, uid):
    rows = owner_connections(vault, uid)
    if len(rows) > 1:
        raise ConnectionConflict('source_multiple_paused')
    return rows[0] if rows else None


@asynccontextmanager
async def owner_read_lock(app, uid):
    """Readers take only the owner lock, never then wait on a connection lock.

    Read fresh documents after waiting. Do not mutate or acquire configuration
    locks inside this context; writers retain connection-then-owner ordering.
    """
    user_id(uid)
    lock = app['locks'].setdefault(uid, asyncio.Lock())
    async with lock:
        yield


@asynccontextmanager
async def configuration_lock(app, uid, cid=None, *, creating=False):
    """Never take an owner lock before waiting for a worker's connection lock."""
    record = None if creating else (owner_connection(app['vault'], uid, cid) if cid else single_connection(app['vault'], uid))
    if cid and record is None:
        raise ConnectionConflict('setup_changed')
    if record is None:
        async with app['locks'].setdefault(uid, asyncio.Lock()):
            yield
    else:
        async with app['connection_locks'].setdefault(record['connection_id'], asyncio.Lock()):
            async with app['locks'].setdefault(uid, asyncio.Lock()):
                current = owner_connection(app['vault'], uid, record['connection_id']) if cid else single_connection(app['vault'], uid)
                if current is None or current['connection_id'] != record['connection_id']:
                    raise ConnectionConflict('setup_changed')
                yield
