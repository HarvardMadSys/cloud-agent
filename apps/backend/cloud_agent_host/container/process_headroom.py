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

from cloud_agent_host.logging_utils import get_logger
from cloud_agent_shared.errors import SandboxError

if TYPE_CHECKING:
    import subprocess
    from collections.abc import Callable, Iterator

    from cloud_agent_host.container.exact_container import ExactContainer

logger = get_logger(__name__)

#: What the sandbox's own processes and threads may number.
SANDBOX_PIDS_LIMIT = 512
#: How many more a command of the host gets, of which several can overlap.
_HEADROOM = 128
#: The same once a program in the sandbox took that room before the command could start. It starts
#: from the processes that are there then: a lower limit ends none of them.
_MORE_HEADROOM = 256
#: No command of the host raises the limit past this, whatever the sandbox runs.
MAX_PIDS_LIMIT = 1024
_TRIES = 3
_UPDATE_TIMEOUT_S = 10.0
_COUNT_TIMEOUT_S = 10.0
_NOT_STARTED = b"OCI runtime exec failed"
#: The second is all Docker says when ``runc`` itself ran out while it started the command, with one
#: to four processes left.
_NO_PROCESS = re.compile(rb"resource temporarily unavailable|procReady not received", re.IGNORECASE)


class SandboxFull(SandboxError):
    """A command of the host did not start, because the sandbox has no process left."""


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
    limit: int = SANDBOX_PIDS_LIMIT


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
        limit = SANDBOX_PIDS_LIMIT + _HEADROOM
        for _ in range(_TRIES):
            with self._room(container_id, limit):
                result = command()
            if not refused_a_process(result):
                break
            limit = (self.processes(container_id) or limit) + _MORE_HEADROOM
        return result

    def processes(self, container_id: str) -> int | None:
        """How many processes and threads the container has, or ``None`` if Docker does not say."""
        with contextlib.suppress(SandboxError, ValueError):
            counted = self._exact.run(
                [
                    *(self._exact.backend.docker_binary, "stats", "--no-stream"),
                    *("--format={{.PIDs}}", container_id),
                ],
                timeout=_COUNT_TIMEOUT_S,
            )
            if counted.returncode == 0:
                return int(counted.stdout) or None
        return None

    def restore(self, container_id: str) -> None:
        """Set the limit a sandbox is created with again, unless a command has room now."""
        with self._container(container_id) as container, container.changing:
            if not container.running:
                self._limit(container_id, SANDBOX_PIDS_LIMIT)

    @contextlib.contextmanager
    def _container(self, container_id: str) -> Iterator[_Container]:
        with self._lock:
            container = self._containers.setdefault(container_id, _Container())
            container.waiting += 1
        try:
            yield container
        finally:
            with self._lock:
                container.waiting -= 1
                if not container.waiting:
                    del self._containers[container_id]

    @contextlib.contextmanager
    def _room(self, container_id: str, limit: int) -> Iterator[None]:
        with self._container(container_id) as container:
            with container.changing:
                container.running += 1
                container.limit = min(max(container.limit, limit), MAX_PIDS_LIMIT)
                self._limit(container_id, container.limit)
            try:
                yield
            finally:
                with container.changing:
                    container.running -= 1
                    if not container.running:
                        container.limit = SANDBOX_PIDS_LIMIT
                        self._limit(container_id, container.limit)

    def _limit(self, container_id: str, processes: int) -> None:
        """Change the limit. One that stays higher is set again at the sandbox's next start."""
        try:
            changed = self._exact.run(
                [
                    *(self._exact.backend.docker_binary, "update"),
                    *(f"--pids-limit={processes}", container_id),
                ],
                timeout=_UPDATE_TIMEOUT_S,
            )
            if changed.returncode == 0:
                return
            failure = changed.stderr.strip()[:300]
        except SandboxError as exc:
            failure = str(exc)
        logger.warning(
            "sandbox process limit could not be set to %d: %s",
            processes,
            failure,
            extra={"event": "sandbox_process_limit_failed", "container_id": container_id},
        )
