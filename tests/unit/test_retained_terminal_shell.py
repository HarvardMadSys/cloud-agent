"""The retained terminal's shell wrapper, run for real under a PTY.

``docker exec --tty`` starts its command as a session leader whose controlling
terminal is the exec's PTY; ``pty.fork`` reproduces exactly that, so the
wrapper ``SandboxTerminals.spawn`` builds can be exercised here
without Docker. These are the behaviours a person at the terminal notices:
line editing, Ctrl-C and Ctrl-Z, the exit status, and -- for the sandbox manager's
suspend and kill -- every command staying in the process group the pidfile
names.
"""

from __future__ import annotations

import contextlib
import os
import pty
import re
import select
import shutil
import signal
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from cloud_agent_host.container.chat_sandbox import (
    ChatSandboxManager,
    ChatSandboxSpec,
)
from cloud_agent_host.container.sandbox import ContainerBackend, SandboxError
from cloud_agent_host.container.sandbox_terminals import (
    _RetainedTerminalProcess,
    _terminal_bashrc,
)
from cloud_agent_host.manager_api.terminal_manager import _TerminalManager
from cloud_agent_host.refused_call import Refused
from cloud_agent_host.terminal_session import _TerminalSession

pytestmark = pytest.mark.skipif(
    sys.platform != "linux" or shutil.which("bash") is None or not os.path.exists("/bin/sh"),
    reason="needs Linux /proc, /bin/sh and bash",
)


def _wrapper_script(monkeypatch) -> str:
    """The exact script ``SandboxTerminals.spawn`` hands ``docker exec``."""
    spec = ChatSandboxSpec(
        thread_id="athr_01", sandbox_id="asbx_01", generation=3, runtime_id="claude-code"
    )
    manager = ChatSandboxManager(ContainerBackend(image="img"))
    monkeypatch.setattr(
        manager.exact,
        "require",
        lambda _spec: SimpleNamespace(running=True, container_id="container-01"),
    )
    captured: list[list[str]] = []

    class Process:
        stdout = None

        def poll(self):
            return 0

        def wait(self, timeout=None):
            return 0

    def fake_popen(argv, **_kwargs):
        captured.append(list(argv))
        return Process()

    monkeypatch.setattr("cloud_agent_host.container.chat_sandbox.subprocess.Popen", fake_popen)
    manager.terminals.spawn(spec, rows=24, cols=80).wait()
    command = captured[0]
    return command[command.index("-c") + 1]


class _Terminal:
    """One wrapper process on a PTY, as Docker's TTY exec would start it."""

    def __init__(self, script: str, tmp_path, *, path: str | None = None) -> None:
        self.pidfile = tmp_path / "terminal-test.pid"
        self.rcfile = tmp_path / "terminal-test.bashrc"
        bashrc = _terminal_bashrc(str(self.pidfile), str(self.rcfile))
        env = {
            "HOME": str(tmp_path),
            "PATH": path or os.environ.get("PATH", "/usr/bin:/bin"),
            "TERM": "xterm-256color",
            "LANG": "C.UTF-8",
        }
        argv = ["/bin/sh", "-c", script, "sh", str(self.pidfile), str(self.rcfile), bashrc]
        self.pid, self.master = pty.fork()
        if self.pid == 0:  # pragma: no cover - replaced by exec
            os.execve("/bin/sh", argv, env)
        self.output = ""
        self.status: int | None = None

    def send(self, data: str) -> None:
        os.write(self.master, data.encode())

    def expect(self, pattern: str, timeout: float = 10.0) -> re.Match[str]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            match = re.search(pattern, self.output)
            if match:
                return match
            ready, _, _ = select.select([self.master], [], [], 0.05)
            if ready:
                try:
                    chunk = os.read(self.master, 65536)
                except OSError:
                    break
                if not chunk:
                    break
                self.output += chunk.decode("utf-8", "replace")
        match = re.search(pattern, self.output)
        assert match, f"{pattern!r} never appeared in {self.output[-500:]!r}"
        return match

    def ready(self) -> None:
        # The sum, not the echoed command line, shows the shell has run it.
        self.send("echo ready-$((40+2))\r")
        self.expect(r"ready-42")

    def wait(self, timeout: float = 10.0) -> int:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            finished, status = os.waitpid(self.pid, os.WNOHANG)
            if finished:
                self.status = os.waitstatus_to_exitcode(status)
                return self.status
            # Keep the PTY drained so the shell can finish writing.
            if select.select([self.master], [], [], 0.05)[0]:
                with contextlib.suppress(OSError):
                    self.output += os.read(self.master, 65536).decode("utf-8", "replace")
        raise AssertionError(f"the terminal did not exit: {self.output[-500:]!r}")

    def close(self) -> None:
        if self.status is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(self.pid, signal.SIGKILL)
            with contextlib.suppress(ChildProcessError):
                os.waitpid(self.pid, 0)
        os.close(self.master)


