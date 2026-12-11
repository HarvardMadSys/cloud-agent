"""Shared fixtures for the server tests."""

from __future__ import annotations

from typing import Any

import pytest

from cloud_agent.api import model_connections as api
from cloud_agent.application import model_connection_save as save
from cloud_agent.application.model_connection_check import _status_category
from cloud_agent.application.model_connection_efforts import EffortRead
from cloud_agent_shared.model_connections import PROTOCOLS


def _failure(failure: str | int) -> tuple[str, int | None]:
    """A listing's failure category and status, as a read records them."""
    if isinstance(failure, int):
        return _status_category(failure) or "", failure
    return failure, None


class _Listings:
    """Stands in for ``read_effort_facts``: records each read, answers per model.

    Unless a test says otherwise, the provider's listings declare nothing.
    ``failures`` is what the OpenAI-style and the Anthropic listing failed
    with: the HTTP status it answered, a category for a failure without one
    (``unreachable``), or empty for one that was read.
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
        (openai, openai_status), (anthropic, anthropic_status) = map(_failure, self.failures)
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
            openai_status=openai_status,
            anthropic_status=anthropic_status,
        )


@pytest.fixture(autouse=True)
def listings(monkeypatch) -> _Listings:
    """No server test reads a real provider's listing; each read is recorded."""
    fake = _Listings()
    monkeypatch.setattr(save, "read_effort_facts", fake)
    monkeypatch.setattr(api, "read_effort_facts", fake, raising=False)
    return fake
