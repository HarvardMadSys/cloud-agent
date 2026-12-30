"""A Fork prepares its chat's environment on the host before it forks the session."""

# ruff: noqa: F811
from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import httpx
import pytest
from tests.support.jobs import (  # noqa: F401 - shared pytest fixtures
    _api_key_secret,
    _create_job,
    client,
    store,
)

from cloud_agent.environments.environments import (
    EnvironmentAccessRevoked,
    EnvironmentEncryptionError,
    EnvironmentNotFound,
)
from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient
from cloud_agent_shared.environment import BoundEnvironment
from cloud_agent_shared.sandbox_restore import START_FENCE_HEADER

if TYPE_CHECKING:
    from collections.abc import Callable

    from httpx import AsyncClient
    from tests.support.fake_storage import FakeStorage

pytestmark = pytest.mark.asyncio

_FENCE = 7


class _Host:
    """A sandbox manager behind the real client; ``refusals`` holds its answer to an action."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, str | None]] = []
        self.refusals: dict[str, httpx.Response] = {}
        self.registering: Callable[[], None] = lambda: None
        self.preparing = asyncio.Event()
        self.prepared = asyncio.Event()
        self.prepared.set()

    def client(self) -> SandboxManagerClient:
        transport = httpx.MockTransport(self._answer)
        return SandboxManagerClient(
            "http://sandbox-manager",
            "sandbox-manager-secret",
            client=httpx.AsyncClient(transport=transport),
        )

    async def _answer(self, request: httpx.Request) -> httpx.Response:
        action = request.url.path.rpartition("/")[2]
        if action == "health":
            return httpx.Response(200, json={"ok": True})
        if action == "register":
            self.registering()
            return self.refusals.get(action, httpx.Response(200, json={"ok": True}))
        self.requests.append((action, request.headers.get(START_FENCE_HEADER)))
        if action == "prepare":
            self.preparing.set()
            await self.prepared.wait()
        if action in self.refusals:
            return self.refusals[action]
        if action == "fork":
            receipt = {
                "operation_id": json.loads(request.content)["operation_id"],
                "target_native_session_id": "native-session-child",
                "source_process_generation": 2,
                "target_process_generation": 1,
            }
            return httpx.Response(200, json=receipt)
        prepared = {"binding_id": "aebd_one", "container_id": "c1", "boot_id": "b1", "steps": []}
        return httpx.Response(200, json=prepared)


@pytest.fixture
def host(monkeypatch: pytest.MonkeyPatch) -> _Host:
    host = _Host()
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _row: host.client())
    return host


async def _settled_chat(
    client: AsyncClient, store: FakeStorage, monkeypatch: pytest.MonkeyPatch
) -> str:
    """A settled turn in a retained sandbox whose chat has an environment with a script."""
    job_id = await _create_job(client)
    source = store.jobs[job_id]
    source.update(state="succeeded", environment_binding_id="aebd_one")
    source["thread_sandbox"] = {
        "thread_id": source["thread_id"],
        "sandbox_id": "asbx_shared",
        "host": "runner-a",
        "generation": 1,
        "activation_generation": 1,
        "container_id": "container-shared",
        "container_name": "chat-shared",
        "runtime_id": "claude-code",
        "runtime_version": "2.1.220",
        "native_session_id": "native-session-source",
        "resident_slot_id": 0,
        "resident_slot_capacity": 8,
        "state": "running",
        "start_seq": _FENCE - 1,
    }

    async def binding(_user_id: str, binding_id: str) -> BoundEnvironment:
        return BoundEnvironment(binding_id=binding_id, setup_script="npm ci")

    monkeypatch.setattr(store.environments, "get_environment_binding", binding, raising=False)
    return job_id


async def _fork(client: AsyncClient, job_id: str, key: str) -> httpx.Response:
    return await client.post(f"/v1/agent/jobs/{job_id}/fork", headers={"Idempotency-Key": key})


async def test_a_fork_names_its_start_fence_when_it_prepares_the_environment(
    client: AsyncClient, store: FakeStorage, monkeypatch: pytest.MonkeyPatch, host: _Host
) -> None:
    """The preparation may start the container, and the run's checkpoint needs its fence."""
    job_id = await _settled_chat(client, store, monkeypatch)

    forked = await _fork(client, job_id, "one")

    assert forked.status_code == 201, forked.text
    assert host.requests[0] == ("prepare", str(_FENCE))
    assert [action for action, _fence in host.requests] == ["prepare", "fork"]