@pytest.fixture
def terminal(monkeypatch, tmp_path):
    script = _wrapper_script(monkeypatch)
    opened: list[_Terminal] = []

    def open_terminal(**kwargs) -> _Terminal:
        current = _Terminal(script, tmp_path, **kwargs)
        opened.append(current)
        return current

    yield open_terminal
    for current in opened:
        current.close()


def test_bash_runs_every_command_in_the_group_the_pidfile_names(terminal):
    shell = terminal()
    shell.ready()
    leader = int(shell.pidfile.read_text())

    shell.send(
        "echo kind=${BASH_VERSION:+bash} shell-group=$(cut -d' ' -f5 /proc/$$/stat); "
        "sh -c 'echo child-group=$(cut -d\" \" -f5 /proc/$$/stat)'\r"
    )
    kind = shell.expect(r"kind=(\w+) shell-group=(\d+)")
    child = shell.expect(r"child-group=(\d+)")

    assert kind.group(1) == "bash"
    assert int(kind.group(2)) == leader == shell.pid
    # bash turns job control on at startup; a command in a group of its own
    # would escape the sandbox manager's suspend and kill.
    assert int(child.group(1)) == leader


def test_bash_has_history_and_completion(terminal):
    shell = terminal()
    shell.ready()

    shell.send("echo history-$((20+1))\r")
    shell.expect(r"history-21\r?\n")
    shell.send("\x1b[A\r")
    shell.expect(r"history-21\r?\n[\s\S]*history-21\r?\n")

    shell.send("ech\t completed-$((3*3))\r")
    shell.expect(r"completed-9")


def test_ctrl_z_cannot_freeze_the_terminal(terminal):
    shell = terminal()
    shell.ready()

    shell.send("sleep 0.6; echo slept-$((6*7))\r")
    time.sleep(0.3)
    shell.send("\x1a")

    # Nothing in this terminal can resume a stopped job, so a stop would
    # have hung it for good.
    shell.expect(r"slept-42", timeout=10)


def test_a_paused_terminal_is_killed_without_a_hangup_first(tmp_path):
    """A paused program acts on no hangup, so the wait for it to end would always run out."""
    ours, theirs = pty.openpty()
    program = subprocess.Popen(["sleep", "60"], stdin=theirs, stdout=theirs, start_new_session=True)
    os.close(theirs)
    pidfile = tmp_path / "terminal-paused.pid"
    pidfile.write_text(f"{program.pid}\n")
    signals: list[str] = []

    def exec_capture(_spec, argv, **_kwargs):
        signals.extend(re.findall(r"kill -([A-Z]+)", argv[2]))
        return subprocess.run(argv, capture_output=True, timeout=10, check=False)

    process = _RetainedTerminalProcess(
        program,
        commands=SimpleNamespace(exec_capture=exec_capture),
        spec=None,
        pidfile=str(pidfile),
        input_fd=ours,
    )
    process.suspend()
    process.kill()

    assert signals == ["STOP", "KILL"]
    assert program.returncode == -signal.SIGKILL


def test_exit_reports_the_shells_status_even_after_ctrl_c(terminal):
    shell = terminal()
    shell.ready()

    shell.send("\x03")
    shell.ready()
    shell.send("exit 5\r")

    assert shell.wait() == 5
    assert not shell.pidfile.exists()
    assert not shell.rcfile.exists()


def test_without_bash_the_sh_wrapper_survives_ctrl_c(terminal, tmp_path):
    tools = tmp_path / "bin"
    tools.mkdir()
    for tool in ("rm", "cut"):
        # The system's own program, not whatever comes first on PATH: a session
        # may put a stand-in for rm there that runs "the next rm on PATH", and
        # on this test's PATH the next rm is the stand-in itself.
        (tools / tool).symlink_to(shutil.which(tool, path=os.defpath) or shutil.which(tool))
    shell = terminal(path=str(tools))
    shell.ready()

    shell.send("\x03")
    shell.ready()
    shell.send("exit 4\r")

    # The wrapper shares the shell's process group, so the Ctrl-C reached it
    # too; it must still report the shell's own status and remove the pidfile.
    assert shell.wait() == 4
    assert not shell.pidfile.exists()
    assert not shell.rcfile.exists()


