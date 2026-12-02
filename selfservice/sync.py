"""Identity based synchronization, restricted to explicitly selected list entries."""
import asyncio
import uuid
import time
import sqlite3

import aiohttp

from bring_api.types import BringItemOperation

from .connections import DETAIL_PROBE_DELAYS, DETAIL_PROBE_WINDOW
from .reconciliation import expected as initial_expected
from .reconciliation import source_binding
from .sources import SourceSelection, entry_membership, select_entries, selection_for, tracked_membership
from .identity import source_item_uuid
from .work_budget import WorkLimit, checkpoint, current_budget
from .reactivation import (has_warning, invalidate_baselines, manual_source_eligible, observe, qualifies, source_evidence,
                           suppressed, target_blocker)
from bridge.bring import BringAuthenticationError, BringClient, BringIdentityError, BringListAccessError, check_item_count
from bridge.config import BridgeError, Config
from bridge.http import IDENTITY_ENCODING, MAX_DETAIL_BODY, MAX_LISTS, json_body, read_body
from bridge.tandoor import TandoorAccessError, TandoorClient


class _ItemQuarantined(BridgeError):
    """A durably attempted item failed; never expose the upstream exception."""


class _ReactivationChanged(BridgeError):
    """Fresh reads no longer match the proposed reactivation."""


def shopping_list_ids(value):
    if not isinstance(value, list) or len(value) > MAX_LISTS:
        raise BridgeError("Tandoor returned no valid shopping list mapping")
    result = []
    for item in value:
        identifier = item.get("id") if isinstance(item, dict) else item
        if type(identifier) is not int or identifier < 1:
            raise BridgeError("Invalid Tandoor shopping list ID; no deletion")
        result.append(identifier)
    return result


def snapshot_entry(row):
    food = row.get("food")
    unit = row.get("unit")
    if not isinstance(food, dict) or not isinstance(food.get("name"), str) or not food["name"].strip():
        raise BridgeError("Tandoor entry has no food name")
    if unit is not None and (not isinstance(unit, dict) or not isinstance(unit.get("name"), str)):
        raise BridgeError("Tandoor entry has an invalid unit")
    if type(row.get("checked")) is not bool:
        raise BridgeError("Tandoor entry has no valid status")
    amount = str(row.get("amount", "0"))
    # No inference from Bring's free-text specification back into Tandoor fields.
    spec = " ".join(x for x in ("" if amount in ("0", "0.0") else amount, unit["name"] if unit else "") if x)
    return {"name": food["name"].strip(), "spec": spec, "checked": row["checked"]}


def bring_snapshot(response):
    check_item_count(response)
    result = {}
    for status, items in (("purchase", response.items.purchase), ("recently", response.items.recently)):
        for item in items:
            identifier = item.uuid
            if (not isinstance(identifier, str) or not identifier or
                    not isinstance(item.itemId, str) or not isinstance(item.specification, str)):
                raise BridgeError("Bring returned ambiguous item IDs")
            try:
                identifier = str(uuid.UUID(identifier))
            except ValueError:
                pass  # Bring! can return opaque IDs for unrelated items.
            if identifier in result:
                raise BridgeError("Bring returned ambiguous item IDs")
            result[identifier] = {"name": item.itemId, "spec": item.specification, "status": status}
    return result


def item_uuid(profile, entry_id):
    seed = f"{profile['tandoor_url']}:{profile['list_id']}:{entry_id}"
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "tandoor-bring:" + seed))


def config_for(profile):
    return Config(tandoor_url=profile["tandoor_url"], tandoor_token=profile["tandoor_token"],
                  bring_email=profile["bring_email"], bring_password=profile["bring_password"],
                  bring_list_uuid=profile["bring_list_uuid"], bring_account_uuid=profile.get("bring_account_uuid"))


async def tandoor_detail(session, config, entry_id):
    url = f"{config.tandoor_url}/api/shopping-list-entry/{entry_id}/"
    async with session.get(url, headers={"Authorization": f"Bearer {config.tandoor_token}",
                                         "Accept": "application/json", **IDENTITY_ENCODING}, allow_redirects=False, auto_decompress=False) as response:
        if response.status == 404:
            await read_body(response, MAX_DETAIL_BODY)
            return None
        if response.status != 200:
            raise BridgeError("Tandoor detail request failed")
        detail = await json_body(response, MAX_DETAIL_BODY)
        if not isinstance(detail, dict):
            raise BridgeError("Invalid Tandoor detail response")
        return detail


