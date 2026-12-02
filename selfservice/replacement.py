"""Reviewed successor lifecycle. No remote mutations or synchronization engine."""
from copy import deepcopy
from dataclasses import dataclass, field
import hmac

from bridge.bring import account_uuid
from .connections import CREDENTIAL_FIELDS, MAX_REPLACEMENT_EXCLUSIONS, ConnectionConflict, activation_state, destination_key, validate_document
from .sources import selection_for


@dataclass(frozen=True)
class ReplacementEvidence:
    activation: object = field(repr=False)
    old_account: str = field(repr=False)
    seal: str = field(repr=False)


def check_account_change(old, candidate, old_account):
    if (destination_key(old['bring_list_uuid']) == destination_key(candidate['bring_list_uuid']) and
            old_account == candidate['bring_account_uuid']):
        raise ConnectionConflict('replacement_use_renewal')


def predecessor(vault, candidate):
    old = vault.get_connection(candidate['user_id'], candidate['replacement']['predecessor'])
    if (old is None or old.get('superseded_by') or old['connection_id'] == candidate['connection_id'] or
            old['tandoor_url'] != candidate['tandoor_url'] or old['mode'] != candidate['mode'] or
            old['tandoor_token'] != candidate['tandoor_token'] or
            selection_for(old) != selection_for(candidate)):
        raise ConnectionConflict('replacement_changed')
    if (old.get('item_targets') and
            destination_key(old['bring_list_uuid']) == destination_key(candidate['bring_list_uuid'])):
        # A replacement normally derives another UUID. On this very list that
        # would discard the verified live UUID or duplicate a retained item.
        raise ConnectionConflict('replacement_unresolved')
    return old


def guard(vault, old):
    from .ledger import pending_intents, validate_storage, validate_authority, HELD_STATES, _identity_key
    operations, claims = validate_storage(vault)
    assignments, _ = validate_authority(vault)
    if old.get('superseded_by'):
        raise ConnectionConflict('replacement_superseded')
    if pending_intents(vault, old['user_id'], old['connection_id']):
        raise ConnectionConflict('operation_uncertain')
    if any((op['owner'], op['connection_id']) == (old['user_id'], old['connection_id']) and
           op['state'] in HELD_STATES for op in operations.values()):
        raise ConnectionConflict('ownership_conflict')
    for value in assignments.values():
        own = next((h for h in value['holders'] if (h['owner'], h['connection_id']) ==
                    (old['user_id'], old['connection_id'])), None)
        if own is None or own['archive']:
            continue
        if (_identity_key(vault, own['identity']) in claims or any(h['owner'] != old['user_id'] or
                not reaches(value['holders'], h, old['connection_id']) for h in value['holders'])):
            raise ConnectionConflict('ownership_conflict')
    if (old.get('reconciliation') or old.get('warnings') or
            old.get('last_error') in ('operation_uncertain', 'reconciliation_required') or
            any(not link.get('resolved') and
            (link.get('notice') or link.get('review_reason')) for link in old['links'].values())):
        raise ConnectionConflict('replacement_unresolved')
    return assignments


def exclusions(vault, old):
    assignments = guard(vault, old)
    result = set(old.get('replacement', {}).get('excluded_entry_ids', []))
    for value in assignments.values():
        for holder in value['holders']:
            if (holder['owner'], holder['connection_id']) == (old['user_id'], old['connection_id']) and holder['archive']:
                result.add(holder['identity']['entry_id'])
    if len(result) > MAX_REPLACEMENT_EXCLUSIONS:
        raise ConnectionConflict('replacement_history_capacity')
    return sorted(result, key=int)


def reaches(holders, holder, cid):
    """Only explicit same-owner, non-archive handoffs form a lineage."""
    seen = set()
    while holder['connection_id'] != cid:
        current = holder['connection_id']
        if current in seen or holder['archive'] or holder['disconnected']:
            return False
        seen.add(current)
        target = holder['retained'].get('handoff', {}).get('to')
        holder = next((h for h in holders if h['owner'] == holder['owner'] and h['connection_id'] == target), None)
        if holder is None:
            return False
    return not holder['disconnected']


