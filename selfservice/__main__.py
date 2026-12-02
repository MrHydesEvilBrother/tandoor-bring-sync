"""One same-origin web UI and one background worker for all Tandoor users."""
import argparse
import asyncio
import hashlib
import hmac
import json
import os
import time
from pathlib import Path
import re
import secrets

import aiohttp
from aiohttp import web

from bridge.bring import BringClient, BringAuthenticationError, BringUnavailableError
from bridge.config import BridgeError
from bridge.http import IDENTITY_ENCODING, MAX_IDENTITY_BODY, UpstreamBodyError, json_body
from bridge.tandoor import TandoorClient
from .sync import config_for
from .vault import Vault
from .activation import activation_budget, check_deadline, read_activation
from .instance import InstanceBinding, InstanceBindingError
from .connections import ConnectionConflict, activation_state, review_state
from .ledger import LedgerError, retirement_review
from .lifecycle import configuration_lock, single_connection, owner_connections, owner_connection, owner_read_lock
from .sources import selection_for
from .worker import WORKER_INTERVAL, WorkerState, run_cycle
from .work_budget import charge_request
from .origin import browser_https_origin
from .reconciliation import approval
from .i18n import LANGUAGE_COOKIE, select_language
from .setup import (SetupStore, FlowError, configuration, tandoor_lists, validate_bring_lists, discover,
                    build_preview, parse_source_form, setup_document, editing_connection, reused_credentials, parse_auto_delete,
                    check_credential_refs)
from .pages import page
from . import mapping_review
from .diagnostics import configure_logging, operator_event

BASE = os.getenv("TANDOOR_URL", "https://tandoor.example.invalid").rstrip("/")
PUBLIC = os.getenv("PUBLIC_PATH", "/bring-sync").rstrip("/")
COOKIE_NAME = os.getenv("TANDOOR_SESSION_COOKIE", "sessionid")
DATA = Path(os.getenv("BRIDGE_DATA", "/data"))


def validate_runtime():
    browser_https_origin(BASE)
    if not re.fullmatch(r"/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*", PUBLIC):
        raise RuntimeError("PUBLIC_PATH must be a nonempty absolute route prefix")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", COOKIE_NAME):
        raise RuntimeError("Invalid TANDOOR_SESSION_COOKIE name")


def csrf_token(vault, sessionid):
    return hmac.new(vault.key_bytes, sessionid.encode(), hashlib.sha256).hexdigest()


async def api_json(session, url, *, cookie=None):
    headers = {"Accept": "application/json", **IDENTITY_ENCODING}
    if cookie:
        headers["Cookie"] = f"{COOKIE_NAME}={cookie}"
    async with session.get(url, headers=headers, allow_redirects=False, auto_decompress=False) as response:
        if response.status != 200 or "json" not in response.headers.get("Content-Type", ""):
            raise web.HTTPUnauthorized(text="login_required")
        try:
            return await json_body(response, MAX_IDENTITY_BODY)
        except UpstreamBodyError:
            raise web.HTTPUnauthorized(text="identity_invalid") from None


async def identity(request):
    require_instance(request.app)
    cookie = request.cookies.get(COOKIE_NAME, "")
    if not cookie or len(cookie) > 512 or any(x in cookie for x in "\r\n;="):
        raise web.HTTPUnauthorized(text="login_required")
    data = await api_json(request.app["http"], BASE + "/api/user-preference/", cookie=cookie)
    rows = data.get("results") if isinstance(data, dict) else data
    if (not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict) or
            not isinstance(rows[0].get("user"), dict) or type(rows[0]["user"].get("id")) is not int):
        raise web.HTTPUnauthorized(text="identity_invalid")
    require_instance(request.app)
    request['owner_id'] = rows[0]['user']['id']
    return rows[0]["user"]["id"], cookie


def selected_connection(request, uid, draft=None):
    cid = request.match_info.get('cid') or (draft or {}).get('editing')
    if not cid:
        return single_connection(request.app['vault'], uid)
    try:
        record = owner_connection(request.app['vault'], uid, cid)
    except ValueError:
        raise web.HTTPNotFound() from None
    if record is None:
        raise web.HTTPNotFound()
    return record


def return_location(request, draft=None):
    cid = request.match_info.get('cid') or (draft or {}).get('management_cid')
    return PUBLIC + '/connections/' + cid if cid else PUBLIC + '/'


async def managed_page(request, uid, cookie, profile, csrf):
    if profile.get('superseded_by'):
        return page(request, BASE, PUBLIC, csrf, profile=profile)
    disconnect_draft = request.app['disconnect'].get(uid, csrf)
    if (disconnect_draft and disconnect_draft.get('step') != 'legacy' and
            disconnect_draft['connection_id'] == profile['connection_id']):
        return page(request, BASE, PUBLIC, csrf, profile=profile, disconnect_draft=disconnect_draft)
    draft = request.app['setup'].get(uid, csrf)
    if draft and draft.get('renewing') == profile['connection_id']:
        return page(request, BASE, PUBLIC, csrf, profile=profile, draft=draft)
    if draft and (draft.get('editing') or draft.get('replacing')) == profile['connection_id']:
        return page(request, BASE, PUBLIC, csrf, draft=draft)
    if 'source_selection' in profile:
        store = request.app['mapping_review']
        review = store.get(uid, csrf)
        if review and review.get('step') in ('review', 'bulk-review', 'resolution', 'resolution-preview',
                'renew-review', 'verify-review', 'reactivate-review') and review['connection_id'] == profile['connection_id']:
            return page(request, BASE, PUBLIC, csrf, profile=profile, mapping_draft=review)
        review = mapping_review.choices(store, uid, csrf, profile, request.app['vault'])
    else:
        review = None
    legacy = legacy_disconnect_review(request.app, uid, csrf, profile) if 'source_selection' not in profile else None
    return page(request, BASE, PUBLIC, csrf, profile=profile, mapping_draft=review, legacy_disconnect=legacy)


async def dashboard(request):
    uid, cookie = await identity(request)
    csrf = csrf_token(request.app['vault'], cookie)
    async with owner_read_lock(request.app, uid):
        await recheck_read_session(request, uid, cookie)
        records = owner_connections(request.app['vault'], uid)
        draft = request.app['setup'].get(uid, csrf)
        if draft and request.path != '/connections':
            if renewing := draft.get('renewing'):
                record = next((row for row in records if row['connection_id'] == renewing), None)
                if record:
                    return await managed_page(request, uid, cookie, record, csrf)
            else:
                return page(request, BASE, PUBLIC, csrf, draft=draft)
        if len(records) > 1 or request.path == '/connections':
            return page(request, BASE, PUBLIC, csrf, connections=records)
        if records:
            return await managed_page(request, uid, cookie, records[0], csrf)
        return page(request, BASE, PUBLIC, csrf)


def legacy_disconnect_review(app, uid, binding, profile):
    """Bind the existing one-checkbox form to its displayed logical connection."""
    store = app['disconnect']
    draft = store.get(uid, binding)
    fingerprint = disconnect_fingerprint(profile)
    retirement, quarantine_count = retirement_review(app['vault'], uid, profile['connection_id'])
    if (draft is None or draft.get('step') != 'legacy' or draft['connection_id'] != profile['connection_id'] or
            draft.get('fingerprint') != fingerprint or draft.get('retirement') != retirement):
        draft = store.start(uid, binding)
        draft.update(step='legacy', connection_id=profile['connection_id'], fingerprint=fingerprint,
                     retirement=retirement, quarantine_count=quarantine_count)
        store.put(uid, binding, draft)
    return draft


