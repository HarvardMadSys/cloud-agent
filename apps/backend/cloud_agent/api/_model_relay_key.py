"""Whether a provider refuses a provided connection's key, asked with nothing a sandbox sent.

The model relay answers a provider's 401 as a 502, so that no member's CLI
reads it as its own credential being wrong, and remembers a refused key for
the administrator (``api.model_relay._settle``). But a 401 answers the whole
request, and the sandbox wrote most of it: its body, its beta headers. A
gateway may refuse a model a key may not use, or a beta that changes how it
authenticates, with a 401 as readily as a key it no longer accepts. Nothing a
sandbox sends may have the deployment's key marked refused, which would send
its administrator to replace a key that works.

So the relay asks the provider itself, with a request no sandbox had a part
in: the model listing the connection's models were read from, asked the ways a
connection check asks it (``listing_requests``), through the same pinned
client and endpoint guard as every relayed request. Only the status of each
answer is read.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import httpx

from cloud_agent.application.model_connection_check import listing_requests
from cloud_agent.application.model_connection_stream import CheckStop
from cloud_agent.application.model_sign_in_secret import secret_headers

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

#: How long the provider has to answer the listing, every way it is asked.
KEY_CHECK_TIMEOUT_S = 20.0


async def key_refused(
    client: httpx.AsyncClient,
    guard: Callable[[str], Awaitable[None]],
    *,
    base_url: str,
    api_key: str,
) -> bool | None:
    """Whether the provider at ``base_url`` refuses ``api_key`` itself; ``None`` if unknown.

    ``True`` when a way of asking for the listing was refused with 401 and
    none was answered; ``False`` as soon as one is answered; ``None`` when
    the provider could not be reached in time, or answered every way with
    something else.
    """
    refused: bool | None = None
    try:
        async with asyncio.timeout(KEY_CHECK_TIMEOUT_S):
            await guard(base_url)
            for url, headers in listing_requests(base_url, api_key):
                listing = client.build_request(
                    "GET", url, headers={**headers, **secret_headers(base_url)}
                )
                answer = await client.send(listing, stream=True, follow_redirects=False)
                await answer.aclose()
                if 200 <= answer.status_code < 300:
                    return False
                if answer.status_code == 401:
                    refused = True
    except (CheckStop, httpx.HTTPError, OSError, TimeoutError):
        return None
    return refused


__all__ = ["KEY_CHECK_TIMEOUT_S", "key_refused"]
