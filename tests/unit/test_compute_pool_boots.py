"""The auto-scaling pool stops after several servers in a row that never booted."""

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

if TYPE_CHECKING:
    from cloud_agent.ports.compute_resources import ComputeResourceRepository
    from cloud_agent.ports.host_pool import HostPoolRepository

pytestmark = pytest.mark.asyncio


def _ended(name: str, *, minutes: int, booted: bool = False) -> dict[str, Any]:
    """A server of the pool whose acquisition ended that many minutes after ``NOW``."""
    ended = NOW + timedelta(minutes=minutes)
    if booted:
        return {**member(name), "latest_acquire_completed_at": ended}
    return {
        **member(name, state="released", operation_state="failed"),
        "latest_acquire_completed_at": ended,
        "latest_acquire_boot_timed_out": True,
    }


def _pool(*members: dict[str, Any], **settings: Any) -> tuple[Repository, AsyncMock]:
    repository = Repository(
        configured_policy=policy(**{"min_hosts": 1, "max_hosts": 3, **settings}),
        configured_runtime=runtime(),
        members=list(members),
    )
    return repository, AsyncMock()


async def _pass(repository: Repository, alert: AsyncMock) -> dict[str, Any]:
    hosts = [
        host(item["allocation_id"])
        for item in repository.state["members"]
        if item["state"] == "active"
    ]
    await CloudLabAutoscaler(
        repository=cast("ComputeResourceRepository", repository),
        host_pool=cast("HostPoolRepository", HostPool(hosts=hosts)),
        expected_deployment_sha="deployment-sha",
        alert=alert,
    ).reconcile()
    return repository.state["runtime"]


async def test_the_pool_stops_after_three_servers_in_a_row_that_never_booted() -> None:
    repository, alert = _pool()
    for number in range(1, 4):
        # The records of the one before are deleted by the time the next one times out.
        repository.state["members"] = [_ended(f"server-{number}", minutes=120 * number)]
        stored = await _pass(repository, alert)
        assert stored["last_decision"]["boot_timeouts"]["count"] == number
        assert len(repository.scale_ups) == min(number, 2)

    assert stored["blocker_code"] == "boot_timeouts"
    assert stored["blocker_message"].startswith("3 servers in a row did not boot within 2 hours")
    alert.assert_awaited_once_with(
        "compute_pool_boot_timeouts",
        {"provider": "cloudlab", "reason": "3 servers in a row not ready after 2 hours"},
    )

    # Nothing changes on later passes, once the last records are gone too.
    repository.state["members"] = []
    stored = await _pass(repository, alert)
    assert stored["blocker_code"] == "boot_timeouts"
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
    assert stored["last_decision"]["boot_timeouts"]["count"] == 1
    assert stored["blocker_code"] is None
    assert len(repository.scale_ups) == 1


async def test_a_server_that_booted_before_the_others_failed_does_not_reset_the_count() -> None:
    repository, alert = _pool(
        _ended("old", minutes=-600, booted=True),
        *(_ended(name, minutes=120 * number) for number, name in enumerate("abc", 1)),
        min_hosts=2,
    )
    stored = await _pass(repository, alert)
    assert stored["blocker_code"] == "boot_timeouts"
    assert repository.scale_ups == []


async def test_a_failed_alert_does_not_stop_the_pass() -> None:
    repository, alert = _pool(
        *(_ended(name, minutes=120 * number) for number, name in enumerate("abc", 1))
    )
    alert.side_effect = OSError("no route")
    assert (await _pass(repository, alert))["blocker_code"] == "boot_timeouts"


async def test_a_pool_without_timeouts_keeps_no_count() -> None:
    repository, alert = _pool(_ended("a", minutes=0, booted=True))
    assert "boot_timeouts" not in (await _pass(repository, alert))["last_decision"]


async def test_a_pool_that_adds_no_servers_still_releases_idle_ones() -> None:
    repository, alert = _pool(
        {**member("old"), "created_at": NOW - timedelta(days=2)},
        {**member("new"), "created_at": NOW - timedelta(days=1)},
        scale_down_enabled=True,
    )
    repository.state["runtime"] |= {
        "idle_since": NOW - timedelta(hours=2),
        "last_decision": {"action": "steady", "boot_timeouts": {"count": 3, "until": str(NOW)}},
    }
    await _pass(repository, alert)
    assert repository.runtime_updates[-1]["blocker_code"] == "boot_timeouts"
    assert [queued["allocation_id"] for queued in repository.scale_downs] == ["new"]
    assert repository.scale_downs[0]["decision"]["boot_timeouts"]["count"] == 3
