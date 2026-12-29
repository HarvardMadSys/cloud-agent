"""A process whose output nothing can read any more is stopped, not left to run."""

from __future__ import annotations

import contextlib
import functools
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from fastapi import HTTPException
from tests.support.model_urls import connection_url
from tests.support.process_backend import ProcessBackend

from cloud_agent_host import runtime_downloads, runtime_probe
from cloud_agent_host.bounded_output import ReadyThread
from cloud_agent_host.container import census_channel, chat_sandbox_members
from cloud_agent_host.container.chat_sandbox import ChatSandboxManager
from cloud_agent_host.container.chat_sandbox_members import MemberExecMixin
from cloud_agent_host.container.chat_sandbox_models import (
    ACTIVATION_TMPFS,
    MEMBER_TMPFS_ROOT,
    MEMBER_UID_BASE,
)
from cloud_agent_host.container.sandbox import SandboxError, SandboxProcess, SandboxSpec
from cloud_agent_host.container.sandbox_commands import SandboxCommands
from cloud_agent_host.manager_api.workspace_commands import _run_sandbox
from cloud_agent_host.member_setup import tree_copy
from cloud_agent_host.member_setup.plugins import run_plugin_command
from cloud_agent_host.setup import run_setup
from cloud_agent_host.turn.source_preparation import _read_bounded

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

_SLOT = 1
#: Runs a ``docker exec`` command line here, in a session of its own.
_CLIENT = """#!{python} -I
import os, subprocess, sys
arguments, environment = sys.argv[2:], dict(os.environ)
while arguments[0].startswith("--"):
    option = arguments.pop(0)
    if option in ("--user", "--workdir", "--env"):
        value = arguments.pop(0)
        if option == "--env" and "=" in value:
            name, _, environment[name] = value.partition("=")
paths = {{"{activation}": "{root}/activation", "{members}": "{root}/members"}}
command = []
for argument in arguments[1:]:
    for inside, here in paths.items():
        argument = argument.replace(inside, here)
    command.append("{uid}" if argument == "{member_uid}" else argument)
sys.exit(subprocess.Popen(command, cwd="{root}", env=environment, start_new_session=True).wait())
"""


class _Container:
    """A retained container's exec and scoped kill, on this machine."""

    def __init__(self, root: Path) -> None:
        self.root = root
        (root / "activation").mkdir()
        (root / "members" / str(_SLOT)).mkdir(parents=True)
        client = root / "docker"
        client.write_text(
            _CLIENT.format(
                python=sys.executable,
                root=root,
                activation=ACTIVATION_TMPFS,
                members=MEMBER_TMPFS_ROOT,
                uid=os.getuid(),
                member_uid=MEMBER_UID_BASE + _SLOT,
            )
        )
        client.chmod(0o755)
        self.spec: Any = SimpleNamespace(container_name="chat", resident_slot_capacity=8)
        self.manager: Any = ChatSandboxManager.__new__(ChatSandboxManager)
        self.manager.backend = SimpleNamespace(
            docker_binary=str(client), uid=os.getuid(), gid=os.getgid(), runtime=None
        )
        exact: Any = SimpleNamespace(backend=self.manager.backend)
        MemberExecMixin.__init__(self.manager, SandboxCommands(exact))
        self.manager.exec_capture = self._exec_capture

    def _exec_capture(
        self, spec: Any, argv: list[str], *, workdir: str, timeout_s: float, **user: Any
    ) -> subprocess.CompletedProcess[bytes]:
        command = self.manager.build_exec_command(spec, argv, workdir=workdir, **user)
        return subprocess.run(command, capture_output=True, timeout=timeout_s, check=False)

    @staticmethod
    def base_env() -> dict[str, str]:
        return {}

    def spawn(self, spec: SandboxSpec) -> SandboxProcess:
        name = f"command-{os.urandom(16).hex()}.pid"
        return self.manager.spawn(
            self.spec,
            spec.argv,
            env=dict(spec.env),
            user_uid=os.getuid(),
            user_gid=os.getgid(),
            process_pidfile=f"{ACTIVATION_TMPFS}/{name}",
        )

    def spawn_environment_script(
        self, *, phase: str, script: str, env: dict[str, str]
    ) -> SandboxProcess:
        return self.spawn(SandboxSpec(argv=["/bin/sh", "-c", script], workdir="/", env=env))

    def script(self, name: str) -> str:
        """A command that records its pid and runs on, with a child of its own."""
        return f"echo started; sleep 60 & echo $$ $! > {self.root / name}; wait"

    def pids(self, name: str) -> list[int]:
        """The pids ``name`` recorded, once it has."""
        path = self.root / name
        _eventually(lambda: path.exists() and len(path.read_text().split()) == 2)
        return [int(pid) for pid in path.read_text().split()]

    def close(self) -> None:
        for path in self.root.glob("*.pids"):
            for pid in path.read_text().split():
                with contextlib.suppress(ProcessLookupError):
                    os.kill(int(pid), signal.SIGKILL)