async def connection_detail(request):
    uid, cookie = await identity(request)
    csrf = csrf_token(request.app['vault'], cookie)
    async with owner_read_lock(request.app, uid):
        await recheck_read_session(request, uid, cookie)
        try:
            record = owner_connection(request.app['vault'], uid, request.match_info['cid'])
        except ValueError:
            raise web.HTTPNotFound() from None
        if record is None:
            raise web.HTTPNotFound()
        return await managed_page(request, uid, cookie, record, csrf)


async def recheck_read_session(request, uid, cookie):
    live_uid, live_cookie = await identity(request)
    if live_uid != uid or not hmac.compare_digest(live_cookie, cookie):
        raise web.HTTPUnauthorized(text='identity_invalid')


async def mapping_action(request):
    uid, cookie, form = await check_post(request)
    binding = csrf_token(request.app['vault'], cookie)
    store, vault = request.app['mapping_review'], request.app['vault']
    action = request.match_info['action']
    target = selected_connection(request, uid)
    async with configuration_lock(request.app, uid, target['connection_id'] if target else None):
        draft = store.require(uid, binding, form.get('revision', ''))
        if target is None or draft['connection_id'] != target['connection_id']:
            raise FlowError('mapping_changed', 409)
        if action == 'cancel':
            store.discard(uid)
            raise web.HTTPSeeOther(location=return_location(request))
        current = selected_connection(request, uid)
        if (current is None or 'source_selection' not in current or current['tandoor_url'] != BASE or
                current['connection_id'] != draft['connection_id']):
            store.discard(uid)
            raise FlowError('mapping_changed', 409)
        if action in ('resolve', 'choose', 'apply', 'renew', 'renew-confirm', 'verify', 'verify-confirm',
                      'reactivate', 'reactivate-confirm'):
            return await recovery_action(request,uid,cookie,form,draft,current,binding)
        if action in ('bulk-start', 'bulk-confirm'):
            return await bulk_mapping_action(request, uid, cookie, form, draft, current, binding)
        if action == 'start':
            key = draft.get('items', {}).get(str(form.get('item', '')))
            if draft.get('step') != 'choices' or key not in current['links'] or not mapping_review.affected(current['links'][key]):
                raise FlowError('mapping_changed', 409)
        else:
            if draft.get('step') != 'review' or form.get('confirm') != 'yes' or form.get('uncertainty') != 'yes':
                raise FlowError('mapping_confirmation_required', 400)
            key = draft['key']
        # Invalidate the old form even on upstream failure or cancellation of I/O.
        store.discard(uid)
        try:
            fresh = await mapping_review.evidence(request.app['http'], current, key)
        except (BridgeError, FlowError, aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError, AttributeError):
            raise FlowError('mapping_unavailable', 503) from None
        live_uid, live_cookie = await identity(request)
        if live_uid != uid or not hmac.compare_digest(live_cookie, cookie):
            raise web.HTTPUnauthorized(text='identity_invalid')
        if time.monotonic() >= draft['deadline']:
            raise FlowError('mapping_changed', 409)
        latest = selected_connection(request, uid)
        if latest is None or mapping_review.local_fingerprint(latest) != mapping_review.local_fingerprint(current):
            raise FlowError('mapping_changed', 409)
        fingerprint = mapping_review.local_fingerprint(latest)
        if action == 'start':
            draft = {**draft, 'step': 'review', 'key': key, 'revision': secrets.token_urlsafe(24),
                     'fingerprint': fingerprint, 'evidence': fresh,
                     'last_t': current['links'][key]['t'], 'last_b': current['links'][key]['b']}
            draft.pop('items', None)
            store.put(uid, binding, draft)
        else:
            if (fingerprint != draft['fingerprint'] or fresh != draft['evidence'] or not fresh['eligible']):
                raise FlowError('mapping_changed', 409)
            # No await between final state/session checks and the SQLite CAS.
            vault.resolve_mapping(uid, latest['connection_id'], latest['revision'], key,
                                  fingerprint, fresh)
        raise web.HTTPSeeOther(location=return_location(request))


async def bulk_mapping_action(request, uid, cookie, form, draft, current, binding):
    """Caller holds the same connection/owner locks as individual review."""
    store, vault = request.app['mapping_review'], request.app['vault']
    starting = request.match_info['action'] == 'bulk-start'
    if starting:
        if draft.get('step') != 'choices':
            raise FlowError('mapping_changed', 409)
        keys = sorted(draft.get('items', {}).values())[:mapping_review.MAX_BATCH]
    else:
        if (draft.get('step') != 'bulk-review' or form.get('confirm') != 'yes' or form.get('uncertainty') != 'yes'):
            raise FlowError('mapping_confirmation_required', 400)
        keys = draft['keys']
    store.discard(uid)  # Consume before I/O, including failed/cancelled requests.
    if (not keys or any(not mapping_review.affected(current['links'].get(key, {})) for key in keys)):
        raise FlowError('mapping_changed', 409)
    try:
        fresh = {key: await mapping_review.evidence(request.app['http'], current, key) for key in keys}
    except (BridgeError, FlowError, aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError, AttributeError):
        raise FlowError('mapping_unavailable', 503) from None
    await recheck_read_session(request, uid, cookie)
    latest = selected_connection(request, uid)
    fingerprint = mapping_review.local_fingerprint(current)
    if (time.monotonic() >= draft['deadline'] or latest is None or
            mapping_review.local_fingerprint(latest) != fingerprint):
        raise FlowError('mapping_changed', 409)
    if starting:
        # Disabled review explains the whole batch when any item is unsafe.
        from .ledger import _sync_guard, _intent
        safe = all(item['eligible'] and 'conflict' not in item['reasons'] for item in fresh.values())
        blocked_reason = '' if safe else 'bulk_archive_unsafe'
        with vault._transaction():
            stored = vault.get_connection(uid, current['connection_id'])
            if stored is None or stored['revision'] != latest['revision']:
                raise FlowError('mapping_changed', 409)
            for key in keys:
                _sync_guard(vault, stored, key)
                intent = _intent(vault, stored, key)
                if intent is not None and intent['state'] != 'completed':
                    safe, blocked_reason = False, 'operation_uncertain'
        if sum(bool(link.get('resolved')) for link in latest['links'].values()) + len(keys) > mapping_review.MAX_ARCHIVES:
            safe, blocked_reason = False, 'bulk_archive_limit'
        draft.update(step='bulk-review', keys=keys, total=len(draft['items']), evidence=fresh, fingerprint=fingerprint,
                     revision=secrets.token_urlsafe(24), eligible=safe, blocked_reason=blocked_reason)
        draft.pop('items', None)
        store.put(uid, binding, draft)
    else:
        if (not draft['eligible'] or fingerprint != draft['fingerprint'] or fresh != draft['evidence'] or
                not all(item['eligible'] for item in fresh.values())):
            raise FlowError('mapping_changed', 409)
        vault.resolve_mappings(uid, latest['connection_id'], latest['revision'], keys, fingerprint, fresh)
    raise web.HTTPSeeOther(location=return_location(request))


