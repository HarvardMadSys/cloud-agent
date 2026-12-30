"""A terminal that runs an environment action, as a user kept for that action."""

from __future__ import annotations

import json
import sys
import time
from typing import TYPE_CHECKING, Any

import pytest
from tests.unit.test_chat_sandbox import _inspect_payload, _spec

from cloud_agent_host.container import environment_process
from cloud_agent_host.container.chat_sandbox import ChatSandboxManager
from cloud_agent_host.container.retained_backend import RetainedChatBackend
from cloud_agent_host.container.sandbox import ContainerBackend, SandboxError, SandboxSpec

if TYPE_CHECKING:
    from pathlib import Path

#: Records each command with its environment, and says that it succeeded. The one with a terminal
#: goes on, as an action does.
_DOCKER = """#!{python} -I
import json, os, sys, time

args = sys.argv[1:]
if args[0] == "container":
    print(open({root!r} + "/inspection").read())
    sys.exit()
entries = [args[i + 1].partition("=") for i, arg in enumerate(args) if arg == "--env"]
given = {{name: value if is_set else os.environ[name] for name, is_set, value in entries}}
with open({root!r} + "/calls", "a") as calls:
    calls.write(json.dumps([args, given]) + "\\n")
if "--tty" in args:
    time.sleep(60)
sys.exit(os.path.exists({root!r} + "/fails"))
"""
#: Of ``_inspect_payload``: no command enters by the container's reusable name.
_CONTAINER = "sha256:container-one"
_AS_THE_ACTION = ["exec", "--user", "31000:10001", "--workdir"]


@pytest.fixture
def container(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The folder that the commands of one running container are recorded in."""
    monkeypatch.setattr(
        "cloud_agent_host.container.chat_sandbox_exec.ensure_github_relay_trust",
        lambda *_args: {"TRUST": "relay"},
    )
    (tmp_path / "inspection").write_text(_inspect_payload(_spec(), status="running", running=True))
    docker = tmp_path / "docker"
    docker.write_text(_DOCKER.format(python=sys.executable, root=str(tmp_path)))
    docker.chmod(0o755)
    return tmp_path


def _open(container: Path) -> Any:
    backend = ContainerBackend(image="img", docker_binary=str(container / "docker"))
    action = SandboxSpec(
        argv=["/bin/sh", "-lc", "make"],
        workdir="/workspace/sub",
        env={"AGENT_ACTION_UID": "31000", "PIP_CACHE_DIR": "/its/own"},
    )
    retained = RetainedChatBackend(ChatSandboxManager(backend), _spec())
    return retained.spawn_terminal(action, rows=24, cols=80)


def _calls(container: Path) -> list[Any]:
    return [json.loads(line) for line in (container / "calls").read_text().splitlines()]


def test_an_action_runs_as_its_own_user_in_homes_made_for_it(container: Path) -> None:
    terminal = _open(container)
    try:
        while len(_calls(container)) < 3:
            time.sleep(0.01)
    finally:
        terminal.kill()

    (home, _), (tools, _), (command, given), (reap, _) = _calls(container)
    assert home == [
        *(*_AS_THE_ACTION, "/", _CONTAINER, "python3", "-I", "-c"),
        *(environment_process._HOME, "31000"),
    ]
    assert tools == [
        *(*_AS_THE_ACTION, "/workspace", _CONTAINER),
        *("/bin/sh", "-c", environment_process._TOOL_HOME),
    ]
    assert command[:3] == ["exec", "--interactive", "--tty"]
    assert command[3:7] == [*_AS_THE_ACTION[1:], "/workspace/sub"]
    assert command[command.index("/bin/sh") - 1] == _CONTAINER
    # Over the relay's trust and the shared tool directories, the action's own; then its home.
    assert given == {
        **environment_process.tool_environment(),
        "TRUST": "relay",
        "AGENT_ACTION_UID": "31000",
        "PIP_CACHE_DIR": "/its/own",
        "HOME": "/workspace/.cloud-agent-tools/home",
    }
    pidfile, rcfile, _bashrc, *argv = command[command.index("sh") + 1 :]
    assert pidfile.startswith("/run/agent-environments/31000/terminal-")
    assert rcfile == pidfile.removesuffix(".pid") + ".bashrc"
    assert argv == ["/bin/sh", "-lc", "make"]
    assert reap == [
        *(*_AS_THE_ACTION, "/", _CONTAINER, "python3", "-I", "-c"),
        *(environment_process._REAP, "31000"),
    ]


def test_an_action_whose_processes_cannot_be_ended_is_not_reported_closed(container: Path) -> None:
    terminal = _open(container)
    (container / "fails").touch()
    with pytest.raises(SandboxError, match="cleanup could not be confirmed"):
        terminal.kill()

    # Nothing is left to end in a container that has stopped.
    (container / "inspection").write_text(_inspect_payload(_spec(), status="exited", running=False))
    terminal.kill()
    assert terminal.wait() != 0


def test_an_action_does_not_start_without_its_homes(container: Path) -> None:
    (container / "fails").touch()
    with pytest.raises(SandboxError, match="home could not be prepared"):
        _open(container)
    assert len(_calls(container)) == 1
