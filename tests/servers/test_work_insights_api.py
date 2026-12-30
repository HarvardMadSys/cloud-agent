"""The home page's insights are derived for their owner on every read."""

from __future__ import annotations

import threading
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from tests.support.owners import SESSIONS, use_session_secret
from tests.support.storage import capability_mock, partial_storage

from cloud_agent.api import work_insights
from cloud_agent.api.deps import get_owner_directory, get_storage
from cloud_agent.domain.agent_access import AgentAccess
from cloud_agent.profile.user_avatar import generate_user_avatar

PATH = "/v1/agent/insights"


@pytest.fixture()
def app(monkeypatch):
    use_session_secret(monkeypatch)
    application = FastAPI()
    application.include_router(work_insights.router)
    repository = capability_mock("work_insights")
    repository.recent_requests.return_value = ["Fix the login crash in the React frontend"]
    gateway = AsyncMock()
    gateway.agent_access.side_effect = lambda owner: AgentAccess(
        allowed=True, permissions=["agent.use"]
    )
    application.dependency_overrides[get_owner_directory] = lambda: gateway
    profiles = capability_mock("user_profile")
    profiles.companions.return_value = {}
    store = partial_storage(
        local_accounts=SESSIONS, work_insights=repository, user_profile=profiles
    )
    application.state.profiles = profiles
    application.dependency_overrides[get_storage] = lambda: store
    application.state.repository = repository
    return application


async def test_insights_are_the_owners_and_never_cached(app):
    session = SESSIONS.sign_in("owner-1")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://agent.example"
    ) as http:
        read = await http.get(PATH, headers={"Authorization": f"Bearer {session}"})
        anonymous = await http.get(PATH)
    assert read.status_code == 200 and anonymous.status_code == 401
    assert read.headers["cache-control"] == "no-store"
    body = read.json()
    assert [item["id"] for item in body["suggestions"]] == [
        "acceptance-checks",
        "verification",
        "reproduction",
    ]
    assert body["avatar"]["data_url"].startswith("data:image/svg+xml")
    app.state.repository.recent_requests.assert_awaited_once_with("owner-1", 50)


async def test_the_avatar_is_the_companion_the_owner_chose_in_the_habitat_of_their_work(app):
    session = SESSIONS.sign_in("owner-1")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://agent.example"
    ) as http:
        for companion in ("eevee", "squirtle"):
            app.state.profiles.companions.return_value = {"owner-1": companion}
            read = await http.get(PATH, headers={"Authorization": f"Bearer {session}"})
            avatar = read.json()["avatar"]
            assert avatar["species"] == companion
            assert (
                avatar["data_url"] != generate_user_avatar("owner-1", companion=companion).data_url
            )


async def test_insights_are_derived_off_the_event_loop(app, monkeypatch):
    derived_on: list[int] = []
    derive = work_insights.current_insights

    def recording(*args):
        derived_on.append(threading.get_ident())
        return derive(*args)

    monkeypatch.setattr(work_insights, "current_insights", recording)
    session = SESSIONS.sign_in("owner-1")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://agent.example"
    ) as http:
        read = await http.get(PATH, headers={"Authorization": f"Bearer {session}"})
    assert read.status_code == 200
    assert len(derived_on) == 1 and derived_on[0] != threading.get_ident()
