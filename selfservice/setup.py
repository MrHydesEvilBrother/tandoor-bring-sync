"""Short-lived encrypted setup drafts and read-only connection previews."""
import hashlib
import hmac
import json
import secrets
import time
import re
import uuid
from copy import deepcopy
from urllib.parse import urljoin, urlsplit

from bridge.bring import BringClient, account_uuid
from bridge.http import IDENTITY_ENCODING, MAX_LISTS, UpstreamBodyError, json_body
from bridge.config import BridgeError, Config
from bridge.tandoor import TandoorClient, same_endpoint
from .reconciliation import expected
from .sync import bring_snapshot
from .sources import MAX_ID, MAX_SOURCES, SourceSelection, select_entries, selection_for, tracked_membership
from .identity import source_item_uuid
from .connections import activation_state


def editing_connection(vault, uid, cid, origin):
    """Resolve exactly the owner-qualified edit target under configuration_lock.

    Selection grants no activation: the final scope change still needs fresh
    sealed B2 evidence, row CAS, generation and durable C2 claims.
    """
    from .lifecycle import owner_connection
    target = owner_connection(vault, uid, cid)
    if target is None or target['tandoor_url'] != origin:
        raise FlowError('source_edit_stale', 409)
    return target


SETUP_LIFETIME_SECONDS = 60 * 60


class FlowError(Exception):
    def __init__(self, key, status=400):
        self.key, self.status = key, status
        super().__init__(key)


class TandoorListAccessError(FlowError):
    """The shopping-list collection rejected authentication or authorization."""


def credential_sources(vault, uid, origin, service):
    """Return display-only, owner-qualified choices, grouping identical secrets.

    Equality is checked only in server memory. Neither the credential values nor
    a fingerprint of them may become part of the rendered choice or its ID.
    """
    from .lifecycle import owner_connections
    fields = ('tandoor_token',) if service == 'tandoor' else ('bring_email', 'bring_password')
    seen, choices = set(), []
    for document in owner_connections(vault, uid):
        if document.get('superseded_by') or document['tandoor_url'] != origin:
            continue
        credentials = tuple(document.get(key) for key in fields)
        if not all(isinstance(value, str) and value for value in credentials) or credentials in seen:
            continue
        seen.add(credentials)
        choices.append({'id': document['connection_id'],
                        'account': origin if service == 'tandoor' else document['bring_email'],
                        'source': document.get('bring_list_name') or document['bring_list_uuid']})
    return choices


def reused_credentials(vault, uid, origin, cid, service):
    """Resolve a posted reference under the owner lock; never trust account labels."""
    from .lifecycle import owner_connection
    try:
        document = owner_connection(vault, uid, cid)
    except ValueError:
        document = None
    if (document is None or document.get('superseded_by') or
            document['user_id'] != uid or document['tandoor_url'] != origin):
        raise FlowError('credential_source_stale', 409)
    fields = {'token': 'tandoor_token'} if service == 'tandoor' else {
        'email': 'bring_email', 'password': 'bring_password'}
    if not all(isinstance(document.get(key), str) and document[key] for key in fields.values()):
        raise FlowError('credential_source_stale', 409)
    return {key: document[value] for key, value in fields.items()}


def check_credential_refs(vault, uid, origin, draft):
    for service, cid in draft.get('credential_refs', {}).items():
        credentials = reused_credentials(vault, uid, origin, cid, service)
        if any(draft.get(key) != value for key, value in credentials.items()):
            raise FlowError('credential_source_stale', 409)


class SetupStore:
    """Memory-only ciphertext, bounded by count, size and absolute lifetime.

    Drafts are keyed by user and bound to an HMAC of the current session.
    They are never visible to the synchronization worker or written to SQLite.
    """
    lifetime = SETUP_LIFETIME_SECONDS
    capacity = 100
    max_size = 1024 * 1024

    def __init__(self, cipher):
        self.cipher = cipher
        self.records = {}

    def purge(self):
        now = time.monotonic()
        self.records = {uid: value for uid, value in self.records.items() if value[0] > now}

    def get(self, uid, binding):
        self.purge()
        record = self.records.get(uid)
        if record is None or not hmac.compare_digest(record[1], binding):
            return None
        return json.loads(self.cipher.decrypt(record[2]))

    def put(self, uid, binding, draft):
        self.purge()
        if uid not in self.records and len(self.records) >= self.capacity:
            raise FlowError("setup_busy", 503)
        if draft.get("deadline", 0) <= time.monotonic():
            self.discard(uid)
            raise FlowError("setup_expired", 409)
        raw = json.dumps(draft, ensure_ascii=False, separators=(",", ":")).encode()
        if len(raw) > self.max_size:
            raise FlowError("setup_too_large")
        existing = self.records.get(uid)
        expires = min(draft["deadline"], existing[0] if existing and existing[1] == binding
                      else time.monotonic() + self.lifetime)
        self.records[uid] = (expires, binding, self.cipher.encrypt(raw))

    def start(self, uid, binding):
        # A restart starts a new lifetime and deliberately discards any old draft.
        self.records.pop(uid, None)
        draft = {"step": "tandoor", "revision": secrets.token_urlsafe(24), "deadline": time.monotonic() + self.lifetime,
                 "connection_id": str(uuid.uuid4())}
        self.put(uid, binding, draft)
        return draft

    def require(self, uid, binding, revision):
        draft = self.get(uid, binding)
        if draft is None:
            raise FlowError("setup_expired", 409)
        if not hmac.compare_digest(draft["revision"].encode(), str(revision).encode()):
            raise FlowError("setup_changed", 409)
        return draft

    def discard(self, uid):
        self.records.pop(uid, None)


