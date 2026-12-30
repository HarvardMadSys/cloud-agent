"""A native Fork through its route: a new CLI session, in a sandbox of its own or its source's."""

# ruff: noqa: F811
from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import pytest
from httpx import ASGITransport, AsyncClient
from tests.support.host_calls import AnswersCalls, Asked, answers
from tests.support.jobs import (  # noqa: F401 - shared pytest fixtures
    _api_key_secret,
    _build_app,
    _create_job,
    _send,
    store,
)
from tests.support.session_requests import fork_receipt

from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent.sandbox_manager.sandbox_commands import fork_timeout_s
from cloud_agent_shared.contract.manager_sessions import FORK_SESSION, SharedForkCopy

if TYPE_CHECKING:
    from tests.support.fake_storage import FakeStorage

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize("with_plugins, lease_seconds", [(False, 210), (True, 990)])
async def test_shared_chat_fork_creates_two_native_sessions_in_one_container(
    store: FakeStorage, monkeypatch, with_plugins: bool, lease_seconds: int
):
    """Clicking Fork immediately materializes a sibling process, not a clone."""

    class SandboxManager(AnswersCalls):
        def __init__(self) -> None:
            self.calls: list[Any] = []

        @answers(FORK_SESSION)
        async def fork(self, asked: Asked) -> dict[str, Any]:
            fork, source_thread_id = asked.request, asked.path["thread_id"]
            self.calls.append(fork)
            assert fork.expected_container_id == "container-shared"
            assert fork.disk_limit_mib == 16384
            assert fork.origin_thread_id == source_thread_id
            assert fork.source_native_session_id == "native-session-source"
            assert fork.source_native_turn_no == 1
            assert fork.target_thread_id != source_thread_id
            assert fork.source_launch["plugins"] == plugins
            assert fork.target_launch["plugins"] == plugins
            assert fork.source_launch["native_session_id"] == "native-session-source"
            assert fork.target_launch["native_session_id"] is None
            assert asked.timeout == lease_seconds - 30
            return fork_receipt(asked.path["thread_id"], FORK_SESSION.body(asked.request))

    sandbox_manager = SandboxManager()
    plugins = (
        [{"plugin": "reviewer@team-tools", "marketplace": "owner/plugins"}] if with_plugins else []
    )
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    app = _build_app(store)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        job_id = await _create_job(client)
        source = store.jobs[job_id]
        source["plugins"] = plugins
        source["state"] = "succeeded"
        source["thread_sandbox"] = {
            "thread_id": source["thread_id"],
            "sandbox_id": "asbx_shared",
            "host": "runner-a",
            "generation": 3,
            "activation_generation": 4,
            "container_id": "container-shared",
            "container_name": "chat-shared",
            "runtime_id": "claude-code",
            "runtime_version": "2.1.220",
            "sandbox_image_digest": "sha256:shared-image",
            "native_session_id": "native-session-source",
            "state": "running",
            "context_status": "live",
            "resident_slot_id": 0,
            "resident_slot_capacity": 8,
            "disk_limit_mib": 16384,
            "group_members": [],
        }

        response = await client.post(
            f"/v1/agent/jobs/{job_id}/fork",
            headers={"Idempotency-Key": "fork-on-click"},
        )
        # A lost success response remains idempotent after the host disappears.
        monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: None)
        retried = await client.post(
            f"/v1/agent/jobs/{job_id}/fork",
            headers={"Idempotency-Key": "fork-on-click"},
        )

    assert response.status_code == 201
    assert retried.status_code == 201
    assert retried.json()["id"] == response.json()["id"]
    forked = store.jobs[response.json()["id"]]
    assert forked["thread_id"] != source["thread_id"]
    assert forked["thread_sandbox"]["sandbox_id"] == source["thread_sandbox"]["sandbox_id"]
    assert forked["thread_sandbox"]["container_id"] == source["thread_sandbox"]["container_id"]
    assert forked["thread_sandbox"]["native_session_id"] == "native-session-child"
    assert response.json()["plugins"] == plugins
    assert response.json()["fork_files"] is None
    assert sandbox_manager.calls[0].copy_to is None
    assert next(iter(store.session_forks.values()))["coordinator_lease_seconds"] == lease_seconds
    assert len(sandbox_manager.calls) == 1


