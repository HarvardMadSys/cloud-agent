"""A terminal past its lifetime is the reaper's to close, never a request's."""

from __future__ import annotations

import functools
import os
import subprocess
import threading
import time
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from tests.support.sandbox_manager_stand_ins import RecordingTerminalProcess, RunningTerminalProcess
from tests.unit.test_agent_sandbox_manager import (
    _finish_within,
    _listed_session,
    _TerminalManager,
)

from cloud_agent_host.container.chat_sandbox_models import ChatSandboxSpec
from cloud_agent_host.container.environment_process import ActionUser
from cloud_agent_host.container.sandbox import ContainerBackend, SandboxError
from cloud_agent_host.container.sandbox_terminals import _RetainedTerminalProcess
from cloud_agent_host.terminal_session import _TerminalLimits, _TerminalSession


def test_a_shortened_terminal_lifetime_closes_terminals_already_past_it():
    terminals = _TerminalManager(idle_ttl_s=1800, hard_ttl_s=28800, max_sessions=8)
    process = RunningTerminalProcess()
    session = _TerminalSession(
        terminal_id="term_old",
        process=process,
        rows=24,
        cols=80,
        now=time.monotonic() - 600,
        idle_ttl_s=None,
        on_closed=None,
    )
    session.start()
    terminals._sessions["athr_source"] = {"term_old": session}

    terminals.reap()
    assert "athr_source" in terminals._sessions, "ten minutes is inside half an hour"

    terminals.configure(
        idle_ttl_s=300,
        hard_ttl_s=28800,
        max_sessions=8,
        max_sessions_per_workspace=4,
        limits=_TerminalLimits(),
    )
    assert terminals._reap_interval() == 30.0
    terminals.reap()
    assert "athr_source" not in terminals._sessions
    assert process.killed


class _SlowToKillTerminalProcess(RunningTerminalProcess):
    """A shell whose teardown waits to be released: a hangup, polling, then a kill."""

    def __init__(self) -> None:
        super().__init__()
        self.killing = threading.Event()
        self.release = threading.Event()

    def kill(self) -> None:
        self.killing.set()
        assert self.release.wait(60)
        super().kill()


def _started_session(terminals: _TerminalManager, workspace_id: str, process, tmp_path):
    session = _listed_session(terminals, workspace_id, process, tmp_path)
    session.start()
    return session


def test_a_keystroke_never_waits_on_an_expired_terminals_teardown(tmp_path):
    """Requests leave a terminal past its lifetime to the reaper, and treat it as gone."""
    terminals = _TerminalManager(idle_ttl_s=60, hard_ttl_s=3600, max_sessions=8)
    live = _started_session(terminals, "athr_source", RunningTerminalProcess(), tmp_path)
    slow = _SlowToKillTerminalProcess()
    expired = _started_session(terminals, "athr_other", slow, tmp_path)
    expired.last_active_at -= 120

    try:
        controlled, listed, listed_expired = _finish_within(
            1,
            lambda: (
                terminals.get_for_control("athr_source", live.id),
                terminals.list("athr_source"),
                terminals.list("athr_other"),
            ),
        )
        for lookup in (terminals.get, terminals.get_for_control):
            with pytest.raises(HTTPException) as gone:
                _finish_within(1, functools.partial(lookup, "athr_other", expired.id))
            assert gone.value.status_code == 404
        assert not slow.killing.is_set(), "a request began another terminal's teardown"
    finally:
        slow.release.set()

    assert controlled is live
    assert [row["id"] for row in listed] == [live.id]
    assert listed_expired == []
    terminals.reap()
    assert slow.killed
    assert "athr_other" not in terminals._sessions
    terminals.delete("athr_source", live.id)