def configuration(origin, draft, *, selected=False):
    return Config(tandoor_url=origin, tandoor_token=draft["token"],
                  bring_email=draft.get("email", "pending@example.invalid"),
                  bring_password=draft.get("password", "pending"),
                  bring_list_uuid=draft.get("bring_uuid", "") if selected else "",
                  bring_account_uuid=draft.get("bring_account_uuid"))


async def tandoor_lists(session, config):
    """Read every list page without forwarding the token off the list endpoint."""
    endpoint = config.tandoor_url + "/api/shopping-list/"
    url, seen, result, identifiers = endpoint + "?page_size=200", set(), [], set()
    expected = urlsplit(endpoint)
    count = None
    while url:
        target = urlsplit(url)
        if (not same_endpoint(target, expected)
                or target.fragment or url in seen or len(seen) >= 20):
            raise FlowError("lists_unavailable", 503)
        seen.add(url)
        async with session.get(url, headers={"Authorization": f"Bearer {config.tandoor_token}",
                               "Accept": "application/json", **IDENTITY_ENCODING}, allow_redirects=False, auto_decompress=False) as response:
            if response.status != 200:
                error = TandoorListAccessError if response.status in (401, 403) else FlowError
                raise error("token_failed")
            try:
                payload = await json_body(response)
            except UpstreamBodyError:
                raise FlowError("lists_unavailable", 503) from None
        if isinstance(payload, list) and len(seen) == 1:
            rows, following = payload, None
        elif isinstance(payload, dict) and isinstance(payload.get("results"), list):
            rows, following = payload["results"], payload.get("next")
            current_count = payload.get("count")
            if (type(current_count) is not int or not 0 <= current_count <= MAX_LISTS or
                    (count is not None and current_count != count)):
                raise FlowError("lists_unavailable", 503)
            count = current_count
        else:
            raise FlowError("lists_unavailable", 503)
        if len(result) + len(rows) > MAX_LISTS or (following is not None and not isinstance(following, str)):
            raise FlowError("lists_unavailable", 503)
        for row in rows:
            if (not isinstance(row, dict) or type(row.get("id")) is not int or row["id"] < 1
                    or not isinstance(row.get("name"), str) or row["id"] in identifiers):
                raise FlowError("lists_unavailable", 503)
            identifiers.add(row["id"])
            result.append({"id": row["id"], "name": row["name"]})
        url = urljoin(url, following) if following else None
    if count is not None and count != len(result):
        raise FlowError("lists_unavailable", 503)
    return result


def validate_bring_lists(rows):
    if not isinstance(rows, list) or len(rows) > MAX_LISTS:
        raise FlowError("bring_unavailable", 503)
    seen = set()
    for row in rows:
        if (not isinstance(row, dict) or not isinstance(row.get("uuid"), str) or
                not row["uuid"] or len(row["uuid"]) > 200 or row["uuid"] in seen or
                not isinstance(row.get("name"), str)):
            raise FlowError("bring_unavailable", 503)
        seen.add(row["uuid"])
    return rows


async def discover(session, origin, uid, draft):
    account = draft.get('connection', {}).get('bring_account_uuid') if draft.get('editing') else None
    cfg = configuration(origin, {**draft, 'bring_account_uuid': account})
    cfg.validate(require_list=False)
    if await TandoorClient(session, cfg).current_user_id() != uid:
        raise FlowError("token_owner")
    sources = await tandoor_lists(session, cfg)
    targets = validate_bring_lists(await BringClient(session, cfg).lists())
    return sources, targets


def parse_auto_delete(form, *, previous=False):
    enabled = form.getall('auto_tandoor_delete', [])
    consent = form.getall('deletion_consent', [])
    if enabled not in ([], ['yes']) or consent not in ([], ['yes']):
        raise FlowError('form_invalid')
    if enabled and not previous and consent != ['yes']:
        raise FlowError('deletion_consent_required')
    return bool(enabled)


def parse_source_form(form):
    raw = form.getall('list_id', [])
    flags = form.getall('include_unassigned', [])
    if (len(raw) > MAX_SOURCES or flags not in ([], ['yes']) or
            any(not isinstance(value, str) or not re.fullmatch(r'[1-9][0-9]{0,18}', value) or
                int(value) > MAX_ID for value in raw)):
        raise FlowError('list_invalid')
    try:
        return SourceSelection(tuple(int(value) for value in raw), bool(flags))
    except ValueError:
        raise FlowError('list_invalid') from None


