"""A message to a chat whose sandbox is at its limit of processes, has a full disk or has ended."""

from __future__ import annotations

import json
import os
import resource
import signal
import subprocess
import sys
import time
from dataclasses import asdict
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import httpx
import pytest
from tests.support.archive_policy import hooked_supervisor
from tests.support.manager_wire import client_over
from tests.support.sandbox_manager_stand_ins import session_descriptor
from tests.unit.test_agent_runner import _probe_then_replace, _run_shared_boundary_case
from tests.unit.test_shared_session_supervisor import _Manager
from tests.unit.test_shared_session_supervisor_archive_worker import _groups, _idle_groups

from cloud_agent_host.container import chat_sandbox_members, chat_sandbox_terminal
from cloud_agent_host.container.chat_sandbox_models import ChatSandboxStatus, SandboxNotRunning
from cloud_agent_host.container.chat_sandbox_terminal import _RetainedTerminalProcess
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.session_lifecycle import SessionBusy
from cloud_agent_host.turn import run_failure, sandbox_room, shared_live_attempt
from cloud_agent_host.turn.sandbox_room import SandboxRoom
from cloud_agent_host.turn.source_preparation import SandboxGitError, WorktreeError
from cloud_agent_host.turn.startup_requests import (
    LAST_FULL_SANDBOX_ATTEMPT,
    LAST_UNANSWERED_ATTEMPT,
)

#: What Python's own ``fork`` raises, which names neither a process nor a thread.
_NO_FORK = SandboxGitError(
    "checking the pinned base commit failed (exit 2): "
    "BlockingIOError: [Errno 11] Resource temporarily unavailable",
    exit_code=2,
)
_FULL, _ROOM = SandboxRoom(processes=False), SandboxRoom()


def _turn(
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    *,
    at: str = "workspace",
    rooms: tuple[SandboxRoom, ...] = (_ROOM,),
    disk_limit_mib: int = 0,
    stop_error: Exception | None = None,
    **job_changes: Any,
) -> SimpleNamespace:
    """Send a message to a chat that has answered before; ``error`` ends the preparation ``at``.

    ``rooms`` is what the sandbox answers each time it is asked what it has left.
    """
    monkeypatch.setenv("AGENT_SANDBOX_DISK_MIB", str(disk_limit_mib))
    asked = Mock(side_effect=rooms)
    monkeypatch.setattr(shared_live_attempt, "sandbox_room", asked)

    def configure(control: Any, supervisor: Any, _finish: Any) -> None:
        supervisor.stop_full_sandbox.side_effect = stop_error
        if at == "container":
            supervisor.acquire_shared.side_effect = Mock(side_effect=error)
        elif at == "agent":
            supervisor.ensure_shared_resident.side_effect = Mock(side_effect=error)
            # The live process refuses the probe, so a new one is started.
            _probe_then_replace(control, supervisor, residency={})
        else:
            monkeypatch.setattr(
                shared_live_attempt, "_resident_base_ready", Mock(side_effect=error)
            )

    _result, control, supervisor, finish = _run_shared_boundary_case(
        monkeypatch, 0, None, "claude-code", configure=configure, job_changes=job_changes
    )
    return SimpleNamespace(control=control, supervisor=supervisor, finish=finish, asked=asked)


@pytest.mark.parametrize(
    ("at", "error"),
    [
        ("workspace", _NO_FORK),
        ("agent", SandboxManagerError(503, "resident process exited (134): Aborted")),
    ],
)
@pytest.mark.parametrize("attempt_no", [1, LAST_UNANSWERED_ATTEMPT])
def test_a_message_that_found_no_process_left_is_tried_again(
    monkeypatch: pytest.MonkeyPatch, at: str, error: Exception, attempt_no: int
) -> None:
    """Ending the chat's CLI and what it left made room, so nothing else has to end."""
    turn = _turn(monkeypatch, error, at=at, rooms=(_FULL, _ROOM), attempt_no=attempt_no)

    assert turn.supervisor.abandon_shared.call_args.kwargs["lost"] is False
    turn.supervisor.stop_full_sandbox.assert_not_called()
    assert turn.control.abandon_chat_sandbox.call_args.kwargs["lost"] is False
    turn.control.release_turn.assert_called_once_with("sandbox_out_of_processes")
    turn.finish.assert_not_called()


