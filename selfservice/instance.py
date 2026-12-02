"""Operator-confirmed pairing of one vault with one Tandoor installation."""
from dataclasses import dataclass
from uuid import UUID

from .connections import origin_key


class InstanceBindingError(RuntimeError):
    """A missing, invalid or incompatible pairing prevents use of stored state."""


@dataclass(frozen=True)
class InstanceBinding:
    origin: str
    instance_id: str

    def __post_init__(self):
        try:
            origin_key(self.origin)
            parsed = UUID(self.instance_id)
            if parsed.version != 4 or str(parsed) != self.instance_id:
                raise ValueError
        except (ValueError, TypeError, AttributeError):
            raise InstanceBindingError(
                'Configure a valid Tandoor origin and a canonical random UUIDv4 in TANDOOR_INSTANCE_ID'
            ) from None

    def document(self):
        return {'version': 1, 'origin': self.origin, 'instance_id': self.instance_id}
