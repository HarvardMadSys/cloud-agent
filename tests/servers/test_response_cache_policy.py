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

from cloud_agent.accounts.agent_access import AgentAccess
from cloud_agent.api._owner_auth import authenticate_agent_owner
from cloud_agent.api.deps import get_owner_directory
from cloud_agent.app import create_app

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from tests.support.fake_storage import FakeStorage

pytestmark = pytest.mark.asyncio

_KEPT = "private, no-cache"
_PAGES = ("events", "thread/events")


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


def _say(store: FakeStorage, job_id: str, *texts: str) -> None:
    """Add a message event to a job's log for each text."""
    for text in texts:
        number = len(store.events) + 1
        store.events.append(
            {
                "id": number,
                "job_id": job_id,
                "attempt_id": 1,
                "seq": number,
                "event_type": "message",
                "payload": {"text": text},
                "created_at": datetime(2026, 1, 1, tzinfo=UTC),
            }
        )


@pytest.mark.parametrize("page", _PAGES)
async def test_an_unchanged_event_page_is_not_sent_again(client, store, page):
    job_id = await _create_job(client)
    _say(store, job_id, "first")
    path = f"/v1/agent/jobs/{job_id}/{page}"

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

    _say(store, job_id, "second")
    grown = await client.get(path, headers={"If-None-Match": tag})
    assert grown.status_code == 200
    assert [event["payload"]["text"] for event in grown.json()["events"]] == ["first", "second"]
    assert grown.headers["etag"] != tag


async def test_each_page_of_a_long_log_has_its_own_tag(client, store):
    job_id = await _create_job(client)
    _say(store, job_id, "one", "two", "three")
    path = f"/v1/agent/jobs/{job_id}/thread/events?limit=2"

    first = await client.get(path)
    second = await client.get(f"{path}&after={first.json()['next_cursor']}")
    assert first.headers["etag"] != second.headers["etag"]

    # A log only grows, so a full page never changes, and the last one does.
    _say(store, job_id, "four")
    held = {"If-None-Match": first.headers["etag"]}
    assert (await client.get(path, headers=held)).status_code == 304
    held = {"If-None-Match": second.headers["etag"]}
    last = await client.get(f"{path}&after=2", headers=held)
    assert [event["payload"]["text"] for event in last.json()["events"]] == ["three", "four"]


@pytest.mark.parametrize("page", _PAGES)
async def test_a_tag_admits_nobody(client, store, signed_in, page):
    """A browser that changed accounts still holds the last one's answers and their tags."""
    job_id = await _create_job(client)
    _say(store, job_id, "private")
    path = f"/v1/agent/jobs/{job_id}/{page}"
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


async def test_the_event_stream_has_no_tag(client, store):
    """A tag would need the whole stream first."""
    job_id = await _create_job(client)
    _say(store, job_id, "streamed")
    store.jobs[job_id]["state"] = "succeeded"

    async with client.stream(
        "GET", f"/v1/agent/jobs/{job_id}/stream", headers={"If-None-Match": "*"}
    ) as response:
        body = "".join([chunk async for chunk in response.aiter_text()])

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-cache, no-transform"
    assert "etag" not in response.headers
    assert "streamed" in body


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
