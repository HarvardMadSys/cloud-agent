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

A sandbox can provoke 401s, so each one asking again would make every such
request two or more calls to the provider with the deployment's key, each
holding its place in the relay's limits while it waits. :class:`KeyChecks`
asks once at a time per connection and key, and keeps the answer for
:data:`KEY_CHECK_TTL_S`.
"""

from __future__ import annotations

import asyncio
import hashlib
import time
from typing import TYPE_CHECKING

import httpx

from cloud_agent.application.model_connection_check import listing_requests
from cloud_agent.application.model_connection_stream import CheckStop
from cloud_agent.application.model_sign_in_secret import secret_headers

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from starlette.datastructures import State

#: How long the provider has to answer the listing, every way it is asked.
KEY_CHECK_TIMEOUT_S = 20.0
#: How long one check's answer stands for its connection and key: a burst of
#: 401s asks the provider once, and a key it starts or stops refusing is asked
#: about again within a minute.
KEY_CHECK_TTL_S = 60.0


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


class KeyChecks:
    """Each connection key's check: asked once at a time, and its answer kept a while."""

    def __init__(
        self, *, ttl_s: float = KEY_CHECK_TTL_S, clock: Callable[[], float] = time.monotonic
    ) -> None:
        """Keep each answer ``ttl_s`` seconds of ``clock``."""
        self._ttl_s = ttl_s
        self._clock = clock
        self._answers: dict[str, tuple[float, bool | None]] = {}
        self._asking: dict[str, asyncio.Task[bool | None]] = {}

    async def refused(self, key: str, check: Callable[[], Awaitable[bool | None]]) -> bool | None:
        """``check``'s answer for ``key``: kept, being asked already, or asked now.

        A caller that leaves while the check is asked leaves it running for
        the others waiting on it. A check is shared only on the loop it runs
        on: one left behind by a loop that has stopped is not waited for.
        """
        kept = self._answers.get(key)
        if kept is not None and self._clock() - kept[0] < self._ttl_s:
            return kept[1]
        asking = self._asking.get(key)
        if asking is None or asking.get_loop() is not asyncio.get_running_loop():
            asking = self._asking[key] = asyncio.ensure_future(self._ask(key, check))
        return await asyncio.shield(asking)

    async def _ask(self, key: str, check: Callable[[], Awaitable[bool | None]]) -> bool | None:
        try:
            refused = await check()
        finally:
            if self._asking.get(key) is asyncio.current_task():
                del self._asking[key]
        now = self._clock()
        self._answers = {
            kept: answer for kept, answer in self._answers.items() if now - answer[0] < self._ttl_s
        }
        self._answers[key] = (now, refused)
        return refused


def check_key(connection_id: str, base_url: str, api_key: str) -> str:
    """What a check's answer is kept under: the connection, where it points, and its key.

    A key or Base URL saved since is asked about anew. Only the key's digest
    is kept.
    """
    digest = hashlib.sha256(api_key.encode()).hexdigest()
    return f"{connection_id}\x00{base_url}\x00{digest}"


def key_checks(state: State) -> KeyChecks:
    """The checks the app whose ``state`` this is shares among its requests, made when first needed."""
    checks = getattr(state, "model_relay_key_checks", None)
    if not isinstance(checks, KeyChecks):
        checks = KeyChecks()
        state.model_relay_key_checks = checks
    return checks


__all__ = [
    "KEY_CHECK_TIMEOUT_S",
    "KEY_CHECK_TTL_S",
    "KeyChecks",
    "check_key",
    "key_checks",
    "key_refused",
]
