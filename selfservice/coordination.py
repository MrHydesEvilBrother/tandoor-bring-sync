"""Atomic local coordination and the production synchronization adapter.

The retained C2b1 label/reservation API remains evidence only. Production uses
SynchronizationCoordinator for durable intent, delivery fencing and verified saves.
"""
from copy import deepcopy
from dataclasses import dataclass, field
import sqlite3

from .ledger import LedgerError, OwnershipLedger, Reservation


@dataclass(frozen=True)
class LocalTransition:
    connection: dict = field(repr=False)
    reservation: Reservation

    @property
    def authorizes_remote_writes(self):
        return False


class ConnectionLedgerCoordinator:
    """One synchronous BEGIN IMMEDIATE for a narrowly allowed local transition.

    Read remote evidence before calling; no callback, await or network I/O is
    accepted here. Future application callers must hold connection then owner
    locks before entering SQLite. Production writers use the reusable C2
    assignments/intents and sealed B2 activation instead of this compatibility API.
    """

    def __init__(self, vault):
        self.vault = vault
        self.ledger = OwnershipLedger(vault)

    def reserve_with_labels(self, owner, cid, operation_id, snapshots, *,
                            operation_revision, connection_revision, generation, labels):
        """Reserve a proposal and save selected display labels, or change nothing.

        Full-document/generation/catalog checks use the original rows. The
        reserved operation binds the resulting revision and final catalog.
        Caller-owned documents are never mutated, including on failed COMMIT.
        Fresh snapshots are required for subsequent C2a validation/attempts.
        """
        if (type(labels) is not dict or not labels or
                not set(labels) <= {'tandoor_list_name', 'bring_list_name'} or
                any(type(value) is not str or len(value) > 1000 for value in labels.values())):
            raise LedgerError('ledger_local_change_invalid')
        labels = deepcopy(labels)
        try:
            with self.vault._transaction():
                with self.ledger._scope(owner, cid, operation_id) as (document, operation, _, claims):
                    prepared = self.ledger._prepare_acquisition(document, operation, claims, snapshots,
                        operation_revision=operation_revision, connection_revision=connection_revision,
                        generation=generation)
                    updated = deepcopy(document)
                    updated.update(labels)
                    updated['revision'] = self.vault._save(owner, cid, updated)
                    reservation = self.ledger._reserve_prepared(prepared, updated)
                    if self.vault.get_connection(owner, cid) != updated:
                        raise LedgerError('ledger_local_verification_failed')
            return LocalTransition(updated, reservation)
        except LedgerError:
            raise
        except (sqlite3.Error, RuntimeError, ValueError, TypeError, KeyError, AttributeError):
            raise LedgerError('ledger_unavailable') from None


