"""The ordered sender behind a runner's event uploads: queue, batching, drain and failures.

Events wait here, encoded, for one thread that delivers them in order, as many to an
upload as fit. What an upload is, and how it is retried, belongs to
:mod:`cloud_agent_host.control_plane_client`.
"""

from __future__ import annotations

import contextlib
import threading
import time
from collections import deque
from typing import TYPE_CHECKING

from cloud_agent_host.claimed_job import LeaseLost
from cloud_agent_shared.event_payloads import MAX_EVENT_BATCH_EVENTS

if TYPE_CHECKING:
    from collections.abc import Callable

#: At most this much JSON in one upload (a larger event goes alone). An event that finds
#: the sender idle waits a moment for company; those that arrive during an upload go as
#: soon as it returns, so a slower control plane gets fewer, larger uploads.
_EVENT_BATCH_MAX_BYTES = 256 * 1024
_EVENT_BATCH_LINGER_S = 0.05
#: What the sender holds before a new event waits for room: the backpressure that stops
#: reading a CLI whose events cannot be recorded.
_EVENT_QUEUE_MAX_EVENTS = 1000
_EVENT_QUEUE_MAX_BYTES = 4 * 1024 * 1024
#: How long a quiet event waits for one that is sent anyway. Then it goes by itself, so that a turn
#: whose process dies has lost no more of them than that.
_EVENT_QUIET_S = 5.0


