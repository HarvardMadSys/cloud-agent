"""What a failed workspace export does with the ``docker cp`` client it started."""

from __future__ import annotations

import errno
import io
import os
import selectors
import signal
import subprocess
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest

from cloud_agent_host.container import chat_sandbox_workspace
from cloud_agent_host.container.chat_sandbox_workspace import WorkspaceFilesMixin
from cloud_agent_host.container.sandbox import SandboxError

if TYPE_CHECKING:
    from pathlib import Path


def _manager(tmp_path: Path, script: str) -> Any:
    """The export code alone, with ``script`` standing in for the Docker client."""
    docker = tmp_path / "docker"
    docker.write_text(f"#!/bin/sh\n{script}\n")
    docker.chmod(0o755)
    manager: Any = WorkspaceFilesMixin.__new__(WorkspaceFilesMixin)
    manager.backend = SimpleNamespace(docker_binary=str(docker))
    manager.exact = SimpleNamespace(require=lambda _spec: SimpleNamespace(container_id="c1"))
    return manager


@pytest.fixture
def clients(monkeypatch) -> Any:
    """Every client the export starts, stopped after the test whatever it left running."""
    started: list[subprocess.Popen[bytes]] = []
    popen = subprocess.Popen

    def recording(*args: Any, **kwargs: Any) -> subprocess.Popen[bytes]:
        client = popen(*args, **kwargs)
        started.append(client)
        return client

    monkeypatch.setattr(chat_sandbox_workspace.subprocess, "Popen", recording)
    yield started
    for client in started:
        client.kill()
        client.wait()


def test_an_export_copies_what_the_client_writes(tmp_path: Path, clients: Any) -> None:
    destination = io.BytesIO()
    copied = _manager(tmp_path, "printf archive").export_archive(
        None, "/workspace", destination, max_bytes=1024
    )
    assert copied == 7
    assert destination.getvalue() == b"archive"
    assert clients[0].returncode == 0
    assert clients[0].stdout.closed


@pytest.mark.parametrize(
    ("said", "number"),
    [
        ("Error response from daemon: mkdir /x: no space left on device", errno.ENOSPC),
        ("write /dev/stdout: disk quota exceeded", errno.EDQUOT),
        ("Error response from daemon: container is not running", None),
    ],
)
def test_an_export_that_a_full_disk_ended_says_so(
    tmp_path: Path, clients: Any, said: str, number: int | None
) -> None:
    manager = _manager(tmp_path, f"echo '{said}' >&2; exit 1")

    with pytest.raises(SandboxError, match="archive export failed") as failed:
        manager.export_archive(None, "/workspace", io.BytesIO(), max_bytes=1024)

    assert getattr(failed.value.__cause__, "errno", None) == number
    assert clients[0].returncode == 1


@pytest.mark.parametrize("step", ["create", "register"])
@pytest.mark.parametrize("exited", [False, True], ids=["running", "exited"])
def test_an_export_that_cannot_watch_its_client_leaves_none_behind(
    tmp_path: Path, monkeypatch, clients: Any, step: str, exited: bool
) -> None:
    error = OSError(errno.EMFILE, "Too many open files")

    def fail(*_args: Any, **_kwargs: Any) -> Any:
        if exited:
            os.waitid(os.P_PID, clients[0].pid, os.WEXITED | os.WNOWAIT)
        raise error

    if step == "create":
        monkeypatch.setattr(selectors, "DefaultSelector", fail)
    else:
        monkeypatch.setattr(selectors.DefaultSelector, "register", fail)
    manager = _manager(tmp_path, "exit 0" if exited else "exec sleep 60")
    with pytest.raises(OSError) as raised:
        manager.export_archive(None, "/workspace", io.BytesIO(), max_bytes=1024)
    assert raised.value is error
    assert clients[0].returncode == (0 if exited else -signal.SIGKILL)
    assert clients[0].stdout.closed
