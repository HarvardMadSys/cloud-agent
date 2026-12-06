"""Models the sign-in provider keeps for this deployment, offered to owners to add.

A provider may serve some models to this deployment's requests only: a request
reaches them with the owner's key *and* the deployment's secret
(``application.model_sign_in_secret``). When the provider starts keeping one
more, nothing tells this service or the owner, and an owner's connection lists
only the models it was saved with. So the owner's Models page and the composer
ask what the provider keeps now, and each such model that none of the owner's
connections lists is *offered*: the owner adds it with one click, an ordinary
edit that verifies it with their own key (``api.model_connections``). Nothing
is added, and no model is run, without that click.

What the provider keeps is what its model listing shows this key with the
secret and not without it. The listing is read twice with the connection's
saved key at its saved Base URL: once with the secret, as verification and the
form's listing are sent there, and once without it. That is the whole read: at
most four listing requests (two for each listing, as the form's listing
makes), no inference, nothing written, no hourly check spent. It runs only for
an owner's live, enabled connection on the provider's origin while the secret
is set (``keeps_key_from_sandbox``), for at most :data:`MAX_CONNECTIONS` of
them per request. Each connection's answer is kept in this process for
:data:`CACHE_SECONDS`, keyed by its credential revision so that a new key is
read anew, and a read that fails offers nothing for :data:`FAILURE_SECONDS`.

Nothing here runs during a turn, decides admission or tells the provider who
the owner is here (AGENTS.md § 5): it reads a listing the provider already
serves this key.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from cloud_agent.application.model_connection_check import CheckStop, discover_listing
from cloud_agent.application.model_connections import model_connections_enabled
from cloud_agent.application.model_sign_in_secret import keeps_key_from_sandbox
from cloud_agent.crypto.credential_cipher import CredentialCipherError
from cloud_agent.logging_utils import get_logger
from cloud_agent_shared.model_connections import MAX_MODELS

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterable

    import httpx

logger = get_logger(__name__)

#: How long one connection's answer is kept in this process.
CACHE_SECONDS = 15 * 60
#: How long a read that failed offers nothing for its connection.
FAILURE_SECONDS = 2 * 60
#: How many of an owner's connections one request reads, oldest first.
MAX_CONNECTIONS = 4
#: The bound on one connection's read: both listings, every request.
READ_TIMEOUT_S = 30.0
#: How many connections' answers this process keeps at most.
MAX_ENTRIES = 4096

_Key = tuple[str, int, str]


async def kept_by_provider(
    *,
    base_url: str,
    api_key: str,
    resolve: Callable[[str, int], Awaitable[Iterable[str]]] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[str]:
    """The model ids the provider lists for this key with the secret and not without it.

    In the order the provider lists them. Both listings follow the rules of
    the form's listing (``discover_listing``). Raises ``CheckStop`` or
    ``TimeoutError``.
    """
    async with asyncio.timeout(READ_TIMEOUT_S):
        listed = await discover_listing(
            base_url=base_url, api_key=api_key, resolve=resolve, transport=transport
        )
        alone = await discover_listing(
            base_url=base_url, api_key=api_key, resolve=resolve, transport=transport, secret=False
        )
    reached = {entry.id for entry in alone}
    return [entry.id for entry in listed if entry.id not in reached]


class KeptModelCache:
    """Each connection's last answer, kept for a while; one read at a time per connection.

    Requests that arrive while a connection is being read wait for that read
    instead of starting another, and a request that goes away does not cancel
    it for the others.
    """

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        """Keep answers by ``clock``'s seconds."""
        self._clock = clock
        self._answers: dict[_Key, tuple[float, tuple[str, ...]]] = {}
        self._reads: dict[_Key, asyncio.Future[tuple[str, ...]]] = {}

    def clear(self) -> None:
        """Forget every answer; a read still running keeps its own."""
        self._answers.clear()
        self._reads.clear()

    async def models(self, key: _Key, read: Callable[[], Awaitable[list[str]]]) -> tuple[str, ...]:
        """The answer for ``key``: the one kept, or a fresh ``read``."""
        kept = self._answers.get(key)
        if kept is not None and kept[0] > self._clock():
            return kept[1]
        running = self._reads.get(key)
        if running is None:
            running = asyncio.ensure_future(self._read(key, read))
            self._reads[key] = running
            running.add_done_callback(lambda done: self._finished(key, done))
        return await asyncio.shield(running)

    def _finished(self, key: _Key, done: asyncio.Future[tuple[str, ...]]) -> None:
        if self._reads.get(key) is done:
            del self._reads[key]

    async def _read(self, key: _Key, read: Callable[[], Awaitable[list[str]]]) -> tuple[str, ...]:
        try:
            models = tuple(await read())
        except (CheckStop, TimeoutError, CredentialCipherError) as stop:
            category = stop.category if isinstance(stop, CheckStop) else type(stop).__name__
            logger.info(
                "agent_kept_models_unread",
                extra={"event": "agent_kept_models_unread", "category": category},
            )
            self._remember(key, (), FAILURE_SECONDS)
            return ()
        self._remember(key, models, CACHE_SECONDS)
        return models

    def _remember(self, key: _Key, models: tuple[str, ...], seconds: float) -> None:
        now = self._clock()
        if key not in self._answers and len(self._answers) >= MAX_ENTRIES:
            for stale in [k for k, (until, _) in self._answers.items() if until <= now]:
                del self._answers[stale]
            if len(self._answers) >= MAX_ENTRIES:
                # The one kept longest goes first: dicts keep insertion order.
                del self._answers[next(iter(self._answers))]
        self._answers.pop(key, None)
        self._answers[key] = (now + seconds, models)


