"""Input that a program does not read, or reads slowly, and what else the terminal does meanwhile."""

from __future__ import annotations

import contextlib
import hashlib
import os
import pty
import signal
import subprocess
import sys
import termios
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from tests.support.named_processes import NAMES, NamedProcesses, named_processes as named_processes

from cloud_agent_host import terminal_session
from cloud_agent_host.container import sandbox_terminals
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.manager_api import terminal_manager
from cloud_agent_host.terminal_session import _TerminalSession

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="needs a Linux PTY")

_PASTE = b"a line of a pasted log file\n" * 2000


@pytest.fixture(autouse=True)
def _a_close_with_time(monkeypatch):
    """A close looks through every process of this machine, thousands of them where a sandbox has
    few, and a busy one runs the writer of a paste again late. A close that gives up on either
    leaves the writer of these tests waiting for good."""
    monkeypatch.setattr(sandbox_terminals, "_END_INPUT_S", 60)
    program = sandbox_terminals._END_WITH_INPUT
    pause = "time.sleep(0.001 if unread else 0.02)"
    assert pause in program
    monkeypatch.setattr(
        sandbox_terminals,
        "_END_WITH_INPUT",
        program.replace(pause, "time.sleep(0.001 if unread else 0.5)"),
    )


#: How long a terminal's output may take to end. That of a test which keeps the terminal open, or
#: whose program outlives it, never does.
_OUTPUT_WAIT_S = 0.3


@pytest.fixture(autouse=True)
def _a_short_wait_for_output_that_does_not_end(monkeypatch):
    monkeypatch.setattr(terminal_session, "LAST_OUTPUT_WAIT_S", _OUTPUT_WAIT_S)


@contextmanager
def _terminal(*command: str):
    """A session whose program is ``command``, on a real PTY that passes every byte through."""
    ours, theirs = pty.openpty()
    subprocess.run(["stty", "raw", "-echo"], stdin=theirs, check=True)
    child = subprocess.Popen(
        command, stdin=theirs, stdout=theirs, stderr=theirs, start_new_session=True
    )
    os.close(theirs)
    commands = SimpleNamespace(
        exec_capture=lambda *_a, **_k: SimpleNamespace(returncode=0),
        backend=SimpleNamespace(gid=os.getgid()),
    )
    process = sandbox_terminals._RetainedTerminalProcess(
        child, commands=commands, spec=None, pidfile="/unused", input_fd=ours
    )
    session = _TerminalSession(
        terminal_id="term_1", process=process, rows=24, cols=80, now=time.monotonic()
    )
    session.start()
    try:
        yield session
    finally:
        child.kill()
        child.wait()
        session._pump_thread.join(_OUTPUT_WAIT_S)


def _started(target, *args) -> threading.Thread:
    thread = threading.Thread(target=target, args=args, daemon=True)
    thread.start()
    return thread


def _ends(thread: threading.Thread, within: float) -> bool:
    thread.join(within)
    return not thread.is_alive()


def _refused(session, data: bytes, into: list[str]) -> None:
    try:
        session.write(data, now=time.monotonic())
    except HTTPException as exc:
        assert exc.status_code == 409
        into.append(exc.detail)


def _reader(count: int, *, each: int, pause: float, first: float = 0.0) -> tuple[str, ...]:
    """A program that reads ``count`` bytes in steps with pauses, and prints a digest of them."""
    return (
        sys.executable,
        "-c",
        "import hashlib, os, time\n"
        f"time.sleep({first}); got = b''\n"
        f"while len(got) < {count}:\n"
        f"    got += os.read(0, min({each}, {count} - len(got))); time.sleep({pause})\n"
        "print(hashlib.sha256(got).hexdigest(), flush=True)\n",
    )


def test_a_paste_nothing_reads_is_reported_and_the_terminal_can_be_paused(monkeypatch):
    """``sleep`` stands for a dev server: it runs in the foreground and never reads its input."""
    monkeypatch.setattr(sandbox_terminals, "_INPUT_WAIT_S", 0.5)
    refused: list[str] = []
    with _terminal("sleep", "60") as session:
        assert _ends(_started(_refused, session, _PASTE * 10, refused), 10)
        assert _ends(_started(_refused, session, b"y", refused), 10)
        assert _ends(_started(session.suspend), 10)
    assert "not reading its input" in refused[0] and "Part of what" in refused[0]
    assert refused[1].endswith("What you typed or pasted was not sent.")