@pytest.mark.parametrize("refused", [None, SandboxManagerError(409, "another chat's turn runs")])
def test_a_sandbox_that_stays_full_is_stopped_before_the_next_attempt(
    monkeypatch: pytest.MonkeyPatch, refused: Exception | None
) -> None:
    turn = _turn(monkeypatch, _NO_FORK, rooms=(_FULL, _FULL), stop_error=refused)

    assert [name for name, *_ in turn.supervisor.method_calls][-3:] == [
        "abandon_shared",
        "stop_full_sandbox",
        "close",
    ]
    turn.control.release_turn.assert_called_once_with("sandbox_out_of_processes")
    turn.finish.assert_not_called()


def test_a_message_that_never_finds_a_process_left_says_so_and_leaves_room(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    turn = _turn(monkeypatch, _NO_FORK, rooms=(_FULL, _FULL), attempt_no=LAST_FULL_SANDBOX_ATTEMPT)

    turn.control.release_turn.assert_not_called()
    turn.supervisor.stop_full_sandbox.assert_called_once()
    assert turn.finish.call_args.args[:2] == ("failed", run_failure.SANDBOX_PROCESSES_FULL)
    assert turn.control.abandon_chat_sandbox.call_args.kwargs["lost"] is False


def test_a_sandbox_with_processes_left_is_not_called_full(monkeypatch: pytest.MonkeyPatch) -> None:
    """The host's own Git or Docker client can run out of processes too."""
    turn = _turn(monkeypatch, _NO_FORK)

    turn.control.release_turn.assert_not_called()
    turn.supervisor.stop_full_sandbox.assert_not_called()
    assert turn.finish.call_args.args[:2] == ("failed", run_failure.SANDBOX_NOT_PREPARED)


@pytest.mark.parametrize(
    "error",
    [
        RuntimeError("can't start new thread"),
        WorktreeError("git clone failed: fork: Resource temporarily unavailable"),
        SandboxManagerError(422, "Environment start failed (2)", owner_readable=True),
    ],
)
def test_a_failure_outside_the_sandbox_or_with_its_own_text_does_not_ask_it(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    turn = _turn(monkeypatch, error, at="agent")

    turn.asked.assert_not_called()
    turn.control.release_turn.assert_not_called()


_STOPPED = SandboxRoom(stopped=True)


@pytest.mark.parametrize("at", ["container", "workspace", "agent"])
@pytest.mark.parametrize("attempt_no", [1, LAST_UNANSWERED_ATTEMPT])
def test_a_message_whose_sandbox_ended_before_the_prompt_is_tried_again(
    monkeypatch: pytest.MonkeyPatch, at: str, attempt_no: int
) -> None:
    """No model has seen the message, so only its last attempt fails."""
    ended = SandboxManagerError(503, "shared sandbox operation failed")

    turn = _turn(monkeypatch, ended, at=at, rooms=(_STOPPED,), attempt_no=attempt_no)

    assert turn.control.abandon_chat_sandbox.call_args.kwargs["lost"] is False
    if attempt_no == 1:
        turn.control.release_turn.assert_called_once_with("sandbox_stopped")
        turn.finish.assert_not_called()
    else:
        turn.control.release_turn.assert_not_called()
        assert turn.finish.call_args.args[:2] == (
            "failed",
            run_failure.AGENT_NOT_STARTED if at == "agent" else run_failure.SANDBOX_NOT_PREPARED,
        )


def test_a_failed_environment_script_is_not_tried_again_though_its_sandbox_stopped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    said = "Environment start failed (2)"
    failed = SandboxManagerError(422, said, owner_readable=True)

    turn = _turn(monkeypatch, failed, at="agent", rooms=(_STOPPED,))

    turn.asked.assert_not_called()
    turn.control.release_turn.assert_not_called()
    assert turn.finish.call_args.args[:2] == ("failed", said)


_NO_SPACE = "tar: src/main.py: Cannot write: No space left on device"
_DISK_FULL = SandboxRoom(disk=False)


@pytest.mark.parametrize(
    ("at", "error", "room", "disk_limit_mib", "recorded"),
    [
        (
            "workspace",
            SandboxError(_NO_SPACE),
            _DISK_FULL,
            1024,
            run_failure.SANDBOX_DISK_FULL,
        ),
        (
            "agent",
            SandboxManagerError(503, _NO_SPACE),
            _DISK_FULL,
            1024,
            run_failure.SANDBOX_DISK_FULL,
        ),
        # The host's disk or the sandbox's /tmp, which has a limit of its own.
        ("workspace", SandboxError(_NO_SPACE), _ROOM, 1024, run_failure.SANDBOX_NOT_PREPARED),
        # Without a limit of its own, a sandbox is only as full as its server.
        ("workspace", SandboxError(_NO_SPACE), _DISK_FULL, 0, run_failure.SANDBOX_NOT_PREPARED),
        ("agent", SandboxManagerError(503, "no"), _DISK_FULL, 1024, run_failure.AGENT_NOT_STARTED),
    ],
)
def test_a_message_that_met_the_sandboxs_disk_limit_says_so(
    monkeypatch: pytest.MonkeyPatch,
    at: str,
    error: Exception,
    room: SandboxRoom,
    disk_limit_mib: int,
    recorded: str,
) -> None:
    turn = _turn(monkeypatch, error, at=at, rooms=(room,), disk_limit_mib=disk_limit_mib)

    turn.control.release_turn.assert_not_called()
    assert turn.finish.call_args.args[:2] == ("failed", recorded)


def _no_process() -> None:
    """Leave this user no process or thread to start, as a sandbox at its limit does."""
    resource.setrlimit(resource.RLIMIT_NPROC, (0, 0))


def _in_a_full_sandbox(argv: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[bytes]:
    if os.geteuid() == 0:
        pytest.skip("the kernel does not hold root to a process limit")
    return subprocess.run(
        argv,
        capture_output=True,
        timeout=60,
        check=False,
        env={"PATH": os.environ["PATH"]},
        preexec_fn=_no_process,
    )


def _asked(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Any,
    exec_capture: Any,
    processes: int | None = None,
) -> SandboxRoom:
    monkeypatch.setattr(sandbox_room, "CHAT_WORKDIR", str(tmp_path))
    manager = SimpleNamespace(
        exec_capture=lambda _spec, argv, **kwargs: exec_capture([sys.executable, *argv[1:]]),
        process_count=lambda _spec: processes,
    )
    return sandbox_room.sandbox_room(manager, SimpleNamespace())  # type: ignore[arg-type]


def test_a_sandbox_says_what_it_has_left(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    def with_room(argv: list[str]) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(argv, capture_output=True, timeout=60, check=True)

    monkeypatch.setattr(sandbox_room, "_MIN_FREE_DISK_BYTES", 0)
    assert _asked(monkeypatch, tmp_path, with_room) == SandboxRoom(processes=True, disk=True)
    monkeypatch.setattr(sandbox_room, "_MIN_FREE_DISK_BYTES", 1 << 62)
    assert _asked(monkeypatch, tmp_path, with_room) == SandboxRoom(processes=True, disk=False)
    monkeypatch.setattr(sandbox_room, "_MIN_FREE_DISK_BYTES", 0)
    for processes, full in ((None, True), (490, True), (100, False)):
        # With 100 processes it is the host that let none start.
        asked = _asked(monkeypatch, tmp_path, _in_a_full_sandbox, processes)
        assert asked.processes is not full


@pytest.mark.parametrize(
    ("seen", "stopped"),
    [
        # Another container has the chat's name by now.
        (["another"], False),
        ([ChatSandboxStatus.STOPPED], True),
        # Docker refused to start it.
        ([ChatSandboxStatus.CREATED], True),
        # Docker notices the end of a machine a moment later.
        ([ChatSandboxStatus.RUNNING, ChatSandboxStatus.STOPPED], True),
        ([ChatSandboxStatus.RUNNING] * 20, False),
        ([ChatSandboxStatus.PAUSED], False),
        ([ChatSandboxStatus.DEAD], False),
        ([None], False),
        ([SandboxError("chat sandbox inspect failed")], False),
    ],
)
def test_a_sandbox_that_gives_no_answer_has_ended_only_if_docker_says_so(
    monkeypatch: pytest.MonkeyPatch, seen: list[Any], stopped: bool
) -> None:
    now = [0.0]
    clock = SimpleNamespace(
        monotonic=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s)
    )
    monkeypatch.setattr(sandbox_room, "time", clock)
    manager = SimpleNamespace(
        exec_capture=Mock(side_effect=SandboxError("chat sandbox must be started before exec")),
        inspect=Mock(
            side_effect=[
                SimpleNamespace(status=one, container_id="ran")
                if isinstance(one, ChatSandboxStatus)
                else SimpleNamespace(status=ChatSandboxStatus.STOPPED, container_id=one)
                if isinstance(one, str)
                else one
                for one in seen
            ]
        ),
    )
    spec = SimpleNamespace(container_name="chat")

    room = sandbox_room.sandbox_room(manager, spec, container_id="ran")  # type: ignore[arg-type]

    assert room == SandboxRoom(stopped=stopped)


def test_a_sandbox_known_not_to_run_is_not_waited_for(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = SimpleNamespace(monotonic=lambda: 0.0, sleep=Mock())
    monkeypatch.setattr(sandbox_room, "time", clock)
    manager = SimpleNamespace(
        exec_capture=Mock(side_effect=SandboxNotRunning("chat sandbox is not running")),
        inspect=lambda _name: SimpleNamespace(status=ChatSandboxStatus.RUNNING, container_id="ran"),
    )
    spec = SimpleNamespace(container_name="chat")

    assert sandbox_room.sandbox_room(manager, spec) == SandboxRoom()  # type: ignore[arg-type]
    clock.sleep.assert_not_called()


@pytest.mark.parametrize("stdout", [b"", b"[]", b"{}", json.dumps({"processes": False}).encode()])
def test_a_sandbox_that_gives_no_answer_is_not_called_full(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any, stdout: bytes
) -> None:
    answer = subprocess.CompletedProcess([], 126, stdout=stdout, stderr=b"")

    assert _asked(monkeypatch, tmp_path, lambda _argv: answer) == SandboxRoom()


def _reaper_script(*, sleeps_below: int) -> str:
    """The script, for a machine whose number of threads is not the sandbox's."""
    script = chat_sandbox_members._MEMBER_REAPER_SCRIPT
    limit = f"-ge {chat_sandbox_members._REAPER_SLEEPS_BELOW} "
    assert script.count(limit) == 1
    return script.replace(limit, f"-ge {sleeps_below} ")


def _sleeper(ignores: signal.Signals | None = None) -> subprocess.Popen[bytes]:
    def ignore() -> None:
        if ignores is not None:
            signal.signal(ignores, signal.SIG_IGN)

    return subprocess.Popen(["sleep", "60"], start_new_session=True, preexec_fn=ignore)


@pytest.mark.parametrize(
    ("ignores", "ended_by"), [(None, signal.SIGTERM), (signal.SIGTERM, signal.SIGKILL)]
)
def test_a_command_ends_in_a_sandbox_without_a_process_left(
    tmp_path: Any, ignores: signal.Signals | None, ended_by: signal.Signals
) -> None:
    sleeper = _sleeper(ignores)
    with open(f"/proc/{sleeper.pid}/stat") as handle:
        started = handle.read().rsplit(") ", 1)[1].split()[19]
    receipt = tmp_path / "command.pid"
    receipt.write_text(f"{sleeper.pid} {started}\n")
    try:
        script = _reaper_script(sleeps_below=0)
        ended = _in_a_full_sandbox(["/bin/sh", "-c", script, "sh", str(os.getuid()), str(receipt)])

        assert (ended.returncode, ended.stderr) == (0, b"")
        assert sleeper.wait(5) == -ended_by
        assert not receipt.exists()
    finally:
        sleeper.kill()
        sleeper.wait()


def test_the_wait_for_a_command_that_does_not_end_rests_while_there_is_room(tmp_path: Any) -> None:
    sleeper = _sleeper(signal.SIGTERM)
    with open(f"/proc/{sleeper.pid}/stat") as handle:
        started = handle.read().rsplit(") ", 1)[1].split()[19]
    receipt = tmp_path / "command.pid"
    receipt.write_text(f"{sleeper.pid} {started}\n")
    rests = tmp_path / "rests"
    sleep = tmp_path / "sleep"
    sleep.write_text(f'#!/bin/sh\necho "$1" >> {rests}\n')
    sleep.chmod(0o755)
    try:
        subprocess.run(
            [
                *("/bin/sh", "-c", _reaper_script(sleeps_below=1 << 30), "sh"),
                *(str(os.getuid()), str(receipt)),
            ],
            env={"PATH": f"{tmp_path}:{os.environ['PATH']}"},
            capture_output=True,
            timeout=60,
            check=True,
        )
        assert sleeper.wait(5) == -signal.SIGKILL
    finally:
        sleeper.kill()
        sleeper.wait()
    assert set(rests.read_text().split()) == {"0.05"}


def _state(pid: int) -> str:
    with open(f"/proc/{pid}/stat") as handle:
        return handle.read().rsplit(") ", 1)[1][0]


def test_a_terminal_is_paused_and_closed_in_a_sandbox_without_a_process_left(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # On a busy machine a process can take seconds to be run for its end.
    monkeypatch.setattr(chat_sandbox_terminal, "_HANGUP_GRACE_S", 60.0)
    shell = _sleeper()
    pidfile = tmp_path / "terminal.pid"
    pidfile.write_text(f"{shell.pid}\n")
    manager = SimpleNamespace(
        exec_capture=lambda _spec, argv, **_kwargs: _in_a_full_sandbox(argv),
        backend=SimpleNamespace(gid=os.getgid()),
    )
    read_end, write_end = os.pipe()
    terminal = _RetainedTerminalProcess(
        shell,
        manager=manager,  # type: ignore[arg-type]
        spec=SimpleNamespace(),  # type: ignore[arg-type]
        pidfile=str(pidfile),
        input_fd=write_end,
    )
    try:
        terminal.suspend()
        # A stop is acted on when the process is next run.
        deadline = time.monotonic() + 10
        while (state := _state(shell.pid)) != "T" and time.monotonic() < deadline:
            time.sleep(0.01)
        assert state == "T"
        terminal.resume()
        terminal.kill()
        assert shell.returncode == -signal.SIGHUP
    finally:
        os.close(read_end)
        if shell.poll() is None:
            shell.kill()
            shell.wait()


def test_the_client_asks_for_a_stop_whatever_the_terminals_run() -> None:
    sent: list[httpx.Request] = []

    def stop(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json=asdict(session_descriptor()))

    client_over(stop).stop_full_sandbox("athr_1", generation=2, activation_generation=3)

    (request,) = sent
    assert request.url.path == "/shared-sandboxes/athr_1/stop-idle"
    assert json.loads(request.content)["reason"] == "full"


def test_a_full_sandbox_stops_with_its_terminal_open_but_not_under_a_working_chat() -> None:
    manager = _Manager()
    supervisor = hooked_supervisor(
        manager, prepare_final=lambda *_args: None, stopped=lambda *_args, **_kwargs: None
    )
    (spec,) = specs = _groups(1)
    _idle_groups(manager, supervisor, specs)
    member = supervisor.state.groups[spec.sandbox_id].members[spec.thread_id]
    member.activation_generation = 1
    supervisor.terminal_opened(spec.thread_id)

    def stop() -> None:
        supervisor.stop_if_idle(
            spec.thread_id,
            generation=spec.generation,
            activation_generation=member.activation_generation,
            reason="full",
        )

    token, _ = supervisor.operation_opened(spec.thread_id)
    with pytest.raises(SessionBusy, match="active members"):
        stop()
    supervisor.operation_closed(spec.thread_id, token)
    assert manager.items[spec.container_name].running

    stop()

    assert not manager.items[spec.container_name].running
    assert member.resident_state == "stopped"
