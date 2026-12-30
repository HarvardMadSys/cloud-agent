"""Where a conversation's time went. What an attempt's own times are is read from the database."""

from __future__ import annotations

from itertools import pairwise
from typing import TYPE_CHECKING

from cloud_agent.context import context_timing
from cloud_agent.context.context_timing import assemble_timing
from cloud_agent.domain.attempt_timing import AttemptTiming

if TYPE_CHECKING:
    from collections.abc import Sequence

    import pytest


def _ran(
    started: int,
    ended: int,
    tools: Sequence[tuple[int, int]] = (),
    *,
    reasoning: int = 0,
    text: int = 0,
    toolarg: int = 0,
    untimed: int = 0,
) -> AttemptTiming:
    """An attempt that wrote for so many milliseconds."""
    written = {"reasoning": reasoning, "text": text, "toolarg": toolarg}
    return AttemptTiming(
        started=started,
        ended=ended,
        tools=tools,
        tool_calls=len(tools) + untimed,
        untimed_tool_calls=untimed,
        written={kind: (ms, int(ms > 0)) for kind, ms in written.items()},
    )


def test_an_attempts_time_is_its_tools_and_what_the_model_wrote_and_the_rest() -> None:
    first = _ran(0, 1_000, [(100, 300), (300, 400)], reasoning=50, text=200, untimed=1)
    retried = _ran(5_000, 5_500, [(5_000, 5_100)], toolarg=30)
    timing = assemble_timing([retried, first])
    # The wait before a retry belongs to no one.
    assert timing.active_ms == 1_500
    assert timing.totals == {
        "reasoning": 50,
        "text": 200,
        "toolarg": 30,
        "tools": 400,
        "unsplit": 820,
    }
    assert (timing.executions, timing.tool_calls, timing.untimed_tool_calls) == (2, 4, 1)
    assert timing.blocks == {"reasoning": 1, "text": 1, "toolarg": 1}
    # One stretch where a tool follows another, and none from one attempt to the next.
    assert [(each.kind, each.start_ms, each.end_ms) for each in timing.segments] == [
        ("unsplit", 0, 100),
        ("tools", 100, 400),
        ("unsplit", 400, 1_000),
        ("tools", 5_000, 5_100),
        ("unsplit", 5_100, 5_500),
    ]
    assert not timing.segments_merged


def test_the_parts_never_add_up_to_more_than_the_time_there_was() -> None:
    # Written while a tool ran, and a tool that is said to have run beyond the attempt.
    timing = assemble_timing([_ran(100, 200, [(50, 130), (180, 900)], reasoning=40, text=40)])
    assert timing.totals == {"reasoning": 40, "text": 10, "toolarg": 0, "tools": 50, "unsplit": 0}
    assert sum(timing.totals.values()) == timing.active_ms == 100
    assert (timing.segments[0].start_ms, timing.segments[-1].end_ms) == (100, 200)
    empty = assemble_timing([])
    assert (empty.active_ms, empty.executions, empty.segments) == (0, 0, [])


def test_a_strip_with_too_many_stretches_shows_the_longest_and_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(context_timing, "MAX_STRIP_SEGMENTS", 3)
    timing = assemble_timing([_ran(0, 100, [(10, 11), (40, 60), (95, 99)])])
    assert timing.segments_merged
    assert [(each.start_ms, each.end_ms) for each in timing.segments] == [
        (11, 40),
        (40, 60),
        (60, 95),
    ]
    assert all(one.end_ms <= next_one.start_ms for one, next_one in pairwise(timing.segments))
    # The sums are of all of them.
    assert (timing.totals["tools"], timing.active_ms) == (25, 100)
