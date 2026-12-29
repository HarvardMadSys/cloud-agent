"""A turn that ends while something else decides what its chat does next.

Each test lets the turn end at one chosen moment of that decision. A chance ending would hardly
ever fall there, and then a message waits for a whole round of the goal, or the goal for a sweep.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import pytest
from tests.integration.servers.test_next_turns import (
    _OBJECTIVE,
    _Scene,
    _scene as _scene,
)
from tests.integration.servers.test_pending_message_queue import (
    api as api,
    limit_queued_turns as limit_queued_turns,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _turns(scene: _Scene) -> list[tuple[str, str]]:
    return [(turn["turn_source"], turn["state"]) for turn in await scene.api.turns(scene.chat)]


async def _parked_behind(scene: _Scene) -> list[str | None]:
    """What each wakeup of the chat that is still to come waits for."""
    rows = await scene.api.pool.fetch(
        "SELECT waiting_job_id FROM agent_goal_wakeups WHERE thread_id = $1 AND state = 'pending'",
        scene.chat,
    )
    return [row["waiting_job_id"] for row in rows]


def _once_after(patch: pytest.MonkeyPatch, owner: Any, name: str, event: Callable[[], Any]) -> None:
    """Let ``event`` happen as soon as ``owner.name`` has answered for the first time."""
    real = getattr(owner, name)
    happened = False

    async def answer(*args: Any, **kwargs: Any) -> Any:
        nonlocal happened
        answered = await real(*args, **kwargs)
        if not happened:
            happened = True
            await event()
        return answered

    patch.setattr(owner, name, answer)


async def _done_or_waiting_for_a_lock(scene: _Scene, work: Awaitable[Any]) -> asyncio.Task[Any]:
    """Start ``work``, and go on once it has ended or another transaction holds it up."""
    task = asyncio.ensure_future(work)
    async with asyncio.timeout(60):
        while not task.done() and not await scene.api.pool.fetchval(
            "SELECT EXISTS (SELECT 1 FROM pg_stat_activity "
            "WHERE datname = current_database() AND wait_event_type = 'Lock')"
        ):
            await asyncio.sleep(0.01)
    return task


async def test_a_message_goes_first_when_its_turn_ends_before_the_goal_waits_for_it(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The settlement finds the turn running, and it ends before the goal is parked behind it."""
    await scene.first_turn(goal=_OBJECTIVE)
    await scene.send()
    await scene.settle()
    _once_after(
        monkeypatch, scene.api.store.pending_messages, "settle_queue", scene.finish_is_stored
    )

    await scene.wakeup_pass()

    assert await _turns(scene) == [("human", "succeeded"), ("human", "queued")]
    assert await _parked_behind(scene) == [(await scene.api.turns(scene.chat))[-1]["id"]]


async def test_an_end_that_meets_the_goal_as_it_is_parked_frees_it(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The turn ends between the look that finds it running and the write that waits for it."""
    await scene.first_turn(goal=_OBJECTIVE)
    await scene.settle()
    ending: list[asyncio.Task[Any]] = []

    async def ends() -> None:
        ending.append(await _done_or_waiting_for_a_lock(scene, scene.finish_is_stored()))

    # The last read before the write, whose transaction the end has to wait for.
    _once_after(monkeypatch, scene.api.store.goals, "live_turn_id", ends)
    await scene.wakeup_pass()
    await ending[0]

    assert await _parked_behind(scene) == [None]
    await scene.wakeup_pass()
    assert await _turns(scene) == [("human", "succeeded"), ("goal", "queued")]