async def recovery_action(request, uid, cookie, form, draft, current, binding):
    """Same encrypted review store, owner/connection locks and POST guards."""
    from . import recovery
    from .reactivation import manual_source_eligible
    from .coordination import SynchronizationCoordinator
    from .sync import sync_profile
    store,vault=request.app['mapping_review'],request.app['vault']
    action=request.match_info['action']
    reactivating = action in ('reactivate', 'reactivate-confirm')
    initial = action in ('resolve', 'renew', 'verify', 'reactivate')
    expected = {'resolve': 'choices', 'renew': 'choices', 'verify': 'choices', 'reactivate': 'choices',
                'choose': 'resolution', 'apply': 'resolution-preview', 'renew-confirm': 'renew-review',
                'verify-confirm': 'verify-review', 'reactivate-confirm': 'reactivate-review'}
    if draft.get('step')!=expected[action]:raise FlowError('recovery_changed',409)
    if action in ('apply', 'renew-confirm', 'verify-confirm', 'reactivate-confirm') and form.get('confirm')!='yes':
        raise FlowError('form_invalid',400)
    if not initial and current['revision']!=draft['connection_revision']:
        store.discard(uid);raise FlowError('recovery_changed',409)
    choices = 'archives' if reactivating else 'operations' if action == 'verify' else 'items'
    key = draft.get(choices, {}).get(str(form.get('item', ''))) if initial else draft.get('key')
    if action in ('renew','renew-confirm'):key=None
    if action not in ('renew','renew-confirm') and key is None:raise FlowError('recovery_changed',409)
    store.discard(uid)  # One use even across failed reads, delivery or a crash.
    try:
        read_started=time.monotonic()
        op, previous_ids, candidate = None, None, None
        coordinator = SynchronizationCoordinator(vault, uid, current['connection_id'])
        if reactivating:
            if not current['links'].get(key, {}).get('resolved'):
                raise FlowError('recovery_changed', 409)
            previous_ids = coordinator.reactivation_targets(current, key)
        else:
            with vault._transaction():
                if action in ('renew', 'renew-confirm'):
                    old = recovery.renewable(vault, current)
                else:
                    op, _ = recovery.guard(vault, current, key, pending=action in ('verify', 'verify-confirm'))
            if op and op['kind'] == 'bring_reactivate' and action in ('verify', 'verify-confirm'):
                previous_ids = coordinator.reactivation_targets(current, key, operation=op)
                candidate = op['identity']['bring_uuid']
        if key is None:
            fresh={k:await recovery.read_item(request.app['http'],current,k,d) for k,d in old['items'].items()}
            allowed=all(e['source_state']=='selected' and e['t'] is not None and e['b'] is not None for e in fresh.values())
        else:
            baseline=current['links'].get(key) or {'t':op.get('before_t') or op.get('after_t'),'b':op.get('before_b') or op.get('after_b')}
            fresh = await recovery.read_item(request.app['http'], current, key, baseline,
                                             previous_ids=previous_ids, candidate=candidate)
            if reactivating:
                allowed = (fresh['snapshot_state'] == 'selected' and fresh['b'] is None and
                           fresh['reactivation_blocker'] is None and manual_source_eligible(baseline, fresh['source']))
            elif action in ('verify', 'verify-confirm'):
                allowed = recovery.verifiable(vault, current, op, fresh)
            else:
                allowed = bool(recovery.plans(current, key, fresh))
        await recheck_read_session(request,uid,cookie)
        latest=selected_connection(request,uid)
        if (latest is None or latest['revision']!=current['revision'] or time.monotonic()>=draft['deadline'] or
                time.monotonic()-read_started>60):
            raise FlowError('recovery_changed',409)
        if not initial and (fresh!=draft['evidence'] or op!=draft.get('operation')):
            raise FlowError('recovery_changed',409)
        if initial:
            draft.update(step={'resolve': 'resolution', 'renew': 'renew-review', 'verify': 'verify-review',
                               'reactivate': 'reactivate-review'}[action],
                key=key,connection_revision=current['revision'],evidence=fresh,operation=op,eligible=allowed,
                last_t=(current['links'].get(key) or baseline).get('t') if key else None,
                last_b=(current['links'].get(key) or baseline).get('b') if key else None)
            if key is None:
                draft['old_approval'] = old
            if reactivating:
                draft['deadline'] = min(draft['deadline'], time.monotonic() + 300)
        elif action=='choose':
            choice=str(form.get('choice',''))
            plan=recovery.plans(current,key,fresh).get(choice)
            if not draft['eligible'] or plan is None:raise FlowError('recovery_blocked',409)
            draft.update(step='resolution-preview',choice=choice,plan=plan)
        else:
            if not draft['eligible'] or not allowed:raise FlowError('recovery_blocked',409)
            if action=='renew-confirm':
                vault.renew_reconciliation(uid,current['connection_id'],current['revision'],fresh,
                    min(300,draft['deadline']-time.monotonic()),observed_at=read_started)
            else:
                async def authorize():
                    await recheck_read_session(request,uid,cookie)
                    if time.monotonic()>=draft['deadline'] or time.monotonic()-read_started>60:
                        raise FlowError('recovery_changed',409)
                directive = {'action': {'verify-confirm': 'verify', 'apply': 'apply',
                                        'reactivate-confirm': 'reactivate'}[action], 'key': key,
                    't': fresh['t'], 'b': fresh['b'], 'membership': fresh['membership'], 'source': fresh['source'],
                    'operation':op,'choice':draft.get('choice'),'plan':draft.get('plan'),'authorize':authorize}
                await sync_profile(current,request.app['http'],coordinator.save,ownership=coordinator,resolution=directive)
            raise web.HTTPSeeOther(location=return_location(request))
        draft['revision']=secrets.token_urlsafe(24)
        store.put(uid,binding,draft)
    except LedgerError as error:
        raise FlowError('recovery_capacity' if str(error) in ('recovery_capacity', 'reactivation_capacity') else 'recovery_blocked',409) from None
    except (BridgeError,aiohttp.ClientError,TimeoutError):
        raise FlowError('recovery_unverified',409) from None
    raise web.HTTPSeeOther(location=return_location(request))


async def change_language(request):
    uid, _, form = await check_post(request)
    if request.match_info.get('cid'):
        selected_connection(request, uid)
    language = str(form.get("language", ""))
    if language not in ("en", "de"):
        raise web.HTTPBadRequest(text="form_invalid")
    response = web.HTTPSeeOther(location=PUBLIC + '/connections' if form.get('return_overview') == 'yes' else return_location(request))
    response.set_cookie(LANGUAGE_COOKIE, language, max_age=31536000, path=PUBLIC + "/",
                        secure=True, httponly=True, samesite="Lax")
    raise response


async def check_post(request):
    uid, cookie = await identity(request)
    if request.headers.getall("Origin", []) != [request.app['browser_origin']]:
        raise web.HTTPForbidden(text="origin_invalid")
    if request.content_type != "application/x-www-form-urlencoded" or request.content_length is None or request.content_length > 16384:
        raise web.HTTPBadRequest(text="form_invalid")
    form = await request.post()
    if not hmac.compare_digest(str(form.get("csrf", "")).encode(), csrf_token(request.app["vault"], cookie).encode()):
        raise web.HTTPForbidden(text="csrf_invalid")
    return uid, cookie, form


