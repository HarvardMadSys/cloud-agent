"""What the turn ledger says it changed: every turn whose state it wrote, and no other."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio
from tests.integration.storage.test_turn_endings import _DELAYS_S, _SANDBOX, _Scene
from tests.support.follow_ups import append_follow_up
from tests.support.held_claims import HeldPool
from tests.support.row_records import recorder

from cloud_agent.storage._sql.jobs import lock_conversation_by_job
from cloud_agent.storage._sql.turn_ledger import (
    RUNNING_TURN_SQL,
    AccessEnded,
    ChangedTurn,
    ChatsDeleted,
    ContextFoundLost,
    ContextLost,
    Ended,
    Finished,
    HandedBack,
    LeaseExpired,
    QueuedCause,
    RoundsWithdrawn,
    StoppedInQueue,
    end_attempt,
    end_turns,
    running_turn,
)
from cloud_agent.storage.assembly import Storage
from cloud_agent_shared.sandbox_restore import CHECKPOINT_INVALID_RELEASE_REASON

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence

_TURN = ("cancel_requested", "stop_reason", "detail", "settled_outcome")

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


@pytest_asyncio.fixture(name="scene")
async def _scene(job_pool: Any) -> Any:
    async with recorder(job_pool, delays_s=_DELAYS_S) as watched:
        yield _Scene(job_pool, watched)


async def _states(scene: _Scene) -> dict[str, tuple[str, str]]:
    async with scene.pool.acquire() as conn:
        rows = await conn.fetch("SELECT id, thread_id, state FROM agent_jobs")
    return {row["id"]: (row["thread_id"], row["state"]) for row in rows}


async def _ends(scene: _Scene, end: Callable[[Any], Awaitable[Ended | None]]) -> Ended | None:
    """Run ``end`` in a transaction, and compare what it says with the rows."""
    before = await _states(scene)
    async with scene.pool.acquire() as conn, conn.transaction():
        ended = await end(conn)
    await _assert_changed(scene, before, () if ended is None else ended.turns)
    return ended


async def _assert_changed(
    scene: _Scene, before: dict[str, tuple[str, str]], turns: Sequence[ChangedTurn]
) -> None:
    said = {turn.job_id: (turn.thread_id, turn.state) for turn in turns}
    assert len(said) == len(turns)
    after = await _states(scene)
    assert said == {job_id: row for job_id, row in after.items() if row != before[job_id]}


async def _ends_queued(scene: _Scene, cause: QueuedCause) -> dict[str, str]:
    """End queued turns, compare what is said with the rows, and return the states by turn."""
    before = await _states(scene)
    async with scene.pool.acquire() as conn, conn.transaction():
        turns = await end_turns(conn, cause)
    await _assert_changed(scene, before, turns)
    return {turn.job_id: turn.state for turn in turns}


async def _two_behind(scene: _Scene) -> list[str]:
    behind = await append_follow_up(
        scene.pool, parent_job_id=scene.turn["id"], user_id="user-1", prompt="Then this."
    )
    last = await append_follow_up(
        scene.pool, parent_job_id=behind["id"], user_id="user-1", prompt="And this."
    )
    return [behind["id"], last["id"]]


def _finish(scene: _Scene, state: str, **other: Any) -> Callable[[Any], Awaitable[Ended | None]]:
    cause = {
        "job_id": scene.turn["id"],
        "attempt_id": scene.claim["attempt_id"],
        "lease_generation": scene.claim["lease_generation"],
        "state": state,
    }

    async def end(conn: Any) -> Ended | None:
        await lock_conversation_by_job(conn, job_id=scene.turn["id"])
        return await end_turns(conn, Finished(**(cause | other)))

    return end


def _expire(scene: _Scene, **other: Any) -> Callable[[Any], Awaitable[Ended | None]]:
    async def end(conn: Any) -> Ended | None:
        row = await conn.fetchrow(
            f"""
            SELECT j.id AS job_id, a.id AS attempt_id, j.thread_id, a.host_id, j.state,
                   {RUNNING_TURN_SQL}, j.current_attempt_id, m.sandbox_id,
                   m.active_attempt_id AS member_attempt_id, m.admitted_job_id,
                   m.last_settled_job_id
            FROM agent_attempts a JOIN agent_jobs j ON j.id = a.job_id
            LEFT JOIN agent_thread_sandbox_memberships m ON m.thread_id = j.thread_id
            WHERE a.id = $1
            """,
            scene.claim["attempt_id"],
        )
        read = dict(row)
        turn = running_turn({name: read.pop(name) for name in _TURN})
        known = {"turn": turn, "attempts": 1, "max_attempts": 3}
        return await end_attempt(conn, LeaseExpired(**(known | read | other)))

    return end


async def test_a_finish_names_the_turns_that_fail_with_the_chat(scene: _Scene) -> None:
    await scene.later_turn("admitted")
    behind = await _two_behind(scene)
    ended = await _ends(scene, _finish(scene, "failed"))
    assert ended is not None
    assert ended.turns[0].job_id == scene.turn["id"]
    assert {turn.job_id for turn in ended.turns} == {scene.turn["id"], *behind}
    assert ended.state == "failed"


async def test_a_finish_leaves_the_turns_behind_a_settled_one(scene: _Scene) -> None:
    await scene.later_turn("settled")
    await _two_behind(scene)
    ended = await _ends(scene, _finish(scene, "succeeded"))
    assert ended is not None
    assert [turn.job_id for turn in ended.turns] == [scene.turn["id"]]


async def test_a_refused_finish_changes_nothing(scene: _Scene) -> None:
    await scene.later_turn("settled")
    assert await _ends(scene, _finish(scene, "succeeded", lease_generation=99)) is None


@pytest.mark.parametrize("stopped", [False, True])
async def test_a_claim_handed_back_without_a_checkpoint_names_every_turn(
    scene: _Scene, stopped: bool
) -> None:
    await scene.in_checkpoint()
    scene.turn = await scene.message_behind()
    await scene.last_restore()
    behind = await _two_behind(scene)
    if stopped:
        await scene.stop()
    ended = await _ends(
        scene,
        lambda conn: end_attempt(
            conn, HandedBack(scene.claim["attempt_id"], CHECKPOINT_INVALID_RELEASE_REASON)
        ),
    )
    assert ended is not None
    assert {turn.job_id for turn in ended.turns} == {scene.turn["id"], *behind}
    assert ended.state == ("cancelled" if stopped else "failed")


async def test_a_claim_handed_back_names_its_turn(scene: _Scene) -> None:
    await scene.later_turn("reserved")
    ended = await _ends(
        scene,
        lambda conn: end_attempt(conn, HandedBack(scene.claim["attempt_id"], "sandbox_busy")),
    )
    assert ended is not None and ended.state == "queued"


async def test_an_admitted_turn_is_not_handed_back(scene: _Scene) -> None:
    await scene.later_turn("admitted")
    assert (
        await _ends(
            scene,
            lambda conn: end_attempt(conn, HandedBack(scene.claim["attempt_id"], "sandbox_busy")),
        )
        is None
    )


async def _forget_the_admission(scene: _Scene) -> None:
    """A state that no call leaves: the membership says settled, and no longer admitted."""
    async with scene.pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_thread_sandbox_memberships SET admitted_job_id = NULL, admitted_at = NULL "
            "WHERE thread_id = $1 AND last_settled_job_id = $2",
            scene.turn["thread_id"],
            scene.turn["id"],
        )


async def test_a_settled_turn_is_not_handed_back(scene: _Scene) -> None:
    await scene.later_turn("settled")
    await _forget_the_admission(scene)
    attempt = scene.claim["attempt_id"]
    assert (
        await _ends(scene, lambda conn: end_attempt(conn, HandedBack(attempt, "sandbox_busy")))
        is None
    )


async def test_a_settled_turn_does_not_run_again_when_its_lease_expires(scene: _Scene) -> None:
    await scene.later_turn("settled")
    await _forget_the_admission(scene)
    ended = await _ends(scene, _expire(scene))
    assert ended is not None and ended.state == "failed"


async def test_an_expired_lease_names_the_turns_that_fail_with_the_chat(scene: _Scene) -> None:
    await scene.later_turn("admitted")
    behind = await _two_behind(scene)
    ended = await _ends(scene, _expire(scene))
    assert ended is not None and ended.state == "failed"
    assert {turn.job_id for turn in ended.turns} == {scene.turn["id"], *behind}


async def test_a_stale_attempt_changes_no_turn_but_those_of_a_lost_chat(scene: _Scene) -> None:
    """Its turn moved on, but nobody knows what the attempt left in the sandbox."""
    await scene.later_turn("reserved")
    behind = await _two_behind(scene)
    ended = await _ends(scene, _expire(scene, current_attempt_id=None))
    assert ended is not None and ended.state is None
    assert {turn.job_id for turn in ended.turns} == set(behind)


async def test_a_message_sent_into_a_turn_without_a_checkpoint_goes_back_in_line(
    scene: _Scene,
) -> None:
    """The turn does not run again, so the message is not handed over again. The queue takes it."""
    await scene.in_checkpoint()
    scene.turn = await scene.message_behind()
    await scene.last_restore()
    await scene.send_into_the_turn()
    assert await scene.release(CHECKPOINT_INVALID_RELEASE_REASON)
    queue = scene.store.pending_messages
    assert scene.chat in await scene.store.conversation_queries.chats_to_advance(limit=50)
    await queue.settle_queue(thread_id=scene.chat)
    async with scene.pool.acquire() as conn:
        rows = await conn.fetch("SELECT state, send_now_handed_off FROM agent_pending_messages")
    assert [tuple(row) for row in rows] == [("queued", False)]


async def test_a_wakeup_that_waited_for_an_expired_turn_can_be_claimed_at_once(
    scene: _Scene,
) -> None:
    await scene.later_turn("settled")
    await scene.set_goal()
    wakeup_id, wakeups = await scene.owner_wakeup(), scene.store.goal_wakeups
    await wakeups.release_wakeup(wakeup_id=wakeup_id, waiting_job_id=scene.turn["id"])
    assert await wakeups.claim_wakeups(thread_id=scene.chat) == []
    await scene.expire()
    await scene.reap("failed")
    assert [free["id"] for free in await wakeups.claim_wakeups(thread_id=scene.chat)] == [wakeup_id]


# -- turns that wait in the queue ---------------------------------------------


async def _another_chat(scene: _Scene) -> list[str]:
    """The queued turns of a second chat. The first one stays the scene's."""
    first = scene.turn
    await scene.first_turn()
    others = [scene.turn["id"], *await _two_behind(scene)]
    scene.turn = first
    return others


