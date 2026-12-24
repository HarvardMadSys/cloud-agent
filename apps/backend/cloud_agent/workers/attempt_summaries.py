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
    """Settles the newest attempts on every pass, then goes back through the older ones once.

    Once a process is enough: older summaries go out of date only when a release changes their
    version, and a release starts a new process.
    """

    def __init__(self, summaries: AttemptSummaries) -> None:
        """Start with every older attempt still to look at."""
        self._summaries = summaries
        #: The oldest attempt looked at so far; None before the first look.
        self._reached: int | None = None
        self._finished = False

    async def run_once(self) -> None:
        """One pass: the newest window, then one older window with what is left of the budget."""
        newest = await self._summaries.settle(
            before=None, window=WINDOW, max_events=MAX_EVENTS_PER_PASS
        )
        left = MAX_EVENTS_PER_PASS - newest.events
        if self._finished or not newest.settled or left <= 0:
            return
        if self._reached is None:
            self._advance(newest.oldest)
            return
        older = await self._summaries.settle(before=self._reached, window=WINDOW, max_events=left)
        if older.settled:
            self._advance(older.oldest)

    def _advance(self, oldest: int | None) -> None:
        if oldest is None:
            self._finished = True
        else:
            self._reached = oldest


async def keep_attempt_summaries(
    summaries: AttemptSummaries, *, interval_seconds: float = INTERVAL_S
) -> None:
    """Run a pass every ``interval_seconds``, forever."""
    keeper = SummaryKeeper(summaries)
    await run_every(
        interval_seconds,
        Pass(
            keeper.run_once,
            deadline_seconds=PASS_DEADLINE_S,
            description="Attempt summary pass",
            event="agent_attempt_summaries",
        ),
    )