def check_exclusivity(vault, uid, source, mode, destination, *, exclude_cid=None):
    try:
        fields = source if isinstance(source, dict) else {'list_id': source}
        vault.check_candidate(uid, {**fields, 'user_id': uid, 'tandoor_url': BASE,
                                   'mode': mode, 'bring_list_uuid': destination, 'independent_active': True}, exclude_cid=exclude_cid)
    except ConnectionConflict as error:
        raise FlowError(error.key, 409) from None


async def connect(request):
    # Old single-form clients must not bypass preview and explicit confirmation.
    await check_post(request)
    raise FlowError("setup_changed", 409)


async def activation_preview(vault, session, uid, draft, *, deadline):
    """Review safe actions and report ownership conflicts without persisting a row."""
    preview = await build_preview(session, BASE, uid, draft)
    try:
        await read_activation(vault, setup_document(BASE, uid, {**draft, 'preview': preview}), session, deadline=deadline)
    except (ConnectionConflict, LedgerError) as error:
        if isinstance(error, ConnectionConflict) and error.key == 'activation_timeout':
            raise
        preview['ownership_issue'] = (error.key if isinstance(error, ConnectionConflict) else
                                      'ledger_capacity' if str(error) == 'ledger_capacity' else 'ownership_conflict')
    return preview


async def setup_action(request):
    async with activation_budget() as deadline:
        return await _setup_action(request, deadline)


