"""The ordered sender behind a runner's event uploads: queue, batching, drain and failures.

Events wait here, encoded, for one thread that delivers them in order, as many to an
upload as fit. What an upload is, and how it is retried, belongs to
:mod:`cloud_agent_host.control_plane_client`.
"""

from __future__ import annotations

import threading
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


class OrderedSender:
    """Queue encoded events and deliver them, oldest first, from one thread.

    ``deliver`` stores one batch in order or raises; its second argument says whether the
    sender was closed meanwhile. A batch it gives up on drops the events queued behind it
    and is raised by the next :meth:`put` or :meth:`flush`. Events put after it are still
    sent, so the ending turn's error reaches a control plane that is back, unless the
    lease was lost.
    """

    def __init__(self, deliver: Callable[[list[bytes], Callable[[], bool]], None]) -> None:
        self._deliver = deliver
        self._state = threading.Condition()
        self._pending: deque[bytes] = deque()
        self._pending_bytes = 0
        self._in_flight = 0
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
                self._start_sender()
                self._state.wait()
                self._raise_lost_lease()
            self._pending.append(body)
            self._pending_bytes += len(body)
            self._state.notify_all()
            self._start_sender()
            self._raise_failure()

    def flush(self) -> None:
        """Wait until every queued event is delivered, or raise what stopped one."""
        with self._state:
            self._start_sender()
            epoch = self._epoch
            self._flushing += 1
            self._state.notify_all()
            try:
                self._state.wait_for(
                    lambda: (
                        (not self._pending and not self._in_flight)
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
            self._pending.clear()
            self._pending_bytes = 0
            self._in_flight = 0
            self._state.notify_all()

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
                self._state.wait_for(lambda: self._pending or self._epoch != epoch)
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
                batch = self._take_batch()
            failure: Exception | None = None
            try:
                self._deliver(batch, lambda: self._epoch != epoch)
            except Exception as exc:
                failure = exc
            with self._state:
                if self._epoch != epoch:
                    return
                self._in_flight = 0
                if failure is not None:
                    self._failure = failure
                    if isinstance(failure, LeaseLost):
                        self.lease_lost = True
                    self._pending.clear()
                    self._pending_bytes = 0
                idle = not self._pending
                self._state.notify_all()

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
        self._in_flight = len(batch)
        self._state.notify_all()
        return batch
