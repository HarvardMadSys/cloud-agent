"""The checkpoints of stops that a passing fault kept from being stored, and when to try again.

No checkpoint is taken of a container that has already stopped, except one its stop still owes. A
fault that passes must therefore not end that debt: without a checkpoint the sandbox cannot leave
this host, and is lost with it. The debt itself is on disk (``SandboxCheckpointStore.owed``). This
keeps only when it is due, in memory: a restarted Sandbox Manager tries what is owed at once.
"""

from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING, Final

from cloud_agent_host.archive.sandbox_archive_presigned import archive_fault_passes
from cloud_agent_host.archive.sandbox_archives import ArchiveNoSpace, CaptureSlotTimeout

if TYPE_CHECKING:
    from collections.abc import Callable

#: How long after each try that failed the next one begins. The first outlasts a control plane that
#: restarts; the second an outage of a few minutes. There are as many as a debt has recoveries.
CHECKPOINT_RETRY_DELAYS_S: Final = (60.0, 300.0)
#: How many more times a checkpoint is begun that a killed manager or a passing fault interrupted.
MAX_CHECKPOINT_RECOVERIES: Final = len(CHECKPOINT_RETRY_DELAYS_S)


def checkpoint_fault_passes(error: Exception) -> bool:
    """Whether a checkpoint that failed with ``error`` may well be stored a little later."""
    return isinstance(error, ArchiveNoSpace | CaptureSlotTimeout) or archive_fault_passes(error)


class CheckpointRetries:
    """When the checkpoint that each sandbox's stopped container owes is due."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        #: Each sandbox's container, and when its checkpoint is begun again.
        self._due: dict[str, tuple[str, float]] = {}

    def later(self, sandbox_id: str, container_id: str, *, recoveries: int) -> float:
        """Have a checkpoint begun again that ``recoveries`` recoveries did not store; in how long."""
        delay = CHECKPOINT_RETRY_DELAYS_S[recoveries]
        with self._lock:
            self._due[sandbox_id] = (container_id, self._clock() + delay)
        return delay

    def due(self, sandbox_id: str, container_id: str) -> bool:
        """Whether this container's checkpoint is to be begun again now."""
        with self._lock:
            container, due_at = self._due.get(sandbox_id, ("", 0.0))
        return container == container_id and self._clock() >= due_at

    def forget(self, sandbox_id: str) -> None:
        """Drop a checkpoint that is begun now, or that is no longer owed."""
        with self._lock:
            self._due.pop(sandbox_id, None)
