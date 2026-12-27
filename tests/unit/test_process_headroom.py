"""The host's own commands in a sandbox at its limit of processes, where Docker starts none."""

from __future__ import annotations

import os
import subprocess
import threading
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest

from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec
from cloud_agent_host.container.process_headroom import ProcessHeadroom, refused_a_process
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

#: Docker for one container that holds as many processes as it may have at first.
_DOCKER = """#!/bin/sh
here=$(dirname "$0")
echo "$1 $2" >> "$here/calls"
if [ "$1" = update ]; then
    echo "${2#--pids-limit=}" > "$here/limit"
elif [ "$(cat "$here/limit")" -le 512 ]; then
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


def test_a_full_sandbox_is_not_given_room_to_say_that_it_is_full(
    full_sandbox: ChatSandboxManager, tmp_path: Path
) -> None:
    assert sandbox_room(full_sandbox, _SPEC) == SandboxRoom(processes=False)
    assert "update" not in (tmp_path / "calls").read_text()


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

    def __init__(self) -> None:
        self.limits: list[tuple[str, str]] = []
        self.release = threading.Event()

    def run(self, argv: list[str], *, timeout: float) -> Any:
        limit, container = argv[2].removeprefix("--pids-limit="), argv[3]
        if container == "hung":
            self.release.wait(10)
            raise SandboxError(f"docker timed out after {timeout:.0f} s")
        self.limits.append((container, limit))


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
