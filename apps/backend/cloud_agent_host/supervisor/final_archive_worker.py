"""The archive worker: final archives uploaded off the thread that stopped their group.

The idle sweep, and a stop the control plane asked for, hand each final archive here with
the stop's hold and lifecycle check still held, so the group stays stopping
until its final is uploaded. Every final takes the host's one capture slot, so
one thread runs them, in the order handed. A chat whose final waits cannot
start, so a stop the control plane asked for first waits for its turn
(:meth:`FinalArchiveWorker.turn`): until then its container stays up.

An ``Exception`` ends one final; a ``BaseException`` (a library's
``SystemExit``) ends the thread or the drain that raised it. The finals it did
not reach stay queued, each holding its group: the next hand-off's thread runs
them first, and quiescing finishes them itself, before the archive services
close. The thread is a daemon: a process that exits without quiescing leaves
its finals to the next process's startup reconciliation, from their markers.
"""

from __future__ import annotations

import contextlib
import math
import queue
import threading
import time
from typing import TYPE_CHECKING

from cloud_agent_host.archive.archive_failure_diagnostics import _safe_error_type
from cloud_agent_host.session_lifecycle import SessionInTransition

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

    from cloud_agent_host.supervisor.group_lifecycle_controller import StoppedFinal

#: How long a stop waits for its turn. The control plane asks again for one that is refused.
_TURN_WAIT_S = 60.0
#: How long a stop may keep others waiting before it has handed over its final. One that takes
#: longer waits for Docker, and holds nobody up.
_TURN_HOLD_S = 10.0


class FinalArchiveWorkerUnavailable(RuntimeError):
    """The worker's thread could not start, so it did not take the final: the caller finishes it.

    ``error_type`` is the start error's bounded type name, safe to log.
    """

    def __init__(self, error_type: str) -> None:
        super().__init__(f"final archive worker thread could not start ({error_type})")
        self.error_type = error_type


class FinalArchiveWorker:
    """Finish each handed final on a daemon thread of its own, one at a time."""

    def __init__(
        self,
        finish: Callable[[StoppedFinal], object],
        *,
        on_work: Callable[[], None] = lambda: None,
    ) -> None:
        """``on_work`` is called when a stop comes for its turn, and with each final."""
        self._finish = finish
        self._on_work = on_work
        self._lock = threading.Lock()
        self._changed = threading.Condition(self._lock)
        #: Finals taken and not finished, and until when each stop in its turn holds others back.
        self._unfinished = 0
        self._turns: dict[object, float] = {}
        self._waiting_turns = 0
        #: Created with the first final; ``None`` in the queue ends the thread.
        #: A dead thread's queue, or one a caller's drain gave back, stays here
        #: for the next thread.
        self._thread: threading.Thread | None = None
        self._queue: queue.SimpleQueue[StoppedFinal | None] | None = None
        self._closed = False
        self._refusing_turns = False

    def start(self) -> None:
        """Take finals again when the supervisor restarts."""
        with self._lock:
            self._closed = self._refusing_turns = False

    def refuse_turns(self) -> None:
        """Refuse every stop that waits for its turn, and any later one; finals are still taken."""
        with self._changed:
            self._refusing_turns = True
            self._changed.notify_all()

    def quiesce(self) -> None:
        """Take no more finals, and finish every one already handed before returning."""
        with self._lock:
            self._closed = self._refusing_turns = True
            self._changed.notify_all()
            thread, finals = self._thread, self._queue
            self._thread = self._queue = None
        if thread is not None and finals is not None:
            finals.put(None)
            thread.join()
        # A dead thread, or a queue kept with no thread, left its finals here.
        self._finish_left(finals)

    @contextlib.contextmanager
    def turn(self) -> Iterator[None]:
        """Hold the one turn to stop a group whose final can then be uploaded at once.

        Raises :class:`SessionInTransition` when the turn does not come in time, or the manager
        shuts down (:meth:`refuse_turns`), which stops the groups itself.
        """
        until = time.monotonic() + _TURN_WAIT_S
        held = object()
        with self._changed:
            self._waiting_turns += 1
        try:
            self._on_work()
            self._take_turn(held, until)
        finally:
            with self._changed:
                self._waiting_turns -= 1
        try:
            yield
        finally:
            with self._changed:
                self._turns.pop(held, None)
                self._changed.notify_all()

    def _take_turn(self, held: object, until: float) -> None:
        with self._changed:
            while True:
                now = time.monotonic()
                free_at = self._free_at_locked(now)
                if self._refusing_turns or (free_at is not None and now >= until):
                    raise SessionInTransition("another shared sandbox is being archived")
                if free_at is None:
                    break
                self._changed.wait(min(free_at, until) - now)
            self._turns[held] = now + _TURN_HOLD_S

    def busy(self) -> bool:
        """Whether a final is to be uploaded, or a stop that hands one over has or wants its turn."""
        with self._lock:
            return self._waiting_turns > 0 or self._free_at_locked(time.monotonic()) is not None

    def _free_at_locked(self, now: float) -> float | None:
        """When a turn may be free if nothing changes before, or ``None`` when it is free now."""
        # The finals a dead thread left run with the next hand-off, so they hold up no stop.
        if self._unfinished and self._thread is not None and self._thread.is_alive():
            return math.inf
        return min((held for held in self._turns.values() if held > now), default=None)

    def hand_off(self, final: StoppedFinal) -> None:
        """Queue ``final``; a closed worker has it finished on the caller's thread instead.

        When no thread can start, the finals left queued are finished here and
        :class:`FinalArchiveWorkerUnavailable` leaves ``final`` to the caller.
        With any other error the worker has taken it.
        """
        self._on_work()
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
                    self._unfinished += 1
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
            with self._lock:
                self._unfinished += 1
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
        try:
            with contextlib.suppress(Exception):
                self._finish(final)
        finally:
            with self._changed:
                self._unfinished -= 1
                self._changed.notify_all()


def _queued(finals: queue.SimpleQueue[StoppedFinal | None]) -> Iterator[StoppedFinal]:
    """Take each final still queued ahead of the end, in the order handed."""
    with contextlib.suppress(queue.Empty):
        while (final := finals.get_nowait()) is not None:
            yield final
