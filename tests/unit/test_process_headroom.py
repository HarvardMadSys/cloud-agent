"""The host's own commands in a sandbox at its limit of processes, where Docker starts none."""

from __future__ import annotations

import contextlib
import os
import subprocess
import threading
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock

import pytest

from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec
from cloud_agent_host.container.chat_sandbox_inspect import container_inspection
from cloud_agent_host.container.chat_sandbox_members import _RetainedExecProcess
from cloud_agent_host.container.chat_sandbox_models import MEMBER_TMPFS_ROOT, MEMBER_UID_BASE
from cloud_agent_host.container.process_headroom import (
    ProcessHeadroom,
    SandboxFull,
    refused_a_process,
)
from cloud_agent_host.container.sandbox import ContainerBackend, SandboxError
from cloud_agent_host.turn.sandbox_room import SandboxRoom, sandbox_room

if TYPE_CHECKING:
    from pathlib import Path

#: What Docker 28 answers, on stdout.
_REFUSED = (
    b"OCI runtime exec failed: exec failed: unable to start container process: error executing "
    b"setns process: exit status 1; runc init error(s): nsexec-0[3523]: unable to spawn stage-1: "
    b"Resource temporarily unavailable\r\n"
)
#: The same with one to four processes left.
_NEARLY_REFUSED = (
    b"OCI runtime exec failed: exec failed: unable to start container process: "
    b"procReady not received\r\n"
)
_FULL = subprocess.CompletedProcess(["docker"], 128, stdout=_REFUSED, stderr=b"")
_DONE = subprocess.CompletedProcess(["docker"], 0, stdout=b"done", stderr=b"")

#: Docker for one container, which holds the processes that the file ``running`` counts.
_DOCKER = """#!/bin/sh
here=$(dirname "$0")
echo "$1 $2" >> "$here/calls"
if [ "$1" = update ]; then
    echo "${2#--pids-limit=}" > "$here/limit"
elif [ "$1" = stats ]; then
    cat "$here/running"
elif [ "$(cat "$here/limit")" -le "$(cat "$here/running")" ]; then
    cat "$here/refused"
    exit 128
else
    cat
    exit 3
fi
"""


