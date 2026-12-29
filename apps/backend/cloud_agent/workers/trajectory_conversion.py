"""Convert ended attempts to records, so that everything recorded of them can be read.

It goes when hosts write records themselves and every older attempt is converted.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.workers.periodic import Pass, run_every

if TYPE_CHECKING:
    from cloud_agent.ports.trajectory_conversion import TrajectoryConversion

INTERVAL_S = 15.0
#: Attempts one look covers.
WINDOW = 1_000
#: Events one pass may read, about a second and a half of work: a backlog is spread over passes.
MAX_EVENTS_PER_PASS = 10_000
PASS_DEADLINE_S = 60.0


class TrajectoryConverter:
    """Converts the newest attempts on every pass, and one window of the older ones in turn.

    The older ones are gone through again and again: a turn that ran for days ends among them. A
    window with nothing to convert is one short query.
    """

    def __init__(self, conversion: TrajectoryConversion) -> None:
        """Start with the newest attempts."""
        self._conversion = conversion
        #: Where the next older window starts; None to begin below the newest one.
        self._reached: int | None = None

    async def run_once(self) -> None:
        """One pass: the newest window, then one older window with what is left of the budget."""
        convert = self._conversion.convert
        newest = await convert(before=None, window=WINDOW, max_events=MAX_EVENTS_PER_PASS)
        left = MAX_EVENTS_PER_PASS - newest.events
        if not newest.settled or left <= 0:
            return
        if self._reached is None:
            self._reached = newest.oldest
            return
        older = await convert(before=self._reached, window=WINDOW, max_events=left)
        if older.settled:
            self._reached = older.oldest


async def convert_trajectories(
    conversion: TrajectoryConversion, *, interval_seconds: float = INTERVAL_S
) -> None:
    """Run a pass every ``interval_seconds``, forever."""
    await run_every(
        interval_seconds,
        Pass(
            TrajectoryConverter(conversion).run_once,
            deadline_seconds=PASS_DEADLINE_S,
            description="Trajectory conversion pass",
            event="agent_trajectory_conversion",
        ),
    )
