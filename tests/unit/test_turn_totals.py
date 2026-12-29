"""What the attempts of a turn and of a conversation do together."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.trajectories import NOON, attempt, totals

from cloud_agent.domain.attempt_totals import (
    SessionStatistics,
    ThreadStats,
    TokenCounts,
    output_rate,
    session_statistics,
    sum_tokens,
    thread_stats,
)

if TYPE_CHECKING:
    from cloud_agent.domain.trajectory import Attempt


def _after(seconds: float) -> datetime:
    return NOON + timedelta(seconds=seconds)


def _ran(*, seconds: float = 0, tools: float = 0, **sums: Any) -> Attempt:
    """An attempt that recorded something for ``seconds``, in which its tools took ``tools``."""
    lengths = {"recorded_ms": int(seconds * 1000), "tools_ms": int(tools * 1000)}
    return attempt(totals=totals(**lengths | sums))


def test_an_attempt_that_told_nothing_changes_no_sum() -> None:
    told = _ran(prompt_tokens=100, output_tokens=10, cache_read_tokens=0)
    for silent in (attempt(), _ran(seconds=5, tool_calls=1)):
        assert sum_tokens([told, silent, told]) == TokenCounts(
            prompt_tokens=200, output_tokens=20, cache_read_tokens=0
        )
        assert sum_tokens([silent]) == TokenCounts()


def test_all_the_input_is_unknown_if_one_attempt_did_not_say_its_part() -> None:
    attempts = [_ran(prompt_tokens=100, input_tokens=20), _ran(input_tokens=5, output_tokens=1)]
    assert sum_tokens(attempts) == TokenCounts(input_tokens=25, output_tokens=1)
    # An attempt that was cut says that it had none.
    cut = _ran(input_tokens=0, output_tokens=0)
    assert sum_tokens([attempts[0], cut]).prompt_tokens == 100


def test_a_rate_is_over_the_attempts_of_which_both_the_output_and_the_time_are_known() -> None:
    rated = _ran(seconds=12, tools=2, output_tokens=40)
    assert output_rate([rated]) == 4
    unrated = [
        attempt(),
        _ran(seconds=100),
        _ran(output_tokens=1000),
        # A tool that ran on after everything else leaves the model no time.
        _ran(seconds=5, tools=6, output_tokens=1000),
        # The time of this call would count as the model's.
        _ran(seconds=5, output_tokens=1000, untimed_tool_calls=1),
    ]
    assert output_rate([*unrated, rated, _ran(seconds=10, output_tokens=80)]) == 6
    assert output_rate(unrated) is None


def test_a_conversation_adds_up_the_attempts_of_every_turn() -> None:
    turns = [
        [_ran(seconds=10, prompt_tokens=500, output_tokens=10, cache_read_tokens=300)],
        [],
        [
            _ran(seconds=2, prompt_tokens=100, output_tokens=20, cache_read_tokens=0),
            _ran(prompt_tokens=400, output_tokens=5, cache_read_tokens=300, cache_write_tokens=50),
        ],
    ]
    assert thread_stats(turns) == ThreadStats(
        turns=3,
        prompt_tokens=1000,
        output_tokens=35,
        cache_read_tokens=600,
        cache_write_tokens=50,
        uncached_input_tokens=350,
        cache_hit_ratio=0.6,
        output_tokens_per_second=30 / 12,
    )


@pytest.mark.parametrize(
    ("told", "uncached", "ratio"),
    [
        ({"prompt_tokens": 1000, "cache_read_tokens": 800}, 200, 0.8),
        ({"prompt_tokens": 200, "cache_read_tokens": 150, "cache_write_tokens": 20}, 30, 0.75),
        ({"prompt_tokens": 0, "cache_read_tokens": 0}, 0, None),
        ({"prompt_tokens": 1000}, None, None),
        ({"input_tokens": 1000, "cache_read_tokens": 800}, None, None),
        # Counts that contradict each other say nothing of what was cached.
        ({"prompt_tokens": 100, "cache_read_tokens": 101}, None, None),
        ({}, None, None),
    ],
)
def test_the_cached_part_is_told_only_where_the_counts_say_it(told, uncached, ratio) -> None:
    stats = thread_stats([[_ran(**told)]])
    assert (stats.uncached_input_tokens, stats.cache_hit_ratio) == (uncached, ratio)


def test_the_cached_part_is_unknown_if_one_attempt_did_not_say_its_part() -> None:
    told = _ran(prompt_tokens=1000, cache_read_tokens=800)
    stats = thread_stats([[told], [_ran(prompt_tokens=1000)]])
    assert (stats.uncached_input_tokens, stats.cache_hit_ratio) == (None, None)


def test_a_turn_says_where_its_time_went() -> None:
    once = _ran(seconds=10, tools=6, output_tokens=80, first_output_at=_after(2))
    assert session_statistics([once]) == SessionStatistics(
        model_seconds=4, tool_seconds=6, first_output_seconds=2, output_tokens_per_second=20
    )


def test_the_wait_before_a_retry_is_nobodys_time() -> None:
    first = _ran(seconds=10, first_output_at=_after(3))
    retry = attempt(
        started_at=_after(598),
        totals=totals(recorded_ms=11_000, output_tokens=220, first_output_at=_after(600)),
    )
    assert session_statistics([first, retry]) == SessionStatistics(
        model_seconds=21,
        tool_seconds=0,
        first_output_seconds=3,
        # The first attempt told no count, so its time is not that of these tokens.
        output_tokens_per_second=20,
    )


def test_the_first_output_of_a_retried_turn_was_waited_for_from_its_first_attempt() -> None:
    silent = _ran(seconds=1)
    retry = attempt(
        started_at=_after(10), totals=totals(recorded_ms=4_000, first_output_at=_after(12))
    )
    for failed in (silent, attempt()):
        statistics = session_statistics([failed, retry])
        assert statistics.first_output_seconds == 12
        # An attempt in which the model wrote nothing took no time of it.
        assert (statistics.model_seconds, statistics.tool_seconds) == (4, 0)


def test_a_call_of_unknown_length_leaves_the_times_unknown_and_not_the_rest() -> None:
    attempts = [
        _ran(
            seconds=20,
            tool_calls=1,
            untimed_tool_calls=1,
            output_tokens=50,
            first_output_at=_after(2),
        )
    ]
    statistics = session_statistics(attempts)
    assert (statistics.model_seconds, statistics.tool_seconds) == (None, None)
    assert statistics.first_output_seconds == 2


@pytest.mark.parametrize("attempts", [[], [attempt()], [_ran(seconds=9, output_tokens=3)]])
def test_a_turn_in_which_the_agent_said_nothing_has_no_statistics(attempts) -> None:
    assert session_statistics(attempts) == SessionStatistics()


def test_an_output_before_the_start_was_timed_by_another_clock() -> None:
    early = _ran(seconds=1, first_output_at=_after(-1))
    assert session_statistics([early]).first_output_seconds is None