@pytest.mark.parametrize("lost", [False, True])
async def test_a_stop_in_the_queue_names_the_turns_behind_it_that_cannot_run(
    scene: _Scene, lost: bool
) -> None:
    await scene.later_turn()
    behind = await _two_behind(scene)
    await _another_chat(scene)
    if lost:
        await scene.sandbox_lost()
    stopped = scene.turn["id"]
    ended = await _ends_queued(scene, StoppedInQueue(stopped, scene.chat))
    assert ended == {stopped: "cancelled"} | (dict.fromkeys(behind, "failed") if lost else {})


async def test_deleted_chats_name_their_queued_turns(scene: _Scene) -> None:
    await scene.later_turn("admitted")
    behind = await _two_behind(scene)
    await _another_chat(scene)
    ended = await _ends_queued(scene, ChatsDeleted([scene.chat]))
    assert ended == dict.fromkeys(behind, "cancelled")


async def test_ended_access_names_every_queued_turn_of_the_owner(scene: _Scene) -> None:
    await scene.later_turn("admitted")
    behind = await _two_behind(scene)
    others = await _another_chat(scene)
    assert await _ends_queued(scene, AccessEnded("user-2")) == {}
    ended = await _ends_queued(scene, AccessEnded("user-1"))
    assert ended == dict.fromkeys([*behind, *others], "cancelled")


