"""Bounded encrypted observations, never synchronization authority.

Only allowlisted codes cross the operator-log boundary. Article snapshots stay
inside the encrypted connection and its existing authenticated detail view.
"""
import json
import logging
import math
import time

MAX_EVENTS = 300
MAX_AGE = 14 * 86400
MAX_EVENT_BYTES = 1024
REASONS = frozenset({'source_not_visible', 'source_reappeared', 'source_out_of_scope',
    'conditions_changed', 'configuration_changed', 'mode_disabled', 'checks_failed',
    'ownership_conflict', 'remote_read_error', 'access_denied', 'internal_error',
    'storage_unavailable', 'work_limit', 'ledger_capacity', 'activation_capacity', 'attempted', 'verified', 'uncertain', 'recovered'})
EVENTS = frozenset({'candidate_started', 'candidate_cancelled', 'removal_attempted',
    'removal_verified', 'removal_uncertain', 'operation_uncertain', 'sync_failed', 'sync_recovered',
    'connection_paused', 'worker_limited', 'diagnostics_unavailable', 'web_failed', 'resolution_attempted',
    'resolution_verified', 'recovery_verified', 'reconciliation_renewed'})
LOG = logging.getLogger('selfservice.diagnostics')


def utc(value):
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(value))


def _timestamp(value):
    return type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 253402300799


def validate_history(rows):
    if type(rows) is not list or len(rows) > MAX_EVENTS:
        raise ValueError('Invalid activity history')
    for row in rows:
        if (type(row) is not dict or not {'at', 'event', 'reason'} <= set(row) or
                not set(row) <= {'at', 'event', 'reason', 'name', 'entry_id', 'since'} or
                not _timestamp(row['at']) or type(row['event']) is not str or row['event'] not in EVENTS or
                type(row['reason']) is not str or row['reason'] not in REASONS or
                ('name' in row and (type(row['name']) is not str or len(row['name']) > 128)) or
                ('entry_id' in row and (type(row['entry_id']) is not str or not row['entry_id'].isascii() or
                 not row['entry_id'].isdecimal() or not 0 < len(row['entry_id']) <= 20)) or
                ('since' in row and not _timestamp(row['since'])) or
                len(json.dumps(row, ensure_ascii=False).encode()) > MAX_EVENT_BYTES):
            raise ValueError('Invalid activity event')


def recent(rows, now=None):
    now = time.time() if now is None else now
    return [row for row in rows if now - MAX_AGE < row['at'] <= now][-MAX_EVENTS:]


def observation(document, code, reason, key=None, *, at=None, since=None):
    row = {'at': time.time() if at is None else at, 'event': code, 'reason': reason}
    if key is not None:
        link = document.get('links', {}).get(key, {})
        name = link.get('t', {}).get('name')
        if isinstance(name, str):
            row['name'] = name[:128]
        if isinstance(key, str) and key.isascii() and key.isdecimal() and 0 < len(key) <= 20:
            row['entry_id'] = key
        since = link.get('deletion_candidate', {}).get('since', since)
    if since is not None:
        row['since'] = since
    validate_history([row])
    return row


def update_history(before, after, extra=(), *, failure_reason='checks_failed'):
    """Called inside the existing Vault write transaction. No remote authority."""
    now = time.time()
    rows = recent(before.get('activity', []), now)
    events = []
    for key, link in before.get('links', {}).items():
        old = link.get('deletion_candidate')
        new_link = after.get('links', {}).get(key, {})
        new = new_link.get('deletion_candidate')
        if old and not link.get('resolved') and (old != new or new_link.get('resolved')) and key in after['links']:
            reason = ('mode_disabled' if not after.get('auto_tandoor_delete') else
                'configuration_changed' if before.get('source_config_revision') != after.get('source_config_revision') else
                'checks_failed' if after.get('last_error') in ('sync_failed', 'ownership_conflict') or after.get('pause_reason') else
                'source_out_of_scope' if new_link.get('source_state') in ('outside_sources', 'owner_out_of_scope') else
                'source_reappeared' if not new_link.get('source_state') else 'conditions_changed')
            events.append(observation(before, 'candidate_cancelled', reason, key, at=now))
    for key, link in after.get('links', {}).items():
        new = link.get('deletion_candidate')
        if new and not link.get('resolved') and before.get('links', {}).get(key, {}).get('deletion_candidate') != new:
            events.append(observation(after, 'candidate_started', 'source_not_visible', key, at=now))
    old_error, new_error = before.get('last_error'), after.get('last_error')
    failures = ('sync_failed', 'ownership_conflict')
    if new_error in failures and new_error != old_error:
        events.append(observation(after, 'sync_failed', failure_reason, at=now))
    elif old_error in failures and not new_error and not after.get('pause_reason'):
        events.append(observation(after, 'sync_recovered', 'recovered', at=now))
    if after.get('pause_reason') and after.get('pause_reason') != before.get('pause_reason'):
        events.append(observation(after, 'connection_paused', 'ownership_conflict', at=now))
    events.extend(observation(before, code, reason, key, at=now) for code, reason, key in extra)
    if rows or events or 'activity' in before:
        after['activity'] = (rows + events)[-MAX_EVENTS:]
    else:
        after.pop('activity', None)
    return events


def operator_event(code, reason, *, at=None):
    """No identifiers, content, exception text/type, URL or arbitrary fields."""
    try:
        if code not in EVENTS or reason not in REASONS:
            return
        payload = {'at': utc(time.time() if at is None else at), 'event': code, 'reason': reason}
        level = logging.WARNING if code in ('sync_failed', 'removal_uncertain', 'operation_uncertain', 'diagnostics_unavailable', 'web_failed') else logging.INFO
        LOG.log(level, json.dumps(payload, separators=(',', ':')))
    except Exception:
        pass  # Logging can neither authorize a write nor change its outcome.


class OperatorFilter(logging.Filter):
    def filter(self, record):
        try:
            if record.name != LOG.name or record.args or record.exc_info or record.stack_info:
                return False
            if type(record.msg) is not str or len(record.msg) > 200:
                return False
            row = json.loads(record.msg)
            return (set(row) == {'at', 'event', 'reason'} and row['event'] in EVENTS and row['reason'] in REASONS and
                    time.strftime('%Y-%m-%dT%H:%M:%SZ', time.strptime(row['at'], '%Y-%m-%dT%H:%M:%SZ')) == row['at'])
        except Exception:
            return False


def configure_logging():
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter('%(message)s'))
    handler.addFilter(OperatorFilter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO)
    logging.raiseExceptions = False
