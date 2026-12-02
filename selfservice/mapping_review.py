"""Read-only evidence and owner-confirmed local identity quarantine.

Absence never proves deletion. A resolution freezes the retained mapping; it
grants no remote write, adoption or deletion authority.
"""
import hashlib
import json
import secrets

from bridge.bring import BringClient
from bridge.config import BridgeError
from bridge.tandoor import TandoorClient
from .connections import review_state
from .identity import source_item_uuid
from .reactivation import source_evidence, target_blocker
from .sources import entry_membership, selection_for, tracked_membership
from .sync import bring_snapshot, config_for, snapshot_entry, tandoor_detail

MAX_ARCHIVES = 10000
MAX_BATCH = 20


def affected(link):
    return not link.get('resolved') and bool(link.get('source_state') or link.get('review_reason') or link.get('notice'))


def local_fingerprint(document):
    state = review_state(document)
    # A worker's success/failure status is not item or configuration evidence.
    if state.get('last_error') != 'reconciliation_required':
        state.pop('last_error', None)
    return hashlib.sha256(json.dumps(state, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def choices(store, uid, binding, document, vault=None):
    draft = store.start(uid, binding)
    draft.update(step='choices', connection_id=document['connection_id'],
                 items={secrets.token_urlsafe(24): key for key, link in document['links'].items() if affected(link)},
                 archives={secrets.token_urlsafe(24): key for key, link in document['links'].items()
                           if link.get('resolved')})
    if vault is not None:
        from .ledger import pending_intents
        draft['operations']={secrets.token_urlsafe(24):op['entry_id'] for op in
            pending_intents(vault,uid,document['connection_id'])}
    store.put(uid, binding, draft)
    return draft


async def evidence(session, document, key, *, previous_ids=None, candidate=None):
    """Validate full responses, then retain facts for this one identity only.

    Callers disable confirmation if this raises. A 404 is visibility evidence,
    never a deletion claim; purchased history may be truncated on either side.
    """
    cfg = config_for(document)
    source, target = TandoorClient(session, cfg), BringClient(session, cfg)
    if await source.current_user_id() != document['user_id']:
        raise BridgeError('Review token owner changed')
    from .setup import tandoor_lists, validate_bring_lists
    lists = await tandoor_lists(session, cfg)
    if not set(selection_for(document).list_ids) <= {row['id'] for row in lists}:
        raise BridgeError('Review source access changed')
    targets = validate_bring_lists(await target.lists())
    if cfg.bring_list_uuid not in {row['uuid'] for row in targets}:
        raise BridgeError('Review destination access changed')
    rows = await source.entries()
    state = tracked_membership(rows, selection_for(document), [key],
                               user_id=document['user_id'], mode=document['mode'])[key]
    row = next((row for row in rows if str(row['id']) == key), None)
    snapshot_state = state
    detail_state = 'not_needed'
    if row is None:
        row = await tandoor_detail(session, cfg, key)
        detail_state = 'not_found' if row is None else 'found'
        if row is not None:
            identifier, _, _ = entry_membership(row)
            if identifier != key:
                raise BridgeError('Review detail identity mismatch')
            state = tracked_membership([row], selection_for(document), [key],
                                      user_id=document['user_id'], mode=document['mode'])[key]
    current_t = snapshot_entry(row) if row is not None else None
    membership = entry_membership(row)[1:] if row is not None else None
    response = await target._call(target.api.get_list, cfg.bring_list_uuid)
    if response.uuid != cfg.bring_list_uuid:
        raise BridgeError('Review destination identity mismatch')
    snapshot = bring_snapshot(response)
    current_b = snapshot.get(candidate or source_item_uuid(document, key))
    source_fields = source_evidence(row) if row is not None and state == 'selected' else None
    blocker = None
    if previous_ids is not None and current_t is not None:
        blocker = target_blocker(target, snapshot, current_t['name'], previous_ids, candidate=candidate)
    link = document['links'][key]
    conflict = bool(link.get('notice') or key in document.get('reconciliation', {}).get('items', {}) or
                    (current_t is not None and current_b is not None and
                     current_t != link['t'] and current_b != link['b']))
    reasons = ([state] if state != 'selected' else []) + (['bring_missing'] if current_b is None else [])
    if conflict:
        reasons.append('conflict')
    if not reasons:
        reasons.append('active')
    return {'source_state': state, 'snapshot_state': snapshot_state, 'detail_state': detail_state,
            't': current_t, 'b': current_b, 'source': source_fields, 'reactivation_blocker': blocker,
            'membership': {'creator': membership[0], 'sources': list(membership[1])} if membership else None,
            'reasons': reasons,
            'eligible': (document.get('source_selection_active') is True and not document.get('pause_reason') and
                         not link.get('resolved') and not document.get('reconciliation') and
                         document.get('last_error') != 'reconciliation_required' and
                         (state != 'selected' or current_b is None) and
                         sum(bool(item.get('resolved')) for item in document['links'].values()) < MAX_ARCHIVES)}

