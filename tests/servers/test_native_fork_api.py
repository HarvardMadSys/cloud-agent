"""A native Fork through its route: a new CLI session, in a sandbox of its own or its source's."""

# ruff: noqa: F811
from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import pytest
from httpx import ASGITransport, AsyncClient
from tests.support.jobs import (  # noqa: F401 - shared pytest fixtures
    _api_key_secret,
    _build_app,
    _create_job,
    _send,
    store,
)

from cloud_agent.sandbox_manager import sandbox_manager_routing

if TYPE_CHECKING:
    from tests.support.fake_storage import FakeStorage

pytestmark = pytest.mark.asyncio


class _RegisteringManager:
    """Knows every group it is told of, as a host does before it is asked to fork."""

    async def register_shared_sandbox(self, _sandbox: dict[str, Any]) -> dict[str, Any]:
        return {"ok": True}


def _made_copy(request: dict[str, Any]) -> dict[str, Any] | None:
    """The host's word on the sandbox a Fork asked it to make."""
    wanted = request["copy_to"]
    if wanted is None:
        return None
    return {
        "sandbox_id": wanted["sandbox_id"],
        "container_id": "container-own",
        "container_name": "own",
        "files": "point" if wanted["point"] else "now",
    }


@pytest.mark.parametrize("with_plugins, lease_seconds", [(False, 210), (True, 990)])
async def test_shared_chat_fork_creates_two_native_sessions_in_one_container(
    store: FakeStorage, monkeypatch, with_plugins: bool, lease_seconds: int
):
    """Clicking Fork immediately materializes a sibling process, not a clone."""

    class SandboxManager(_RegisteringManager):
        def __init__(self) -> None:
            self.calls: list[tuple[str, dict[str, Any]]] = []

        async def fork_shared_session(self, source_thread_id: str, **kwargs: Any):
            self.calls.append((source_thread_id, kwargs))
            assert kwargs["identity"]["expected_container_id"] == "container-shared"
            assert kwargs["identity"]["disk_limit_mib"] == 16384
            assert kwargs["identity"]["origin_thread_id"] == source_thread_id
            assert kwargs["source_native_session_id"] == "native-session-source"
            assert kwargs["source_native_turn_no"] == 1
            assert kwargs["target_thread_id"] != source_thread_id
            assert kwargs["source_launch"]["plugins"] == plugins
            assert kwargs["target_launch"]["plugins"] == plugins
            return {
                "operation_id": kwargs["operation_id"],
                "sandbox_id": kwargs["identity"]["sandbox_id"],
                "sandbox_generation": kwargs["identity"]["generation"],
                "container_id": kwargs["identity"]["expected_container_id"],
                "runtime_id": kwargs["identity"]["runtime_id"],
                "runtime_version": kwargs["identity"]["runtime_version"],
                "source_thread_id": source_thread_id,
                "source_native_session_id": kwargs["source_native_session_id"],
                "target_thread_id": kwargs["target_thread_id"],
                "target_native_session_id": "native-session-child",
                "target_resident_slot_id": kwargs["target_slot_id"],
                "source_residency_generation": kwargs["source_launch"]["residency_generation"],
                "target_residency_generation": kwargs["target_launch"]["residency_generation"],
                "source_process_generation": 7,
                "target_process_generation": 1,
                "copy": _made_copy(kwargs),
            }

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
    assert sandbox_manager.calls[0][1]["copy_to"] is None
    assert next(iter(store.session_forks.values()))["coordinator_lease_seconds"] == lease_seconds
    assert len(sandbox_manager.calls) == 1


@pytest.mark.parametrize(
    ("point", "files"), [("0123456789abcdef", "then"), (None, "now")], ids=["saved", "not-saved"]
)
async def test_a_fork_of_an_earlier_turn_copies_the_files_that_turn_left(
    store: FakeStorage, monkeypatch, point: str | None, files: str
):
    """The host receives the selected prefix, not an implicit latest fork."""

    class SandboxManager(_RegisteringManager):
        def __init__(self) -> None:
            self.native_turns: list[tuple[int, int | None]] = []
            self.copies: list[dict[str, Any] | None] = []

        async def fork_shared_session(self, source_thread_id: str, **kwargs: Any):
            self.copies.append(kwargs["copy_to"])
            self.native_turns.append(
                (kwargs["source_native_turn_no"], kwargs["latest_native_turn_no"])
            )
            return {
                "operation_id": kwargs["operation_id"],
                "sandbox_id": kwargs["identity"]["sandbox_id"],
                "sandbox_generation": kwargs["identity"]["generation"],
                "container_id": kwargs["identity"]["expected_container_id"],
                "runtime_id": kwargs["identity"]["runtime_id"],
                "runtime_version": kwargs["identity"]["runtime_version"],
                "source_thread_id": source_thread_id,
                "source_native_session_id": kwargs["source_native_session_id"],
                "target_thread_id": kwargs["target_thread_id"],
                "target_native_session_id": "native-session-at-turn-one",
                "target_resident_slot_id": kwargs["target_slot_id"],
                "source_residency_generation": kwargs["source_launch"]["residency_generation"],
                "target_residency_generation": kwargs["target_launch"]["residency_generation"],
                "source_process_generation": 3,
                "target_process_generation": 1,
                "copy": _made_copy(kwargs),
            }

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
    # The host compares Claude's history with the chat, though no run was cut short.
    [(turn_no, numbered)] = sandbox_manager.native_turns
    assert turn_no == 1
    assert numbered is not None
    assert sandbox_manager.copies == [{"sandbox_id": "asbx_own", "start_seq": 1, "point": point}]
    assert response.json()["fork_files"] == files
    assert second["thread_id"] == first["thread_id"]


async def test_same_native_fork_request_has_one_external_coordinator(
    store: FakeStorage, monkeypatch
):
    """Two API workers must not rotate residencies or fork the CLI twice."""

    started = asyncio.Event()
    finish = asyncio.Event()

    class SandboxManager(_RegisteringManager):
        calls = 0

        async def fork_shared_session(self, source_thread_id: str, **kwargs: Any):
            self.calls += 1
            started.set()
            await finish.wait()
            return {
                "operation_id": kwargs["operation_id"],
                "sandbox_id": kwargs["identity"]["sandbox_id"],
                "sandbox_generation": kwargs["identity"]["generation"],
                "container_id": kwargs["identity"]["expected_container_id"],
                "runtime_id": kwargs["identity"]["runtime_id"],
                "runtime_version": kwargs["identity"]["runtime_version"],
                "source_thread_id": source_thread_id,
                "source_native_session_id": kwargs["source_native_session_id"],
                "target_thread_id": kwargs["target_thread_id"],
                "target_native_session_id": "native-session-child",
                "target_resident_slot_id": kwargs["target_slot_id"],
                "source_residency_generation": kwargs["source_launch"]["residency_generation"],
                "target_residency_generation": kwargs["target_launch"]["residency_generation"],
                "source_process_generation": 2,
                "target_process_generation": 1,
                "copy": _made_copy(kwargs),
            }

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