def test_a_request_closes_the_expired_terminals_of_its_own_workspace_only(tmp_path):
    """Closing one waits for programs in its sandbox, so another workspace's is the reaper's."""
    terminals = _TerminalManager(idle_ttl_s=60, hard_ttl_s=3600, max_sessions=8)
    own, others = RunningTerminalProcess(), RunningTerminalProcess()
    for workspace_id, process in (("athr_source", own), ("athr_other", others)):
        _started_session(terminals, workspace_id, process, tmp_path).last_active_at -= 120
    backend = SimpleNamespace(
        base_env=dict, spawn_terminal=lambda *_args, **_kwargs: RunningTerminalProcess()
    )

    opened = terminals.create("athr_source", rows=24, cols=80, backend=backend)
    with pytest.raises(HTTPException) as unknown:
        terminals.output("athr_source", "term_none")

    assert unknown.value.status_code == 404
    assert own.killed
    assert not others.killed, "a request closed another workspace's terminal"
    assert [row["id"] for row in terminals.list("athr_source")] == [opened["id"]]
    terminals.reap()
    assert others.killed
    assert "athr_other" not in terminals._sessions
    terminals.delete("athr_source", opened["id"])


def test_a_terminal_that_cannot_be_closed_no_longer_keeps_its_sandbox_awake(tmp_path):
    """Its sandbox can then go idle, and stopping that ends what the close could not."""

    class Unending(RunningTerminalProcess):
        sandbox_stopped = False

        def kill(self) -> None:
            if not self.sandbox_stopped:
                raise SandboxError("terminal cannot receive HUP")
            super().kill()

    terminals = _TerminalManager(idle_ttl_s=60, hard_ttl_s=3600, max_sessions=8)
    process = Unending()
    session = _started_session(terminals, "athr_source", process, tmp_path)
    released: list[float] = []
    session._on_closed = released.append
    session.last_active_at -= 120

    terminals.reap()
    terminals.reap()
    assert released == [session.last_active_at]
    assert [row["state"] for row in terminals.list("athr_source")] == ["cleanup_failed"]

    process.sandbox_stopped = True
    terminals.reap()
    assert "athr_source" not in terminals._sessions
    assert len(released) == 1, "the activity was given back twice"


@pytest.mark.parametrize("left", [SimpleNamespace(running=False), None])
def test_an_actions_terminal_leaves_the_list_once_its_container_has_stopped(tmp_path, left):
    """An action's clean-up runs in the container; it would hold one of the server's places."""
    container = [SimpleNamespace(running=True)]

    def exec_capture(*_args, **_kwargs):
        raise SandboxError("chat sandbox exec failed")

    ours, theirs = os.openpty()
    child = subprocess.Popen(["sleep", "60"], stdin=theirs, stdout=theirs)
    os.close(theirs)
    commands = SimpleNamespace(
        exec_capture=exec_capture,
        exact=SimpleNamespace(inspect=lambda _name: container[0]),
        backend=ContainerBackend(image="img"),
    )
    spec = ChatSandboxSpec(
        thread_id="athr_source", sandbox_id="asbx_source", generation=1, runtime_id="codex"
    )
    process = _RetainedTerminalProcess(
        child,
        commands=commands,
        spec=spec,
        pidfile="/unused",
        input_fd=ours,
        user=ActionUser(SimpleNamespace(manager=commands, spec=spec), 31000),
    )
    terminals = _TerminalManager(idle_ttl_s=60, hard_ttl_s=3600, max_sessions=8)
    session = _started_session(terminals, "athr_source", process, tmp_path)
    session.operation_uid = 31000
    session.last_active_at -= 120
    try:
        terminals.reap()
        assert [row["state"] for row in terminals.list("athr_source")] == ["cleanup_failed"]
    finally:
        child.kill()

    container[0] = left
    terminals.reap()
    assert "athr_source" not in terminals._sessions


def test_a_terminal_whose_cleanup_failed_stays_listed_for_another_kill(tmp_path):
    """It still holds its process: hiding it would hide what a kill can retry."""
    terminals = _TerminalManager(idle_ttl_s=60, hard_ttl_s=3600, max_sessions=8)
    session = _listed_session(terminals, "athr_source", RecordingTerminalProcess(), tmp_path)
    session.state = "cleanup_failed"
    session.last_active_at -= 120

    assert [row["state"] for row in terminals.list("athr_source")] == ["cleanup_failed"]
    assert terminals.get("athr_source", session.id) is session
