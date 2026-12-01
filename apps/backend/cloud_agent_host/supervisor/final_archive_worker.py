"""The archive worker: the idle sweep's final archives, uploaded off the sweep's thread.

The idle sweep stops each expired group and hands its final archive here
(:class:`~cloud_agent_host.supervisor.group_lifecycle_controller.StoppedFinal`)
with the stop's hold and lifecycle check still held. The group stays stopping
until its final is uploaded, as it did while the sweep uploaded it inline, and
the sweep goes on to stop the next group instead of keeping its VM running
behind the upload.

One thread runs the finals in the order they were handed. Every final and
checkpoint takes the host's one capture slot, so a second thread would only
wait for that slot, against the same operation deadline that bounds the upload.
Quiescing finishes every final already handed before it returns: none is left
holding its group, and none is still uploading once the archive services close.
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.supervisor.group_lifecycle_controller import StoppedFinal


class FinalArchiveWorker:
    """Finish each handed final on a thread of its own, one at a time."""

    def __init__(self, finish: Callable[[StoppedFinal], object]) -> None:
        self._finish = finish
        self._lock = threading.Lock()
        self._executor: ThreadPoolExecutor | None = None
        self._closed = False

    def start(self) -> None:
        """Take finals again when the supervisor restarts."""
        with self._lock:
            self._closed = False

    def quiesce(self) -> None:
        """Take no more finals, and finish every one already handed before returning."""
        with self._lock:
            self._closed = True
            executor, self._executor = self._executor, None
        if executor is not None:
            # Each queued final holds its group: run it, never cancel it.
            executor.shutdown(wait=True)

    def hand_off(self, final: StoppedFinal) -> None:
        """Queue ``final``; a closed worker has it finished on the caller's thread instead."""
        with self._lock:
            if not self._closed:
                if self._executor is None:
                    self._executor = ThreadPoolExecutor(
                        max_workers=1, thread_name_prefix="shared-sandbox-final-archive"
                    )
                self._executor.submit(self._finish, final)
                return
        self._finish(final)


__all__ = ["FinalArchiveWorker"]
