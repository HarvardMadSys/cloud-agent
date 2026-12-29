"""Row revisions and the triggers that push owners' changes, against Postgres.

Both a missing and an extra notification are asserted. Negative answers are
exact: Postgres delivers notifications in commit order, so if a sentinel sent
afterwards is the next one heard, nothing was sent before it.
"""

from __future__ import annotations

import asyncio
import itertools
import json
from typing import TYPE_CHECKING
from urllib.parse import quote

import asyncpg
import pytest
from tests.support.agent_jobs import (
    SHARED_HOST_CAPABILITIES,
    claim_job as _claim,
    create_job as _create_job,
)
from tests.support.db import db_config

from cloud_agent.api import changes
from cloud_agent.api._job_views import mid_turn_input_supported
from cloud_agent.domain.execution import ReportedEvent
from cloud_agent.domain.goals import GoalAction
from cloud_agent.domain.pending_messages import QUEUE_PAUSED_STOPPED
from cloud_agent.schemas.goals import GoalInput
from cloud_agent.storage._sql.goals import PAUSE_GOALS_SQL
from cloud_agent.workers.notifications import listen
from cloud_agent.workers.owner_change_signal import OwnerChangeSignal
from cloud_agent_shared.shared_protocol import mid_turn_input_capability

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_SENTINEL = "sentinel"

#: What a tab leaves out when it compares two pushes of one conversation
#: (``onlyActivityMoved`` in the web app's ``agentPush.ts``).
_ACTIVITY_FIELDS = frozenset({"revision", "updated_at"})


class Heard:
    """A connection listening on the channel, and what it has heard so far."""

    def __init__(self, connection: asyncpg.Connection) -> None:
        self.connection = connection
        self.payloads: asyncio.Queue[str] = asyncio.Queue()

    async def next(self) -> dict | str:
        payload = await asyncio.wait_for(self.payloads.get(), 30)
        return payload if payload == _SENTINEL else json.loads(payload)

    async def quiet(self, pool) -> bool:
        """True when nothing was notified before a sentinel sent now."""
        async with pool.acquire() as conn:
            await conn.execute("SELECT pg_notify($1, $2)", OwnerChangeSignal.channel, _SENTINEL)
        return await self.next() == _SENTINEL


async def _listen() -> Heard:
    heard = Heard(await asyncpg.connect(**db_config()))
    await heard.connection.add_listener(
        OwnerChangeSignal.channel,
        lambda _c, _pid, _channel, payload: heard.payloads.put_nowait(payload),
    )
    return heard


async def _revisions(pool, job_id: str) -> tuple[int, int]:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT j.revision AS job, t.revision AS thread FROM agent_jobs j "
            "JOIN agent_threads t ON t.id = j.thread_id WHERE j.id = $1",
            job_id,
        )
    return row["job"], row["thread"]


async def test_changes_raise_the_revision_and_notify_the_owner(job_store, job_pool):
    heard = await _listen()
    try:
        job = await _create_job(job_store)
        user, thread = job["user_id"], job["thread_id"]
        created = [await heard.next(), await heard.next()]
        assert sorted(created, key=str) == sorted(
            [
                {"user": user, "kind": "thread", "id": thread},
                {"user": user, "kind": "job", "id": job["id"]},
            ],
            key=str,
        ), "a new conversation and its first turn"
        assert await heard.quiet(job_pool)
        assert await _revisions(job_pool, job["id"]) == (0, 0)

        claim = await _claim(job_store, worker_id="w1", lease_ttl_seconds=60)
        assert claim is not None
        assert await heard.next() == {"user": user, "kind": "job", "id": job["id"]}
        job_revision, thread_revision = await _revisions(job_pool, job["id"])
        assert job_revision > 0

        assert await job_store.conversation_commands.set_thread_title(
            job_id=job["id"], user_id=user, title="A better title"
        )
        assert await heard.next() == {"user": user, "kind": "thread", "id": thread}
        assert await heard.quiet(job_pool)
        assert (await _revisions(job_pool, job["id"]))[1] > thread_revision

        # Rewriting a row to the values it already has changes nothing.
        before = await _revisions(job_pool, job["id"])
        async with job_pool.acquire() as conn:
            await conn.execute("UPDATE agent_jobs SET state = state")
            await conn.execute("UPDATE agent_threads SET title = title")
        assert await heard.quiet(job_pool), "no change, no notification"
        assert await _revisions(job_pool, job["id"]) == before, "no change, no new revision"

        # A row that is removed is reported too, so a tab can drop it.
        queued = await _create_job(job_store, task_prompt="a second chat")
        await heard.next()
        await heard.next()
        async with job_pool.acquire() as conn, conn.transaction():
            await conn.execute("DELETE FROM agent_thread_messages WHERE job_id = $1", queued["id"])
            await conn.execute("DELETE FROM agent_jobs WHERE id = $1", queued["id"])
        assert await heard.next() == {"user": user, "kind": "job", "id": queued["id"]}
    finally:
        await heard.connection.close()


