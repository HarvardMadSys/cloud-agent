"""An attempt's running timing stays linear in its tool calls, with the same record.

``bound_intervals`` closed one gap at a time, scanning every gap again for
each, and ``RunningTiming.event`` merged every window again on each result
once an attempt had 1,200 of them: both quadratic in the attempt's tool calls,
and the context poll derives a running attempt again every few seconds. The
code they replaced is kept below, verbatim apart from its names, as the
oracle. Seeded random windows -- overlapping, touching, zero-length and
disjoint, with many equal gaps, under, at, just past and far past the bound --
must give the same windows and the same closed time, and a timing fed
thousands of calls the same stored record.
"""

from __future__ import annotations

import copy
import random
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from cloud_agent.context import context_running
from cloud_agent.context.context_running import (
    MAX_OPEN_CALLS,
    MAX_TOOL_INTERVALS,
    RunningTiming,
    _ms,
    bound_intervals,
    merge_intervals,
)

T0 = datetime(2026, 10, 1, tzinfo=UTC)


def _original_bound_intervals(
    intervals: list[list[int]], limit: int
) -> tuple[list[list[int]], int]:
    """``bound_intervals`` before it closed its gaps in one pass: the oracle."""
    merged = merge_intervals(intervals)
    added = 0
    while len(merged) > limit:
        gaps = [(merged[i + 1][0] - merged[i][1], i) for i in range(len(merged) - 1)]
        gap, index = min(gaps)
        added += gap
        merged[index] = [merged[index][0], merged[index + 1][1]]
        del merged[index + 1]
    return merged, added


class _OriginalRunningTiming:
    """``RunningTiming`` before it merged its windows less often: the oracle."""

    def __init__(self) -> None:
        self.first_ms: int | None = None
        self.last_ms: int | None = None
        self._open: dict[str, int] = {}
        self._windows: list[list[int]] = []
        self.tool_calls = 0

    def event(self, event_type: str, created_at: Any, tool_id: Any) -> None:
        """Note one event's time, and open or close a tool window."""
        at = _ms(created_at)
        if at is None:
            return
        self.first_ms = at if self.first_ms is None else min(self.first_ms, at)
        self.last_ms = at if self.last_ms is None else max(self.last_ms, at)
        if not isinstance(tool_id, str) or not tool_id:
            return
        if event_type == "tool_use":
            self.tool_calls += 1
            if len(self._open) < MAX_OPEN_CALLS:
                self._open[tool_id] = at
        elif event_type == "tool_result":
            started = self._open.pop(tool_id, None)
            if started is not None and at >= started:
                self._windows.append([started, at])
                if len(self._windows) > 4 * MAX_TOOL_INTERVALS:
                    self._windows = merge_intervals(self._windows)

    def finish(self) -> dict[str, Any] | None:
        """The stored timing record; None for an attempt without timed events."""
        if self.first_ms is None or self.last_ms is None:
            return None
        windows, added = _original_bound_intervals(self._windows, MAX_TOOL_INTERVALS)
        return {
            "span": [self.first_ms, self.last_ms],
            "tools": windows,
            "tools_gap_closed_ms": added,
            "tool_calls": self.tool_calls,
            # A call without a result (crashed, cancelled, still running)
            # contributes no window rather than an open-ended one.
            "tools_unpaired": len(self._open),
        }


def _windows(rng: random.Random, count: int) -> list[list[int]]:
    """``count`` tool windows in no order: sequential, touching, overlapping, zero-length.

    As often as not a gap is one of a few sizes, so many gaps are equal and
    their order decides which of them close.
    """
    windows: list[list[int]] = []
    end = rng.randint(0, 1_000)
    for _ in range(count):
        if windows and rng.random() < 0.2:
            # A parallel call: it starts inside an earlier window.
            start, stop = rng.choice(windows)
            begin = rng.randint(start, stop)
            windows.append([begin, begin + rng.randint(0, 2 * (stop - start) + 10)])
            continue
        roll = rng.random()
        if roll < 0.15:
            gap = 0  # touching the previous window: merged with it
        elif roll < 0.6:
            gap = rng.choice((1, 2, 3, 5, 8))
        else:
            gap = rng.randint(1, 4_000)
        start = end + gap
        end = start + (0 if rng.random() < 0.1 else rng.randint(1, 3_000))
        windows.append([start, end])
    rng.shuffle(windows)
    return windows


def _assert_bounds_as_the_original(windows: list[list[int]], limit: int) -> None:
    given = copy.deepcopy(windows)
    assert bound_intervals(given, limit) == _original_bound_intervals(copy.deepcopy(windows), limit)
    assert given == windows  # the caller's windows are left as they were


