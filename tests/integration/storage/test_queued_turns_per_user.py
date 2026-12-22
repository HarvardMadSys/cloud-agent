"""The store holds an owner to the limit on queued turns, also when submissions race.

What an owner, a waiting message and a goal see of the limit is in
``tests/integration/servers/test_pending_message_queue.py``.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import pytest
from tests.support.agent_jobs import create_job
from tests.support.owners import FakeOwners

from cloud_agent import settings
from cloud_agent.application.pending_messages import QueueSweep, settle_waiting_queues
from cloud_agent.domain.queued_turns import QueuedTurnLimitReached
from cloud_agent.goals.controller import run_goal_wakeups
from cloud_agent.schemas.goals import GoalInput
from cloud_agent.storage.repositories import conversation_commands

if TYPE_CHECKING:
    from collections.abc import Coroutine
    from typing import Any

    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_OWNER_LOCK = "SELECT pg_advisory_xact_lock(hashtextextended('agent-queued-turns:' || $1, 0))"
_WAITING = (
    "SELECT count(DISTINCT pid) FROM pg_locks JOIN pg_stat_activity USING (pid) "
    "WHERE NOT granted AND datname = current_database()"
)


@pytest.fixture
def limit_queued_turns(monkeypatch):
    """Save ``turns.max_queued_per_user``, for the passes that read it."""
    read = settings.get_setting

    def save(limit: int) -> None:
        def get_setting(key: str, fallback: Any = None) -> Any:
            return limit if key == "turns.max_queued_per_user" else read(key, fallback)

        monkeypatch.setattr(settings, "get_setting", get_setting)

    return save


async def _queued(pool, user_id: str = "user-1") -> int:
    return await pool.fetchval(
        "SELECT count(*) FROM agent_jobs WHERE user_id = $1 AND state = 'queued'", user_id
    )


async def _set_state(pool, job: dict, state: str) -> None:
    await pool.execute("UPDATE agent_jobs SET state = $2 WHERE id = $1", job["id"], state)


async def _waiting(gate) -> int:
    """How many connections wait for a lock now.

    A transaction keeps its first answer from ``pg_stat_activity``, and so would
    never see a connection opened after it.
    """
    await gate.execute("SELECT pg_stat_clear_snapshot()")
    return await gate.fetchval(_WAITING)


async def _submit_together(pool, *submissions: Coroutine[Any, Any, Any]) -> list[Any]:
    """Run the submissions from the moment every one of them waits; their results or errors.

    They wait for the owner's lock, which the test holds until then. New tasks
    of one owner also wait for each other before it, at the environment lock.
    """
    async with pool.acquire() as gate, gate.transaction():
        await gate.execute(_OWNER_LOCK, "user-1")
        tasks = [asyncio.create_task(submission) for submission in submissions]
        async with asyncio.timeout(30):
            while await _waiting(gate) < len(tasks):
                await asyncio.sleep(0.01)
    async with asyncio.timeout(30):
        return await asyncio.gather(*tasks, return_exceptions=True)


async def _goal_round(pool, store: Storage, *, limit: int) -> Coroutine[Any, Any, Any]:
    """The first automatic round of a new idle chat, ready to be created."""
    job = await create_job(store)
    await pool.execute(
        "UPDATE agent_jobs SET state = 'succeeded', native_turn_no = 1 WHERE id = $1", job["id"]
    )
    goal = await store.goals.set_goal(
        thread_id=job["thread_id"], user_id=job["user_id"], goal=GoalInput(objective="ship it")
    )
    assert goal is not None

    async def create() -> Any:
        async with store.goal_wakeups.transaction() as conn:
            return await store.conversation_commands.create_goal_round(
                conn=conn,
                thread_id=job["thread_id"],
                goal_id=goal["goal_id"],
                revision=goal["revision"],
                round_number=1,
                prompt='<goal_round kind="work" round="1">',
                client_request_id=f"goal-round:{job['id']}",
                client_request_fingerprint="goal-round:work:1",
                max_queued_turns_per_user=limit,
            )

    return create()


async def test_the_limit_counts_only_the_owners_queued_turns(job_pool, job_store: Storage):
    first = await create_job(job_store, max_queued_turns_per_user=2)
    await create_job(job_store, max_queued_turns_per_user=2)
    with pytest.raises(QueuedTurnLimitReached):
        await create_job(job_store, max_queued_turns_per_user=2)

    # Another owner's turns are their own.
    await create_job(job_store, user_id="user-2", max_queued_turns_per_user=1)
    # A turn that started makes room.
    await _set_state(job_pool, first, "running")
    await create_job(job_store, max_queued_turns_per_user=2)
    assert await _queued(job_pool) == 2


async def test_a_refused_task_leaves_nothing_behind(job_pool, job_store: Storage):
    await create_job(job_store)
    count = "SELECT (SELECT count(*) FROM agent_threads), (SELECT count(*) FROM agent_jobs)"
    before = await job_pool.fetchrow(count)

    with pytest.raises(QueuedTurnLimitReached):
        await create_job(job_store, max_queued_turns_per_user=1)

    assert await job_pool.fetchrow(count) == before


async def test_zero_sets_no_limit(job_pool, job_store: Storage):
    async with job_pool.acquire() as holder, holder.transaction():
        # Not even the owner's lock is asked for.
        await holder.execute(_OWNER_LOCK, "user-1")
        async with asyncio.timeout(10):
            for _ in range(5):
                await create_job(job_store, max_queued_turns_per_user=0)
    assert await _queued(job_pool) == 5


async def test_a_lowered_limit_removes_nothing_and_admits_nothing(job_pool, job_store: Storage):
    for _ in range(3):
        await create_job(job_store)
    with pytest.raises(QueuedTurnLimitReached):
        await create_job(job_store, max_queued_turns_per_user=1)
    assert await _queued(job_pool) == 3


async def test_simultaneous_submissions_never_pass_the_limit(job_pool, job_store: Storage):
    """Chats that share no row but the owner's lock compete for two places."""
    rounds = [await _goal_round(job_pool, job_store, limit=2) for _ in range(2)]

    results = await _submit_together(
        job_pool, *rounds, create_job(job_store, max_queued_turns_per_user=2)
    )

    assert sorted(type(result).__name__ for result in results) == [
        "QueuedTurnLimitReached",
        "dict",
        "dict",
    ]
    assert await _queued(job_pool) == 2