async def _setup_action(request, deadline):
    uid, cookie, form = await check_post(request)
    binding = csrf_token(request.app["vault"], cookie)
    store, vault = request.app["setup"], request.app["vault"]
    action = request.match_info["action"]
    initial = store.get(uid, binding)
    if initial and action != 'start':
        if initial.get('replacing'):
            raise FlowError('replacement_changed', 409)
        if initial.get('renewing'):
            raise FlowError('renewal_changed', 409)
    creating = action == 'start' or (action != 'edit' and not (initial or {}).get('editing'))
    target_cid = request.match_info.get('cid') or (initial or {}).get('editing')
    if request.match_info.get('cid'):
        selected_connection(request, uid)  # Reject foreign/malformed IDs before any draft access/mutation.
    async with configuration_lock(request.app, uid, target_cid, creating=creating):
        check_deadline(deadline)
        try:
            current = None if creating else selected_connection(request, uid, initial)
            if action == 'edit':
                if current is None or current['tandoor_url'] != BASE:
                    raise FlowError('setup_changed', 409)
                if current.get('superseded_by'):
                    raise FlowError('replacement_superseded', 409)
                if 'reconciliation' in current:
                    raise FlowError('source_edit_pending', 409)
                current = editing_connection(vault, uid, current['connection_id'], BASE)
                draft = store.start(uid, binding)
                draft['auto_tandoor_delete'] = current.get('auto_tandoor_delete', False)
                draft.update(editing=current['connection_id'], management_cid=request.match_info.get('cid'), connection=current,
                    connection_id=current['connection_id'], token=current['tandoor_token'],
                    email=current['bring_email'], password=current['bring_password'],
                    mode=current['mode'], bring_uuid=current['bring_list_uuid'],
                    source_selection=selection_for(current).document(), step='lists')
                draft['sources'], draft['targets'] = await discover(request.app['http'], BASE, uid, draft)
                check_deadline(deadline)
                store.put(uid, binding, draft)
                raise web.HTTPSeeOther(location=return_location(request, draft))
            if action == "start":
                if request.match_info.get('cid'):
                    raise FlowError('setup_changed', 409)
                store.start(uid, binding)
                raise web.HTTPSeeOther(location=PUBLIC + "/")
            draft = store.require(uid, binding, form.get("revision", ""))
            editing = draft.get('editing')
            if action == 'cancel':
                store.discard(uid)
                raise web.HTTPSeeOther(location=return_location(request, draft) if editing else PUBLIC + '/connections')
            if request.match_info.get('cid') and editing != request.match_info['cid']:
                raise FlowError('setup_changed', 409)
            if editing and (current is None or editing != current['connection_id'] or current['tandoor_url'] != BASE):
                raise FlowError('source_edit_stale', 409)
            if editing:
                current = editing_connection(vault, uid, editing, BASE)
                # Rebase on current state under both locks. The preview binds relevant
                # changes; the latest row revision still guards the final transaction.
                draft.update(connection=current, token=current['tandoor_token'], email=current['bring_email'],
                             password=current['bring_password'], mode=current['mode'], bring_uuid=current['bring_list_uuid'])
            if editing and action not in ('lists', 'refresh', 'activate', 'back', 'cancel'):
                raise FlowError('setup_changed', 409)
            allowed = {"tandoor": "tandoor", "bring": "bring", "lists": "lists", "refresh": "lists",
                       "scope": "scope", "activate": "preview"}
            if action != "back" and draft["step"] != allowed.get(action):
                raise FlowError("setup_changed", 409)
            # Consume this form before any awaited work; the per-user lock serializes tabs.
            draft["revision"] = secrets.token_urlsafe(24)
            store.put(uid, binding, draft)
            session = request.app["http"]
            refs = draft.setdefault('credential_refs', {})
            if action not in ('back', 'tandoor'):
                check_credential_refs(vault, uid, BASE, {**draft, 'credential_refs':
                    {key: value for key, value in refs.items() if key != 'bring' or action != 'bring'}})
            if action == "tandoor":
                if form.get('credential_mode') == 'reuse':
                    token = reused_credentials(vault, uid, BASE, str(form.get('credential_source', '')), 'tandoor')['token']
                else:
                    token = str(form.get("token", "")).strip()
                if not token or len(token) > 4096 or any(c in token for c in "\r\n"):
                    raise FlowError("token_failed")
                candidate = {**draft, "token": token}
                cfg = configuration(BASE, candidate)
                if await TandoorClient(session, cfg).current_user_id() != uid:
                    raise FlowError("token_owner")
                sources = await tandoor_lists(session, cfg)
                if form.get('credential_mode') == 'reuse':
                    refs['tandoor'] = str(form.get('credential_source', ''))
                else:
                    refs.pop('tandoor', None)
                draft.update(token=token, sources=sources, step="bring")
            elif action == "bring":
                if form.get('credential_mode') == 'reuse':
                    credentials = reused_credentials(vault, uid, BASE, str(form.get('credential_source', '')), 'bring')
                    email, password = credentials['email'], credentials['password']
                else:
                    email, password = str(form.get("email", "")).strip(), str(form.get("password", ""))
                if not email or len(email) > 320 or "@" not in email or not password or len(password) > 4096:
                    raise FlowError("bring_auth_failed")
                candidate = {**draft, "email": email, "password": password}
                sources, targets = await discover(session, BASE, uid, candidate)
                if form.get('credential_mode') == 'reuse':
                    refs['bring'] = str(form.get('credential_source', ''))
                else:
                    refs.pop('bring', None)
                draft.update(email=email, password=password, sources=sources, targets=targets, step="lists")
            elif action == "refresh":
                sources, targets = await discover(session, BASE, uid, draft)
                draft.update(sources=sources, targets=targets)
            elif action == "lists":
                if editing:
                    draft['auto_tandoor_delete'] = parse_auto_delete(form, previous=current.get('auto_tandoor_delete', False))
                    draft['deletion_consent'] = form.get('deletion_consent') == 'yes'
                selection = parse_source_form(form)
                identifier = str(form.get("bring_uuid", ""))
                target = next((x for x in draft["targets"] if x["uuid"] == identifier), None)
                names = {str(x['id']): x['name'] for x in draft['sources'] if x['id'] in selection.list_ids}
                if (len(names) != len(selection.list_ids) or target is None or
                        editing and identifier != current['bring_list_uuid']):
                    raise FlowError("list_invalid")
                draft.update(source_selection=selection.document(), source_names=names,
                             bring_uuid=identifier, source_name=', '.join(names.values()), target_name=target['name'], step='scope')
                draft.pop('list_id', None)
                if len(selection.list_ids) == 1 and not selection.include_unassigned:
                    draft['list_id'] = selection.list_ids[0]
                if editing:
                    candidate = setup_document(BASE, uid, draft)
                    check_exclusivity(vault, uid, candidate, current['mode'], identifier, exclude_cid=editing)
                    draft['preview'] = await activation_preview(vault, session, uid, draft, deadline=deadline)
                    draft['step'] = 'preview'
            elif action == "scope":
                mode = str(form.get("mode", ""))
                if mode not in ("own", "shared"):
                    raise FlowError("list_invalid")
                draft['auto_tandoor_delete'] = parse_auto_delete(form)
                draft['deletion_consent'] = form.get('deletion_consent') == 'yes'
                draft["mode"] = mode
                check_exclusivity(vault, uid, setup_document(BASE, uid, draft), mode, draft['bring_uuid'])
                draft["preview"] = await activation_preview(vault, session, uid, draft, deadline=deadline)
                draft["step"] = "preview"
            elif action == "activate":
                if form.get("confirm") != "yes":
                    raise FlowError("form_invalid")
                if (draft.get('auto_tandoor_delete') and not draft.get('deletion_consent') and
                        (not editing or not current.get('auto_tandoor_delete'))):
                    raise FlowError('deletion_consent_required')
                candidate = setup_document(BASE, uid, draft)
                check_exclusivity(vault, uid, candidate, draft['mode'], draft['bring_uuid'], exclude_cid=editing)
                fresh = await build_preview(session, BASE, uid, draft)
                evidence = await read_activation(vault, candidate, session, deadline=deadline)
                if evidence.scopes[candidate['connection_id']] != fresh['selected_ids']:
                    raise FlowError('activation_changed', 409)
                current_uid, current_cookie = await identity(request)
                if current_uid != uid or not hmac.compare_digest(current_cookie, cookie):
                    raise web.HTTPUnauthorized(text="identity_invalid")
                check_deadline(deadline)
                store.require(uid, binding, draft["revision"])
                check_credential_refs(vault, uid, BASE, draft)
                if editing and 'reconciliation' in current:
                    draft['preview'] = fresh
                    store.put(uid, binding, draft)
                    return page(request, BASE, PUBLIC, binding, draft=draft, issue='source_edit_pending', status=409)
                if fresh["fingerprint"] != draft["preview"]["fingerprint"]:
                    draft["preview"] = fresh
                    store.put(uid, binding, draft)
                    return page(request, BASE, PUBLIC, binding, draft=draft, issue="preview_changed", status=409)
                if fresh['conflicts'] and form.get('reconcile') != 'yes':
                    raise FlowError('reconciliation_required', 409)
                # No await between the final shared-list check and atomic local persistence.
                check_exclusivity(vault, uid, candidate, draft['mode'], draft['bring_uuid'], exclude_cid=editing)
                pending = approval(candidate, fresh, draft['deadline'] - time.monotonic()) if fresh['conflicts'] else None
                if editing:
                    vault.configure_sources(uid, editing, current['revision'], selection_for(draft),
                                            fresh['source_names'], pending=pending, activation=evidence,
                                            auto_delete=draft.get('auto_tandoor_delete', False))
                    store.discard(uid)
                    raise web.HTTPSeeOther(location=return_location(request, draft))
                connection = {k: v for k, v in candidate.items() if k not in ('connection_id', 'revision')}
                connection.update(tandoor_list_name=fresh['tandoor_name'], bring_list_name=fresh['bring_name'])
                if 'source_selection' in connection:
                    connection['source_names'] = fresh['source_names']
                if fresh['conflicts']:
                    connection['reconciliation'] = pending
                vault.activate_connection(uid, connection, cid=draft['connection_id'], evidence=evidence)
                store.discard(uid)
                raise web.HTTPSeeOther(location=PUBLIC + '/connections/' + draft['connection_id'] if len(vault.list_connections(uid)) > 1 else PUBLIC + '/')
            elif action == "back":
                target = str(form.get("target", ""))
                if editing and target != 'lists':
                    raise FlowError('setup_changed', 409)
                order = ("tandoor", "bring", "lists", "scope", "preview")
                if target not in order or order.index(target) >= order.index(draft["step"]):
                    raise FlowError("setup_changed", 409)
                # Whitelist retained fields; changing credentials always discards downstream selections.
                keep = {"deadline", "revision", "connection_id", 'editing', 'management_cid', 'connection'}
                if target != "tandoor":
                    keep |= {"token", "sources"}
                if target in ("lists", "scope"):
                    keep |= {"email", "password", "targets"}
                if target in ('lists', 'scope'):
                    keep |= {'auto_tandoor_delete', 'deletion_consent', 'list_id', 'bring_uuid', 'source_name', 'target_name', 'source_selection', 'source_names', 'mode'}
                if editing:
                    keep.add('mode')
                draft = {key: value for key, value in draft.items() if key in keep}
                draft["step"] = target
                draft['credential_refs'] = {k: v for k, v in refs.items()
                    if (k == 'tandoor' and 'token' in draft) or (k == 'bring' and 'password' in draft)}
            check_deadline(deadline)
            store.put(uid, binding, draft)
            raise web.HTTPSeeOther(location=PUBLIC + "/")
        except FlowError as error:
            issue, status = error.key, error.status
        except ConnectionConflict as error:
            issue, status = error.key, 409
        except BringAuthenticationError:
            issue, status = "bring_auth_failed", 400
        except (BringUnavailableError, aiohttp.ClientError, TimeoutError):
            issue, status = ("token_failed" if action == "tandoor" else "bring_unavailable"), 503
        except (BridgeError, ValueError, KeyError, TypeError, AttributeError):
            issue, status = ("token_failed" if action == "tandoor" else "preview_failed"), 400
        draft = store.get(uid, binding)
        return page(request, BASE, PUBLIC, binding, draft=draft,
                    profile=None, issue=issue, status=status)


async def replacement_action(request):
    """Owner/session-bound successor review; every network operation is a read."""
    async with activation_budget() as deadline:
        return await _replacement_action(request, deadline)


