"""The load level reaches a current owner, as one word, and never as an error."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from tests.support.owners import SESSIONS, DirectorySessions, use_session_secret

from cloud_agent.api import service_load
from cloud_agent.api.deps import get_owner_directory, get_storage
from cloud_agent.application.compute.service_load import ServiceLoadReader
from cloud_agent.domain.agent_access import AgentAccess

PATH = "/v1/agent/service-load"


@pytest.fixture()
def host_pool() -> SimpleNamespace:
    observation = {
        "fresh_effective_slots": 10,
        "fresh_effective_free_slots": 1,
        "placeable_new_group_jobs": 0,
        "runnable_new_group_jobs": 4,
        "unmatched_new_group_jobs": 0,
        "autoscaling_template_hosts": ["runner-a"],
        "hosts": [{"host": "runner-a", "slots_total": 10, "slots_used": 9}],
    }
    return SimpleNamespace(autoscaling_observation=AsyncMock(return_value=observation))


@pytest.fixture()
def app(monkeypatch: pytest.MonkeyPatch, host_pool: SimpleNamespace) -> FastAPI:
    use_session_secret(monkeypatch)
    application = FastAPI()
    application.include_router(service_load.router)
    directory = AsyncMock()
    directory.agent_access.side_effect = lambda owner: AgentAccess(
        allowed=owner != "revoked-1", permissions=["agent.use"] if owner != "revoked-1" else []
    )
    reader = ServiceLoadReader()
    application.dependency_overrides[get_owner_directory] = lambda: directory
    application.dependency_overrides[get_storage] = lambda: SimpleNamespace(
        local_accounts=DirectorySessions(directory), host_pool=host_pool
    )
    application.dependency_overrides[service_load.get_service_load_reader] = lambda: reader
    return application


async def _get(app: FastAPI, *, owner: str | None = "owner-1") -> httpx.Response:
    headers = {"Authorization": f"Bearer {SESSIONS.sign_in(owner)}"} if owner else {}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://agent.example"
    ) as http:
        return await http.get(PATH, headers=headers)


async def test_an_owner_gets_the_level_and_nothing_else(app, host_pool):
    response = await _get(app)

    assert response.status_code == 200
    assert response.json() == {"level": "busy"}
    assert response.headers["cache-control"] == "no-store"
    assert "runner-a" not in response.text


async def test_every_owner_shares_one_look(app, host_pool):
    for owner in ("owner-1", "owner-2", "owner-3"):
        assert (await _get(app, owner=owner)).json() == {"level": "busy"}
    host_pool.autoscaling_observation.assert_awaited_once()


@pytest.mark.parametrize(("owner", "status"), [(None, 401), ("revoked-1", 403)])
async def test_no_session_and_no_agent_access_are_refused_without_a_look(
    app, host_pool, owner, status
):
    response = await _get(app, owner=owner)

    assert response.status_code == status
    assert "level" not in response.json()
    host_pool.autoscaling_observation.assert_not_awaited()


async def test_a_failed_look_is_normal(app, host_pool):
    host_pool.autoscaling_observation.side_effect = RuntimeError("database is away")
    response = await _get(app)
    assert (response.status_code, response.json()) == (200, {"level": "normal"})


async def test_a_reader_that_raises_is_normal(app):
    class _Broken:
        async def level(self, _store: Any) -> str:
            raise RuntimeError("no reader")

    app.dependency_overrides[service_load.get_service_load_reader] = _Broken
    response = await _get(app)
    assert (response.status_code, response.json()) == (200, {"level": "normal"})


def test_the_whole_app_serves_one_reader():
    assert service_load.get_service_load_reader() is service_load.get_service_load_reader()