def assert_preview_assignment(vault, candidate, identity):
    """Read-only simulation; never make a claim or grant delivery permission."""
    from .ledger import _assert_assignment, _assignment, _identity_key, LedgerError
    old = predecessor(vault, candidate)
    value = _assignment(vault, _identity_key(vault, identity))
    if value is None:
        return
    holders = value['holders']
    if any(not reaches(holders, h, old['connection_id']) or h['owner'] != old['user_id'] for h in holders):
        # An unrelated retired destination may still be reusable under the
        # existing rules. Item/archive/uncertain holds never are.
        _assert_assignment(vault, candidate, identity)
        return
    if identity['kind'] == 'item' and identity['entry_id'] in candidate['replacement']['excluded_entry_ids']:
        raise LedgerError('ownership_archive_protected')


def handoff(vault, old, candidate):
    """Preserve old holders and exact completed slots before starting a new slot.

    All changes occur inside the successor insertion transaction. Archives are
    never handed off. Old destinations stay reserved unless this is an account
    change to the very same list, in which case its reservation follows lineage.
    """
    from .ledger import (_decrypt, _validate_assignment,
                         _intent, item_identity, LedgerError, MAX_OPERATIONS)
    vault._require_transaction()
    for index, raw in vault.db.execute('SELECT * FROM ownership_assignments').fetchall():
        value = _decrypt(vault, raw)
        holder = next((h for h in value['holders'] if
            (h['owner'], h['connection_id']) == (old['user_id'], old['connection_id'])), None)
        if holder is None or holder['archive']:
            continue
        identity = holder['identity']
        if identity['kind'] == 'destination':
            # Retain the successor relationship on the original destination even
            # when no entries exist. Older binaries reject this exact envelope,
            # rather than ignoring a new pause flag and reviving the old worker.
            holder['retained']['successor_connection'] = candidate['connection_id']
        if identity['kind'] == 'destination' and identity['destination'] != destination_key(candidate['bring_list_uuid']):
            vault.db.execute('UPDATE ownership_assignments SET ciphertext=? WHERE identity_key=?', (vault._encrypt(value), index))
            continue
        assert_preview_assignment(vault, candidate, identity)
        if vault.db.execute('SELECT 1 FROM ownership_claims WHERE identity_key=?', (index,)).fetchone():
            raise LedgerError('ownership_legacy_hold')
        operation = _intent(vault, old, identity['entry_id']) if identity['kind'] == 'item' else None
        if operation is not None and operation['state'] != 'completed':
            raise LedgerError('operation_uncertain')
        # Store the entire completed record, not just a digest. The single live
        # journal slot remains keyed by source identity; no old outcome is reset.
        holder['retained']['handoff'] = {'to': candidate['connection_id'], 'completed_intent': operation}
        holder['intent'] = None
        if operation is not None:
            vault.db.execute('DELETE FROM sync_intents WHERE identity_key=?', (index,))
        new_identity = item_identity(candidate, identity['entry_id']) if identity['kind'] == 'item' else identity
        if len(value['holders']) >= MAX_OPERATIONS:
            raise LedgerError('ledger_capacity')
        value['holders'].append({'owner': candidate['user_id'], 'connection_id': candidate['connection_id'],
            'identity': new_identity, 'archive': False, 'disconnected': False, 'retained': {}, 'intent': None})
        _validate_assignment(vault, index, value)
        vault.db.execute('UPDATE ownership_assignments SET ciphertext=? WHERE identity_key=?', (vault._encrypt(value), index))