def setup_document(origin, uid, draft):
    """Server-selected identity persists from preview through creation/reconfiguration."""
    selection = selection_for(draft)
    if draft.get('editing'):
        document = deepcopy(draft['connection'])
    else:
        document = {'schema': 2, 'user_id': uid, 'tandoor_url': origin, 'tandoor_token': draft['token'],
            'bring_email': draft['email'], 'bring_password': draft['password'],
            'bring_list_uuid': draft['bring_uuid'], 'mode': draft['mode'], 'links': {},
            'last_error': '', 'last_success': None, 'connection_id': draft.get('connection_id', '')}
    document.pop('auto_tandoor_delete', None)
    if draft.get('auto_tandoor_delete'):
        document['auto_tandoor_delete'] = True
    # All new setups are modern. Editing retains any deployed legacy UUID anchor.
    document.update(source_selection=selection.document(), source_selection_active=True, source_sync_pending=True)
    if not draft.get('editing'):
        document['source_config_revision'] = 1
        if identity := draft.get('preview', {}).get('bring_account_uuid'):
            document['bring_account_uuid'] = identity
    if draft.get('replacing'):
        document['replacement'] = {'predecessor': draft['replacing'],
                                   'excluded_entry_ids': draft['excluded_entry_ids']}
    return document


async def build_preview(session, origin, uid, draft):
    """Read both lists and fingerprint the full relevant snapshot. Never write remotely."""
    account = draft.get('connection', {}).get('bring_account_uuid') if draft.get('editing') else None
    cfg = configuration(origin, {**draft, 'bring_account_uuid': account}, selected=True)
    cfg.validate()
    source = TandoorClient(session, cfg)
    if await source.current_user_id() != uid:
        raise FlowError("token_owner")
    sources = await tandoor_lists(session, cfg)
    target = BringClient(session, cfg)
    targets = validate_bring_lists(await target.lists())
    chosen_target = next((x for x in targets if x["uuid"] == draft["bring_uuid"]), None)
    selection = selection_for(draft)
    source_names = {str(x['id']): x['name'] for x in sources if x['id'] in selection.list_ids}
    if len(source_names) != len(selection.list_ids) or chosen_target is None:
        raise FlowError("selection_stale", 409)
    rows = await source.entries()
    selected = select_entries(rows, selection, user_id=uid, mode=draft['mode'])
    response = await target._call(target.api.get_list, cfg.bring_list_uuid)
    if response.uuid != cfg.bring_list_uuid:
        raise BridgeError("Unexpected Bring list in preview")
    current = bring_snapshot(response)
    account = account_uuid(target.api.uuid)
    scope = setup_document(origin, uid, {**draft, 'preview': {'bring_account_uuid': account}})
    selected = {k: v for k, v in selected.items() if k not in scope.get('replacement', {}).get('excluded_entry_ids', [])}
    links = scope['links']
    observations = tracked_membership(rows, selection, links, user_id=uid, mode=draft['mode'])
    outside = {key: {'state': state, 'name': links[key]['t']['name']}
               for key, state in observations.items() if state != 'selected'}
    tracked_reviews = {key: {'state': 'conflict', 'name': links[key]['t']['name']}
        for key, value in selected.items() if key in links and (links[key].get('notice') or
        (value != links[key]['t'] and current.get(source_item_uuid(scope, key)) != links[key]['b'] and
         current.get(source_item_uuid(scope, key)) != expected(value)))}
    eligible = [value for value in selected.values() if not value["checked"]]
    conflicts = {key: {'t': value, 'b': current[source_item_uuid(scope, key)]} for key, value in selected.items()
                 if key not in links and source_item_uuid(scope, key) in current and
                 current[source_item_uuid(scope, key)] != expected(value)}
    if len(conflicts) > 100:
        raise FlowError('reconciliation_too_large', 409)
    equivalent = sum(source_item_uuid(scope, key) in current and current[source_item_uuid(scope, key)] == expected(value)
                     for key, value in selected.items())
    additions = [value for key, value in selected.items() if key not in links and not value['checked'] and
                 source_item_uuid(scope, key) not in current]
    fingerprint = hashlib.sha256(json.dumps({'source_selection': selection.document(), 'source_names': source_names,
        'connection': activation_state(scope),
        'previous_connection': activation_state(draft['connection']) if draft.get('editing') else None,
        'target': chosen_target, 'bring_account_uuid': account, 'mode': draft['mode'], 'items': selected,
        'outside': outside, 'bring': current}, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return {"conflicts": conflicts, "equivalent": equivalent, "fingerprint": fingerprint,
            "bring_account_uuid": account,
            'selected_ids': sorted(selected, key=int),
            'source_selection': selection.document(), 'source_names': source_names, 'outside': outside,
            'tracked_reviews': tracked_reviews,
            'previous_selection': selection_for(draft['connection']).document() if draft.get('editing') else None,
            "tandoor_name": ', '.join(source_names.values()), "bring_name": chosen_target["name"],
            "eligible": len(eligible), "additions": len(additions), "names": [x["name"] for x in additions[:100]],
            "truncated": len(additions) > 100}