@pytest.mark.parametrize("seed", range(8))
def test_bounding_closes_the_gaps_the_original_loop_closed(seed: int) -> None:
    rng = random.Random(seed)
    for _ in range(50):
        windows = _windows(rng, rng.choice((0, 1, 2, 3, 5, 20, 80, 300)))
        merged = len(merge_intervals(windows))
        # Far past the bound, twice it, one past it, at it, and under it.
        for limit in {max(1, n) for n in (1, 2, 3, merged // 2, merged - 1, merged, merged + 1)}:
            _assert_bounds_as_the_original(windows, limit)


@pytest.mark.parametrize("seed", range(3))
def test_bounding_an_attempts_worth_of_windows_matches_the_original(seed: int) -> None:
    windows = _windows(random.Random(100 + seed), 2_000)
    assert len(merge_intervals(windows)) > 3 * MAX_TOOL_INTERVALS  # far past the bound
    _assert_bounds_as_the_original(windows, MAX_TOOL_INTERVALS)


def test_the_smallest_gaps_close_and_the_earlier_of_equal_ones_first() -> None:
    # Gaps 2, 1, 2: the 1 closes, then the first 2 rather than the last.
    assert bound_intervals([[0, 1], [3, 4], [5, 6], [8, 9]], 2) == ([[0, 6], [8, 9]], 3)
    # Gaps all 2: they close from the start.
    assert bound_intervals([[0, 1], [3, 4], [6, 7], [9, 10]], 2) == ([[0, 7], [9, 10]], 4)
    # Within the bound nothing closes, though overlaps and touches still merge.
    assert bound_intervals([[5, 9], [0, 2], [2, 3], [1, 2]], 2) == ([[0, 3], [5, 9]], 0)


def test_bounding_measures_each_gap_once() -> None:
    measured = 0

    class Ms(int):
        """A window's end that counts the gaps measured from it."""

        def __sub__(self, other: int) -> int:
            nonlocal measured
            measured += 1
            return int(self) - int(other)

    count = 5_000
    windows = [[Ms(3 * call), Ms(3 * call + 1)] for call in range(count)]
    bounded, added = bound_intervals(windows, MAX_TOOL_INTERVALS)
    assert len(bounded) == MAX_TOOL_INTERVALS
    assert added == 2 * (count - MAX_TOOL_INTERVALS)
    # Its 4,999 gaps measured once each; closing one gap per scan of them all
    # measured about twelve million.
    assert measured < 2 * count


def _calls(rng: random.Random, count: int, parallel: float) -> list[tuple[str, Any, Any]]:
    """``count`` tool calls' events, in the order the reducer reads them.

    A ``parallel`` share of the calls start before the previous one's result,
    so their windows overlap. A few calls get no result, or a result received
    before the call itself (no window either), and some events name no tool.
    """
    events: list[tuple[str, Any, Any]] = []
    at = T0
    waiting: list[tuple[str, datetime]] = []
    for call in range(count):
        at += timedelta(milliseconds=rng.randint(0, 2_000))
        waiting.append((f"toolu_{call}", at))
        events.append(("tool_use", at, f"toolu_{call}"))
        if rng.random() < parallel:
            continue
        rng.shuffle(waiting)
        for tool_id, started in waiting:
            roll = rng.random()
            if roll < 0.02:
                continue
            if roll < 0.03:
                events.append(("tool_result", started - timedelta(milliseconds=1), tool_id))
                continue
            at += timedelta(milliseconds=rng.randint(0, 3_000))
            events.append(("tool_result", at, tool_id))
        waiting.clear()
        if rng.random() < 0.05:
            events.append(("message", at.isoformat(), ""))
    return events


@pytest.mark.parametrize(
    ("seed", "calls", "parallel"),
    [(1, 3_000, 0.0), (2, 3_000, 0.3), (3, 6_000, 0.8)],
)
def test_long_attempts_keep_the_record_of_merging_on_every_result(
    seed: int, calls: int, parallel: float
) -> None:
    timing, original = RunningTiming(), _OriginalRunningTiming()
    for event in _calls(random.Random(seed), calls, parallel):
        timing.event(*event)
        original.event(*event)
    # Merged less often, the list still holds the same union for ``finish``.
    assert merge_intervals(timing._windows) == merge_intervals(original._windows)
    record = timing.finish()
    assert record == original.finish()
    assert record is not None
    assert len(record["tools"]) == MAX_TOOL_INTERVALS and record["tools_gap_closed_ms"] > 0


def test_sequential_calls_are_merged_a_logarithmic_number_of_times(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sizes: list[int] = []

    def counted(intervals: list[list[int]]) -> list[list[int]]:
        sizes.append(len(intervals))
        return merge_intervals(intervals)

    monkeypatch.setattr(context_running, "merge_intervals", counted)
    timing = RunningTiming()
    calls = 10_000
    for call in range(calls):
        started = T0 + timedelta(seconds=3 * call)
        timing.event("tool_use", started, f"toolu_{call}")
        timing.event("tool_result", started + timedelta(seconds=2), f"toolu_{call}")
    # Disjoint windows do not shrink when merged. The first merge comes at
    # 1,201 windows as it always did, and each next one once the list has
    # doubled, so the windows sorted add up to under twice the calls.
    assert sizes == [1_201, 2_403, 4_807, 9_615]
    assert sum(sizes) < 2 * calls
    assert len(timing._windows) == calls


def test_overlapping_calls_still_keep_the_list_short() -> None:
    timing = RunningTiming()
    longest = 0
    for call in range(5_000):
        at = T0 + timedelta(milliseconds=100 * call)
        timing.event("tool_use", at, f"toolu_{call}")
        if call >= 10:
            # Each call's window overlaps the next nine calls'.
            timing.event("tool_result", at, f"toolu_{call - 10}")
        longest = max(longest, len(timing._windows))
    # The windows merge into one, so the list is merged again as its 1,201st
    # window arrives each time, as before, and never holds more than 1,200.
    assert longest == 4 * MAX_TOOL_INTERVALS
    start = _ms(T0)
    assert timing.finish() == {
        "span": [start, start + 499_900],
        "tools": [[start, start + 499_900]],
        "tools_gap_closed_ms": 0,
        "tool_calls": 5_000,
        "tools_unpaired": 10,
    }