def test_a_program_that_reads_slowly_gets_the_whole_paste(monkeypatch):
    """It takes longer than input waits for one that takes nothing, and never stops that long."""
    monkeypatch.setattr(sandbox_terminals, "_INPUT_WAIT_S", 1.0)
    paste = _PASTE * 4
    with _terminal(*_reader(len(paste), each=4096, pause=0.05, first=0.4)) as session:
        began = time.monotonic()
        session.write(paste, now=began)
        assert time.monotonic() - began > 1.0
        session._pump_thread.join(10)
        assert hashlib.sha256(paste).hexdigest() in session.safe_output()["output"]


def test_a_paste_that_is_read_too_slowly_ends_at_the_limit(monkeypatch):
    monkeypatch.setattr(sandbox_terminals, "_INPUT_LIMIT_S", 0.5)
    refused: list[str] = []
    with _terminal(*_reader(10**9, each=1024, pause=0.05)) as session:
        assert _ends(_started(_refused, session, _PASTE * 20, refused), 10)
    assert "too slowly" in refused[0]


def test_what_was_cut_is_ended_before_any_further_input(monkeypatch):
    """The rest of a character and the end of the paste go out as soon as there is room."""
    monkeypatch.setattr(sandbox_terminals, "_INPUT_WAIT_S", 0.2)
    paste = b"\x1b[200~" + "\u20ac".encode() * 100_000 + b"\x1b[201~"
    # A pipe is full to the byte, where a PTY may still take a few.
    theirs, ours = os.pipe()
    child = subprocess.Popen(["sleep", "60"])
    process = sandbox_terminals._RetainedTerminalProcess(
        child, commands=None, spec=None, pidfile="/unused", input_fd=ours
    )
    try:
        with pytest.raises(SandboxError, match="Part of what"):
            process.write(paste)
        with pytest.raises(SandboxError, match="typed or pasted was not sent"):
            process.write(b"lost\r")
        got = os.read(theirs, 1 << 20)
        process.write(b"ls\r")
        got += os.read(theirs, 1 << 20)
    finally:
        child.kill()
        child.wait()
        process._close_input()
        os.close(theirs)
    text = got.decode()
    assert text.startswith("\x1b[200~\u20ac")
    assert text.endswith("\u20ac\x1b[201~ls\r")


@pytest.mark.parametrize(
    ("before", "data", "sent", "ending"),
    [
        (b"", b"plain text", 5, b""),
        (b"", "a\u20acb".encode(), 2, b"\x82\xac"),
        (b"", b"\x1b[200~text\x1b[201~", 8, b"\x1b[201~"),
        (b"", b"\x1b[200~text\x1b[201~", 3, b"00~\x1b[201~"),
        (b"", b"\x1b[200~text\x1b[201~ls", 12, b"201~"),
        (b"\x1b[200~text", b"more", 0, b"\x1b[201~"),
        (b"\x1b[200~text\x1b[2", b"01~", 0, b"01~"),
        (b"\x1b[200~text\x1b[201~", b"ls\r", 1, b""),
    ],
)
def test_the_end_that_cut_input_needs(before, data, sent, ending):
    typed = sandbox_terminals._TypedInput()
    typed.sent(before)
    assert typed.cut(data, sent) == ending
    assert not typed.pasting


def test_input_to_a_terminal_whose_other_end_closed_fails_at_once_without_spinning():
    refused: list[str] = []
    with _terminal("sh", "-c", "exec <&- >&- 2>&-; sleep 60") as session:
        spent = time.process_time()
        assert _ends(_started(_refused, session, _PASTE * 10, refused), 3)
        assert time.process_time() - spent < 1
    assert refused == ["terminal is closed"]


def test_closing_a_terminal_does_not_wait_for_its_input():
    refused: list[str] = []
    ended: list[bool] = []
    with _terminal("sleep", "60") as session:
        writing = _started(_refused, session, _PASTE * 10, refused)
        time.sleep(0.3)
        assert writing.is_alive()
        process = session._process

        def hang_up(*_args, **_kwargs):
            ended.append(_ends(writing, 3))
            process._process.kill()
            return SimpleNamespace(returncode=0)

        process._commands.exec_capture = hang_up
        assert _ends(_started(session.close), 10)
        assert ended == [True]
    assert refused == ["terminal is closed"]


def _run_here(_spec, argv, **options):
    """An exec whose program runs on this machine."""
    argv = [sys.executable, *argv[1:]] if argv[0] == "python3" else argv
    return subprocess.run(argv, capture_output=True, timeout=options["timeout_s"], check=False)


