"""The archive worker: the idle sweep's final archives, uploaded off the sweep's thread.

The idle sweep stops each expired group and hands its final archive here with
the stop's hold and lifecycle check still held, so the group stays stopping
until its final is uploaded. Every final takes the host's one capture slot, so
one thread runs them, in the order handed.

An ``Exception`` ends one final; a ``BaseException`` (a library's
``SystemExit``) ends the thread or the drain that raised it. The finals it did
not reach stay queued, each holding its group: the next hand-off's thread runs
them first, and quiescing finishes them itself, before the archive services
close. The thread is a daemon: a process that exits without quiescing leaves
its finals to the next process's startup reconciliation, from their markers.
"""

from __future__ import annotations

import contextlib
import queue
import threading
from typing import TYPE_CHECKING

from cloud_agent_host.archive.archive_failure_diagnostics import _safe_error_type

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

    from cloud_agent_host.supervisor.group_lifecycle_controller import StoppedFinal


class FinalArchiveWorkerUnavailable(RuntimeError):
    """The worker's thread could not start, so it did not take the final: the caller finishes it.

    ``error_type`` is the start error's bounded type name, safe to log.
    """

    def __init__(self, error_type: str) -> None:
        super().__init__(f"final archive worker thread could not start ({error_type})")
        self.error_type = error_type


class FinalArchiveWorker:
    """Finish each handed final on a daemon thread of its own, one at a time."""

    def __init__(self, finish: Callable[[StoppedFinal], object]) -> None:
        self._finish = finish
        self._lock = threading.Lock()
        #: Created with the first final; ``None`` in the queue ends the thread.
        #: A dead thread's queue, or one a caller's drain gave back, stays here
        #: for the next thread.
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
            finals.put(None)
            thread.join()
        # A dead thread, or a queue kept with no thread, left its finals here.
        self._finish_left(finals)

    def hand_off(self, final: StoppedFinal) -> None:
        """Queue ``final``; a closed worker has it finished on the caller's thread instead.

        When no thread can start, the finals left queued are finished here and
        :class:`FinalArchiveWorkerUnavailable` leaves ``final`` to the caller.
        With any other error the worker has taken it.
        """
        start_error: Exception | None = None
        left: queue.SimpleQueue[StoppedFinal | None] | None = None
        with self._lock:
            if not self._closed:
                try:
                    finals = self._running_queue_locked()
                except Exception as exc:
                    start_error = exc
                    left, self._thread, self._queue = self._queue, None, None
                else:
                    finals.put(final)
                    return
        if start_error is None:
            self._finish(final)
            return
        # Outside the handler: an upload that failed in it would carry the
        # start error as its context, and its failure log would name that.
        try:
            self._finish_left(left)
        except BaseException:
            self._give_back([final])
            raise
        raise FinalArchiveWorkerUnavailable(_safe_error_type(start_error)) from start_error

    def _running_queue_locked(self) -> queue.SimpleQueue[StoppedFinal | None]:
        """The queue of a running thread, started here if none runs; the caller holds the lock.

        The queue is kept only once its thread runs: with nothing to run it, it
        would hold every later final's group, and quiesce would fail its join.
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
        """Finish each final left in ``finals`` in order; those not reached go back to the worker."""
        if finals is None:
            return
        try:
            for final in _queued(finals):
                self._finish_one(final)
        finally:
            self._give_back(_queued(finals))

    def _give_back(self, finals: Iterable[StoppedFinal]) -> None:
        """Queue finals a drain did not reach behind any already queued, never replacing a queue."""
        rest = list(finals)
        if not rest:
            return
        with self._lock:
            if self._queue is None:
                self._queue = queue.SimpleQueue()
            for final in rest:
                self._queue.put(final)

    def _run(self, finals: queue.SimpleQueue[StoppedFinal | None]) -> None:
        while (final := finals.get()) is not None:
            self._finish_one(final)

    def _finish_one(self, final: StoppedFinal) -> None:
        with contextlib.suppress(Exception):
            self._finish(final)


def _queued(finals: queue.SimpleQueue[StoppedFinal | None]) -> Iterator[StoppedFinal]:
    """Take each final still queued ahead of the end, in the order handed."""
    with contextlib.suppress(queue.Empty):
        while (final := finals.get_nowait()) is not None:
            yield final
