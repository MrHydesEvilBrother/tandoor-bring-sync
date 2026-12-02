"""Connection documents and local ownership rules; no network operations."""
import math
import re
from urllib.parse import urlsplit
from uuid import UUID

from .sources import MAX_ID, positive_id, selection_for


MAX_REPLACEMENT_EXCLUSIONS = 10000
CREDENTIAL_FIELDS = ('tandoor_token', 'bring_email', 'bring_password')


DETAIL_PROBE_DELAYS = (120, 240, 480, 960, 1920, 3840, 7680, 15360, 30720)
DETAIL_PROBE_WINDOW = 24 * 60 * 60


class ConnectionConflict(RuntimeError):
    """Safe translation key only; never include another owner's identifiers."""

    def __init__(self, key):
        self.key = key
        super().__init__(key)


def user_id(value):
    if type(value) is not int or not 0 < value <= 9223372036854775807:
        raise ValueError('Invalid connection owner')
    return value


def connection_id(value):
    if not isinstance(value, str) or str(UUID(value)) != value:
        raise ValueError('Invalid connection identifier')
    return value


def origin_key(value):
    if not isinstance(value, str):
        raise ValueError('Invalid connection origin')
    url = urlsplit(value)
    if (url.scheme not in ('https', 'http') or not url.hostname or url.path or url.query or
            url.fragment or url.username or url.password):
        raise ValueError('Invalid connection origin')
    # Deployment validation still requires HTTPS. HTTP supports offline fixtures.
    return url.scheme, url.hostname.lower(), url.port or (443 if url.scheme == 'https' else 80)


def destination_key(value):
    if not isinstance(value, str) or not value or value != value.strip() or len(value) > 200:
        raise ValueError('Invalid destination identifier')
    try:
        return str(UUID(value))
    except ValueError:
        return value  # Some upstream/test identifiers are opaque rather than UUID syntax.


def timestamp(value):
    return value is None or (type(value) in (int, float) and math.isfinite(value) and value >= 0)


def valid_detail_probe(probe):
    if not isinstance(probe, dict) or probe.get('checked_at') is None or not timestamp(probe['checked_at']):
        return False
    delay = probe.get('delay')
    if set(probe) == {'checked_at', 'delay'}:
        return type(delay) is int and delay in (120, 240, 480, 900)
    since = probe.get('missing_since')
    return (set(probe) == {'missing_since', 'checked_at', 'delay'} and since is not None and
            timestamp(since) and since <= probe['checked_at'] and
            (delay is None or (type(delay) is int and delay in DETAIL_PROBE_DELAYS)))


def review_state(document):
    """Ignore only known bookkeeping; new/unknown safety state stays bound by default.

    Row revisions still protect the final transaction. These fields do not change
    the reviewed configuration, baselines, approvals or pending deletion evidence.
    """
    return {key: value for key, value in document.items()
            if key not in ('revision', 'last_success', 'source_sync_pending', 'activity', 'detail_probe_backoff')}


def activation_state(document):
    """Bind activation to safety state while ignoring routine worker status."""
    state = review_state(document)
    if state.get('last_error') in (None, '', 'sync_failed', 'sync_warning'):
        state.pop('last_error', None)
    return state