async def test_the_owner_reads_current_values_and_only_their_own(job_store):
    job = await _create_job(job_store)
    other = await _create_job(job_store, user_id="user-2")
    await job_store.conversation_commands.set_thread_title(
        job_id=job["id"], user_id=job["user_id"], title="Renamed"
    )

    rows = await job_store.conversation_queries.owner_changes(
        user_id=job["user_id"],
        job_ids=[job["id"], other["id"]],
        thread_ids=[job["thread_id"], other["thread_id"]],
    )

    assert [row["id"] for row in rows["jobs"]] == [job["id"]]
    assert rows["jobs"][0]["state"] == "queued"
    assert rows["jobs"][0]["conversation_state"] == "queued"
    assert [row["id"] for row in rows["threads"]] == [job["thread_id"]]
    assert rows["threads"][0]["title"] == "Renamed"
    assert rows["threads"][0]["revision"] > 0

    read = await job_store.conversation_queries.get_job(job["id"])
    assert read is not None
    assert read["thread_revision"] == rows["threads"][0]["revision"]
    assert read["revision"] == rows["jobs"][0]["revision"]


async def _pushed(store, user: str, thread: str) -> dict:
    """The conversation as its owner's change stream would push it now."""
    rows = await store.conversation_queries.owner_changes(
        user_id=user, job_ids=[], thread_ids=[thread]
    )
    return changes._thread(rows["threads"][0])


def _beyond_activity(shown: dict, pushed: dict) -> set[str]:
    """The fields of a conversation's push, besides its activity time, that moved."""
    return {
        field
        for field in shown.keys() | pushed.keys()
        if field not in _ACTIVITY_FIELDS and shown.get(field) != pushed.get(field)
    }


async def _running_turn(store) -> tuple[str, str, Callable[[], Awaitable[None]]]:
    """A claimed turn's owner and conversation, and a call that stores one answer in it."""
    job = await _create_job(store)
    claim = await _claim(store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None
    fence = {"attempt_id": claim["attempt_id"], "lease_generation": claim["lease_generation"]}
    sequence = itertools.count(1)

    async def answer() -> None:
        assert await store.attempt_commands.append_events(
            **fence, events=[ReportedEvent("message", {"text": "Still working"}, next(sequence))]
        )

    return job["user_id"], job["thread_id"], answer


async def test_a_goal_write_is_pushed_as_more_than_a_stored_answer(job_store, job_pool):
    """A tab reads nothing for a push that moved only the activity time.

    That is what each stored answer pushes. Every goal write moves
    ``updated_at`` too, so its push must show something an answer's does not.
    """
    user, thread, answer = await _running_turn(job_store)

    async def goal_revision() -> int:
        state = await job_store.goals.get_thread_goal_state(user_id=user, thread_id=thread)
        return int(state["revision"])

    async def platform_pause() -> None:
        # The statement the archive, the stall sweep, a lost context, a deleted
        # conversation and a revoked owner pause a goal with.
        async with job_pool.acquire() as conn:
            assert await conn.fetchval(
                PAUSE_GOALS_SQL, [thread], "context_lost", "the conversation's session is gone"
            )

    async def resume() -> None:
        assert await job_store.goals.resume_goal(
            thread_id=thread, user_id=user, revision=await goal_revision()
        )

    async def set_goal(objective: str, **bound: int) -> None:
        assert await job_store.goals.set_goal(
            thread_id=thread, user_id=user, goal=GoalInput(objective=objective, **bound)
        )

    async def owner_pause() -> None:
        assert await job_store.goals.pause_goal(
            thread_id=thread, revision=await goal_revision(), reason="user"
        )

    async def decision_pause() -> None:
        assert await job_store.goals.apply_action(
            thread_id=thread,
            revision=await goal_revision(),
            action=GoalAction(kind="pause", reason="needs_input", message="Which database?"),
        )

    async def clear() -> None:
        assert await job_store.goals.clear_goal(thread_id=thread, user_id=user)

    writes = [
        ("an answer", answer),
        ("the first goal", lambda: set_goal("Make the tests pass")),
        ("an answer under the goal", answer),
        ("a new objective", lambda: set_goal("Make the build pass")),
        ("a bound and nothing else", lambda: set_goal("Make the build pass", max_rounds=5)),
        ("the owner's pause", owner_pause),
        ("the owner's resume", resume),
        ("a platform pause", platform_pause),
        ("the resume after it", resume),
        ("the decision's pause", decision_pause),
        ("the clear", clear),
    ]
    for name, write in writes:
        shown = await _pushed(job_store, user, thread)
        await write()
        pushed = await _pushed(job_store, user, thread)
        assert pushed["updated_at"] != shown["updated_at"], f"{name} moves the activity time"
        assert pushed["revision"] == shown["revision"] + 1, f"{name} is one write"
        if name.startswith("an answer"):
            assert not _beyond_activity(shown, pushed), f"{name} moves the activity time only"
        else:
            assert _beyond_activity(shown, pushed), f"{name} is pushed as a stored answer"


async def test_the_queue_resumed_while_a_turn_runs_shows_only_in_the_revision(job_store, job_pool):
    """Resuming the queue while a turn runs writes only the conversation's pause.

    No hint is sent: a tab reads its queue for a push whose revision moved
    while the activity time stayed.
    """
    user, thread, answer = await _running_turn(job_store)
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_threads SET queue_paused_reason = $2 WHERE id = $1",
            thread,
            QUEUE_PAUSED_STOPPED,
        )
    shown = await _pushed(job_store, user, thread)

    resumed = await job_store.pending_messages.resume_queue(thread_id=thread, user_id=user)
    assert resumed == {"queue_paused_reason": None}
    alone = await _pushed(job_store, user, thread)
    assert alone["revision"] == shown["revision"] + 1
    assert alone["updated_at"] == shown["updated_at"], "a resume keeps the activity time"
    assert not _beyond_activity(shown, alone), "a resume moves nothing else the push shows"

    await answer()
    merged = await _pushed(job_store, user, thread)
    assert merged["updated_at"] != shown["updated_at"]
    assert not _beyond_activity(shown, merged)
    assert merged["revision"] == shown["revision"] + 2, "only the revision tells it apart"


