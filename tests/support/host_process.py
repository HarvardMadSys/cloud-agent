"""The runner of a host in a process of its own, which starts the turns it is given.

``python -m tests.support.host_process BASE_URL HOST`` reads claimed turns from its standard input,
one line each, and starts them with the host's own :class:`TurnPool` and ``spawn_turn``. It answers
with one line for each. Between the lines it does what the claim loop does about its finished turns.

:class:`RunnerProcess` starts it, gives it turns and kills it with every turn it started, as the
end of the runner's container does.
"""

from __future__ import annotations

import contextlib
import json
import os
import select
import signal
import subprocess
import sys
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

from tests.support.host_turns import turn_process_argv
from tests.support.live_processes import live_descendants

from cloud_agent_host.service import turn_launch
from cloud_agent_host.service.host_runtime import TurnPool
from cloud_agent_host.service.host_service import _ClaimLoop

if TYPE_CHECKING:
    from collections.abc import Iterator

_REAP_S = 0.05


def main() -> None:
    """Start the turns on standard input until it ends."""
    base_url, host = sys.argv[1:]
    turns = TurnPool(
        launch=lambda claim: turn_launch.spawn_turn(
            claim, base_url=base_url, worker_id="a-worker", host=host
        )
    )
    unused = dict.fromkeys(
        (
            "config",
            "identity",
            "status",
            "qualification",
            "pool",
            "environment_tests",
            "sandbox_manager",
            "runtime_settings",
            "archive_settings",
            "client",
            "loops",
        )
    )
    loop = _ClaimLoop(**{**unused, "turns": turns})  # type: ignore[arg-type]
    with patch.object(turn_launch, "turn_argv", turn_process_argv):
        while True:
            loop._report_finished_turns()
            if not select.select([sys.stdin], [], [], _REAP_S)[0]:
                continue
            line = sys.stdin.readline()
            if not line:
                return
            started = turns.launch(json.loads(line))
            pid = None if started.handle is None else started.handle.pid  # type: ignore[attr-defined]
            print(json.dumps({"pid": pid, "detail": started.detail}), flush=True)


class RunnerProcess:
    """A host's runner, as a test starts and kills it."""

    def __init__(self, base_url: str, host: str) -> None:
        self._process = subprocess.Popen(
            [sys.executable, "-m", "tests.support.host_process", base_url, host],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )

    def launch(self, claim: dict[str, Any]) -> int:
        """Start a claimed turn; the process it runs in."""
        assert self._process.stdin is not None
        assert self._process.stdout is not None
        self._process.stdin.write(json.dumps(claim) + "\n")
        self._process.stdin.flush()
        started = json.loads(self._process.stdout.readline())
        assert started["pid"] is not None, started["detail"]
        return int(started["pid"])

    def kill(self) -> None:
        """Kill the runner and every turn it runs."""
        turns = live_descendants(self._process.pid)
        self._process.kill()
        for pid in turns:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
        # After the turns, which hold its standard output too.
        self._process.communicate()


@contextlib.contextmanager
def runner_process(base_url: str, host: str) -> Iterator[RunnerProcess]:
    """A :class:`RunnerProcess`, for as long as the block runs."""
    runner = RunnerProcess(base_url, host)
    try:
        yield runner
    finally:
        runner.kill()


if __name__ == "__main__":
    main()
