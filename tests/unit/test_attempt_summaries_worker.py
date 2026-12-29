"""The attempt summary loop: the newest attempts on every pass, the older ones in turn."""

from __future__ import annotations

from cloud_agent.ports.attempt_summaries import AttemptSummaries, SummaryPass
from cloud_agent.workers.attempt_summaries import MAX_EVENTS_PER_PASS, WINDOW, SummaryKeeper


class Windows(AttemptSummaries):
    """Answers each window from a script and records what was asked."""

    def __init__(self, answers: dict[int | None, list[SummaryPass]]) -> None:
        """Take each window's answers in order; the last one repeats."""
        self.answers = answers
        self.asked: list[tuple[int | None, int]] = []

    async def settle(self, *, before: int | None, window: int, max_events: int) -> SummaryPass:
        """Give the window's next answer."""
        assert window == WINDOW
        self.asked.append((before, max_events))
        left = self.answers[before]
        return left.pop(0) if len(left) > 1 else left[0]


def _seen(*, events: int = 0, settled: bool = True, oldest: int | None) -> SummaryPass:
    return SummaryPass(events=events, attempts=0, settled=settled, oldest=oldest)


async def test_it_goes_back_to_the_first_attempt_and_then_starts_again() -> None:
    windows = Windows(
        {
            None: [_seen(oldest=9000)],
            9000: [_seen(oldest=8000)],
            8000: [_seen(oldest=None)],
        }
    )
    keeper = SummaryKeeper(windows.settle)

    for _ in range(5):
        await keeper.run_once()

    assert [before for before, _ in windows.asked] == [
        None,
        None,
        9000,
        None,
        8000,
        None,
        None,
        9000,
    ]


async def test_the_newest_come_first_and_older_ones_get_what_is_left_of_the_budget() -> None:
    windows = Windows(
        {
            None: [
                _seen(events=MAX_EVENTS_PER_PASS, settled=False, oldest=9000),
                _seen(events=10, oldest=9000),
                _seen(events=300, oldest=9100),
            ],
            9000: [_seen(events=50, settled=False, oldest=8000), _seen(oldest=None)],
        }
    )
    keeper = SummaryKeeper(windows.settle)

    for _ in range(4):
        await keeper.run_once()

    assert windows.asked == [
        (None, MAX_EVENTS_PER_PASS),
        (None, MAX_EVENTS_PER_PASS),
        (None, MAX_EVENTS_PER_PASS),
        (9000, MAX_EVENTS_PER_PASS - 300),
        (None, MAX_EVENTS_PER_PASS),
        # Not settled the first time, so the same window again.
        (9000, MAX_EVENTS_PER_PASS - 300),
    ]
