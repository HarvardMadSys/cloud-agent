"""A request's log lines get the ids its caller was found to be allowed, and no others."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

# ruff: noqa: F811
from tests.servers import test_github_relay as github, test_model_relay as model
from tests.support.fake_storage import _OTHER, FakeStorage
from tests.support.jobs import (  # noqa: F401 - shared pytest fixtures
    _api_key_secret,
    _claim_body,
    _create_job,
    _events,
    _thread_of,
    client,
    store,
)
from tests.support.log_ids import AccessLines

from cloud_agent.tokens import mint_worker_token

pytestmark = pytest.mark.asyncio

_JOB_READS = ["", "/events", "/thread", "/thread/events", "/thread/stats"]


@pytest.mark.parametrize("read", _JOB_READS)
async def test_a_job_is_named_once_its_owner_asked(
    client: httpx.AsyncClient, store: FakeStorage, read: str
) -> None:
    job_id = await _create_job(client)
    lines = AccessLines.of(client)
    assert (await client.get(f"/v1/agent/jobs/{job_id}{read}")).status_code == 200
    store.jobs[job_id]["user_id"] = _OTHER
    assert (await client.get(f"/v1/agent/jobs/{job_id}{read}")).status_code == 404
    owned, foreign = lines.ids
    assert owned["job_id"] == job_id
    assert owned.get("thread_id") in (None, _thread_of(store, job_id))
    assert foreign == {}


async def test_a_new_job_is_named_with_its_conversation(
    client: httpx.AsyncClient, store: FakeStorage
) -> None:
    lines = AccessLines.of(client)
    job_id = await _create_job(client)
    assert lines.ids == [{"job_id": job_id, "thread_id": _thread_of(store, job_id)}]


async def test_a_conversation_is_named_once_its_owner_asked(
    client: httpx.AsyncClient, store: FakeStorage
) -> None:
    job_id = await _create_job(client)
    thread_id = _thread_of(store, job_id)
    lines = AccessLines.of(client)
    assert (await client.get(f"/v1/agent/threads/{thread_id}/messages")).status_code == 200
    store.jobs[job_id]["user_id"] = _OTHER
    assert (await client.get(f"/v1/agent/threads/{thread_id}/messages")).status_code == 404
    assert lines.ids == [{"thread_id": thread_id}, {}]


async def test_a_worker_is_named_by_its_verified_token(
    client: httpx.AsyncClient, store: FakeStorage
) -> None:
    lines = AccessLines.of(client)
    nothing = await client.post("/v1/agent/worker/claim", json=_claim_body())
    assert nothing.json() is None
    job_id = await _create_job(client)
    claimed = await client.post("/v1/agent/worker/claim", json=_claim_body())
    attempt_id = store.jobs[job_id]["current_attempt_id"]
    lines.ids[1:2] = []  # the job's creation

    async def report(token: str) -> int:
        answer = await client.post(
            f"/v1/agent/worker/jobs/{job_id}/events:batch",
            json=_events({"event_type": "message", "payload": {"text": "hello"}}),
            headers={"Authorization": f"Bearer {token}"},
        )
        return answer.status_code

    token = claimed.json()["worker_token"]
    other = mint_worker_token(job_id="ajob_other", attempt_id=9, lease_generation=1)
    assert await report(token) == 201
    assert await report(other) == 409
    assert await report(f"{token}x") == 401
    turn = {"job_id": job_id, "attempt_id": attempt_id}
    assert lines.ids == [{}, {**turn, "thread_id": _thread_of(store, job_id)}, turn, {}, {}]


async def _relayed(app: Any, method: str, url: str, token: str, **kwargs: Any) -> dict[str, Any]:
    lines = AccessLines(app)
    transport = httpx.ASGITransport(app=lines)
    async with httpx.AsyncClient(transport=transport, base_url="https://relay") as caller:
        await caller.request(method, url, headers={"Authorization": f"Bearer {token}"}, **kwargs)
    [ids] = lines.ids
    return ids


@pytest.mark.parametrize("running", [True, False])
async def test_the_model_relay_names_the_turn_it_verified(monkeypatch, running: bool) -> None:
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "model-relay-test-secret")
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", model._ROOT)
    async with model._upstream(model._Provider().handle) as upstream:
        ids = await _relayed(
            model._app(model._Store(running=running), upstream),
            "POST",
            "/v1/chat/completions",
            model._placeholder(),
            json={"model": "model-1", "messages": [{"role": "user", "content": "hi"}]},
        )
    assert ids == ({"job_id": "ajob_1", "attempt_id": 1, "thread_id": "athr_1"} if running else {})


@pytest.mark.parametrize("running", [True, False])
async def test_the_github_relay_names_the_turn_it_verified(monkeypatch, running: bool) -> None:
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "github-relay-test-secret")
    async with github._upstream(github._GitHub()) as upstream:
        ids = await _relayed(
            github._app(github._Store(running=running), upstream, None),
            "GET",
            "https://api.github.com/repos/owner/repo",
            github._placeholder(),
        )
    assert ids == ({"job_id": "ajob_1", "attempt_id": 1, "thread_id": "athr_1"} if running else {})
