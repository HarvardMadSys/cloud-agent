"""Input that a program does not read, or reads slowly, and what else the terminal does meanwhile."""

from __future__ import annotations

import hashlib
import os
import pty
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from cloud_agent_host.container import chat_sandbox_terminal
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.manager_api import terminal_manager
from cloud_agent_host.terminal_session import _TerminalSession

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="needs a Linux PTY")

_PASTE = b"a line of a pasted log file\n" * 2000


@contextmanager
def _terminal(*command: str):
    """A session whose program is ``command``, on a real PTY that passes every byte through."""
    ours, theirs = pty.openpty()
    subprocess.run(["stty", "raw", "-echo"], stdin=theirs, check=True)
    child = subprocess.Popen(
        command, stdin=theirs, stdout=theirs, stderr=theirs, start_new_session=True
    )
    os.close(theirs)
    manager = SimpleNamespace(
        exec_capture=lambda *_a, **_k: SimpleNamespace(returncode=0),
        backend=SimpleNamespace(gid=os.getgid()),
    )
    process = chat_sandbox_terminal._RetainedTerminalProcess(
        child, manager=manager, spec=None, pidfile="/unused", input_fd=ours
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
        session._pump_thread.join(30)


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
    monkeypatch.setattr(chat_sandbox_terminal, "_INPUT_WAIT_S", 0.5)
    refused: list[str] = []
    with _terminal("sleep", "60") as session:
        assert _ends(_started(_refused, session, _PASTE * 10, refused), 10)
        assert _ends(_started(_refused, session, b"y", refused), 10)
        assert _ends(_started(session.suspend), 10)
    assert "not reading its input" in refused[0] and "Part of what" in refused[0]
    assert refused[1].endswith("What you typed or pasted was not sent.")


def test_a_program_that_reads_slowly_gets_the_whole_paste(monkeypatch):
    """It takes longer than input waits for one that takes nothing, and never stops that long."""
    monkeypatch.setattr(chat_sandbox_terminal, "_INPUT_WAIT_S", 1.0)
    paste = _PASTE * 4
    with _terminal(*_reader(len(paste), each=4096, pause=0.05, first=0.4)) as session:
        began = time.monotonic()
        session.write(paste, now=began)
        assert time.monotonic() - began > 1.0
        session._pump_thread.join(10)
        assert hashlib.sha256(paste).hexdigest() in session.safe_output()["output"]


def test_a_paste_that_is_read_too_slowly_ends_at_the_limit(monkeypatch):
    monkeypatch.setattr(chat_sandbox_terminal, "_INPUT_LIMIT_S", 0.5)
    refused: list[str] = []
    with _terminal(*_reader(10**9, each=1024, pause=0.05)) as session:
        assert _ends(_started(_refused, session, _PASTE * 20, refused), 10)
    assert "too slowly" in refused[0]


def test_what_was_cut_is_ended_before_any_further_input(monkeypatch):
    """The rest of a character and the end of the paste go out as soon as there is room."""
    monkeypatch.setattr(chat_sandbox_terminal, "_INPUT_WAIT_S", 0.2)
    paste = b"\x1b[200~" + "\u20ac".encode() * 100_000 + b"\x1b[201~"
    # A pipe is full to the byte, where a PTY may still take a few.
    theirs, ours = os.pipe()
    child = subprocess.Popen(["sleep", "60"])
    process = chat_sandbox_terminal._RetainedTerminalProcess(
        child, manager=None, spec=None, pidfile="/unused", input_fd=ours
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
    typed = chat_sandbox_terminal._TypedInput()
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

        process._manager.exec_capture = hang_up
        assert _ends(_started(session.close), 10)
        assert ended == [True]
    assert refused == ["terminal is closed"]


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