def _eventually(check: Callable[[], bool], seconds: float = 10.0) -> None:
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline
        time.sleep(0.02)


def _running(pid: int) -> bool:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except (FileNotFoundError, ProcessLookupError):
        return False
    return stat.rpartition(")")[2].split()[0] not in {"Z", "X"}


@pytest.fixture
def container(tmp_path: Path, monkeypatch) -> Iterator[_Container]:
    monkeypatch.setattr(
        chat_sandbox_members,
        "spawn_target",
        lambda _manager, _spec, env, **_kwargs: (
            SimpleNamespace(container_id="c1"),
            dict(env or {}),
        ),
    )
    made = _Container(tmp_path)
    yield made
    made.close()


@pytest.fixture
def clients(monkeypatch) -> list[subprocess.Popen[Any]]:
    """Every process started here, so a test can see that none was left."""
    started: list[subprocess.Popen[Any]] = []
    popen = subprocess.Popen

    class Recording(popen):  # type: ignore[misc, valid-type]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            started.append(self)

    monkeypatch.setattr(subprocess, "Popen", Recording)
    return started


def _refuse_thread(
    monkeypatch, name: str, ready: Callable[[], object] = lambda: None
) -> RuntimeError:
    """Fail to start the thread called ``name``, once ``ready`` has returned."""
    error = RuntimeError("can't start new thread")
    start = threading.Thread.start

    def refuse(thread: threading.Thread) -> None:
        if thread.name != name:
            return start(thread)
        ready()
        raise error

    monkeypatch.setattr(threading.Thread, "start", refuse)
    return error


def _setup(container: _Container, script: str, **kwargs: Any) -> Any:
    return run_setup(script=script, backend=container, phase="setup", **kwargs)


def _read(container: _Container, script: str) -> str:
    spec = SandboxSpec(argv=["/bin/sh", "-c", script], workdir="/workspace", env={})
    return _read_bounded(container.spawn(spec), what="reading", deadline_s=60, max_bytes=1024)


def _workspace_command(container: _Container, script: str) -> Any:
    return _run_sandbox(
        container,  # type: ignore[arg-type]
        workdir="/workspace",
        script=script,
        env={},
        timeout_s=60,
    )


def _plugin(container: _Container, script: str) -> None:
    run_plugin_command(
        container.manager, container.spec, ["/bin/sh", "-c", script], env={}, slot_id=_SLOT
    )


@pytest.mark.parametrize(
    ("thread", "run"),
    [
        ("retained-setup-output", _setup),
        ("agent-git-read", _read),
        ("workspace-command", _workspace_command),
        ("plugin-install-output", _plugin),
        ("plugin-install-wait", _plugin),
    ],
)
def test_a_command_whose_output_cannot_be_read_is_stopped(
    container: _Container,
    clients: list[subprocess.Popen[Any]],
    monkeypatch,
    thread: str,
    run: Callable[[_Container, str], object],
) -> None:
    """The command and its child end in the container; a sibling's command does not."""
    sibling = container.spawn(
        SandboxSpec(argv=["/bin/sh", "-c", container.script("sibling.pids")], workdir="/", env={})
    )
    others = container.pids("sibling.pids")
    error = _refuse_thread(monkeypatch, thread, lambda: container.pids("command.pids"))

    with pytest.raises(RuntimeError) as raised:
        run(container, container.script("command.pids"))

    assert raised.value is error
    _eventually(lambda: not any(_running(pid) for pid in container.pids("command.pids")))
    assert clients[1].returncode is not None
    assert all(_running(pid) for pid in others)
    sibling.abandon()


