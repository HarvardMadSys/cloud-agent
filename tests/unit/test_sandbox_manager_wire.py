"""Both senders describe a retained group the way the Sandbox Manager reads it."""

from __future__ import annotations

import json
from dataclasses import fields
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from tests.support.owners import CONNECTION_ID, connection_row
from tests.support.session_requests import fork_receipt

from cloud_agent.application.turns import session_fork
from cloud_agent.sandbox_manager.sandbox_manager_client import (
    SandboxManagerClient,
    identity_from_row,
)
from cloud_agent_host.container.chat_sandbox import ChatSandboxSpec
from cloud_agent_host.member_manifest import SharedMemberManifest
from cloud_agent_host.sandbox_manager_client import _group_identity
from cloud_agent_shared.contract.manager_sessions import SharedForkRequest
from cloud_agent_shared.contract.manager_start import SharedSandboxIdentityRequest
from cloud_agent_shared.fork_prompt import ForkPrompt, fork_prompt
from cloud_agent_shared.sandbox_manager_wire import MEMBER_FIELDS, member_manifest

#: One member as the control plane's sandbox read shape carries it, with the
#: fields only the control plane uses.
_DURABLE_MEMBER = {
    "thread_id": "athr_origin",
    "native_session_id": "native-origin",
    "native_state": "ready",
    "context_status": "live",
    "activation_generation": 3,
    "process_generation": 2,
    "residency_generation": 5,
    "resident_state": "live",
    "resident_slot_id": 0,
    "active_attempt_id": 41,
    "admitted_job_id": "ajob_admitted",
    "admitted_at": None,
    "last_settled_job_id": "ajob_settled",
    "forked_from_thread_id": None,
    "fork_anchor_job_id": None,
}

#: The group as the control plane reads it.
_ROW = {
    "sandbox_id": "asbx_shared",
    "generation": 2,
    "origin_thread_id": "athr_origin",
    "runtime_id": "codex",
    "runtime_version": "0.145.0",
    "sandbox_image_digest": "sha256:image",
    "container_id": "container-shared",
    "resident_slot_capacity": 8,
    "memory_limit": "4g",
    "cpu_limit": "2",
    "disk_limit_mib": 16384,
    "stop_timeout_seconds": 10,
    "start_seq": 7,
    "group_members": [_DURABLE_MEMBER],
}


def test_the_supervisor_keeps_exactly_the_wire_member_fields():
    assert tuple(field.name for field in fields(SharedMemberManifest)) == MEMBER_FIELDS


def test_a_manifest_carries_only_the_wire_fields():
    (member,) = member_manifest([_DURABLE_MEMBER])
    assert tuple(member) == MEMBER_FIELDS
    assert member["residency_generation"] == 5
    # A field the record lacks is left to the receiver's default.
    (partial,) = member_manifest([{"thread_id": "athr_origin", "resident_slot_id": 0}])
    assert partial == {"thread_id": "athr_origin", "resident_slot_id": 0}


def test_the_control_planes_identity_is_one_the_sandbox_manager_accepts():
    identity = identity_from_row(_ROW, members=member_manifest(_ROW["group_members"]))

    request = SharedSandboxIdentityRequest.model_validate(identity)

    assert request.expected_container_id == "container-shared"
    assert request.stop_timeout_s == 10
    assert request.start_seq == 7
    assert request.members[0].model_dump() == member_manifest([_DURABLE_MEMBER])[0]


def test_the_runners_identity_is_one_the_sandbox_manager_accepts():
    spec = ChatSandboxSpec(
        thread_id="athr_origin",
        sandbox_id="asbx_shared",
        generation=2,
        runtime_id="codex",
        runtime_version="0.145.0",
        sandbox_image_digest="sha256:image",
        disk_limit_mib=16384,
        resident_slot_capacity=8,
    )
    identity = _group_identity(
        spec,
        members=member_manifest([_DURABLE_MEMBER]),
        expected_container_id="container-shared",
    )

    request = SharedSandboxIdentityRequest.model_validate(identity)

    assert request.origin_thread_id == "athr_origin"
    assert request.disk_limit_mib == 16384
    assert request.members[0].thread_id == "athr_origin"


#: The Fork's source as the store reads it now. The group has moved on from
#: the generation and container the Fork recorded.
_THREAD_SANDBOX = {
    **_ROW,
    "thread_id": "athr_origin",
    "host": "runner-a",
    "generation": 7,
    "container_id": "container-current",
    "resident_slot_id": 0,
}

#: The Fork's own ``agent_session_forks`` row. Its ``generation`` counts the
#: row and starts at 1; the group generation it recorded is ``sandbox_generation``.
_FORK_ROW = {
    "id": "asfork_1",
    "generation": 1,
    "sandbox_id": "asbx_shared",
    "sandbox_generation": 5,
    "container_id": "container-recorded",
    "runtime_id": "codex",
    "runtime_version": "0.145.0",
    "source_thread_id": "athr_origin",
    "source_native_session_id": "native-origin",
    "target_thread_id": "athr_target",
    "target_resident_slot_id": 1,
    "state": "preparing",
}

#: The Fork as ``_session_fork_details`` returns it: its row, with the thread
#: sandbox's fields under every key the row lacks.
_FORK_OPERATION = {
    **_THREAD_SANDBOX,
    **_FORK_ROW,
    "thread_sandbox": _THREAD_SANDBOX,
    "source_job": {
        "user_id": "owner",
        "model": "model-1",
        "task_prompt": "build it",
        "runtime": "claude-code",
        "thread_id": "athr_origin",
        "model_connection_id": CONNECTION_ID,
    },
    "source_native_turn_no": 1,
    "latest_native_turn_no": 1,
    "prompt_nth": 1,
    "prompt_of": 1,
    "prompt_interrupted_to": 0,
    "prompt_interrupted_after": 0,
    "own_sandbox_id": None,
    "files_point": None,
}


