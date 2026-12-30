"""The conversion of older turns: the newest on every pass, the ones before them in turn."""

from __future__ import annotations

from types import SimpleNamespace

from cloud_agent.domain.trajectory import ConversionPass
from cloud_agent.workers.trajectory_conversion import (
    MAX_EVENTS_PER_PASS,
    WINDOW,
    TrajectoryConverter,
)


class _Windows:
    """Answers for each window from a script, and records what was asked."""

    def __init__(self, answers: dict[int | None, list[ConversionPass]]) -> None:
        #: Each window's answers in order. The last one repeats.
        self.answers = answers
        self.asked: list[tuple[int | None, int]] = []

    async def convert(self, *, before: int | None, window: int, max_events: int) -> ConversionPass:
        assert window == WINDOW
        self.asked.append((before, max_events))
        left = self.answers[before]
        return left.pop(0) if len(left) > 1 else left[0]


def _converted(*, events: int = 0, settled: bool = True, oldest: int | None) -> ConversionPass:
    return ConversionPass(events=events, attempts=0, settled=settled, oldest=oldest)


async def _passes(windows: _Windows, count: int) -> None:
    converter = TrajectoryConverter(SimpleNamespace(trajectory_conversion=windows))
    for _ in range(count):
        await converter.run_once()


async def test_every_older_turn_gets_its_turn_and_then_it_starts_again() -> None:
    windows = _Windows(
        {
            None: [_converted(oldest=9000)],
            9000: [_converted(oldest=8000)],
            8000: [_converted(oldest=None)],
        }
    )
    await _passes(windows, 5)
    older = [before for before, _ in windows.asked if before is not None]
    assert older == [9000, 8000, 9000]
    assert len(windows.asked) - len(older) == 5


async def test_older_turns_get_what_the_newest_leave_of_a_pass() -> None:
    windows = _Windows(
        {
            None: [
                _converted(events=MAX_EVENTS_PER_PASS, settled=False, oldest=9000),
                _converted(events=10, oldest=9000),
                _converted(events=300, oldest=9100),
            ],
            9000: [_converted(events=50, settled=False, oldest=8000), _converted(oldest=None)],
        }
    )
    await _passes(windows, 4)
    newest = (None, MAX_EVENTS_PER_PASS)
    # The older window was not done with the first time, so it comes again.
    older = (9000, MAX_EVENTS_PER_PASS - 300)
    assert windows.asked == [newest, newest, newest, older, newest, older]
