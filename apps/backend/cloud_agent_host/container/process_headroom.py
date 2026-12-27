"""Room for the host's own commands in a sandbox at its limit of processes.

``runc`` starts a command inside the container's limit, so in a full sandbox not even the command
that would end the leftovers starts. Docker says so, and the command has not run: it is run again
while the limit is a little higher.
"""

from __future__ import annotations

import contextlib
import re
import threading
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from cloud_agent_shared.errors import SandboxError

if TYPE_CHECKING:
    import subprocess
    from collections.abc import Callable, Iterator

    from cloud_agent_host.container.exact_container import ExactContainer

#: What the sandbox's own processes and threads may number.
SANDBOX_PIDS_LIMIT = 512
#: How many more it may hold while the host's own commands run, of which several can overlap.
_HEADROOM = 128
#: A command can lose its room to one in another process that puts the limit back.
_TRIES = 3
_UPDATE_TIMEOUT_S = 10.0
_NOT_STARTED = b"OCI runtime exec failed"
#: The second is all Docker says when ``runc`` itself ran out while it started the command, with one
#: to four processes left.
_NO_PROCESS = re.compile(rb"resource temporarily unavailable|procReady not received", re.IGNORECASE)


def refused_a_process(result: subprocess.CompletedProcess[bytes]) -> bool:
    """Whether Docker could not start a command because the sandbox has no process left."""
    return (
        result.returncode != 0
        and result.stdout.startswith(_NOT_STARTED)
        and _NO_PROCESS.search(result.stdout) is not None
    )


@dataclass
class _Container:
    """The commands that need or have room in one container."""

    #: Held while Docker changes the limit, so no other container's commands wait for it.
    changing: threading.Lock = field(default_factory=threading.Lock)
    waiting: int = 0
    running: int = 0


class ProcessHeadroom:
    """Raises a full container's limit while the host's commands run in it."""

    def __init__(self, exact: ExactContainer) -> None:
        self._exact = exact
        self._lock = threading.Lock()
        self._containers: dict[str, _Container] = {}

    def run_again(
        self, container_id: str, command: Callable[[], subprocess.CompletedProcess[bytes]]
    ) -> subprocess.CompletedProcess[bytes]:
        """Run ``command``, which the full container refused, with room for it."""
        for _ in range(_TRIES):
            with self._room(container_id):
                result = command()
            if not refused_a_process(result):
                break
        return result

    @contextlib.contextmanager
    def _room(self, container_id: str) -> Iterator[None]:
        with self._lock:
            container = self._containers.setdefault(container_id, _Container())
            container.waiting += 1
        try:
            with container.changing:
                container.running += 1
                self._limit(container_id, SANDBOX_PIDS_LIMIT + _HEADROOM)
            try:
                yield
            finally:
                with container.changing:
                    container.running -= 1
                    if not container.running:
                        self._limit(container_id, SANDBOX_PIDS_LIMIT)
        finally:
            with self._lock:
                container.waiting -= 1
                if not container.waiting:
                    del self._containers[container_id]

    def _limit(self, container_id: str, processes: int) -> None:
        # A failure shows in the command it was for. A limit left higher still is one.
        with contextlib.suppress(SandboxError):
            self._exact.run(
                [
                    *(self._exact.backend.docker_binary, "update"),
                    *(f"--pids-limit={processes}", container_id),
                ],
                timeout=_UPDATE_TIMEOUT_S,
            )
