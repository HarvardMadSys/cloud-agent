"""Real child processes with names of the test's choosing, and a fence around a real cleanup.

A cleanup under test ends every process of its UID, which here would be the user's own programs. The
fence shows it only the children, and fails on a signal to anything else.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator

#: Names a process may give itself. The kernel keeps 15 bytes, any but NUL, and does not escape
#: them in ``/proc/<pid>/stat``.
NAMES = {
    "latin-1": b"caf\xe9",
    "utf-8": "naïve 进程".encode(),
    "spaces-and-parentheses": b"a) S 1 (b) c",
    "everything": b"\xff) Z 1\n(\xe9 ) ",
}

_CHILD = """
import ctypes, sys, time
assert ctypes.CDLL(None).prctl(15, bytes.fromhex(sys.argv[1]), 0, 0, 0) == 0, "PR_SET_NAME"
print("named", flush=True)
time.sleep(60)
"""


class NamedProcesses:
    """Starts the children, and holds a cleanup to them."""

    def __init__(self) -> None:
        self._children: list[subprocess.Popen[bytes]] = []

    def start(self, name: bytes) -> subprocess.Popen[bytes]:
        """A child that has given itself ``name`` and then waits."""
        child = subprocess.Popen(
            [sys.executable, "-I", "-c", _CHILD, name.hex()], stdout=subprocess.PIPE
        )
        self._children.append(child)
        assert child.stdout is not None
        assert child.stdout.readline() == b"named\n"
        assert b"(" + name + b") " in Path(f"/proc/{child.pid}/stat").read_bytes()
        return child

    def fence(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Make the children the only processes in ``/proc``, and the only ones to signal."""
        kill = os.kill

        def listed(path: str) -> list[str]:
            assert path == "/proc"
            # Asking collects an ended child, which the sandbox's init does for an orphan.
            return [str(child.pid) for child in self._children if child.poll() is None]

        def guarded(pid: int, sig: int) -> None:
            assert pid in {child.pid for child in self._children}, f"signalled {pid}"
            kill(pid, sig)

        monkeypatch.setattr(os, "listdir", listed)
        monkeypatch.setattr(os, "kill", guarded)

    def close(self) -> None:
        """End and collect every child."""
        for child in self._children:
            child.send_signal(signal.SIGKILL)
            child.communicate()


@pytest.fixture
def named_processes() -> Iterator[NamedProcesses]:
    """Children for one test, ended after it."""
    processes = NamedProcesses()
    yield processes
    processes.close()