async def test_a_withdrawn_round_is_the_only_turn_that_ends(scene: _Scene) -> None:
    await scene.goal_round()
    await _two_behind(scene)
    await _another_chat(scene)
    ended = await _ends_queued(scene, RoundsWithdrawn([scene.chat]))
    assert ended == {scene.turn["id"]: "cancelled"}


async def test_a_lost_context_names_the_queued_turns_of_its_chat(scene: _Scene) -> None:
    await scene.later_turn("admitted")
    behind = await _two_behind(scene)
    await _another_chat(scene)
    ended = await _ends_queued(scene, ContextLost(scene.chat))
    assert ended == dict.fromkeys(behind, "failed")


@pytest.mark.parametrize("scoped", [False, True])
async def test_a_context_found_lost_names_the_queued_turns_of_its_chat(
    scene: _Scene, scoped: bool
) -> None:
    await scene.later_turn("admitted")
    behind = await _two_behind(scene)
    await _another_chat(scene)
    await scene.sandbox_lost()
    cause = ContextFoundLost(scene.turn["id"]) if scoped else ContextFoundLost()
    assert await _ends_queued(scene, cause) == dict.fromkeys(behind, "failed")
    assert await _ends_queued(scene, cause) == {}


async def _return_to_checkpoint(scene: _Scene) -> str:
    """An administrator lets the lost sandbox be restored again."""
    async with scene.pool.acquire() as conn:
        group = await conn.fetchrow("SELECT * FROM agent_sandboxes WHERE id = $1", _SANDBOX)
    return await scene.store.sandbox.return_lost_to_checkpoint(
        sandbox_id=_SANDBOX,
        checkpoint_id=group["restore_checkpoint_id"],
        generation=group["generation"],
        container_id=group["container_id"],
        last_activity_at=group["last_activity_at"],
        actor_id="admin:operator",
        admin_ip="127.0.0.1",
    )


async def test_a_chat_that_can_go_on_again_by_the_time_it_is_locked_keeps_its_turns(
    scene: _Scene,
) -> None:
    """The sweep has chosen the chat as an administrator returns its sandbox to its checkpoint."""
    await scene.in_checkpoint()
    scene.turn = await scene.message_behind()
    await scene.set_goal()
    # The first claim leaves the sandbox without its old container.
    await scene.take()
    assert await scene.release("sandbox_busy", 0)
    await scene.sandbox_lost()
    held = HeldPool(scene.pool, "FOR NO KEY UPDATE SKIP LOCKED")
    sweep = asyncio.create_task(Storage(held).attempt_commands.sweep_queued_follow_ups())
    try:
        await asyncio.wait_for(held.reached.wait(), timeout=10)
        assert await _return_to_checkpoint(scene) == "accepted"
    finally:
        held.go_on.set()
        await asyncio.wait_for(sweep, timeout=10)
    assert (await scene.goal())["state"] == "active"
    await scene.take()