class _LateSignals:
    """The registry with one terminal, whose signals can fail and still arrive later."""

    def __init__(self, tmp_path) -> None:
        ours, theirs = pty.openpty()
        self.program = subprocess.Popen(
            ["sleep", "60"], stdin=theirs, stdout=theirs, start_new_session=True
        )
        os.close(theirs)
        pidfile = tmp_path / "terminal-late.pid"
        pidfile.write_text(f"{self.program.pid}\n")
        self.fails = False
        self.late: list[list[str]] = []
        process = _RetainedTerminalProcess(
            self.program,
            commands=SimpleNamespace(exec_capture=self._exec_capture),
            spec=None,
            pidfile=str(pidfile),
            input_fd=ours,
        )
        self.registry = _TerminalManager(idle_ttl_s=30, hard_ttl_s=60, max_sessions=8)
        self.session = _TerminalSession(
            terminal_id="term_late", process=process, rows=24, cols=80, now=time.monotonic()
        )
        self.registry._sessions["athr_source"] = {"term_late": self.session}

    def _exec_capture(self, _spec, argv, **_kwargs):
        if self.fails:
            self.late.append(argv)
            raise SandboxError("chat sandbox exec failed: timed out")
        return subprocess.run(argv, capture_output=True, timeout=10, check=False)

    def they_arrive(self) -> None:
        for argv in self.late:
            subprocess.run(argv, capture_output=True, timeout=10, check=True)
        self.late.clear()

    def is_stopped(self, expected: bool) -> bool:
        """Whether the program is stopped, once it had time to become what is ``expected``."""
        deadline = time.monotonic() + 5
        while True:
            with open(f"/proc/{self.program.pid}/stat") as stat:
                stopped = stat.read().rsplit(") ", 1)[1][0] == "T"
            if stopped is expected or time.monotonic() > deadline:
                return stopped
            time.sleep(0.01)


@pytest.fixture
def late_signals(tmp_path):
    signals = _LateSignals(tmp_path)
    yield signals
    signals.fails = False
    signals.session._process.kill()


@pytest.mark.parametrize("go_on", [None, lambda: True], ids=["asked for", "later"])
def test_the_next_turn_stops_a_shell_that_a_failed_resume_let_go_late(late_signals, go_on):
    registry = late_signals.registry
    registry.suspend("athr_source", job_id="job-1")
    assert late_signals.is_stopped(True)
    late_signals.fails = True
    with pytest.raises(Refused):
        registry.resume("athr_source", job_id="job-1", go_on=go_on)
    late_signals.fails = False
    if go_on is not None:
        # A holder may be waiting: one command, and so one time limit, for a shell that fails.
        assert len(late_signals.late) == 1
    late_signals.late = [argv for argv in late_signals.late if "kill -CONT" in argv[2]]
    late_signals.they_arrive()
    assert not late_signals.is_stopped(False)

    registry.suspend("athr_source", job_id="job-2")
    assert late_signals.is_stopped(True)

    registry.resume("athr_source", job_id="job-1")
    registry.resume("athr_source", job_id="job-2")
    assert not late_signals.is_stopped(False)


def test_a_resume_lets_a_shell_go_on_that_a_failed_suspension_stopped_late(late_signals):
    registry = late_signals.registry
    late_signals.fails = True
    with pytest.raises(Refused):
        registry.suspend("athr_source", job_id="job-1")
    late_signals.fails = False
    late_signals.they_arrive()
    assert late_signals.is_stopped(True)

    registry.resume("athr_source", job_id="job-1")
    assert not late_signals.is_stopped(False)


def test_a_shell_that_is_gone_after_a_failed_resume_fails_no_later_request(late_signals):
    registry = late_signals.registry
    registry.suspend("athr_source", job_id="job-1")
    late_signals.fails = True
    with pytest.raises(Refused):
        registry.resume("athr_source", job_id="job-1")
    late_signals.program.kill()
    late_signals.program.wait()

    registry.suspend("athr_source", job_id="job-2")
    registry.resume("athr_source", job_id="job-1")
    registry.resume("athr_source", job_id="job-2")
    assert "athr_source" not in registry._suspended_workspaces


@pytest.mark.parametrize("ends_by", ["a failing shell", "a holder that waits"])
def test_a_shell_that_an_unfinished_resume_let_go_takes_input(late_signals, tmp_path, ends_by):
    registry = late_signals.registry
    (tmp_path / "second").mkdir()
    second = _LateSignals(tmp_path / "second")
    registry._sessions["athr_source"]["term_second"] = second.session
    try:
        registry.suspend("athr_source", job_id="job-1")
        answers = iter([True, ends_by == "a failing shell"])
        second.fails = True
        with contextlib.suppress(Refused):
            assert not registry.resume("athr_source", job_id="job-1", go_on=lambda: next(answers))[
                "ok"
            ]
        second.fails = False

        registry.get_for_control("athr_source", "term_late").write(b"x", now=time.monotonic())
        with pytest.raises(Refused, match="not ready"):
            registry.get_for_control("athr_source", "term_second")

        # The next suspension closes every terminal again, before it has stopped the first.
        late_signals.fails = True
        with pytest.raises(Refused):
            registry.suspend("athr_source", job_id="job-2")
        with pytest.raises(Refused, match="not ready"):
            registry.get_for_control("athr_source", "term_late")
    finally:
        late_signals.fails = second.fails = False
        second.session._process.kill()
