"""C1 read-only ownership evidence. No reservation or remote-write authority.

Persisted mappings, archives and reconciliation decisions remain the only durable facts.
Proposals/snapshots are process-local diagnostics. Acquisition/release is disabled
until every writer participates in a reviewed atomic claim protocol.
"""
from copy import deepcopy
from dataclasses import dataclass, field, replace
from enum import Enum
import hashlib
import hmac
import json
import math
import secrets
import sqlite3
import time

import aiohttp

from bridge.bring import BringClient
from bridge.config import BridgeError
from bridge.tandoor import TandoorClient
from .connections import collision, destination_key, origin_key, validate_document
from .identity import source_item_uuid
from .lifecycle import owner_connection
from .setup import FlowError, tandoor_lists, validate_bring_lists
from .sources import SourceSelection, entry_membership, positive_id, select_entries, selection_for
from .sync import bring_snapshot, config_for, snapshot_entry, tandoor_detail

SNAPSHOT_LIFETIME = 60
MAX_CATALOG = 2000
MAX_DETAIL_READS = 100
MAX_BRING_ITEMS = 5000
_PROCESS = secrets.token_urlsafe(32)
_monotonic = time.monotonic


class OwnershipError(RuntimeError):
    """Fixed internal codes only; never include an upstream exception or identity."""


class ClaimState(str, Enum):
    OWNED = 'owned'
    PROPOSED = 'proposed'
    RETAINED = 'retained'
    UNCERTAIN = 'uncertain'
    # Contract states for a future durable transition, never issued by C1.
    RESERVED = 'reserved'
    COMPLETED = 'completed'
    ABANDONED = 'abandoned'


@dataclass(frozen=True)
class EntryIdentity:
    origin: tuple = field(repr=False)
    entry_id: str = field(repr=False)


@dataclass(frozen=True)
class Claim:
    identity: EntryIdentity = field(repr=False)
    bring_uuid: str = field(repr=False)
    basis: str
    state: ClaimState
    reconciliation: str = 'none'
    visibility: str = 'unknown'
    bring_observed: bool | None = None


@dataclass(frozen=True)
class Observation:
    entry_id: str = field(repr=False)
    creator: int | None = field(repr=False)
    memberships: tuple = field(repr=False)
    visibility: str
    in_snapshot: bool
    detail: str = 'not_needed'


@dataclass(frozen=True)
class OwnershipSnapshot:
    connection: str = field(repr=False)
    owner: int = field(repr=False)
    binding: str = field(repr=False)
    selection: SourceSelection = field(repr=False)
    observations: tuple[Observation, ...] = field(repr=False)
    bring_ids: frozenset[str] = field(repr=False)
    started: float = field(repr=False)
    process: str = field(repr=False)
    seal: str = field(default='', repr=False)


@dataclass(frozen=True)
class OwnershipReport:
    verdict: str
    conflicts: tuple[str, ...]
    uncertainties: tuple[str, ...]
    activation_blockers: tuple[str, ...]
    claims: tuple[Claim, ...] = field(repr=False)

    @property
    def authorizes_remote_writes(self):
        return False


def entry_identity(document, key):
    if (not isinstance(key, str) or not 1 <= len(key) <= 19 or not key.isascii() or
            not key.isdecimal() or str(int(key)) != key):
        raise OwnershipError('ownership_identity_invalid')
    try:
        positive_id(int(key))
        return EntryIdentity(origin_key(document['tandoor_url']), key)
    except (ValueError, KeyError):
        raise OwnershipError('ownership_identity_invalid') from None


def _owned(vault, owner, cid):
    try:
        document = owner_connection(vault, owner, cid)
    except (ValueError, TypeError, RuntimeError, sqlite3.Error):
        raise OwnershipError('ownership_unavailable') from None
    if document is None:
        raise OwnershipError('ownership_unavailable')
    return document