async def _replacement_action(request, deadline):
    from . import replacement
    uid, cookie, form = await check_post(request)
    vault, store = request.app['vault'], request.app['setup']
    binding = csrf_token(vault, cookie)
    target = selected_connection(request, uid)
    action = request.match_info['action']
    async with configuration_lock(request.app, uid, target['connection_id']):
        check_deadline(deadline)
        current = selected_connection(request, uid)
        if current['tandoor_url'] != BASE:
            raise FlowError('replacement_changed', 409)
        if action == 'start':
            excluded = replacement.exclusions(vault, current)
            draft = store.start(uid, binding)
            draft.update(step='bring', replacing=current['connection_id'], management_cid=current['connection_id'],
                connection=current, token=current['tandoor_token'], mode=current['mode'],
                source_selection=selection_for(current).document(), excluded_entry_ids=excluded)
            await recheck_read_session(request, uid, cookie)
            check_deadline(deadline)
            store.put(uid, binding, draft)
            raise web.HTTPSeeOther(location=return_location(request))
        draft = store.require(uid, binding, form.get('revision', ''))
        if draft.get('replacing') != current['connection_id']:
            raise FlowError('replacement_changed', 409)
        if action == 'cancel':
            store.discard(uid)
            raise web.HTTPSeeOther(location=return_location(request))
        # Consume each form before I/O; failures/restarts cannot replay confirmation.
        store.discard(uid)
        replacement.guard(vault, current)
        if activation_state(current) != activation_state(draft['connection']):
            raise FlowError('replacement_changed', 409)
        try:
            if action == 'bring' and draft['step'] == 'bring':
                if form.get('credential_mode') == 'reuse':
                    source_cid = str(form.get('credential_source', ''))
                    credentials = reused_credentials(vault, uid, BASE, source_cid, 'bring')
                    draft['credential_refs'] = {'bring': source_cid}
                elif form.get('credential_mode') in (None, 'manual'):
                    credentials = {'email': str(form.get('email', '')).strip(), 'password': str(form.get('password', ''))}
                else:
                    raise FlowError('form_invalid')
                draft.update(credentials)
                draft['sources'], draft['targets'] = await discover(request.app['http'], BASE, uid, draft)
                draft['step'] = 'lists'
            elif action == 'lists' and draft['step'] == 'lists':
                check_credential_refs(vault, uid, BASE, draft)
                identifiers = form.getall('bring_uuid', [])
                if len(identifiers) != 1 or identifiers[0] not in {r['uuid'] for r in draft['targets']}:
                    raise FlowError('list_invalid')
                draft['bring_uuid'] = identifiers[0]
                if (draft['bring_uuid'] == current['bring_list_uuid'] and
                        (draft['email'], draft['password']) == (current['bring_email'], current['bring_password'])):
                    raise FlowError('replacement_unchanged')
                draft['preview'], _ = await replacement.preview(vault, request.app['http'], BASE, uid, draft, deadline=deadline)
                draft['step'] = 'preview'
                draft['deadline'] = min(draft['deadline'], time.monotonic() + 300)
            elif action == 'activate' and draft['step'] == 'preview':
                if form.get('confirm') != 'yes' or form.get('replacement_ack') != 'yes':
                    raise FlowError('replacement_confirmation_required')
                fresh, evidence = await replacement.preview(vault, request.app['http'], BASE, uid, draft, deadline=deadline)
                if fresh['fingerprint'] != draft['preview']['fingerprint']:
                    raise FlowError('replacement_changed', 409)
                if fresh['conflicts'] and form.get('reconcile') != 'yes':
                    raise FlowError('reconciliation_required', 409)
                await recheck_read_session(request, uid, cookie)
                check_deadline(deadline)
                if time.monotonic() >= draft['deadline']:
                    raise FlowError('setup_expired', 409)
                check_credential_refs(vault, uid, BASE, draft)
                candidate = setup_document(BASE, uid, draft)
                candidate.update(source_names=fresh['source_names'], bring_list_name=fresh['bring_name'])
                if fresh['conflicts']:
                    candidate['reconciliation'] = approval(candidate, fresh, min(300, draft['deadline'] - time.monotonic()))
                replacement.replace(vault, uid, candidate, expected_revision=current['revision'], evidence=evidence)
                request.app['mapping_review'].discard(uid)
                request.app['disconnect'].discard(uid)
                raise web.HTTPSeeOther(location=PUBLIC + '/connections/' + candidate['connection_id'])
            elif action == 'back':
                target_step = str(form.get('target', ''))
                if (draft['step'], target_step) not in (('preview', 'lists'), ('lists', 'bring')):
                    raise FlowError('replacement_changed', 409)
                draft.pop('preview', None)
                draft.pop('bring_uuid', None)
                if target_step == 'bring':
                    for key in ('email', 'password', 'targets', 'sources', 'credential_refs'):
                        draft.pop(key, None)
                draft['step'] = target_step
            else:
                raise FlowError('replacement_changed', 409)
            await recheck_read_session(request, uid, cookie)
            check_deadline(deadline)
            if vault.get_connection(uid, current['connection_id']) != current:
                raise FlowError('replacement_changed', 409)
            draft['revision'] = secrets.token_urlsafe(24)
            store.put(uid, binding, draft)
            raise web.HTTPSeeOther(location=return_location(request))
        except BringAuthenticationError:
            raise FlowError('bring_auth_failed') from None
        except (BridgeError, aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError, AttributeError):
            raise FlowError('replacement_unavailable', 503) from None


async def renewal_action(request):
    from . import renewal
    uid, cookie, form = await check_post(request)
    vault, store = request.app['vault'], request.app['setup']
    binding = csrf_token(vault, cookie)
    action = request.match_info['action']
    current = selected_connection(request, uid)
    cid = current['connection_id']
    async with activation_budget() as deadline, configuration_lock(request.app, uid, cid):
        check_deadline(deadline)
        current = selected_connection(request, uid)
        if current['tandoor_url'] != BASE or current.get('superseded_by'):
            raise FlowError('renewal_changed', 409)
        if action == 'start':
            await recheck_read_session(request, uid, cookie)
            check_deadline(deadline)
            draft = store.start(uid, binding)
            draft.update(step='renewal-input', renewing=cid, management_cid=cid)
            store.put(uid, binding, draft)
            raise web.HTTPSeeOther(location=return_location(request))
        draft = store.require(uid, binding, form.get('revision', ''))
        if draft.get('renewing') != cid:
            raise FlowError('renewal_changed', 409)
        store.discard(uid)
        if action == 'cancel':
            raise web.HTTPSeeOther(location=return_location(request))
        confirming = action == 'confirm' and draft['step'] == 'renewal-review'
        if confirming and form.getall('confirm', []) == ['yes']:
            changes = draft['changes']
        elif action == 'preview' and draft['step'] == 'renewal-input':
            changes = renewal.changes_from_form(form)
        else:
            raise FlowError('renewal_changed', 409)
        try:
            candidate, evidence = await renewal.preview(vault, request.app['http'], current, changes,
                                                        deadline=deadline)
        except (BridgeError, aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError, AttributeError):
            raise FlowError('renewal_unavailable', 503) from None
        await recheck_read_session(request, uid, cookie)
        check_deadline(deadline)
        if time.monotonic() >= draft['deadline']:
            raise FlowError('setup_expired', 409)
        if confirming:
            if not hmac.compare_digest(draft['fingerprint'], evidence.fingerprint):
                raise FlowError('renewal_changed', 409)
            renewal.renew(vault, uid, candidate, evidence)
            request.app['mapping_review'].discard(uid)
            request.app['disconnect'].discard(uid)
        else:
            if vault.get_connection(uid, cid) != current:
                raise FlowError('renewal_changed', 409)
            draft.update(step='renewal-review', changes=changes, fingerprint=evidence.fingerprint,
                         revision=secrets.token_urlsafe(24), deadline=min(draft['deadline'], time.monotonic() + 300))
            store.put(uid, binding, draft)
        raise web.HTTPSeeOther(location=return_location(request))


