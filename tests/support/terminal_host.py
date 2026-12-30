"""A Sandbox Manager in a process of its own, and the terminals of its one sandbox.

``python -m tests.support.terminal_host FOLDER PORT`` serves the real app over the real supervisor,
terminal registry and terminal processes. The container is a folder of this machine
(:mod:`tests.support.local_sandbox`): its shells are real, and like those of a container they
outlive a manager that is killed. They end when a manager stops the container.

:class:`TerminalHost` starts such a manager, kills it and starts the next one on the same sandbox.
:class:`Shell` is a terminal in it, whose program writes the time to a file again and again, so a
test can say when it stood still.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import os
import pickle
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
import pytest
import uvicorn
from tests.support.archive_policy import hooked_supervisor
from tests.support.live_processes import live_descendants
from tests.support.local_sandbox import local_sandbox
from tests.support.manager_turns import StagedTurn
from tests.support.sandbox_manager_stand_ins import manager_app
from tests.support.supervisor_stand_ins import (
    StandInManager,
    StandInTransport,
    StandInTransportFactory,
    StandInTurn,
)

from cloud_agent.sandbox_manager.sandbox_commands import open_terminal
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient
from cloud_agent_host.cli_events.harness_event import HarnessEvent
from cloud_agent_shared.contract.manager_terminals import TYPE_INTO_TERMINAL, TerminalInputRequest

if TYPE_CHECKING:
    from collections.abc import Iterator

    from cloud_agent_host.container.chat_sandbox import ChatSandboxInspection, ChatSandboxSpec
    from cloud_agent_host.resident.resident_transport import ResidentLaunch

TOKEN = "sandbox-manager-secret"
_WAIT_S = 20.0


# -- the manager's own process --------------------------------------------------


class _Container(StandInManager):
    """A container that a manager started later finds as the last one left it."""

    def __init__(self, folder: Path, sandbox: Any) -> None:
        super().__init__()
        self.backend = sandbox.backend
        self.terminals = sandbox.terminals
        self._folder = folder
        self._kept = folder / "containers"
        if self._kept.exists():
            self.items = pickle.loads(self._kept.read_bytes())

    def create(self, spec: ChatSandboxSpec, **asked: Any) -> ChatSandboxInspection:
        created = super().create(spec, **asked)
        self._kept.write_bytes(pickle.dumps(self.items))
        return created

    def stop(self, spec: ChatSandboxSpec, **asked: Any) -> ChatSandboxInspection:
        stopped = super().stop(spec, **asked)
        self._kept.write_bytes(pickle.dumps(self.items))
        end_shells(self._folder)
        return stopped


class _Turn(StagedTurn, StandInTurn):  # type: ignore[misc]
    """A turn whose agent answers at once."""

    def __init__(self) -> None:
        StandInTurn.__init__(self)
        StagedTurn.__init__(self)
        self.say(HarnessEvent("message", {"role": "assistant", "text": "Done."}))
        self.end()


class _Transport(StandInTransport):
    def start_turn(self, **_asked: Any) -> _Turn:
        return _Turn()


class _Transports(StandInTransportFactory):
    def open(self, spec: ChatSandboxSpec, launch: ResidentLaunch, **_asked: Any) -> _Transport:
        return _Transport(launch)


def main() -> None:
    """Serve the manager until it is killed."""
    folder, port = Path(sys.argv[1]), int(sys.argv[2])
    (folder / "workspace").mkdir(exist_ok=True)
    sandbox, _spec, _backend = local_sandbox(
        folder / "sandbox", folder / "workspace", pytest.MonkeyPatch()
    )
    supervisor = hooked_supervisor(
        _Container(folder, sandbox), idle_timeout_s=600, transport_factory=_Transports()
    )
    uvicorn.run(manager_app(supervisor), host="127.0.0.1", port=port, log_level="warning")


# -- what a test sees of it -----------------------------------------------------


def _shell_pids(folder: Path) -> list[int]:
    return [
        int(text)
        for pidfile in (folder / "sandbox" / "tmpfs").glob("terminal-*.pid")
        if (text := pidfile.read_text().strip())
    ]


def end_shells(folder: Path) -> None:
    """End every process of the sandbox's terminals, as the end of their container does."""
    for pid in _shell_pids(folder):
        with contextlib.suppress(ProcessLookupError):
            os.killpg(pid, signal.SIGKILL)


