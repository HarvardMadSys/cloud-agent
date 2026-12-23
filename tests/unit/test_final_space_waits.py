"""Which finals wait for disk space, and which one is built next."""

from __future__ import annotations

from itertools import pairwise
from types import SimpleNamespace

import pytest

from cloud_agent_host.archive.final_space_waits import (
    NO_SPACE_RETRY_GROWTH_BYTES as _GROWTH,
    FinalSpaceWaits,
)

_HOST = {"a", "b", "c", "other"}


def _waits(waiting: str = "abc") -> tuple[FinalSpaceWaits, SimpleNamespace]:
    """Finals that found no byte free at the start, on a host whose clock and disk can be set."""
    host = SimpleNamespace(s=0.0, free=0)
    waits = FinalSpaceWaits(clock=lambda: host.s, free_bytes=lambda: host.free)
    for container_id in waiting:
        assert waits.failed(container_id, host.free)
    return waits, host


def test_the_host_builds_one_waiting_final_at_a_time_in_turn() -> None:
    waits, host = _waits()
    assert waits.held(_HOST) == {"a", "b", "c"}

    built = []
    for host.s in range(30, 3_000, 30):
        for turn in {"a", "b", "c"} - waits.held(_HOST):
            built.append((host.s, turn))
            waits.failed(turn, host.free)

    assert built == [(60, "a"), (360, "b"), (960, "c"), (1_560, "a"), (2_160, "b"), (2_760, "c")]


def test_a_turn_that_never_ends_does_not_keep_the_others_from_theirs() -> None:
    waits, host = _waits()
    host.s = 60
    assert waits.held(_HOST) == {"b", "c"}
    host.s = 119
    assert waits.held(_HOST) == {"a", "b", "c"}
    host.s = 120
    assert waits.held(_HOST) == {"a", "c"}


def _days_builds(waiting: list[str], *, seconds: int) -> list[tuple[int, str]]:
    """When a day's builds start, on one worker and a disk that stays full."""
    waits, host = _waits(waiting)
    queue: list[str] = []
    started: list[tuple[int, str]] = []
    build = None
    for host.s in range(30, 24 * 3_600, 30):
        if build is not None and host.s >= started[-1][0] + seconds:
            waits.failed(started[-1][1], host.free)
            build.__exit__(None, None, None)
            build = None
        queue += set(waiting) - waits.held(waiting)
        if build is None and queue:
            started.append((host.s, queue.pop(0)))
            build = waits.building(started[-1][1])
            build.__enter__()
    return started


@pytest.mark.parametrize("seconds", [30, 90, 300, 900])
@pytest.mark.parametrize("number", [1, 3, 50])
def test_the_host_rests_after_each_build_however_long_it_takes(number: int, seconds: int) -> None:
    waiting = [f"chat-{each}" for each in range(number)]

    builds = _days_builds(waiting, seconds=seconds)

    rests = [after - before - seconds for (before, _), (after, _) in pairwise(builds)]
    assert rests == [300] + [600] * (len(rests) - 1)
    assert [turn for _, turn in builds[:number]] == waiting


def test_no_other_is_built_while_one_is_built_in_its_turn() -> None:
    waits, host = _waits()
    host.s = 60
    assert waits.held(_HOST) == {"b", "c"}
    with waits.building("a"):
        # Neither the delay nor more free space gives another one a turn.
        host.s, host.free = 3_600, _GROWTH
        assert waits.held(_HOST) == {"a", "b", "c"}
    # It failed for another reason than the disk, and holds up nobody any longer.
    assert waits.held(_HOST) == {"a", "c"}


def test_a_turn_that_passed_before_its_build_started_still_counts() -> None:
    waits, host = _waits()
    host.s = 60
    assert waits.held(_HOST) == {"b", "c"}
    # The worker is busy with something else, so the turn passes to the next one.
    host.s = 120
    assert waits.held(_HOST) == {"a", "c"}
    with waits.building("a"):
        host.s = 420
        waits.failed("a", host.free)
    host.s = 719
    assert waits.held(_HOST) == {"a", "b", "c"}
    host.s = 720
    assert waits.held(_HOST) == {"a", "b"}


def test_a_build_without_a_turn_neither_keeps_nor_moves_the_turn_of_another() -> None:
    waits, host = _waits()
    host.s = 59
    # One of these is asked for while it waits, and the other did not wait before.
    with waits.building("c"), waits.building("other"):
        host.s = 60
        assert waits.held(_HOST) == {"b", "c"}
        waits.failed("c", host.free)
        waits.failed("other", host.free)
    host.s = 120
    assert waits.held(_HOST) == {"a", "c", "other"}


def test_a_turn_counts_once() -> None:
    waits, host = _waits()
    host.s = 60
    assert waits.held(_HOST) == {"b", "c"}
    with waits.building("a"):
        pass
    # It is asked for later, and then the disk is full.
    host.s = 119
    waits.failed("a", host.free)
    host.s = 120
    assert waits.held(_HOST) == {"a", "c"}


