"""The GitHub relay's bounds on what it has at GitHub at once, per caller and in all."""

from __future__ import annotations

import gc

import pytest

from cloud_agent.api._github_relay_limits import (
    CALLER_MAX_IN_FLIGHT,
    MAX_IN_FLIGHT,
    UNATTRIBUTED_MAX_IN_FLIGHT,
    RelayBusy,
    RelayLimits,
)

_CALLER = ("athr_1", 2)


def test_each_caller_has_its_own_places_and_gives_them_back():
    limits = RelayLimits(per_caller=2)
    first, second = limits.admit(_CALLER), limits.admit(_CALLER)
    with pytest.raises(RelayBusy, match="already has 2 requests"):
        limits.admit(_CALLER)
    limits.admit(("athr_2", 1)).release()
    first.release()
    first.release()  # given back once only
    assert limits.held(_CALLER) == 1
    limits.admit(_CALLER).release()
    second.release()
    assert limits.in_flight == 0
    assert limits.held(_CALLER) == 0


def test_requests_without_a_placeholder_share_one_bound_below_the_pool():
    limits = RelayLimits(unattributed=1, total=3)
    held = limits.admit(None)
    with pytest.raises(RelayBusy, match="without a session credential"):
        limits.admit(None)
    # What the unattributed requests may not take is left for residencies.
    others = [limits.admit(_CALLER), limits.admit(("athr_2", 1))]
    with pytest.raises(RelayBusy, match="as many requests as it can"):
        limits.admit(("athr_3", 1))
    for slot in (held, *others):
        slot.release()
    assert limits.in_flight == 0


def test_a_place_never_given_back_is_given_back_with_its_request():
    limits = RelayLimits(per_caller=1)
    # A full collection, but of what this test made only: in a whole run the
    # objects of every test module before it would take it seconds to walk.
    gc.freeze()
    try:
        limits.admit(_CALLER)  # dropped at once, as a request that ended unreleased
        gc.collect()
    finally:
        gc.unfreeze()
    assert limits.in_flight == 0
    limits.admit(_CALLER).release()


def test_the_bounds_leave_the_pool_its_shares():
    """A residency is a small share of the pool, and unattributed requests at most half."""
    assert CALLER_MAX_IN_FLIGHT * 30 < MAX_IN_FLIGHT
    assert UNATTRIBUTED_MAX_IN_FLIGHT * 2 <= MAX_IN_FLIGHT