async def test_two_sends_of_one_key_both_get_the_turn_that_took_the_last_place(
    job_pool, job_store: Storage
):
    submission = {
        "client_request_id": "one-key",
        "client_request_fingerprint": "one-body",
        "max_queued_turns_per_user": 1,
    }
    first, second = await _submit_together(
        job_pool, *(create_job(job_store, **submission) for _ in range(2))
    )

    assert first["id"] == second["id"]
    assert await _queued(job_pool) == 1


async def _goal_chats(pool, store: Storage, count: int, user_id: str) -> list[str]:
    """Idle chats, oldest first, whose goal's next round is due."""
    threads = []
    for _ in range(count):
        # A temporary workspace: no repository to check before a round.
        job = await create_job(store, user_id=user_id, repo=None)
        await pool.execute(
            "UPDATE agent_jobs SET state = 'succeeded', native_turn_no = 1 WHERE id = $1",
            job["id"],
        )
        assert await store.goals.set_goal(
            thread_id=job["thread_id"], user_id=user_id, goal=GoalInput(objective="ship it")
        )
        threads.append(job["thread_id"])
    return threads


async def _with_round(pool, user_id: str) -> list[str]:
    """The owner's chats that have an automatic round, in the order it was made."""
    rows = await pool.fetch(
        "SELECT thread_id FROM agent_jobs WHERE user_id = $1 AND turn_source = 'goal' "
        "ORDER BY created_at",
        user_id,
    )
    return [row["thread_id"] for row in rows]


@pytest.mark.parametrize("room", [0, 1])
@pytest.mark.parametrize("blocked", [8, 100])
async def test_blocked_goals_do_not_delay_another_owners_goal(
    job_pool, job_store: Storage, limit_queued_turns, blocked: int, room: int
):
    await create_job(job_store, user_id="blocked")
    waiting = await _goal_chats(job_pool, job_store, blocked, "blocked")
    [newer] = await _goal_chats(job_pool, job_store, 1, "other")
    limit_queued_turns(1 + room)

    await run_goal_wakeups(store=job_store, owners=FakeOwners())

    assert await _with_round(job_pool, "other") == [newer]
    # The owner's own goals use the room there is, the longest waiting first.
    assert await _with_round(job_pool, "blocked") == waiting[:room]


async def test_goals_continue_oldest_first_as_their_owners_turns_start(
    job_pool, job_store: Storage, limit_queued_turns
):
    waiting = await _goal_chats(job_pool, job_store, 10, "blocked")
    limit_queued_turns(1)

    for _ in waiting:
        await run_goal_wakeups(store=job_store, owners=FakeOwners())
        await job_pool.execute("UPDATE agent_jobs SET state = 'running' WHERE state = 'queued'")

    assert await _with_round(job_pool, "blocked") == waiting


async def test_queues_at_the_limit_do_not_delay_another_owners_queue(
    job_pool, job_store: Storage, limit_queued_turns, monkeypatch
):
    jobs = [await create_job(job_store, user_id="blocked") for _ in range(60)]
    # The other owner's chat is the last one a pass over all of them reaches.
    monkeypatch.setattr(conversation_commands, "new_thread_id", lambda: "athr_zz")
    jobs.append(await create_job(job_store, user_id="other"))
    monkeypatch.undo()
    # Every turn has ended and been seen: all that is left is to send the message.
    await job_pool.execute("UPDATE agent_jobs SET state = 'failed'")
    await job_pool.execute(
        "UPDATE agent_threads t SET queue_settled_job_id = j.id FROM agent_jobs j "
        "WHERE j.thread_id = t.id"
    )
    await job_pool.executemany(
        "INSERT INTO agent_pending_messages (id, thread_id, user_id, state, prompt) "
        "VALUES ($1, $1, $2, 'queued', 'waiting')",
        [(job["thread_id"], job["user_id"]) for job in jobs],
    )
    await create_job(job_store, user_id="blocked")
    limit_queued_turns(1)
    owners = FakeOwners()

    await settle_waiting_queues(job_store, owners=owners, github_app=None, sweep=QueueSweep())

    # Checking a message starts with its owner's access.
    assert owners.asked == ["other"]