def test_a_setup_whose_loop_fails_is_stopped(container: _Container) -> None:
    error = ValueError("progress could not be reported")

    def report(_text: str) -> None:
        container.pids("command.pids")
        raise error

    with pytest.raises(ValueError) as raised:
        _setup(container, container.script("command.pids"), on_output=report)

    assert raised.value is error
    _eventually(lambda: not any(_running(pid) for pid in container.pids("command.pids")))


class _Refusing(SandboxProcess):
    """A process whose kill and wait fail; its output fails with ``error``."""

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.kills = 0

    def lines(self) -> Iterator[str]:
        yield "output"
        if self.error is not None:
            raise self.error

    def kill(self) -> None:
        self.kills += 1
        raise SandboxError("the kill failed")

    def wait(self) -> int:
        raise SandboxError("the wait failed")

    def stderr_text(self) -> str:
        return ""


@pytest.mark.parametrize("caller", ["setup", "read", "workspace", "plugin"])
def test_a_failed_kill_does_not_hide_why_the_command_was_abandoned(caller: str) -> None:
    error = OSError("the stream broke")
    process = _Refusing(error)
    backend: Any = SimpleNamespace(
        spawn=lambda *_args, **_kwargs: process,
        spawn_environment_script=lambda **_kwargs: process,
        base_env=dict,
        backend=SimpleNamespace(gid=1),
        manager=None,
        spec=None,
    )
    with pytest.raises(OSError) as raised:
        if caller == "setup":
            _setup(backend, "script")
        elif caller == "read":
            _read(backend, "script")
        elif caller == "workspace":
            _workspace_command(backend, "script")
        else:
            run_plugin_command(backend, None, ["install"], env={}, slot_id=_SLOT)  # type: ignore[arg-type]
    assert raised.value is error
    # Once more, for a command that had only just been asked for.
    assert process.kills == 2


def test_an_overrun_is_not_reported_as_the_kill_that_failed() -> None:
    with pytest.raises(HTTPException) as raised:
        _run_sandbox(
            SimpleNamespace(  # type: ignore[arg-type]
                spawn=lambda _spec: _Stuck(), base_env=dict
            ),
            workdir="/workspace",
            script="script",
            env={},
            timeout_s=0.1,
        )
    assert raised.value.status_code == 408


class _Stuck(_Refusing):
    def lines(self) -> Iterator[str]:
        time.sleep(1)
        yield "late"

    def wait(self) -> int:
        return -9


def _probe_spawn(monkeypatch) -> None:
    box: Any = SimpleNamespace(docker="docker", id="c1")
    context = runtime_probe._context(
        box, "claude-code", "1.0.0", model_base_url=connection_url("claude-code")
    )
    assert context.spawn_live is not None
    context.spawn_live(["true"], {})


@pytest.mark.parametrize("wrapper", ["retained", "process", "probe"])
def test_no_process_starts_when_its_stderr_cannot_be_read(
    container: _Container, clients: list[subprocess.Popen[Any]], monkeypatch, wrapper: str
) -> None:
    """No caller would have a handle to stop it by."""
    error = _refuse_thread(
        monkeypatch, "retained-sandbox-stderr" if wrapper == "retained" else "sandbox-stderr"
    )
    spec = SandboxSpec(argv=["true"], workdir=str(container.root), env={})
    with pytest.raises(RuntimeError) as raised:
        if wrapper == "retained":
            container.spawn(spec)
        elif wrapper == "process":
            ProcessBackend().spawn(spec)
        else:
            _probe_spawn(monkeypatch)
    assert raised.value is error
    assert not clients


def test_a_stderr_thread_ends_when_its_process_does_not_start() -> None:
    with pytest.raises(FileNotFoundError), ReadyThread("waiting") as ready:
        raise FileNotFoundError("docker")
    ready.thread.join(30)
    assert not ready.thread.is_alive()


