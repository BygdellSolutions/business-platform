"""Which roles may read the change history of a kind of record.

The history endpoint is open to every member of an organization, but a module whose own routes are limited to some roles (the horse
journal) must not leak its records through it. A module registers the entity-type prefix and the roles that may see it; the history
endpoint then leaves those events out for every other role. A kind of record nobody registered stays open, as before.
"""

from app.models import Role

_RESTRICTED: dict[str, frozenset[Role]] = {}


def restrict(entity_type_prefix: str, roles: tuple[Role, ...]) -> None:
    _RESTRICTED[entity_type_prefix] = frozenset(roles)


def hidden_prefixes(role: Role) -> list[str]:
    """The entity-type prefixes whose events `role` may not see."""
    return [prefix for prefix, allowed in _RESTRICTED.items() if role not in allowed]
