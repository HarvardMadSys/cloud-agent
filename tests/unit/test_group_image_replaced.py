"""A reserved group that never got a container, after its image was replaced (#219).

An attempt can reserve a group and stop before Docker returns a container.
The next attempt creates the container from the image the group was reserved
with. When a deploy has replaced that locally built image, it is gone and
Docker cannot fetch it, so the turn is refused before any container work with
a reason the owner can act on, instead of Docker's "No such image".
"""

from __future__ import annotations

import subprocess
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from tests.support.owners import connection_access

from cloud_agent_host.claimed_job import ClaimedJob
from cloud_agent_host.container.chat_sandbox import ChatSandboxSpec
from cloud_agent_host.container.sandbox import ContainerBackend
from cloud_agent_host.turn import group_reservation
from cloud_agent_shared import shared_protocol

_PINNED = "sha256:" + "8" * 64
_PULLABLE = "registry.example.com/agent/sandbox@sha256:" + "8" * 64

_JOB = ClaimedJob(
    model_connection=connection_access("claude-code"),
    job_id="ajob_1",
    attempt_id=8,
    attempt_no=2,
    repo="o/n",
    base_sha="a" * 40,
    task_prompt="do it",
    runtime="claude-code",
    model="model",
    worker_token="ajt.a.b",
    thread_id="athr_1",
    runtime_version=shared_protocol.SHARED_SANDBOX_RUNTIME_PINS["claude-code"],
)


def _stamp(**_: object) -> dict[str, Any]:
    return {
        # The image this host runs now: a later build than the group's.
        "sandbox_image_digest": "sha256:" + "b" * 64,
        "runtime_versions": dict(shared_protocol.SHARED_SANDBOX_RUNTIME_PINS),
        "helper_versions": dict(shared_protocol.SHARED_SANDBOX_HELPER_PINS),
    }


def _existing(image: str, *, generation: int = 1, container_id: str | None = None) -> dict:
    existing: dict[str, Any] = {
        "runtime_id": "claude-code",
        "runtime_version": _JOB.runtime_version,
        "execution_profile": _JOB.execution_profile,
        "resident_slot_capacity": 4,
        "sandbox_id": "asbx_reserved",
        "generation": generation,
        "host": "host-a",
        "memory_limit": "6g",
        "cpu_limit": "3.5",
        "disk_limit_mib": 0,
        "sandbox_image_digest": image,
        "container_id": container_id,
    }
    existing["container_name"] = ChatSandboxSpec(
        thread_id=_JOB.thread_id or "",
        sandbox_id="asbx_reserved",
        generation=generation,
        runtime_id="claude-code",
        runtime_version=_JOB.runtime_version,
        sandbox_image_digest=image,
        resident_slot_capacity=4,
    ).container_name
    return existing


def _backend(monkeypatch, *, image_present: bool) -> tuple[ContainerBackend, list[list[str]]]:
    backend = ContainerBackend(image="img")
    monkeypatch.setattr(backend, "version_stamp", _stamp)
    calls: list[list[str]] = []

    def run(argv, **_kwargs):
        calls.append(list(argv))
        assert argv[1:3] == ["image", "inspect"], argv
        if image_present:
            return SimpleNamespace(returncode=0, stdout=_PINNED + "\n", stderr="")
        return SimpleNamespace(
            returncode=1, stdout="", stderr=f"Error response from daemon: No such image: {argv[-1]}"
        )

    monkeypatch.setattr(group_reservation.subprocess, "run", run)
    return backend, calls


def _plan(backend: ContainerBackend, existing: dict) -> group_reservation.GroupPlan:
    return group_reservation.plan_group(
        replace(_JOB, thread_sandbox=existing),
        backend=backend,
        host="host-a",
        settings={},
    )


def test_a_reserved_group_whose_image_is_gone_is_refused_before_any_container_work(
    monkeypatch,
):
    backend, calls = _backend(monkeypatch, image_present=False)

    with pytest.raises(group_reservation.GroupRefused) as refused:
        _plan(backend, _existing(_PINNED))

    assert str(refused.value) == group_reservation.IMAGE_REPLACED_BEFORE_CREATE
    assert "No such image" not in str(refused.value)
    assert calls == [["docker", "image", "inspect", "--format", "{{.Id}}", _PINNED]]


def test_a_reserved_group_whose_image_is_still_here_plans_from_that_image(monkeypatch):
    backend, calls = _backend(monkeypatch, image_present=True)

    plan = _plan(backend, _existing(_PINNED))

    # The group keeps its own image, not the one this host runs now.
    assert plan.seed_spec.sandbox_image_digest == _PINNED
    assert len(calls) == 1


@pytest.mark.parametrize(
    "existing",
    [
        # Docker fetches a pullable digest by itself when it creates the container.
        _existing(_PULLABLE),
        # A group with a container is adopted, or restored, by other paths.
        _existing(_PINNED, container_id="sha256:" + "c" * 64),
        # A moved group is recreated from its checkpoint, never from the bare image.
        _existing(_PINNED, generation=2),
    ],
    ids=["pullable", "has-container", "moved"],
)
def test_only_a_never_created_group_with_a_local_image_is_checked(monkeypatch, existing):
    backend, calls = _backend(monkeypatch, image_present=False)

    plan = _plan(backend, existing)

    assert plan.seed_spec.sandbox_image_digest == existing["sandbox_image_digest"]
    assert calls == []


def test_a_docker_that_cannot_answer_leaves_the_failure_to_the_creation(monkeypatch):
    backend = ContainerBackend(image="img")
    monkeypatch.setattr(backend, "version_stamp", _stamp)

    def run(*_args, **_kwargs):
        raise subprocess.TimeoutExpired(cmd="docker", timeout=30)

    monkeypatch.setattr(group_reservation.subprocess, "run", run)

    plan = _plan(backend, _existing(_PINNED))

    assert plan.seed_spec.sandbox_image_digest == _PINNED
