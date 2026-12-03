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

The thread goes on to the next final after one that raises an ``Exception``,
but a ``BaseException`` ends it, as it ends any thread: a ``SystemExit`` or
``KeyboardInterrupt`` that a library raises during an upload. The finals it
had not reached stay queued, each still holding its group. The next hand-off
starts a thread that runs them first, and quiescing finishes them itself.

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
    from collections.abc import Callable, Iterator

    from cloud_agent_host.supervisor.group_lifecycle_controller import StoppedFinal


class FinalArchiveWorker:
    """Finish each handed final on a daemon thread of its own, one at a time."""

    def __init__(self, finish: Callable[[StoppedFinal], object]) -> None:
        self._finish = finish
        self._lock = threading.Lock()
        #: The thread and the queue it drains, created with the first final;
        #: ``None`` in the queue ends the thread. A thread that died stays here
        #: with its queue until a new thread takes that queue over.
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
            # A thread that died stopped short of the end: the finals it did
            # not reach are finished here.
            self._finish_left(finals)

    def hand_off(self, final: StoppedFinal) -> None:
        """Queue ``final``; a closed worker has it finished on the caller's thread instead.

        With no thread running, the hand-off starts one. A thread that died
        left its queue, and the new thread takes that queue over: it runs the
        finals still in it first, in the order they were handed.

        A thread that cannot start raises here and leaves nothing behind: the
        caller finishes ``final`` itself, the finals a dead thread left are
        finished here before the error is raised, and the next final tries to
        start a thread again. Under sustained thread exhaustion, then, each
        expired group's final is uploaded inline on the sweep's thread, one
        after another, as before this worker: safe and slower, not a hang.
        """
        start_error: Exception | None = None
        with self._lock:
            if not self._closed:
                try:
                    self._running_queue_locked().put(final)
                except Exception as exc:
                    start_error = exc
                    left, self._thread, self._queue = self._queue, None, None
                else:
                    return
        if start_error is not None:
            # Outside the handler: an upload that failed in it would carry the
            # start error as its context, and its failure log would name that.
            self._finish_left(left)
            raise start_error
        self._finish(final)

    def _running_queue_locked(self) -> queue.SimpleQueue[StoppedFinal | None]:
        """The queue of a running thread, started here if none runs; the caller holds the lock.

        A new thread takes over a dead thread's queue, or a new one, and both
        are kept only once it runs. A queue kept for a thread that never
        started would hold every later final, and its group, with nothing to
        run it, and quiesce would fail joining that thread.
        """
        if self._thread is not None and self._queue is not None and self._thread.is_alive():
            return self._queue
        finals: queue.SimpleQueue[StoppedFinal | None] = (
            self._queue if self._queue is not None else queue.SimpleQueue()
        )
        thread = threading.Thread(
            target=self._run,
            args=(finals,),
            daemon=True,
            name="shared-sandbox-final-archive",
        )
        thread.start()
        self._queue, self._thread = finals, thread
        return finals

    def _finish_left(self, finals: queue.SimpleQueue[StoppedFinal | None] | None) -> None:
        """Finish each final a dead thread left in ``finals``, here and in order."""
        if finals is not None:
            for final in _queued(finals):
                self._finish_one(final)

    def _run(self, finals: queue.SimpleQueue[StoppedFinal | None]) -> None:
        while (final := finals.get()) is not None:
            self._finish_one(final)

    def _finish_one(self, final: StoppedFinal) -> None:
        # ``finish`` logs a final that fails; the next one still runs. A
        # ``BaseException`` goes on, and ends the thread that runs it.
        with contextlib.suppress(Exception):
            self._finish(final)


def _queued(finals: queue.SimpleQueue[StoppedFinal | None]) -> Iterator[StoppedFinal]:
    """Take each final still queued ahead of the end, in the order handed."""
    with contextlib.suppress(queue.Empty):
        while (final := finals.get_nowait()) is not None:
            yield final


__all__ = ["FinalArchiveWorker"]