def _mac(key, domain, value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
    return hmac.new(key, domain.encode() + b'\0' + raw, hashlib.sha256).hexdigest()


def _binding(key, document):
    # Bind row revision, credentials, unknown fields and all deletion/reconciliation
    # evidence. This intentionally conservative diagnostic never pauses the worker.
    return _mac(key, 'ownership.document.v1', document)


def local_claims(document, *, now=None):
    """Project retained identity, never infer release from scope/history/expiry."""
    now = time.time() if now is None else now
    if type(now) not in (int, float) or not math.isfinite(now) or now < 0:
        raise OwnershipError('ownership_clock_invalid')
    result = []
    for key, link in document['links'].items():
        result.append(Claim(entry_identity(document, key), source_item_uuid(document, key),
                            'archive' if link.get('resolved') else 'mapping',
                            ClaimState.RETAINED if link.get('resolved') else ClaimState.OWNED))
    pending = document.get('reconciliation') or {}
    for key, decision in pending.get('items', {}).items():
        state = ('uncertain' if decision['attempted'] or now < pending['created_at'] else 'invalidated' if pending.get('invalidated') else
                 'expired' if now > pending['deadline'] else 'approved')
        result.append(Claim(entry_identity(document, key), source_item_uuid(document, key), 'reconciliation',
                            ClaimState.UNCERTAIN if state != 'approved' else ClaimState.RETAINED,
                            reconciliation=state))
    return tuple(sorted(result, key=lambda claim: int(claim.identity.entry_id)))


def inspect_claims(vault, owner, cid):
    """Owner-qualified inspection; never return another connection's claims."""
    return local_claims(_owned(vault, owner, cid))


def _observation(document, selection, row, *, in_snapshot, detail='not_needed'):
    key, creator, memberships = entry_membership(row)
    snapshot_entry(row)
    state = ('owner_out_of_scope' if document['mode'] == 'own' and creator != document['user_id'] else
             'selected' if selection.matches(memberships) else 'outside_sources')
    return Observation(key, creator, tuple(sorted(memberships)), state, in_snapshot, detail)


def _payload(snapshot):
    return {'connection': snapshot.connection, 'owner': snapshot.owner, 'binding': snapshot.binding,
            'selection': snapshot.selection.document(), 'started': snapshot.started, 'process': snapshot.process,
            'observations': [(row.entry_id, row.creator, row.memberships, row.visibility, row.in_snapshot, row.detail)
                             for row in snapshot.observations], 'bring_ids': sorted(snapshot.bring_ids)}


async def read_snapshot(vault, owner, cid, session, *, selection=None):
    """Read one owner's services using existing bounded parsers. Never save/write.

    Other same-origin connections need independently built snapshots; absence of
    their evidence is uncertainty, not an empty scope. TTL starts before I/O.
    """
    document = _owned(vault, owner, cid)
    selection = selection_for(document) if selection is None else selection
    if not isinstance(selection, SourceSelection):
        raise OwnershipError('ownership_selection_invalid')
    started = _monotonic()
    binding = _binding(vault.key_bytes, document)
    try:
        cfg = config_for(document)
        cfg.validate()
        source, target = TandoorClient(session, cfg), BringClient(session, cfg)
        if await source.current_user_id() != owner:
            raise OwnershipError('ownership_permission_unverified')
        available = await tandoor_lists(session, cfg)
        if not set(selection.list_ids) <= {row['id'] for row in available}:
            raise OwnershipError('ownership_permission_unverified')
        targets = validate_bring_lists(await target.lists())
        target_ids = {destination_key(row['uuid']) for row in targets}
        if len(target_ids) != len(targets) or destination_key(cfg.bring_list_uuid) not in target_ids:
            raise OwnershipError('ownership_permission_unverified')
        rows = await source.entries()
        select_entries(rows, selection, user_id=owner, mode=document['mode'])
        observations = {str(row['id']): _observation(document, selection, row, in_snapshot=True) for row in rows}
        missing = {claim.identity.entry_id for claim in local_claims(document)} - observations.keys()
        if len(missing) > MAX_DETAIL_READS:
            raise OwnershipError('ownership_snapshot_too_large')
        for key in sorted(missing, key=int):
            detail = await tandoor_detail(session, cfg, key)
            if detail is None:
                observations[key] = Observation(key, None, (), 'unobserved', False, 'not_found')
            else:
                row = _observation(document, selection, detail, in_snapshot=False, detail='found')
                if row.entry_id != key:
                    raise OwnershipError('ownership_snapshot_invalid')
                observations[key] = row
        response = await target._call(target.api.get_list, cfg.bring_list_uuid)
        if (destination_key(response.uuid) != destination_key(cfg.bring_list_uuid) or
                not isinstance(response.items.purchase, list) or not isinstance(response.items.recently, list)):
            raise OwnershipError('ownership_snapshot_invalid')
        if len(response.items.purchase) + len(response.items.recently) > MAX_BRING_ITEMS:
            raise OwnershipError('ownership_snapshot_too_large')
        bring = bring_snapshot(response)
        bring_ids = frozenset(destination_key(key) for key in bring)
        if len(bring_ids) != len(bring):
            raise OwnershipError('ownership_snapshot_invalid')
        if await source.current_user_id() != owner:
            raise OwnershipError('ownership_permission_unverified')
        current = _owned(vault, owner, cid)
        if _binding(vault.key_bytes, current) != binding:
            raise OwnershipError('ownership_changed')
        snapshot = OwnershipSnapshot(cid, owner, binding, selection,
                                     tuple(observations[key] for key in sorted(observations, key=int)),
                                     bring_ids, started, _PROCESS)
        if _monotonic() - started > SNAPSHOT_LIFETIME:
            raise OwnershipError('ownership_snapshot_expired')
        return replace(snapshot, seal=_mac(vault.key_bytes, 'ownership.snapshot.v1', _payload(snapshot)))
    except OwnershipError:
        raise
    except (BridgeError, FlowError, aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
        raise OwnershipError('ownership_snapshot_unavailable') from None


def _snapshot_valid(snapshot, document, key, now):
    if not isinstance(snapshot, OwnershipSnapshot):
        return False
    try:
        return (snapshot.process == _PROCESS and snapshot.connection == document['connection_id'] and
                snapshot.owner == document['user_id'] and math.isfinite(snapshot.started) and
                0 <= now - snapshot.started <= SNAPSHOT_LIFETIME and
                hmac.compare_digest(snapshot.binding, _binding(key, document)) and
                hmac.compare_digest(snapshot.seal, _mac(key, 'ownership.snapshot.v1', _payload(snapshot))))
    except (ValueError, TypeError, AttributeError):
        return False


def _catalog(vault):
    # Existing single SQL cursor pins a coherent SQLite read snapshot. No cache
    # from an earlier analysis and no new table, transaction, baseline or write.
    try:
        documents = vault.worker_documents({})
        if len(documents) > MAX_CATALOG:
            raise OwnershipError('ownership_catalog_too_large')
        for document in documents:
            validate_document(document, schema=2)
        return documents
    except OwnershipError:
        raise
    except (ValueError, RuntimeError, TypeError, KeyError, sqlite3.Error):
        raise OwnershipError('ownership_catalog_unavailable') from None


def evaluate_ownership(vault, owner, cid, snapshots, *, selection=None):
    """Sanitized owner-bound analysis; clear means only no observed conflict."""
    _owned(vault, owner, cid)  # Check access before any trusted global catalog read.
    documents = _catalog(vault)
    candidate = next((row for row in documents if row['connection_id'] == cid and row['user_id'] == owner), None)
    if candidate is None:
        raise OwnershipError('ownership_unavailable')
    selection = selection_for(candidate) if selection is None else selection
    if not isinstance(selection, SourceSelection):
        raise OwnershipError('ownership_selection_invalid')
    if type(snapshots) not in (list, tuple):
        raise OwnershipError('ownership_snapshot_invalid')
    snapshot_list = snapshots
    if len(snapshot_list) > MAX_CATALOG or any(not isinstance(row, OwnershipSnapshot) for row in snapshot_list):
        raise OwnershipError('ownership_snapshot_invalid')
    views = {row.connection: row for row in snapshot_list}
    if len(views) != len(snapshot_list):
        raise OwnershipError('ownership_snapshot_invalid')
    conflicts, uncertainties, blockers = set(), set(), {'ownership_activation_disabled'}
    now = _monotonic()
    own = views.get(cid)
    own_valid = _snapshot_valid(own, candidate, vault.key_bytes, now) and own.selection == selection
    if not own_valid:
        uncertainties.add('candidate_snapshot_unverified')
    own_rows = {row.entry_id: row for row in own.observations} if own_valid else {}
    claims = []
    for claim in local_claims(candidate):
        row = own_rows.get(claim.identity.entry_id)
        claims.append(replace(claim, visibility=row.visibility if row else 'unknown',
                              bring_observed=claim.bring_uuid in own.bring_ids if own_valid else None))
        if row and row.visibility != 'selected':
            uncertainties.add('retained_identity_outside_scope' if row.visibility != 'unobserved' else 'retained_identity_unobserved')
        if own_valid and claim.bring_uuid not in own.bring_ids:
            uncertainties.add('retained_bring_unobserved')
        if claim.state == ClaimState.UNCERTAIN:
            uncertainties.add('reconciliation_uncertain')
    retained = {claim.identity.entry_id for claim in claims}
    selected = {key for key, row in own_rows.items() if row.visibility == 'selected'}
    claims.extend(Claim(entry_identity(candidate, key), source_item_uuid(candidate, key), 'proposal', ClaimState.PROPOSED,
                        visibility='selected', bring_observed=source_item_uuid(candidate, key) in own.bring_ids)
                  for key in sorted(selected - retained, key=int))
    own_ids = retained | selected
    if candidate.get('last_error') == 'reconciliation_required':
        uncertainties.add('reconciliation_uncertain')
    proposed = deepcopy(candidate)
    if selection != selection_for(candidate):
        proposed['source_selection'] = selection.document()
    others = [row for row in documents if row['connection_id'] != cid]
    if sum(row['user_id'] == owner for row in documents) > 1:
        blockers.add('phase_a_multiple')
    if 'source_selection' in candidate and candidate.get('source_selection_active') is not True:
        blockers.add('source_selection_pending')
    if (guard := collision(proposed, others)):
        blockers.add(guard)
    for other in others:
        if destination_key(other['bring_list_uuid']) == destination_key(candidate['bring_list_uuid']):
            conflicts.add('destination_claim_conflict')
        if origin_key(other['tandoor_url']) != origin_key(candidate['tandoor_url']):
            continue
        other_claims = local_claims(other)
        if own_ids & {claim.identity.entry_id for claim in other_claims}:
            conflicts.add('retained_entry_claim_conflict')
        view = views.get(other['connection_id'])
        if not _snapshot_valid(view, other, vault.key_bytes, now) or view.selection != selection_for(other):
            uncertainties.add('other_scope_unverified')
            continue
        other_rows = {row.entry_id: row for row in view.observations}
        other_selected = {key for key, row in other_rows.items() if row.visibility == 'selected'}
        if own_ids & other_selected:
            conflicts.add('observed_entry_claim_conflict')
        for key in own_rows.keys() & other_rows.keys():
            a, b = own_rows[key], other_rows[key]
            if (a.creator, a.memberships) != (b.creator, b.memberships):
                uncertainties.add('remote_membership_changed')
    verdict = 'conflict' if conflicts else 'uncertain' if uncertainties else 'clear'
    return OwnershipReport(verdict, tuple(sorted(conflicts)), tuple(sorted(uncertainties)), tuple(sorted(blockers)), tuple(claims))


async def ownership_preflight(vault, owner, cid, session, *, selection=None, observations=()):
    """Read-only orchestration, conservatively invalidated by any local change."""
    _owned(vault, owner, cid)
    if (type(observations) not in (list, tuple) or len(observations) >= MAX_CATALOG or
            any(not isinstance(row, OwnershipSnapshot) for row in observations)):
        raise OwnershipError('ownership_snapshot_invalid')
    before = _mac(vault.key_bytes, 'ownership.catalog.v1', _catalog(vault))
    own = await read_snapshot(vault, owner, cid, session, selection=selection)
    _owned(vault, owner, cid)
    report = evaluate_ownership(vault, owner, cid, (own, *observations), selection=selection)
    after = _mac(vault.key_bytes, 'ownership.catalog.v1', _catalog(vault))
    if before != after:
        return replace(report, verdict='conflict' if report.conflicts else 'uncertain',
                       uncertainties=tuple(sorted(set(report.uncertainties) | {'local_catalog_changed'})))
    return report


def reserve_claims(vault, owner, cid, *args, **kwargs):
    _owned(vault, owner, cid)
    raise OwnershipError('ownership_activation_disabled')


def release_claims(vault, owner, cid, *args, **kwargs):
    _owned(vault, owner, cid)
    raise OwnershipError('ownership_release_disabled')
