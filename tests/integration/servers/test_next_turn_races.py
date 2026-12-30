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
    """The goal is due. The settlement finds the turn running, and then it ends."""
    await scene.first_turn(goal=_OBJECTIVE)
    await scene.settle()
    _once_after(
        monkeypatch, scene.api.store.pending_messages, "settle_queue", scene.finish_is_stored
    )

    await scene.send()

    assert await _turns(scene) == [("human", "succeeded"), ("human", "queued")]
    assert await _parked_behind(scene) == [(await scene.api.turns(scene.chat))[-1]["id"]]


async def test_a_message_goes_first_when_the_end_of_its_turn_makes_the_goal_due(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A round of the goal ends just after the settlement of a message sent behind it."""
    await scene.round_runs()
    await scene.settle()
    _once_after(
        monkeypatch, scene.api.store.pending_messages, "settle_queue", scene.finish_is_stored
    )

    await scene.send()

    # The goal is left to whoever ended the turn, who looks at the message first.
    assert await _turns(scene) == [("human", "succeeded"), ("goal", "succeeded")]
    assert await _parked_behind(scene) == [None]
    await scene.advance()
    assert await _turns(scene) == [
        ("human", "succeeded"),
        ("goal", "succeeded"),
        ("human", "queued"),
    ]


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
    await scene.sweep()
    await ending[0]

    assert await _parked_behind(scene) == [None]
    await scene.sweep()
    assert await _turns(scene) == [("human", "succeeded"), ("goal", "queued")]


@pytest.mark.parametrize("message", [False, True], ids=["goal alone", "message waits"])
async def test_all_who_look_at_once_start_one_turn(scene: _Scene, message: bool) -> None:
    """The finish, requests of the owner and the sweeps of two processes, round after round."""
    await scene.round_runs()
    turns = await _turns(scene)
    for _ in range(4):
        if message:
            await scene.send()
        await scene.settle()

        await asyncio.gather(
            scene.finish("succeeded"),
            *(scene.advance() for _ in range(2)),
            *(scene.sweep() for _ in range(3)),
        )

        turns[-1] = (turns[-1][0], "succeeded")
        turns.append(("human" if message else "goal", "queued"))
        assert await _turns(scene) == turns
        await scene.newest_runs()


async def test_the_sweep_goes_on_where_a_finish_could_not_look(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every look at the messages fails as the turn ends. Its host still hears that it has ended."""
    await scene.round_runs()
    await scene.send()
    await scene.settle()

    async def broken(**_kwargs: Any) -> None:
        raise ConnectionError("no database")

    with monkeypatch.context() as failing:
        failing.setattr(scene.api.store.pending_messages, "settle_queue", broken)
        await scene.finish("succeeded")
    assert await _turns(scene) == [("human", "succeeded"), ("goal", "succeeded")]

    # The goal's wakeup waits out its backoff, and is still ahead of nothing that the owner sent.
    await scene.api.pool.execute("UPDATE agent_goal_wakeups SET not_before = NOW()")
    await scene.sweep()
    assert (await _turns(scene))[2:] == [("human", "queued")]
    await scene.newest_runs()
    await scene.settle()
    await scene.finish("succeeded")
    assert (await _turns(scene))[2:] == [("human", "succeeded"), ("goal", "queued")]


async def test_a_look_that_fails_once_does_not_hold_the_goal_up(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The goal is judged in the same finish, which looks at the messages again for it."""
    await scene.round_runs()
    await scene.settle()
    real, failed = scene.api.store.pending_messages.settle_queue, False

    async def fails_once(**kwargs: Any) -> Any:
        nonlocal failed
        if not failed:
            failed = True
            raise ConnectionError("no database")
        return await real(**kwargs)

    monkeypatch.setattr(scene.api.store.pending_messages, "settle_queue", fails_once)
    await scene.finish("succeeded")

    assert failed
    assert (await _turns(scene))[2:] == [("goal", "queued")]