@pytest.fixture
def fork_bodies(monkeypatch) -> list[dict[str, Any]]:
    """Every body a Fork sends the Sandbox Manager to fork, through the real client."""
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "fork-wire-encryption-key")
    bodies: list[dict[str, Any]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        _, _, thread_id, action = request.url.path.split("/")
        sent = json.loads(request.content)
        if action == "register":
            known = {"ok": True, "sandbox_id": sent["sandbox_id"], "member_count": 1}
            return httpx.Response(200, json=known)
        bodies.append(sent)
        return httpx.Response(200, json=fork_receipt(thread_id, sent))

    sandbox_manager = SandboxManagerClient(
        "http://sandbox_manager",
        "secret",
        client=httpx.AsyncClient(transport=httpx.MockTransport(answer)),
    )
    monkeypatch.setattr(
        session_fork, "sandbox_manager_for_job", AsyncMock(return_value=sandbox_manager)
    )
    return bodies


async def _materialize(operation: dict[str, Any]) -> None:
    """Take ``operation`` through every store step to the host's receipt."""

    async def fence_workspace_start(*, thread_id: str, host: str, generation: int):
        recorded = (thread_id, host, generation) == ("athr_origin", "runner-a", 5)
        return ("running", 9) if recorded else ("moved", None)

    residencies = {
        role: {
            "thread_id": thread_id,
            "user_id": "owner",
            "model": "model-1",
            "generation": 2,
        }
        for role, thread_id in (("source", "athr_origin"), ("target", "athr_target"))
    }
    store = SimpleNamespace(
        host_pool=object(),
        model_connections=SimpleNamespace(
            get_model_connection=AsyncMock(
                return_value=connection_row("owner", models=("model-1",))
            ),
            bind_residency=AsyncMock(return_value=True),
        ),
        sandbox=SimpleNamespace(fence_workspace_start=fence_workspace_start),
        session_fork=SimpleNamespace(
            claim_session_fork_materialization=AsyncMock(return_value=True),
            establish_session_fork_residencies=AsyncMock(return_value=residencies),
            record_session_fork_materialized=AsyncMock(return_value={"state": "materialized"}),
        ),
    )
    await session_fork.materialize_session_fork(operation, job_id="ajob_source", job_store=store)


async def test_the_fork_sends_the_group_generation_and_container_it_recorded(fork_bodies):
    """Not its row's own ``generation``, and not the container the group holds now."""
    await _materialize(_FORK_OPERATION)

    (body,) = fork_bodies
    request = SharedForkRequest.model_validate(body)
    assert request.generation == 5
    assert request.expected_container_id == "container-recorded"
    assert request.start_seq == 9, "the count this Fork took, not the one its row was read with"


async def test_the_fork_sends_how_the_interrupted_runs_lie_around_its_message(fork_bodies):
    interrupted = {"interrupted_run": True, "interrupted_to": 1, "interrupted_after": 2}
    await _materialize({**_FORK_OPERATION, **interrupted})

    request = SharedForkRequest.model_validate(fork_bodies[0])
    assert request.latest_native_turn_no == 1
    assert (request.interrupted_to, request.interrupted_after) == (1, 2)


#: The same Fork with no container on record.
_NO_CONTAINER = {key: value for key, value in _FORK_OPERATION.items() if key != "container_id"}


@pytest.mark.parametrize(
    "operation",
    [_NO_CONTAINER, {**_NO_CONTAINER, "container_id": None}, {**_NO_CONTAINER, "container_id": ""}],
    ids=["absent", "null", "empty"],
)
async def test_a_fork_without_its_recorded_container_is_never_sent(fork_bodies, operation):
    """The host reads a null expected container as no expectation, and would not check it."""
    with pytest.raises(KeyError, match="container_id"):
        await _materialize(operation)

    assert not fork_bodies


@pytest.mark.parametrize("runtime", ["claude-code", "codex", "kilo", "opencode", "pi"])
async def test_the_fork_names_the_prompt_that_claudes_history_is_searched_for(fork_bodies, runtime):
    alike = {"prompt_nth": 2, "prompt_of": 4, "prompt_interrupted_after": 1}
    await _materialize({**_FORK_OPERATION, "runtime_id": runtime, **alike})

    prompt = SharedForkRequest.model_validate(fork_bodies[0]).prompt
    if runtime == "claude-code":
        assert prompt is not None
        assert ForkPrompt(**prompt.model_dump()) == fork_prompt("build it", 2, 4, 0, 1)
    else:
        assert prompt is None
    assert "build it" not in str(fork_bodies[0]), "the text itself is not sent"


async def test_a_prompt_that_cannot_be_compared_leaves_the_fork_to_the_count(fork_bodies):
    """The database trims less from a text than Python, so it may not find the turn itself."""
    interrupted = {"interrupted_run": True, "interrupted_to": 0, "interrupted_after": 0}
    await _materialize({**_FORK_OPERATION, **interrupted, "prompt_nth": 0, "prompt_of": 0})

    request = SharedForkRequest.model_validate(fork_bodies[0])
    assert request.prompt is None
    assert request.latest_native_turn_no == 1
