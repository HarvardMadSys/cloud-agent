"""Sending a request on to GitHub or a provider, with a client of the relay's own.

The answer goes back as a ``RelayedAnswer`` (``api._held_answers``), which gives back what its
request held however it ends.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import httpx

from cloud_agent.outbound.clients import no_cookies, outbound_client
from cloud_agent.relays.idle_connections import limit_idle_connections
from cloud_agent.relays.limits import MAX_IN_FLIGHT

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Mapping

    from cloud_agent.outbound.clients import AddressPolicy

#: An answer can stream for minutes, and a push of a large repository take as long; a stalled
#: connection still ends.
UPSTREAM_TIMEOUT = httpx.Timeout(connect=15.0, read=600.0, write=600.0, pool=15.0)
#: How long a sandbox may read nothing of its answer before the answer is cut, so that it does not
#: keep its place. The kernel holds up to a few MiB for a reader and takes more only once a good
#: part of that is read, so a shorter time would cut readers of a few KB/s.
UNREAD_ANSWER_S = 300.0
#: As many connections as requests admitted, so none waits for one. Few idle ones are kept
#: (``relays.idle_connections``): httpcore 1.0's pool walks every connection per idle one, and
#: keeping 150 made the next 150 requests take four seconds to dispatch on this one event loop.
UPSTREAM_LIMITS = httpx.Limits(
    max_connections=MAX_IN_FLIGHT, max_keepalive_connections=20, keepalive_expiry=5.0
)


def upstream_client(
    policy: AddressPolicy,
    transport: httpx.AsyncBaseTransport | None = None,
    *,
    trust_env: bool = True,
) -> httpx.AsyncClient:
    """The client a relay forwards with: a pool of its own, and no cookies.

    It forwards every owner's requests with their credentials: a kept cookie would be sent with
    another owner's next request. ``trust_env`` is whether it goes through the environment's proxy.
    ``transport`` replaces the network in a test.
    """
    client = outbound_client(
        policy,
        transport=transport,
        limits=UPSTREAM_LIMITS,
        timeout=UPSTREAM_TIMEOUT,
        cookies=no_cookies(),
        trust_env=trust_env,
    )
    return client if transport is not None else limit_idle_connections(client)


def upstream_request(
    client: httpx.AsyncClient,
    method: str,
    url: httpx.URL,
    *,
    headers: Mapping[str, str],
    content: AsyncIterator[bytes] | bytes | None,
) -> httpx.Request:
    """The request as the upstream is sent it."""
    return client.build_request(
        method, url, headers=headers, content=content, timeout=UPSTREAM_TIMEOUT
    )


async def upstream_answer(client: httpx.AsyncClient, request: httpx.Request) -> httpx.Response:
    """The upstream's answer once it begins, its body unread, and its redirects not followed."""
    return await client.send(request, stream=True, follow_redirects=False)