async def test_a_fork_goes_on_although_the_preparations_answer_cannot_be_read(
    client: AsyncClient, store: FakeStorage, monkeypatch: pytest.MonkeyPatch, host: _Host
) -> None:
    """The host answers when the environment is ready, and the Fork needs no more of it."""
    job_id = await _settled_chat(client, store, monkeypatch)
    host.refusals["prepare"] = httpx.Response(200, json={"steps": "none"})

    assert (await _fork(client, job_id, "one")).status_code == 201


async def test_a_host_that_cannot_prepare_the_environment_fails_the_fork_with_its_reason(
    client: AsyncClient, store: FakeStorage, monkeypatch: pytest.MonkeyPatch, host: _Host
) -> None:
    job_id = await _settled_chat(client, store, monkeypatch)
    reason = "Environment preparation waits for active workspace operations"
    host.refusals["prepare"] = httpx.Response(409, json={"detail": reason})

    refused = await _fork(client, job_id, "one")
    host.refusals.clear()
    replayed = await _fork(client, job_id, "one")

    # The web app gives up a key only for this type, so the next click starts a new Fork.
    for answer in (refused, replayed):
        assert answer.status_code == 409, answer.text
        assert answer.json()["detail"]["error"] == {"type": "native_fork_failed", "message": reason}
    assert (await _fork(client, job_id, "two")).status_code == 201


async def test_a_repeated_request_leaves_a_fork_that_is_preparing_alone(
    client: AsyncClient, store: FakeStorage, monkeypatch: pytest.MonkeyPatch, host: _Host
) -> None:
    """Scripts can outlast the browser's patience, and the same click is then sent again."""
    job_id = await _settled_chat(client, store, monkeypatch)
    host.prepared.clear()
    first = asyncio.create_task(_fork(client, job_id, "same-click"))
    await asyncio.wait_for(host.preparing.wait(), timeout=30)

    repeated = await asyncio.wait_for(_fork(client, job_id, "same-click"), timeout=5)
    host.prepared.set()
    forked = await first

    assert repeated.status_code == 409
    assert repeated.json()["detail"]["error"]["type"] == "fork_in_progress"
    assert forked.status_code == 201, forked.text
    assert [action for action, _fence in host.requests] == ["prepare", "fork"]


async def test_a_failed_preparation_keeps_a_fork_whose_host_may_have_forked(
    client: AsyncClient, store: FakeStorage, monkeypatch: pytest.MonkeyPatch, host: _Host
) -> None:
    """A later request of the same Fork prepares again before it asks the host for the child."""
    job_id = await _settled_chat(client, store, monkeypatch)
    host.refusals["fork"] = httpx.Response(502, json={"detail": "the CLI did not answer"})
    assert (await _fork(client, job_id, "one")).status_code == 503
    (operation,) = store.session_forks.values()
    operation["coordinator_token"] = None  # the first request's lease ended
    host.refusals["prepare"] = httpx.Response(409, json={"detail": "busy"})

    refused = await _fork(client, job_id, "one")
    kept = operation["state"]
    host.refusals.clear()
    recovered = await _fork(client, job_id, "one")

    assert refused.json()["detail"]["error"] == {"type": "workspace_unavailable", "message": "busy"}
    assert kept == "preparing"
    assert recovered.status_code == 201, recovered.text


@pytest.mark.parametrize(
    "failure", [EnvironmentEncryptionError("cannot decrypt"), EnvironmentNotFound("no binding")]
)
async def test_an_environment_that_cannot_be_read_ends_the_fork(
    client: AsyncClient,
    store: FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
    host: _Host,
    failure: Exception,
) -> None:
    job_id = await _settled_chat(client, store, monkeypatch)
    with monkeypatch.context() as unreadable:
        unreadable.setattr(
            store.environments, "get_environment_binding", AsyncMock(side_effect=failure)
        )
        refused = await _fork(client, job_id, "one")

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["error"] == {
        "type": "native_fork_failed",
        "message": "This chat's environment could not be read.",
    }
    assert host.requests == []
    assert (await _fork(client, job_id, "two")).status_code == 201


