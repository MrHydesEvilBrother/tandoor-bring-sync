"""Fresh scope evidence and atomic B2 activation, never remote-write authority."""
import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import dataclass, field
import hmac
import time

import aiohttp

from bridge.config import BridgeError
from .connections import ConnectionConflict, activation_state, origin_key
from .sources import entry_membership, select_entries, selection_for

LIFETIME = 60


@dataclass(frozen=True)
class ActivationEvidence:
    candidate: str = field(repr=False)
    catalog: str = field(repr=False)
    scopes: dict = field(repr=False)
    started: float
    deadline: float
    seal: str = field(repr=False)


def check_deadline(deadline):
    if time.monotonic() >= deadline:
        raise ConnectionConflict('activation_timeout')


@asynccontextmanager
async def activation_budget(deadline=None):
    if deadline is None:
        deadline = time.monotonic() + LIFETIME
    check_deadline(deadline)
    timeout = asyncio.timeout(deadline - time.monotonic())
    try:
        async with timeout:
            yield deadline
    except TimeoutError:
        if timeout.expired():
            raise ConnectionConflict('activation_timeout') from None
        raise


def _binding(vault, domain, value):
    from .ledger import _mac
    return _mac(vault.key_bytes, 'b2.activation.' + domain, value)


def candidate_binding(vault, document):
    fields = {k: document.get(k) for k in ('connection_id', 'user_id', 'tandoor_url', 'tandoor_token',
        'bring_email', 'bring_password', 'bring_list_uuid', 'list_id', 'mode', 'source_config_revision')}
    if 'bring_account_uuid' in document:
        fields['bring_account_uuid'] = document['bring_account_uuid']
    if document.get('auto_tandoor_delete'):
        fields['auto_tandoor_delete'] = True
    if 'replacement' in document:
        fields['replacement'] = document['replacement']
    fields.update(selection=selection_for(document).document(), revision=document.get('revision', 0))
    return _binding(vault, 'candidate', fields)


def _can_overlap(left, right):
    """Use only mutually exclusive scope predicates, regardless of visibility."""
    if origin_key(left['tandoor_url']) != origin_key(right['tandoor_url']):
        return False
    if left['mode'] == right['mode'] == 'own' and left['user_id'] != right['user_id']:
        return False
    a, b = selection_for(left), selection_for(right)
    return bool((a.list_ids and b.list_ids) or (a.include_unassigned and b.include_unassigned))


def _catalog_binding(vault, catalog):
    return _binding(vault, 'catalog', [activation_state(document) for document in catalog])


def _activation_catalog(vault):
    instance = vault._runtime_instance
    if instance is not None:
        vault.require_instance(instance)
    catalog = vault.worker_documents({})
    from .ownership import MAX_CATALOG
    if len(catalog) > MAX_CATALOG:
        raise ConnectionConflict('activation_capacity')
    return catalog


async def read_activation(vault, candidate, session, *, deadline=None):
    """Read complete scope for the candidate and peers whose scopes may intersect."""
    async with activation_budget(deadline) as deadline:
        return await _read_activation(vault, candidate, session, deadline)


