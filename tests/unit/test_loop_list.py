"""The list of background loops says what the process does."""

from __future__ import annotations

import asyncio
import contextlib
from types import SimpleNamespace
from typing import Any

import pytest

from cloud_agent import settings
from cloud_agent.bootstrap.loops import MAIN_LOOPS, RELAY_LOOPS
from cloud_agent.mcp.catalog import McpCatalog
from cloud_agent.workers import profiling_control
from cloud_agent.workers.compute_resources import ComputeResourceWorker

_START_ORDER = (
    "settings_task",
    "compute_resource_task",
    "mcp_catalog_task",
    "reaper_task",
    "residency_ends_task",
    "environment_maintenance_task",
    "notification_maintenance_task",
    "queued_follow_up_maintenance_task",
    "goal_wakeup_maintenance_task",
    "goal_scheduling_maintenance_task",
    "pending_message_maintenance_task",
    "sandbox_deletion_task",
    "sandbox_move_out_task",
    "capacity_task",
    "attempt_summaries_task",
    "agent_memory_task",
    "account_access_task",
    "account_broadcast_task",
    "running_turn_exceptions_task",
    "profiling_policy_task",
    "queue_monitor_task",
    "notification_listener_task",
    "mcp_maintenance_task",
)


def test_the_names_and_the_order_are_the_ones_that_deployments_know() -> None:
    """Alert rules and dashboards carry the names; `test_lifespan_cleanup` holds the stop order."""
    assert tuple(loop.name for loop in MAIN_LOOPS) == _START_ORDER
    assert [loop.name for loop in RELAY_LOOPS] == ["settings_task", "mcp_maintenance_task"]
    assert sorted(loop.stop_place for loop in MAIN_LOOPS) == list(range(1, len(MAIN_LOOPS) + 1))


#: What the test saves under each setting that holds an interval: less than any other wait.
_SAVED_S = 4


class _Refusing:
    """A database that refuses every request, so that each pass ends at once."""

    def __getattr__(self, name: str) -> Any:
        return self

    def __call__(self, *_args: Any, **_kwargs: Any) -> Any:
        raise OSError("the database refuses connections")


class _Directory(McpCatalog):
    """A server directory whose passes succeed: after a failure it waits by another setting."""

    async def refresh(self) -> None:
        pass


@pytest.mark.parametrize(
    "loop", [loop for loop in MAIN_LOOPS if loop.interval is not None], ids=lambda loop: loop.name
)
async def test_a_loop_waits_as_long_as_the_list_says(
    monkeypatch: pytest.MonkeyPatch, loop: Any
) -> None:
    """The loop holds its own interval, so the list could say another one."""
    expected = loop.interval
    if isinstance(expected, str):
        saved = {setting.key: setting.default for setting in settings.SETTINGS}
        assert expected in saved
        monkeypatch.setattr(settings, "_values", {**saved, expected: _SAVED_S})
        expected = _SAVED_S
    waits: list[float] = []
    waiting = asyncio.Event()

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        if seconds == expected:
            waiting.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(asyncio, "sleep", sleep)
    # Its wait after a failed read is shorter; the list names the one between two reads.
    monkeypatch.setattr(profiling_control, "profile_mode", lambda: "disabled")
    refusing: Any = _Refusing()
    needs = SimpleNamespace(
        storage=refusing,
        owners=None,
        github_app=None,
        mailer=None,
        mcp_catalog=_Directory(refusing, refusing),
        compute_worker=ComputeResourceWorker(refusing, autoscaler=refusing),
        profiling_policy_worker=profiling_control.ProfilingPolicyWorker(service=refusing),
    )
    running = asyncio.create_task(loop.run(needs))
    try:
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(5):
                await waiting.wait()
    finally:
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)
    # Two loops wait on more than one clock, and the list names the shortest wait.
    assert waits, f"{loop.name} never waited"
    assert min(waits) == expected, f"{loop.name} waited {waits} seconds, not {expected}"


def test_the_loops_that_an_administrator_paces() -> None:
    assert {loop.name: loop.interval for loop in MAIN_LOOPS if isinstance(loop.interval, str)} == {
        "compute_resource_task": "compute.poll_seconds",
        "mcp_catalog_task": "mcp_catalog_sync_seconds",
        "queue_monitor_task": "queue_monitor_interval_s",
    }