def process_state(pid: int) -> str | None:
    """The state that the kernel gives for ``pid``: ``T`` is stopped. ``None`` once it is gone."""
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(") ", 1)[1].split()[0]
    except (OSError, IndexError):
        return None


class Shell:
    """One terminal, whose program writes the time to a file every few milliseconds."""

    def __init__(self, terminal_id: str, pid: int, written: Path) -> None:
        self.id = terminal_id
        self.pid = pid
        self._written = written

    def runs(self, *, within_s: float = 10.0) -> bool:
        """Whether it writes on, which is waited for as long as a busy machine may need."""
        size = self._written.stat().st_size
        ends_at = time.monotonic() + within_s
        while time.monotonic() < ends_at:
            if self._written.stat().st_size > size:
                return True
            time.sleep(0.01)
        return False

    def is_frozen(self, *, within_s: float = 10.0) -> bool:
        """Whether its processes are stopped, and nothing is written.

        A signal is acted on when the process is next run, which a busy machine can put off, so the
        stop is waited for. A shell that nothing has stopped does not come to it.
        """
        ends_at = time.monotonic() + within_s
        while process_state(self.pid) != "T":
            if time.monotonic() >= ends_at:
                return False
            time.sleep(0.01)
        return not self.runs(within_s=0.3)


class TerminalHost:
    """The manager of one sandbox, which can be killed and started again."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder
        folder.mkdir()
        # Kept bound, so that the system gives the port to nobody else before the manager starts, or
        # starts again. Both sockets reuse the address, and only the manager's listens.
        self._port_kept = socket.socket()
        self._port_kept.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._port_kept.bind(("127.0.0.1", 0))
        self._port = self._port_kept.getsockname()[1]
        self.url = f"http://127.0.0.1:{self._port}"
        self._process: subprocess.Popen[bytes] | None = None

    def start(self) -> None:
        self._process = subprocess.Popen(
            [sys.executable, "-m", "tests.support.terminal_host", self._folder, str(self._port)]
        )
        ends_at = time.monotonic() + _WAIT_S
        while True:
            with contextlib.suppress(httpx.TransportError):
                httpx.get(f"{self.url}/health")
                return
            assert self._process.poll() is None, "the sandbox manager did not start"
            assert time.monotonic() < ends_at, "the sandbox manager does not answer"
            time.sleep(0.02)

    def kill(self) -> None:
        """Kill the manager with every process it started, as the end of its container does."""
        assert self._process is not None
        started = live_descendants(self._process.pid)
        self._process.kill()
        self._process.wait()
        for pid in started:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)

    def client(self) -> SandboxManagerClient:
        """The control plane's client of this manager."""
        return SandboxManagerClient(self.url, TOKEN)

    async def open_shell(self, thread_id: str) -> Shell:
        """Open a terminal in the chat's sandbox and start its program."""
        known = set(_shell_pids(self._folder))
        manager = self.client()
        opened = await open_terminal(manager, thread_id, rows=24, cols=80)
        written = self._folder / "workspace" / f"{opened['id']}.times"
        written.touch()
        program = f"while :; do date +%s%N >> {written}; sleep 0.02; done\n"
        typed = TerminalInputRequest(data=base64.b64encode(program.encode()).decode())
        await manager.send(
            TYPE_INTO_TERMINAL, typed, workspace_id=thread_id, terminal_id=opened["id"]
        )
        ends_at = time.monotonic() + _WAIT_S
        while not (started := set(_shell_pids(self._folder)) - known):
            assert time.monotonic() < ends_at, "the terminal's shell did not start"
            await asyncio.sleep(0.01)
        [pid] = started
        shell = Shell(opened["id"], pid, written)
        assert shell.runs(within_s=_WAIT_S), "the terminal's program did not start"
        return shell

    def close(self) -> None:
        if self._process is not None and self._process.poll() is None:
            self.kill()
        self._port_kept.close()
        end_shells(self._folder)


@contextlib.contextmanager
def terminal_host(folder: Path) -> Iterator[TerminalHost]:
    """A :class:`TerminalHost` that runs, for as long as the block does."""
    host = TerminalHost(folder)
    try:
        host.start()
        yield host
    finally:
        host.close()


if __name__ == "__main__":
    main()
