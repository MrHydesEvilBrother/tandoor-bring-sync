"""Owner-confirmed credential changes on the existing connection."""
from dataclasses import dataclass, field
import hmac

import aiohttp

from bridge.bring import BringAuthenticationError, BringClient, BringIdentityError, account_uuid
from bridge.config import BridgeError
from bridge.tandoor import TandoorAccessError, TandoorClient
from .activation import _binding, check_deadline
from .connections import CREDENTIAL_FIELDS, ConnectionConflict, activation_state, validate_document
from .ledger import configuration_binding, pending_intents, recovery_configuration_matches
from .setup import FlowError, TandoorListAccessError, tandoor_lists, validate_bring_lists
from .sources import select_entries, selection_for
from .sync import bring_snapshot, config_for


@dataclass(frozen=True)
class RenewalEvidence:
    revision: int
    deadline: float
    fingerprint: str = field(repr=False)
    local: str = field(repr=False)
    configuration: str = field(repr=False)
    seal: str = field(repr=False)


def changes_from_form(form):
    raw = {}
    for name in CREDENTIAL_FIELDS:
        values = form.getall(name, [])
        if len(values) > 1:
            raise FlowError('form_invalid')
        raw[name] = values[0] if values else ''
    token = raw['tandoor_token'].strip()
    email = raw['bring_email'].strip()
    password = raw['bring_password']
    if len(token) > 4096 or any(c in token for c in '\r\n'):
        raise FlowError('token_failed')
    if (email and (len(email) > 320 or '@' not in email or not password) or
            password and (not password.strip() or len(password) > 4096)):
        raise FlowError('bring_auth_failed')
    if not token and not password:
        raise FlowError('renewal_input')
    return {key: value for key, value in zip(CREDENTIAL_FIELDS, (token, email, password)) if value}


def guard(vault, document):
    if document.get('superseded_by'):
        raise ConnectionConflict('replacement_superseded')
    vault._validate_authority()


def _local(vault, current, pending):
    return _binding(vault, 'renewal-local', {'connection': activation_state(current),
                    'pending': sorted(pending, key=lambda op: op['entry_id'])})


def _with_credentials(current, credentials):
    updated = {**current, **credentials}
    if any(current.get(key) != updated.get(key) for key in (*CREDENTIAL_FIELDS, 'bring_account_uuid')):
        updated['credential_generation'] = current.get('credential_generation', 0) + 1
    return updated


async def _bring_read(session, document):
    target = BringClient(session, config_for(document))
    lists = validate_bring_lists(await target.lists())
    identifier = document['bring_list_uuid']
    if not any(row['uuid'] == identifier for row in lists):
        raise FlowError('renewal_target_access', 409)
    snapshot = await target._call(target.api.get_list, identifier)
    if snapshot.uuid != identifier or snapshot.status not in ('REGISTERED', 'SHARED'):
        raise FlowError('renewal_target_access', 409)
    return account_uuid(target.api.uuid), bring_snapshot(snapshot)


async def preview(vault, session, current, changes, *, deadline):
    """Fresh account and exact same source/target reads. No authority changes."""
    if not changes.keys() <= set(CREDENTIAL_FIELDS):
        raise ConnectionConflict('renewal_changed')
    with vault._transaction(deadline=deadline):
        if vault.get_connection(current['user_id'], current['connection_id']) != current:
            raise ConnectionConflict('renewal_changed')
        guard(vault, current)
        pending = pending_intents(vault, current['user_id'], current['connection_id'])
        local = _local(vault, current, pending)
    candidate = {**current, **changes}
    cfg = config_for(candidate)
    try:
        cfg.validate()
        source = TandoorClient(session, cfg)
        if await source.current_user_id() != current['user_id']:
            raise FlowError('token_owner', 409)
        sources = await tandoor_lists(session, cfg)
        selection = selection_for(current)
        if not set(selection.list_ids) <= {row['id'] for row in sources}:
            raise FlowError('renewal_source_access', 409)
        rows = await source.entries()
        selected = select_entries(rows, selection, user_id=current['user_id'], mode=current['mode'])
    except (TandoorAccessError, TandoorListAccessError):
        raise FlowError('renewal_source_access', 409) from None
    try:
        observed, snapshot = await _bring_read(session, candidate)
    except BringAuthenticationError:
        raise FlowError('bring_auth_failed') from None
    except BringIdentityError:
        raise FlowError('renewal_bring_identity', 409) from None
    prior = current.get('bring_account_uuid')
    if prior is None and any(candidate[k] != current[k] for k in ('bring_email', 'bring_password')):
        # A legacy profile without a pinned ID can only be verified by a
        # successful independent login to its previously authorized target.
        try:
            prior, _ = await _bring_read(session, current)
        except (BridgeError, FlowError, aiohttp.ClientError, TimeoutError):
            raise FlowError('renewal_bring_unverified', 409) from None
    if prior is not None and prior != observed:
        raise FlowError('renewal_bring_identity', 409)
    if await source.current_user_id() != current['user_id']:
        raise FlowError('token_owner', 409)
    candidate = _with_credentials(current, {**changes, 'bring_account_uuid': observed})
    validate_document(candidate, schema=2)
    configuration = configuration_binding(vault, candidate)
    payload = {'local': local, 'configuration': configuration, 'revision': current['revision'], 'deadline': deadline,
               'fingerprint': _binding(vault, 'renewal-preview', {'local': local, 'configuration': configuration,
                                                               'source': selected, 'target': snapshot})}
    check_deadline(deadline)
    return candidate, RenewalEvidence(**payload, seal=_binding(vault, 'renewal-evidence', payload))


def renew(vault, uid, candidate, evidence):
    """Replace only credentials and read-only recovery bindings under row CAS."""
    if not isinstance(evidence, RenewalEvidence) or candidate['user_id'] != uid:
        raise ConnectionConflict('renewal_changed')
    payload = {name: getattr(evidence, name) for name in ('local', 'configuration', 'revision', 'deadline', 'fingerprint')}
    if not hmac.compare_digest(evidence.seal, _binding(vault, 'renewal-evidence', payload)):
        raise ConnectionConflict('renewal_changed')
    cid = candidate['connection_id']
    with vault._transaction(deadline=evidence.deadline):
        current = vault.get_connection(uid, cid)
        if current is None or current['revision'] != evidence.revision or current.get('superseded_by'):
            raise ConnectionConflict('renewal_changed')
        guard(vault, current)
        pending = pending_intents(vault, uid, cid)
        updated = _with_credentials(current, {key: candidate[key] for key in (*CREDENTIAL_FIELDS, 'bring_account_uuid')})
        configuration = configuration_binding(vault, updated)
        if configuration != evidence.configuration or _local(vault, current, pending) != evidence.local:
            raise ConnectionConflict('renewal_changed')
        if configuration != configuration_binding(vault, current):
            eligible = {op['entry_id']: op['operation_id'] for op in pending
                        if op['kind'] not in ('bring_remove', 'tandoor_delete')
                        and recovery_configuration_matches(vault, current, op)}
            if eligible:
                updated['credential_recovery'] = {'configuration': configuration, 'operations': eligible}
            else:
                updated.pop('credential_recovery', None)
        updated['revision'] += 1
        validate_document(updated, schema=2)
        row = vault.db.execute('UPDATE connections SET revision=?,ciphertext=? WHERE uid=? AND id=? AND revision=?',
                               (updated['revision'], vault._encrypt(updated), uid, cid, evidence.revision))
        if row.rowcount != 1:
            raise ConnectionConflict('renewal_changed')
