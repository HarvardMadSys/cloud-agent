"""Why queued turns are not starting reaches the owner waiting and the admin (#1532)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from tests.support.owners import SESSIONS, use_session_secret

from cloud_agent.api import queue_status
from cloud_agent.api.deps import get_owner_directory, get_storage, verify_admin_access
from cloud_agent.deployment import operational_health as health
from cloud_agent.tokens import ENV_SIGNING_SECRET

OWNER_PATH = "/v1/agent/queue-status"
ADMIN_PATH = "/admin/agent/queue-status"


@pytest.fixture()
def app(monkeypatch):
    use_session_secret(monkeypatch)
    monkeypatch.setenv(health.ENV_SANDBOX_MANAGER_TOKEN, "configured")
    monkeypatch.setenv(ENV_SIGNING_SECRET, "a-signing-key-only-this-test-uses")
    application = FastAPI()
    application.include_router(queue_status.router)
    gateway = AsyncMock()
    gateway.agent_access.side_effect = lambda owner: {
        "user_id": owner,
        "allowed": True,
        "permissions": ["agent.use"],
    }
    host_pool = SimpleNamespace(
        queue_health=AsyncMock(return_value={"queued": 0, "unavailable": 0, "running": 1})
    )
    reader = health.QueueStatusReader()
    application.dependency_overrides[get_owner_directory] = lambda: gateway
    application.dependency_overrides[get_storage] = lambda: SimpleNamespace(
        local_accounts=SESSIONS, host_pool=host_pool
    )
    application.dependency_overrides[queue_status.get_queue_status_reader] = lambda: reader
    application.dependency_overrides[verify_admin_access] = lambda: "admin-1"
    application.state.host_pool = host_pool
    return application


async def _get(app: FastAPI, path: str, *, signed_in: bool = True) -> httpx.Response:
    headers = {"Authorization": f"Bearer {SESSIONS.sign_in('owner-1')}"} if signed_in else {}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://agent.example"
    ) as http:
        return await http.get(path, headers=headers)


async def test_owner_reads_null_while_turns_start_and_never_a_cached_answer(app):
    read = await _get(app, OWNER_PATH)
    assert read.status_code == 200
    assert read.headers["cache-control"] == "no-store"
    assert read.json() == {"stalled": None}
    assert (await _get(app, OWNER_PATH, signed_in=False)).status_code == 401


async def test_owner_is_told_the_reason_and_nothing_else(app):
    app.state.host_pool.queue_health.return_value = {"queued": 3, "unavailable": 3, "running": 0}
    assert (await _get(app, OWNER_PATH)).json() == {"stalled": "queued_without_host"}


async def test_an_empty_credential_stops_turns_even_without_the_queue(app, monkeypatch):
    monkeypatch.setenv(health.ENV_SANDBOX_MANAGER_TOKEN, "")
    app.state.host_pool.queue_health.side_effect = RuntimeError("database down")
    assert (await _get(app, OWNER_PATH)).json() == {"stalled": "execution_unconfigured"}
    admin = (await _get(app, ADMIN_PATH)).json()
    assert admin["alarm"] == "execution_unconfigured"
    assert admin["queue"]["sandbox_manager_credential_missing"] == 1


async def test_an_empty_signing_key_is_named_to_the_admin_only(app, monkeypatch):
    monkeypatch.delenv(ENV_SIGNING_SECRET)
    assert (await _get(app, OWNER_PATH)).json() == {"stalled": "execution_unconfigured"}
    admin = (await _get(app, ADMIN_PATH)).json()
    assert admin["alarm"] == "execution_unconfigured"
    assert admin["queue"]["control_signing_key_missing"] == 1
    assert "sandbox_manager_credential_missing" not in admin["queue"]


async def test_a_failed_read_is_no_outage_to_the_owner_but_is_one_to_the_admin(app):
    app.state.host_pool.queue_health.side_effect = RuntimeError("database down")
    assert (await _get(app, OWNER_PATH)).json() == {"stalled": None}
    admin = await _get(app, ADMIN_PATH)
    assert admin.headers["cache-control"] == "no-store"
    assert admin.json()["alarm"] == "queue_health_unavailable"
    assert admin.json()["queue"] == {}


async def test_admin_reads_the_counts_the_alarm_was_decided_from(app):
    app.state.host_pool.queue_health.return_value = {"queued": 2, "unavailable": 0, "running": 0}
    body = (await _get(app, ADMIN_PATH)).json()
    assert body["alarm"] == "queue_not_starting"
    assert body["queue"] == {"queued": 2, "unavailable": 0, "running": 0}
    assert body["checked_at"]


async def test_readers_within_the_ttl_share_one_look(app):
    for _ in range(3):
        await _get(app, OWNER_PATH)
    await _get(app, ADMIN_PATH)
    assert app.state.host_pool.queue_health.await_count == 1


async def test_a_look_older_than_the_ttl_is_taken_again(monkeypatch):
    monkeypatch.setenv(ENV_SIGNING_SECRET, "a-signing-key-only-this-test-uses")
    monkeypatch.setenv(health.ENV_SANDBOX_MANAGER_TOKEN, "configured")
    store = SimpleNamespace(
        queue_health=AsyncMock(
            side_effect=[
                {"queued": 1, "unavailable": 1, "running": 0},
                {"queued": 0, "unavailable": 0, "running": 0},
            ]
        )
    )
    reader = health.QueueStatusReader(ttl_seconds=0)
    assert (await reader.status(store)).alarm == "queued_without_host"
    assert (await reader.status(store)).alarm == ""