@contextmanager
def _closable(tmp_path, *command: str, canonical: bool = False):
    """A session whose close runs its real programs, on the process that ``command`` starts."""
    pidfile = tmp_path / "terminal-1.pid"
    with _terminal(*command) as session:
        process = session._process
        if canonical:
            subprocess.run(["stty", "sane", "-echo"], stdin=process._input_fd, check=True)
        pidfile.write_text(f"{process._process.pid}\n")
        process._pidfile = str(pidfile)
        process._commands.exec_capture = _run_here
        yield session


def test_a_close_throws_away_what_no_program_read(tmp_path):
    """Kata starts no command in a sandbox whose ended terminal still has unread input."""
    with _closable(tmp_path, "sleep", "60") as session:
        session.write(b"typed", now=time.monotonic())
        # What Kata's agent does with the input that reached the sandbox: it waits to write it.
        inside = os.dup(session._process._input_fd)
        os.set_blocking(inside, True)
        pending = _started(os.write, inside, _PASTE * 10)
        time.sleep(0.3)
        assert pending.is_alive()
        session.close()
        assert _ends(pending, 5)
        os.close(inside)
        # The rest of its paste is gone, so the program did not run again.
        assert session._process.wait() == -signal.SIGKILL
    assert not (tmp_path / "terminal-1.pid").exists()


_WORKS = 'while read -r line; do echo "$line" >> "$0"; done'


@pytest.mark.parametrize(
    "program",
    [
        _WORKS,
        f"set -m; bash -c '{_WORKS}' \"$0\"",
        f"cat | {_WORKS}",
        'while read -r line; do sh -c "echo $line >> $0" < /dev/null; done',
        f"setsid -w bash -c '{_WORKS}' \"$0\"",
        f"trap '' HUP; {_WORKS}",
    ],
    ids=["read", "own group", "pipeline", "children", "own session", "ignores hangup"],
)
def test_a_close_leaves_no_program_a_part_of_a_line(tmp_path, program):
    """A command that lost its end can be another command."""
    done = tmp_path / "done.txt"
    lines = [f"line-{number:05d}-abcdefghijklmnopqrstuvwxyz-end" for number in range(20_000)]
    with _closable(tmp_path, "bash", "-c", program, str(done), canonical=True) as session:
        session.write(b"line-start\n", now=time.monotonic())
        terminal = os.open(f"/proc/{session._process._process.pid}/fd/0", os.O_NOCTTY)
        # Most of a paste waits outside the terminal, and follows as soon as there is room.
        inside = os.dup(session._process._input_fd)
        os.set_blocking(inside, True)
        paste = "\n".join([*lines, ""]).encode()
        writing = _started(os.write, inside, paste)
        while not done.exists() or done.stat().st_size < 1000:
            time.sleep(0.01)
        assert writing.is_alive()
        session.close()
        _throw_away_the_rest(terminal, writing)
        os.close(terminal)
        os.close(inside)
        first, *ran = done.read_text().splitlines()
        time.sleep(0.2)
    assert first == "line-start"
    assert ran == lines[: len(ran)]
    assert done.read_text().splitlines()[1:] == ran, "it went on after the close"


@pytest.mark.parametrize("signal_name", ["HUP", ""])
def test_a_program_that_was_sent_little_still_ends_itself(tmp_path, signal_name):
    """The Enter that a server never read is no paste that was cut.

    An action gets its signal from the caller, and must be there to act on it.
    """
    said = tmp_path / "said"
    program = 'trap "echo ended > $0; exit 0" HUP; echo up > "$0"; while :; do sleep 0.05; done'
    with _closable(tmp_path, "bash", "-c", program, str(said), canonical=True) as session:
        while not said.exists() or not said.read_text():
            time.sleep(0.01)
        session.write(b"\n", now=time.monotonic())
        assert session._process._end_with_input(signal_name)
        if not signal_name:
            time.sleep(0.2)
            assert said.read_text() == "up\n"
            session._process._process.send_signal(signal.SIGHUP)
        assert session._process.wait() == 0
    assert said.read_text() == "ended\n"


def test_a_process_with_any_name_does_not_stop_the_close(tmp_path, named_processes: NamedProcesses):
    """The close looks through every process, and one can give itself a name that is no text."""
    for name in NAMES.values():
        named_processes.start(name)
    with _closable(tmp_path, "sleep", "60", canonical=True) as session:
        session.write(b"\n", now=time.monotonic())
        assert session._process._end_with_input("HUP")
        assert session._process.wait() == -signal.SIGHUP


