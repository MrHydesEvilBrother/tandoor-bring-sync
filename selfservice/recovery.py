"""Owner-confirmed reviews using existing mapping evidence and journal fences."""
from copy import deepcopy
import json
import time

from .coordination import SynchronizationCoordinator
from .ledger import (LedgerError, _sync_guard, _intent, _assert_assignment,
                     item_identity, recovery_configuration_matches, pending_intents, reactivation_guard)
from .mapping_review import evidence
from .reconciliation import expected

MAX_APPROVAL_HISTORY = 20
MAX_APPROVAL_BYTES = 262144


def scope_row(key, fresh):
    membership=fresh['membership']
    return {'id':int(key),'created_by':{'id':membership['creator']},
            'shopping_lists':[{'id':value} for value in membership['sources']]}


def guard(vault, document, key, *, pending=False):
    vault._require_transaction()
    SynchronizationCoordinator(vault, document['user_id'], document['connection_id'])._current(document)
    if document.get('source_selection_active') is not True:
        raise LedgerError('recovery_blocked')
    op = _intent(vault, document, key)
    if pending and op is not None and op['kind'] == 'bring_reactivate' and op['state'] != 'completed':
        _, _, own, _ = reactivation_guard(vault, document, key, operation=op, recovering=True)
        return op, own
    if document['links'].get(key, {}).get('resolved'):
        raise LedgerError('recovery_blocked')
    _sync_guard(vault, document, key)
    _, own = _assert_assignment(vault, document, item_identity(document, key))
    if own is None or not pending and op is not None and op['state'] != 'completed':
        raise LedgerError('recovery_blocked')
    return op, own


async def read_item(session, document, key, baseline, *, previous_ids=None, candidate=None):
    # Reuse the complete read/access/detail contract, including identities not
    # yet mapped after an interrupted initial write. This copy is never saved.
    shadow = deepcopy(document)
    shadow['links'].setdefault(key, {'t':baseline.get('t') or {'name':'','spec':'','checked':False},
        'b':baseline.get('b') or {'name':'','spec':'','status':'purchase'}})
    return await evidence(session, shadow, key, previous_ids=previous_ids, candidate=candidate)


def plans(document, key, fresh):
    if (document['links'].get(key, {}).get('suppression') or document.get('reconciliation') or
            document.get('last_error') == 'reconciliation_required' or fresh['source_state'] != 'selected' or fresh['t'] is None or fresh['b'] is None or
            document['links'].get(key, {}).get('notice') not in (
                'Simultaneous changes: review manually',
                'Bring text changes cannot safely be applied to Tandoor')):
        return {}
    t,b=fresh['t'],fresh['b']
    result={'tandoor':{'t':t,'b':expected(t),'kind':'adopt' if b==expected(t) else
        'bring_complete' if t['checked'] else 'bring_add'}}
    if t['checked'] != (b['status']=='recently'):
        result['bring']={'t':{**t,'checked':b['status']=='recently'},'b':b,'kind':'tandoor_patch'}
    return result


def verifiable(vault, document, op, fresh):
    return (op is not None and op['state'] != 'completed' and
        op['kind'] not in ('bring_remove','tandoor_delete') and
        recovery_configuration_matches(vault, document, op) and
        fresh['source_state']=='selected' and op['after_t'] is not None and op['after_b'] is not None and
        (fresh['t'],fresh['b']) == (op['after_t'],op['after_b']) and
        (op['kind'] != 'bring_reactivate' or
         fresh.get('reactivation_blocker') is None and fresh.get('source') == op['reactivation']['source']))


def renewable(vault, document):
    """Every old decision must be unused, including retained journal evidence."""
    vault._require_transaction()
    old=document.get('reconciliation')
    if (not old or not (old.get('invalidated') or document.get('last_error')=='reconciliation_required' or
                       time.time()>old['deadline']) or
            pending_intents(vault,document['user_id'],document['connection_id'])):
        raise LedgerError('recovery_blocked')
    for key,decision in old['items'].items():
        op,own=guard(vault,document,key)
        if decision['attempted'] or op is not None:
            raise LedgerError('recovery_blocked')
        history=own['retained'].get('approval_history',[])
        archived={**deepcopy(old),'items':{key:deepcopy(decision)}}
        if len(history)>=MAX_APPROVAL_HISTORY or len(json.dumps(history+[archived],ensure_ascii=False).encode())>MAX_APPROVAL_BYTES:
            raise LedgerError('recovery_capacity')
    return old


def validate_approval_history(holder):
    from .connections import origin_key, destination_key
    from .reconciliation import validate_pending
    rows=holder['retained'].get('approval_history',[])
    if (type(rows) is not list or len(rows)>MAX_APPROVAL_HISTORY or
            len(json.dumps(rows,ensure_ascii=False).encode())>MAX_APPROVAL_BYTES):
        raise ValueError('Invalid retained approval history')
    for old in rows:
        if (holder['identity']['kind']!='item' or type(old) is not dict or
                set(old.get('items',{}))!={holder['identity']['entry_id']} or
                any(d['attempted'] for d in old['items'].values()) or
                tuple(holder['identity']['origin'])!=origin_key(old['origin'])):
            raise ValueError('Invalid retained approval history')
        destination_key(old['destination'])
        if old['mode'] not in ('own','shared'):raise ValueError('Invalid retained approval history')
        basis={'user_id':holder['owner'],'connection_id':holder['connection_id'],'tandoor_url':old['origin'],
            'bring_list_uuid':old['destination'],'mode':old['mode'],'links':{},'reconciliation':old}
        basis.update(source_selection=old['source']) if isinstance(old['source'],dict) else basis.update(list_id=old['source'])
        validate_pending(basis,2)
