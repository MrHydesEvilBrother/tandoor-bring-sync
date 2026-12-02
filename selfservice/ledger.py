"""Durable production ownership/intents and retained evidence-only C2a APIs.

Production uses reusable identity assignments and verified operation completion.
Legacy reservation objects never grant remote authority; their holds are retained
and fence the production protocol rather than being silently adopted or dropped.
"""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, field
import hmac
import json
import math
import re
import sqlite3
import time
import uuid

from cryptography.fernet import InvalidToken

from .connections import connection_id, destination_key, origin_key, pause_reason, user_id
from .identity import source_item_uuid
from .ownership import (OwnershipError, _binding, _catalog, _mac, entry_identity,
                        evaluate_ownership, local_claims)

PROPOSAL_LIFETIME = 300
MAX_OPERATIONS = 2000
MAX_CLAIMS = 50000
MAX_ITEMS = 999
HELD_STATES = frozenset({'reserved', 'attempted', 'uncertain', 'completed', 'invalidated'})
STATES = HELD_STATES | {'proposed', 'abandoned'}
_HEX = re.compile(r'[0-9a-f]{64}\Z')


class LedgerError(RuntimeError):
    """Fixed internal code, with no foreign identity or upstream error text."""


@dataclass(frozen=True)
class Reservation:
    operation_id: str = field(repr=False)
    revision: int
    state: str
    connection_revision: int
    generation: int
    attempted: bool
    identities: tuple = field(repr=False)
    verification_digest: str | None = field(repr=False)

    @property
    def authorizes_remote_writes(self):
        return False


@dataclass(frozen=True)
class _PreparedAcquisition:
    operation: dict = field(repr=False)
    document: dict = field(repr=False)
    now: float
    transaction: object = field(repr=False)


def _integer(value):
    return type(value) is int and 0 <= value <= 9223372036854775807


