"""The list of background loops says what the process does."""

from __future__ import annotations

import asyncio
import time
from dataclasses import fields
from typing import TYPE_CHECKING, Any

import pytest

from cloud_agent import settings
from cloud_agent.bootstrap.loops import MAIN_LOOPS, RELAY_LOOPS, MainNeeds
from cloud_agent.domain.loop_passes import PassRecord
from cloud_agent.mcp.catalog import McpCatalog
from cloud_agent.workers import profiling_control
from cloud_agent.workers.compute_resources import ComputeResourceWorker

if TYPE_CHECKING:
    from collections.abc import Coroutine

    from cloud_agent.bootstrap.background_loops import Loop

#: Every loop in the order of the start, with its place in the order of the shutdown. A new loop
#: needs a line here and in no other test.
_LOOPS = {
    "settings_task": 1,
    "compute_resource_task": 17,
    "mcp_catalog_task": 3,
    "reaper_task": 4,
    "residency_ends_task": 5,
    "environment_maintenance_task": 6,
    "notification_maintenance_task": 7,
    "queued_follow_up_maintenance_task": 8,
    "conversation_advance_task": 9,
    "sandbox_deletion_task": 10,
    "sandbox_move_out_task": 11,
    "capacity_task": 12,
    "trajectory_conversion_task": 13,
    "agent_memory_task": 14,
    "account_access_task": 18,
    "account_broadcast_task": 19,
    "running_turn_exceptions_task": 20,
    "profiling_policy_task": 16,
    "queue_monitor_task": 15,
    "notification_listener_task": 21,
    "mcp_maintenance_task": 2,
}


def test_the_names_and_the_orders_are_the_ones_that_deployments_know() -> None:
    """Alert rules and dashboards carry the names."""
    assert [(loop.name, loop.stop_place) for loop in MAIN_LOOPS] == list(_LOOPS.items())
    assert sorted(_LOOPS.values()) == list(range(1, len(_LOOPS) + 1))
    assert [loop.name for loop in RELAY_LOOPS] == ["settings_task", "mcp_maintenance_task"]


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


def _needs() -> MainNeeds:
    """Whatever a loop asks for refuses, but for the objects whose own ``run`` is the loop."""
    refusing: Any = _Refusing()
    return MainNeeds(
        **{field.name: refusing for field in fields(MainNeeds)}
        | {
            "mcp_catalog": _Directory(refusing, refusing),
            "compute_worker": ComputeResourceWorker(refusing, autoscaler=refusing),
            "profiling_policy_worker": profiling_control.ProfilingPolicyWorker(service=refusing),
            "receivers": (),
            "chats_due": asyncio.Event(),
        }
    )


class _Passes(PassRecord):
    """Notes that the loop took the recorder of its passes."""

    def __init__(self) -> None:
        super().__init__(time.monotonic)
        self.taken = asyncio.Event()

    def belongs_to_current_task(self) -> bool:
        mine = super().belongs_to_current_task()
        if mine:
            self.taken.set()
        return mine


async def _run(loop: Loop[MainNeeds], passes: PassRecord, until: asyncio.Event) -> None:
    """Run ``loop`` until the event, for 5 seconds at most; an error that ends it is raised here."""
    task = passes.run(lambda: asyncio.create_task(loop.run(_needs())))
    reached = asyncio.create_task(until.wait())
    try:
        await asyncio.wait({task, reached}, timeout=5, return_when=asyncio.FIRST_COMPLETED)
        if task.done():
            task.result()
            pytest.fail(f"{loop.name} ended by itself")
    finally:
        for running in (task, reached):
            running.cancel()
        await asyncio.gather(task, reached, return_exceptions=True)


@pytest.mark.parametrize(
    "loop", [loop for loop in MAIN_LOOPS if loop.interval is not None], ids=lambda loop: loop.name
)
async def test_a_loop_waits_as_long_as_the_list_says(
    monkeypatch: pytest.MonkeyPatch, loop: Loop[MainNeeds]
) -> None:
    """The loop holds its own interval, so the list could say another one.

    Without `pass_recorder` it would look as if it had failed since the start.
    """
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

    async def wait_for(woken: Coroutine[Any, Any, Any], timeout: float) -> None:
        """The wait of a loop that something can wake."""
        woken.close()
        await sleep(timeout)

    monkeypatch.setattr(asyncio, "sleep", sleep)
    monkeypatch.setattr(asyncio, "wait_for", wait_for)
    # Its wait after a failed read is shorter; the list names the one between two reads.
    monkeypatch.setattr(profiling_control, "profile_mode", lambda: "disabled")
    passes = _Passes()
    await _run(loop, passes, waiting)
    assert passes.taken.is_set(), f"{loop.name} does not call pass_recorder at its start"
    # Two loops wait on more than one clock, and the list names the shortest wait.
    assert waits, f"{loop.name} never waited"
    assert min(waits) == expected, f"{loop.name} waited {waits} seconds, not {expected}"


@pytest.mark.parametrize(
    "loop",
    # The test above runs the others, and the profiling one only while profiling is off.
    [loop for loop in MAIN_LOOPS if loop.interval is None or loop.name == "profiling_policy_task"],
    ids=lambda loop: loop.name,
)
async def test_a_loop_takes_the_recorder_of_its_passes(loop: Loop[MainNeeds]) -> None:
    """Without `pass_recorder` it would look as if it had failed since the start."""
    passes = _Passes()
    await _run(loop, passes, passes.taken)
    assert passes.taken.is_set(), f"{loop.name} does not call pass_recorder at its start"
