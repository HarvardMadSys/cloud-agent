"""Port: trajectories for the ended attempts that have none.

It goes when hosts write records themselves and every older attempt is converted.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from cloud_agent.ports.attempt_summaries import SummaryPass


class TrajectoryConversion(Protocol):
    """Makes the logs of records that ended attempts lack, from what was stored of them."""

    async def convert(self, *, before: int | None, window: int, max_events: int) -> SummaryPass:
        """Convert one window of attempts, as ``AttemptSummaries.settle`` summarizes one."""
        ...
