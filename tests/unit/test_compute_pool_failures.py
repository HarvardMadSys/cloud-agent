"""The auto-scaling pool stops after several servers in a row that failed."""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import AsyncMock

import pytest
from tests.unit.test_compute_autoscale import (
    NOW,
    HostPool,
    Repository,
    host,
    member,
    policy,
    runtime,
)

from cloud_agent.application.compute_autoscale import CloudLabAutoscaler
from cloud_agent.application.compute_pool_failures import counted_failures, failure_pause

if TYPE_CHECKING:
    from cloud_agent.ports.compute_resources import ComputeResourceRepository
    from cloud_agent.ports.host_pool import HostPoolRepository

pytestmark = pytest.mark.asyncio


REASON = "CloudLab did not make this server ready within 2 hours; it was released"


def _ended(name: str, *, minutes: int, booted: bool = False, placed: bool = True) -> dict[str, Any]:
    """A server of the pool whose acquisition ended that many minutes into the last day."""
    ended = NOW - timedelta(days=1) + timedelta(minutes=minutes)
    if booted:
        return {**member(name), "latest_acquire_completed_at": ended}
    return {
        **member(name, state="released", operation_state="failed"),
        "latest_acquire_completed_at": ended,
        "latest_acquire_message": REASON,
        "latest_acquire_server_failed": placed,
        "latest_acquire_unplaced": not placed,
    }


def _pool(*members: dict[str, Any], **settings: Any) -> tuple[Repository, AsyncMock]:
    repository = Repository(
        configured_policy=policy(**{"min_hosts": 1, "max_hosts": 3, **settings}),
        configured_runtime=runtime(),
        members=list(members),
    )
    return repository, AsyncMock()


async def _pass(repository: Repository, alert: AsyncMock, *, waiting: int = 0) -> dict[str, Any]:
    hosts = [
        host(item["allocation_id"])
        for item in repository.state["members"]
        if item["state"] == "active"
    ]
    await CloudLabAutoscaler(
        repository=cast("ComputeResourceRepository", repository),
        host_pool=cast("HostPoolRepository", HostPool(hosts=hosts, runnable=waiting)),
        expected_deployment_sha="deployment-sha",
        alert=alert,
    ).reconcile()
    return repository.state["runtime"]


async def test_the_pool_stops_after_three_servers_in_a_row_that_failed() -> None:
    repository, alert = _pool()
    for number in range(1, 4):
        # The records of the one before are deleted by the time the next one fails.
        repository.state["members"] = [_ended(f"server-{number}", minutes=120 * number)]
        stored = await _pass(repository, alert)
        assert stored["last_decision"]["failed_servers"]["count"] == number
        assert len(repository.scale_ups) == min(number, 2)

    assert stored["blocker_code"] == "failed_servers"
    assert stored["blocker_message"].startswith("3 servers in a row failed before they were ready")
    assert REASON in stored["blocker_message"]
    alert.assert_awaited_once_with(
        "compute_pool_failed_servers",
        {"provider": "cloudlab", "reason": "3 servers in a row failed before they were ready"},
    )

    # Nothing changes on later passes, once the last records are gone too.
    repository.state["members"] = []
    stored = await _pass(repository, alert)
    assert stored["blocker_code"] == "failed_servers"
    assert REASON in stored["blocker_message"]
    assert len(repository.scale_ups) == 2
    alert.assert_awaited_once()


async def test_a_server_that_becomes_ready_starts_the_count_again() -> None:
    repository, alert = _pool(
        _ended("a", minutes=120),
        _ended("b", minutes=240),
        _ended("c", minutes=260, booted=True),
        _ended("d", minutes=400),
        min_hosts=2,
    )
    stored = await _pass(repository, alert)
    assert stored["last_decision"]["failed_servers"]["count"] == 1
    assert stored["blocker_code"] is None
    assert len(repository.scale_ups) == 1


async def test_a_server_that_booted_before_the_others_failed_does_not_reset_the_count() -> None:
    repository, alert = _pool(
        _ended("old", minutes=-600, booted=True),
        *(_ended(name, minutes=120 * number) for number, name in enumerate("abc", 1)),
        min_hosts=2,
    )
    stored = await _pass(repository, alert)
    assert stored["blocker_code"] == "failed_servers"
    assert repository.scale_ups == []


async def test_a_server_without_a_free_node_neither_counts_nor_resets_the_count() -> None:
    repository, alert = _pool(
        _ended("a", minutes=10),
        _ended("b", minutes=20),
        *(_ended(f"full-{n}", minutes=30 + n, placed=False) for n in range(5)),
    )
    stored = await _pass(repository, alert)
    assert stored["last_decision"]["failed_servers"]["count"] == 2
    assert stored["blocker_code"] is None
    assert len(repository.scale_ups) == 1


DAY = 24 * 60


