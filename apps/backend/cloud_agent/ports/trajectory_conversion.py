"""Port: trajectories for the ended attempts that have none.

It goes when hosts write records themselves and every older attempt is converted.
"""

from __future__ import annotations

from typing import NamedTuple, Protocol


class ConversionPass(NamedTuple):
    """What one window of attempts still needed, and where the next older one starts."""

    #: Events read to convert the attempts that lacked something, and how many those are.
    events: int
    attempts: int
    #: Whether every ended attempt of the window is now converted.
    settled: bool
    #: The window's oldest attempt, to pass as ``before`` next; None when nothing is older.
    oldest: int | None


class TrajectoryConversion(Protocol):
    """Makes the logs of records that ended attempts lack, from what was stored of them."""

    async def convert(self, *, before: int | None, window: int, max_events: int) -> ConversionPass:
        """Convert what lacks a whole log among one window of attempts, newest first.

        The window is the ``window`` newest attempts with an id under ``before``, or of all. A
        running attempt is left alone. No further attempt is started once ``max_events`` events
        were read; one that was started is finished.
        """
        ...
