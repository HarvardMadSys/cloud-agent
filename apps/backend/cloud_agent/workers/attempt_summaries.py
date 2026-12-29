"""Summarize attempts soon after they end, so that no page has to when it is opened.

The Usage page sums a rollup and a context profile of every turn in its range. Built only by the
read that needs them, opening the page after a day of long turns took seconds, and so did the
first visit after a release that changed how they are reduced.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.workers.periodic import Pass, run_every

if TYPE_CHECKING:
    from cloud_agent.ports.attempt_summaries import AttemptSummaries

INTERVAL_S = 15.0
#: Attempts one look covers.
WINDOW = 1_000
#: Events one pass may read, about a second and a half of work: a backlog is spread over passes.
MAX_EVENTS_PER_PASS = 10_000
PASS_DEADLINE_S = 60.0


class SummaryKeeper:
    """Settles the newest attempts on every pass, and one window of the older ones in turn.

    The older ones are gone through again and again: a release changes the version of all their
    summaries, and a turn that ran for days ends among them. A window with nothing to build is
    one short query.
    """

    def __init__(self, summaries: AttemptSummaries) -> None:
        """Start with the newest attempts."""
        self._summaries = summaries
        #: Where the next older window starts; None to begin below the newest one.
        self._reached: int | None = None

    async def run_once(self) -> None:
        """One pass: the newest window, then one older window with what is left of the budget."""
        newest = await self._summaries.settle(
            before=None, window=WINDOW, max_events=MAX_EVENTS_PER_PASS
        )
        left = MAX_EVENTS_PER_PASS - newest.events
        if not newest.settled or left <= 0:
            return
        if self._reached is None:
            self._reached = newest.oldest
            return
        older = await self._summaries.settle(before=self._reached, window=WINDOW, max_events=left)
        if older.settled:
            self._reached = older.oldest


async def keep_attempt_summaries(
    summaries: AttemptSummaries, *, interval_seconds: float = INTERVAL_S
) -> None:
    """Run a pass every ``interval_seconds``, forever."""
    await _keep(summaries, interval_seconds, "Attempt summary pass", "agent_attempt_summaries")


async def convert_trajectories(
    conversion: AttemptSummaries, *, interval_seconds: float = INTERVAL_S
) -> None:
    """Make the trajectories that ended attempts lack, a pass every ``interval_seconds``."""
    await _keep(
        conversion, interval_seconds, "Trajectory conversion pass", "agent_trajectory_conversion"
    )


async def _keep(
    summaries: AttemptSummaries, interval_seconds: float, description: str, event: str
) -> None:
    keeper = SummaryKeeper(summaries)
    await run_every(
        interval_seconds,
        Pass(
            keeper.run_once,
            deadline_seconds=PASS_DEADLINE_S,
            description=description,
            event=event,
        ),
    )