def test_other_stops_that_find_the_disk_full_do_not_move_the_next_turn() -> None:
    waits, host = _waits()
    turns = []
    for host.s in range(30, 3_000, 30):
        others = {f"stop-{at}" for at in range(30, int(host.s) + 1, 30)}
        waits.failed(f"stop-{int(host.s)}", host.free)
        # So does one that waits and is asked for: it tries at once, without its turn.
        waits.failed("c", host.free)
        for turn in {"a", "b", "c"} - waits.held(_HOST | others):
            turns.append((host.s, turn))
            waits.failed(turn, host.free)

    assert turns[:3] == [(60, "a"), (360, "b"), (960, "c")]


def test_more_free_space_gives_each_one_a_turn_without_the_delay() -> None:
    waiting = [f"chat-{number}" for number in range(50)]
    waits, host = _waits(waiting)
    host.free = _GROWTH - 1
    host.s = 30
    assert waits.held(waiting) == set(waiting)

    # Only the last of them fits into the space there is now.
    host.free = _GROWTH
    built = []
    for host.s in range(60, 7_200, 30):
        for turn in set(waiting) - waits.held(waiting):
            built.append(turn)
            if turn == waiting[-1]:
                waits.finished(turn)
                break
            waits.failed(turn, host.free)
        if waiting[-1] in built:
            break

    assert built == waiting
    # A minute apart: a build takes most of the free space while it runs.
    assert host.s == 60 + 49 * 60


def test_no_other_is_built_while_one_has_its_turn() -> None:
    waits, host = _waits()
    host.free = _GROWTH
    assert waits.held(_HOST) == {"b", "c"}
    host.s = 59
    assert waits.held(_HOST) == {"a", "b", "c"}
    waits.failed("a", host.free)
    host.s = 118
    assert waits.held(_HOST) == {"a", "b", "c"}
    host.s = 119
    assert waits.held(_HOST) == {"a", "c"}


def test_space_that_grows_slowly_does_not_keep_the_host_building() -> None:
    waiting = [f"chat-{number}" for number in range(50)]
    waits, host = _waits(waiting)
    turns = []
    for host.s in range(30, 24 * 3_600, 30):
        host.free = int(host.s // 600) * (_GROWTH + (44 << 20))
        for turn in set(waiting) - waits.held(waiting):
            turns.append(host.s)
            waits.failed(turn, host.free)

    assert min(after - before for before, after in pairwise(turns)) == 60


def test_a_turn_that_fails_for_another_reason_puts_a_final_behind_the_others() -> None:
    waits, host = _waits()
    host.free = 10
    turns = []
    for host.s in range(30, 3_000, 30):
        for turn in {"a", "b", "c"} - waits.held(_HOST):
            turns.append(turn)
            # The archive of ``a`` was built, and its upload failed, of which nothing is said here.
            if turn != "a":
                waits.failed(turn, host.free)

    # It comes round without more space, which it does not need.
    assert turns[:7] == ["a", "b", "c", "a", "b", "c", "a"]


def test_one_that_failed_with_this_much_space_goes_after_one_that_did_not() -> None:
    waits, host = _waits()
    host.free = 10
    waits.failed("a", host.free)
    host.s = 60
    assert waits.held(_HOST) == {"a", "c"}
    waits.failed("b", host.free)
    host.s = 360
    assert waits.held(_HOST) == {"a", "b"}
    waits.failed("c", host.free)
    # Less space than each has failed with, so they are equal again.
    host.free = 5
    host.s = 960
    assert waits.held(_HOST) == {"b", "c"}


def test_a_failure_with_less_space_does_not_make_a_final_look_smaller() -> None:
    waits, host = _waits("ab")
    host.free = 10 * _GROWTH
    waits.failed("a", host.free)
    waits.failed("b", host.free)
    waits.failed("a", 0)
    assert waits.held(_HOST) == {"a", "b"}


def test_once_one_was_stored_the_next_follows_without_a_delay() -> None:
    waits, host = _waits()
    host.s = 60
    assert waits.held(_HOST) == {"b", "c"}
    waits.finished("a")
    assert waits.held(_HOST) == {"c"}
    # The disk is full again: the delays start over.
    waits.failed("b", host.free)
    host.s = 119
    assert waits.held(_HOST) == {"b", "c"}
    host.s = 120
    assert waits.held(_HOST) == {"b"}


def test_the_delays_start_over_after_all_that_waited_are_gone() -> None:
    waits, host = _waits("a")
    host.s = 60
    assert waits.held(_HOST) == set()
    waits.failed("a", host.free)
    assert waits.held({"other"}) == set()
    waits.failed("b", host.free)
    host.s = 119
    assert waits.held(_HOST) == {"b"}
    host.s = 120
    assert waits.held(_HOST) == set()


def test_a_final_that_never_waited_ends_no_wait() -> None:
    waits, _host = _waits()
    waits.finished("other")
    assert waits.held(_HOST) == {"a", "b", "c"}


def test_a_removed_container_takes_no_turn() -> None:
    waits, host = _waits()
    host.s = 60
    assert waits.held({"b", "c"}) == {"c"}


def test_each_sandbox_is_reported_at_first_and_then_once_an_hour() -> None:
    waits, host = _waits()
    host.s = 3_599
    assert not waits.failed("a", host.free)
    host.s = 3_600
    assert waits.failed("a", host.free)
    host.s = 3_700
    assert not waits.failed("a", host.free)
    assert waits.failed("b", host.free)