_CACHE = KeptModelCache()


def kept_model_cache() -> KeptModelCache:
    """This process's cache of what each connection's provider keeps."""
    return _CACHE


@dataclass(frozen=True)
class KeptModelOffer:
    """Models the provider keeps for this deployment that one of the owner's connections could add."""

    connection_id: str
    connection_name: str
    models: tuple[str, ...]
    #: How many more models the connection can list now.
    room: int


def readable_connections(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """The connections whose provider may keep models for this deployment.

    Live and enabled, with a key, on the sign-in provider's origin while its
    secret is set; the first :data:`MAX_CONNECTIONS` of them in the order of
    ``rows``, which the store lists oldest first.
    """
    readable = [
        row
        for row in rows
        if row.get("deleted_at") is None
        and row.get("enabled")
        and row.get("api_key_ciphertext")
        and keeps_key_from_sandbox(str(row.get("base_url") or ""))
    ]
    return readable[:MAX_CONNECTIONS]


async def kept_model_offers(
    rows: list[dict[str, Any]], *, key_for: Callable[[dict[str, Any]], str]
) -> list[KeptModelOffer]:
    """What to offer an owner whose live connections are ``rows``.

    For each connection that can be read, the models its provider keeps for
    this deployment that none of ``rows`` lists, in the provider's order; a
    connection with none is left out. ``key_for`` decrypts a connection's key,
    and is called only when its provider is actually read. Nothing while the
    deployment has turned connections off: adding one could not be saved.
    """
    if not model_connections_enabled():
        return []
    listed = {model for row in rows for model in row.get("models") or ()}
    readable = readable_connections(rows)
    answers = await asyncio.gather(*(_kept_for(row, key_for) for row in readable))
    offers: list[KeptModelOffer] = []
    for row, models in zip(readable, answers, strict=True):
        new = tuple(model for model in models if model not in listed)
        if new:
            offers.append(
                KeptModelOffer(
                    connection_id=row["id"],
                    connection_name=row["name"],
                    models=new,
                    room=max(0, MAX_MODELS - len(row["models"])),
                )
            )
    return offers


async def _kept_for(
    row: dict[str, Any], key_for: Callable[[dict[str, Any]], str]
) -> tuple[str, ...]:
    """What ``row``'s provider keeps for this deployment, read at most once a while."""

    async def read() -> list[str]:
        return await kept_by_provider(base_url=row["base_url"], api_key=key_for(row))

    key = (str(row["id"]), int(row["credential_revision"]), str(row["base_url"]))
    return await _CACHE.models(key, read)


__all__ = [
    "CACHE_SECONDS",
    "FAILURE_SECONDS",
    "MAX_CONNECTIONS",
    "KeptModelCache",
    "KeptModelOffer",
    "kept_by_provider",
    "kept_model_cache",
    "kept_model_offers",
    "readable_connections",
]