@pytest.fixture(params=[_REFUSED, _NEARLY_REFUSED], ids=["none-left", "few-left"])
def full_sandbox(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> ChatSandboxManager:
    docker = tmp_path / "docker"
    docker.write_text(_DOCKER)
    docker.chmod(0o755)
    (tmp_path / "limit").write_text("512\n")
    (tmp_path / "running").write_text("512\n")
    (tmp_path / "refused").write_bytes(request.param)
    manager = ChatSandboxManager(
        ContainerBackend(image="unused", docker_binary=str(docker), uid=os.getuid())
    )
    monkeypatch.setattr(
        manager.exact, "exec_target", lambda *_args: (SimpleNamespace(container_id="full"), None)
    )
    return manager


_SPEC = ChatSandboxSpec(
    thread_id="athr_full", sandbox_id="asbx_full", generation=1, runtime_id="claude-code"
)


def test_a_command_of_the_host_runs_in_a_full_sandbox(
    full_sandbox: ChatSandboxManager, tmp_path: Path
) -> None:
    result = full_sandbox.exec_capture(_SPEC, ["cat"], input_bytes=b"typed")

    assert (result.returncode, result.stdout) == (3, b"typed")
    assert (tmp_path / "calls").read_text().splitlines() == [
        "exec --interactive",
        "update --pids-limit=640",
        "exec --interactive",
        "update --pids-limit=512",
    ]


def test_a_program_that_took_the_room_does_not_keep_the_host_out(
    full_sandbox: ChatSandboxManager, tmp_path: Path
) -> None:
    """A lower limit ends no process, so the next raise starts from those that are there."""
    (tmp_path / "running").write_text("640\n")

    assert full_sandbox.exec_capture(_SPEC, ["cat"], input_bytes=b"typed").stdout == b"typed"
    updates = [line for line in (tmp_path / "calls").read_text().splitlines() if "update" in line]
    assert updates == [
        "update --pids-limit=640",
        "update --pids-limit=512",
        "update --pids-limit=896",
        "update --pids-limit=512",
    ]


def test_no_command_raises_the_limit_without_end(
    full_sandbox: ChatSandboxManager, tmp_path: Path
) -> None:
    (tmp_path / "running").write_text("1024\n")

    assert refused_a_process(full_sandbox.exec_capture(_SPEC, ["cat"], input_bytes=b"typed"))
    calls = (tmp_path / "calls").read_text().splitlines()
    assert calls.count("update --pids-limit=1024") == 2
    assert calls[-2:] == ["update --pids-limit=512", "stats --no-stream"]


@pytest.mark.parametrize(
    ("running", "full"),
    [("512", True), ("479", False), ("not a number", False)],
    ids=["its-own-limit", "the-hosts-limit", "unknown"],
)
def test_a_refused_command_means_a_full_sandbox_only_if_it_has_that_many_processes(
    full_sandbox: ChatSandboxManager, tmp_path: Path, running: str, full: bool
) -> None:
    """Docker says the same when the host has no process left."""
    (tmp_path / "limit").write_text("0\n")
    (tmp_path / "running").write_text(running + "\n")

    assert sandbox_room(full_sandbox, _SPEC) == SandboxRoom(processes=not full)
    assert "update" not in (tmp_path / "calls").read_text()


class _Exec:
    """A CLI's ``docker exec`` that ends some time after its input was closed, or never."""

    stderr = None

    def __init__(self, ends: bool) -> None:
        self.returncode = None
        self._ends = ends

    def poll(self) -> int | None:
        return self.returncode

    def kill(self) -> None:
        self.returncode = -9

    def wait(self, timeout: float | None = None) -> int:
        if not self._ends and self.returncode is None:
            raise subprocess.TimeoutExpired("docker", timeout or 0)
        self.returncode = self.returncode or 0
        return self.returncode


@pytest.mark.parametrize("ends", [True, False])
def test_a_cli_that_ends_by_itself_in_a_full_sandbox_was_closed(
    full_sandbox: ChatSandboxManager, tmp_path: Path, ends: bool
) -> None:
    """A close that fails would leave the sandbox's final archive out."""
    (tmp_path / "running").write_text("1024\n")
    cli = _RetainedExecProcess(
        _Exec(ends),  # type: ignore[arg-type]
        manager=full_sandbox,
        spec=_SPEC,
        process_pidfile=f"{MEMBER_TMPFS_ROOT}/0/resident-{'0' * 32}.pid",
        user_uid=MEMBER_UID_BASE,
        user_gid=full_sandbox.backend.gid,
    )

    with contextlib.nullcontext() if ends else pytest.raises(SandboxFull):
        cli.kill()


@pytest.mark.parametrize(
    "result",
    [
        subprocess.CompletedProcess([], 1, stdout=b"fork: Resource temporarily unavailable"),
        subprocess.CompletedProcess(
            [], 126, stdout=b"OCI runtime exec failed: exec failed: no such file or directory"
        ),
        subprocess.CompletedProcess([], 0, stdout=_REFUSED),
    ],
)
def test_only_a_command_that_did_not_start_runs_again(
    result: subprocess.CompletedProcess[bytes],
) -> None:
    assert not refused_a_process(result)


class _Docker:
    """Counts the changes of each container's limit; ``hung`` gives no answer until released."""

    backend = SimpleNamespace(docker_binary="docker")
    returncode = 0

    def __init__(self) -> None:
        self.limits: list[tuple[str, str]] = []
        self.release = threading.Event()

    def run(self, argv: list[str], *, timeout: float) -> Any:
        if argv[1] == "stats":
            return subprocess.CompletedProcess(argv, 0, stdout="512\n", stderr="")
        limit, container = argv[2].removeprefix("--pids-limit="), argv[3]
        if container == "hung":
            self.release.wait(10)
            raise SandboxError(f"docker timed out after {timeout:.0f} s")
        self.limits.append((container, limit))
        return subprocess.CompletedProcess(argv, self.returncode, stdout="", stderr="no such file")


def test_the_limit_goes_back_after_the_last_of_several_commands() -> None:
    docker = _Docker()
    headroom = ProcessHeadroom(docker)  # type: ignore[arg-type]

    def outer() -> subprocess.CompletedProcess[bytes]:
        assert headroom.run_again("full", lambda: _DONE) is _DONE
        assert ("full", "512") not in docker.limits
        return _DONE

    headroom.run_again("full", outer)

    assert docker.limits[-1] == ("full", "512")
    assert headroom._containers == {}


def test_a_limit_that_stayed_higher_is_logged_and_set_again(
    caplog: pytest.LogCaptureFixture,
) -> None:
    docker = _Docker()
    docker.returncode = 1
    headroom = ProcessHeadroom(docker)  # type: ignore[arg-type]

    headroom.run_again("full", lambda: _DONE)
    assert "sandbox process limit could not be set to 512: no such file" in caplog.text

    docker.limits.clear()
    headroom.restore("full")
    assert docker.limits == [("full", "512")]


def test_a_limit_is_not_set_again_under_a_command_that_has_room() -> None:
    docker = _Docker()
    headroom = ProcessHeadroom(docker)  # type: ignore[arg-type]

    def command() -> subprocess.CompletedProcess[bytes]:
        headroom.restore("full")
        return _DONE

    headroom.run_again("full", command)

    assert docker.limits == [("full", "640"), ("full", "512")]


def test_a_command_that_is_refused_again_is_given_up() -> None:
    docker = _Docker()
    tries: list[None] = []

    def refused() -> subprocess.CompletedProcess[bytes]:
        tries.append(None)
        return _FULL

    assert ProcessHeadroom(docker).run_again("full", refused) is _FULL  # type: ignore[arg-type]
    assert len(tries) == 3
    assert docker.limits[-1] == ("full", "512")


def test_a_container_docker_does_not_answer_for_holds_up_no_other() -> None:
    docker = _Docker()
    headroom = ProcessHeadroom(docker)  # type: ignore[arg-type]
    hung = threading.Thread(target=headroom.run_again, args=("hung", lambda: _DONE))
    hung.start()
    try:
        assert headroom.run_again("full", lambda: _DONE) is _DONE
        assert hung.is_alive()
    finally:
        docker.release.set()
        hung.join(10)
    assert headroom._containers == {}


@pytest.mark.parametrize(("limit", "restored"), [(512, False), (640, True), (None, False)])
@pytest.mark.parametrize("running", [True, False])
def test_a_start_sets_a_limit_again_that_stayed_higher(
    monkeypatch: pytest.MonkeyPatch, running: bool, limit: int | None, restored: bool
) -> None:
    manager = ChatSandboxManager(ContainerBackend(image="unused"))
    state = {"Running": running, "Status": "running" if running else "exited"}
    current = container_inspection(
        {"Id": "full", "State": state, "HostConfig": {"PidsLimit": limit}}
    )
    done = subprocess.CompletedProcess(["docker"], 0, stdout="", stderr="")
    docker = Mock(return_value=done)
    lifecycle = manager._network_lifecycle
    monkeypatch.setattr(manager.exact, "require", lambda _spec: current)
    monkeypatch.setattr(manager.exact, "run", docker)
    monkeypatch.setattr(manager.exact, "record_proof", lambda *_args: current)
    monkeypatch.setattr(lifecycle, "_require_group_network", lambda *_args: current)
    monkeypatch.setattr(lifecycle, "_resync_kata_guest_network", Mock())
    monkeypatch.setattr(manager, "_prove_started_guest", lambda *_args, **_options: current)

    manager.start(_SPEC)

    commands = [call.args[0][1:] for call in docker.call_args_list]
    assert commands == [
        *([["update", "--pids-limit=512", "full"]] if restored else []),
        *([] if running else [["start", "full"]]),
    ]
