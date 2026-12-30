"""Verify before saving, through the real routes and real PostgreSQL."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.lock_gate import run_from_one_lock
from tests.support.model_connections import (
    CHAT_COMPLETIONS_ONLY as _WORKS,
    OWNER_ID,
    admit_owner,
)

from cloud_agent.api import model_connections as api
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api.deps import get_storage
from cloud_agent.application.models import model_connection_check as check
from cloud_agent.application.models.model_connections import model_connection_cipher

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

PATH = "/v1/agent/model-connections"
_KEY = "sk-fixture-owner-key-0123456789"
_FAILS = {
    "checked_at": "2026-10-28T00:00:00+00:00",
    "protocols": {
        protocol: {"status": "failed", "category": "auth", "http_status": 401}
        for protocol in ("chat_completions", "responses", "anthropic_messages")
    },
}


@pytest.fixture(autouse=True)
def _deployment(monkeypatch):
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "verified-save-test-key-0123456789ab")
    monkeypatch.setenv("AGENT_MODEL_CONNECTIONS_ENABLED", "true")


class _Provider:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.answer: dict[str, Any] = _WORKS
        self.during: Any = None

    async def __call__(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs["model"])
        if self.during is not None:
            await self.during()
            self.during = None
        return self.answer


@pytest.fixture
def provider(monkeypatch) -> _Provider:
    fake = _Provider()
    monkeypatch.setattr(check, "verify_model", fake)
    return fake


@asynccontextmanager
async def _client(store) -> AsyncIterator[AsyncClient]:
    """The routes as the owner, an admitted account: only one saves a connection."""
    await admit_owner(store, OWNER_ID)
    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[get_storage] = lambda: store
    app.dependency_overrides[require_agent_owner] = lambda: {"user_id": OWNER_ID}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


_CREATE = {
    "name": "Mine",
    "base_url": "https://models.example/v1",
    "api_key": _KEY,
    "models": ["gpt-4.1", "o4-mini"],
}


async def _rows(pool) -> list[dict[str, Any]]:
    async with pool.acquire() as conn:
        return [dict(row) for row in await conn.fetch("SELECT * FROM agent_model_connections")]


async def _checks(pool) -> int:
    async with pool.acquire() as conn:
        return int(await conn.fetchval("SELECT count(*) FROM agent_model_connection_checks"))


async def test_a_failed_create_leaves_no_connection_and_no_key(job_pool, job_store, provider):
    provider.answer = _FAILS
    async with _client(job_store) as client:
        refused = await client.post(PATH, json=_CREATE)

    assert refused.status_code == 422, refused.text
    assert _KEY not in refused.text
    assert await _rows(job_pool) == []
    # The attempt still counted against the owner's budget, one per model.
    assert await _checks(job_pool) == 2 and provider.calls == ["gpt-4.1", "o4-mini"]


async def test_a_create_past_the_budget_dials_nothing_and_stores_nothing(
    job_pool, job_store, provider
):
    reserved = await job_store.model_connections.reserve_model_connection_checks(
        user_id=OWNER_ID, count=check.CHECKS_PER_HOUR - 1, limit=check.CHECKS_PER_HOUR, seconds=3600
    )
    assert reserved
    async with _client(job_store) as client:
        refused = await client.post(PATH, json=_CREATE)

    assert refused.status_code == 429, refused.text
    assert provider.calls == [] and await _rows(job_pool) == []
    assert await _checks(job_pool) == check.CHECKS_PER_HOUR - 1


@pytest.mark.parametrize(
    "change",
    [
        {"api_key": "sk-fixture-replacement-0000"},
        # A new Base URL needs the key in the request (the saved one here) to be verified.
        {"base_url": "https://moved.example/v1", "api_key": _KEY},
        {"models": ["gpt-4.1", "o4-mini", "gpt-5"]},
    ],
)
async def test_a_failed_edit_leaves_the_working_row_byte_for_byte(
    job_pool, job_store, provider, change
):
    async with _client(job_store) as client:
        assert (await client.post(PATH, json=_CREATE)).status_code == 201
        [before] = await _rows(job_pool)
        provider.answer = _FAILS
        refused = await client.patch(f"{PATH}/{before['id']}", json=change)

    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["error"]["type"] == "model_connection_verification_failed"
    assert await _rows(job_pool) == [before]


async def test_a_disable_made_while_a_new_key_is_verified_wins(job_pool, job_store, provider):
    async with _client(job_store) as client:
        response = await client.post(PATH, json=_CREATE)
        assert response.status_code == 201, response.text
        created = response.json()
        # A verified create lands with its facts, each at the first revision.
        stored = await job_store.model_connections.get_model_connection(
            user_id=OWNER_ID, connection_id=created["id"]
        )
        assert {m: r["revision"] for m, r in stored["model_checks"].items()} == {
            "gpt-4.1": 1,
            "o4-mini": 1,
        }

        async def disable() -> None:
            await job_store.model_connections.update_model_connection(
                user_id=OWNER_ID, connection_id=created["id"], changes={"enabled": False}
            )

        provider.during = disable
        late = await client.patch(
            f"{PATH}/{created['id']}", json={"api_key": "sk-fixture-replacement-0000"}
        )

    assert late.status_code == 409, late.text
    [row] = await _rows(job_pool)
    assert row["enabled"] is False
    # The create stored the key encrypted, and the late rotation did not replace it.
    assert model_connection_cipher().decrypt(row["api_key_ciphertext"]) == _KEY


@pytest.mark.parametrize("second", ["create", "edit"])
async def test_saves_that_overlap_list_a_model_once(job_pool, job_store, monkeypatch, second):
    both_verifying = asyncio.Barrier(2)

    async def verify(**kwargs: Any) -> dict[str, Any]:
        if kwargs["model"] == "shared":
            # Both saves have passed their first look at the owner's other connections.
            await asyncio.wait_for(both_verifying.wait(), 20)
        return _WORKS

    monkeypatch.setattr(check, "verify_model", verify)
    async with _client(job_store) as client:
        existing = await client.post(PATH, json=_CREATE)
        assert existing.status_code == 201, existing.text
        other = (
            client.post(PATH, json={**_CREATE, "name": "Two", "models": ["shared"]})
            if second == "create"
            else client.patch(
                f"{PATH}/{existing.json()['id']}",
                json={"models": [*_CREATE["models"], "shared"]},
            )
        )
        answers = await run_from_one_lock(
            job_pool,
            f"agent-model-connection-models:{OWNER_ID}",
            client.post(PATH, json={**_CREATE, "name": "One", "models": ["shared"]}),
            other,
        )

    listed = [model for row in await _rows(job_pool) for model in row["models"]]
    assert sorted(listed) == ["gpt-4.1", "o4-mini", "shared"]
    [refused] = [answer for answer in answers if answer.status_code >= 400]
    assert refused.status_code == 409, refused.text
    error = refused.json()["detail"]["error"]
    assert error["type"] == "model_connection_model_taken"
    assert error["taken"]["model"] == "shared"