async def _read_activation(vault, candidate, session, deadline):
    from .setup import FlowError, TandoorClient, configuration, tandoor_lists
    catalog = _activation_catalog(vault)
    replacing = (candidate.get('replacement', {}).get('predecessor')
                 if vault.get_connection(candidate['user_id'], candidate['connection_id']) is None else None)
    if replacing:
        from .replacement import predecessor, exclusions
        old = predecessor(vault, candidate)
        if exclusions(vault, old) != candidate['replacement']['excluded_entry_ids']:
            raise ConnectionConflict('replacement_changed')
    origins = {origin_key(candidate['tandoor_url'])} | {
        origin_key(d['tandoor_url']) for d in catalog if d['user_id'] == candidate['user_id']}
    relevant = [d for d in catalog if d['connection_id'] not in (candidate['connection_id'], replacing) and
                not d.get('superseded_by') and
                origin_key(d['tandoor_url']) in origins]
    # The transaction can enable other connections of the same owner, so all
    # their active scopes still require live review. An unrelated peer may be
    # omitted only if it cannot match any entry in those scopes or the candidate.
    owner_documents = [candidate] + [d for d in relevant if d['user_id'] == candidate['user_id']]
    read_documents = [d for d in relevant if d['user_id'] == candidate['user_id'] or
                      any(_can_overlap(d, owner) for owner in owner_documents)] + [candidate]
    rules = [(d['connection_id'], origin_key(d['tandoor_url']), selection_for(d),
              d['user_id'] if d['mode'] == 'own' else None,
              set(d.get('replacement', {}).get('excluded_entry_ids', ()))) for d in [candidate] + relevant]
    scopes, observations = {}, {}
    expected = {d['connection_id']: set() for d in read_documents}
    for document in read_documents:
        check_deadline(deadline)
        cid = document['connection_id']
        cfg = configuration(document['tandoor_url'], {'token':document['tandoor_token'],
            'email':document['bring_email'], 'password':document['bring_password'],
            'bring_uuid':document['bring_list_uuid']}, selected=True)
        selection = selection_for(document)
        try:
            cfg.validate()
            source = TandoorClient(session, cfg)
            if await source.current_user_id() != document['user_id']:
                raise ConnectionConflict('activation_unavailable')
            available = await tandoor_lists(session, cfg)
            if not set(selection.list_ids) <= {r['id'] for r in available}:
                raise ConnectionConflict('activation_unavailable')
            rows = await source.entries()
            selected = select_entries(rows, selection, user_id=document['user_id'], mode=document['mode'])
            if await source.current_user_id() != document['user_id']:
                raise ConnectionConflict('activation_unavailable')
        except (BridgeError, FlowError, aiohttp.ClientError, TimeoutError):
            if document is candidate:
                raise
            raise ConnectionConflict('activation_unavailable') from None
        scopes[cid] = sorted(set(selected) - set(document.get('replacement', {}).get('excluded_entry_ids', ())), key=int)
        origin = origin_key(document['tandoor_url'])
        for row in rows:
            check_deadline(deadline)
            key, creator, memberships = entry_membership(row)
            scope = (creator, tuple(sorted(memberships)))
            identity = (origin, key)
            if identity in observations:
                if observations[identity] != scope:
                    raise ConnectionConflict('activation_changed')
                continue
            observations[identity] = scope
            # Check positive observations even against peers we did not query.
            # An observation that matches only such a peer grants no claim.
            matches = [other for other, other_origin, rule, owner, excluded in rules
                       if origin == other_origin and (owner is None or owner == creator) and
                       key not in excluded and rule.matches(memberships)]
            if len(matches) > 1 and any(other in expected for other in matches):
                raise ConnectionConflict('activation_overlap')
            if matches and matches[0] in expected:
                expected[matches[0]].add(key)
    if any(keys != set(scopes[cid]) for cid, keys in expected.items()):
        raise ConnectionConflict('activation_unavailable')
    # Surface retained/retired/archive conflicts during preview as well as in
    # the final transaction. These reads acquire no ownership or retry grant.
    from .ledger import _assert_assignment, _identity_key, item_identity, validate_authority, validate_storage
    from .connections import destination_key
    validate_storage(vault); validate_authority(vault)
    identities = [(document, item_identity(document, key)) for document in read_documents
                  for key in scopes[document['connection_id']]]
    identities.append((candidate, {'kind':'destination', 'destination':destination_key(candidate['bring_list_uuid'])}))
    for document, identity in identities:
        check_deadline(deadline)
        if replacing and document['connection_id'] == candidate['connection_id']:
            from .replacement import assert_preview_assignment
            assert_preview_assignment(vault, candidate, identity)
        else:
            _assert_assignment(vault, document, identity)
        if vault.db.execute('SELECT 1 FROM ownership_claims WHERE identity_key=?', (_identity_key(vault, identity),)).fetchone():
            raise ConnectionConflict('ownership_conflict')
    payload = {'candidate': candidate_binding(vault, candidate),
               'catalog': _catalog_binding(vault, catalog), 'scopes': scopes,
               'started': deadline - LIFETIME, 'deadline': deadline}
    check_deadline(deadline)
    return ActivationEvidence(**payload, seal=_binding(vault, 'evidence', payload))


def check_activation(vault, candidate, evidence):
    """Validate sealed evidence against the original catalog in a transaction."""
    vault._require_transaction()
    if not isinstance(evidence, ActivationEvidence):
        raise ConnectionConflict('activation_unavailable')
    payload = {name: getattr(evidence, name) for name in ('candidate', 'catalog', 'scopes', 'started', 'deadline')}
    catalog = _activation_catalog(vault)
    if (not evidence.started <= time.monotonic() < evidence.deadline or
            not hmac.compare_digest(evidence.seal, _binding(vault, 'evidence', payload)) or
            evidence.candidate != candidate_binding(vault, candidate) or
            evidence.catalog != _catalog_binding(vault, catalog)):
        raise ConnectionConflict('activation_changed')
    vault._validate_authority()
    return catalog


def reserve_activation(vault, candidate, evidence):
    catalog = check_activation(vault, candidate, evidence)
    reserve_scopes(vault, candidate, evidence, catalog)


def reserve_scopes(vault, candidate, evidence, catalog):
    """Transaction-only projection after the caller checked sealed evidence."""
    from .ledger import _assert_assignment, _claim, _identity_key, item_identity
    vault._require_transaction()
    from .connections import destination_key
    destination = {'kind': 'destination', 'destination': destination_key(candidate['bring_list_uuid'])}
    _assert_assignment(vault, candidate, destination)
    if vault.db.execute('SELECT 1 FROM ownership_claims WHERE identity_key=?',
                        (_identity_key(vault, destination),)).fetchone():
        raise ConnectionConflict('ownership_conflict')
    documents = {d['connection_id']: d for d in catalog}
    documents[candidate['connection_id']] = candidate
    for cid, keys in evidence.scopes.items():
        document = documents[cid]
        for key in keys:
            check_deadline(evidence.deadline)
            identity = item_identity(document, key)
            _assert_assignment(vault, document, identity)
            if vault.db.execute('SELECT 1 FROM ownership_claims WHERE identity_key=?',
                                (_identity_key(vault, identity),)).fetchone():
                raise ConnectionConflict('ownership_conflict')
            _claim(vault, document, identity)


def mark_reviewed_owner(vault, uid):
    """Enable only an owner whose whole catalog participated in activation.

    Existing credentials/baselines/status/timestamps stay exact. The new local
    capability flag is immutable through ordinary saves, and needs no schema bump.
    """
    vault._require_transaction()
    for document in vault.list_connections(uid):
        if document.get('independent_active'):
            continue
        updated = deepcopy(document)
        updated['independent_active'] = True
        updated['revision'] += 1
        result = vault.db.execute('UPDATE connections SET revision=?,ciphertext=? WHERE uid=? AND id=? AND revision=?',
            (updated['revision'], vault._encrypt(updated), uid, document['connection_id'], document['revision']))
        if result.rowcount != 1:
            raise ConnectionConflict('activation_changed')
