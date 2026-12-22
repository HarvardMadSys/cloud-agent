"""Wake this process's streams the moment a change commits, and the other processes' soon after.

Every transaction that notifies holds Postgres's single notify lock from commit
through its WAL flush, so the changes for other processes go in an outbox that
the listening connection (:mod:`cloud_agent.workers.notifications`) sends in one
transaction per window. It ignores what it sent itself.
"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING

from cloud_agent.logging_utils import get_logger
from cloud_agent.ports.change_wakes import (
    JOB_EVENTS_CHANNEL,
    OWNER_CHANGES_CHANNEL,
    WORK_CHANNEL,
    environment_run_payload,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from cloud_agent.ports.change_wakes import OwnerChange
    from cloud_agent.workers.job_event_signal import JobEventSignal
    from cloud_agent.workers.owner_change_signal import OwnerChangeSignal
    from cloud_agent.workers.work_signal import WorkSignal

logger = get_logger(__name__)


class NotifyOutbox:
    """What this process will notify, by channel, sent at most once per window."""

    #: The least time between two sends.
    WINDOW_S = 0.025
    #: The most held while the listening connection is down. Beyond it a change is
    #: dropped, and other processes' streams read on their backstop clocks.
    LIMIT = 10_000

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        """Start empty, with the first send free to go at once."""
        self._clock = clock
        self._pending: dict[tuple[str, str], None] = {}
        self._sent_at: float | None = None
        self._dropped = 0
        self.ready = asyncio.Event()

    def add(self, channel: str, payload: str) -> None:
        """Hold one notification for the next send; one already held is not held twice."""
        key = (channel, payload)
        if key in self._pending:
            return
        if len(self._pending) >= self.LIMIT:
            if not self._dropped:
                logger.warning(
                    "agent_notify_outbox_full",
                    extra={"event": "agent_notify_outbox_full", "limit": self.LIMIT},
                )
            self._dropped += 1
            return
        self._pending[key] = None
        self.ready.set()

    def delay(self) -> float:
        """How long the next send must wait."""
        if self._sent_at is None:
            return 0.0
        return max(0.0, self._sent_at + self.WINDOW_S - self._clock())

    def take(self) -> tuple[list[str], list[str]]:
        """Everything held, as channels and payloads in matching order, for one send."""
        taken, self._pending = self._pending, {}
        self.ready.clear()
        self._sent_at = self._clock()
        self._dropped = 0
        return [channel for channel, _ in taken], [payload for _, payload in taken]

    def restore(self, channels: list[str], payloads: list[str]) -> None:
        """Hold a failed send's notifications again: twice costs a read, lost a long wait."""
        for channel, payload in zip(channels, payloads, strict=True):
            self.add(channel, payload)


class ProcessWakes:
    """The :class:`~cloud_agent.ports.change_wakes.ChangeWakes` of this process."""

    def __init__(self, outbox: NotifyOutbox) -> None:
        """Send what other processes must hear through ``outbox``."""
        self.outbox = outbox
        self._job_events: JobEventSignal | None = None
        self._owner_changes: OwnerChangeSignal | None = None
        self._work: WorkSignal | None = None

    def serve(
        self,
        *,
        job_events: JobEventSignal | None = None,
        owner_changes: OwnerChangeSignal | None = None,
        work: WorkSignal | None = None,
    ) -> None:
        """Wake the waiters of this process's own signals at once, from now on."""
        self._job_events = job_events
        self._owner_changes = owner_changes
        self._work = work

    async def committed(
        self,
        *,
        job_events: Iterable[str] = (),
        owner_changes: Iterable[OwnerChange] = (),
        environment_runs: Iterable[str] = (),
    ) -> None:
        """Wake this process's streams of these changes now, and hold them for the others."""
        for job_id in job_events:
            if self._job_events is not None:
                self._job_events.notified(job_id)
            self.outbox.add(JOB_EVENTS_CHANNEL, job_id)
        for change in owner_changes:
            if self._owner_changes is not None:
                self._owner_changes.changed(change.user_id, change.kind, change.row_id)
            self.outbox.add(OWNER_CHANGES_CHANNEL, change.payload())
        for run_id in environment_runs:
            payload = environment_run_payload(run_id)
            if self._work is not None:
                self._work.notified(payload)
            self.outbox.add(WORK_CHANNEL, payload)