async def test_a_first_turn_that_can_take_a_message_wakes_its_queue(job_store, job_pool):
    """A new conversation's turn can take a waiting message once its sandbox is reserved.

    That is seconds after the claim, whose push a tab reads the queue for. No row a trigger
    watches changes then, so without a hint an open tab keeps the answer it read too early.
    """
    job = await _create_job(job_store)
    claim = await _claim(job_store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None
    await job_store.host_pool.record_host_heartbeat(
        host="runner-a",
        capabilities=[*SHARED_HOST_CAPABILITIES, mid_turn_input_capability("claude-code")],
        sandbox_image_digest="sha256:shared-image",
    )

    async def takes_a_message() -> bool:
        read = await job_store.conversation_queries.get_job(job["id"])
        assert read is not None and read["state"] == "running"
        return mid_turn_input_supported(read)

    assert not await takes_a_message(), "the turn runs, but has no sandbox yet"
    heard = await _listen()
    try:
        assert await job_store.sandbox.reserve_thread_sandbox(
            thread_id=job["thread_id"],
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"],
            host="runner-a",
            sandbox_id="asbx_first",
            container_name="chat-first",
            runtime_id="claude-code",
            runtime_version=claim["runtime_version"],
            sandbox_image_digest=claim["sandbox_image_digest"],
            execution_profile=job["execution_profile"],
        )
        assert await takes_a_message()
        assert await heard.next() == {
            "user": job["user_id"],
            "kind": "queue",
            "id": job["thread_id"],
        }
        assert await heard.quiet(job_pool)
    finally:
        await heard.connection.close()


async def test_a_change_reaches_the_owners_subscription_through_the_shared_listener(job_store):
    config = db_config()
    dsn = (
        f"postgresql://{quote(str(config['user']), safe='')}:"
        f"{quote(str(config['password']), safe='')}@{config['host']}:{config['port']}/"
        f"{config['database']}"
    )
    job = await _create_job(job_store)
    signal = OwnerChangeSignal()
    listener = asyncio.create_task(listen(dsn, (signal,)))
    try:
        with signal.subscribe(job["user_id"]) as subscription:
            # The listener resets every subscription once it is listening.
            assert await subscription.wait(10)
            assert subscription.take().resync and signal.listening

            await job_store.conversation_commands.set_thread_title(
                job_id=job["id"], user_id=job["user_id"], title="Pushed"
            )

            assert await subscription.wait(5)
            assert subscription.take().threads == {job["thread_id"]}
    finally:
        listener.cancel()
        with pytest.raises(asyncio.CancelledError):
            await listener