#: Jobs of a terminal that has bash's own descriptors of it, as every job there does. The last one
#: writes to the terminal, from a session of its own.
_JOBS = """
exec 30<&0 31>&1
nohup sleep 600 < /dev/null > /dev/null 2>&1 & echo $! >> "$0"
setsid sleep 600 < /dev/null > /dev/null 2>&1 & echo $! >> "$0"
setsid sleep 600 < /dev/null & echo $! >> "$0"
echo ready >> "$0"
exec sleep 600
"""


def _job_states(pids: list[int]) -> str:
    def state(pid: int) -> str:
        try:
            return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        except OSError:
            return "-"

    return "".join(state(pid) for pid in pids).replace("Z", "-")


def _settled_states(pids: list[int]) -> str:
    """Their states once none is on its way to another.

    A signal is acted on when its process runs next, which a busy machine puts off. Until then
    the process shows as running, so these sleepers have to leave that state first.
    """
    deadline = time.monotonic() + 10
    while set("RD") & set(states := _job_states(pids)) and time.monotonic() < deadline:
        time.sleep(0.01)
    return states


@contextmanager
def _beside_jobs(tmp_path, *, cut: bool):
    listed = tmp_path / "jobs"
    pids: list[int] = []
    with _closable(tmp_path, "bash", "-c", _JOBS, str(listed), canonical=True) as session:
        while not listed.exists() or "ready" not in listed.read_text():
            time.sleep(0.01)
        pids = [int(pid) for pid in listed.read_text().split()[:-1]]
        time.sleep(0.2)
        session.write(b"\n", now=time.monotonic())
        if cut:
            terminal = os.open(f"/proc/{session._process._process.pid}/fd/0", os.O_NOCTTY)
            inside = os.dup(session._process._input_fd)
            os.set_blocking(inside, True)
            pending = _started(os.write, inside, _PASTE)
            time.sleep(0.2)
            assert pending.is_alive()
        try:
            yield session, pids
        finally:
            for pid in pids:
                with contextlib.suppress(ProcessLookupError):
                    os.kill(pid, signal.SIGKILL)
            if cut:
                _throw_away_the_rest(terminal, pending)
                os.close(terminal)
                os.close(inside)


def _throw_away_the_rest(terminal: int, pending: threading.Thread) -> None:
    """A close stops throwing away once the terminal stays empty, and a busy machine can hand
    it more of a paste after that. No program reads it then, and its writer would stay for good."""
    deadline = time.monotonic() + 30
    while not _ends(pending, 0.02) and time.monotonic() < deadline:
        termios.tcflush(terminal, termios.TCIFLUSH)
    assert not pending.is_alive()


@pytest.mark.parametrize("cut", [False, True], ids=["key", "cut paste"])
def test_a_close_leaves_the_jobs_that_outlive_a_terminal(tmp_path, cut):
    with _beside_jobs(tmp_path, cut=cut) as (session, jobs):
        session.close()
        session._process.wait()
        assert _settled_states(jobs) == "SSS"


@pytest.mark.parametrize("cut", [False, True], ids=["key", "cut paste"])
def test_a_close_of_a_paused_terminal_leaves_nothing_paused(tmp_path, cut):
    """Its whole process group was paused, so that is what has to end."""
    with _beside_jobs(tmp_path, cut=cut) as (session, jobs):
        session.suspend()
        assert _settled_states(jobs)[0] == "T"
        session.close()
        session._process.wait()
        assert _settled_states(jobs) == "-SS"


@pytest.mark.parametrize("fault", ["raise MemoryError", "os.kill(os.getpid(), signal.SIGKILL)"])
def test_nothing_stays_stopped_when_the_close_is_interrupted(tmp_path, monkeypatch, fault):
    program = sandbox_terminals._END_WITH_INPUT
    assert "    cut = discard()\n" in program
    monkeypatch.setattr(
        sandbox_terminals,
        "_END_WITH_INPUT",
        program.replace("    cut = discard()\n", f"    {fault}\n"),
    )
    with _beside_jobs(tmp_path, cut=False) as (session, jobs):
        session.close()
        assert session._process.wait() == -signal.SIGHUP
        assert _settled_states(jobs) == "SSS"