async def refresh_names(request):
    uid, cookie, _ = await check_post(request)
    binding = csrf_token(request.app["vault"], cookie)
    target = selected_connection(request, uid)
    async with configuration_lock(request.app, uid, target['connection_id'] if target else None):
        profile = selected_connection(request, uid)
        if profile is None:
            raise FlowError("setup_changed", 409)
        try:
            cfg = config_for(profile)
            if cfg.tandoor_url != BASE or await TandoorClient(request.app["http"], cfg).current_user_id() != uid:
                raise FlowError("token_owner")
            sources = await tandoor_lists(request.app["http"], cfg)
            targets = validate_bring_lists(await BringClient(request.app["http"], cfg).lists())
            selection = selection_for(profile)
            names = {str(x['id']): x['name'] for x in sources if x['id'] in selection.list_ids}
            target = next((x for x in targets if x["uuid"] == profile["bring_list_uuid"]), None)
            if len(names) != len(selection.list_ids) or target is None:
                raise FlowError("selection_stale", 409)
            profile['bring_list_name'] = target['name']
            if 'source_selection' in profile:
                profile['source_names'] = names
            else:
                profile['tandoor_list_name'] = names[str(profile['list_id'])]
            await recheck_read_session(request, uid, cookie)
            request.app['vault'].save_connection(uid, profile['connection_id'], profile)
            raise web.HTTPSeeOther(location=return_location(request))
        except FlowError as error:
            key, status = error.key, error.status
        except (BridgeError, aiohttp.ClientError, TimeoutError):
            key, status = "labels_failed", 503
        return page(request, BASE, PUBLIC, binding, profile=profile, issue=key, status=status)


async def disconnect(request):
    uid, cookie, form = await check_post(request)
    if form.get("confirm") != "yes":
        raise web.HTTPBadRequest(text="form_invalid")
    target = selected_connection(request, uid)
    async with configuration_lock(request.app, uid, target['connection_id'] if target else None):
        store, vault = request.app['disconnect'], request.app['vault']
        current = selected_connection(request, uid)
        if current is None or 'source_selection' in current:
            raise FlowError('disconnect_changed', 409)
        try:
            draft = store.require(uid, csrf_token(vault, cookie), form.get('revision', ''))
        except FlowError:
            raise FlowError('disconnect_changed', 409) from None
        store.discard(uid)
        await recheck_read_session(request, uid, cookie)
        current = selected_connection(request, uid)
        if (time.monotonic() >= draft['deadline'] or current is None or draft.get('step') != 'legacy' or
                current['connection_id'] != draft['connection_id'] or disconnect_fingerprint(current) != draft['fingerprint']):
            raise FlowError('disconnect_changed', 409)
        reviewed_disconnect(vault, uid, current, draft, form)
        request.app["setup"].discard(uid)
    raise web.HTTPSeeOther(location=PUBLIC + "/")


def reviewed_disconnect(vault, uid, current, draft, form):
    if draft.get('retirement'):
        if form.get('retain_uncertain') != 'yes':
            raise FlowError('retirement_confirmation_required', 409)
        vault.retire_connection(uid, current['connection_id'], expected_revision=current['revision'],
                                expected_retirement=draft['retirement'])
    else:
        # A newly appeared attempt cannot upgrade an old normal confirmation
        # into retirement. Ordinary deletion still rejects unresolved work.
        vault.delete_connection(uid, current['connection_id'], expected_revision=current['revision'])


def disconnect_fingerprint(document):
    return hashlib.sha256(json.dumps(review_state(document), sort_keys=True, ensure_ascii=False).encode()).hexdigest()


async def disconnect_action(request):
    uid, cookie, form = await check_post(request)
    binding = csrf_token(request.app['vault'], cookie)
    store, vault = request.app['disconnect'], request.app['vault']
    action = request.match_info['action']
    target = selected_connection(request, uid)
    async with configuration_lock(request.app, uid, target['connection_id'] if target else None):
        current = selected_connection(request, uid)
        if action == 'start':
            if (current is None or current['tandoor_url'] != BASE or
                    'source_selection' not in current and not request.match_info.get('cid')):
                raise FlowError('disconnect_changed', 409)
            draft = store.start(uid, binding)
            retirement, quarantine_count = retirement_review(vault, uid, current['connection_id'])
            draft.update(connection_id=current['connection_id'], fingerprint=disconnect_fingerprint(current),
                         retirement=retirement, quarantine_count=quarantine_count)
            store.put(uid, binding, draft)
            editing = request.app['setup'].get(uid, binding)
            if editing and editing.get('editing') == current['connection_id']:
                request.app['setup'].discard(uid)
        else:
            try:
                draft = store.require(uid, binding, form.get('revision', ''))
            except FlowError:
                raise FlowError('disconnect_changed', 409) from None
            if current is None or current['connection_id'] != draft['connection_id']:
                raise FlowError('disconnect_changed', 409)
            if action == 'cancel':
                store.discard(uid)
            else:
                if form.get('confirm') != 'yes':
                    raise FlowError('disconnect_confirm_required', 400)
                live_uid, live_cookie = await identity(request)
                if live_uid != uid or not hmac.compare_digest(live_cookie, cookie):
                    raise web.HTTPUnauthorized(text='identity_invalid')
                try:
                    store.require(uid, binding, form.get('revision', ''))
                except FlowError:
                    raise FlowError('disconnect_changed', 409) from None
                # Consume this confirmation even if relevant state changed. A lost
                # response or rolled-back save requires a new explicit review.
                store.discard(uid)
                if (current is None or current['connection_id'] != draft['connection_id'] or
                        disconnect_fingerprint(current) != draft['fingerprint']):
                    raise FlowError('disconnect_changed', 409)
                reviewed_disconnect(vault, uid, current, draft, form)
                request.app['setup'].discard(uid)
        raise web.HTTPSeeOther(location=PUBLIC + '/' if action == 'confirm' else return_location(request))


async def worker(app):
    while True:
        app["setup"].purge()
        app['disconnect'].purge()
        app['mapping_review'].purge()
        await run_cycle(app)
        await asyncio.sleep(WORKER_INTERVAL)


def require_instance(app):
    expected = app['instance_binding']
    if BASE != expected.origin:
        raise InstanceBindingError('Configured Tandoor origin changed; restart with the bound configuration')
    app['vault'].require_instance(expected)


