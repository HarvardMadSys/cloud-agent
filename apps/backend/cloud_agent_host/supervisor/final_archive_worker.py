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

The thread is a daemon, as the sweep's is: a process that exits without
quiescing does not wait for the uploads still queued. Each final it leaves is
finished by the next process's startup reconciliation, from its durable
marker: the stopped container with its bridge kept.
"""

from __future__ import annotations

import contextlib
import queue
import threading
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.supervisor.group_lifecycle_controller import StoppedFinal


class FinalArchiveWorker:
    """Finish each handed final on a daemon thread of its own, one at a time."""

    def __init__(self, finish: Callable[[StoppedFinal], object]) -> None:
        self._finish = finish
        self._lock = threading.Lock()
        #: The thread and the queue it drains, created with the first final;
        #: ``None`` in the queue ends the thread.
        self._thread: threading.Thread | None = None
        self._queue: queue.SimpleQueue[StoppedFinal | None] | None = None
        self._closed = False

    def start(self) -> None:
        """Take finals again when the supervisor restarts."""
        with self._lock:
            self._closed = False

    def quiesce(self) -> None:
        """Take no more finals, and finish every one already handed before returning."""
        with self._lock:
            self._closed = True
            thread, finals = self._thread, self._queue
            self._thread = self._queue = None
        if thread is not None and finals is not None:
            # Each queued final holds its group: run it, never drop it. The end
            # goes behind every final handed before the close.
            finals.put(None)
            thread.join()

    def hand_off(self, final: StoppedFinal) -> None:
        """Queue ``final``; a closed worker has it finished on the caller's thread instead.

        A thread that cannot start raises here and leaves nothing behind: the
        caller finishes ``final`` itself, and the next final starts a thread.
        """
        with self._lock:
            if not self._closed:
                if self._queue is None:
                    finals: queue.SimpleQueue[StoppedFinal | None] = queue.SimpleQueue()
                    thread = threading.Thread(
                        target=self._run,
                        args=(finals,),
                        daemon=True,
                        name="shared-sandbox-final-archive",
                    )
                    # Kept only once it runs. A queue kept for a thread that
                    # never started would hold every later final, and its
                    # group, with nothing to run it, and quiesce would fail
                    # joining that thread.
                    thread.start()
                    self._queue, self._thread = finals, thread
                self._queue.put(final)
                return
        self._finish(final)

    def _run(self, finals: queue.SimpleQueue[StoppedFinal | None]) -> None:
        while (final := finals.get()) is not None:
            # ``finish`` logs a final that fails; the next one still runs.
            with contextlib.suppress(Exception):
                self._finish(final)


__all__ = ["FinalArchiveWorker"]