def replace(vault, uid, candidate, *, expected_revision, evidence):
    """Atomic old-row CAS, lineage/claims/journal handoff and successor insertion."""
    from .activation import ActivationEvidence, _binding, check_activation, reserve_scopes, mark_reviewed_owner
    candidate = deepcopy(candidate)
    if candidate.get('user_id') != uid or candidate.get('links') != {} or candidate.get('auto_tandoor_delete'):
        raise ConnectionConflict('replacement_changed')
    candidate.update(revision=0)
    validate_document(candidate, schema=2)
    if (not isinstance(evidence, ReplacementEvidence) or not isinstance(evidence.activation, ActivationEvidence) or
            not hmac.compare_digest(evidence.seal, _binding(vault, 'replacement-account',
                [evidence.activation.seal, expected_revision, evidence.old_account]))):
        raise ConnectionConflict('replacement_changed')
    with vault._transaction(deadline=evidence.activation.deadline):
        old = predecessor(vault, candidate)
        if old['revision'] != expected_revision or exclusions(vault, old) != candidate['replacement']['excluded_entry_ids']:
            raise ConnectionConflict('replacement_changed')
        if vault.db.execute('SELECT 1 FROM connections WHERE id=?', (candidate['connection_id'],)).fetchone():
            raise ConnectionConflict('replacement_changed')
        check_account_change(old, candidate, evidence.old_account)
        catalog = check_activation(vault, candidate, evidence.activation)
        vault.check_candidate(uid, {**candidate, 'independent_active': True}, exclude_cid=old['connection_id'])
        handoff(vault, old, candidate)
        updated = {**old, 'revision': old['revision'] + 1, 'superseded_by': candidate['connection_id'],
                   'independent_active': True, 'pause_reason': 'replacement_superseded'}
        for key in CREDENTIAL_FIELDS:
            del updated[key]
        updated.pop('credential_recovery', None)
        result = vault.db.execute('UPDATE connections SET revision=?,ciphertext=? WHERE uid=? AND id=? AND revision=?',
            (updated['revision'], vault._encrypt(updated), uid, old['connection_id'], expected_revision))
        if result.rowcount != 1:
            raise ConnectionConflict('replacement_changed')
        document = {**candidate, 'independent_active': True}
        vault.db.execute('INSERT INTO connections VALUES (?,?,?,?)',
            (document['connection_id'], uid, 0, vault._encrypt(document)))
        vault._project(document)
        reserve_scopes(vault, candidate, evidence.activation, catalog)
        mark_reviewed_owner(vault, uid)
        vault._validate_authority()
    return vault.get_connection(uid, candidate['connection_id'])


async def preview(vault, session, origin, uid, draft, *, deadline=None):
    from .activation import activation_budget
    async with activation_budget(deadline) as deadline:
        return await _preview(vault, session, origin, uid, draft, deadline)


async def _preview(vault, session, origin, uid, draft, deadline):
    from .setup import build_preview, setup_document, configuration, validate_bring_lists, FlowError
    from .activation import read_activation, _binding
    from .sync import bring_snapshot
    from .setup import BringClient
    candidate = setup_document(origin, uid, draft)
    old = predecessor(vault, candidate)
    if exclusions(vault, old) != candidate['replacement']['excluded_entry_ids']:
        raise ConnectionConflict('replacement_changed')
    vault.check_candidate(uid, {**candidate, 'independent_active': True}, exclude_cid=old['connection_id'])
    result = await build_preview(session, origin, uid, draft)
    candidate['bring_account_uuid'] = result['bring_account_uuid']
    cfg = configuration(origin, {'token': old['tandoor_token'], 'email': old['bring_email'],
        'password': old['bring_password'], 'bring_uuid': old['bring_list_uuid'],
        'bring_account_uuid': old.get('bring_account_uuid')}, selected=True)
    target = BringClient(session, cfg)
    lists = validate_bring_lists(await target.lists())
    if not any(r['uuid'] == old['bring_list_uuid'] for r in lists):
        raise FlowError('selection_stale', 409)
    snapshot = await target._call(target.api.get_list, old['bring_list_uuid'])
    if snapshot.uuid != old['bring_list_uuid']:
        raise FlowError('preview_failed', 409)
    old_account = account_uuid(target.api.uuid)
    check_account_change(old, candidate, old_account)
    result['fingerprint'] = _binding(vault, 'replacement-preview', {'preview': result['fingerprint'],
        'old': activation_state(old), 'old_account': old_account, 'old_bring': bring_snapshot(snapshot)})
    evidence = await read_activation(vault, candidate, session, deadline=deadline)
    if evidence.scopes[candidate['connection_id']] != result['selected_ids']:
        raise ConnectionConflict('activation_changed')
    seal = _binding(vault, 'replacement-account', [evidence.seal, old['revision'], old_account])
    return result, ReplacementEvidence(evidence, old_account, seal)
