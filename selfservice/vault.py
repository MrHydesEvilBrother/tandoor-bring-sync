"""Encrypted connection/ledger storage, strict startup and connection adapters."""
from contextlib import contextmanager
from copy import deepcopy
import hmac
from itertools import chain
import json
import os
import sqlite3
import time
from pathlib import Path
import uuid

from cryptography.fernet import Fernet, InvalidToken

from .connections import (CREDENTIAL_FIELDS, ConnectionConflict, collision, connection_id, origin_key, user_id, validate_document)
from .instance import InstanceBinding, InstanceBindingError


# Version 5 remains readable for offline inspection and explicit adoption.
STORAGE_VERSION = 5
BOUND_STORAGE_VERSION = 6
BINDING_DDL = ('CREATE TABLE tandoor_binding (singleton INTEGER PRIMARY KEY CHECK (singleton=1), '
               'ciphertext BLOB NOT NULL)')
STORAGE_TABLES = {'connections', 'ownership_operations', 'ownership_claims',
                  'ownership_assignments', 'sync_intents'}
LEDGER_DDL = (
    'CREATE TABLE ownership_operations (id TEXT PRIMARY KEY NOT NULL, owner_key TEXT NOT NULL, '
    'revision INTEGER NOT NULL, ciphertext BLOB NOT NULL)',
    'CREATE INDEX ownership_operations_owner ON ownership_operations(owner_key)',
    'CREATE TABLE ownership_claims (identity_key TEXT PRIMARY KEY NOT NULL, '
    'operation_id TEXT NOT NULL, ciphertext BLOB NOT NULL)',
    'CREATE INDEX ownership_claims_operation ON ownership_claims(operation_id)',
)
AUTHORITY_DDL = (
    'CREATE TABLE ownership_assignments (identity_key TEXT PRIMARY KEY NOT NULL, ciphertext BLOB NOT NULL)',
    'CREATE TABLE sync_intents (identity_key TEXT PRIMARY KEY NOT NULL, owner_key TEXT NOT NULL, '
    'revision INTEGER NOT NULL, ciphertext BLOB NOT NULL)',
    'CREATE INDEX sync_intents_owner ON sync_intents(owner_key)',
)
SQLITE_STAT_COLUMNS = {
    'sqlite_stat1': ('tbl', 'idx', 'stat'),
    'sqlite_stat2': ('tbl', 'idx', 'sampleno', 'sample'),
    'sqlite_stat3': ('tbl', 'idx', 'neq', 'nlt', 'ndlt', 'sample'),
    'sqlite_stat4': ('tbl', 'idx', 'neq', 'nlt', 'ndlt', 'sample'),
}


def _json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate encrypted JSON field')
        result[key] = value
    return result


def _invalid_constant(_):
    raise ValueError('Invalid encrypted JSON number')


