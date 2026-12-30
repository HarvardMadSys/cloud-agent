"""Models the sign-in provider keeps for this deployment, offered to owners to add.

What the provider keeps is what it lists for a connection's saved key with the
deployment's secret (``application.models.model_sign_in_secret``) and not without it, so the
listing is read twice. That runs no model, writes nothing and spends no hourly check;
the owner adds an offered model with one click, an edit that verifies it.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from cloud_agent.application.models.model_connection_check import CheckStop, discover_listing
from cloud_agent.application.models.model_connections import model_connections_enabled
from cloud_agent.application.models.model_sign_in_secret import keeps_key_from_sandbox
from cloud_agent.crypto.credential_cipher import CredentialCipherError
from cloud_agent.logging_utils import get_logger
from cloud_agent_shared.model_connections import MAX_MODELS

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterable

    import httpx

logger = get_logger("cloud_agent.application.kept_models")

CACHE_SECONDS = 15 * 60
FAILURE_SECONDS = 2 * 60
#: How many of an owner's connections one request reads, oldest first.
MAX_CONNECTIONS = 4
#: The bound on one connection's read: both listings, every request.
READ_TIMEOUT_S = 30.0
MAX_ENTRIES = 4096

#: Connection id, credential revision (a new key is read anew) and Base URL.
_Key = tuple[str, int, str]


async def kept_by_provider(
    *,
    base_url: str,
    api_key: str,
    resolve: Callable[[str, int], Awaitable[Iterable[str]]] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[str]:
    """The model ids the provider lists for this key with the secret and not without it.

    Raises ``CheckStop`` or ``TimeoutError``.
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
    """Each connection's last answer, kept for a while; one read at a time per connection."""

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
                # The one kept longest: dicts keep insertion order.
                del self._answers[next(iter(self._answers))]
        self._answers.pop(key, None)
        self._answers[key] = (now + seconds, models)


_CACHE = KeptModelCache()


@dataclass(frozen=True)
class KeptModelOffer:
    """Models the provider keeps for this deployment that one of the owner's connections could add."""

    connection_id: str
    connection_name: str
    models: tuple[str, ...]
    room: int


def readable_connections(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """The first :data:`MAX_CONNECTIONS` connections whose provider may keep models for us."""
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

    ``key_for`` decrypts a connection's key, only when its provider is actually read.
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
    async def read() -> list[str]:
        return await kept_by_provider(base_url=row["base_url"], api_key=key_for(row))

    key = (str(row["id"]), int(row["credential_revision"]), str(row["base_url"]))
    return await _CACHE.models(key, read)
