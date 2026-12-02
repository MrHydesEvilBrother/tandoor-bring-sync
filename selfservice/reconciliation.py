"""Bounded, exact-state approval for initial deterministic-item disagreements."""
import math
import time

from .sources import SourceSelection


def source_binding(profile):
    return (SourceSelection.parse(profile['source_selection']).document()
            if 'source_selection' in profile else profile['list_id'])


def expected(snapshot):
    return {'name': snapshot['name'], 'spec': snapshot['spec'],
            'status': 'recently' if snapshot['checked'] else 'purchase'}


def validate_pending(profile, schema):
    pending = profile.get('reconciliation')
    if pending is None:
        return
    fields = {'owner', 'origin', 'source', 'destination', 'mode', 'deadline', 'created_at', 'connection_id', 'items'}
    if (not isinstance(pending, dict) or not fields <= set(pending) <= fields | {'invalidated'} or
            ('invalidated' in pending and pending['invalidated'] is not True) or
            type(pending['owner']) is not int or pending['owner'] != profile['user_id'] or pending['origin'] != profile['tandoor_url'] or
            pending['source'] != source_binding(profile) or pending['destination'] != profile['bring_list_uuid'] or
            pending['mode'] != profile['mode'] or
            (schema == 2 and pending['connection_id'] != profile['connection_id']) or
            type(pending['deadline']) not in (int, float) or not math.isfinite(pending['deadline']) or
            type(pending['created_at']) not in (int, float) or not math.isfinite(pending['created_at']) or
            not 0 < pending['created_at'] < pending['deadline'] <= pending['created_at'] + 300 or
            not isinstance(pending['items'], dict) or not 0 < len(pending['items']) <= 100 or
            bool(set(pending['items']) & set(profile['links']))):
        raise ValueError('Invalid reconciliation binding')
    if 'source_selection' in profile:
        if SourceSelection.parse(pending['source']).document() != pending['source']:
            raise ValueError('Invalid reconciliation sources')
    elif type(pending['source']) is not int:
        raise ValueError('Invalid reconciliation source')
    for key, decision in pending['items'].items():
        if (not isinstance(key, str) or not key.isascii() or not key.isdecimal() or int(key) < 1 or
                not isinstance(decision, dict) or set(decision) != {'t', 'b', 'attempted'} or
                type(decision['attempted']) is not bool):
            raise ValueError('Invalid reconciliation decision')
        t, b = decision['t'], decision['b']
        if (not isinstance(t, dict) or set(t) != {'name', 'spec', 'checked'} or
                type(t['checked']) is not bool or not isinstance(b, dict) or set(b) != {'name', 'spec', 'status'} or
                b['status'] not in ('purchase', 'recently') or
                any(not isinstance(s[k], str) for s in (t, b) for k in ('name', 'spec'))):
            raise ValueError('Invalid reconciliation snapshots')


def approval(profile, preview, lifetime):
    now = time.time()
    return {'owner': profile['user_id'], 'origin': profile['tandoor_url'], 'source': source_binding(profile),
            'destination': profile['bring_list_uuid'], 'mode': profile['mode'], 'connection_id': profile.get('connection_id', ''),
            'created_at': now, 'deadline': now + min(300, lifetime),
            'items': {key: {'t': value['t'], 'b': value['b'], 'attempted': False}
                      for key, value in preview['conflicts'].items()}}
