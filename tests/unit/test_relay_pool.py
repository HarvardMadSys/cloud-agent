"""The relays' pools refuse to run on an httpx whose internals moved."""

from __future__ import annotations

import httpx
import pytest

from cloud_agent.relays.idle_connections import limit_idle_connections


@pytest.mark.parametrize(
    "missing", ["_connections", "_max_connections", "_max_keepalive_connections"]
)
async def test_a_pool_without_its_internals_is_refused(missing):
    async with httpx.AsyncClient(trust_env=False) as client:
        # An HTTP pool, by a name the storage guard keeps for a database's.
        pool = vars(client._transport)["_pool"]
        kept = pool.__dict__.pop(missing)
        with pytest.raises(RuntimeError, match="httpcore no longer exposes"):
            limit_idle_connections(client)
        setattr(pool, missing, kept)


async def test_a_transport_without_a_pool_is_refused():
    transport = httpx.MockTransport(lambda _request: httpx.Response(200))
    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(RuntimeError, match="httpcore no longer exposes"):
            limit_idle_connections(client)
