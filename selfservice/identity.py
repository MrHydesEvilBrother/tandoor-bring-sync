"""Isolated B1 UUID resolver; the active legacy item_uuid implementation is unchanged."""
import uuid

from .connections import connection_id, origin_key
from .sources import positive_id, selection_for


def source_item_uuid(document, entry_id):
    """Selection membership is never part of an item's identity.

    A retained legacy list_id is a frozen compatibility anchor, even if removed
    from source_selection. New documents without that anchor use their persisted
    connection_id. Neither anchor may change through worker state saves.
    """
    if isinstance(entry_id, str):
        if not entry_id.isascii() or not entry_id.isdecimal() or str(int(entry_id)) != entry_id:
            raise ValueError('Invalid entry identifier')
        entry_id = int(entry_id)
    positive_id(entry_id)
    origin_key(document['tandoor_url'])
    selection_for(document)
    live = document.get('item_targets', {}).get(str(entry_id))
    if live is not None:
        return connection_id(live)
    if 'list_id' in document:
        positive_id(document['list_id'])
        from .sync import item_uuid
        return item_uuid(document, str(entry_id))
    cid = connection_id(document['connection_id'])
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f'tandoor-bring:connection-v1:{cid}:{entry_id}'))
