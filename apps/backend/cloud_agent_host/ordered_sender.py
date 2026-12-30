"""The ordered sender behind a runner's uploads: queue, batching, drain and failures.

Records wait here, encoded, for one thread that delivers them in order, as many to an
upload as fit. What an upload is, and how it is retried, belongs to
:mod:`cloud_agent_host.control_plane_client`.
"""

from __future__ import annotations

import contextlib
import threading
import time
from collections import deque
from typing import TYPE_CHECKING, Any, NamedTuple

from cloud_agent_host.claimed_job import LeaseLost
from cloud_agent_shared.trajectory.uploads import MAX_UPLOAD_BYTES, MAX_UPLOAD_RECORDS

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

#: What finds the sender idle waits a moment for company; what arrives during an upload goes as
#: soon as it returns, so a slower control plane gets fewer, larger uploads.
_LINGER_S = 0.05
#: What the sender holds before a new record waits for room: the backpressure that stops
#: reading a CLI whose turn cannot be recorded.
_QUEUE_MAX_RECORDS = 4 * MAX_UPLOAD_RECORDS
_QUEUE_MAX_BYTES = 4 * 1024 * 1024
#: How long a quiet record waits for one that is sent anyway. Then it goes by itself, so that a turn
#: whose process dies has lost no more of them than that.
_QUIET_S = 5.0


class Batch(NamedTuple):
    """What one upload carries."""

    #: Uploads are counted from 1, and the control plane stores each number once.
    number: int
    #: Encoded, oldest first.
    records: list[bytes]
    #: What the control plane is to act on. Each is a state, so of two the later one counts.
    news: dict[str, Any]


class OrderedSender:
    """Queue encoded records and deliver them, oldest first, from one thread.

    ``deliver`` stores one batch or raises; its second argument says whether the
    sender was closed meanwhile. A batch it gives up on drops what is queued behind it
    and is raised by the next :meth:`put` or :meth:`flush`. What is put after it is still
    sent, so the ending turn's error reaches a control plane that is back, unless the
    lease was lost.

    A record of :meth:`put_quietly` keeps its place in the order and costs nobody a wait: it
    goes with the next one of :meth:`put`, or by itself after a while.
    """

    def __init__(self, deliver: Callable[[Batch, Callable[[], bool]], None]) -> None:
        self._deliver = deliver
        self._state = threading.Condition()
        #: A record, or news without one, which goes no earlier than the records before it.
        self._pending: deque[tuple[bytes, Mapping[str, Any] | None]] = deque()
        self._pending_bytes = 0
        # They are counted as they come. ``_wanted`` is the last that is to go at once, and
        # ``_gone`` the last that was delivered or dropped.
        self._queued = self._wanted = self._gone = 0
        #: When the oldest quiet record that waits goes by itself.
        self._quiet_until = 0.0
        self._thread: threading.Thread | None = None
        # What is dropped before it was sent has a number too, so that the control plane sees that
        # something is missing.
        self._uploads = 0
        # Closing starts a new epoch, at which a thread of an older one stops.
        self._epoch = 0
        self._flushing = 0
        self._failure: Exception | None = None
        self.lease_lost = False

    def put(self, records: Sequence[bytes], news: Mapping[str, Any] | None = None) -> None:
        """Queue encoded records, and ``news`` after them, waiting while the sender holds its fill.

        A lost lease is raised before anything is queued. Whatever else stopped the
        sender is raised after: the records often say the error of the turn that failure ends.
        """
        if not records and not news:
            return
        size = sum(map(len, records))
        with self._state:
            self._raise_lost_lease()
            while self._pending and (
                len(self._pending) >= _QUEUE_MAX_RECORDS
                or self._pending_bytes + size > _QUEUE_MAX_BYTES
            ):
                # Only a sender makes room, and a failed start left none.
                self._wanted = self._queued
                self._state.notify_all()
                self._start_sender()
                self._state.wait()
                self._raise_lost_lease()
            self._append(records)
            if news:
                self._pending.append((b"", news))
                self._queued += 1
            self._wanted = self._queued
            self._state.notify_all()
            self._start_sender()
            self._raise_failure()

    def put_quietly(self, records: Sequence[bytes]) -> None:
        """Queue encoded records that nobody waits for, however full the queue is.

        They are few, and one that says an end would be missed where the one of its start is kept.
        It waits for nothing, and leaves what stopped the sender for :meth:`put` to raise.
        """
        with self._state:
            if self.lease_lost or not records:
                return
            if not self._pending:
                self._quiet_until = time.monotonic() + _QUIET_S
                self._state.notify_all()
            self._append(records)
            # Out of threads: they go once a record of :meth:`put` has started one.
            with contextlib.suppress(RuntimeError):
                self._start_sender()

    def _append(self, records: Sequence[bytes]) -> None:
        self._pending.extend((record, None) for record in records)
        self._pending_bytes += sum(map(len, records))
        self._queued += len(records)

    def flush(self, *, quiet: bool = False) -> None:
        """Wait until everything of :meth:`put` is delivered, or raise what stopped it.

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

    @property
    def uploads(self) -> int:
        """How many uploads it takes to have all that was queued, with those that failed."""
        with self._state:
            return self._uploads + bool(self._pending)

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
        """Start a thread for what is queued, unless one already sends it.

        It is kept only once started: one that cannot be (out of threads) raises and leaves
        the queue for the next call, rather than have a drain wait for it forever.
        """
        if self._thread is not None or not self._pending:
            return
        thread = threading.Thread(
            target=self._run, args=(self._epoch,), daemon=True, name="agent-record-sender"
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
                            or len(self._pending) >= MAX_UPLOAD_RECORDS
                            or self._pending_bytes >= MAX_UPLOAD_BYTES
                        ),
                        timeout=_LINGER_S,
                    )
                if self._epoch != epoch:
                    return
                # Whether an upload that fails stops anything: one of quiet records alone does not,
                # unless the lease is lost.
                heard = self._gone < self._wanted
                batch, taken = self._take_batch()
            failure: Exception | None = None
            try:
                self._deliver(batch, lambda: self._epoch != epoch)
            except Exception as exc:
                failure = exc
            with self._state:
                if self._epoch != epoch:
                    return
                self._gone += taken
                if isinstance(failure, LeaseLost) or (failure is not None and heard):
                    self._failure = failure
                    if isinstance(failure, LeaseLost):
                        self.lease_lost = True
                    self._uploads += bool(self._pending)
                    self._drop_pending()
                idle = self._gone >= self._wanted
                self._quiet_until = time.monotonic() + _QUIET_S
                self._state.notify_all()

    def _wait_for_work(self, epoch: int) -> None:
        """Wait until a record is to go at once, or a quiet one has waited its time."""
        while self._epoch == epoch and self._gone >= self._wanted:
            left = self._quiet_until - time.monotonic() if self._pending else None
            if left is not None and left <= 0:
                return
            self._state.wait(left)

    def _take_batch(self) -> tuple[Batch, int]:
        """What goes in the next upload, and how much of the queue that is."""
        self._uploads += 1
        batch, taken, size = Batch(self._uploads, [], {}), 0, 0
        while self._pending and taken < MAX_UPLOAD_RECORDS:
            record, news = self._pending[0]
            if batch.records and size + len(record) > MAX_UPLOAD_BYTES:
                break
            self._pending.popleft()
            taken += 1
            size += len(record)
            if news is None:
                batch.records.append(record)
            else:
                batch.news.update(news)
        self._pending_bytes -= size
        self._state.notify_all()
        return batch, taken
