"""Probes a turn's start no longer repeats once their answer cannot change."""

from __future__ import annotations

import threading
from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock

import pytest
from tests.support.owners import connection_access

from cloud_agent_host.claimed_job import ClaimedJob
from cloud_agent_host.container.chat_sandbox import (
    ChatSandboxManager,
    ChatSandboxSpec,
)
from cloud_agent_host.container.chat_sandbox_inspect import container_inspection
from cloud_agent_host.container.chat_sandbox_members import MEMBER_REAPER_TARGET
from cloud_agent_host.container.sandbox import ContainerBackend, SandboxError
from cloud_agent_host.control_plane_client import ControlPlane
from cloud_agent_host.member_setup.install_locks import install_lock
from cloud_agent_host.runtimes import get_runtime
from cloud_agent_host.turn import group_reservation, shared_live_attempt
from cloud_agent_shared import shared_protocol

if TYPE_CHECKING:
    from collections.abc import Callable


def _spec(generation: int = 3) -> ChatSandboxSpec:
    return ChatSandboxSpec(
        thread_id="athr_01",
        sandbox_id="asbx_01",
        generation=generation,
        runtime_id="claude-code",
        runtime_version="2.1.220",
        sandbox_image_digest="sha256:image-pinned",
    )


def _running(container_id: str) -> Any:
    return container_inspection(
        {"Id": container_id, "Name": "/chat", "State": {"Status": "running", "Running": True}}
    )


def _manager(monkeypatch, answers: list[int] | None = None):
    """A manager whose execs answer ``answers`` in order, then succeed."""
    manager = ChatSandboxManager(ContainerBackend(image="image", sandbox_namespace="ns"))
    execs: list[list[str]] = []
    pending = list(answers or [])

    def exec_capture(_spec, argv, **_kwargs):
        execs.append(argv)
        code = pending.pop(0) if pending else 0
        return SimpleNamespace(returncode=code, stdout=b"", stderr=b"")

    monkeypatch.setattr(manager.commands, "exec_capture", exec_capture)
    return manager, execs


def test_an_unproven_container_is_probed_every_time(monkeypatch):
    """Without the exact container a proof names, there is nothing to remember it by."""
    manager, execs = _manager(monkeypatch)
    spec = _spec()
    manager.exact.proven.record(_spec(generation=4), _running("container-other"))

    manager.ensure_member_process_reaper(spec)
    manager.ensure_member_process_reaper(spec)

    assert len(execs) == 2


def test_a_replacement_under_the_same_name_is_probed_again(monkeypatch):
    manager, execs = _manager(monkeypatch)
    spec = _spec()
    first = _running("container-one")
    manager.exact.proven.record(spec, first)
    manager.ensure_member_process_reaper(spec)
    assert manager.exact.proven.holds_helper(first, MEMBER_REAPER_TARGET)

    manager.exact.proven.forget(spec)
    assert not manager.exact.proven.holds_helper(first, MEMBER_REAPER_TARGET), (
        "forgetting a container forgets what was found in it"
    )
    manager.exact.proven.record(spec, _running("container-two"))
    manager.ensure_member_process_reaper(spec)
    manager.ensure_member_process_reaper(spec)

    assert len(execs) == 2


def test_a_missing_reaper_is_refused_and_not_remembered(monkeypatch):
    """The image ships the helper; a container without it is refused, not repaired."""
    manager, execs = _manager(monkeypatch, answers=[1, 0])
    spec = _spec()
    proven = _running("container-one")
    manager.exact.proven.record(spec, proven)

    with pytest.raises(SandboxError, match="no root-owned member-process-reaper"):
        manager.ensure_member_process_reaper(spec)
    assert not manager.exact.proven.holds_helper(proven, MEMBER_REAPER_TARGET)
    manager.ensure_member_process_reaper(spec)
    manager.ensure_member_process_reaper(spec)

    assert len(execs) == 2, "a refused probe is asked again; a found reaper is not"


def test_the_reaper_check_does_not_wait_behind_an_install_into_its_container(monkeypatch):
    """Runtime and MCP installs hold the container's install lock for minutes."""
    manager, _execs = _manager(monkeypatch)
    spec = _spec()
    manager.exact.proven.record(spec, _running("container-one"))

    with install_lock(spec.container_name):
        census = threading.Thread(
            target=manager.ensure_member_process_reaper, args=(spec,), daemon=True
        )
        census.start()
        census.join(5)
        assert not census.is_alive(), "the reaper check waited for the install lock"


_JOB = ClaimedJob(
    model_connection=connection_access("claude-code"),
    job_id="ajob_1",
    attempt_id=7,
    attempt_no=1,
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
        "sandbox_image_digest": "sha256:shared-image",
        "runtime_versions": dict(shared_protocol.SHARED_SANDBOX_RUNTIME_PINS),
        "runtime_versions_available": {
            key: [value] for key, value in shared_protocol.SHARED_SANDBOX_RUNTIME_PINS.items()
        },
        "helper_versions": dict(shared_protocol.SHARED_SANDBOX_HELPER_PINS),
    }


