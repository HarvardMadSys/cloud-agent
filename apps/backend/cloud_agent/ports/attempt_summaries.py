"""Port: the summaries the Usage page and the Context view read, built ahead of a read."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class SummaryPass:
    """What one window of attempts still needed, and where the next older one starts."""

    #: Events read to build the missing summaries.
    events: int
    #: Attempts summarized.
    attempts: int
    #: Whether every ended attempt of the window is now summarized.
    settled: bool
    #: The window's oldest attempt, to pass as ``before`` next; None when nothing is older.
    oldest: int | None


class AttemptSummaries(Protocol):
    """Keep ended attempts' usage rollups and context profiles current."""

    async def settle(self, *, before: int | None, window: int, max_events: int) -> SummaryPass:
        """Build what is missing or out of date among one window of attempts, newest first.

        The window is the ``window`` newest attempts with an id under ``before``, or of all.
        A running attempt is left to the reads that show it. No further attempt is started
        once ``max_events`` events were read; one that was started is finished.
        """
        ...