def validate_document(data, *, schema, legacy_superseded=False):
    if not isinstance(data, dict) or type(data.get('schema')) is not int or data['schema'] != schema:
        raise ValueError('Unexpected encrypted document schema')
    if 'activity' in data:
        from .diagnostics import validate_history
        validate_history(data['activity'])
    user_id(data.get('user_id'))
    origin_key(data.get('tandoor_url'))
    if 'superseded_by' in data:
        connection_id(data['superseded_by'])
        if schema != 2 or data['superseded_by'] == data.get('connection_id'):
            raise ValueError('Invalid successor')
    if 'replacement' in data:
        replacement = data['replacement']
        if type(replacement) is not dict or set(replacement) != {'predecessor', 'excluded_entry_ids'}:
            raise ValueError('Invalid replacement')
        connection_id(replacement['predecessor'])
        keys = replacement['excluded_entry_ids']
        if (schema != 2 or replacement['predecessor'] == data.get('connection_id') or
                'source_selection' not in data or 'list_id' in data or
                type(keys) is not list or len(keys) > MAX_REPLACEMENT_EXCLUSIONS or
                any(type(k) is not str or not k.isascii() or not k.isdecimal() or
                    str(int(k)) != k or not 0 < int(k) <= 9223372036854775807 for k in keys) or
                keys != sorted(set(keys), key=int) or set(keys) & set(data.get('links', {}))):
            raise ValueError('Invalid replacement exclusions')
    expanded = 'source_selection' in data
    if data.get('mode') not in ('own', 'shared'):
        raise ValueError('Invalid connection source or scope')
    if not expanded or 'list_id' in data:
        if type(data.get('list_id')) is not int or data['list_id'] < 1:
            raise ValueError('Invalid connection source or scope')
    if expanded:
        if 'list_id' in data:
            positive_id(data['list_id'])
        if schema != 2 or selection_for(data).document() != data['source_selection']:
            raise ValueError('Expanded sources require a normalized schema-2 selection')
    if 'source_selection_active' in data and (not expanded or data['source_selection_active'] is not True):
        raise ValueError('Invalid source activation')
    if 'source_sync_pending' in data and (not expanded or data.get('source_selection_active') is not True or
                                          data['source_sync_pending'] is not True):
        raise ValueError('Invalid source synchronization status')
    if 'source_config_revision' in data and (not expanded or type(data['source_config_revision']) is not int or
                                             not 0 < data['source_config_revision'] <= 9223372036854775807):
        raise ValueError('Invalid source configuration revision')
    if 'source_names' in data:
        names = data['source_names']
        selected = {str(value) for value in selection_for(data).list_ids}
        if (not isinstance(names, dict) or not set(names) <= selected or
                any(not isinstance(value, str) or len(value) > 1000 for value in names.values())):
            raise ValueError('Invalid source labels')
    if 'independent_active' in data and (schema != 2 or data['independent_active'] is not True):
        raise ValueError('Invalid independent activation')
    if 'auto_tandoor_delete' in data and (not expanded or data['auto_tandoor_delete'] is not True):
        raise ValueError('Invalid automatic deletion preference')
    destination_key(data.get('bring_list_uuid'))
    present = set(CREDENTIAL_FIELDS) & data.keys()
    if not (data.get('superseded_by') and not present):
        if data.get('superseded_by') and not legacy_superseded:
            raise ValueError('Superseded connection has credentials')
        for field, limit in zip(CREDENTIAL_FIELDS, (4096, 320, 4096)):
            value = data.get(field)
            if not isinstance(value, str) or not value.strip() or len(value) > limit:
                raise ValueError('Invalid encrypted credentials')
        if any(c in data['tandoor_token'] for c in '\r\n'):
            raise ValueError('Invalid encrypted token')
    if 'bring_account_uuid' in data:
        if schema != 2 or UUID(connection_id(data['bring_account_uuid'])).int == 0:
            raise ValueError('Invalid Bring account identity')
    generation = data.get('credential_generation')
    if 'credential_generation' in data and (schema != 2 or 'bring_account_uuid' not in data or
            type(generation) is not int or not 0 < generation <= MAX_ID):
        raise ValueError('Invalid credential generation')
    if 'credential_recovery' in data:
        from .ledger import MAX_CLAIMS
        recovery = data['credential_recovery']
        if (generation is None or type(recovery) is not dict or set(recovery) != {'configuration', 'operations'} or
                (not isinstance(recovery['configuration'], str) or not re.fullmatch(r'[0-9a-f]{64}', recovery['configuration'])) or type(recovery['operations']) is not dict or
                not 1 <= len(recovery['operations']) <= MAX_CLAIMS):
            raise ValueError('Invalid credential recovery')
        for key, operation_id in recovery['operations'].items():
            if not isinstance(key, str) or not key.isascii() or not key.isdecimal() or len(key) > 19 or str(int(key)) != key:
                raise ValueError('Invalid credential recovery entry')
            positive_id(int(key))
            connection_id(operation_id)
    for field in ('last_error', 'pause_reason', 'tandoor_list_name', 'bring_list_name'):
        if field in data and not isinstance(data[field], str):
            raise ValueError('Invalid connection status or label')
    if not timestamp(data.get('last_success')):
        raise ValueError('Invalid synchronization timestamp')
    if 'warnings' in data and (not isinstance(data['warnings'], list) or
                               any(not isinstance(x, str) for x in data['warnings'])):
        raise ValueError('Invalid connection warnings')
    links = data.get('links')
    if not isinstance(links, dict):
        raise ValueError('Invalid item mappings')
    if 'item_targets' in data:
        from .ledger import MAX_CLAIMS
        targets = data['item_targets']
        if schema != 2 or type(targets) is not dict or not 0 < len(targets) <= MAX_CLAIMS:
            raise ValueError('Invalid live target assignments')
        for key, target in targets.items():
            if type(key) is not str or not key.isascii() or not key.isdecimal() or str(int(key)) != key:
                raise ValueError('Invalid live target entry')
            positive_id(int(key))
            connection_id(target)
        if len(set(targets.values())) != len(targets):
            raise ValueError('Duplicate live target assignments')
    if 'detail_probe_backoff' in data:
        from .ledger import MAX_CLAIMS
        probes = data['detail_probe_backoff']
        if (not isinstance(probes, dict) or len(probes) > MAX_CLAIMS or
                any(not isinstance(key, str) or not 0 < len(key) <= 19 or
                    not key.isascii() or not key.isdecimal() or not 0 < int(key) <= MAX_ID or
                    not valid_detail_probe(probe)
                    for key, probe in probes.items())):
            raise ValueError('Invalid detail probe backoff')
    for entry_id, link in links.items():
        if (not isinstance(entry_id, str) or not entry_id.isascii() or not entry_id.isdecimal() or
                int(entry_id) < 1 or not isinstance(link, dict)):
            raise ValueError('Invalid mapped entry')
        t, b = link.get('t'), link.get('b')
        if (not isinstance(t, dict) or not isinstance(b, dict) or type(t.get('checked')) is not bool or
                b.get('status') not in ('purchase', 'recently') or
                any(not isinstance(s.get(k), str) for s in (t, b) for k in ('name', 'spec')) or
                type(link.get('missing', 0)) is not int or link.get('missing', 0) < 0 or
                not timestamp(link.get('missing_since')) or
                ('notice' in link and not isinstance(link['notice'], str))):
            raise ValueError('Invalid synchronization baseline')
        if 'suppression' in link:
            from .reactivation import validate_suppression
            if schema != 2 or not (link.get('resolved') or link.get('review_reason') == 'bring_missing'):
                raise ValueError('Invalid suppressed mapping')
            validate_suppression(link['suppression'])
        if 'deletion_candidate' in link:
            candidate = link['deletion_candidate']
            if (not expanded or not isinstance(candidate, dict) or set(candidate) != {'since', 'configuration'} or
                    candidate['since'] is None or not timestamp(candidate['since']) or
                    not isinstance(candidate['configuration'], str) or len(candidate['configuration']) != 64):
                raise ValueError('Invalid deletion candidate')
        if 'source_state' in link and link['source_state'] not in ('outside_sources', 'owner_out_of_scope', 'unobserved'):
            raise ValueError('Invalid source observation')
        if 'review_reason' in link and link['review_reason'] != 'bring_missing':
            raise ValueError('Invalid remote observation')
        if 'resolved' in link:
            from .identity import source_item_uuid
            value = link['resolved']
            if (not expanded or not isinstance(value, dict) or
                    set(value) != {'owner', 'connection_id', 'entry_id', 'bring_uuid', 'generation', 'at', 'evidence'} or
                    type(value['owner']) is not int or value['owner'] != data['user_id'] or
                    value['connection_id'] != data.get('connection_id') or
                    value['entry_id'] != entry_id or value['bring_uuid'] != source_item_uuid(data, entry_id) or
                    type(value['generation']) is not int or value['generation'] < 0 or
                    not timestamp(value['at']) or value['at'] is None or not isinstance(value['evidence'], dict) or
                    value['evidence'].get('eligible') is not True):
                raise ValueError('Invalid resolved identity')
        if 'resolved_visible' in link and ('resolved' not in link or type(link['resolved_visible']) is not bool):
            raise ValueError('Invalid resolved visibility')
    if schema == 2:
        connection_id(data.get('connection_id'))
        if type(data.get('revision')) is not int or data['revision'] < 0:
            raise ValueError('Invalid connection revision')
    elif 'connection_id' in data or 'revision' in data:
        raise ValueError('Unexpected legacy metadata')
    from .reconciliation import validate_pending
    validate_pending(data, schema)


