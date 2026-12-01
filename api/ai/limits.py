# Author: benoitmarsot

from threading import Lock
from time import monotonic
from uuid import UUID

from api_errors import Problem
from auth import Principal


_lock = Lock()
_minute = -1
_actors: dict[tuple[str, UUID, str], int] = {}
_tenants: dict[tuple[str, UUID], int] = {}


def rate_limit(principal: Principal, surface: str, actor_limit: int, tenant_limit: int) -> None:
    global _minute
    with _lock:
        minute = int(monotonic() // 60)
        if minute != _minute:
            _minute = minute
            _actors.clear()
            _tenants.clear()
        tenant = surface, principal.tenant_id
        actor = *tenant, principal.subject
        if (_actors.get(actor, 0) >= actor_limit or _tenants.get(tenant, 0) >= tenant_limit
                or len(_actors) >= 10000 and actor not in _actors):
            raise Problem(429, "RATE_LIMITED", "Too many requests. Try again shortly.", {"Retry-After": "60"})
        _actors[actor] = _actors.get(actor, 0) + 1
        _tenants[tenant] = _tenants.get(tenant, 0) + 1
