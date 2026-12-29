"""One turn's timeline: when each thing it did happened, in UTC.

Everything a turn records says when it began (``started_at``, or ``occurred_at`` for an event,
which has no length) and, where it has a length, how long it took (``duration_ms``). An end is
their sum and is never recorded beside them, so the two cannot disagree.

Readings are taken on the sandbox manager's monotonic clock, which no clock adjustment moves, and
become UTC through one pair of readings taken as the turn's stream opens. So the times of one turn
keep their order and distances even when the host's clock is set during it. Times of two hosts, or
of a host and the control plane, agree only as far as those machines' clocks do.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

#: The longest before its stream opened that a turn's first process can have begun.
MAX_LEAD_S = 3600.0
#: How far past now a true reading can lie: the error of the bridge to the sandbox's clock.
MAX_AHEAD_S = 1.0


@dataclass(frozen=True)
class TurnClock:
    """Places monotonic readings on the UTC timeline of one turn."""

    #: The same moment on both clocks.
    anchor_utc: datetime
    anchor_mono: float

    @classmethod
    def start(cls) -> TurnClock:
        """A clock anchored now."""
        return cls(anchor_utc=datetime.now(UTC), anchor_mono=time.monotonic())

    def utc(self, mono: float) -> str | None:
        """The monotonic reading ``mono`` as ISO 8601 UTC text, to the microsecond.

        None for one that cannot be of this turn, long before it or still to come: a reading worked
        out from a sandbox's clock can be anything, and a wrong time is worse than none.
        """
        if not self.anchor_mono - MAX_LEAD_S <= mono <= time.monotonic() + MAX_AHEAD_S:
            return None
        moment = self.anchor_utc + timedelta(seconds=mono - self.anchor_mono)
        return moment.isoformat(timespec="microseconds")
