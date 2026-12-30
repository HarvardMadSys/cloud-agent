"""Which chats the periodic sweep is given to look at."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from tests.support.agent_jobs import create_job
from tests.support.goal_wakeups import arm_test_wakeup

if TYPE_CHECKING:
    import asyncpg

    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


class _Chats:
    """Chats whose first turn has ended and been seen, so that nothing is due in them."""

    def __init__(self, store: Storage, pool: asyncpg.Pool) -> None:
        self.store = store
        self.pool = pool

    async def idle(self, *, owner: str = "owner") -> dict[str, Any]:
        job = await create_job(self.store, user_id=owner)
        await self.pool.execute(
            "UPDATE agent_jobs SET state = 'succeeded', native_turn_no = 1 WHERE id = $1", job["id"]
        )
        await self.pool.execute(
            "UPDATE agent_threads SET queue_settled_job_id = $2 WHERE id = $1",
            job["thread_id"],
            job["id"],
        )
        return job

    async def send(self, job: dict[str, Any], *, state: str = "queued") -> None:
        await self.pool.execute(
            "INSERT INTO agent_pending_messages (id, thread_id, user_id, state, prompt) "
            "VALUES ($1 || '-' || $3, $1, $2, $3, 'go on')",
            job["thread_id"],
            job["user_id"],
            state,
        )

    async def with_message(self, **chat: str) -> str:
        job = await self.idle(**chat)
        await self.send(job)
        return job["thread_id"]

    async def with_goal(self, **chat: str) -> str:
        job = await self.idle(**chat)
        await arm_test_wakeup(self.pool, job=job)
        return job["thread_id"]

    async def due(self, **options: Any) -> list[str]:
        return await self.store.conversation_queries.chats_to_advance(**{"limit": 50} | options)


@pytest.fixture
def chats(job_store: Storage, job_pool: asyncpg.Pool) -> _Chats:
    return _Chats(job_store, job_pool)


@pytest.mark.parametrize("per_owner", [0, 100])
async def test_the_chats_come_in_the_order_of_their_ids_page_by_page(
    chats: _Chats, per_owner: int
) -> None:
    both = await chats.idle()
    await chats.send(both)
    for number in range(2):
        await arm_test_wakeup(chats.pool, job=both, trigger_ref=f"event:{number}")
    await chats.idle()
    due = [both["thread_id"]]
    for _ in range(2):
        due += [await chats.with_message(), await chats.with_goal()]
    due.sort()

    async def page(after: str | None) -> list[str]:
        return await chats.due(limit=2, after=after, max_queued_turns_per_user=per_owner)

    assert await page(None) == due[:2]
    assert await page(due[1]) == due[2:4]
    assert await page(due[3]) == due[4:]
    assert await page(due[4]) == []


_WAKEUP = "UPDATE agent_goal_wakeups SET {} WHERE thread_id = $1"
_MESSAGE = "UPDATE agent_pending_messages SET {} WHERE thread_id = $1"
_CHAT = "UPDATE agent_threads SET {} WHERE id = $1"
_TURN = "UPDATE agent_jobs SET {} WHERE thread_id = $1"

#: What is written about a chat with a due wakeup, and whether it is still due then.
_GOALS = {
    "judged": (_WAKEUP.format("state = 'processed'"), False),
    "behind a turn": (_WAKEUP.format("waiting_job_id = 'ajob_1'"), False),
    "to be tried later": (_WAKEUP.format("not_before = NOW() + INTERVAL '1 minute'"), False),
    "claimed": (_WAKEUP.format("lease_expires_at = NOW() + INTERVAL '1 minute'"), False),
    "claimed by a process that stopped": (
        _WAKEUP.format("lease_expires_at = NOW() - INTERVAL '1 second'"),
        True,
    ),
    # It is looked at, and then waits for the turn.
    "a turn runs": (_TURN.format("state = 'running'"), True),
}

#: The same for a chat with a message.
_MESSAGES = {
    "a turn runs": (_TURN.format("state = 'running'"), False),
    "a turn is queued": (_TURN.format("state = 'queued'"), False),
    "deleted": (_CHAT.format("deleted_at = NOW()"), False),
    "archived": (_CHAT.format("archived_at = NOW()"), False),
    "paused": (_CHAT.format("queue_paused_reason = 'stopped'"), False),
    "held": (_MESSAGE.format("state = 'held'"), False),
    "paused before the last ending": (
        _CHAT.format("queue_paused_reason = 'stopped', queue_settled_job_id = NULL"),
        True,
    ),
    "archived before the last ending": (
        _CHAT.format("archived_at = NOW(), queue_settled_job_id = NULL"),
        True,
    ),
    "on its way into a turn that ended": (_MESSAGE.format("state = 'sending'"), True),
}


@pytest.mark.parametrize("per_owner", [0, 100])
@pytest.mark.parametrize("case", _GOALS)
async def test_a_goal_is_due_while_its_wakeup_can_be_claimed(
    chats: _Chats, case: str, per_owner: int
) -> None:
    change, due = _GOALS[case]
    chat = await chats.with_goal()
    await chats.pool.execute(change, chat)

    assert await chats.due(max_queued_turns_per_user=per_owner) == ([chat] if due else [])


@pytest.mark.parametrize("per_owner", [0, 100])
@pytest.mark.parametrize("case", _MESSAGES)
async def test_messages_are_due_while_one_can_go_or_an_ending_was_not_seen(
    chats: _Chats, case: str, per_owner: int
) -> None:
    change, due = _MESSAGES[case]
    chat = await chats.with_message()
    await chats.pool.execute(change, chat)

    assert await chats.due(max_queued_turns_per_user=per_owner) == ([chat] if due else [])


async def test_a_chat_that_can_only_start_a_turn_waits_until_its_owner_has_room(
    chats: _Chats,
) -> None:
    waiting = [await chats.with_message(owner="full"), await chats.with_goal(owner="full")]
    unseen = await chats.with_message(owner="full")
    await chats.pool.execute(_CHAT.format("queue_settled_job_id = NULL"), unseen)
    others = [await chats.with_message(owner="other"), await chats.with_goal(owner="other")]
    for _ in range(2):
        await create_job(chats.store, user_id="full")

    assert await chats.due(max_queued_turns_per_user=2) == sorted([unseen, *others])
    assert await chats.due(max_queued_turns_per_user=3) == sorted([unseen, *others, *waiting])


async def test_of_an_owners_goals_only_as_many_are_named_as_have_room(chats: _Chats) -> None:
    """The longest due, wherever they stand among the ids. A chat counts once."""
    goals = [await chats.with_goal() for _ in range(6)]
    longest = [goals[4], goals[1], goals[3]]
    for minutes, chat in enumerate(reversed(longest), 1):
        await chats.pool.execute(
            "UPDATE agent_goal_wakeups SET not_before = NOW() - make_interval(mins => $2) "
            "WHERE thread_id = $1",
            chat,
            minutes,
        )
    await arm_test_wakeup(chats.pool, job={"thread_id": longest[0]}, trigger_ref="another")
    await create_job(chats.store, user_id="owner")

    assert await chats.due(max_queued_turns_per_user=3) == sorted(longest[:2])
    assert await chats.due(max_queued_turns_per_user=4) == sorted(longest)


async def test_every_page_names_the_same_goals_of_an_owner_as_the_longest_due(
    chats: _Chats,
) -> None:
    goals = sorted([await chats.with_goal() for _ in range(3)])
    await chats.pool.execute(
        "UPDATE agent_goal_wakeups SET not_before = NOW() - INTERVAL '1 minute' "
        "WHERE thread_id = $1",
        goals[0],
    )

    async def page(after: str | None) -> list[str]:
        return await chats.due(after=after, max_queued_turns_per_user=1)

    assert await page(None) == [goals[0]]
    assert await page(goals[0]) == []


async def test_a_page_holds_at_least_one_chat(chats: _Chats) -> None:
    with pytest.raises(ValueError, match="limit must be at least 1"):
        await chats.due(limit=0)
