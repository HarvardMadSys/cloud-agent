"""Exact compatibility matching behind CloudLab autoscaling pressure."""

from cloud_agent.domain.execution_profiles import KATA_RUNTIME
from cloud_agent.storage.repositories.host_pool.autoscaling import (
    _maximum_compatible_jobs,
    _placeable,
)

TRUSTED = "trusted-v1"
KATA = "untrusted-kata-v1"


def test_maximum_matching_does_not_waste_the_flexible_slot() -> None:
    # A greedy pass that gives the Kata slot to the trusted turn strands the Kata one.
    jobs = [TRUSTED, KATA]
    hosts = [(KATA_RUNTIME, 1), ("runc", 1)]

    assert _maximum_compatible_jobs(jobs, hosts) == 2


def test_matching_respects_capacity_and_execution_profile() -> None:
    jobs = [KATA, KATA]

    assert _maximum_compatible_jobs(jobs, [("runc", 2)]) == 0
    assert _maximum_compatible_jobs(jobs, [(None, 2)]) == 0
    assert _maximum_compatible_jobs(jobs, [(KATA_RUNTIME, 1)]) == 1
    assert _maximum_compatible_jobs([TRUSTED, TRUSTED], [("runc", 1), (KATA_RUNTIME, 1)]) == 2


def test_no_waiting_turns_or_no_free_slots_match_nothing() -> None:
    assert _maximum_compatible_jobs([], []) == 0
    assert _maximum_compatible_jobs([], [(KATA_RUNTIME, 1)]) == 0
    assert _maximum_compatible_jobs([TRUSTED], []) == 0
    assert _maximum_compatible_jobs([TRUSTED], [("runc", 0), (KATA_RUNTIME, -1)]) == 0


def test_a_host_without_free_slots_takes_nothing_from_its_shape() -> None:
    assert _maximum_compatible_jobs([TRUSTED] * 3, [("runc", 2), ("runc", -1), ("runc", 0)]) == 2


def test_an_unknown_execution_profile_matches_no_host() -> None:
    assert _maximum_compatible_jobs(["other-v1"], [(KATA_RUNTIME, 1), ("runc", 1)]) == 0
    assert _maximum_compatible_jobs(["other-v1", TRUSTED], [(KATA_RUNTIME, 2)]) == 1


def test_matching_moves_only_as_many_trusted_turns_as_other_slots_allow() -> None:
    # The first pass fills both Kata hosts with trusted turns. Three of them can
    # move to the other shapes, which leaves three Kata slots for the Kata turns.
    jobs = [TRUSTED] * 5 + [KATA] * 4
    hosts = [(KATA_RUNTIME, 3), ("runc", 2), (KATA_RUNTIME, 2), (None, 1)]

    assert _maximum_compatible_jobs(jobs, hosts) == 8
    assert _maximum_compatible_jobs(jobs[::-1], hosts[::-1]) == 8


def test_a_restore_takes_no_slot_of_the_host_it_left():
    left_a, left_b = (TRUSTED, "a"), (TRUSTED, "b")
    assert _placeable([left_a], {"a": ("runc", 2)}) == 0
    assert _placeable([left_a], {"a": ("runc", 2), "b": ("runc", 1)}) == 1
    assert _placeable([left_a, left_a], {"a": ("runc", 2), "b": ("runc", 1)}) == 1
    # Each fits only where the other came from.
    assert _placeable([left_a, left_b], {"a": ("runc", 1), "b": ("runc", 1)}) == 2
    assert _placeable([left_a], {"b": ("runc", 1)}) == 1


def test_a_restore_competes_with_kata_turns_for_the_other_hosts():
    hosts = {"a": ("runc", 1), "b": (KATA_RUNTIME, 1)}
    assert _placeable([(TRUSTED, "a"), (KATA, None)], hosts) == 1
    assert _placeable([(TRUSTED, "b"), (KATA, None)], hosts) == 2