class Vault:
    def __init__(self, directory, *, instance=None, adopt=False):
        self.directory = Path(directory)
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        keyfile = self.directory / 'vault.key'
        database = self.directory / 'profiles.sqlite3'
        fresh = not keyfile.exists()
        if adopt and (fresh or instance is None):
            raise InstanceBindingError('Adoption requires an existing vault and an explicit Tandoor instance')
        if fresh:
            if any(self.directory.glob('profiles.sqlite3*')):
                raise RuntimeError('Vault key is missing; restore the original key from backup')
            fd = os.open(keyfile, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'wb') as stream:
                stream.write(Fernet.generate_key())
                stream.flush()
                os.fsync(stream.fileno())
            # Only this first-time initializer may create a database. An interrupted
            # first installation is intentionally not indistinguishable from data loss.
            fd = os.open(database, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(fd)
        elif not database.is_file() or database.stat().st_size == 0:
            raise RuntimeError('Vault database is missing or empty; stop the service, check the data volume '
                               'mount and restore the matching complete backup with the original key')
        if keyfile.stat().st_mode & 0o077:
            raise RuntimeError('Insecure permissions for vault.key')
        self.key_bytes = keyfile.read_bytes()
        self.key = Fernet(self.key_bytes)
        # mode=rw must not recreate a file that disappears after the checks above.
        self.db = None
        self._transaction_active = False
        self._transaction_token = None
        self._runtime_instance = None
        try:
            self.db = sqlite3.connect(database.absolute().as_uri() + '?mode=rw', uri=True, isolation_level=None)
            self._fresh = fresh
            # Inspect before WAL setup can write to incomplete existing storage.
            self._check_schema()
            self.db.execute('PRAGMA journal_mode=WAL')
            self.db.execute('PRAGMA synchronous=FULL')
            self._initialize(instance, adopt)
            self._fresh = False
            self._runtime_instance = instance
        except sqlite3.DatabaseError as error:
            if self.db is not None:
                self.db.close()
            raise RuntimeError('Vault database could not be validated; stop the service and restore '
                               'the matching complete backup with the original key') from error
        except BaseException:
            if self.db is not None:
                self.db.close()
            raise

    @contextmanager
    def _transaction(self, *, deadline=None):
        # A public method called by an internal coordinator must never commit
        # its caller's work, even when the nested failure is caught by a caller.
        if self._transaction_active or self.db.in_transaction:
            raise RuntimeError('Nested vault transaction prohibited')
        from .activation import check_deadline
        from .work_budget import current_budget
        budget = current_budget.get()
        if deadline is None and budget is not None:
            deadline = budget.deadline
        def check_time():
            if budget is not None:
                budget.check_time()
            if deadline is not None:
                check_deadline(deadline)
        if deadline is None:
            self.db.execute('BEGIN IMMEDIATE')
        else:
            check_time()
            previous = self.db.execute('PRAGMA busy_timeout').fetchone()[0]
            remaining = max(0, int((deadline - time.monotonic()) * 1000))
            self.db.execute(f'PRAGMA busy_timeout={min(previous, remaining)}')
            try:
                try:
                    self.db.execute('BEGIN IMMEDIATE')
                finally:
                    self.db.execute(f'PRAGMA busy_timeout={previous}')
            except sqlite3.Error as error:
                if self.db.in_transaction:
                    self.db.execute('ROLLBACK')
                if getattr(error, 'sqlite_errorcode', None) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                    if budget is not None:
                        budget.check_time()
                        raise
                    key = 'activation_timeout' if remaining <= previous else 'activation_unavailable'
                    raise ConnectionConflict(key) from None
                raise
        self._transaction_active = True
        self._transaction_token = object()
        self._diagnostic_events = []
        try:
            if self._runtime_instance is not None:
                self.require_instance(self._runtime_instance)
            check_time()
            yield
            check_time()
            self.db.execute('COMMIT')
            from .diagnostics import operator_event
            for row in self._diagnostic_events:
                try:
                    operator_event(row['event'], row['reason'], at=row['at'])
                except Exception:
                    pass  # A committed safety transition cannot be undone by logging.
        except BaseException:
            if self.db.in_transaction:
                self.db.execute('ROLLBACK')
            raise
        finally:
            self._transaction_active = False
            self._transaction_token = None
            self._diagnostic_events = []

    def _require_transaction(self):
        """Internal writers require the authoritative Vault transaction wrapper."""
        if not self._transaction_active or not self.db.in_transaction:
            raise RuntimeError('Vault transaction required')
        return self._transaction_token

    def _encrypt(self, data):
        return self.key.encrypt(json.dumps(data, ensure_ascii=False, allow_nan=False,
                                          separators=(',', ':')).encode())

    def _decrypt(self, ciphertext, uid, *, schema, cid=None, revision=None, legacy_superseded=False):
        try:
            data = json.loads(self.key.decrypt(ciphertext), object_pairs_hook=_json_object,
                              parse_constant=_invalid_constant)
            validate_document(data, schema=schema, legacy_superseded=legacy_superseded)
            if data['user_id'] != uid or (schema == 2 and
                    (data['connection_id'] != cid or data['revision'] != revision)):
                raise ValueError()
            return data
        except (InvalidToken, ValueError, KeyError, TypeError, OverflowError, RecursionError):
            raise RuntimeError('Encrypted connection state is corrupt') from None

    def _initialize(self, instance, adopt):
        from .ledger import validate_storage, validate_authority
        with self._transaction():
            version = self._check_schema()
            if version == 0:
                self.db.execute('CREATE TABLE connections (id TEXT PRIMARY KEY NOT NULL, uid INTEGER NOT NULL, '
                                'revision INTEGER NOT NULL, ciphertext BLOB NOT NULL)')
                self.db.execute('CREATE INDEX connections_owner ON connections(uid)')
                for statement in LEDGER_DDL + AUTHORITY_DDL:
                    self.db.execute(statement)
                self.db.execute(f'PRAGMA user_version={STORAGE_VERSION}')
            if version == STORAGE_VERSION and instance is not None and not adopt:
                raise InstanceBindingError('Existing vault is unbound; follow the offline adoption procedure')
            stored = self._binding() if version == BOUND_STORAGE_VERSION else instance
            if instance is not None and stored != instance:
                raise InstanceBindingError('Configured Tandoor installation does not match the vault binding')
            # Compare the exact configured origin. An equivalent URL spelling
            # can still seed a different deterministic item UUID.
            scrubbed = []
            for cid, uid, revision, ciphertext in self.db.execute('SELECT * FROM connections ORDER BY id'):
                document = self._decrypt(ciphertext, uid, schema=2, cid=cid, revision=revision, legacy_superseded=True)
                if stored is not None and document['tandoor_url'] != stored.origin:
                    raise InstanceBindingError('Stored connections refer to a different Tandoor origin')
                if document.get('superseded_by') and 'tandoor_token' in document:
                    for field in CREDENTIAL_FIELDS:
                        del document[field]
                    scrubbed.append((self._encrypt(document), cid))
            self.db.executemany('UPDATE connections SET ciphertext=? WHERE id=?', scrubbed)
            operations, _ = validate_storage(self)
            assignments, intents = validate_authority(self)
            if stored is not None:
                origin = origin_key(stored.origin)
                identities = chain(
                    (identity for op in operations.values() for identity in op['identities']),
                    (holder['identity'] for a in assignments.values() for holder in a['holders']),
                    (intent['identity'] for intent in intents.values()),
                )
                if any(i['kind'] == 'item' and tuple(i['origin']) != origin for i in identities):
                    raise InstanceBindingError('Stored ownership history refers to a different Tandoor origin')
            if instance is not None and version != BOUND_STORAGE_VERSION:
                self.db.execute(BINDING_DDL)
                self.db.execute('INSERT INTO tandoor_binding VALUES (1, ?)', (self._encrypt(instance.document()),))
                self.db.execute(f'PRAGMA user_version={BOUND_STORAGE_VERSION}')
            self._check_schema()

    def _binding(self):
        try:
            rows = self.db.execute('SELECT singleton,ciphertext FROM tandoor_binding').fetchall()
            if len(rows) != 1 or rows[0][0] != 1:
                raise ValueError
            value = json.loads(self.key.decrypt(rows[0][1]), object_pairs_hook=_json_object,
                               parse_constant=_invalid_constant)
            if (type(value) is not dict or set(value) != {'version', 'origin', 'instance_id'} or
                    type(value['version']) is not int or value['version'] != 1):
                raise ValueError
            return InstanceBinding(value['origin'], value['instance_id'])
        except (InvalidToken, ValueError, TypeError, sqlite3.Error, InstanceBindingError, RecursionError):
            raise InstanceBindingError('Vault binding is missing or invalid; restore a matching backup') from None

    def require_instance(self, expected):
        stored = self._binding()
        if stored != expected:
            raise InstanceBindingError('Configured Tandoor installation does not match the vault binding')
        return stored

    def _check_columns(self, table, expected):
        info = self.db.execute(f'PRAGMA table_xinfo({table})').fetchall()
        columns = [(r[1], r[2], r[3], r[5]) for r in info]
        layout = {
            'connections': [('id', 'TEXT', 1, 1), ('uid', 'INTEGER', 1, 0),
                            ('revision', 'INTEGER', 1, 0), ('ciphertext', 'BLOB', 1, 0)],
            'ownership_assignments': [('identity_key', 'TEXT', 1, 1), ('ciphertext', 'BLOB', 1, 0)],
            'sync_intents': [('identity_key', 'TEXT', 1, 1), ('owner_key', 'TEXT', 1, 0),
                             ('revision', 'INTEGER', 1, 0), ('ciphertext', 'BLOB', 1, 0)],
            'ownership_operations': [('id', 'TEXT', 1, 1), ('owner_key', 'TEXT', 1, 0),
                                    ('revision', 'INTEGER', 1, 0), ('ciphertext', 'BLOB', 1, 0)],
            'ownership_claims': [('identity_key', 'TEXT', 1, 1), ('operation_id', 'TEXT', 1, 0),
                                ('ciphertext', 'BLOB', 1, 0)],
        }[table]
        if (columns != layout or [c[0] for c in columns] != expected or
                any(r[4] is not None or r[6] for r in info) or
                self.db.execute(f'PRAGMA foreign_key_list({table})').fetchall()):
            raise RuntimeError('Unexpected vault table layout')

    def _check_schema(self):
        version = self.db.execute('PRAGMA user_version').fetchone()[0]
        tables = {r[0] for r in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table in tables & SQLITE_STAT_COLUMNS.keys():
            info = self.db.execute(f'PRAGMA table_xinfo({table})').fetchall()
            if (tuple(r[1] for r in info) != SQLITE_STAT_COLUMNS[table] or
                    any(r[2] or r[3] or r[4] is not None or r[5] or r[6] for r in info)):
                raise RuntimeError('Unexpected SQLite statistics table layout')
        tables -= SQLITE_STAT_COLUMNS.keys()
        if self.db.execute("SELECT 1 FROM sqlite_master WHERE type IN ('view','trigger')").fetchone():
            raise RuntimeError('Unexpected vault schema objects; restore a compatible backup')
        if version == BOUND_STORAGE_VERSION:
            row = self.db.execute("SELECT sql FROM sqlite_master WHERE name='tandoor_binding'").fetchone()
            if (row != (BINDING_DDL,) or 'tandoor_binding' not in tables or
                    self.db.execute('PRAGMA index_list(tandoor_binding)').fetchall()):
                raise InstanceBindingError('Vault binding schema is missing or invalid; restore a matching backup')
            self._binding()
            tables.remove('tandoor_binding')
        if version in (STORAGE_VERSION, BOUND_STORAGE_VERSION) and tables == STORAGE_TABLES:
            self._check_columns('connections', ['id', 'uid', 'revision', 'ciphertext'])
            self._check_indexes('connections', 'id', 'connections_owner', 'uid')
            self._check_columns('ownership_operations', ['id', 'owner_key', 'revision', 'ciphertext'])
            self._check_columns('ownership_claims', ['identity_key', 'operation_id', 'ciphertext'])
            self._check_indexes('ownership_operations', 'id', 'ownership_operations_owner', 'owner_key')
            self._check_indexes('ownership_claims', 'identity_key', 'ownership_claims_operation', 'operation_id')
            for statement in LEDGER_DDL + AUTHORITY_DDL:
                name = statement.split(' ', 3)[2]
                stored = self.db.execute('SELECT sql FROM sqlite_master WHERE name=?', (name,)).fetchone()
                if stored is None or stored[0] != statement:
                    raise RuntimeError('Unexpected ownership ledger schema layout')
            self._check_columns('ownership_assignments', ['identity_key', 'ciphertext'])
            self._check_columns('sync_intents', ['identity_key', 'owner_key', 'revision', 'ciphertext'])
            self._check_indexes('sync_intents', 'identity_key', 'sync_intents_owner', 'owner_key')
            indexes = self.db.execute('PRAGMA index_list(ownership_assignments)').fetchall()
            if len(indexes) != 1 or indexes[0][1:] != ('sqlite_autoindex_ownership_assignments_1', 1, 'pk', 0):
                raise RuntimeError('Unexpected ownership assignment indexes')
        elif 0 <= version < STORAGE_VERSION and tables:
            raise RuntimeError('Earlier beta storage requires a clean installation on a new data volume')
        elif not (self._fresh and version == 0 and not tables):
            raise RuntimeError('Unexpected or empty vault storage schema; check the data volume mount '
                               'and restore a compatible complete backup with the original key')
        if self.db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
            raise RuntimeError('Vault database integrity check failed; restore a compatible complete backup')
        return version

    def _check_indexes(self, table, primary, secondary_name, secondary_column):
        indexes = self.db.execute(f'PRAGMA index_list({table})').fetchall()
        if len(indexes) != 2:
            raise RuntimeError('Unexpected vault index layout')
        for _, name, unique, origin, partial in indexes:
            is_primary = name == f'sqlite_autoindex_{table}_1' and unique == 1 and origin == 'pk'
            if partial or (not is_primary and (name != secondary_name or unique or origin != 'c')):
                raise RuntimeError('Unexpected vault index layout')
            columns = self.db.execute('PRAGMA index_xinfo("' + name.replace('"', '""') + '")').fetchall()
            expected = primary if is_primary else secondary_column
            if [(r[2], r[3], r[4]) for r in columns if r[5]] != [(expected, 0, 'BINARY')]:
                raise RuntimeError('Unexpected vault index layout')

    def worker_documents(self, cache, *, limit=None):
        """Fresh trusted ownership scan; cache decoded rows only for an exact match.

        The worker owns this cycle-local cache and must not mutate these documents.
        Its mutable engine state must be a deep copy of a current document.
        """
        fresh = {}
        for row in self.db.execute('SELECT id,uid,revision,ciphertext FROM connections ORDER BY uid,id'):
            if limit is not None and len(fresh) >= limit:
                raise ConnectionConflict('activation_capacity')
            cid, uid, revision, ciphertext = row
            previous = cache.get(cid)
            document = (previous[1] if previous and previous[0] == row else
                        self._decrypt(ciphertext, uid, schema=2, cid=cid, revision=revision))
            fresh[cid] = (row, document)
        cache.clear()
        cache.update(fresh)
        return [document for _, document in fresh.values()]

    def connection_refs(self):
        """Trusted worker enumeration only; never expose all owners via an HTTP route."""
        return [(uid, cid) for cid, uid in self.db.execute('SELECT id,uid FROM connections ORDER BY uid,id')]

    def get_connection(self, uid, cid):
        user_id(uid)
        connection_id(cid)
        row = self.db.execute('SELECT revision,ciphertext FROM connections WHERE uid=? AND id=?', (uid, cid)).fetchone()
        return None if row is None else self._decrypt(row[1], uid, schema=2, cid=cid, revision=row[0])

    def list_connections(self, uid):
        user_id(uid)
        return [self.get_connection(uid, r[0]) for r in
                self.db.execute('SELECT id FROM connections WHERE uid=? ORDER BY id', (uid,))]

    def check_candidate(self, uid, candidate, *, exclude_cid=None):
        user_id(uid)
        if candidate['user_id'] != uid:
            raise PermissionError('Connection owner mismatch')
        if exclude_cid is not None and self.get_connection(uid, exclude_cid) is None:
            raise PermissionError('Connection owner mismatch')
        reason = collision(candidate, [self.get_connection(owner, cid) for owner, cid in self.connection_refs()
                                       if cid != exclude_cid])
        if reason:
            raise ConnectionConflict(reason)

    def create_connection(self, uid, data, *, cid=None):
        """Compatibility creation primitive; reviewed web setup uses activate_connection."""
        user_id(uid)
        if data.get('user_id') != uid:
            raise PermissionError('Connection owner mismatch')
        if data.get('schema') != 2 or any(k in data for k in
                ('connection_id', 'revision', 'independent_active', 'replacement', 'superseded_by',
                 'credential_generation', 'credential_recovery')):
            raise ValueError('New connection requires schema 2 without storage metadata')
        cid = str(uuid.uuid4()) if cid is None else connection_id(cid)
        document = {**data, 'connection_id': cid, 'revision': 0}
        validate_document(document, schema=2)
        with self._transaction():
            self._validate_authority()
            if self.db.execute('SELECT 1 FROM connections WHERE id=?', (cid,)).fetchone():
                raise ConnectionConflict('duplicate_connection')
            self.check_candidate(uid, document)
            self.db.execute('INSERT INTO connections VALUES (?,?,?,?)', (cid, uid, 0, self._encrypt(document)))
            self._project(document)
        return self.get_connection(uid, cid)

    def activate_connection(self, uid, data, *, cid, evidence):
        """Reviewed B2 creation: reserve scopes and insert atomically or change nothing."""
        from .activation import ActivationEvidence, reserve_activation, mark_reviewed_owner
        user_id(uid); connection_id(cid)
        if data.get('user_id') != uid:
            raise PermissionError('Connection owner mismatch')
        if data.get('schema') != 2 or any(k in data for k in
                ('connection_id', 'revision', 'independent_active', 'replacement', 'superseded_by',
                 'credential_generation', 'credential_recovery')):
            raise ValueError('Invalid activation document')
        candidate = {**data, 'connection_id': cid, 'revision': 0}
        validate_document(candidate, schema=2)
        if not isinstance(evidence, ActivationEvidence):
            raise ConnectionConflict('activation_unavailable')
        with self._transaction(deadline=evidence.deadline):
            if self.db.execute('SELECT 1 FROM connections WHERE id=?', (cid,)).fetchone():
                raise ConnectionConflict('duplicate_connection')
            reserve_activation(self, candidate, evidence)
            document = {**candidate, 'independent_active': True}
            self.check_candidate(uid, document)
            self.db.execute('INSERT INTO connections VALUES (?,?,?,?)', (cid, uid, 0, self._encrypt(document)))
            self._project(document)
            mark_reviewed_owner(self, uid)
            self._validate_authority()
        return self.get_connection(uid, cid)

    def _save(self, uid, cid, data, *, resolving=None, completing=None, reactivation=None,
              diagnostics=(), diagnostic_reason='checks_failed'):
        self._require_transaction()
        if isinstance(data, dict) and (data.get('user_id'), data.get('connection_id')) != (uid, cid):
            raise PermissionError('Connection owner or identifier mismatch')
        current = self.get_connection(uid, cid)
        if current is None:
            raise RuntimeError('Connection no longer exists')
        if current.get('superseded_by'):
            raise ConnectionConflict('replacement_superseded')
        validate_document(data, schema=2)
        if current['links'] != data['links'] or current.get('reconciliation') != data.get('reconciliation'):
            self._validate_authority()
        from .ledger import check_pending_change
        check_pending_change(self, current, data, completing=completing)
        reactivating = None if reactivation is None else reactivation['entry_id']
        expected_targets = current.get('item_targets', {}).copy()
        if reactivation is not None:
            expected_targets[reactivating] = reactivation['identity']['bring_uuid']
        if expected_targets != data.get('item_targets', {}):
            raise ConnectionConflict('mapping_changed')
        for key in set(current['links']) | set(data['links']):
            previous = current['links'].get(key, {})
            next_link = data['links'].get(key, {})
            if key == reactivating:
                continue
            before, after = previous.get('resolved'), next_link.get('resolved')
            if before != after and not (before is None and key == resolving and after is not None):
                raise ConnectionConflict('mapping_changed')
            if (('suppression' in previous or before is not None) and
                    any(previous[field] != next_link.get(field) for field in ('t', 'b')) or
                    'suppression' in previous and 'suppression' not in next_link):
                raise ConnectionConflict('mapping_changed')
        # Configuration is immutable here. Future configuration changes need a
        # dedicated revalidated lifecycle; the worker only changes state/labels.
        for field in ('tandoor_url', 'list_id', 'bring_list_uuid', 'mode',
                      'tandoor_token', 'bring_email', 'bring_password', 'source_selection_active', 'source_config_revision',
                      'independent_active', 'auto_tandoor_delete', 'replacement', 'superseded_by',
                      'bring_account_uuid', 'credential_generation', 'credential_recovery'):
            if (field in data) != (field in current) or data.get(field) != current.get(field):
                raise ConnectionConflict('configuration_changed')
        if (('source_selection' in data) != ('source_selection' in current) or
                data.get('source_selection') != current.get('source_selection')):
            raise ConnectionConflict('configuration_changed')
        updated = {**data, 'revision': data['revision'] + 1}
        self._update_activity(current, updated, diagnostics, diagnostic_reason=diagnostic_reason)
        result = self.db.execute('UPDATE connections SET revision=?,ciphertext=? WHERE id=? AND uid=? AND revision=?',
                                 (updated['revision'], self._encrypt(updated), cid, uid, data['revision']))
        if result.rowcount != 1:
            raise ConnectionConflict('stale_connection')
        if reactivation is not None:
            from .ledger import activate_reactivation
            if completing != reactivation['operation_id']:
                raise ConnectionConflict('mapping_changed')
            activate_reactivation(self, current, updated, reactivation)
        if current['links'] != updated['links'] or current.get('reconciliation') != updated.get('reconciliation'):
            self._project(updated)
        return updated['revision']

    def _update_activity(self, current, updated, events=(), *, diagnostic_reason='checks_failed'):
        from .diagnostics import update_history
        self._require_transaction()
        self._diagnostic_events.extend(update_history(current, updated, events, failure_reason=diagnostic_reason))

    def _validate_authority(self):
        from .ledger import validate_storage, validate_authority
        self._require_transaction()
        validate_storage(self)
        validate_authority(self)

    def _project(self, document):
        from .ledger import project_connection
        project_connection(self, document)

    def save_connection(self, uid, cid, data, *, diagnostic_reason='checks_failed'):
        user_id(uid)
        connection_id(cid)
        with self._transaction():
            revision = self._save(uid, cid, data, diagnostic_reason=diagnostic_reason)
        # The engine saves repeatedly; advance its snapshot only after commit.
        data['revision'] = revision

    def configure_sources(self, uid, cid, expected_revision, selection, names, *, pending=None, activation=None, auto_delete=None):
        """Commit a reviewed source change. Caller holds connection then owner lock.

        This API preserves credentials, identity anchors and baselines; source/mode
        changes invalidate pending automatic-deletion candidates and detail probe backoff.
        The web lifecycle revalidates its session-bound preview before calling it.
        """
        from .activation import ActivationEvidence, mark_reviewed_owner, reserve_activation
        from .sources import SourceSelection, selection_for
        user_id(uid)
        connection_id(cid)
        if (not isinstance(selection, SourceSelection) or type(expected_revision) is not int or
                auto_delete is not None and type(auto_delete) is not bool):
            raise ValueError('Invalid source configuration')
        if activation is not None and not isinstance(activation, ActivationEvidence):
            raise ConnectionConflict('activation_unavailable')
        with self._transaction(deadline=activation.deadline if activation is not None else None):
            current = self.get_connection(uid, cid)
            if current is None or current['revision'] != expected_revision:
                raise ConnectionConflict('setup_changed')
            if current.get('superseded_by'):
                raise ConnectionConflict('replacement_superseded')
            if activation is None and (current.get('independent_active') or len(self.list_connections(uid)) != 1):
                raise ConnectionConflict('activation_unavailable')
            self._validate_authority()
            from .ledger import pending_intents
            if pending_intents(self, uid, cid):
                raise ConnectionConflict('operation_uncertain')
            if 'reconciliation' in current:
                raise ConnectionConflict('source_edit_pending')
            if activation is not None:
                proposed = {**current, 'source_selection': selection.document()}
                if auto_delete is not None:
                    proposed.pop('auto_tandoor_delete', None)
                    if auto_delete:
                        proposed['auto_tandoor_delete'] = True
                reserve_activation(self, proposed, activation)
            updated = deepcopy(current)
            if auto_delete is not None:
                updated.pop('auto_tandoor_delete', None)
                if auto_delete:
                    updated['auto_tandoor_delete'] = True
            for link in updated['links'].values():
                link.pop('deletion_candidate', None)
            if 'source_selection' not in current or selection != selection_for(current):
                updated.pop('detail_probe_backoff', None)
            updated.update(source_selection=selection.document(), source_selection_active=True,
                           source_sync_pending=True, source_config_revision=current.get('source_config_revision', 0) + 1,
                           source_names=deepcopy(names), revision=current['revision'] + 1)
            if activation is not None:
                updated['independent_active'] = True
            if pending is not None:
                updated['reconciliation'] = deepcopy(pending)
                if updated.get('last_error') == 'reconciliation_required':
                    # This new, explicit approval supersedes the unapproved-item pause.
                    # An existing persisted decision is never replaceable above.
                    updated['last_error'] = ''
            if updated.get('pause_reason') == 'source_selection_pending':
                updated.pop('pause_reason')
            self._update_activity(current, updated)
            validate_document(updated, schema=2)
            self.check_candidate(uid, updated, exclude_cid=cid)
            result = self.db.execute('UPDATE connections SET revision=?,ciphertext=? WHERE uid=? AND id=? AND revision=?',
                (updated['revision'], self._encrypt(updated), uid, cid, expected_revision))
            if result.rowcount != 1:
                raise ConnectionConflict('setup_changed')
            self._project(updated)
            if activation is not None:
                mark_reviewed_owner(self, uid)
            self._validate_authority()
        return self.get_connection(uid, cid)

    def delete_connection(self, uid, cid, *, expected_revision=None):
        user_id(uid)
        connection_id(cid)
        if expected_revision is not None and (type(expected_revision) is not int or expected_revision < 0):
            raise ValueError('Invalid connection revision')
        with self._transaction():
            current = self.get_connection(uid, cid)
            if current is not None:
                if current.get('superseded_by'):
                    raise ConnectionConflict('replacement_superseded')
                self._validate_authority()
                from .ledger import project_connection
                project_connection(self, current, disconnected=True)
            if expected_revision is None:
                self.db.execute('DELETE FROM connections WHERE uid=? AND id=?', (uid, cid))
            else:
                result = self.db.execute('DELETE FROM connections WHERE uid=? AND id=? AND revision=?',
                                         (uid, cid, expected_revision))
                if result.rowcount != 1:
                    raise ConnectionConflict('disconnect_changed')

    def retire_connection(self, uid, cid, *, expected_revision, expected_retirement):
        """Explicit reviewed disconnect with unresolved work: retain every hold.

        Ordinary delete/legacy adapters still reject unresolved intents. This
        path needs the exact reviewed intent binding, not a force/clear flag.
        """
        from .ledger import project_connection, retirement_review
        user_id(uid); connection_id(cid)
        if type(expected_revision) is not int or expected_revision < 0 or not isinstance(expected_retirement, str):
            raise ValueError('Invalid retirement evidence')
        with self._transaction():
            current = self.get_connection(uid, cid)
            if current is None or current['revision'] != expected_revision:
                raise ConnectionConflict('disconnect_changed')
            self._validate_authority()
            binding, count = retirement_review(self, uid, cid)
            if not count or not hmac.compare_digest(binding, expected_retirement):
                raise ConnectionConflict('disconnect_changed')
            project_connection(self, current, disconnected=True, retiring=True)
            result = self.db.execute('DELETE FROM connections WHERE uid=? AND id=? AND revision=?',
                                     (uid, cid, expected_revision))
            if result.rowcount != 1:
                raise ConnectionConflict('disconnect_changed')
            # No operation/claim is changed or released. The existing pending-
            # intent check keeps a disconnected destination globally fenced.
            self._validate_authority()

    def resolve_mapping(self, uid, cid, expected_revision, key, fingerprint, evidence):
        """Archive one identity using the existing guarded transition."""
        with self._transaction():
            self._resolve_mapping(uid, cid, expected_revision, key, fingerprint, evidence)

    def renew_reconciliation(self, uid, cid, expected_revision, fresh, lifetime, *, observed_at):
        """Fresh user-reviewed unused approvals only; retain each original forever."""
        from .recovery import renewable, scope_row
        from .coordination import SynchronizationCoordinator
        from .sync import row_in_scope
        import time
        from .reconciliation import approval
        from .ledger import _assignment, _identity_key, item_identity
        with self._transaction():
            current=self.get_connection(uid,cid)
            if (current is None or current['revision']!=expected_revision or not 0<lifetime<=300 or
                    not 0<=time.monotonic()-observed_at<=60):
                raise ConnectionConflict('recovery_changed')
            old=renewable(self,current)
            if set(fresh)!=set(old['items']) or any(e['source_state']!='selected' or
                    e['t'] is None or e['b'] is None for e in fresh.values()):
                raise ConnectionConflict('recovery_blocked')
            for key in old['items']:
                row=scope_row(key,fresh[key])
                if not row_in_scope(current,row):raise ConnectionConflict('recovery_blocked')
                coordinator=SynchronizationCoordinator(self,uid,cid)
                coordinator.scope=(key,row,observed_at)
                coordinator._check_scope(current,key)
                index=_identity_key(self,item_identity(current,key));assignment=_assignment(self,index)
                own=next(h for h in assignment['holders'] if (h['owner'],h['connection_id'])==(uid,cid))
                own['retained'].setdefault('approval_history',[]).append({**deepcopy(old),'items':{key:deepcopy(old['items'][key])}})
                self.db.execute('UPDATE ownership_assignments SET ciphertext=? WHERE identity_key=?',(self._encrypt(assignment),index))
            updated=deepcopy(current)
            updated['reconciliation']=approval(current,{'conflicts':fresh},lifetime)
            if updated.get('last_error')=='reconciliation_required':updated['last_error']=''
            updated['source_sync_pending']=True
            self._save(uid,cid,updated,diagnostics=[('reconciliation_renewed','verified',None)])

    def resolve_mappings(self, uid, cid, expected_revision, keys, fingerprint, evidence):
        """All remote reads precede this one atomic, synchronous transaction."""
        from .mapping_review import MAX_BATCH, MAX_ARCHIVES, local_fingerprint
        from .ledger import _sync_guard, _intent
        if (not isinstance(keys, list) or not 0 < len(keys) <= MAX_BATCH or
                len(set(keys)) != len(keys) or set(keys) != set(evidence)):
            raise ConnectionConflict('mapping_changed')
        with self._transaction():
            current = self.get_connection(uid, cid)
            if (current is None or current['revision'] != expected_revision or
                    local_fingerprint(current) != fingerprint or
                    sum(bool(link.get('resolved')) for link in current['links'].values()) + len(keys) > MAX_ARCHIVES):
                raise ConnectionConflict('mapping_changed')
            # Validate every identity against the same original catalog before
            # projecting any archives. Retained claims are never released.
            for key in keys:
                _sync_guard(self, current, key)
                intent = _intent(self, current, key)
                if (intent is not None and intent['state'] != 'completed' or
                        'conflict' in evidence[key].get('reasons', [])):
                    raise ConnectionConflict('mapping_changed')
            for key in keys:
                current = self.get_connection(uid, cid)
                self._resolve_mapping(uid, cid, current['revision'], key,
                                      local_fingerprint(current), evidence[key])

    def _resolve_mapping(self, uid, cid, expected_revision, key, fingerprint, evidence):
        """Archive precisely one retained identity. Never remove links or timers."""
        from .mapping_review import MAX_ARCHIVES, affected, local_fingerprint
        from .identity import source_item_uuid
        from .ledger import configuration_binding
        from .reactivation import observe
        import time
        user_id(uid)
        connection_id(cid)
        self._require_transaction()
        current = self.get_connection(uid, cid)
        if (current is None or current['revision'] != expected_revision or
                'source_selection' not in current or current.get('reconciliation') or
                current.get('last_error') == 'reconciliation_required' or
                local_fingerprint(current) != fingerprint or
                not affected(current.get('links', {}).get(key, {})) or
                not evidence.get('eligible') or
                sum(bool(link.get('resolved')) for link in current['links'].values()) >= MAX_ARCHIVES):
            raise ConnectionConflict('mapping_changed')
        if 'conflict' in evidence.get('reasons', []):
            raise ConnectionConflict('mapping_changed')
        updated = deepcopy(current)
        link = updated['links'][key]
        link['resolved'] = {
            'owner': uid, 'connection_id': cid, 'entry_id': key,
            'bring_uuid': source_item_uuid(current, key),
            'generation': current.get('source_config_revision', 0),
            'at': time.time(), 'evidence': deepcopy(evidence)}
        link['resolved_visible'] = evidence['source_state'] == 'selected' or evidence['b'] is not None
        if 'suppression' not in link and evidence['source_state'] == 'selected' and evidence['b'] is None:
            source = evidence.get('source')
            if source is not None:
                link['suppression'] = observe(None, configuration_binding(self, current), source,
                                              target_present=False, scope_exit=False)
        self._save(uid, cid, updated, resolving=key)

    # Explicit single-profile compatibility boundary. Never silently choose one
    # connection, or delete all of them, if a future caller creates several.
    def get(self, uid):
        records = self.list_connections(uid)
        if len(records) > 1:
            raise RuntimeError('Multiple connections require the future connection interface')
        if not records:
            return None
        document = records[0]
        if document.get('superseded_by'):
            raise ConnectionConflict('replacement_superseded')
        if 'source_selection' in document:
            raise RuntimeError('Expanded sources require the future source interface')
        schema2 = ('connection_id', 'revision', 'independent_active', 'bring_account_uuid',
                   'credential_generation', 'credential_recovery')
        return {**{k: v for k, v in document.items() if k not in schema2}, 'schema': 1}

    def all_ids(self):
        return sorted({uid for uid, _ in self.connection_refs()})

    def put(self, data):
        validate_document(data, schema=1)
        uid = data['user_id']
        # The UI holds the per-owner application lock around read/modify/write.
        # BEGIN IMMEDIATE also serializes creation/collision scans across clients.
        with self._transaction():
            self._validate_authority()
            records = self.list_connections(uid)
            if len(records) > 1:
                raise RuntimeError('Multiple connections require the future connection interface')
            if records:
                current = records[0]
                document = {**data, 'schema': 2, 'connection_id': current['connection_id'], 'revision': current['revision']}
                for key in ('independent_active', 'bring_account_uuid', 'credential_generation', 'credential_recovery'):
                    if key in current:
                        document[key] = current[key]
                self._save(uid, current['connection_id'], document)
            else:
                document = {**data, 'schema': 2, 'connection_id': str(uuid.uuid4()), 'revision': 0}
                if 'reconciliation' in document:
                    document['reconciliation'] = {**document['reconciliation'], 'connection_id': document['connection_id']}
                self.check_candidate(uid, document)
                self.db.execute('INSERT INTO connections VALUES (?,?,?,?)',
                                (document['connection_id'], uid, 0, self._encrypt(document)))
                self._project(document)

    def delete(self, uid):
        with self._transaction():
            self._validate_authority()
            records = self.list_connections(uid)
            if len(records) > 1:
                raise RuntimeError('Multiple connections require the future connection interface')
            if records:
                if 'source_selection' in records[0]:
                    # The legacy interface cannot manage expanded-source connections.
                    raise ConnectionConflict('internal_error')
                from .ledger import project_connection
                project_connection(self, records[0], disconnected=True)
                self.db.execute('DELETE FROM connections WHERE uid=? AND id=?', (uid, records[0]['connection_id']))

    def close(self):
        self.db.close()

