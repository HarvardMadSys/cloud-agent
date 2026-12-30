"""A model provider at its own address, for tests of what a connection's save asks it.

It stands below the listing and the check of a model, so a test that uses it does not name the
module that asks. Nothing is dialled: its host resolves to a public address, and the requests for
its model list end here.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import httpx

from cloud_agent.application.models import model_connection_check as check
from cloud_agent.domain.model_connections import FAILED, SUPPORTED, UNSUPPORTED

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import pytest

_CATEGORIES = {SUPPORTED: "supported", UNSUPPORTED: "endpoint_missing", FAILED: "auth"}


def found(chat: str, others: str = UNSUPPORTED) -> dict[str, Any]:
    """What a check of a model stores: Chat Completions as ``chat``, both other APIs as ``others``."""
    return {
        "checked_at": "2026-12-29T00:00:00+00:00",
        "protocols": {
            protocol: {"status": status, "category": _CATEGORIES[status], "http_status": None}
            for protocol, status in (
                ("chat_completions", chat),
                ("responses", others),
                ("anthropic_messages", others),
            )
        },
    }


class RecordedProvider:
    """It answers every listing and check, and notes each with the key it was asked with."""

    def __init__(self, journal: list[tuple[str, ...]] | None = None) -> None:
        """Note what is asked in ``journal``, which a test may share with its store."""
        self.journal: list[tuple[str, ...]] = [] if journal is None else journal
        #: The ids it lists, or the status it refuses to list them with.
        self.listing: list[str] | int = ["model-1", "model-2"]
        #: What a check of a model finds; Chat Completions works for one that is not here.
        self.facts: dict[str, dict[str, Any]] = {}
        #: Run at every request, before it is answered.
        self.meanwhile: Callable[[], Awaitable[None]] | None = None
        #: Which requests it takes for ever to answer: ``list models`` or ``check model``.
        self.hangs = ""

    def install(self, monkeypatch: pytest.MonkeyPatch) -> RecordedProvider:
        """Have every request for a model list, and every check of a model, end here."""

        async def public_address(_host: str, _port: int) -> list[str]:
            return ["93.184.216.34"]

        monkeypatch.setattr(check, "_system_resolve", public_address)
        monkeypatch.setattr(
            "cloud_agent.outbound.clients.pinned_transport",
            lambda **_: httpx.MockTransport(self._list_models),
        )
        monkeypatch.setattr(check, "verify_model", self._check_model)
        return self

    async def _asked(self, *entry: str) -> None:
        self.journal.append(entry)
        if self.meanwhile is not None:
            await self.meanwhile()
        if self.hangs == entry[0]:
            await asyncio.sleep(60)

    async def _list_models(self, request: httpx.Request) -> httpx.Response:
        key = request.headers.get("x-api-key") or request.headers["authorization"].split()[1]
        await self._asked("list models", str(request.url), key)
        if isinstance(self.listing, int):
            return httpx.Response(self.listing, json={"error": f"no list for {key}"})
        return httpx.Response(200, json={"data": [{"id": model} for model in self.listing]})

    async def _check_model(self, *, base_url: str, api_key: str, model: str, **_: Any) -> Any:
        await self._asked("check model", base_url, api_key, model)
        return self.facts.get(model, found(SUPPORTED))
