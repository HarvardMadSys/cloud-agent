"""What a lost run left can clean up before it ends, with a real process that is stopped.

The reaper ends every process of its UID that it does not keep. Here it is shown the one process
that the test started, and may signal no other.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from typing import TYPE_CHECKING

import pytest

from cloud_agent_host.container import left_commands_reaper as reaper

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

#: As git does with `.git/index.lock`: a SIGTERM removes the lock, and nothing else does. The
#: reaper sends one every 50 ms until the process is gone, and Python runs a handler again in the
#: middle of itself, so the first thing it does is to ignore the next.
_LOCKS = """
import os, signal, sys, time
def end(*_):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    os.unlink(sys.argv[1])
    os._exit(0)
signal.signal(signal.SIGTERM, end)
open(sys.argv[1], "w").close()
print("locked", flush=True)
time.sleep(600)
"""


@pytest.fixture
def working(tmp_path: Path) -> Iterator[tuple[subprocess.Popen[bytes], Path]]:
    lock = tmp_path / "index.lock"
    process = subprocess.Popen(
        [sys.executable, "-I", "-c", _LOCKS, str(lock)], stdout=subprocess.PIPE
    )
    try:
        assert process.stdout is not None
        assert process.stdout.readline() == b"locked\n"
        yield process, lock
    finally:
        process.kill()
        process.wait()
        assert process.stdout is not None
        process.stdout.close()


@pytest.mark.parametrize("stopped", [False, True])
def test_a_process_at_work_removes_its_lock_though_it_was_stopped(
    monkeypatch: pytest.MonkeyPatch, working: tuple[subprocess.Popen[bytes], Path], stopped: bool
) -> None:
    process, lock = working
    uid, kill = os.getuid(), os.kill
    sent: list[int] = []

    def only_it(_uid: int) -> dict[int, reaper.Process]:
        found = reaper.read_process(process.pid, uid)
        return {} if found is None else {process.pid: found}

    def signal_it(pid: int, sig: int) -> None:
        assert pid == process.pid
        sent.append(sig)
        kill(pid, sig)

    monkeypatch.setattr(reaper, "read_processes", only_it)
    if stopped:
        process.send_signal(signal.SIGSTOP)
        deadline = time.monotonic() + 30
        while not only_it(uid)[process.pid].stopped:
            assert time.monotonic() < deadline
            time.sleep(0.01)
    monkeypatch.setattr(reaper.os, "kill", signal_it)
    left = reaper.Reaper(uid, lambda _processes: set())
    with pytest.raises(RuntimeError, match=f"survived cleanup: {process.pid}:"):
        left.look()
    assert sent == []

    left.reap()

    assert signal.SIGKILL not in sent
    assert (signal.SIGCONT in sent) is stopped
    assert process.wait(30) == 0
    assert not lock.exists()
    left.look()
