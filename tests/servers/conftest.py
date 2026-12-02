"""Shared fixtures for the server tests."""

from __future__ import annotations

from typing import Any

import pytest

from cloud_agent.api import model_connections as api
from cloud_agent.application import model_connection_save as save
from cloud_agent.application.model_connection_efforts import EffortRead
from cloud_agent_shared.model_connections import PROTOCOLS


class _Listings:
    """Stands in for ``read_effort_facts``: records each read, answers per model.

    Unless a test says otherwise, the provider's listings declare nothing.
    ``failures`` is what the OpenAI-style and the Anthropic listing failed
    with, empty for one that was read.
    """

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.answers: dict[str, dict[str, dict[str, Any]]] = {}
        self.failures = ("", "")
        self.during: Any = None

    async def __call__(self, **kwargs: Any) -> EffortRead:
        self.calls.append({k: kwargs[k] for k in ("base_url", "api_key", "models")})
        if self.during is not None:
            await self.during(kwargs)
        undeclared = {
            "status": "unknown",
            "levels": [],
            "source": "",
            "reason": "listing_unavailable",
        }
        openai, anthropic = self.failures
        return EffortRead(
            facts={
                model: {
                    "efforts": self.answers.get(model, dict.fromkeys(PROTOCOLS, undeclared)),
                    "efforts_checked_at": "2026-11-05T00:00:00+00:00",
                }
                for model in kwargs["models"]
            },
            openai_failure=openai,
            anthropic_failure=anthropic,
        )


@pytest.fixture(autouse=True)
def listings(monkeypatch) -> _Listings:
    """No server test reads a real provider's listing; each read is recorded."""
    fake = _Listings()
    monkeypatch.setattr(save, "read_effort_facts", fake)
    monkeypatch.setattr(api, "read_effort_facts", fake, raising=False)
    return fake
