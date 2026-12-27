"""The checkpoints that stops still owe, and when to try them again.

No checkpoint is taken of a container that has already stopped, except one its stop still owes. A
fault that passes must therefore not end that debt: without a checkpoint the sandbox cannot leave
this host, and is lost with it. The debt itself is on disk (``SandboxCheckpointStore.owed``). This
keeps only when it is due, in memory: a restarted Sandbox Manager tries what is owed at once.
"""

from __future__ import annotations

import threading
import time
from collections import Counter
from typing import TYPE_CHECKING, Final

from cloud_agent_host.archive.sandbox_archive_presigned import archive_fault_passes
from cloud_agent_host.archive.sandbox_archives import ArchiveNoSpace, CaptureSlotTimeout

if TYPE_CHECKING:
    from collections.abc import Callable

#: How long after each try that failed the next one begins. The first outlasts a control plane that
#: restarts; the second an outage of a few minutes. There are as many as a debt has recoveries.
CHECKPOINT_RETRY_DELAYS_S: Final = (60.0, 300.0)
#: How long a checkpoint waits at most after a try that gave way. The wait doubles from the first
#: delay each time, so that a busy host does not go on repeating the commit of a large sandbox.
MAX_GAVE_WAY_DELAY_S: Final = 3600.0
#: How many more times a checkpoint is begun that a killed manager or a passing fault interrupted.
MAX_CHECKPOINT_RECOVERIES: Final = len(CHECKPOINT_RETRY_DELAYS_S)
#: How many tries in a row may fail before they begin the checkpoint. They take about 40 minutes.
MAX_FAILED_BEGINNINGS: Final = 10


def checkpoint_fault_passes(error: Exception) -> bool:
    """Whether a checkpoint that failed with ``error`` may well be stored a little later."""
    return isinstance(error, ArchiveNoSpace | CaptureSlotTimeout) or archive_fault_passes(error)


class CheckpointRetries:
    """When each sandbox's owed checkpoint is due.

    An entry stays until the checkpoint is stored, given up or no longer owed, also while a retry
    of it runs, so that nothing which fails on the way loses the debt.
    """

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        #: Each sandbox's container, and when its checkpoint is begun again.
        self._due: dict[str, tuple[str, float]] = {}
        #: How many of each sandbox's last tries did not begin its checkpoint.
        self._not_begun: Counter[str] = Counter()
        #: How many tries of each sandbox's checkpoint gave way.
        self._gave_way: Counter[str] = Counter()

    def at_once(self, sandbox_id: str, container_id: str) -> None:
        """Have a container's checkpoint begun now, unless it already waits for its time."""
        with self._lock:
            waiting = self._due.get(sandbox_id)
            if waiting is None or waiting[0] != container_id:
                self._due[sandbox_id] = (container_id, self._clock())

    def later(self, sandbox_id: str, container_id: str, *, recoveries: int = 0) -> float:
        """Have a checkpoint begun again that ``recoveries`` recoveries did not store; in how long."""
        delay = CHECKPOINT_RETRY_DELAYS_S[min(recoveries, len(CHECKPOINT_RETRY_DELAYS_S) - 1)]
        with self._lock:
            self._due[sandbox_id] = (container_id, self._clock() + delay)
        return delay

    def gave_way(self, sandbox_id: str, container_id: str) -> float:
        """Have a checkpoint begun again whose try gave way, later each time; in how long."""
        with self._lock:
            delay = CHECKPOINT_RETRY_DELAYS_S[0] * 2 ** min(self._gave_way[sandbox_id], 10)
            delay = min(delay, MAX_GAVE_WAY_DELAY_S)
            self._gave_way[sandbox_id] += 1
            self._due[sandbox_id] = (container_id, self._clock() + delay)
        return delay

    def due(self) -> list[str]:
        """The sandboxes whose checkpoint is to be begun now, the longest waiting first."""
        with self._lock:
            now = self._clock()
            waiting = sorted((at, sandbox_id) for sandbox_id, (_, at) in self._due.items())
        return [sandbox_id for at, sandbox_id in waiting if at <= now]

    def not_begun(self, sandbox_id: str) -> int:
        """Count a try that failed before it began the checkpoint; how many did so in a row."""
        with self._lock:
            self._not_begun[sandbox_id] += 1
            return self._not_begun[sandbox_id]

    def begun(self, sandbox_id: str) -> None:
        """Count from none again the tries that do not begin a sandbox's checkpoint."""
        with self._lock:
            self._not_begun.pop(sandbox_id, None)

    def forget(self, sandbox_id: str) -> None:
        """Drop a checkpoint that is stored, given up or no longer owed."""
        with self._lock:
            self._due.pop(sandbox_id, None)
            self._gave_way.pop(sandbox_id, None)
            self._not_begun.pop(sandbox_id, None)