class SynchronizationCoordinator:
    """Production adapter: durable attempts before I/O, verified atomic saves.

    Application locks remain connection then owner. Cross-handle SQLite CAS and
    the per-item unresolved intent fence serialize delivery attempts. This object
    owns no network client; sync_profile inspects and delivers with existing APIs.
    """
    def __init__(self, vault, owner, cid):
        from .connections import user_id, connection_id
        user_id(owner); connection_id(cid)
        self.vault, self.owner, self.cid = vault, owner, cid
        self.verified = None
        self.adoption = None
        self.scope = None
        self.reviewed = False
        self.recovering = False

    def observe_scope(self, document, key, row):
        """Fresh positive membership, rechecked against the catalog at acquisition."""
        import time
        from .sources import entry_membership
        if row is not None and entry_membership(row)[0] != key:
            raise LedgerError('ownership_conflict')
        self.scope = (key, deepcopy(row), time.monotonic())
        with self.vault._transaction():
            if self.vault.get_connection(self.owner, self.cid) is None:
                return  # Observation grants nothing; completion/attempt still requires _current.
            self._current(document)
            self._check_scope(document, key)

    def _check_scope(self, document, key):
        import time
        from .connections import origin_key
        from .sources import entry_membership, selection_for
        self.vault._require_transaction()
        # Older compatibility callers remain subject to C2 assignments. B2
        # paths additionally require the fresh membership read by sync_profile.
        catalog = self.vault.worker_documents({})
        relevant = [d for d in catalog if d['connection_id'] != self.cid and
                    not d.get('superseded_by') and
                    origin_key(d['tandoor_url']) == origin_key(document['tandoor_url']) and
                    (document.get('independent_active') or d.get('independent_active'))]
        if not relevant and not document.get('independent_active'):
            return
        if self.scope is None or self.scope[0] != key or not 0 <= time.monotonic() - self.scope[2] <= 60:
            raise LedgerError('ownership_conflict')
        row = self.scope[1]
        if row is None:
            return  # Never a release or deletion-recovery proof.
        _, creator, memberships = entry_membership(row)
        if any(key not in d.get('replacement', {}).get('excluded_entry_ids', []) and
               selection_for(d).matches(memberships) and (d['mode'] == 'shared' or creator == d['user_id'])
               for d in relevant):
            raise LedgerError('ownership_conflict')

    def _current(self, document):
        if (document['user_id'], document['connection_id']) != (self.owner, self.cid):
            raise LedgerError('ownership_unavailable')
        current = self.vault.get_connection(self.owner, self.cid)
        if current is None or current['revision'] != document['revision']:
            raise LedgerError('operation_stale')
        return current

    def preflight(self, document):
        """Validate authority and return historical UUIDs for read-only observation."""
        from .ledger import validate_storage, validate_authority, _assert_assignment, _identity_key
        from .connections import destination_key
        with self.vault._transaction():
            self._current(document)
            validate_storage(self.vault)
            assignments, _ = validate_authority(self.vault)
            identity = {'kind': 'destination', 'destination': destination_key(document['bring_list_uuid'])}
            _assert_assignment(self.vault, document, identity)
            if self.vault.db.execute('SELECT 1 FROM ownership_claims WHERE identity_key=?',
                                     (_identity_key(self.vault, identity),)).fetchone():
                raise LedgerError('ownership_legacy_hold')
            return {
                holder['identity']['entry_id']: {record['previous_uuid'] for record in holder['retained']['reactivations']}
                for assignment in assignments.values() for holder in assignment['holders']
                if (holder['owner'], holder['connection_id']) == (self.owner, self.cid)
                and holder['retained'].get('reactivations')
            }

    def deletion_eligible(self, document, key):
        from .ledger import _sync_guard, _assert_assignment, item_identity, _intent
        with self.vault._transaction():
            self._current(document)
            _sync_guard(self.vault, document, key)
            _, own = _assert_assignment(self.vault, document, item_identity(document, key))
            intent = _intent(self.vault, document, key)
            if own is None or intent and intent['state'] != 'completed':
                raise LedgerError('ownership_conflict')

    def reactivation_targets(self, document, key, *, operation=None):
        from .ledger import reactivation_guard
        with self.vault._transaction():
            current = self._current(document)
            _, _, holder, _ = reactivation_guard(self.vault, current, key, operation=operation, recovering=operation is not None)
        return {holder['identity']['bring_uuid']} | {
            record['previous_uuid'] for record in holder['retained'].get('reactivations', [])}

    def _check_reactivation_source(self, document, key, expected):
        import time
        from .reactivation import source_evidence
        from .sync import row_in_scope
        if (self.scope is None or self.scope[0] != key or self.scope[1] is None or
                not 0 <= time.monotonic() - self.scope[2] <= 60 or
                not row_in_scope(document, self.scope[1]) or source_evidence(self.scope[1]) != expected):
            raise LedgerError('operation_stale')

    def begin(self, document, key, kind, before_t, before_b, after_t, after_b, *, reactivation=None):
        from .ledger import record_attempt, configuration_binding
        with self.vault._transaction():
            current = self._current(document)
            self._check_scope(document, key)
            if configuration_binding(self.vault, current) != configuration_binding(self.vault, document):
                raise LedgerError('operation_stale')
            if reactivation is not None:
                self._check_reactivation_source(current, key, reactivation['source'])
                if current['links'].get(key) != document['links'].get(key):
                    raise LedgerError('operation_stale')
            updated = deepcopy(document)
            updated['revision'] = self.vault._save(self.owner, self.cid, updated,
                diagnostics=[('removal_attempted', 'attempted', key)] if kind == 'bring_remove' else
                    [('resolution_attempted','attempted',key)] if self.reviewed else ())
            operation = record_attempt(self.vault, updated, key, kind, before_t, before_b, after_t, after_b,
                                       reactivation=reactivation)
        document['revision'] = updated['revision']
        return operation

    def delivery_fence(self, document, operation):
        from .ledger import _intent, configuration_binding, _sync_guard, reactivation_guard
        with self.vault._transaction():
            stored = self._current(document)
            key = operation['entry_id']
            self._check_scope(stored, key)
            if operation['kind'] == 'bring_reactivate':
                self._check_reactivation_source(stored, key, operation['reactivation']['source'])
                reactivation_guard(self.vault, stored, key, operation=operation)
            else:
                _sync_guard(self.vault, stored, key)
            current = _intent(self.vault, stored, key)
            if (current != operation or current['state'] != 'attempted' or
                    configuration_binding(self.vault, document) != operation['configuration']):
                raise LedgerError('operation_uncertain')

    def pending(self):
        from .ledger import pending_intents
        return pending_intents(self.vault, self.owner, self.cid)

    def uncertain(self, document, operation):
        from .ledger import _intent, finish_intent
        with self.vault._transaction():
            if (document['user_id'], document['connection_id']) != (self.owner, self.cid):
                raise LedgerError('ownership_unavailable')
            current = _intent(self.vault, document, operation['entry_id'])
            if current and current['operation_id'] == operation['operation_id'] and current['state'] == 'attempted':
                finish_intent(self.vault, document, current, uncertain=True)
                updated = self.vault.get_connection(self.owner, self.cid)
                revision = self.vault._save(self.owner, self.cid, updated,
                    diagnostics=[('removal_uncertain' if current['kind'] == 'bring_remove' else
                                  'operation_uncertain', 'uncertain', current['entry_id'])])
            else:
                revision = None
        if revision is not None:
            document['revision'] = revision

    def restore_quarantined(self, document, key):
        """Discard uncommitted engine edits after item-local delivery failure.

        Fresh storage/configuration and graph checks are mandatory before other
        items proceed. A retired/stale/corrupt connection still aborts the cycle.
        """
        from .ledger import configuration_binding, validate_authority, validate_storage
        with self.vault._transaction():
            current = self.vault.get_connection(self.owner, self.cid)
            if (current is None or configuration_binding(self.vault, current) != configuration_binding(self.vault, document)):
                raise LedgerError('operation_stale')
            validate_storage(self.vault); validate_authority(self.vault)
            if not any(op['entry_id'] == key for op in self.pending()):
                raise LedgerError('operation_stale')
        self.verified = self.adoption = None
        document.clear(); document.update(current)

    def save(self, document):
        from .ledger import _intent, finish_intent, record_attempt, _sync_guard, validate_authority, validate_storage
        operation = self.verified
        if operation is None and self.adoption is None:
            self.vault.save_connection(self.owner, self.cid, document)
            return
        if operation is not None:
            key = operation['entry_id']
            link = document['links'].get(key)
            matches = (link is None if operation['after_t'] is None or operation['after_b'] is None else
                       link is not None and link.get('t') == operation['after_t'] and link.get('b') == operation['after_b'] and not link.get('resolved'))
            if not matches:
                raise LedgerError('operation_unverified')
        with self.vault._transaction():
            self._current(document)
            validate_storage(self.vault); validate_authority(self.vault)
            if self.adoption is not None:
                key, t, b = self.adoption
                self._check_scope(document, key)
                link = document['links'].get(key)
                if link is None or link.get('t') != t or link.get('b') != b or link.get('resolved'):
                    raise LedgerError('operation_unverified')
                _sync_guard(self.vault, document, key)
            if operation is not None:
                _sync_guard(self.vault, document, operation['entry_id'])
                self._check_scope(document, operation['entry_id'])
            updated = deepcopy(document)
            updated['revision'] = self.vault._save(self.owner, self.cid, updated,
                completing=None if operation is None else operation['operation_id'],
                diagnostics=[('removal_verified', 'verified', operation['entry_id'])]
                    if operation is not None and operation['kind'] == 'bring_remove' else
                    [('recovery_verified','verified',operation['entry_id'])] if self.recovering else
                    [('resolution_verified','verified',operation['entry_id'] if operation else self.adoption[0])]
                        if self.reviewed else ())
            if operation is None:
                operation = record_attempt(self.vault, updated, key, 'adopt', t, b, t, b)
            else:
                current = _intent(self.vault, updated, key)
                if current is None or current['operation_id'] != operation['operation_id']:
                    raise LedgerError('operation_stale')
                operation = current
            finish_intent(self.vault, updated, operation, recovering=self.recovering)
        document['revision'] = updated['revision']
        self.verified = self.adoption = None
        self.reviewed = self.recovering = False

    def complete_reactivation(self, document, operation, *, recovering=False):
        from .ledger import finish_intent, reactivation_guard, validate_authority
        key = operation['entry_id']
        link = {'t': deepcopy(operation['after_t']), 'b': deepcopy(operation['after_b']), 'missing': 0}
        with self.vault._transaction():
            current = self._current(document)
            self._check_scope(current, key)
            self._check_reactivation_source(current, key, operation['reactivation']['source'])
            reactivation_guard(self.vault, current, key, operation=operation, recovering=recovering)
            updated = deepcopy(document)
            updated['links'][key] = link
            updated.setdefault('item_targets', {})[key] = operation['identity']['bring_uuid']
            updated['revision'] = self.vault._save(self.owner, self.cid, updated,
                completing=operation['operation_id'], reactivation=operation,
                diagnostics=[('recovery_verified', 'verified', key)])
            finish_intent(self.vault, updated, operation, recovering=recovering)
            validate_authority(self.vault)
        document['links'][key] = link
        document['item_targets'] = updated['item_targets']
        document['revision'] = updated['revision']

    def recover_verified(self, document, operation):
        """Called only after fresh read-only exact equivalence in sync_profile."""
        if operation['kind'] == 'bring_reactivate':
            self.complete_reactivation(document, operation, recovering=True)
            return
        if operation['kind'] in ('bring_remove','tandoor_delete') or operation['after_t'] is None or operation['after_b'] is None:
            raise LedgerError('operation_unverified')
        self.recovering = True
        key = operation['entry_id']
        if document['links'].get(key, {}).get('resolved'):
            raise LedgerError('ownership_archive_protected')
        link = document['links'].setdefault(key, {})
        link.update(t=deepcopy(operation['after_t']), b=deepcopy(operation['after_b']), missing=0)
        for field in ('missing_since','notice','review_reason','source_state','deletion_candidate'):link.pop(field,None)
        if (link['t']['name'],link['t']['spec'])!=(link['b']['name'],link['b']['spec']):
            link['notice']='Bring text changes cannot safely be applied to Tandoor'
        pending = document.get('reconciliation', {}).get('items', {})
        pending.pop(key, None)
        if 'reconciliation' in document and not pending:
            document.pop('reconciliation')
        self.verified = operation
        self.save(document)