def _timestamp(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def _now():
    now = time.time()
    if not _timestamp(now):
        raise LedgerError('ledger_clock_invalid')
    return now


def _owner_key(vault, owner, cid):
    return _mac(vault.key_bytes, 'ledger.owner.v1', [owner, cid])


def _identity_key(vault, identity):
    if identity['kind'] == 'item':
        value = [identity['origin'], identity['entry_id']]
    else:
        value = identity['destination']
    return _mac(vault.key_bytes, 'ledger.' + identity['kind'] + '.v1', value)


def _identities(vault, document, keys):
    if type(keys) not in (list, tuple) or len(keys) > MAX_ITEMS:
        raise LedgerError('ledger_identity_invalid')
    result = []
    for key in keys:
        identity = entry_identity(document, key)
        if document['links'].get(key, {}).get('resolved'):
            raise LedgerError('ledger_archive_protected')
        result.append({'kind': 'item', 'origin': list(identity.origin), 'entry_id': key,
                       'bring_uuid': source_item_uuid(document, key),
                       'basis': 'mapping' if key in document['links'] else 'proposal'})
    result.append({'kind': 'destination', 'destination': destination_key(document['bring_list_uuid'])})
    indexed = {_identity_key(vault, value): value for value in result}
    if len(indexed) != len(result):
        raise LedgerError('ledger_identity_invalid')
    return [indexed[key] for key in sorted(indexed)]


def _validate_identity(identity):
    if type(identity) is not dict:
        raise ValueError()
    if identity.get('kind') == 'destination':
        if set(identity) != {'kind', 'destination'} or destination_key(identity['destination']) != identity['destination']:
            raise ValueError()
        return
    if (set(identity) != {'kind', 'origin', 'entry_id', 'bring_uuid', 'basis'} or
            identity['kind'] != 'item' or identity['basis'] not in ('mapping', 'proposal')):
        raise ValueError()
    origin = identity['origin']
    if (type(origin) is not list or len(origin) != 3 or type(origin[1]) is not str or
            type(origin[2]) is not int or not 0 < origin[2] <= 65535):
        raise ValueError()
    host = '[' + origin[1] + ']' if ':' in origin[1] else origin[1]
    url = f'{origin[0]}://{host}:{origin[2]}'
    if tuple(origin) != origin_key(url):
        raise ValueError()
    entry_identity({'tandoor_url': url}, identity['entry_id'])
    connection_id(identity['bring_uuid'])  # Existing resolver always returns a canonical UUID.


def _decrypt(vault, raw):
    from .vault import _invalid_constant, _json_object
    return json.loads(vault.key.decrypt(raw), object_pairs_hook=_json_object, parse_constant=_invalid_constant)


def validate_storage(vault):
    """Validate every encrypted row and the entire claim graph, including orphans.

    Called within startup/mutation transactions. No backfill or repair is inferred
    from current connections: disconnect must not erase historical ledger holds.
    """
    try:
        operations, claims = {}, {}
        for oid, owner_key, revision, raw in vault.db.execute('SELECT * FROM ownership_operations ORDER BY id'):
            if len(operations) >= MAX_OPERATIONS:
                raise LedgerError('ledger_capacity')
            value = _decrypt(vault, raw)
            if (type(value) is not dict or set(value) != {
                    'version', 'id', 'owner', 'connection_id', 'revision', 'state',
                    'connection_revision', 'generation', 'binding', 'catalog_binding',
                    'identities', 'created_at', 'expires_at', 'updated_at', 'attempt_id', 'verification_digest'}):
                raise ValueError()
            if (type(value['version']) is not int or value['version'] != 1 or
                    connection_id(value['id']) != oid or user_id(value['owner']) != value['owner'] or
                    connection_id(value['connection_id']) != value['connection_id'] or
                    not _integer(revision) or revision != value['revision'] or not _integer(value['revision']) or
                    value['state'] not in STATES or
                    not all(_integer(value[key]) for key in ('connection_revision', 'generation')) or
                    not all(isinstance(value[key], str) and _HEX.fullmatch(value[key])
                            for key in ('binding', 'catalog_binding')) or
                    not hmac.compare_digest(owner_key, _owner_key(vault, value['owner'], value['connection_id']))):
                raise ValueError()
            if (not all(_timestamp(value[key]) for key in ('created_at', 'expires_at', 'updated_at')) or
                    value['updated_at'] < value['created_at'] or
                    value['expires_at'] != value['created_at'] + PROPOSAL_LIFETIME):
                raise ValueError()
            identities = value['identities']
            if type(identities) is not list or not 1 <= len(identities) <= MAX_ITEMS + 1:
                raise ValueError()
            for identity in identities:
                _validate_identity(identity)
            indexes = [_identity_key(vault, identity) for identity in identities]
            if (indexes != sorted(set(indexes)) or sum(i['kind'] == 'destination' for i in identities) != 1 or
                    len({tuple(i['origin']) for i in identities if i['kind'] == 'item'}) > 1):
                raise ValueError()
            attempted = value['state'] in ('attempted', 'uncertain', 'completed')
            if attempted:
                connection_id(value['attempt_id'])
            elif value['attempt_id'] is not None:
                raise ValueError()
            digest = value['verification_digest']
            if value['state'] == 'completed':
                if not isinstance(digest, str) or not _HEX.fullmatch(digest):
                    raise ValueError()
            elif digest is not None:
                raise ValueError()
            minimum = {'proposed': 0, 'reserved': 1, 'attempted': 2, 'uncertain': 3,
                       'completed': 3, 'invalidated': 2, 'abandoned': 1}[value['state']]
            if revision != minimum and not (value['state'] == 'completed' and revision == 4):
                raise ValueError()
            operations[oid] = value
        for index, oid, raw in vault.db.execute('SELECT * FROM ownership_claims ORDER BY identity_key'):
            if len(claims) >= MAX_CLAIMS:
                raise LedgerError('ledger_capacity')
            value = _decrypt(vault, raw)
            if (type(value) is not dict or set(value) != {'version', 'identity_key', 'operation_id', 'identity'} or
                    type(value['version']) is not int or value['version'] != 1 or value['identity_key'] != index or
                    value['operation_id'] != oid or oid not in operations or
                    operations[oid]['state'] not in HELD_STATES):
                raise ValueError()
            _validate_identity(value['identity'])
            if (not hmac.compare_digest(index, _identity_key(vault, value['identity'])) or
                    value['identity'] not in operations[oid]['identities']):
                raise ValueError()
            claims[index] = value
        for oid, operation in operations.items():
            if operation['state'] in HELD_STATES:
                for identity in operation['identities']:
                    claim = claims.get(_identity_key(vault, identity))
                    if claim is None or claim['operation_id'] != oid:
                        raise ValueError()
        return operations, claims
    except (InvalidToken, OwnershipError, ValueError, TypeError, KeyError, AttributeError,
            OverflowError, RecursionError):
        raise RuntimeError('ledger_corrupt') from None


def _view(operation):
    return Reservation(operation['id'], operation['revision'], operation['state'],
                       operation['connection_revision'], operation['generation'],
                       operation['attempt_id'] is not None, tuple(deepcopy(operation['identities'])),
                       operation['verification_digest'])


class OwnershipLedger:
    """Owner-qualified, synchronous internal storage component, never a write grant."""

    def __init__(self, vault):
        self.vault = vault

    @contextmanager
    def _scope(self, owner, cid, oid=None):
        """Authenticate and read inside a caller-owned transaction; never commit.

        Only internal coordination uses this scope. Public C2a methods retain
        their standalone wrappers and reject nesting instead of joining silently.
        """
        self.vault._require_transaction()
        try:
            user_id(owner)
            connection_id(cid)
            if oid is not None:
                connection_id(oid)
        except (ValueError, TypeError, AttributeError):
            raise LedgerError('ledger_unavailable') from None
        document = self.vault.get_connection(owner, cid)
        row = None if oid is None else self.vault.db.execute(
            'SELECT id FROM ownership_operations WHERE id=? AND owner_key=?',
            (oid, _owner_key(self.vault, owner, cid))).fetchone()
        if (oid is not None and row is None) or (oid is None and document is None):
            raise LedgerError('ledger_unavailable')
        self.vault._check_schema()
        operations, claims = validate_storage(self.vault)
        yield document, operations.get(oid), operations, claims

    @contextmanager
    def _transaction(self, owner, cid, oid=None):
        try:
            with self.vault._transaction():
                with self._scope(owner, cid, oid) as scope:
                    yield scope
        except LedgerError:
            raise
        except (sqlite3.Error, RuntimeError, ValueError, TypeError, KeyError, AttributeError):
            raise LedgerError('ledger_unavailable') from None

    def _current(self, document, revision, generation, operation=None):
        if not _integer(revision) or not _integer(generation):
            raise LedgerError('ledger_stale')
        if (document is None or document['revision'] != revision or
                document.get('source_config_revision', 0) != generation):
            raise LedgerError('ledger_stale')
        if operation is not None and (operation['connection_revision'] != revision or
                operation['generation'] != generation or
                not hmac.compare_digest(operation['binding'], _binding(self.vault.key_bytes, document))):
            raise LedgerError('ledger_stale')

    def _evidence(self, document, snapshots, keys):
        documents = _catalog(self.vault)
        if pause_reason(document, documents):
            raise LedgerError('ledger_activation_guard')
        if document.get('reconciliation') or document.get('last_error') == 'reconciliation_required':
            raise LedgerError('ledger_reconciliation_uncertain')
        report = evaluate_ownership(self.vault, document['user_id'], document['connection_id'], snapshots)
        if report.verdict != 'clear' or set(report.activation_blockers) != {'ownership_activation_disabled'}:
            raise LedgerError('ledger_evidence_unverified')
        selected = {claim.identity.entry_id for claim in report.claims if claim.visibility == 'selected'}
        if not set(keys) <= selected:
            raise LedgerError('ledger_evidence_unverified')
        return _mac(self.vault.key_bytes, 'ledger.catalog.v1', documents)

    def _operation_revision(self, operation, revision):
        if not _integer(revision) or operation['revision'] != revision:
            raise LedgerError('ledger_stale_operation')

    def _fresh(self, operation, now):
        if not operation['created_at'] <= now <= operation['expires_at'] or now < operation['updated_at']:
            raise LedgerError('ledger_expired')

    def _update(self, operation, state, now, **changes):
        self.vault._require_transaction()
        if now < operation['updated_at']:
            raise LedgerError('ledger_clock_invalid')
        updated = {**operation, **changes, 'state': state, 'revision': operation['revision'] + 1, 'updated_at': now}
        result = self.vault.db.execute(
            'UPDATE ownership_operations SET revision=?,ciphertext=? WHERE id=? AND owner_key=? AND revision=?',
            (updated['revision'], self.vault._encrypt(updated), operation['id'],
             _owner_key(self.vault, operation['owner'], operation['connection_id']), operation['revision']))
        if result.rowcount != 1:
            raise LedgerError('ledger_stale_operation')
        validate_storage(self.vault)  # Read-back verify the whole transition before COMMIT.
        return _view(updated)

    def inspect(self, owner, cid, operation_id):
        """Historical holds remain owner-readable even after explicit disconnect."""
        with self._transaction(owner, cid, operation_id) as (_, operation, _, _):
            return _view(operation)

    def inspect_retained(self, owner, cid):
        with self._transaction(owner, cid) as (document, _, operations, _):
            own = tuple(_view(value) for value in operations.values()
                        if value['owner'] == owner and value['connection_id'] == cid)
            return local_claims(document), own

    def propose(self, owner, cid, entry_ids, snapshots, *, connection_revision, generation):
        with self._transaction(owner, cid) as (document, _, operations, _):
            self._current(document, connection_revision, generation)
            identities = _identities(self.vault, document, entry_ids)
            catalog = self._evidence(document, snapshots, entry_ids)
            if len(operations) >= MAX_OPERATIONS:
                raise LedgerError('ledger_capacity')
            now = _now()
            operation = {'version': 1, 'id': str(uuid.uuid4()), 'owner': owner, 'connection_id': cid,
                         'revision': 0, 'state': 'proposed', 'connection_revision': connection_revision,
                         'generation': generation, 'binding': _binding(self.vault.key_bytes, document),
                         'catalog_binding': catalog, 'identities': identities, 'created_at': now,
                         'expires_at': now + PROPOSAL_LIFETIME, 'updated_at': now,
                         'attempt_id': None, 'verification_digest': None}
            self.vault.db.execute('INSERT INTO ownership_operations VALUES (?,?,?,?)',
                                 (operation['id'], _owner_key(self.vault, owner, cid), 0, self.vault._encrypt(operation)))
            validate_storage(self.vault)
            return _view(operation)

    def _prepare_acquisition(self, document, operation, claims, snapshots, *,
                             operation_revision, connection_revision, generation):
        """Validate against the original catalog before any connection changes."""
        self.vault._require_transaction()
        self._operation_revision(operation, operation_revision)
        if operation['state'] != 'proposed':
            raise LedgerError('ledger_transition_invalid')
        self._current(document, connection_revision, generation, operation)
        now = _now()
        self._fresh(operation, now)
        keys = [i['entry_id'] for i in operation['identities'] if i['kind'] == 'item']
        catalog = self._evidence(document, snapshots, keys)
        if not hmac.compare_digest(catalog, operation['catalog_binding']):
            raise LedgerError('ledger_stale_catalog')
        if operation['identities'] != _identities(self.vault, document, keys):
            raise LedgerError('ledger_stale')
        if len(claims) + len(operation['identities']) > MAX_CLAIMS:
            raise LedgerError('ledger_capacity')
        if any(_identity_key(self.vault, identity) in claims for identity in operation['identities']):
            raise LedgerError('ledger_claim_conflict')
        return _PreparedAcquisition(deepcopy(operation), deepcopy(document), now,
                                    self.vault._require_transaction())

    def _reserve_prepared(self, prepared, document):
        """Insert the prepared bundle and bind its one state advance to final rows.

        Internal only: the caller must first use _scope/_prepare_acquisition in
        this same immediate transaction. It may change only reviewed local
        metadata before calling this helper. No implicit transaction or commit.
        """
        transaction = self.vault._require_transaction()
        if not isinstance(prepared, _PreparedAcquisition) or prepared.transaction is not transaction:
            raise LedgerError('ledger_stale_transaction')
        operation, original = prepared.operation, prepared.document
        # This foundation permits only display labels and the associated CAS
        # revision advance. Other writer transitions need their own reviewed API.
        unchanged = set(original) | set(document)
        unchanged -= {'revision', 'tandoor_list_name', 'bring_list_name'}
        if (any((key in original) != (key in document) or original.get(key) != document.get(key)
                for key in unchanged) or
                document['revision'] not in (original['revision'], original['revision'] + 1) or
                (document['revision'] == original['revision'] and document != original) or
                self.vault.get_connection(operation['owner'], operation['connection_id']) != document):
            raise LedgerError('ledger_local_change_invalid')
        keys = [i['entry_id'] for i in operation['identities'] if i['kind'] == 'item']
        if (document['user_id'] != operation['owner'] or
                document['connection_id'] != operation['connection_id'] or
                document.get('source_config_revision', 0) != operation['generation'] or
                _identities(self.vault, document, keys) != operation['identities']):
            raise LedgerError('ledger_stale')
        for identity in operation['identities']:
            index = _identity_key(self.vault, identity)
            claim = {'version': 1, 'identity_key': index, 'operation_id': operation['id'], 'identity': identity}
            self.vault.db.execute('INSERT INTO ownership_claims VALUES (?,?,?)',
                                 (index, operation['id'], self.vault._encrypt(claim)))
        return self._update(operation, 'reserved', prepared.now,
                            connection_revision=document['revision'],
                            binding=_binding(self.vault.key_bytes, document),
                            catalog_binding=_mac(self.vault.key_bytes, 'ledger.catalog.v1', _catalog(self.vault)))

    def acquire(self, owner, cid, operation_id, snapshots, *, operation_revision, connection_revision, generation):
        with self._transaction(owner, cid, operation_id) as (document, operation, _, claims):
            prepared = self._prepare_acquisition(document, operation, claims, snapshots,
                operation_revision=operation_revision, connection_revision=connection_revision, generation=generation)
            return self._reserve_prepared(prepared, document)

    def validate(self, owner, cid, operation_id, snapshots, *, operation_revision, connection_revision, generation):
        with self._transaction(owner, cid, operation_id) as (document, operation, _, _):
            self._operation_revision(operation, operation_revision)
            if operation['state'] != 'reserved':
                raise LedgerError('ledger_transition_invalid')
            self._current(document, connection_revision, generation, operation)
            self._fresh(operation, _now())
            self._evidence(document, snapshots, [i['entry_id'] for i in operation['identities'] if i['kind'] == 'item'])
            return _view(operation)

    def mark_attempted(self, owner, cid, operation_id, snapshots, *, operation_revision, connection_revision, generation):
        with self._transaction(owner, cid, operation_id) as (document, operation, _, _):
            self._operation_revision(operation, operation_revision)
            if operation['state'] != 'reserved':
                raise LedgerError('ledger_transition_invalid')
            self._current(document, connection_revision, generation, operation)
            now = _now()
            self._fresh(operation, now)
            self._evidence(document, snapshots, [i['entry_id'] for i in operation['identities'] if i['kind'] == 'item'])
            return self._update(operation, 'attempted', now, attempt_id=str(uuid.uuid4()))

    def mark_uncertain(self, owner, cid, operation_id, *, operation_revision):
        # Recording uncertainty remains possible after configuration changes or
        # disconnect. It can only strengthen an existing attempted hold.
        with self._transaction(owner, cid, operation_id) as (_, operation, _, _):
            self._operation_revision(operation, operation_revision)
            if operation['state'] != 'attempted':
                raise LedgerError('ledger_transition_invalid')
            return self._update(operation, 'uncertain', _now())

    def complete_local(self, owner, cid, operation_id, snapshots, *, operation_revision,
                       connection_revision, generation, verification_digest):
        """Record a caller-verified local receipt; never certify remote delivery.

        C2b must implement actual equivalence verification before using this
        contract. A digest alone is not a remote proof or activation capability.
        """
        if not isinstance(verification_digest, str) or not _HEX.fullmatch(verification_digest):
            raise LedgerError('ledger_verification_invalid')
        with self._transaction(owner, cid, operation_id) as (document, operation, _, _):
            self._operation_revision(operation, operation_revision)
            if operation['state'] not in ('attempted', 'uncertain'):
                raise LedgerError('ledger_transition_invalid')
            self._current(document, connection_revision, generation, operation)
            self._evidence(document, snapshots, [i['entry_id'] for i in operation['identities'] if i['kind'] == 'item'])
            return self._update(operation, 'completed', _now(), verification_digest=verification_digest)

    def abandon(self, owner, cid, operation_id, *, operation_revision):
        """Only an unacquired proposal can be abandoned; no hold is ever deleted."""
        with self._transaction(owner, cid, operation_id) as (_, operation, _, _):
            self._operation_revision(operation, operation_revision)
            if operation['state'] != 'proposed':
                raise LedgerError('ledger_release_prohibited')
            return self._update(operation, 'abandoned', _now())

    def invalidate(self, owner, cid, operation_id, *, operation_revision):
        """Invalidate unattempted reserved work while retaining every identity."""
        with self._transaction(owner, cid, operation_id) as (_, operation, _, _):
            self._operation_revision(operation, operation_revision)
            if operation['state'] != 'reserved':
                raise LedgerError('ledger_transition_invalid')
            return self._update(operation, 'invalidated', _now())

# Production authority (storage 4). C2a evidence-only bundles above remain intact.
# Ownership lasts across many operation intents; destination is never per-intent.
SYNC_KINDS = frozenset({'adopt', 'bring_add', 'bring_complete', 'bring_remove', 'tandoor_patch', 'tandoor_delete',
                        'bring_reactivate'})
SYNC_STATES = frozenset({'attempted', 'uncertain', 'completed'})


def configuration_binding(vault, document):
    fields = ('user_id', 'connection_id', 'tandoor_url', 'list_id', 'mode', 'bring_list_uuid',
              'source_selection', 'source_selection_active', 'source_config_revision',
              'tandoor_token', 'bring_email', 'bring_password', 'bring_account_uuid', 'credential_generation')
    values = {k: document[k] for k in fields if k in document}
    if document.get('auto_tandoor_delete'):
        values['auto_tandoor_delete'] = True
    for key in ('replacement', 'superseded_by'):
        if key in document:
            values[key] = document[key]
    return _mac(vault.key_bytes, 'sync.configuration.v1', values)


def recovery_configuration_matches(vault, document, operation):
    """Recognize an original outcome after verified renewal, only for read-back."""
    configuration = configuration_binding(vault, document)
    if operation['generation'] != document.get('source_config_revision', 0):
        return False
    if configuration == operation['configuration']:
        return True
    recovery = document.get('credential_recovery', {})
    return (operation['state'] != 'completed' and operation['kind'] not in ('bring_remove', 'tandoor_delete')
            and configuration == recovery.get('configuration') and
            recovery['operations'].get(operation['entry_id']) == operation['operation_id'])


def item_identity(document, key):
    identity = entry_identity(document, key)
    return {'kind': 'item', 'origin': list(identity.origin), 'entry_id': key,
            'bring_uuid': source_item_uuid(document, key), 'basis': 'mapping' if key in document['links'] else 'proposal'}


def _assignment(vault, index):
    row = vault.db.execute('SELECT ciphertext FROM ownership_assignments WHERE identity_key=?', (index,)).fetchone()
    if row is None:
        return None
    value = _decrypt(vault, row[0])
    _validate_assignment(vault, index, value)
    return value


MAX_REACTIVATIONS = 50
MAX_REACTIVATION_BYTES = 262144


def _validate_reactivations(vault, index, holder):
    from .reactivation import suppressed, validate_suppression
    history = holder['retained']['reactivations']
    if (holder['identity']['kind'] != 'item' or type(history) is not list or
            not 1 <= len(history) <= MAX_REACTIVATIONS or
            len(json.dumps(history, ensure_ascii=False).encode()) > MAX_REACTIVATION_BYTES):
        raise ValueError('ownership_corrupt')
    seen, previous = set(), None
    for record in history:
        if (type(record) is not dict or set(record) !=
                {'previous_uuid', 'successor_uuid', 'operation_id', 'link', 'completed_intent'}):
            raise ValueError('ownership_corrupt')
        before, after, link = record['previous_uuid'], record['successor_uuid'], record['link']
        connection_id(before); connection_id(after); connection_id(record['operation_id'])
        if (uuid.UUID(after).version != 4 or after == before or after in seen or
                previous is not None and before != previous or type(link) is not dict or
                not suppressed(link)):
            raise ValueError('ownership_corrupt')
        seen.add(before)
        previous = after
        if 'suppression' in link:
            validate_suppression(link['suppression'])
        archive = link.get('resolved')
        if archive and (archive['owner'], archive['connection_id'], archive['entry_id'], archive['bring_uuid']) != (
                holder['owner'], holder['connection_id'], holder['identity']['entry_id'], before):
            raise ValueError('ownership_corrupt')
        completed = record['completed_intent']
        if completed is not None:
            _validate_sync_intent(vault, index, _owner_key(vault, holder['owner'], holder['connection_id']),
                                  completed['revision'], completed)
            if completed['state'] != 'completed' or completed['identity']['bring_uuid'] != before:
                raise ValueError('ownership_corrupt')


def _validate_assignment(vault, index, value):
    if (type(value) is not dict or set(value) != {'version', 'identity_key', 'holders'} or
            type(value['version']) is not int or value['version'] != 1 or value['identity_key'] != index or not _HEX.fullmatch(index) or
            type(value['holders']) is not list or not 1 <= len(value['holders']) <= MAX_OPERATIONS):
        raise ValueError('ownership_corrupt')
    seen = set()
    for holder in value['holders']:
        if (type(holder) is not dict or set(holder) != {'owner', 'connection_id', 'identity', 'archive', 'disconnected', 'retained', 'intent'} or
                type(holder['archive']) is not bool or type(holder['disconnected']) is not bool or
                type(holder['retained']) is not dict or not set(holder['retained']) <= {
                    'link', 'decision', 'approval_history', 'handoff', 'successor_connection', 'reactivations'}):
            raise ValueError('ownership_corrupt')
        user_id(holder['owner']); connection_id(holder['connection_id']); _validate_identity(holder['identity'])
        if 'successor_connection' in holder['retained']:
            connection_id(holder['retained']['successor_connection'])
            if holder['identity']['kind'] != 'destination':
                raise ValueError('ownership_corrupt')
        if 'handoff' in holder['retained']:
            handoff = holder['retained']['handoff']
            if (type(handoff) is not dict or set(handoff) != {'to', 'completed_intent'} or
                    holder['archive'] or holder['intent'] is not None or handoff['to'] == holder['connection_id']):
                raise ValueError('ownership_corrupt')
            connection_id(handoff['to'])
            operation = handoff['completed_intent']
            if operation is not None:
                _validate_sync_intent(vault, index, _owner_key(vault, holder['owner'], holder['connection_id']),
                                      operation['revision'], operation)
                if (operation['state'] != 'completed' or
                        operation['identity']['bring_uuid'] != holder['identity'].get('bring_uuid')):
                    raise ValueError('ownership_corrupt')
        if 'reactivations' in holder['retained']:
            _validate_reactivations(vault, index, holder)
        if 'approval_history' in holder['retained']:
            from .recovery import validate_approval_history
            validate_approval_history(holder)
        pointer = holder['intent']
        if pointer is not None:
            if type(pointer) is not dict or set(pointer) != {'operation_id', 'revision'} or not _integer(pointer['revision']):
                raise ValueError('ownership_corrupt')
            connection_id(pointer['operation_id'])
            if holder['identity']['kind'] != 'item':
                raise ValueError('ownership_corrupt')
        pair = (holder['owner'], holder['connection_id'])
        if pair in seen or _identity_key(vault, holder['identity']) != index:
            raise ValueError('ownership_corrupt')
        seen.add(pair)
        if holder['archive'] and not holder['retained'].get('link', {}).get('resolved'):
            raise ValueError('ownership_corrupt')
        resolved = holder['retained'].get('link', {}).get('resolved')
        if resolved and (resolved['owner'] != holder['owner'] or resolved['connection_id'] != holder['connection_id'] or
                         resolved['bring_uuid'] != holder['identity']['bring_uuid'] or
                         resolved['entry_id'] != holder['identity']['entry_id']):
            raise ValueError('ownership_corrupt')


def _validate_sync_intent(vault, index, owner_key, revision, value):
    fields = {'version', 'identity_key', 'owner', 'connection_id', 'revision', 'operation_id', 'state', 'kind',
              'entry_id', 'identity', 'generation', 'configuration', 'connection_revision',
              'before_t', 'before_b', 'after_t', 'after_b', 'created_at', 'updated_at', 'previous_digest'}
    if type(value) is dict and value.get('kind') == 'bring_reactivate':
        fields.add('reactivation')
    if (type(value) is not dict or set(value) != fields or type(value['version']) is not int or value['version'] != 1 or
            value['identity_key'] != index or value['revision'] != revision or not _integer(value['revision']) or not _integer(revision) or
            value['state'] not in SYNC_STATES or value['kind'] not in SYNC_KINDS or
            not _integer(value['generation']) or not _integer(value['connection_revision']) or
            not _HEX.fullmatch(value['configuration']) or
            (value['previous_digest'] is not None and not _HEX.fullmatch(value['previous_digest'])) or
            not _timestamp(value['created_at']) or not _timestamp(value['updated_at']) or
            value['updated_at'] < value['created_at']):
        raise ValueError('operation_corrupt')
    user_id(value['owner']); connection_id(value['connection_id']); connection_id(value['operation_id'])
    _validate_identity(value['identity'])
    if (value['identity']['kind'] != 'item' or value['entry_id'] != value['identity']['entry_id'] or
            _identity_key(vault, value['identity']) != index or
            _owner_key(vault, value['owner'], value['connection_id']) != owner_key):
        raise ValueError('operation_corrupt')
    for side in ('before_t', 'after_t', 'before_b', 'after_b'):
        snapshot = value[side]
        if snapshot is None:
            continue
        tandoor = side.endswith('_t')
        if (type(snapshot) is not dict or set(snapshot) != ({'name', 'spec', 'checked'} if tandoor else {'name', 'spec', 'status'}) or
                not all(type(snapshot[k]) is str for k in ('name', 'spec')) or
                (type(snapshot['checked']) is not bool if tandoor else snapshot['status'] not in ('purchase', 'recently'))):
            raise ValueError('operation_corrupt')

    t, b, after_t, after_b = (value[k] for k in ('before_t', 'before_b', 'after_t', 'after_b'))
    kind = value['kind']
    if kind in ('bring_add', 'bring_complete', 'adopt', 'bring_reactivate'):
        desired = None if t is None else {'name': t['name'], 'spec': t['spec'],
                                         'status': 'recently' if t['checked'] else 'purchase'}
        if (t is None or after_t != t or after_b != desired or
                (kind in ('bring_add', 'bring_reactivate') and t['checked']) or
                (kind == 'bring_complete' and not t['checked']) or
                (kind == 'adopt' and b != after_b)):
            raise ValueError('operation_corrupt')
        if kind == 'bring_reactivate':
            from .reactivation import validate_source
            context = value['reactivation']
            if (type(context) is not dict or set(context) != {'previous_uuid', 'source', 'manual'} or
                    context['previous_uuid'] == value['identity']['bring_uuid'] or
                    type(context['manual']) is not bool or b is not None):
                raise ValueError('operation_corrupt')
            connection_id(context['previous_uuid'])
            validate_source(context['source'])
            if context['source']['checked'] or uuid.UUID(value['identity']['bring_uuid']).version != 4:
                raise ValueError('operation_corrupt')
    elif kind == 'bring_remove':
        if t is not None or b is None or after_t is not None or after_b is not None:
            raise ValueError('operation_corrupt')
    elif kind == 'tandoor_patch':
        if (t is None or b is None or after_b != b or
                after_t != {**t, 'checked': b['status'] == 'recently'}):
            raise ValueError('operation_corrupt')
    elif kind == 'tandoor_delete':
        if t is None or b is not None or after_t is not None or after_b is not None:
            raise ValueError('operation_corrupt')


def _pending_reactivation(holder, intent):
    return (intent is not None and intent['kind'] == 'bring_reactivate' and intent['state'] != 'completed'
            and (intent['owner'], intent['connection_id']) == (holder['owner'], holder['connection_id']))


def _validate_reactivation_graph(vault, holder, intent):
    from .reactivation import manual_source_eligible, qualifies
    history = holder['retained'].get('reactivations', [])
    pending = _pending_reactivation(holder, intent)
    current = holder['identity'].get('bring_uuid')
    if pending or history:
        if not history or current != history[-1]['previous_uuid' if pending else 'successor_uuid']:
            raise ValueError('ownership_corrupt')
        if intent is not None and intent['kind'] == 'bring_reactivate' and (
                intent['owner'], intent['connection_id']) == (holder['owner'], holder['connection_id']):
            last = history[-1]
            completed = last['completed_intent']
            context = intent['reactivation']
            link = last['link']
            state = link.get('suppression')
            permitted = (link.get('resolved') and manual_source_eligible(link, context['source'])
                         if context['manual'] else state is not None and
                         state['configuration'] == intent['configuration'] and qualifies(state, context['source']))
            if (not permitted or last['operation_id'] != intent['operation_id'] or
                    last['successor_uuid'] != intent['identity']['bring_uuid'] or
                    last['previous_uuid'] != intent['reactivation']['previous_uuid'] or
                    (None if completed is None else _mac(vault.key_bytes, 'sync.history.v1', completed)) !=
                    intent['previous_digest'] or pending and last['link'] != holder['retained'].get('link')):
                raise ValueError('ownership_corrupt')
    if (intent is not None and holder['intent'] is not None and not pending and
            intent['identity']['bring_uuid'] != current):
        raise ValueError('ownership_corrupt')


def validate_authority(vault):
    """Validate encrypted assignments, current document coverage and intent graph.

    Historical conflict sets are preserved as sets and cannot authorize a write.
    This is also run before production authorization, never a cached C1 grant.
    """
    try:
        assignments, intents = {}, {}
        for index, raw in vault.db.execute('SELECT * FROM ownership_assignments'):
            if len(assignments) >= MAX_CLAIMS:
                raise LedgerError('ledger_capacity')
            value = _decrypt(vault, raw); _validate_assignment(vault, index, value)
            assignments[index] = value
        for index, owner_key, revision, raw in vault.db.execute('SELECT * FROM sync_intents'):
            if len(intents) >= MAX_CLAIMS:
                raise LedgerError('ledger_capacity')
            value = _decrypt(vault, raw); _validate_sync_intent(vault, index, owner_key, revision, value)
            assignment = assignments.get(index)
            if assignment is None or not any(h['owner'] == value['owner'] and h['connection_id'] == value['connection_id']
                                            for h in assignment['holders']):
                raise ValueError()
            intents[index] = value
        for index, assignment in assignments.items():
            for holder in assignment['holders']:
                if 'successor_connection' in holder['retained']:
                    original = vault.get_connection(holder['owner'], holder['connection_id'])
                    if original is None or original.get('superseded_by') != holder['retained']['successor_connection']:
                        raise ValueError()
                if 'handoff' in holder['retained']:
                    target = holder['retained']['handoff']['to']
                    original = vault.get_connection(holder['owner'], holder['connection_id'])
                    if original is None or original.get('superseded_by') != target:
                        raise ValueError()
                    seen = {holder['connection_id']}
                    while target:
                        if target in seen:
                            raise ValueError()
                        seen.add(target)
                        successor = next((h for h in assignment['holders'] if
                            h['owner'] == holder['owner'] and h['connection_id'] == target), None)
                        if successor is None:
                            raise ValueError()
                        target = successor['retained'].get('handoff', {}).get('to')
                pointer = holder['intent']
                intent = intents.get(index)
                _validate_reactivation_graph(vault, holder, intent)
                if pointer is not None and (intent is None or intent['operation_id'] != pointer['operation_id'] or
                        intent['revision'] != pointer['revision'] or intent['owner'] != holder['owner'] or
                        intent['connection_id'] != holder['connection_id']):
                    raise ValueError()
                if intent is not None and (intent['owner'], intent['connection_id']) == (holder['owner'], holder['connection_id']) and pointer is None:
                    raise ValueError()
        for document in _catalog(vault):
            if document.get('replacement'):
                parent = vault.get_connection(document['user_id'], document['replacement']['predecessor'])
                if (parent is None or parent.get('superseded_by') != document['connection_id'] or
                        parent['tandoor_url'] != document['tandoor_url'] or
                        not set(parent.get('replacement', {}).get('excluded_entry_ids', [])) <=
                            set(document['replacement']['excluded_entry_ids']) or
                        not {k for k, v in parent['links'].items() if v.get('resolved')} <=
                            set(document['replacement']['excluded_entry_ids'])):
                    raise ValueError()
            for identity in _document_identities(document):
                assignment = assignments.get(_identity_key(vault, identity))
                holder = None if assignment is None else next((h for h in assignment['holders']
                    if h['owner'] == document['user_id'] and h['connection_id'] == document['connection_id']
                    and not h['disconnected'] and h['identity'] == identity), None)
                if holder is None:
                    raise ValueError()
                if identity['kind'] == 'item':
                    key = identity['entry_id']
                    if key in document['links'] and holder['retained'].get('link') != document['links'][key]:
                        raise ValueError()
                    if document['links'].get(key, {}).get('resolved') and not holder['archive']:
                        raise ValueError()
                    history = holder['retained'].get('reactivations', [])
                    pending = _pending_reactivation(holder, intents.get(_identity_key(vault, identity)))
                    rotated = len(history) > int(pending)
                    if history and history[0]['previous_uuid'] != source_item_uuid(
                            {**document, 'item_targets': {}}, key):
                        raise ValueError()
                    stored_target = document.get('item_targets', {}).get(key)
                    if stored_target != (holder['identity']['bring_uuid'] if rotated else None):
                        raise ValueError()
                    decision = document.get('reconciliation', {}).get('items', {}).get(key)
                    if decision is not None and holder['retained'].get('decision') != decision:
                        raise ValueError()
        return assignments, intents
    except OwnershipError as error:
        if str(error) == 'ownership_catalog_too_large':
            raise LedgerError('activation_capacity') from None
        raise RuntimeError('ownership_corrupt') from None
    except (InvalidToken, ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
        raise RuntimeError('ownership_corrupt') from None


def _document_identities(document):
    keys = set(document['links']) | set(document.get('item_targets', {})) | set(document.get('reconciliation', {}).get('items', {}))
    return [{'kind': 'destination', 'destination': destination_key(document['bring_list_uuid'])},
            *(item_identity(document, key) for key in sorted(keys, key=int))]


def pending_intents(vault, owner, cid):
    user_id(owner); connection_id(cid)
    result = []
    for index, owner_key, revision, raw in vault.db.execute('SELECT * FROM sync_intents WHERE owner_key=?',
                                                          (_owner_key(vault, owner, cid),)):
        value = _decrypt(vault, raw); _validate_sync_intent(vault, index, owner_key, revision, value)
        if value['state'] != 'completed':
            result.append(value)
    return result


def _assert_assignment(vault, document, identity, *, migrating=False):
    """Reuse own long-lived ownership; never steal item/archive/uncertain lineage."""
    index = _identity_key(vault, identity)
    assignment = _assignment(vault, index)
    own = None
    if assignment:
        for holder in assignment['holders']:
            if (holder['owner'], holder['connection_id']) == (document['user_id'], document['connection_id']):
                own = holder
                if holder['disconnected'] or (identity['kind'] == 'item' and holder['identity']['bring_uuid'] != identity['bring_uuid']):
                    raise LedgerError('ownership_conflict')
                continue
            protected = (identity['kind'] == 'item' or not holder['disconnected'] or
                         pending_intents(vault, holder['owner'], holder['connection_id']))
            if protected and holder['owner'] == document['user_id'] and 'handoff' in holder['retained']:
                from .replacement import reaches
                if reaches(assignment['holders'], holder, document['connection_id']):
                    protected = False
            if protected and not migrating:
                raise LedgerError('ownership_conflict')
    return assignment, own


def _claim(vault, document, identity, *, migrating=False):
    vault._require_transaction()
    index = _identity_key(vault, identity)
    previous = _assignment(vault, index)
    already_retained = previous is not None and any(
        (h['owner'], h['connection_id']) == (document['user_id'], document['connection_id']) for h in previous['holders'])
    # Existing conflicted history may receive metadata/stronger quarantine, but
    # _sync_guard still rejects its use as remote authority. No winner is chosen.
    assignment, own = _assert_assignment(vault, document, identity, migrating=migrating or already_retained)
    if assignment is None:
        if vault.db.execute('SELECT count(*) FROM ownership_assignments').fetchone()[0] >= MAX_CLAIMS:
            raise LedgerError('ledger_capacity')
        assignment = {'version': 1, 'identity_key': index, 'holders': []}
    if own is None:
        if len(assignment['holders']) >= MAX_OPERATIONS:
            raise LedgerError('ledger_capacity')
        own = {'owner': document['user_id'], 'connection_id': document['connection_id'], 'identity': identity,
               'archive': False, 'disconnected': False, 'retained': {}, 'intent': None}
        assignment['holders'].append(own)
    if identity['kind'] == 'item':
        own['identity'] = identity
        key = identity['entry_id']
        if key in document.get('item_targets', {}) and not own['retained'].get('reactivations'):
            raise LedgerError('ownership_conflict')
        if key in document['links']:
            own['retained']['link'] = deepcopy(document['links'][key])
            own['archive'] |= bool(document['links'][key].get('resolved'))
        if key in document.get('reconciliation', {}).get('items', {}):
            own['retained']['decision'] = deepcopy(document['reconciliation']['items'][key])
    _validate_assignment(vault, index, assignment)
    old = _assignment(vault, index)
    if old != assignment:
        vault.db.execute('INSERT INTO ownership_assignments VALUES (?,?) ON CONFLICT(identity_key) '
                         'DO UPDATE SET ciphertext=excluded.ciphertext', (index, vault._encrypt(assignment)))
    return own


def project_connection(vault, document, *, disconnected=False, migrating=False, retiring=False):
    """Called by every Vault writer in its outer transaction; no remote authority.

    No item hold is released. Explicit disconnect retires destination assignment
    only when there is no unresolved intent; item/archive protection persists.
    Reviewed retirement may mark holders disconnected with pending intents; those
    intents keep the destination fenced, and neither intent nor claim is deleted.
    """
    vault._require_transaction()
    if disconnected and not retiring and pending_intents(vault, document['user_id'], document['connection_id']):
        raise LedgerError('operation_uncertain')
    for identity in _document_identities(document):
        _claim(vault, document, identity, migrating=migrating)
    if disconnected:
        for index, raw in vault.db.execute('SELECT * FROM ownership_assignments').fetchall():
            value = _decrypt(vault, raw); changed = False
            for holder in value['holders']:
                if (holder['owner'], holder['connection_id']) == (document['user_id'], document['connection_id']):
                    holder['disconnected'] = True; changed = True
            if changed:
                vault.db.execute('UPDATE ownership_assignments SET ciphertext=? WHERE identity_key=?', (vault._encrypt(value), index))


def check_pending_change(vault, before, after, *, completing=None):
    """Metadata/status can advance independently; unresolved item state cannot."""
    for intent in pending_intents(vault, before['user_id'], before['connection_id']):
        if completing == intent['operation_id']:
            continue
        key = intent['entry_id']
        previous = before.get('reconciliation', {})
        following = after.get('reconciliation', {})
        # Other items may finish/consume their own approvals. Preserve this
        # quarantined decision and all its header/generation/expiry bindings.
        before_decision = previous.get('items', {}).get(key)
        after_decision = following.get('items', {}).get(key)
        before_header = {k: v for k, v in previous.items() if k not in ('items', 'invalidated')}
        after_header = {k: v for k, v in following.items() if k not in ('items', 'invalidated')}
        unsafe_header = before_decision is not None and (
            before_header != after_header or previous.get('invalidated') and not following.get('invalidated'))
        if (before['links'].get(key) != after['links'].get(key) or
                before_decision != after_decision or unsafe_header):
            raise LedgerError('operation_uncertain')


def _guard_assignments(vault, document, key, *, reactivating=False):
    vault._require_transaction()
    validate_storage(vault)
    assignments, _ = validate_authority(vault)
    if pause_reason(document, _catalog(vault)):
        raise LedgerError('ownership_paused')
    identities = [item_identity(document, key), {'kind': 'destination', 'destination': destination_key(document['bring_list_uuid'])}]
    for identity in identities:
        _, own = _assert_assignment(vault, document, identity)
        if own is not None and own['archive'] and not (reactivating and identity['kind'] == 'item'):
            raise LedgerError('ownership_archive_protected')
        # Legacy C2a reservations are retained evidence, never production grants.
        if vault.db.execute('SELECT 1 FROM ownership_claims WHERE identity_key=?', (_identity_key(vault, identity),)).fetchone():
            raise LedgerError('ownership_legacy_hold')
    return identities, assignments


def _sync_guard(vault, document, key):
    return _guard_assignments(vault, document, key)[0]


def reactivation_guard(vault, document, key, *, operation=None, recovering=False):
    from .reactivation import suppressed
    identities, assignments = _guard_assignments(vault, document, key, reactivating=True)
    link = document['links'].get(key, {})
    index = _identity_key(vault, identities[0])
    assignment = assignments.get(index)
    own = next((holder for holder in assignment['holders']
                if (holder['owner'], holder['connection_id']) == (document['user_id'], document['connection_id'])),
               None) if assignment else None
    current = _intent(vault, document, key)
    if (own is None or not suppressed(link) or bool(link.get('resolved')) != own['archive'] or
            own['retained'].get('link') != link or link.get('notice') or document.get('warnings') or
            document.get('reconciliation') or document.get('last_error') == 'reconciliation_required' or
            key in document.get('replacement', {}).get('excluded_entry_ids', [])):
        raise LedgerError('reactivation_blocked')
    if operation is None:
        if pending_intents(vault, document['user_id'], document['connection_id']):
            raise LedgerError('operation_uncertain')
        if len(own['retained'].get('reactivations', [])) >= MAX_REACTIVATIONS:
            raise LedgerError('reactivation_capacity')
    elif (current != operation or not _pending_reactivation(own, operation) or
            not (recovery_configuration_matches(vault, document, operation) if recovering else
                 configuration_binding(vault, document) == operation['configuration'] and
                 document.get('source_config_revision', 0) == operation['generation'])):
        raise LedgerError('operation_stale')
    return identities, assignments, own, current


def _intent(vault, document, key):
    index = _identity_key(vault, item_identity(document, key))
    row = vault.db.execute('SELECT * FROM sync_intents WHERE identity_key=?', (index,)).fetchone()
    if row is None:
        return None
    value = _decrypt(vault, row[3]); _validate_sync_intent(vault, *row[:3], value)
    if value['owner'] != document['user_id'] or value['connection_id'] != document['connection_id']:
        raise LedgerError('ownership_conflict')
    return value


def record_attempt(vault, document, key, kind, before_t, before_b, after_t, after_b, *, reactivation=None):
    """Internal coordinator primitive; caller has freshly inspected exact remotes."""
    if kind == 'bring_reactivate':
        identities, assignments, own, old = reactivation_guard(vault, document, key)
        context = _prepare_reactivation(vault, document, key, assignments, own, reactivation)
    else:
        if reactivation is not None or document['links'].get(key, {}).get('suppression'):
            raise LedgerError('reactivation_blocked')
        identities = _sync_guard(vault, document, key)
        old = _intent(vault, document, key)
        if old and old['state'] != 'completed':
            raise LedgerError('operation_uncertain')
    for identity in identities:
        _claim(vault, document, identity)
    now = _now()
    value = {'version': 1, 'identity_key': _identity_key(vault, identities[0]), 'owner': document['user_id'],
             'connection_id': document['connection_id'], 'connection_revision': document['revision'],
             'revision': 0 if old is None else old['revision'] + 1, 'operation_id': str(uuid.uuid4()),
             'entry_id': key, 'identity': identities[0], 'kind': kind, 'state': 'attempted',
             'configuration': configuration_binding(vault, document), 'generation': document.get('source_config_revision', 0),
             'before_t': deepcopy(before_t), 'before_b': deepcopy(before_b),
             'after_t': deepcopy(after_t), 'after_b': deepcopy(after_b),
             'created_at': now, 'updated_at': now,
             'previous_digest': None if old is None else _mac(vault.key_bytes, 'sync.history.v1', old)}
    if kind == 'bring_reactivate':
        value['identity'] = {**value['identity'], 'bring_uuid': reactivation['uuid']}
        value['reactivation'] = context
        _retain_predecessor(vault, value, own, old)
    _write_intent(vault, value, old)
    _link_intent(vault, value)
    return value


def _prepare_reactivation(vault, document, key, assignments, own, evidence):
    from .reactivation import manual_source_eligible, qualifies, validate_source
    if type(evidence) is not dict or set(evidence) != {'uuid', 'source', 'manual'}:
        raise LedgerError('reactivation_blocked')
    source = evidence['source']
    validate_source(source)
    candidate = connection_id(evidence['uuid'])
    link = document['links'][key]
    state = link.get('suppression')
    if type(evidence['manual']) is not bool or not manual_source_eligible(link, source):
        raise LedgerError('reactivation_blocked')
    if evidence['manual']:
        permitted = bool(link.get('resolved'))
    else:
        permitted = (state is not None and state['configuration'] == configuration_binding(vault, document)
                     and qualifies(state, source))
    if not permitted:
        raise LedgerError('reactivation_blocked')
    for assignment in assignments.values():
        for holder in assignment['holders']:
            if (candidate == holder['identity'].get('bring_uuid') or any(
                    candidate in (record['previous_uuid'], record['successor_uuid'])
                    for record in holder['retained'].get('reactivations', []))):
                raise LedgerError('reactivation_uuid_conflict')
    return {'previous_uuid': own['identity']['bring_uuid'], 'source': deepcopy(source),
            'manual': evidence['manual']}


def _retain_predecessor(vault, operation, own, completed):
    index = operation['identity_key']
    assignment = _assignment(vault, index)
    holder = next(h for h in assignment['holders'] if
                  (h['owner'], h['connection_id']) == (operation['owner'], operation['connection_id']))
    history = holder['retained'].setdefault('reactivations', [])
    history.append({'previous_uuid': operation['reactivation']['previous_uuid'],
                    'successor_uuid': operation['identity']['bring_uuid'],
                    'operation_id': operation['operation_id'], 'link': deepcopy(own['retained']['link']),
                    'completed_intent': completed})
    if len(json.dumps(history, ensure_ascii=False).encode()) > MAX_REACTIVATION_BYTES:
        raise LedgerError('reactivation_capacity')
    _validate_assignment(vault, index, assignment)
    vault.db.execute('UPDATE ownership_assignments SET ciphertext=? WHERE identity_key=?',
                     (vault._encrypt(assignment), index))


def activate_reactivation(vault, previous, updated, operation):
    """Retire the previous generation only in the verified completion CAS."""
    index = operation['identity_key']
    key = operation['entry_id']
    if (_intent(vault, previous, key) != operation or operation['kind'] != 'bring_reactivate' or
            operation['state'] == 'completed' or
            updated['links'].get(key) != {'t': operation['after_t'], 'b': operation['after_b'], 'missing': 0} or
            source_item_uuid(updated, key) != operation['identity']['bring_uuid']):
        raise LedgerError('operation_unverified')
    assignment = _assignment(vault, index)
    holder = next(h for h in assignment['holders'] if
                  (h['owner'], h['connection_id']) == (operation['owner'], operation['connection_id']))
    _validate_reactivation_graph(vault, holder, operation)
    holder['identity'] = item_identity(updated, key)
    holder['archive'] = False  # Only the new generation is live. The old link remains in history.
    holder['retained']['link'] = deepcopy(updated['links'][key])
    _validate_assignment(vault, index, assignment)
    vault.db.execute('UPDATE ownership_assignments SET ciphertext=? WHERE identity_key=?',
                     (vault._encrypt(assignment), index))


def _write_intent(vault, value, old):
    vault._require_transaction()
    owner_key = _owner_key(vault, value['owner'], value['connection_id'])
    _validate_sync_intent(vault, value['identity_key'], owner_key, value['revision'], value)
    if old is None:
        if vault.db.execute('SELECT count(*) FROM sync_intents').fetchone()[0] >= MAX_CLAIMS:
            raise LedgerError('ledger_capacity')
        vault.db.execute('INSERT INTO sync_intents VALUES (?,?,?,?)',
                         (value['identity_key'], owner_key, value['revision'], vault._encrypt(value)))
    else:
        result = vault.db.execute('UPDATE sync_intents SET revision=?,ciphertext=? WHERE identity_key=? AND owner_key=? AND revision=?',
            (value['revision'], vault._encrypt(value), value['identity_key'], owner_key, old['revision']))
        if result.rowcount != 1:
            raise LedgerError('operation_stale')



def _link_intent(vault, intent):
    # Bidirectional graph binding detects deletion/replacement of an unresolved
    # journal row. A missing intent must never be mistaken for no prior attempt.
    vault._require_transaction()
    assignment = _assignment(vault, intent['identity_key'])
    holder = next(h for h in assignment['holders'] if h['owner'] == intent['owner'] and
                  h['connection_id'] == intent['connection_id'])
    holder['intent'] = {'operation_id': intent['operation_id'], 'revision': intent['revision']}
    vault.db.execute('UPDATE ownership_assignments SET ciphertext=? WHERE identity_key=?',
                     (vault._encrypt(assignment), intent['identity_key']))

def finish_intent(vault, document, operation, *, uncertain=False, recovering=False):
    vault._require_transaction()
    current = _intent(vault, document, operation['entry_id'])
    if current != operation or current['state'] == 'completed':
        raise LedgerError('operation_stale')
    if not uncertain and not (recovery_configuration_matches(vault, document, operation) if recovering else
            configuration_binding(vault, document) == operation['configuration'] and
            document.get('source_config_revision', 0) == operation['generation']):
        raise LedgerError('operation_stale')
    updated = {**current, 'state': 'uncertain' if uncertain else 'completed',
               'revision': current['revision'] + 1, 'updated_at': _now()}
    _write_intent(vault, updated, current)
    _link_intent(vault, updated)
    return updated


def retirement_review(vault, owner, cid):
    """Owner-qualified read-only binding for an explicit retained-history exit.

    Binding covers the exact intents, including UUID/state/revision/configuration,
    plus current connection identity and generation. Never a retry/release grant.
    """
    document = vault.get_connection(owner, cid)
    if document is None:
        raise LedgerError('ownership_unavailable')
    operations = sorted(pending_intents(vault, owner, cid), key=lambda op: op['identity_key'])
    if not operations:
        return None, 0
    return _mac(vault.key_bytes, 'sync.retirement.v1',
        {'owner': owner, 'connection_id': cid, 'configuration': configuration_binding(vault, document),
         'generation': document.get('source_config_revision', 0), 'intents': operations}), len(operations)