def _run_turn(
    monkeypatch,
    *,
    resident_state: str,
    has_binary: bool | Callable[[str], bool],
    runtime: str = "claude-code",
    manager: Mock | None = None,
    configure: Callable[[Mock], None] | None = None,
) -> tuple[Mock, Mock]:
    """Run one shared-live attempt against mocks; return the retained backend and finish."""
    backend = ContainerBackend(image="img")
    monkeypatch.setattr(backend, "version_stamp", _stamp)
    retained = Mock()
    retained.sandbox_metadata.return_value = {}
    if callable(has_binary):
        retained.has_binary.side_effect = has_binary
    else:
        retained.has_binary.return_value = has_binary
    manager = manager or Mock()
    monkeypatch.setattr(group_reservation, "ChatSandboxManager", lambda _backend: manager)
    monkeypatch.setattr(
        shared_live_attempt, "RetainedChatBackend", lambda *_args, **_kwargs: retained
    )
    monkeypatch.setattr(shared_live_attempt, "_resident_base_ready", lambda *_args: True)
    prepared = SimpleNamespace(import_into=lambda *_args, **_kwargs: "b" * 40, discard=lambda: None)
    monkeypatch.setattr(
        shared_live_attempt, "GitSourcePrefetch", lambda *_args, **_kwargs: prepared
    )
    monkeypatch.setattr(shared_live_attempt, "runtime_version_unavailable", lambda *_args: None)
    control = Mock(spec=ControlPlane)
    control.reserve_chat_sandbox.side_effect = lambda seed: {
        **seed,
        "thread_id": _JOB.thread_id,
        "generation": 1,
        "activation_generation": 3,
        "resident_slot_id": 4,
    }
    control.mark_chat_sandbox_running.return_value = {}
    control.establish_shared_residency.return_value = {"credential": "residency-grant"}
    supervisor = Mock()
    supervisor.acquire_shared.return_value = {
        "token": "lease",
        "container_id": "same-container",
        "activation_generation": 3,
        "context_status": "new",
        "resident_state": resident_state,
    }
    supervisor.initial_archive_status.return_value = {
        "enabled": False,
        "prepared": False,
        "stored": False,
    }
    supervisor.capture_initial_archive.return_value = {"enabled": False, "stored": False}
    supervisor.ensure_shared_resident.return_value = {
        "context_status": "new",
        "process_generation": 1,
    }
    supervisor.send_step.return_value = {"native_session_id": "native-1"}
    if configure is not None:
        configure(supervisor)
    monkeypatch.setattr(shared_live_attempt, "sandbox_manager_from_env", lambda: supervisor)
    monkeypatch.setattr(
        shared_live_attempt,
        "_stream_shared_agent_turn",
        lambda **_kwargs: shared_live_attempt._TurnOutcome(0, "", [], None, None),
    )
    finish = Mock()
    shared_live_attempt._run_shared_live_attempt(
        runtime=get_runtime(runtime),
        job=replace(_JOB, runtime=runtime),
        control=control,
        heart=SimpleNamespace(cancel_requested=False, lease_lost=False),
        backend=backend,
        host="host-a",
        finish_attempt=finish,
    )
    return retained, finish


def test_a_live_cli_is_not_asked_whether_its_binary_exists(monkeypatch):
    retained, finish = _run_turn(monkeypatch, resident_state="live", has_binary=False)

    retained.has_binary.assert_not_called()
    assert not any("is not installed" in str(call) for call in finish.call_args_list)


@pytest.mark.parametrize("resident_state", ["stopped", "lost"])
def test_a_cli_that_must_be_opened_still_needs_its_binary(monkeypatch, resident_state):
    retained, finish = _run_turn(monkeypatch, resident_state=resident_state, has_binary=False)

    retained.has_binary.assert_called_once_with(get_runtime("claude-code").binary)
    (outcome, detail), _kwargs = finish.call_args
    assert outcome == "failed"
    assert "is not installed" in detail


def test_a_vendor_release_is_on_no_path_until_its_member_copies_it_in(monkeypatch):
    """Muse Code is in no image: `runtime_install` puts the version on its member's PATH."""
    retained, finish = _run_turn(
        monkeypatch, resident_state="stopped", has_binary=False, runtime="muse"
    )

    retained.has_binary.assert_not_called()
    assert not any("is not installed" in str(call) for call in finish.call_args_list)


def test_the_binary_is_looked_for_while_the_workspace_is_opened_to_the_group(monkeypatch):
    """Neither exec can see the other; both end before the workspace is archived."""
    together = threading.Barrier(2, timeout=30)
    done: list[str] = []

    def look(_name: str) -> bool:
        together.wait()
        done.append("binary")
        return True

    def open_to_group(_spec: ChatSandboxSpec) -> None:
        together.wait()
        done.append("permissions")

    manager = Mock()
    manager.files.prepare_shared_workspace.side_effect = open_to_group

    def archive_last(supervisor: Mock) -> None:
        def capture(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
            done.append("archive")
            return {"enabled": False, "stored": False}

        supervisor.capture_initial_archive.side_effect = capture

    retained, finish = _run_turn(
        monkeypatch,
        resident_state="stopped",
        has_binary=look,
        manager=manager,
        configure=archive_last,
    )

    assert sorted(done[:2]) == ["binary", "permissions"]
    assert done[2:] == ["archive"]
    retained.has_binary.assert_called_once()
    assert not any("is not installed" in str(call) for call in finish.call_args_list)


def test_a_workspace_that_cannot_be_opened_to_the_group_still_fails_the_turn(monkeypatch):
    manager = Mock()
    manager.files.prepare_shared_workspace.side_effect = SandboxError(
        "permission preparation failed"
    )

    def no_archive(supervisor: Mock) -> None:
        supervisor.capture_initial_archive.side_effect = AssertionError("must not be archived")

    _retained, finish = _run_turn(
        monkeypatch,
        resident_state="stopped",
        has_binary=True,
        manager=manager,
        configure=no_archive,
    )

    assert finish.call_args.args[0] == "failed"
