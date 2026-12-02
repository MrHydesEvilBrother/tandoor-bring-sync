"""Source evidence for an item whose Bring! counterpart has disappeared."""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import re
from unicodedata import normalize

from .sources import entry_membership, positive_id

BLOCKERS = {'target_present', 'name_collision', 'source_identity', 'capacity', 'ownership_conflict', 'target_name'}
_BINDING = re.compile(r'[0-9a-f]{64}\Z')


def suppressed(link):
    return bool(link.get('resolved') or link.get('suppression') or
                link.get('review_reason') == 'bring_missing')


def has_warning(link):
    if suppressed(link):
        return bool(link.get('suppression', {}).get('blocked') or
                    (not link.get('resolved') and link.get('notice')))
    return bool(link.get('notice') or link.get('source_state'))


def _amount(value):
    if type(value) not in (int, float, str) or len(str(value)) > 100:
        raise ValueError('Invalid shopping amount')
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise ValueError('Invalid shopping amount') from None
    digits = number.as_tuple()
    if not number.is_finite() or len(digits.digits) > 64 or abs(digits.exponent) > 64:
        raise ValueError('Invalid shopping amount')
    if number == 0:
        return '0'
    rendered = format(number, 'f')
    return rendered.rstrip('0').rstrip('.') if '.' in rendered else rendered


def _text(value):
    if type(value) is not str or len(value) > 1000:
        raise ValueError('Invalid shopping text')
    return normalize('NFC', value.strip())


def _created_at(value):
    if value is None:
        return None
    if type(value) is not str or len(value) > 40:
        raise ValueError('Invalid creation time')
    instant = datetime.fromisoformat(value)
    if instant.tzinfo is None:
        raise ValueError('Invalid creation time')
    return instant.astimezone(timezone.utc).isoformat()


def source_evidence(row):
    """Preserve numeric amount and visible unit independently of Bring! spec."""
    _, creator, sources = entry_membership(row)
    try:
        name = _text(row['food']['name'])
        unit = _text(row['unit']['name']) if row.get('unit') is not None else ''
        if not name or type(row.get('checked')) is not bool:
            return None
        return {'name': name, 'amount': _amount(row['amount']), 'unit': unit,
                'checked': row['checked'], 'creator': creator, 'sources': sorted(sources),
                'created_at': _created_at(row.get('created_at'))}
    except (ValueError, TypeError, KeyError, OverflowError):
        return None


def validate_source(value):
    if (type(value) is not dict or set(value) !=
            {'name', 'amount', 'unit', 'checked', 'creator', 'sources', 'created_at'} or
            not value['name'] or _text(value['name']) != value['name'] or
            _text(value['unit']) != value['unit'] or type(value['amount']) is not str or
            _amount(value['amount']) != value['amount'] or type(value['checked']) is not bool or
            _created_at(value['created_at']) != value['created_at'] or
            type(value['sources']) is not list or len(value['sources']) > 2000):
        raise ValueError('Invalid reactivation source')
    positive_id(value['creator'])
    sources = [positive_id(source) for source in value['sources']]
    if sources != sorted(set(sources)):
        raise ValueError('Invalid reactivation membership')


def validate_suppression(state):
    if (type(state) is not dict or set(state) != {'configuration', 'baseline', 'seen_checked', 'blocked', 'reseed'} or
            type(state['configuration']) is not str or not _BINDING.fullmatch(state['configuration']) or
            type(state['seen_checked']) is not bool or type(state['reseed']) is not bool or state['blocked'] not in BLOCKERS | {None} or
            (state['baseline'] is None and state['seen_checked'])):
        raise ValueError('Invalid reactivation baseline')
    if state['baseline'] is not None:
        validate_source(state['baseline'])
        if state['baseline']['checked'] and not state['seen_checked']:
            raise ValueError('Invalid checked baseline')


def same_identity(first, second):
    return all(first[field] == second[field] for field in ('creator', 'created_at'))


def qualifies(state, current):
    baseline = state['baseline']
    return (not state['reseed'] and baseline is not None and current is not None and not current['checked'] and
            same_identity(baseline, current) and baseline['sources'] == current['sources'] and
            (state['seen_checked'] or
             any(baseline[field] != current[field] for field in ('name', 'amount', 'unit'))))


def manual_source_eligible(link, source):
    state = link.get('suppression', {})
    baseline = state.get('baseline')
    return (source is not None and not source['checked'] and state.get('blocked') != 'source_identity'
            and (baseline is None or same_identity(baseline, source)))


def observe(state, configuration, source, *, target_present, scope_exit):
    """Update the evidence without treating this observation as a shopping action."""
    if state is None:
        state = {'configuration': configuration, 'baseline': None, 'seen_checked': False,
                 'blocked': None, 'reseed': False}
    else:
        state = state.copy()
    baseline = state['baseline']
    if source is not None and baseline is not None and not same_identity(baseline, source):
        return {**state, 'reseed': state['reseed'] or target_present, 'blocked': 'source_identity'}
    if target_present:
        return {**state, 'reseed': True, 'blocked': 'target_present'}
    if scope_exit or state['configuration'] != configuration:
        state.update(reseed=True, configuration=configuration)
    if source is None:
        return state
    if state['reseed'] or baseline is None or source['sources'] != baseline['sources']:
        return {**state, 'baseline': source, 'seen_checked': source['checked'],
                'reseed': False, 'blocked': None}
    state['seen_checked'] |= source['checked']
    if not qualifies(state, source) or state['blocked'] == 'source_identity':
        state['blocked'] = None
    return state


def invalidate_baselines(profile, pending_keys):
    """Known access or scope changes require a new comparison before reactivation."""
    changed = False
    for key, link in profile['links'].items():
        if key not in pending_keys and 'suppression' in link and not link['suppression']['reseed']:
            link['suppression']['reseed'] = True
            changed = True
    return changed


def target_blocker(target, snapshot, name, previous_ids, *, candidate=None):
    if previous_ids.intersection(snapshot):
        return 'target_present'
    wire, returned = target.reactivation_name(name)
    if returned != name:
        return 'target_name'
    normalized_wire = _text(wire).casefold()
    normalized_name = _text(name).casefold()
    for identifier, item in snapshot.items():
        if identifier != candidate:
            other, _ = target.reactivation_name(item['name'])
            if _text(item['name']).casefold() == normalized_name or _text(other).casefold() == normalized_wire:
                return 'name_collision'
    return None