class _StuckReader:
    """A ``docker cp`` reader that has to be killed."""

    def __init__(self, *_args: Any, **_kwargs: Any) -> None:
        self.stdout = None
        self.events: list[str] = []

    def wait(self, timeout: float | None = None) -> int:
        if timeout is not None:
            raise subprocess.TimeoutExpired("docker cp", timeout)
        self.events.append("reaped")
        return -9

    def communicate(self, timeout: float | None = None) -> tuple[None, bytes]:
        self.wait(timeout)
        return None, b""

    def kill(self) -> None:
        self.events.append("killed")


def test_a_killed_copy_reader_is_reaped(monkeypatch) -> None:
    done = subprocess.CompletedProcess([], 0, "c2", "")
    readers: list[_StuckReader] = []

    def start(*_args: Any, **_kwargs: Any) -> _StuckReader:
        readers.append(_StuckReader())
        return readers[-1]

    fake = SimpleNamespace(
        Popen=start,
        run=lambda *_args, **_kwargs: done,
        PIPE=subprocess.PIPE,
        DEVNULL=subprocess.DEVNULL,
        TimeoutExpired=subprocess.TimeoutExpired,
    )
    monkeypatch.setattr(runtime_downloads, "subprocess", fake)
    monkeypatch.setattr(tree_copy, "subprocess", fake)

    downloads: Any = SimpleNamespace(
        _docker="docker", _image="image", _namespace="ns", _docker_run=lambda _args: done
    )
    with pytest.raises(runtime_downloads._StepError, match="could not save"):
        runtime_downloads.RuntimeDownloads._keep_tree(
            downloads,
            "c1",
            "/opt/cli",
            "candidate",
            SimpleNamespace(runtime="codex", version="1"),  # type: ignore[arg-type]
        )

    manager: Any = SimpleNamespace(
        backend=SimpleNamespace(docker_binary="docker", sandbox_namespace="ns"),
        exact=SimpleNamespace(
            require=lambda _spec: SimpleNamespace(container_id="c1"),
            run=lambda *_args, **_kwargs: done,
            run_bytes=lambda *_args, **_kwargs: subprocess.CompletedProcess([], 0, b"", b""),
        ),
        exec_capture=lambda *_args, **_kwargs: done,
    )
    copy = tree_copy.staged_tree(
        manager,
        None,  # type: ignore[arg-type]
        image=lambda: "image",
        source="/opt/cli",
        stage="/opt/.stage",
        what="the CLI",
        copy_timeout_s=1,
    )
    with pytest.raises(SandboxError, match="could not copy"), copy:
        pass
    assert [reader.events for reader in readers] == [["killed", "reaped"]] * 2


def test_a_census_helper_that_cannot_be_used_is_ended(
    clients: list[subprocess.Popen[Any]], monkeypatch
) -> None:
    error = OSError("the pipe cannot be used")

    def refuse(_fd: int, _blocking: bool) -> None:
        raise error

    monkeypatch.setattr(census_channel.os, "set_blocking", refuse)
    with pytest.raises(OSError) as raised:
        census_channel.CensusChannel(["cat"])
    assert raised.value is error
    assert clients[0].returncode is not None


def test_an_abandoned_process_logs_the_kill_it_had_to_repeat(caplog) -> None:
    """The second can report success only because the client of the first is gone."""

    class Once(_Refusing):
        def kill(self) -> None:
            self.kills += 1
            if self.kills == 1:
                raise SandboxError("the process receipt is missing")

    process = Once()
    process.abandon()
    assert process.kills == 2
    [record] = [r for r in caplog.records if r.message.startswith("sandbox_process_abandon")]
    assert record.exc_info is not None
    assert "receipt is missing" in str(record.exc_info[1])


def test_an_oversized_line_stops_its_process_when_nothing_can_drain_it(
    container: _Container, monkeypatch
) -> None:
    monkeypatch.setattr(
        chat_sandbox_members,
        "protocol_lines",
        functools.partial(chat_sandbox_members.protocol_lines, max_bytes=1000),
    )
    _refuse_thread(monkeypatch, "oversized-resident-output")
    script = f"head -c 5000 /dev/zero | tr '\\0' x; {container.script('command.pids')}"
    process = container.spawn(
        SandboxSpec(argv=["/bin/sh", "-c", script], workdir="/", env={}),
    )
    pids = container.pids("command.pids")

    with pytest.raises(SandboxError, match="exceeds the byte limit"):
        list(process.lines())

    _eventually(lambda: not any(_running(pid) for pid in pids))