async def tandoor_write(session, config, entry_id, method, payload=None):
    url = f"{config.tandoor_url}/api/shopping-list-entry/{entry_id}/"
    async with session.request(method, url, json=payload, headers={
            "Authorization": f"Bearer {config.tandoor_token}", "Accept": "application/json", **IDENTITY_ENCODING},
            allow_redirects=False, auto_decompress=False) as response:
        if response.status not in (200, 204):
            raise BridgeError(f"Tandoor write failed (HTTP {response.status})")
        await read_body(response, MAX_DETAIL_BODY)


async def reconciliation_source_access(session, config, source):
    from .setup import TandoorListAccessError, tandoor_lists
    ids = set(SourceSelection.parse(source).list_ids) if isinstance(source, dict) else {source}
    try:
        return ids <= {row['id'] for row in await tandoor_lists(session, config)}
    except TandoorListAccessError:
        return False


def clear_detail_probe(profile, key):
    probes = profile.get('detail_probe_backoff', {})
    probes.pop(key, None)
    if not probes:
        profile.pop('detail_probe_backoff', None)


def retain_detail_probes(profile, keys):
    previous = profile.get('detail_probe_backoff', {})
    probes = {key: probe for key, probe in previous.items() if key in keys}
    if probes == previous:
        return False
    if probes:
        profile['detail_probe_backoff'] = probes
    else:
        profile.pop('detail_probe_backoff', None)
    return True


def schedule_detail_probe(probes, key, *, eligible_removal=False):
    now = time.time()
    previous = probes.get(key)
    if previous is None:
        probes[key] = {'missing_since': now, 'checked_at': now, 'delay': DETAIL_PROBE_DELAYS[0]}
        return True
    checked = previous['checked_at']
    delay = previous['delay']
    # Older records carry only the most recent known 404 time.
    since = previous.get('missing_since', checked)
    if delay is not None and now >= since + DETAIL_PROBE_WINDOW:
        probes[key] = {'missing_since': since, 'checked_at': checked, 'delay': None}
        delay = None
    if eligible_removal:
        return True
    if delay is None or now < checked + delay:
        return False
    next_delay = next((step for step in DETAIL_PROBE_DELAYS if step > delay), DETAIL_PROBE_DELAYS[-1])
    probes[key] = {'missing_since': since, 'checked_at': now, 'delay': next_delay}
    return True


def row_in_scope(profile, row):
    if 'source_selection' in profile:
        _, creator, lists = entry_membership(row)
        return selection_for(profile).matches(lists) and (profile['mode'] == 'shared' or creator == profile['user_id'])
    return (profile['list_id'] in shopping_list_ids(row.get('shopping_lists')) and
            (profile['mode'] == 'shared' or row.get('created_by', {}).get('id') == profile['user_id']))