@pytest.mark.parametrize(
    ("newest", "ended_ago", "cooldown", "added"),
    [
        ("failed", timedelta(minutes=5), timedelta(minutes=5), 0),
        ("failed", timedelta(minutes=5), timedelta(minutes=-1), 1),
        ("failed", timedelta(seconds=59), None, 0),
        ("failed", timedelta(seconds=61), None, 1),
        ("booted", timedelta(seconds=30), timedelta(minutes=5), 1),
    ],
)
async def test_below_its_minimum_the_pool_pauses_after_a_failure(
    newest: str, ended_ago: timedelta, cooldown: timedelta | None, added: int
) -> None:
    repository, alert = _pool(
        _ended("first", minutes=60, booted=newest == "failed", placed=False),
        {
            **_ended("second", minutes=DAY, booted=newest == "booted", placed=False),
            "latest_acquire_completed_at": NOW - ended_ago,
        },
        min_hosts=2,
    )
    repository.state["runtime"]["cooldown_until"] = None if cooldown is None else NOW + cooldown
    stored = await _pass(repository, alert)
    assert len(repository.scale_ups) == added
    assert stored["last_decision"].get("code") == (None if added else "cooldown_after_failure")


@pytest.mark.parametrize(("ended_ago", "added"), [(59, 0), (61, 1)])
async def test_for_waiting_turns_the_pool_pauses_after_a_failure_without_a_cooldown(
    ended_ago: int, added: int
) -> None:
    failed = _ended("first", minutes=DAY, placed=False)
    failed["latest_acquire_completed_at"] = NOW - timedelta(seconds=ended_ago)
    repository, alert = _pool(failed, min_hosts=0, scale_up_sustain_seconds=0, cooldown_seconds=0)
    await _pass(repository, alert, waiting=1)
    assert len(repository.scale_ups) == added


async def test_a_long_cooldown_after_a_failure_outlasts_the_servers_records() -> None:
    repository, alert = _pool(_ended("first", minutes=DAY - 5, placed=False))
    repository.state["runtime"]["cooldown_until"] = NOW + timedelta(hours=12)
    await _pass(repository, alert)
    # They are deleted an hour after its release.
    repository.state["members"] = []
    stored = await _pass(repository, alert)
    assert repository.scale_ups == []
    assert stored["last_decision"]["code"] == "cooldown_after_failure"
    assert stored["last_decision"]["failed_servers"]["count"] == 0


async def test_a_failed_alert_does_not_stop_the_pass() -> None:
    repository, alert = _pool(
        *(_ended(name, minutes=120 * number) for number, name in enumerate("abc", 1))
    )
    alert.side_effect = OSError("no route")
    assert (await _pass(repository, alert))["blocker_code"] == "failed_servers"


async def test_a_pool_without_failures_keeps_no_count() -> None:
    repository, alert = _pool(_ended("a", minutes=0, booted=True))
    assert "failed_servers" not in (await _pass(repository, alert))["last_decision"]


async def test_a_pool_that_adds_no_servers_still_releases_idle_ones() -> None:
    repository, alert = _pool(
        {**member("old"), "created_at": NOW - timedelta(days=2)},
        {**member("new"), "created_at": NOW - timedelta(days=1)},
        scale_down_enabled=True,
    )
    repository.state["runtime"] |= {
        "idle_since": NOW - timedelta(hours=2),
        "last_decision": {"action": "steady", "failed_servers": {"count": 3, "until": str(NOW)}},
    }
    await _pass(repository, alert)
    assert repository.runtime_updates[-1]["blocker_code"] == "failed_servers"
    assert [queued["allocation_id"] for queued in repository.scale_downs] == ["new"]
    assert repository.scale_downs[0]["decision"]["failed_servers"]["count"] == 3


async def test_tries_that_got_no_node_grow_further_apart_and_start_again_after_a_good_one():
    decision: dict[str, Any] = {}
    pauses = []
    for number in range(1, 10):
        decision = counted_failures(
            decision, [_ended(f"no-node-{number}", minutes=number, placed=False)]
        )
        pauses.append(failure_pause(decision) / timedelta(minutes=1))
    assert pauses == [1, 2, 4, 8, 16, 32, 60, 60, 60]
    # One that had a node and failed is counted by itself, with the short pause.
    failed = counted_failures(decision, [_ended("failed", minutes=20)])
    assert failure_pause(failed) == timedelta(minutes=1)
    ready = counted_failures(decision, [_ended("ready", minutes=20, booted=True)])
    assert failure_pause(ready) == timedelta(minutes=1)
    # Nor does one that somebody ended before it had a node say that none was free.
    ended = _ended("ended", minutes=20, placed=False) | {"latest_acquire_unplaced": False}
    assert failure_pause(counted_failures(decision, [ended])) == timedelta(minutes=1)


async def test_the_pool_waits_out_the_longer_pause_below_its_minimum():
    ended = _ended("no-node", minutes=24 * 60 - 3, placed=False)
    repository, alert = _pool(ended, cooldown_seconds=0)
    repository.state["runtime"]["last_decision"] = {
        "failed_servers": {"count": 0, "unplaced": 2, "until": str(NOW - timedelta(minutes=9))}
    }
    await _pass(repository, alert)
    decision = repository.state["runtime"]["last_decision"]
    assert decision["code"] == "cooldown_after_failure"
    assert decision["failed_servers"]["unplaced"] == 3
