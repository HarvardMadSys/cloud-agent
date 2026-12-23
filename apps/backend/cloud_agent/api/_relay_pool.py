"""The relays' connection pools: the idle limit counts idle connections only.

httpcore 1.0 compares its keep-alive limit with every connection it holds, so once more answers
than the limit stream at once, each connection closes as its answer ends and every request dials
again. Raising the limit instead keeps hundreds idle, and the pool walks every connection once
per idle one, on every request.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import httpx

_POOL_INTERNALS = (
    "_connections",
    "_max_connections",
    "_max_keepalive_connections",
    "_assign_requests_to_connections",
)


def limit_idle_connections(client: httpx.AsyncClient) -> httpx.AsyncClient:
    """Have ``client`` close idle connections past its keep-alive limit, and no others.

    Covers its own transport and those of the proxies it read from the environment, which httpx
    keeps apart. Neither httpx nor httpcore has a hook for this, so their internals are reached,
    and missing ones raise. Returns ``client``.
    """
    transport = getattr(client, "_transport", None)
    mounts = getattr(client, "_mounts", None)
    if transport is None or mounts is None:
        raise RuntimeError("httpx no longer exposes the transports whose idle limit is corrected")
    _limit_idle(transport)
    for mounted in mounts.values():
        # ``None`` marks a host the environment exempts from its proxy.
        if mounted is not None:
            _limit_idle(mounted)
    return client


def _limit_idle(transport: Any) -> None:
    pool = getattr(transport, "_pool", None)
    if pool is None or any(not hasattr(pool, name) for name in _POOL_INTERNALS):
        raise RuntimeError("httpcore no longer exposes the pool whose idle limit is corrected")
    max_idle = pool._max_keepalive_connections
    assign = pool._assign_requests_to_connections

    def trim_then_assign() -> list[Any]:
        idle = [connection for connection in pool._connections if connection.is_idle()]
        # The oldest go first, as httpcore closes them.
        surplus = idle[: max(0, len(idle) - max_idle)]
        for connection in surplus:
            pool._connections.remove(connection)
        return [*surplus, *assign()]

    # The pool never holds more than ``_max_connections``, so httpcore's own comparison never
    # closes anything; it still closes the expired ones.
    pool._max_keepalive_connections = pool._max_connections
    pool._assign_requests_to_connections = trim_then_assign