class OrderedSender:
    """Queue encoded events and deliver them, oldest first, from one thread.

    ``deliver`` stores one batch in order or raises; its second argument says whether the
    sender was closed meanwhile. A batch it gives up on drops the events queued behind it
    and is raised by the next :meth:`put` or :meth:`flush`. Events put after it are still
    sent, so the ending turn's error reaches a control plane that is back, unless the
    lease was lost.

    An event of :meth:`put_quietly` keeps its place in the order and costs nobody a wait: it
    goes with the next event of :meth:`put`, or by itself after a while.
    """

    def __init__(self, deliver: Callable[[list[bytes], Callable[[], bool]], None]) -> None:
        self._deliver = deliver
        self._state = threading.Condition()
        self._pending: deque[bytes] = deque()
        self._pending_bytes = 0
        # Events are counted as they come. ``_wanted`` is the last that is to go at once, and
        # ``_gone`` the last that was delivered or dropped.
        self._queued = self._wanted = self._gone = 0
        #: When the oldest event that waits goes by itself.
        self._quiet_until = 0.0
        self._thread: threading.Thread | None = None
        # Closing starts a new epoch, at which a thread of an older one stops.
        self._epoch = 0
        self._flushing = 0
        self._failure: Exception | None = None
        self.lease_lost = False

    def put(self, body: bytes) -> None:
        """Queue one encoded event, waiting while the sender holds its fill.

        A lost lease is raised before the event is queued. Anything else that stopped the
        sender is raised after: the event is often the error of the turn that failure ends.
        """
        with self._state:
            self._raise_lost_lease()
            while self._pending and (
                len(self._pending) >= _EVENT_QUEUE_MAX_EVENTS
                or self._pending_bytes + len(body) > _EVENT_QUEUE_MAX_BYTES
            ):
                # Only a sender makes room, and a failed start left none.
                self._wanted = self._queued
                self._state.notify_all()
                self._start_sender()
                self._state.wait()
                self._raise_lost_lease()
            self._append(body)
            self._wanted = self._queued
            self._state.notify_all()
            self._start_sender()
            self._raise_failure()

    def put_quietly(self, body: bytes) -> bool:
        """Queue one encoded event that nobody waits for; whether there was room.

        It waits for nothing, and leaves what stopped the sender for :meth:`put` to raise.
        """
        with self._state:
            full = (
                len(self._pending) >= _EVENT_QUEUE_MAX_EVENTS
                or self._pending_bytes + len(body) > _EVENT_QUEUE_MAX_BYTES
            )
            if self.lease_lost or full:
                return False
            if not self._pending:
                self._quiet_until = time.monotonic() + _EVENT_QUIET_S
                self._state.notify_all()
            self._append(body)
            # Out of threads: it goes once an event of :meth:`put` has started one.
            with contextlib.suppress(RuntimeError):
                self._start_sender()
            return True

    def _append(self, body: bytes) -> None:
        self._pending.append(body)
        self._pending_bytes += len(body)
        self._queued += 1

    def flush(self, *, quiet: bool = False) -> None:
        """Wait until every event of :meth:`put` is delivered, or raise what stopped one.

        With ``quiet``, those of :meth:`put_quietly` too.
        """
        with self._state:
            if quiet:
                self._wanted = self._queued
            self._start_sender()
            epoch = self._epoch
            self._flushing += 1
            self._state.notify_all()
            try:
                self._state.wait_for(
                    lambda: (
                        self._gone >= self._wanted
                        or self._failure is not None
                        or self._epoch != epoch
                    )
                )
            finally:
                self._flushing -= 1
            self._raise_failure()

    def close(self) -> None:
        """Stop the sending thread at its next look, and drop what is still queued."""
        with self._state:
            self._epoch += 1
            self._thread = None
            self._drop_pending()
            self._state.notify_all()

    def _drop_pending(self) -> None:
        self._pending.clear()
        self._pending_bytes = 0
        self._gone = self._queued

    def _start_sender(self) -> None:
        """Start a thread for the queued events, unless one already sends them.

        It is kept only once started: one that cannot be (out of threads) raises and leaves
        the events for the next call, rather than have a drain wait for it forever.
        """
        if self._thread is not None or not self._pending:
            return
        thread = threading.Thread(
            target=self._run, args=(self._epoch,), daemon=True, name="agent-event-sender"
        )
        thread.start()
        self._thread = thread

    def _raise_lost_lease(self) -> None:
        """Raise a lost lease, every time it is asked."""
        failure = self._failure
        if isinstance(failure, LeaseLost):
            raise LeaseLost(str(failure)) from failure

    def _raise_failure(self) -> None:
        """Raise what stopped the sender: once, since the ending turn still reports through it."""
        self._raise_lost_lease()
        failure = self._failure
        if failure is not None:
            self._failure = None
            raise failure

    def _run(self, epoch: int) -> None:
        idle = True
        while True:
            with self._state:
                self._wait_for_work(epoch)
                if idle:
                    self._state.wait_for(
                        lambda: (
                            self._epoch != epoch
                            or self._flushing > 0
                            or len(self._pending) >= MAX_EVENT_BATCH_EVENTS
                            or self._pending_bytes >= _EVENT_BATCH_MAX_BYTES
                        ),
                        timeout=_EVENT_BATCH_LINGER_S,
                    )
                if self._epoch != epoch:
                    return
                # Whether an upload that fails stops anything: one of quiet events alone does not,
                # unless the lease is lost.
                heard = self._gone < self._wanted
                batch = self._take_batch()
            failure: Exception | None = None
            try:
                self._deliver(batch, lambda: self._epoch != epoch)
            except Exception as exc:
                failure = exc
            with self._state:
                if self._epoch != epoch:
                    return
                self._gone += len(batch)
                if isinstance(failure, LeaseLost) or (failure is not None and heard):
                    self._failure = failure
                    if isinstance(failure, LeaseLost):
                        self.lease_lost = True
                    self._drop_pending()
                idle = self._gone >= self._wanted
                self._quiet_until = time.monotonic() + _EVENT_QUIET_S
                self._state.notify_all()

    def _wait_for_work(self, epoch: int) -> None:
        """Wait until an event is to go at once, or a quiet one has waited its time."""
        while self._epoch == epoch and self._gone >= self._wanted:
            left = self._quiet_until - time.monotonic() if self._pending else None
            if left is not None and left <= 0:
                return
            self._state.wait(left)

    def _take_batch(self) -> list[bytes]:
        batch = [self._pending.popleft()]
        size = len(batch[0])
        while (
            self._pending
            and len(batch) < MAX_EVENT_BATCH_EVENTS
            and size + len(self._pending[0]) <= _EVENT_BATCH_MAX_BYTES
        ):
            size += len(self._pending[0])
            batch.append(self._pending.popleft())
        self._pending_bytes -= size
        self._state.notify_all()
        return batch