@pytest.mark.parametrize(
    "now",
    [
        {"state": "cold"},
        {"state": "restoring"},
        {"state": "host_revoked"},
        {"host": "runner-b"},
        {"generation": 2},
    ],
    ids=lambda now: next(iter(now.values())),
)
async def test_a_fork_starts_nothing_for_a_chat_that_has_left_its_host(
    client: AsyncClient,
    store: FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
    host: _Host,
    now: dict[str, Any],
) -> None:
    """The group can move after its host has answered the registration."""
    job_id = await _settled_chat(client, store, monkeypatch)
    host.registering = lambda: store.jobs[job_id]["thread_sandbox"].update(now)

    refused = await _fork(client, job_id, "one")

    assert refused.json()["detail"]["error"] == {
        "type": "native_fork_failed",
        "message": "The source session changed before Fork could start.",
    }
    assert host.requests == []


async def test_a_host_that_refuses_the_group_counts_no_start(
    client: AsyncClient, store: FakeStorage, monkeypatch: pytest.MonkeyPatch, host: _Host
) -> None:
    job_id = await _settled_chat(client, store, monkeypatch)
    host.refusals["register"] = httpx.Response(503, json={"detail": "still starting"})

    refused = await _fork(client, job_id, "one")

    assert refused.json()["detail"]["error"]["type"] == "native_fork_failed"
    assert store.workspace_start_fences == []
    assert host.requests == []


async def test_a_client_that_reads_a_stream_hears_of_a_fork_before_it_is_made(
    client: AsyncClient, store: FakeStorage, monkeypatch: pytest.MonkeyPatch, host: _Host
) -> None:
    """A proxy gives up a request that is not answered while its files are copied."""
    job_id = await _settled_chat(client, store, monkeypatch)
    path = f"/v1/agent/jobs/{job_id}/fork"
    streaming = {"Accept": "text/event-stream"}

    made = await client.post(path, headers={**streaming, "Idempotency-Key": "one"})
    plain = await client.post(path, headers={"Idempotency-Key": "one"})

    assert made.headers["content-type"].startswith("text/event-stream")
    progress, answer = (
        json.loads(frame.partition("data: ")[2]) for frame in made.text.strip().split("\n\n")
    )
    assert progress == {"state": "making"}
    assert (answer["status"], answer["body"]["id"]) == (201, plain.json()["id"])
    assert (plain.status_code, plain.headers["content-type"]) == (201, "application/json")

    # What is refused before the host is asked has an answer at once.
    store.jobs[job_id]["state"] = "failed"
    refused = await client.post(path, headers={**streaming, "Idempotency-Key": "two"})
    assert (refused.status_code, refused.headers["content-type"]) == (409, "application/json")


@pytest.mark.parametrize("accept", ["application/json", "text/event-stream"])
async def test_a_team_left_during_a_fork_is_named_in_the_stream_as_in_a_plain_answer(
    client: AsyncClient,
    store: FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
    host: _Host,
    accept: str,
) -> None:
    job_id = await _settled_chat(client, store, monkeypatch)
    # An earlier request may still run on the host, so the Fork is not failed for good.
    monkeypatch.setattr(
        store.session_fork, "fail_unstarted_session_fork", AsyncMock(return_value=False)
    )
    monkeypatch.setattr(
        store.environments,
        "get_environment_binding",
        AsyncMock(side_effect=EnvironmentAccessRevoked("Research")),
    )

    answer = await client.post(
        f"/v1/agent/jobs/{job_id}/fork", headers={"Accept": accept, "Idempotency-Key": "one"}
    )

    status, body = answer.status_code, answer.text
    if accept == "text/event-stream":
        said = json.loads(body.strip().split("\n\n")[-1].partition("data: ")[2])
        status, body = said["status"], json.dumps(said["body"])
    assert status == 409
    assert "Research" in body