def test_input_stays_when_its_readers_cannot_be_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox_terminals, "_END_INPUT_S", 0)
    got = tmp_path / "got"
    with _closable(
        tmp_path, "sh", "-c", 'sleep 1; head -c 5 > "$0"; sleep 60', str(got)
    ) as session:
        session.write(b"typed", now=time.monotonic())
        assert not session._process._end_with_input("HUP")
        while not got.exists() or got.stat().st_size < 5:
            time.sleep(0.01)
    assert got.read_bytes() == b"typed"


def test_a_pause_waits_for_a_close():
    """The turn that asks for the pause must not start beside a program that still runs."""
    with _terminal("sleep", "60") as session:
        order: list[str] = []
        closing = threading.Event()

        def kill() -> None:
            closing.set()
            time.sleep(0.3)
            order.append("closed")

        session._process.kill = kill
        close = _started(session.close)
        assert closing.wait(5)
        session.suspend()
        order.append("paused")
        assert _ends(close, 5)
    assert order == ["closed", "paused"]


def test_a_terminal_whose_shell_is_gone_closes_although_its_client_stays(tmp_path):
    """Docker's client can outlive the shell it attached to, and the shell removed its pidfile."""
    pidfile = tmp_path / "terminal-1.pid"
    shell = subprocess.Popen(
        [
            "sh",
            "-c",
            'trap "rm -f $0; exit 0" HUP; echo $$ > "$0"; while :; do sleep 0.05; done',
            str(pidfile),
        ],
        start_new_session=True,
    )
    with _terminal("sleep", "60") as client:
        process = client._process
        process._pidfile = str(pidfile)
        process._commands.exec_capture = _run_here
        client.close()
        assert client.state == "closed"
        assert process._process.poll() is not None
    assert shell.wait(5) == 0


def test_a_terminal_closed_before_its_shell_wrote_the_pidfile_waits_for_it(tmp_path):
    """The shell creates the file empty and writes its number a moment later."""
    pidfile = tmp_path / "terminal-1.pid"
    pidfile.touch()
    with _terminal("sleep", "60") as session:
        process = session._process
        process._pidfile = str(pidfile)
        process._commands.exec_capture = _run_here
        closing = _started(session.close)
        assert not _ends(closing, 0.5)
        pidfile.write_text(f"{process._process.pid}\n")
        assert _ends(closing, 10)
        assert session.state == "closed"
        assert process._process.wait() == -signal.SIGHUP


def test_a_terminal_whose_shell_ended_by_itself_closes_although_its_client_stays(tmp_path):
    shell = subprocess.Popen(["true"], start_new_session=True)
    shell.wait()
    pidfile = tmp_path / "terminal-1.pid"
    pidfile.write_text(f"{shell.pid}\n")
    with _terminal("sleep", "60") as client:
        client._process._pidfile = str(pidfile)
        client._process._commands.exec_capture = _run_here
        client.close()
        assert client.state == "closed"


def test_a_resize_does_not_wait_for_input():
    with _terminal("sleep", "60") as session:
        writing = _started(_refused, session, _PASTE * 10, [])
        time.sleep(0.3)
        resizing = _started(lambda: session.resize(rows=40, cols=100, now=time.monotonic()))
        assert _ends(resizing, 3)
        assert writing.is_alive()
        assert session.descriptor()["rows"] == 40


def test_pausing_several_stuck_terminals_waits_once_for_all_of_them(monkeypatch):
    monkeypatch.setattr(terminal_manager, "_INPUT_PAUSE_S", 1.0)
    refused: list[str] = []
    with (
        _terminal("sleep", "60") as one,
        _terminal("sleep", "60") as two,
        _terminal("sleep", "60") as three,
    ):
        sessions = [one, two, three]
        writing = [_started(_refused, s, _PASTE * 10, refused) for s in sessions]
        time.sleep(0.3)
        manager = terminal_manager._TerminalManager(idle_ttl_s=60, hard_ttl_s=60, max_sessions=9)
        manager._sessions["workspace"] = {str(at): s for at, s in enumerate(sessions)}
        began = time.monotonic()
        answer = manager.suspend("workspace", job_id="job")
        assert time.monotonic() - began < 2.5
        assert answer == {"ok": True, "suspended": 3}
        assert all(_ends(thread, 3) for thread in writing)
        assert all(s._process._suspended for s in sessions)
        assert all(s._process._input_by is None for s in sessions)
    assert len(refused) == 3
    assert all("next turn paused the terminal" in detail for detail in refused)
