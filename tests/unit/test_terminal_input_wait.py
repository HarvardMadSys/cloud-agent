"""Input a program does not read ends with an error, and holds the terminal only for a bounded time."""

from __future__ import annotations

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
        session._pump_thread.join(5)


def test_a_paste_nothing_reads_is_reported_and_the_terminal_can_be_paused(monkeypatch):
    """``sleep`` stands for a dev server: it runs in the foreground and never reads its input."""
    monkeypatch.setattr(chat_sandbox_terminal, "_INPUT_WAIT_S", 0.5)
    refused: list[HTTPException] = []

    def paste(session):
        try:
            session.write(_PASTE * 10, now=time.monotonic())
        except HTTPException as exc:
            refused.append(exc)

    with _terminal("sleep", "60") as session:
        pasting = threading.Thread(target=paste, args=(session,), daemon=True)
        pasting.start()
        pasting.join(10)
        assert not pasting.is_alive()
        assert refused[0].status_code == 409
        assert "not reading its input" in refused[0].detail
        assert "was not sent" in refused[0].detail

        pausing = threading.Thread(target=session.suspend, daemon=True)
        pausing.start()
        pausing.join(10)
        assert not pausing.is_alive()


def test_a_program_that_reads_late_gets_the_whole_paste():
    read = (
        f"import os, time; time.sleep(0.5); left = {len(_PASTE)}\n"
        "while left: left -= len(os.read(0, min(left, 700)))\n"
        "print('read it all', flush=True)"
    )
    with _terminal(sys.executable, "-c", read) as session:
        session.write(_PASTE, now=time.monotonic())
        session._pump_thread.join(10)
        assert "read it all" in session.safe_output()["output"]
