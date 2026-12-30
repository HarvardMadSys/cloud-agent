"""The load level: its thresholds, its hold, and what a failed look answers."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from tests.support.storage import partial_storage

from cloud_agent.application.compute import service_load
from cloud_agent.application.compute.service_load import (
    BUSY_FROM_SHARE,
    NORMAL_UNDER_SHARE,
    ServiceLoadReader,
    measured_load,
)


def _pool(slots: int, free: int, waiting: int = 0) -> dict[str, Any]:
    return {
        "fresh_effective_slots": slots,
        "fresh_effective_free_slots": free,
        "placeable_new_group_jobs": waiting,
        "runnable_new_group_jobs": 50,
        # What the level must not depend on.
        "unmatched_new_group_jobs": 5,
        "hosts": [{"host": "runner-a"}],
    }


@pytest.mark.parametrize(
    ("slots", "free", "waiting", "level"),
    [
        (100, 100, 0, "normal"),
        (100, 21, 0, "normal"),
        (100, 20, 0, "busy"),
        (100, 1, 0, "busy"),
        (100, 0, 0, "full"),
        # New chats that wait take the free slots first.
        (100, 30, 10, "busy"),
        (100, 3, 3, "full"),
        (100, 3, 9, "full"),
        # A small pool goes from normal to full.
        (4, 1, 0, "normal"),
        (4, 0, 0, "full"),
        # No host takes new sandboxes: nothing to measure.
        (0, 0, 0, "normal"),
        (0, 0, 7, "normal"),
    ],
)
def test_the_level_of_one_observation(slots, free, waiting, level):
    assert measured_load(_pool(slots, free, waiting)) == level


def test_the_thresholds_leave_a_gap():
    assert 0 < NORMAL_UNDER_SHARE < BUSY_FROM_SHARE < 1


@pytest.mark.parametrize("current", ["busy", "full"])
def test_a_raised_level_needs_a_lower_share_to_be_normal_again(current):
    assert measured_load(_pool(100, 30), current="normal") == "normal"
    assert measured_load(_pool(100, 30), current=current) == "busy"
    assert measured_load(_pool(100, 35), current=current) == "busy"
    assert measured_load(_pool(100, 36), current=current) == "normal"


def test_missing_counts_measure_as_an_empty_pool():
    assert measured_load({}) == "normal"


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture()
def clock() -> _Clock:
    return _Clock()


@pytest.fixture()
def store(monkeypatch) -> Any:
    monkeypatch.setattr(service_load, "integer_setting", {"turns.max_running_per_user": 3}.get)
    monkeypatch.setattr(service_load, "running_turn_exceptions_may_exist", lambda: True)
    monkeypatch.setenv("AGENT_DEPLOYMENT_SHA", "this-deployment")
    hosts = SimpleNamespace(autoscaling_observation=AsyncMock(return_value=_pool(10, 10)))
    return partial_storage(host_pool=hosts)


def _reader(clock: _Clock) -> ServiceLoadReader:
    return ServiceLoadReader(ttl_seconds=30, step_down_after_s=90, clock=clock)


async def test_one_look_answers_every_reader_for_the_ttl(store, clock):
    reader = _reader(clock)

    assert [await reader.level(store) for _ in range(5)] == ["normal"] * 5
    store.host_pool.autoscaling_observation.assert_awaited_once_with(
        expected_deployment_sha="this-deployment",
        max_running_turns_per_user=3,
        running_turn_exceptions=True,
    )

    store.host_pool.autoscaling_observation.return_value = _pool(10, 0)
    clock.now += 29
    assert await reader.level(store) == "normal"
    clock.now += 1
    assert await reader.level(store) == "full"
    assert store.host_pool.autoscaling_observation.await_count == 2


async def test_the_level_rises_at_once_and_steps_down_after_the_hold(store, clock):
    reader = _reader(clock)
    store.host_pool.autoscaling_observation.return_value = _pool(10, 0)
    assert await reader.level(store) == "full"

    store.host_pool.autoscaling_observation.return_value = _pool(10, 9)
    for _ in range(2):
        clock.now += 30
        assert await reader.level(store) == "full"
    clock.now += 30
    assert await reader.level(store) == "normal"


async def test_a_higher_measurement_during_the_hold_starts_it_again(store, clock):
    reader = _reader(clock)
    store.host_pool.autoscaling_observation.return_value = _pool(10, 1)
    assert await reader.level(store) == "busy"

    store.host_pool.autoscaling_observation.return_value = _pool(10, 9)
    clock.now += 60
    assert await reader.level(store) == "busy"
    store.host_pool.autoscaling_observation.return_value = _pool(10, 1)
    clock.now += 30
    assert await reader.level(store) == "busy"
    store.host_pool.autoscaling_observation.return_value = _pool(10, 9)
    clock.now += 60
    assert await reader.level(store) == "busy"
    clock.now += 30
    assert await reader.level(store) == "normal"


async def test_full_steps_down_to_busy_when_that_is_what_the_pool_measures(store, clock):
    reader = _reader(clock)
    store.host_pool.autoscaling_observation.return_value = _pool(10, 0)
    assert await reader.level(store) == "full"
    store.host_pool.autoscaling_observation.return_value = _pool(10, 1)
    clock.now += 90
    assert await reader.level(store) == "busy"


async def test_a_level_nobody_read_for_long_does_not_outlast_one_look(store, clock):
    reader = _reader(clock)
    store.host_pool.autoscaling_observation.return_value = _pool(10, 0)
    assert await reader.level(store) == "full"
    store.host_pool.autoscaling_observation.return_value = _pool(10, 9)
    clock.now += 3600
    assert await reader.level(store) == "normal"


@pytest.mark.parametrize("failure", [RuntimeError("database"), TimeoutError(), KeyError("x")])
async def test_a_look_that_fails_is_normal_and_is_not_repeated_within_the_ttl(
    store, clock, failure
):
    reader = _reader(clock)
    store.host_pool.autoscaling_observation.return_value = _pool(10, 0)
    assert await reader.level(store) == "full"

    store.host_pool.autoscaling_observation.side_effect = failure
    clock.now += 30
    assert await reader.level(store) == "normal"
    clock.now += 10
    assert await reader.level(store) == "normal"
    assert store.host_pool.autoscaling_observation.await_count == 2


async def test_a_slow_look_is_given_up(store, clock, monkeypatch):
    monkeypatch.setattr(service_load, "READ_TIMEOUT_S", 0.01)

    async def never(**_: Any) -> dict[str, Any]:
        await asyncio.sleep(5)
        return _pool(10, 0)

    store.host_pool.autoscaling_observation = never
    assert await _reader(clock).level(store) == "normal"


async def test_a_process_without_storage_is_normal(clock):
    assert await _reader(clock).level(None) == "normal"