async def sync_profile(profile, session, save, *, ownership=None, resolution=None):
    """Reconcile with durable ownership, attempts and verified local completion.

    Lost responses permit read-only equivalence recovery, never blind retry.
    Existing deterministic UUIDs and unmanaged items remain unchanged.
    """
    from .ledger import LedgerError
    if ownership is None:
        raise BridgeError('Durable ownership coordinator required')
    historical_targets = ownership.preflight(profile)
    expanded = 'source_selection' in profile
    if expanded and profile.get('source_selection_active') is not True:
        raise BridgeError('Expanded source synchronization is not activated')
    resolve_uuid = lambda key: source_item_uuid(profile, key)
    reconciliation = profile.get('reconciliation', {})
    if (reconciliation and not reconciliation.get('invalidated') and
            profile.get('last_error') == 'reconciliation_required'):
        # Preserve pauses written by earlier PR 5 workers before this marker existed.
        # Save before any network await, so an API failure cannot erase this history.
        reconciliation['invalidated'] = True
        save(profile)
    budget = current_budget.get()
    progress = budget.progress if budget is not None and resolution is None else None
    # If preparatory reads exhaust a visit, start the next visit at a later
    # phase. Skipping a read never supplies synchronization evidence.
    start_phase = progress.next_phase if progress is not None else 'pending'
    if progress is not None:
        progress.next_phase = 'pending'

    cfg = config_for(profile)
    cfg.validate()
    source = TandoorClient(session, cfg)
    target = BringClient(session, cfg)

    def update_probe_backoff(probes):
        if probes == profile.get('detail_probe_backoff', {}):
            return False
        if probes:
            profile['detail_probe_backoff'] = probes.copy()
        else:
            profile.pop('detail_probe_backoff', None)
        return True

    def reset_routine_probes():
        # Connection failures can reset routine checks. Pending operations keep
        # their absence window until the item is observed again.
        pending_keys = {op['entry_id'] for op in ownership.pending()}
        probes_changed = retain_detail_probes(profile, pending_keys)
        if invalidate_baselines(profile, pending_keys) or probes_changed:
            save(profile)

    try:
        if await source.current_user_id() != profile["user_id"]:
            raise TandoorAccessError("Tandoor token no longer belongs to the connected user")
        await target.validate_list()
        if expanded and not await reconciliation_source_access(session, cfg, source_binding(profile)):
            raise TandoorAccessError('Selected Tandoor sources are no longer accessible')
    except TandoorAccessError:
        if resolution is None:
            reset_routine_probes()
        raise
    except (BringAuthenticationError, BringIdentityError, BringListAccessError):
        if resolution is None and invalidate_baselines(profile, {op['entry_id'] for op in ownership.pending()}):
            save(profile)
        raise

    async def inspect_item(key, *, removal=False, automatic_recovery=False, reactivation=None):
        # Revalidate live owner, eligibility, source access and both exact states
        # immediately before each attempt and again after delivery/recovery.
        if await source.current_user_id() != profile['user_id']:
            raise BridgeError('Operation owner changed')
        await target.validate_list()
        if not await reconciliation_source_access(session, cfg, source_binding(profile)):
            raise BridgeError('Operation source access changed')
        fresh = await source.entries()
        if expanded:
            select_entries(fresh, selection_for(profile), user_id=profile['user_id'], mode=profile['mode'])
        candidates = [r for r in fresh if str(r.get('id')) == key]
        if len(candidates) > 1:
            raise BridgeError('Ambiguous operation entry')
        if (reactivation is not None and not candidates and not automatic_recovery and
                not reactivation.get('allow_detail')):
            return None
        if automatic_recovery and not candidates:
            probes = profile.get('detail_probe_backoff', {}).copy()
            due = schedule_detail_probe(probes, key)
            if update_probe_backoff(probes):
                save(profile)
            if not due:
                return None
        row = candidates[0] if candidates else await tandoor_detail(session, cfg, key)
        if automatic_recovery and row is None:
            return None  # A missing source cannot verify a previous write.
        if removal and row is not None:
            raise BridgeError('Removal entry is visible; no deletion')
        t = None
        if row is not None:
            if row.get('id') != int(key):
                raise BridgeError('Operation entry changed')
            entry_membership(row)
            if resolution is not None and key==resolution['key']:
                _,creator,memberships=entry_membership(row)
                if {'creator':creator,'sources':list(memberships)}!=resolution['membership']:
                    raise BridgeError('Reviewed membership changed')
            parsed = snapshot_entry(row)
            if automatic_recovery and key in profile.get('detail_probe_backoff', {}):
                clear_detail_probe(profile, key)
                save(profile)
            if row_in_scope(profile, row):
                t = parsed
            elif profile['mode'] == 'own' and row['created_by']['id'] != profile['user_id']:
                raise BridgeError('Operation creator changed')
        response = await target._call(target.api.get_list, cfg.bring_list_uuid)
        if response.uuid != cfg.bring_list_uuid:
            raise BridgeError('Operation destination changed')
        snapshot = bring_snapshot(response)
        identifier = resolve_uuid(key)
        if reactivation is not None:
            if t is None or source_evidence(row) != reactivation['source']:
                return None
            identifier = reactivation['uuid']
            if target_blocker(target, snapshot, t['name'], reactivation['previous_ids'], candidate=identifier):
                return None
        b = snapshot.get(identifier)
        if await source.current_user_id() != profile['user_id']:
            raise BridgeError('Operation owner changed')
        ownership.observe_scope(profile, key, row)
        return t, b

    async def deliver(key, kind, before_t, before_b, after_t, after_b, *, reactivation=None):
        if ownership is None:
            raise BridgeError('Durable ownership coordinator required')
        if kind == 'tandoor_delete':
            raise BridgeError('Automatic Tandoor deletion prohibited')
        removal = kind == 'bring_remove'
        if removal:
            from .ledger import configuration_binding
            link = profile['links'].get(key, {})
            candidate = link.get('deletion_candidate', {})
            if (not expanded or not profile.get('auto_tandoor_delete') or
                    candidate.get('configuration') != configuration_binding(ownership.vault, profile) or
                    time.time() - candidate.get('since', time.time()) < 600 or
                    before_t is not None or before_b != link.get('b') or
                    before_b is None or before_b['status'] != 'purchase' or
                    link.get('t', {}).get('checked') is not False):
                raise BridgeError('Automatic removal evidence unavailable')
            ownership.deletion_eligible(profile, key)
        if await inspect_item(key, removal=removal, reactivation=reactivation) != (before_t, before_b):
            if reactivation is not None:
                raise _ReactivationChanged('Reactivation remote state changed')
            raise BridgeError('Operation remote state changed')
        if resolution is not None:
            await resolution['authorize']()
        # A write and the shortest possible verification consume at least
        # seven HTTP requests. Paginated or failed reads can take more.
        checkpoint(requests=7)
        if reactivation is None:
            operation = ownership.begin(profile, key, kind, before_t, before_b, after_t, after_b)
        else:
            intent_evidence = {field: reactivation[field] for field in ('uuid', 'source', 'manual')}
            operation = ownership.begin(profile, key, kind, before_t, before_b, after_t, after_b,
                                        reactivation=intent_evidence)
        try:
            ownership.delivery_fence(profile, operation)
            checkpoint()
            if kind.startswith('bring_'):
                desired = before_b if kind == 'bring_remove' else after_b
                item = {'uuid': operation['identity']['bring_uuid'], 'itemId': desired['name'],
                        'spec': '' if kind == 'bring_remove' else desired['spec']}
                action = {'bring_add': BringItemOperation.ADD, 'bring_reactivate': BringItemOperation.ADD,
                          'bring_complete': BringItemOperation.COMPLETE,
                          'bring_remove': BringItemOperation.REMOVE}[kind]
                await target._call(target.api.batch_update_list, cfg.bring_list_uuid, item, action)
            else:
                await tandoor_write(session, cfg, key, 'PATCH', {'checked': after_t['checked']})
            if await inspect_item(key, removal=removal, reactivation=reactivation) != (after_t, after_b):
                raise BridgeError('Operation result unverified')
            if reactivation is None:
                ownership.verified = operation
            else:
                ownership.complete_reactivation(profile, operation)
        except BaseException as error:
            # Persist uncertainty when possible; attempted already survives even
            # if this save itself fails or the process exits without cleanup.
            try:
                ownership.uncertain(profile, operation)
            except Exception:
                pass
            if isinstance(error, Exception) and not isinstance(error, (LedgerError, sqlite3.Error, WorkLimit)):
                raise _ItemQuarantined('operation_uncertain') from None
            raise

    if resolution is not None and resolution['action'] == 'reactivate':
        key, t, evidence = resolution['key'], resolution['t'], resolution['source']
        link = profile['links'].get(key, {})
        if not link.get('resolved') or not manual_source_eligible(link, evidence):
            raise BridgeError('Archive reactivation unavailable')
        previous_ids = ownership.reactivation_targets(profile, key)
        await deliver(key, 'bring_reactivate', t, None, t, initial_expected(t),
                      reactivation={'uuid': str(uuid.uuid4()), 'source': evidence, 'manual': True,
                                    'previous_ids': previous_ids})
        profile['last_error'] = 'sync_warning' if any(has_warning(link) for link in profile['links'].values()) else ''
        save(profile)
        return

    if resolution is not None:
        # One explicitly reviewed item, through the same exact-state reads,
        # durable attempt, single delivery and verification as normal sync.
        from .recovery import guard, plans, verifiable
        key=resolution['key']
        with ownership.vault._transaction():
            op,_=guard(ownership.vault,profile,key,pending=resolution['action']=='verify')
        reactivation = None
        if op and op['kind'] == 'bring_reactivate' and resolution['action'] == 'verify':
            reactivation = {'uuid': op['identity']['bring_uuid'], 'source': op['reactivation']['source'],
                            'previous_ids': ownership.reactivation_targets(profile, key, operation=op),
                            'allow_detail': True}
        observed = await inspect_item(key, reactivation=reactivation)
        if observed != (resolution['t'], resolution['b']):
            raise BridgeError('Reviewed remote values changed')
        t, b = observed
        await resolution['authorize']()
        if resolution['action']=='verify':
            if op!=resolution['operation'] or not verifiable(ownership.vault, profile, op, {'source_state': 'selected', 't': t, 'b': b,
                    'source': None if reactivation is None else reactivation['source']}):
                raise BridgeError('Operation cannot be verified')
            clear_detail_probe(profile, key)
            ownership.recover_verified(profile,op)
        else:
            choices=plans(profile,key,{'source_state':'selected','t':t,'b':b})
            desired=choices.get(resolution['choice'])
            if desired is None or desired!=resolution['plan']:
                raise BridgeError('Reviewed resolution unavailable')
            clear_detail_probe(profile, key)
            ownership.reviewed=True
            if desired['kind']=='adopt':
                ownership.adoption=(key,t,b)
            else:
                await deliver(key,desired['kind'],t,b,desired['t'],desired['b'])
            link=profile['links'][key]
            link.update(t=desired['t'],b=desired['b'],missing=0)
            for field in ('missing_since','notice','review_reason','source_state','deletion_candidate'):link.pop(field,None)
            if (desired['b']['name'],desired['b']['spec'])!=(desired['t']['name'],desired['t']['spec']):
                link['notice']='Bring text changes cannot safely be applied to Tandoor'
            save(profile)
        profile['last_error']=('operation_uncertain' if ownership.pending() else 'sync_warning' if
            any(has_warning(link) for link in profile['links'].values()) else '')
        save(profile)
        return

    operations = {op['entry_id']: op for op in ownership.pending()}
    quarantined = set(operations)
    if start_phase == 'pending':
        from .ledger import recovery_configuration_matches
        keys = progress.items('pending', operations) if progress is not None else operations
        for key in keys:
            if progress is not None:
                progress.next_phase = 'details'
            checkpoint()
            operation = operations[key]
            equivalent = False
            if (operation['kind'] not in ('bring_remove', 'tandoor_delete') and
                    recovery_configuration_matches(ownership.vault, profile, operation)):
                try:
                    reactivation = None
                    if operation['kind'] == 'bring_reactivate':
                        previous_ids = ownership.reactivation_targets(profile, operation['entry_id'], operation=operation)
                        reactivation = {'uuid': operation['identity']['bring_uuid'], 'previous_ids': previous_ids,
                                        'source': operation['reactivation']['source']}
                    equivalent = await inspect_item(operation['entry_id'], automatic_recovery=True,
                                                    reactivation=reactivation) == (operation['after_t'], operation['after_b'])
                except (BridgeError, aiohttp.ClientError, TimeoutError):
                    # Incomplete item visibility is not failure/success evidence.
                    # Other items still require their own fresh checks below.
                    pass
                except LedgerError as error:
                    if operation['kind'] != 'bring_reactivate' or str(error) not in (
                            'reactivation_blocked', 'ownership_conflict', 'ownership_legacy_hold'):
                        raise
            if equivalent:
                clear_detail_probe(profile, operation['entry_id'])
                ownership.recover_verified(profile, operation)
                quarantined.discard(key)
            else:
                ownership.uncertain(profile, operation)
    if quarantined and profile.get('last_error') != 'operation_uncertain':
        profile['last_error'] = 'operation_uncertain'
        save(profile)

    reconciliation = profile.get('reconciliation', {})
    try:
        rows = await source.entries()
    except TandoorAccessError:
        reset_routine_probes()
        raise
    selected = {}
    for row in ([] if expanded else rows):
        lists = shopping_list_ids(row.get("shopping_lists"))
        if profile["list_id"] not in lists:
            continue
        owner = row.get("created_by")
        if not isinstance(owner, dict) or type(owner.get("id")) is not int:
            raise BridgeError("Tandoor returned no valid creator ID")
        if profile["mode"] == "own" and owner["id"] != profile["user_id"]:
            continue
        selected[str(row["id"])] = snapshot_entry(row)
    if expanded:
        selected = select_entries(rows, selection_for(profile), user_id=profile['user_id'], mode=profile['mode'])
        selected = {k: v for k, v in selected.items() if k not in profile.get('replacement', {}).get('excluded_entry_ids', [])}
    links = profile.setdefault("links", {})
    observed = {str(row['id']): row for row in rows}
    # A complete collection observation ends the absence, including scope exits.
    probes = {key: probe for key, probe in profile.get('detail_probe_backoff', {}).items()
              if (key in links or key in quarantined) and key not in observed}
    if update_probe_backoff(probes):
        save(profile)
    response = await target._call(target.api.get_list, cfg.bring_list_uuid)
    if response.uuid != cfg.bring_list_uuid:
        raise BridgeError("Bring returned a different list")
    current_bring = bring_snapshot(response)
    pending = reconciliation.get('items', {})
    def pause():
        if pending:
            # Terminal for every unattempted decision, even if reviewed values return.
            reconciliation['invalidated'] = True
        profile['last_error'] = 'operation_uncertain' if quarantined else 'reconciliation_required'
        save(profile)
    if reconciliation.get('invalidated'):
        # Consumption and invalidation are different states: only a durably consumed
        # attempt may recover through observed equality, never through another write.
        for key, decision in list(pending.items()):
            if key in quarantined:
                continue
            t, b = selected.get(key), current_bring.get(resolve_uuid(key))
            if decision['attempted'] and t == decision['t'] and b == initial_expected(t):
                links[key] = {'t': t, 'b': b, 'missing': 0}
                pending.pop(key)
        if set(pending) - quarantined:
            pause()
            return
        if not pending:
            profile.pop('reconciliation')
            save(profile)
    # Resolve no initial baseline until every observed disagreement is approved.
    for key, decision in pending.items():
        if key in quarantined:
            continue
        t, b = selected.get(key), current_bring.get(resolve_uuid(key))
        if t != decision['t'] or (
                (decision['attempted'] and b != initial_expected(t)) or
                (not decision['attempted'] and
                 (b != decision['b'] or time.time() > reconciliation['deadline']))):
            pause()
            return
    for key, t in selected.items():
        if key in quarantined:
            continue
        b = current_bring.get(resolve_uuid(key))
        if key not in links and b is not None and b != initial_expected(t) and key not in pending:
            pause()
            return
    def removal_conditions(key):
        link = links[key]
        counterpart = current_bring.get(resolve_uuid(key))
        return (expanded and profile.get('auto_tandoor_delete') and not suppressed(link) and
                not link.get('notice') and not link.get('review_reason') and not profile.get('warnings') and
                not profile.get('reconciliation') and link['t']['checked'] is False and
                link['b'] == initial_expected(link['t']) and counterpart == link['b'] and
                counterpart['status'] == 'purchase' and not ownership.pending())

    warnings = 0
    # Tandoor can omit old completed entries from the collection. A detail
    # lookup may still find them. Bound routine checks when the collection omits an entry.
    observations = (tracked_membership(rows, selection_for(profile), links, user_id=profile['user_id'], mode=profile['mode'])
                    if expanded else {})
    scope_changed = False
    source_rows = observed.copy()
    freshly_missing = set()
    details_deferred = False
    detail_keys = progress.items('details', links) if progress is not None else links
    for entry_id in detail_keys:
        if entry_id in quarantined:
            continue
        if entry_id not in selected:
            if expanded and observations[entry_id] != 'unobserved':
                continue  # The complete snapshot already establishes a non-destructive scope exit.
            try:
                checkpoint(requests=0)
                detail = observed.get(entry_id)
                if detail is None:
                    if start_phase == 'sync':
                        details_deferred = True
                        continue
                    # Reserve the bypass for currently eligible removals, including
                    # checks during the waiting period that can invalidate a candidate.
                    eligible_removal = removal_conditions(entry_id)
                    if eligible_removal:
                        ownership.deletion_eligible(profile, entry_id)
                    checkpoint()
                    if not schedule_detail_probe(probes, entry_id, eligible_removal=eligible_removal):
                        continue
                    if progress is not None:
                        progress.next_phase = 'sync'
                    detail = await tandoor_detail(session, cfg, entry_id)
                if detail is None:
                    if expanded:
                        freshly_missing.add(entry_id)
                    continue
                if not isinstance(detail, dict) or detail.get("id") != int(entry_id):
                    raise BridgeError("Invalid Tandoor detail identity; no deletion")
                detail_lists = shopping_list_ids(detail.get("shopping_lists"))
                owner = detail.get("created_by")
                if expanded:
                    # Validate the complete detail before changing any observation.
                    entry_membership(detail)
                    if row_in_scope(profile, detail):
                        selected[entry_id] = snapshot_entry(detail)
                        observations[entry_id] = 'selected'
                    else:
                        observations[entry_id] = ('owner_out_of_scope' if profile['mode'] == 'own' and
                                                 owner['id'] != profile['user_id'] else 'outside_sources')
                else:
                    if profile["mode"] == "own" and (not isinstance(owner, dict) or owner.get("id") != profile["user_id"]):
                        raise BridgeError("Tracked entry ownership changed; review manually")
                    if profile["list_id"] in detail_lists:
                        selected[entry_id] = snapshot_entry(detail)
                source_rows[entry_id] = detail
                probes.pop(entry_id, None)
            except (BridgeError, aiohttp.ClientError, TimeoutError, ValueError, LedgerError, WorkLimit, asyncio.CancelledError):
                # Errors keep the original absence deadline and the new delay.
                if update_probe_backoff(probes):
                    save(profile)
                raise
    if update_probe_backoff(probes):
        save(profile)
    if expanded:
        for key, state in observations.items():
            if key in quarantined:
                continue
            if links[key].get('resolved'):
                visible = state == 'selected' or resolve_uuid(key) in current_bring
                if links[key].get('resolved_visible', False) != visible:
                    links[key]['resolved_visible'] = visible
                    scope_changed = True
                continue
            if (state != 'unobserved' or not profile.get('auto_tandoor_delete')) and links[key].pop('deletion_candidate', None) is not None:
                scope_changed = True
            previous = links[key].get('source_state')
            if state == 'selected':
                if previous is not None:
                    links[key].pop('source_state')
                    scope_changed = True
            elif previous != state:
                links[key]['source_state'] = state
                scope_changed = True
        if scope_changed:
            save(profile)
    from .ledger import configuration_binding
    config_binding = configuration_binding(ownership.vault, profile)

    async def handle_suppression(key, link, t, counterpart):
        row = source_rows.get(key)
        evidence = source_evidence(row) if row is not None and t is not None else None
        scope_exit = row is not None and t is None
        previous = link.get('suppression')
        previous_ids = historical_targets.get(key)
        target_present = counterpart is not None or bool(previous_ids and previous_ids.intersection(current_bring))
        if previous is None and link.get('resolved') and (evidence is None or target_present):
            return  # An archive can predate a positive source or missing target observation.
        state = observe(previous, config_binding, evidence, target_present=target_present, scope_exit=scope_exit)
        if not link.get('resolved'):
            link['review_reason'] = 'bring_missing'
        changed = link.get('suppression') != state
        changed |= link.pop('deletion_candidate', None) is not None
        if changed:
            link['suppression'] = state
            save(profile)
        if (target_present or t is None or not qualifies(state, evidence) or link.get('notice') or
                profile.get('warnings') or profile.get('reconciliation') or
                profile.get('last_error') == 'reconciliation_required' or ownership.pending()):
            return

        candidate = str(uuid.uuid4())
        blocker = None
        try:
            previous_ids = ownership.reactivation_targets(profile, key)
            blocker = target_blocker(target, current_bring, t['name'], previous_ids)
            if candidate in current_bring:
                blocker = 'target_present'
            if blocker is None:
                desired = initial_expected(t)
                await deliver(key, 'bring_reactivate', t, None, t, desired,
                              reactivation={'uuid': candidate, 'source': evidence, 'manual': False,
                                            'previous_ids': previous_ids})
                current_bring[candidate] = desired
        except _ReactivationChanged:
            return  # A fresh pre-write read disagreed. Continue with other entries.
        except LedgerError as error:
            if any(op['entry_id'] == key for op in ownership.pending()):
                raise _ItemQuarantined('operation_uncertain') from None
            blocker = {
                'reactivation_capacity': 'capacity',
                'reactivation_uuid_conflict': 'target_present',
                'ownership_legacy_hold': 'ownership_conflict',
                'ownership_conflict': 'ownership_conflict',
            }.get(str(error))
            if blocker is None:
                raise
        if blocker is not None and state['blocked'] != blocker:
            link['suppression'] = {**state, 'blocked': blocker,
                                   'reseed': state['reseed'] or blocker == 'target_present'}
            save(profile)

    item_keys = set(selected) | set(links)
    normal_keys = progress.items('sync', item_keys) if progress is not None else sorted(item_keys, key=int)
    for entry_id in normal_keys:
        checkpoint()
        if entry_id in quarantined:
            continue
        try:
            new_t = selected.get(entry_id)
            link = links.get(entry_id)
            identifier = resolve_uuid(entry_id)
            new_b = current_bring.get(identifier)
            if link is not None and (suppressed(link) or new_b is None):
                await handle_suppression(entry_id, link, new_t, new_b)
                continue
            if expanded and new_t is None:
                # Explicitly opted-in best effort: persistent access filtering can
                # still look deleted. Every observable problem cancels eligibility.
                if entry_id not in freshly_missing or link is None or not removal_conditions(entry_id):
                    if link and link.pop('deletion_candidate', None) is not None:
                        save(profile)
                    continue
                from .ledger import configuration_binding
                ownership.deletion_eligible(profile, entry_id)
                binding = configuration_binding(ownership.vault, profile)
                candidate = link.get('deletion_candidate')
                now = time.time()
                if candidate is None or candidate['configuration'] != binding or now < candidate['since']:
                    link['deletion_candidate'] = {'since': now, 'configuration': binding}
                    save(profile)
                    continue  # A second worker observation is always required.
                if now - candidate['since'] < 600:
                    continue
                await deliver(entry_id, 'bring_remove', None, new_b, None, None)
                del links[entry_id]  # Journal/assignment retain the original identity/history.
                clear_detail_probe(profile, entry_id)
                save(profile)
                continue
            if link is None:
                if new_t is None:
                    continue
                desired = initial_expected(new_t)
                decision = pending.get(entry_id)
                if new_b is not None and new_b != desired:
                    if decision is None or decision['attempted'] or time.time() > profile['reconciliation']['deadline']:
                        pause()
                        return
                    # Persist consumption before any potentially uncertain write; never retry
                    # an unequal result automatically after a restart or lost response.
                    decision['attempted'] = True
                    save(profile)
                    if await source.current_user_id() != profile['user_id']:
                        raise BridgeError('Reconciliation owner changed')
                    await target.validate_list()
                    if not await reconciliation_source_access(session, cfg, source_binding(profile)):
                        pause()
                        return
                    fresh_rows = await source.entries()
                    row = next((r for r in fresh_rows if str(r['id']) == entry_id), None)
                    response = await target._call(target.api.get_list, cfg.bring_list_uuid)
                    if (response.uuid != cfg.bring_list_uuid or row is None or
                            not row_in_scope(profile, row) or
                            snapshot_entry(row) != decision['t'] or bring_snapshot(response).get(identifier) != decision['b'] or
                            time.time() > profile['reconciliation']['deadline']):
                        pause()
                        return
                    operation = BringItemOperation.COMPLETE if new_t['checked'] else BringItemOperation.ADD
                    try:
                        await deliver(entry_id, 'bring_complete' if new_t['checked'] else 'bring_add',
                                      new_t, new_b, new_t, desired)
                    except _ItemQuarantined:
                        raise
                    except BridgeError:
                        reconciliation['invalidated'] = True
                        profile['last_error'] = 'operation_uncertain' if ownership.pending() else 'reconciliation_required'
                        save(profile)
                        return
                    response = await target._call(target.api.get_list, cfg.bring_list_uuid)
                    verified_rows = await source.entries()
                    verified = next((r for r in verified_rows if str(r['id']) == entry_id), None)
                    if (response.uuid != cfg.bring_list_uuid or bring_snapshot(response).get(identifier) != desired or
                            verified is None or snapshot_entry(verified) != decision['t'] or
                            not row_in_scope(profile, verified)):
                        pause()
                        return
                    new_b = desired
                if new_b is None:
                    if decision is not None:
                        pause()
                        return
                    if new_t['checked']:
                        continue  # Missing purchased history is not proof of deletion.
                    item = {'uuid': identifier, 'itemId': new_t['name'], 'spec': new_t['spec']}
                    await deliver(entry_id, 'bring_add', new_t, None, new_t, desired)
                    new_b = desired
                if ownership is not None and ownership.verified is None:
                    if await inspect_item(entry_id) != (new_t, new_b):
                        raise BridgeError('Adoption state changed')
                    ownership.adoption = (entry_id, new_t, new_b)
                links[entry_id] = {'t': new_t, 'b': new_b, 'missing': 0}
                pending.pop(entry_id, None)
                if 'reconciliation' in profile and not pending:
                    profile.pop('reconciliation')
                save(profile)
                continue
            old_t, old_b = link["t"], link["b"]
            if new_t is None:
                continue  # Retain legacy mappings/history; opt-in requires in-place source editing.
            link["missing"] = 0
            link.pop("missing_since", None)
            t_changed = new_t != old_t
            b_changed = new_b != old_b
            expected = {"name": new_t["name"], "spec": new_t["spec"],
                        "status": "recently" if new_t["checked"] else "purchase"}
            # Recover after a write that succeeded but whose HTTP response was lost.
            if t_changed and new_b == expected:
                link.update(t=new_t, b=new_b, notice="")
                save(profile)
                continue
            if t_changed and b_changed:
                link["notice"] = "Simultaneous changes: review manually"
                warnings += 1
                save(profile)
                continue
            if t_changed:
                operation = BringItemOperation.COMPLETE if new_t["checked"] else BringItemOperation.ADD
                item = {"uuid": identifier, "itemId": new_t["name"], "spec": new_t["spec"]}
                await deliver(entry_id, 'bring_complete' if new_t['checked'] else 'bring_add',
                              new_t, new_b, new_t, expected)
                link.update(t=new_t, b=expected, notice="")
                save(profile)
            elif b_changed:
                status = new_b["status"] == "recently"
                if status != new_t["checked"]:
                    await deliver(entry_id, 'tandoor_patch', new_t, new_b, {**new_t, 'checked': status}, new_b)
                    new_t["checked"] = status
                if (new_b["name"], new_b["spec"]) != (old_b["name"], old_b["spec"]):
                    warnings += 1  # Free text cannot safely rewrite Food/Unit/Amount.
                    link["notice"] = "Bring text changes cannot safely be applied to Tandoor"
                link.update(t=new_t, b=new_b)
                save(profile)
        except _ItemQuarantined:
            ownership.restore_quarantined(profile, entry_id)
            quarantined.add(entry_id)
            links = profile['links']
            reconciliation = profile.get('reconciliation', {})
            pending = reconciliation.get('items', {})
            profile['last_error'] = 'operation_uncertain'
            save(profile)
    profile['last_error'] = 'sync_warning' if warnings or any(has_warning(link) for link in links.values()) else ''
    if ownership.pending():
        profile['last_error'] = 'operation_uncertain'
    elif not details_deferred:
        profile['last_success'] = time.time()
        profile.pop('source_sync_pending', None)
    save(profile)
    if progress is not None:
        progress.next_phase = 'pending'
        if start_phase == 'pending':
            progress.cursors.clear()
        else:
            progress.cursors.pop('sync', None)