def collision(candidate, others):
    """Global destination UUID ownership is independent of Bring account/email."""
    origin = origin_key(candidate['tandoor_url'])
    selection = selection_for(candidate)
    by_id = {d['connection_id']: d for d in others if 'connection_id' in d}
    for other in others:
        if other.get('superseded_by'):
            if destination_key(candidate['bring_list_uuid']) == destination_key(other['bring_list_uuid']):
                # Only an explicitly related successor can share this reservation.
                predecessor = candidate.get('replacement', {}).get('predecessor')
                cursor, seen = other['connection_id'], set()
                while cursor != predecessor and cursor not in seen:
                    seen.add(cursor)
                    cursor = by_id.get(cursor, {}).get('superseded_by')
                if other['user_id'] != candidate['user_id'] or not predecessor or cursor != predecessor:
                    return 'destination_in_use'
            continue
        same_origin = origin_key(other['tandoor_url']) == origin
        other_selection = selection_for(other)
        common_source = (bool(set(selection.list_ids) & set(other_selection.list_ids)) or
                         selection.include_unassigned and other_selection.include_unassigned)
        if same_origin and common_source:
            if other['user_id'] == candidate['user_id']:
                return 'duplicate_source'
            if 'shared' in (candidate['mode'], other['mode']):
                return 'list_in_use'
        if destination_key(candidate['bring_list_uuid']) == destination_key(other['bring_list_uuid']):
            return 'destination_in_use'
        if (origin_key(candidate['tandoor_url']) == origin_key(other['tandoor_url']) and
                set(candidate.get('links', {})) & set(other.get('links', {}))):
            return 'entry_in_use'
        if (same_origin and ('source_selection' in candidate or 'source_selection' in other) and
                not (candidate.get('independent_active') or other.get('independent_active'))):
            # Different named lists can contain the same entry before links exist.
            # Unreviewed compatibility records have no B2 activation evidence.
            return 'source_overlap_unverified'
    return ''


def pause_reason(candidate, documents):
    if candidate.get('superseded_by'):
        return 'replacement_superseded'
    peers = [p for p in documents if p['user_id'] == candidate['user_id'] and not p.get('superseded_by')]
    if len(peers) > 1 and not all(p.get('independent_active') for p in peers):
        return 'phase_a_multiple'
    if 'source_selection' in candidate and candidate.get('source_selection_active') is not True:
        return 'source_selection_pending'
    return collision(candidate, [p for p in documents if p['connection_id'] != candidate['connection_id']])


def paused_connections(documents):
    """Keep legacy collisions intact but never let conflicting workers write."""
    return {p['connection_id']: reason for p in documents
            if (reason := pause_reason(p, documents))}

