"""Read-only B1 source selection. This module never authorizes remote deletion."""
from dataclasses import dataclass

from bridge.config import BridgeError


MAX_SOURCES = 100
MAX_ID = 9223372036854775807


def positive_id(value):
    if type(value) is not int or not 0 < value <= MAX_ID:
        raise ValueError('Expected a positive numeric Tandoor identifier')
    return value


@dataclass(frozen=True)
class SourceSelection:
    list_ids: tuple[int, ...]
    include_unassigned: bool = False

    def __post_init__(self):
        if (type(self.list_ids) not in (list, tuple) or len(self.list_ids) > MAX_SOURCES or
                type(self.include_unassigned) is not bool):
            raise ValueError('Invalid source selection structure')
        normalized = tuple(sorted({positive_id(value) for value in self.list_ids}))
        if not normalized and not self.include_unassigned:
            raise ValueError('Select at least one source')
        object.__setattr__(self, 'list_ids', normalized)

    @classmethod
    def parse(cls, value):
        if (type(value) is not dict or set(value) != {'list_ids', 'include_unassigned'} or
                type(value['list_ids']) is not list):
            raise ValueError('Invalid source selection document')
        return cls(value['list_ids'], value['include_unassigned'])

    def document(self):
        return {'list_ids': list(self.list_ids), 'include_unassigned': self.include_unassigned}

    def matches(self, memberships):
        return (self.include_unassigned if not memberships else
                bool(set(self.list_ids).intersection(memberships)))


def selection_for(document):
    """Legacy list_id is an identity anchor if an explicit selection is present."""
    if 'source_selection' in document:
        return SourceSelection.parse(document['source_selection'])
    return SourceSelection((document['list_id'],))


def entry_membership(row):
    """Tandoor 2.7.2 uses nested creator and shopping_lists objects (IDs also accepted)."""
    try:
        if not isinstance(row, dict):
            raise ValueError()
        identifier = positive_id(row.get('id'))
        owner = row.get('created_by')
        if not isinstance(owner, dict):
            raise ValueError()
        creator = positive_id(owner.get('id'))
        lists = row.get('shopping_lists')
        if not isinstance(lists, list) or len(lists) > 2000:
            raise ValueError()
        memberships = tuple(positive_id(item.get('id') if isinstance(item, dict) else item)
                            for item in lists)
        if len(set(memberships)) != len(memberships):
            raise ValueError()
    except ValueError:
        raise BridgeError('Invalid Tandoor entry identity, creator or list mapping; no transfer') from None
    return str(identifier), creator, memberships


def select_entries(rows, selection, *, user_id, mode):
    """Validate a complete entries() result before returning any selected snapshots.

    Missing/invalid data raises; it never produces an authoritative empty source.
    Even excluded rows are validated, so corrupt scope metadata cannot hide an entry.
    """
    from .sync import snapshot_entry
    if not isinstance(selection, SourceSelection) or mode not in ('own', 'shared'):
        raise ValueError('Invalid selection or scope')
    positive_id(user_id)
    if not isinstance(rows, list) or len(rows) >= 1000:
        raise BridgeError('Invalid or possibly truncated Tandoor entries response')
    selected, seen = {}, set()
    for row in rows:
        key, creator, memberships = entry_membership(row)
        if key in seen:
            raise BridgeError('Duplicate Tandoor entry ID; no transfer')
        seen.add(key)
        if selection.matches(memberships) and (mode == 'shared' or creator == user_id):
            selected[key] = snapshot_entry(row)
    return dict(sorted(selected.items(), key=lambda item: int(item[0])))


def tracked_membership(rows, selection, tracked_ids, *, user_id, mode):
    """Classify visibility only. None of these states is proof of deletion.

    A missing row may be hidden completed history, lost access or deletion.
    Own-scope creator changes are distinguished; callers retain all baselines.
    """
    selected = select_entries(rows, selection, user_id=user_id, mode=mode)
    if isinstance(tracked_ids, (str, bytes)):
        raise ValueError('Expected tracked identifiers, not a scalar')
    visible = {str(row['id']): row for row in rows}
    result = {}
    for key in tracked_ids:
        if not isinstance(key, str) or not key.isascii() or not key.isdecimal() or str(int(key)) != key:
            raise ValueError('Invalid tracked entry ID')
        positive_id(int(key))
        if key in selected:
            result[key] = 'selected'
        elif key in visible:
            _, creator, memberships = entry_membership(visible[key])
            result[key] = ('owner_out_of_scope' if mode == 'own' and creator != user_id
                           else 'outside_sources')
        else:
            result[key] = 'unobserved'
    return result


def observed_overlap(rows, left, right):
    """Positive evidence only; an empty result cannot establish global exclusivity.

    The caller supplies two connection documents and a complete readable snapshot
    for their common origin. Different list IDs do not prove disjoint entries.
    """
    from .connections import origin_key
    if origin_key(left['tandoor_url']) != origin_key(right['tandoor_url']):
        raise ValueError('Overlap requires one Tandoor origin')
    a = select_entries(rows, selection_for(left), user_id=left['user_id'], mode=left['mode'])
    b = select_entries(rows, selection_for(right), user_id=right['user_id'], mode=right['mode'])
    return tuple(sorted(set(a).intersection(b), key=int))


async def preview_sources(session, config, selection, *, user_id, mode):
    """Reusable Tandoor-only preview: verify token ownership and named-list access.

    Uses existing bounded pagination. No Bring client, persistence or remote writes.
    All accessible entries are fetched so unassigned entries are not lost to a
    numeric list filter. This preview grants no activation or deletion authority.
    """
    from bridge.tandoor import TandoorClient
    from .setup import tandoor_lists
    positive_id(user_id)
    if not isinstance(selection, SourceSelection) or mode not in ('own', 'shared'):
        raise ValueError('Invalid selection or scope')
    config.validate(require_list=False)
    source = TandoorClient(session, config)
    if await source.current_user_id() != user_id:
        raise BridgeError('Tandoor token owner changed')
    available = await tandoor_lists(session, config)
    if not set(selection.list_ids) <= {row['id'] for row in available}:
        raise BridgeError('Selected Tandoor source is no longer accessible')
    return select_entries(await source.entries(), selection, user_id=user_id, mode=mode)
