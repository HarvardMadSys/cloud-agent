"""What a browser may keep of an owner's reads, and when it may use what it kept."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from tests.support.fake_storage import _OTHER, _OWNER
from tests.support.jobs import (
    _api_key_secret as _api_key_secret,
    _build_app,
    _create_job,
    _thread_of,
    store as store,
)
from tests.support.services import use_services
from tests.support.trajectories import trajectory_of

from cloud_agent.accounts.agent_access import AgentAccess
from cloud_agent.api._owner_auth import authenticate_agent_owner
from cloud_agent.api.deps import get_owner_directory
from cloud_agent.app import create_app
from cloud_agent_shared.trajectory.spans import Span

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from tests.support.fake_storage import FakeStorage

pytestmark = pytest.mark.asyncio

_KEPT = "private, no-cache"


@pytest.fixture()
def signed_in() -> dict[str, Any]:
    """The account the browser is signed in to and what it may do, which a test may change."""
    return {"user_id": _OWNER, "permissions": ["agent.use"]}


@pytest.fixture()
async def client(store: FakeStorage, signed_in: dict[str, Any]) -> AsyncIterator[AsyncClient]:
    def identity() -> dict[str, Any]:
        if signed_in["user_id"] is None:
            raise HTTPException(401, "Missing authentication token.")
        return {"user_id": signed_in["user_id"], "authenticated": True}

    async def access(user_id: str) -> AgentAccess:
        held = signed_in["permissions"]
        return AgentAccess(allowed="agent.use" in held, permissions=held)

    app = _build_app(store)
    app.dependency_overrides[authenticate_agent_owner] = identity
    app.dependency_overrides[get_owner_directory] = lambda: SimpleNamespace(agent_access=access)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as opened:
        yield opened


def _do(store: FakeStorage, job_id: str, *names: str) -> None:
    """Let the job's one attempt call a tool of each name."""
    [held] = store.attempt_trajectories.get(job_id) or [trajectory_of()]
    calls = [
        Span(no=no, kind="tool", name=name, opened=no)
        for no, name in enumerate(names, start=len(held.spans) + 1)
    ]
    store.attempt_trajectories[job_id] = [trajectory_of(*held.spans, *calls)]


async def test_an_unchanged_page_of_a_trajectory_is_not_sent_again(client, store):
    job_id = await _create_job(client)
    _do(store, job_id, "Read")
    path = f"/v1/agent/jobs/{job_id}/thread/trajectory"

    first = await client.get(path)
    tag = first.headers["etag"]
    assert first.status_code == 200
    assert first.headers["content-type"] == "application/json"
    assert first.headers["cache-control"] == _KEPT
    assert first.headers["vary"] == "Cookie, Authorization"
    # Weak: the edge compresses the body.
    assert tag.startswith('W/"')

    # As sent, as a strong tag, and among others.
    for held in (tag, tag.removeprefix("W/"), f'W/"another", {tag}'):
        again = await client.get(path, headers={"If-None-Match": held})
        assert (again.status_code, again.content) == (304, b""), held
        # What the browser stores beside the body it kept.
        for header in ("etag", "cache-control", "vary"):
            assert again.headers[header] == first.headers[header]

    _do(store, job_id, "Bash")
    grown = await client.get(path, headers={"If-None-Match": tag})
    assert grown.status_code == 200
    [log] = grown.json()["attempts"]
    assert [span["name"] for span in log["spans"]] == ["Read", "Bash"]
    assert grown.headers["etag"] != tag


async def test_a_tag_admits_nobody(client, store, signed_in):
    """A browser that changed accounts still holds the last one's answers and their tags."""
    job_id = await _create_job(client)
    _do(store, job_id, "Read")
    path = f"/v1/agent/jobs/{job_id}/thread/trajectory"
    held = {"If-None-Match": (await client.get(path)).headers["etag"]}
    assert (await client.get(path, headers=held)).status_code == 304

    for now, status in (
        ({"user_id": _OTHER}, 404),
        ({"user_id": None}, 401),
        ({"permissions": []}, 403),
    ):
        before = dict(signed_in)
        signed_in.update(now)
        refused = await client.get(path, headers=held)
        assert refused.status_code == status, (now, refused.text)
        assert "etag" not in refused.headers
        signed_in.update(before)

    for job in store.jobs.values():
        if job["thread_id"] == _thread_of(store, job_id):
            job["deleted_at"] = datetime.now(UTC)
    assert (await client.get(path, headers=held)).status_code == 404


@pytest.mark.parametrize("path", ["config", "projects", "projects?archived=true"])
async def test_a_small_owner_read_is_not_kept(client, store, monkeypatch, path):
    monkeypatch.setattr(store, "list_projects", AsyncMock(return_value=[]))
    answer = await client.get(f"/v1/agent/{path}")
    assert answer.status_code == 200, answer.text
    assert answer.headers["cache-control"] == "no-store"
    assert "etag" not in answer.headers


@pytest.mark.parametrize("path", ["config", "projects", "skills", "skills/1"])
async def test_the_refusal_of_a_small_owner_read_is_not_kept(path):
    app = create_app()
    use_services(app)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as anonymous:
        refused = await anonymous.get(f"/v1/agent/{path}")
    assert refused.status_code == 401, refused.text
    assert refused.headers["cache-control"] == "no-store"