@pytest.mark.parametrize(
    ("point", "files"), [("0123456789abcdef", "then"), (None, "now")], ids=["saved", "not-saved"]
)
async def test_a_fork_of_an_earlier_turn_copies_the_files_that_turn_left(
    store: FakeStorage, monkeypatch, point: str | None, files: str
):
    """The host receives the selected prefix, not an implicit latest fork."""

    class SandboxManager(AnswersCalls):
        def __init__(self) -> None:
            self.native_turns: list[tuple[int, Any]] = []
            self.copies: list[Any] = []
            self.timeout: float | None = None

        @answers(FORK_SESSION)
        async def fork(self, asked: Asked) -> dict[str, Any]:
            fork = asked.request
            self.copies.append(fork.copy_to)
            self.timeout = asked.timeout
            self.native_turns.append((fork.source_native_turn_no, fork.latest_native_turn_no))
            return fork_receipt(asked.path["thread_id"], FORK_SESSION.body(asked.request))

    sandbox_manager = SandboxManager()
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    app = _build_app(store)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        first_id = await _create_job(client)
        first = store.jobs[first_id]
        first["state"] = "succeeded"
        first["thread_sandbox"] = {
            "thread_id": first["thread_id"],
            "sandbox_id": "asbx_shared_historical",
            "host": "runner-a",
            "generation": 2,
            "activation_generation": 2,
            "container_id": "container-shared-historical",
            "container_name": "chat-shared-historical",
            "runtime_id": "claude-code",
            "runtime_version": "2.1.220",
            "sandbox_image_digest": "sha256:shared-image",
            "native_session_id": "native-session-source",
            "state": "running",
            "context_status": "live",
            "resident_slot_id": 0,
            "resident_slot_capacity": 8,
            "group_members": [],
        }
        second_response = await _send(
            client, store, first_id, {"prompt": "a second completed turn"}
        )
        assert second_response.status_code == 201
        second = store.jobs[second_response.json()["job"]["id"]]
        second["state"] = "succeeded"
        second["files_point"] = point

        response = await client.post(
            f"/v1/agent/jobs/{first_id}/fork",
            json={"workspace": "own"},
            headers={"Idempotency-Key": "fork-historical-turn-one"},
        )

    assert response.status_code == 201
    forked = store.jobs[response.json()["id"]]
    assert forked["turn_no"] == 1
    assert forked["fork_source_job_id"] == first_id
    # No run was cut short, so the agent's history is taken as it is.
    assert sandbox_manager.native_turns == [(1, None)]
    assert sandbox_manager.copies == [
        SharedForkCopy(sandbox_id="asbx_own", start_seq=1, point=point)
    ]
    # The time to copy the files comes on top, and the operation is held for all of it.
    assert sandbox_manager.timeout == fork_timeout_s(plugins=False, own_files=True)
    (operation,) = store.session_forks.values()
    assert operation["coordinator_lease_seconds"] == sandbox_manager.timeout + 30
    assert response.json()["fork_files"] == files
    assert second["thread_id"] == first["thread_id"]


async def test_same_native_fork_request_has_one_external_coordinator(
    store: FakeStorage, monkeypatch
):
    """Two API workers must not rotate residencies or fork the CLI twice."""

    started = asyncio.Event()
    finish = asyncio.Event()

    class SandboxManager(AnswersCalls):
        calls = 0

        @answers(FORK_SESSION)
        async def fork(self, asked: Asked) -> dict[str, Any]:
            self.calls += 1
            started.set()
            await finish.wait()
            return fork_receipt(asked.path["thread_id"], FORK_SESSION.body(asked.request))

    sandbox_manager = SandboxManager()
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    app = _build_app(store)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        job_id = await _create_job(client)
        source = store.jobs[job_id]
        source["state"] = "succeeded"
        source["thread_sandbox"] = {
            "thread_id": source["thread_id"],
            "sandbox_id": "asbx_shared",
            "host": "runner-a",
            "generation": 1,
            "activation_generation": 1,
            "container_id": "container-shared",
            "runtime_id": "claude-code",
            "runtime_version": "2.1.220",
            "native_session_id": "native-session-source",
            "state": "running",
            "resident_slot_id": 0,
            "resident_slot_capacity": 8,
        }
        path = f"/v1/agent/jobs/{job_id}/fork"
        headers = {"Idempotency-Key": "same-click"}
        first = asyncio.create_task(client.post(path, headers=headers))
        await asyncio.wait_for(started.wait(), timeout=30)
        competing = await client.post(path, headers=headers)
        finish.set()
        completed = await first

    assert competing.status_code == 409
    assert competing.json()["detail"]["error"]["type"] == "fork_in_progress"
    assert competing.headers["retry-after"] == "2"
    assert completed.status_code == 201
    assert sandbox_manager.calls == 1
