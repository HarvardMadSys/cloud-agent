"""One member execution window, as the shared-session supervisor holds it.

It opens on the turn's observation fence and ends with the turn. Everything the supervisor keeps for
it lives here, so dropping the window is one assignment and nothing reaches the next one. The
supervisor keeps the lock, the member lookup and the turn boundary.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from cloud_agent_host.observe import guest_observer
from cloud_agent_host.observe.member_resources import (
    CheckpointSchedule,
    MemberWindowHandle,
    MemberWindowSampler,
    WindowAccumulator,
    reduce_window,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.observe.guest_observer import GuestObservation, GuestObserverCursor

    #: Reads the journal from a cursor's offset: the bytes, and the offset they end at.
    JournalRead = Callable[[Any, GuestObserverCursor], tuple[bytes, int]]

#: The supervisor's logger, so these records keep the name operators filter on.
logger = logging.getLogger("cloud_agent_host.shared_session_supervisor")

#: How long a turn's end may wait for a checkpoint's journal read and then go on starting reads of
#: its own. What is unread after it is left out, and the report says so.
JOURNAL_TAIL_BUDGET_S = 5.0


@dataclass(eq=False)
class MemberWindow:
    """One activation's open execution window and the census that runs on it."""

    handle: MemberWindowHandle
    sampler: MemberWindowSampler
    accumulator: WindowAccumulator
    checkpoints: CheckpointSchedule
    #: How far the window's journal has been read.
    journal_offset: int
    #: The number of the last census the sampler took.
    census_seq: int = 0
    #: Whether that census was taken; ``None`` before the first. Only the sampler's thread uses it.
    census_taken: bool | None = None
    #: The number of the census that ends the window, once the turn's work has ended.
    closing_census: int | None = None
    #: The last ``report_seq`` handed out, apart from ``census_seq``: censuses tick while a closing
    #: one is in flight, and the store rejects a final report whose sequence is below a
    #: checkpoint's.
    report_seq: int = 0
    #: When this window's next census is due, on the supervisor's clock.
    next_census_mono: float = 0.0
    #: The newest checkpoint the turn has not forwarded yet. It must never reach the next turn's
    #: attempt, which would claim that attempt's record for this window.
    pending_checkpoint: dict[str, Any] | None = None
    #: Whether a checkpoint is being built, on any thread. One at a time: two would both read from
    #: ``journal_offset``, and the slower could replace the newer ``pending_checkpoint``.
    checkpoint_running: bool = False
    #: Held from reading ``journal_offset`` to moving it: a checkpoint's read may still be running
    #: when the turn's end reads the rest.
    journal_lock: threading.Lock = field(default_factory=threading.Lock)

    @classmethod
    def opened(
        cls,
        handle: MemberWindowHandle,
        sampler: MemberWindowSampler,
        *,
        checkpoint_interval_s: float,
    ) -> MemberWindow:
        """The census state of a window admitted with its turn."""
        cursor = handle.cursor
        return cls(
            handle=handle,
            sampler=sampler,
            accumulator=WindowAccumulator(
                uid=handle.uid,
                measurement_id=handle.measurement_id,
                opened_guest_mono_ns=cursor.guest_mono_ns,
                boot_id=cursor.guest_boot_id,
            ),
            checkpoints=CheckpointSchedule(interval_s=checkpoint_interval_s),
            # The window's own fence: the observer may have rotated the journal before it.
            journal_offset=cursor.offset,
        )

    def duration_ms(self) -> int:
        """How long the window has been open, on the host's clock."""
        return max(0, int((time.monotonic() - self.handle.opened_host_mono) * 1000))

    def census_due(self, now: float) -> int | None:
        """The number of the census due at ``now``, or None when none is.

        A window whose opening census never landed has no baseline and is never censused again.
        """
        if not self.handle.baseline_taken or now < self.next_census_mono:
            return None
        self.next_census_mono = now + self.sampler.interval_s
        self.census_seq += 1
        return self.census_seq

    def number_closing_census(self) -> int:
        """The number of the census to take now that the turn's work has ended."""
        self.closing_census = self.census_seq + 1
        return self.closing_census

    def consume_journal(
        self,
        read: JournalRead,
        spec: Any,
        cursor: GuestObserverCursor,
    ) -> int:
        """Fold this window's unread journal into its accumulator; return how many cycles it held.

        A read that raises leaves the offset, so the next call reads the same bytes. A slice that
        was read but cannot be folded is skipped, logged and counted as a gap.
        """
        with self.journal_lock:
            payload, end = read(spec, replace(cursor, offset=self.journal_offset))
            return self._fold(payload, end)

    def _fold(self, payload: bytes, end: int) -> int:
        """Fold the unread slice that ends at offset ``end``; the caller holds ``journal_lock``."""
        # A read can catch the observer mid-write. The offset stops at the last complete line, so
        # the partial tail is read again once the writer has finished it.
        complete = payload.rfind(b"\n") + 1
        self.journal_offset = end - (len(payload) - complete)
        try:
            return self.accumulator.consume(payload[:complete], closing_census=self.closing_census)
        except Exception:
            logger.warning(
                "member window journal slice skipped for %s",
                self.handle.measurement_id,
                extra={
                    "event": "shared_member_window_slice_skipped",
                    "measurement_id": self.handle.measurement_id,
                },
                exc_info=True,
            )
            return 0

    def read_tail(self, read: JournalRead, spec: Any, observation: GuestObservation) -> None:
        """Fold what no checkpoint read, if ``observation`` does not hold the turn's whole slice.

        Called between the drain's flush and the cursor's release, which lets the journal rotate.
        Whatever cannot be read in time stays out, and :meth:`freeze` reports a prefix. Never
        raises.
        """
        if observation.slice_whole or not self.handle.baseline_taken:
            return
        deadline = time.monotonic() + JOURNAL_TAIL_BUDGET_S
        try:
            if not self.journal_lock.acquire(timeout=JOURNAL_TAIL_BUDGET_S):
                raise TimeoutError("a checkpoint is still reading the journal")
            try:
                self._fold_tail(read, spec, observation.journal_payload, deadline)
            finally:
                self.journal_lock.release()
        except Exception:
            logger.warning(
                "member window journal tail not read for %s",
                self.handle.measurement_id,
                extra={
                    "event": "shared_member_window_tail_unread",
                    "measurement_id": self.handle.measurement_id,
                },
                exc_info=True,
            )

    def _fold_tail(self, read: JournalRead, spec: Any, drained: bytes, deadline: float) -> None:
        """Fold the drained slice's unread part, then the journal after it up to its end."""
        cursor = self.handle.cursor
        consumed = self.journal_offset - cursor.offset
        if consumed < len(drained):
            self._fold(drained[consumed:], cursor.offset + len(drained))
        while time.monotonic() < deadline:
            before = self.journal_offset
            payload, end = read(spec, replace(cursor, offset=before))
            self._fold(payload, end)
            # Without its closing census a window is read until nothing is left. With it, one short
            # read is enough: siblings may go on writing.
            closed = self.accumulator.closed_guest_mono_ns is not None
            if self.journal_offset == before or (
                closed and len(payload) < guest_observer.MAX_OBSERVATION_BYTES
            ):
                return
        raise TimeoutError("the journal's end was not reached in time")

    def checkpoint_seq(self) -> int | None:
        """The report sequence of a checkpoint due now, or None when none is."""
        if not self.handle.baseline_taken or not self.checkpoints.due():
            return None
        self.checkpoints.mark_sent()
        self.report_seq += 1
        return self.report_seq

    def collecting_snapshot(self, report_seq: int, *, duration_ms: int) -> dict[str, Any]:
        """The counters this window has been credited with so far."""
        snapshot = self.accumulator.snapshot(
            duration_ms=duration_ms,
            report_seq=report_seq,
            open_scan_ms=self.handle.open_scan_ms,
        )
        snapshot["cpu"]["capacity_cores"] = self.handle.cpu_capacity_cores
        return snapshot

    def _ended_after_ms(self, observation: GuestObservation) -> int:
        """How long the turn's window was: up to its closing census, on the guest's clock.

        The host's clock has already run past that census, so it only measures a window without one.
        """
        closed_ns = self.accumulator.closed_guest_mono_ns
        if observation.slice_whole:
            closed_ns = next(
                (
                    sample.guest_mono_ns
                    for sample in reversed(observation.window_samples)
                    if sample.sample_seq == self.closing_census
                ),
                None,
            )
        if closed_ns is None:
            return self.duration_ms()
        return max(0, (closed_ns - self.handle.cursor.guest_mono_ns) // 1_000_000)

    def freeze(self, observation: GuestObservation, sequence: int) -> dict[str, Any] | None:
        """Close the window and reduce it into the reported snapshot, or None if it was not measured.

        A whole slice is reduced alone. Any other covers less than the last checkpoint may have, so
        the report is what the checkpoints and :meth:`read_tail` folded.

        Never raises: observation must not fail the user's work.
        """
        if not self.handle.baseline_taken:
            # Without a baseline, reducing would report the member's whole session as this turn's
            # work.
            self.close()
            return None
        close_started = time.monotonic()
        self.close()
        close_scan_ms = max(0, int((time.monotonic() - close_started) * 1000))
        cursor = self.handle.cursor
        try:
            duration_ms = self._ended_after_ms(observation)
            if observation.slice_whole:
                snapshot = reduce_window(
                    uid=self.handle.uid,
                    measurement_id=self.handle.measurement_id,
                    boot_id=cursor.guest_boot_id,
                    samples=observation.window_samples,
                    journal_payload=observation.journal_payload,
                    opened_guest_mono_ns=cursor.guest_mono_ns,
                    lost_events=observation.lost_events,
                    duration_ms=duration_ms,
                    report_seq=sequence,
                    open_scan_ms=self.handle.open_scan_ms,
                    close_scan_ms=close_scan_ms,
                )
            else:
                snapshot = self.accumulator.final(
                    # Only a slice that was read comes with a count of what was lost.
                    lost_events=observation.lost_events if observation.journal_payload else None,
                    duration_ms=duration_ms,
                    report_seq=sequence,
                    open_scan_ms=self.handle.open_scan_ms,
                    close_scan_ms=close_scan_ms,
                )
            snapshot["cpu"]["capacity_cores"] = self.handle.cpu_capacity_cores
            return snapshot
        except Exception:
            logger.warning(
                "member window reduction failed for %s",
                self.handle.measurement_id,
                extra={
                    "event": "shared_member_window_reduce_failed",
                    "measurement_id": self.handle.measurement_id,
                },
                exc_info=True,
            )
            return None

    def close(self) -> None:
        """Stop the observer tracking this window."""
        self.sampler.close(self.handle)