async def context(app):
    instance = app['instance_binding']
    if BASE != instance.origin:
        raise InstanceBindingError('Configured Tandoor origin does not match the application binding')
    app["vault"] = Vault(DATA, instance=instance)

    async def bound_transport(request, send):
        # Recovery and periodic sync use the same transport. Check again after
        # earlier awaits, before sending credentials or delivering a write.
        charge_request()
        require_instance(app)
        return await send(request)

    # A shared session must never retain one user's Tandoor/Bring cookies for another.
    app["http"] = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30),
                                        trust_env=False, cookie_jar=aiohttp.DummyCookieJar(),
                                        middlewares=(bound_transport,))
    app["locks"] = {}
    app["connection_locks"] = {}
    app["setup"] = SetupStore(app["vault"].key)
    app['disconnect'] = SetupStore(app['vault'].key)
    app['disconnect'].lifetime = 300
    app['mapping_review'] = SetupStore(app['vault'].key)
    app['mapping_review'].lifetime = 300
    app['worker_state'].progress()
    task = asyncio.create_task(worker(app))
    app['worker_task'] = task
    yield
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    await app["http"].close()
    app["setup"].records.clear()
    app['disconnect'].records.clear()
    app['mapping_review'].records.clear()
    app["vault"].close()


@web.middleware
async def security(request, handler):
    language = select_language(request.headers.get("Accept-Language", ""), request.cookies.get(LANGUAGE_COOKIE))
    request["language"] = language
    try:
        if request.path not in ('/health', '/health/worker', '/assets/style.css', '/assets/ui.js'):
            require_instance(request.app)
        response = await handler(request)
    except web.HTTPException as error:
        if error.status < 400:
            response = web.Response(status=error.status, headers=error.headers)
            response.cookies.update(error.cookies)
        else:
            # Only translation keys are shown; never expose framework or library exceptions.
            key = error.text if error.text in ("login_required", "identity_invalid", "lists_unavailable",
                  "origin_invalid", "form_invalid", "csrf_invalid", "list_invalid", "connection_failed",
                  "already_connected", "list_in_use") else ("not_found" if error.status == 404 else "form_invalid")
            response = page(request, BASE, PUBLIC, error=key, status=error.status)
    except InstanceBindingError:
        response = page(request, BASE, PUBLIC, error='instance_binding_unavailable', status=409)
    except FlowError as error:
        response = page(request, BASE, PUBLIC, error=error.key, status=error.status)
    except ConnectionConflict as error:
        response = page(request, BASE, PUBLIC, error=error.key, status=409)
    except LedgerError as error:
        key = str(error) if str(error) in ('operation_uncertain', 'ledger_capacity', 'activation_capacity') else 'ownership_conflict'
        response = page(request, BASE, PUBLIC, error=key, status=409)
    except (aiohttp.ClientError, TimeoutError):
        response = page(request, BASE, PUBLIC, error="service_unavailable", status=503)
    except Exception:
        operator_event('web_failed', 'internal_error')
        response = page(request, BASE, PUBLIC, error="internal_error", status=500)
    # Navigation-mode form POSTs need the same-origin referrer policy to retain
    # their browser-generated Origin. Never compensate by accepting a null Origin.
    response.headers.update({"Cache-Control": "no-store", "Referrer-Policy": "same-origin",
                             "Content-Language": language,
                             "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
                             "Content-Security-Policy": "default-src 'none'; style-src 'self'; script-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"})
    return response


def make_app(instance):
    app = web.Application(middlewares=[security], client_max_size=16384)
    app['instance_binding'] = instance
    # Preserve the configured string in the vault and UUID seeds. Canonicalize
    # only the browser's expected serialization of the same HTTPS origin.
    app['browser_origin'] = (instance.origin if instance.origin.startswith('http://')
                             else browser_https_origin(instance.origin))
    app['worker_state'] = WorkerState()
    app.router.add_get("/", dashboard)
    app.router.add_get('/connections', dashboard)
    app.router.add_get('/connections/{cid}', connection_detail)
    async def canonical(request):
        suffix = '/connections' + ('/' + request.match_info['cid'] if 'cid' in request.match_info else '')
        raise web.HTTPPermanentRedirect(location=PUBLIC + suffix + ('?' + request.query_string if request.query_string else ''))
    app.router.add_get('/connections/', canonical)
    app.router.add_get('/connections/{cid}/', canonical)
    app.router.add_post("/connect", connect)
    app.router.add_post("/setup/{action:start|edit|cancel|tandoor|bring|lists|scope|refresh|activate|back}", setup_action)
    app.router.add_post('/connections/{cid}/setup/{action:edit|cancel|lists|refresh|activate|back}', setup_action)
    app.router.add_post('/connections/{cid}/replacement/setup/{action:start|bring|lists|activate|back|cancel}', replacement_action)
    app.router.add_post('/connections/{cid}/renewal/{action:start|preview|confirm|cancel}', renewal_action)
    app.router.add_post('/connections/{cid}/profile/names', refresh_names)
    app.router.add_post('/connections/{cid}/language', change_language)
    app.router.add_post('/connections/{cid}/disconnect', disconnect)
    app.router.add_post('/connections/{cid}/profile/disconnect/{action:start|confirm|cancel}', disconnect_action)
    app.router.add_post('/connections/{cid}/profile/mapping/{action:start|confirm|cancel|bulk-start|bulk-confirm|resolve|choose|apply|renew|renew-confirm|verify|verify-confirm|reactivate|reactivate-confirm}', mapping_action)
    async def stylesheet(_):
        return web.FileResponse(Path(__file__).parent / "assets" / "style.css")
    app.router.add_get("/assets/style.css", stylesheet)
    async def javascript(_):
        return web.FileResponse(Path(__file__).parent / "assets" / "ui.js")
    app.router.add_get("/assets/ui.js", javascript)
    app.router.add_post("/profile/names", refresh_names)
    app.router.add_post("/disconnect", disconnect)
    app.router.add_post('/profile/disconnect/{action:start|confirm|cancel}', disconnect_action)
    app.router.add_post('/profile/mapping/{action:start|confirm|cancel|bulk-start|bulk-confirm|resolve|choose|apply|renew|renew-confirm|verify|verify-confirm|reactivate|reactivate-confirm}', mapping_action)
    app.router.add_post("/language", change_language)
    async def health(_):
        return web.Response(text="ok")
    async def worker_health(request):
        state = request.app['worker_state'].health(request.app.get('worker_task'))
        return web.Response(text=state, status=200 if state == 'ok' else 503)
    app.router.add_get("/health", health)
    app.router.add_get("/health/worker", worker_health)
    app.cleanup_ctx.append(context)
    return app


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--adopt-tandoor-instance', action='store_true',
                        help='Bind an existing vault to its independently verified original installation while offline')
    args = parser.parse_args()
    validate_runtime()
    os.umask(0o077)
    configure_logging()
    try:
        instance = InstanceBinding(BASE, os.getenv('TANDOOR_INSTANCE_ID', ''))
        if args.adopt_tandoor_instance:
            Vault(DATA, instance=instance, adopt=True).close()
            print('Tandoor instance binding verified and recorded.')
            return
        web.run_app(make_app(instance), host="0.0.0.0", port=8080, access_log=None)
    except InstanceBindingError as error:
        raise SystemExit(str(error)) from None
    except LedgerError as error:
        if str(error) in ('ledger_capacity', 'activation_capacity'):
            raise SystemExit('Vault history exceeds its safety limit. Preserve the vault and its backups. '
                             'See Connection Storage for capacity limits.') from None
        raise


if __name__ == "__main__":
    main()

