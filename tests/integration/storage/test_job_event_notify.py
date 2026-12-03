"""Waking an owner's event streams and change streams, against Postgres.

A job's change of state is notified on ``agent_job_events`` by a trigger, as
the transaction commits (migration ``0030``). A stored event is not (``0130``):
the transaction that stores it notifies nothing, so it commits without
Postgres's notify lock. Once it has committed, the store wakes the job's
streams in its own process at once, and the listening connection of that
process sends the other processes one notification per job on the same
channel. A model call's usage reaches the owner's change streams the same way.

A missing wake-up costs a stream its backstop wait; an extra one costs it a
read. So both directions are asserted. Negative answers are made exact with a
sentinel: Postgres delivers notifications in commit order, so if the sentinel
sent afterwards is the next one heard, nothing was sent before it.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any
from urllib.parse import quote

import asyncpg
import pytest
from tests.support.agent_jobs import (
    claim_job as _claim,
    create_job as _create_job,
    expire_attempt as _expire_attempt,
)
from tests.support.change_wakes import RecordedWakes
from tests.support.db import db_config
from tests.support.migrations import apply_migrations, downgrade_to
from tests.support.observers import held_notifications

from cloud_agent.ports.change_wakes import (
    JOB_EVENTS_CHANNEL,
    OWNER_CHANGES_CHANNEL,
    OwnerChange,
)
from cloud_agent.storage.assembly import Storage
from cloud_agent.workers.change_wakes import NotifyOutbox, ProcessWakes
from cloud_agent.workers.job_event_signal import CHANNEL, JobEventSignal
from cloud_agent.workers.notifications import listen
from cloud_agent.workers.owner_change_signal import OwnerChangeSignal

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_SENTINEL = "sentinel"
#: A model call's usage on an event that writes nothing else an owner sees.
_TOOL_CALL = ("tool_use", {"name": "ls", "usage": {"input_tokens": 3, "output_tokens": 1}})
#: The main agent's answer: the transcript mirror moves its conversation's
#: ``updated_at``, which the conversation's owner trigger would notify from
#: inside the upload (migration ``0139``).
_ANSWER = ("message", {"text": "The fixture's clock is the culprit."})


class Heard:
    """A connection listening on the channel, and what it has heard so far."""

    def __init__(self, connection: asyncpg.Connection) -> None:
        self.connection = connection
        self.payloads: asyncio.Queue[str] = asyncio.Queue()

    async def next(self) -> str:
        return await asyncio.wait_for(self.payloads.get(), 5)


async def _listen(channel: str = CHANNEL) -> Heard:
    heard = Heard(await asyncpg.connect(**db_config()))
    await heard.connection.add_listener(
        channel, lambda _c, _pid, _channel, payload: heard.payloads.put_nowait(payload)
    )
    return heard


async def _nothing_heard_since(heard: Heard, pool, channel: str = CHANNEL) -> bool:
    async with pool.acquire() as conn:
        await conn.execute("SELECT pg_notify($1, $2)", channel, _SENTINEL)
    return await heard.next() == _SENTINEL


def _dsn() -> str:
    config = db_config()
    return (
        f"postgresql://{quote(str(config['user']), safe='')}:"
        f"{quote(str(config['password']), safe='')}@{config['host']}:{config['port']}/"
        f"{config['database']}"
    )


class HeardJobs(JobEventSignal):
    """A process's job event signal, recording each job it was told of."""

    def __init__(self) -> None:
        super().__init__()
        self.heard: list[str] = []

    def notified(self, payload: str) -> None:
        self.heard.append(payload)
        super().notified(payload)


class HeardOwners(OwnerChangeSignal):
    """A process's owner change signal, recording each change it was told of."""

    def __init__(self) -> None:
        super().__init__()
        self.heard: list[tuple[str, str, str]] = []

    def changed(self, user_id: str, kind: str, row_id: str) -> None:
        self.heard.append((user_id, kind, row_id))
        super().changed(user_id, kind, row_id)


async def _until(predicate: Any) -> None:
    for _ in range(500):
        if predicate():
            return
        await asyncio.sleep(0.01)
    pytest.fail("never got there")


async def _sentinels(pool, number: int) -> tuple[str, tuple[str, str, str]]:
    """Notify both channels with sentinels: what was sent before them was heard first."""
    job_sentinel = f"{_SENTINEL}-{number}"
    owner_sentinel = (_SENTINEL, "job", job_sentinel)
    async with pool.acquire() as conn:
        await conn.execute("SELECT pg_notify($1, $2)", JOB_EVENTS_CHANNEL, job_sentinel)
        await conn.execute(
            "SELECT pg_notify($1, $2)",
            OWNER_CHANGES_CHANNEL,
            json.dumps(dict(zip(("user", "kind", "id"), owner_sentinel, strict=True))),
        )
    return job_sentinel, owner_sentinel


async def test_state_changes_notify_at_commit_and_stored_events_after_it(job_store, job_pool):
    """A store with no process notifier tells every listener of an event after the commit."""
    job = await _create_job(job_store)
    heard = await _listen()
    try:
        claim = await _claim(job_store, worker_id="w1", lease_ttl_seconds=60)
        assert claim is not None and claim["id"] == job["id"]
        assert await heard.next() == job["id"], "queued to running is a change of state"
        assert await _nothing_heard_since(heard, job_pool)

        assert await job_store.attempt_commands.append_event(
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"],
            event_type="message",
            payload={"text": "hello"},
        )
        assert await heard.next() == job["id"], "a stored event"
        assert await _nothing_heard_since(heard, job_pool)

        # A batch is one transaction, so one notification.
        assert await job_store.attempt_commands.append_events(
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"],
            events=[("message", {"text": "one"}, 1), ("tool_use", {"name": "ls"}, 2)],
        )
        assert await heard.next() == job["id"]
        assert await _nothing_heard_since(heard, job_pool), "one notification per transaction"

        # An event row by itself notifies nobody: the writer does, after it commits.
        async with job_pool.acquire() as conn, conn.transaction():
            await conn.execute(
                "INSERT INTO agent_job_events (job_id, attempt_id, seq, event_type, payload)"
                " VALUES ($1, $2, 100, 'message', '{}'::jsonb)",
                job["id"],
                claim["attempt_id"],
            )
        assert await _nothing_heard_since(heard, job_pool), "no trigger on a stored event"

        async with job_pool.acquire() as conn:
            await conn.execute("UPDATE agent_jobs SET state = state")
        assert await _nothing_heard_since(heard, job_pool), "no state changed, so nothing to read"

        assert await job_store.attempt_commands.transition(
            job_id=job["id"],
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"],
            from_states=("running",),
            to_state="failed",
            detail="the agent exited",
        )
        assert await heard.next() == job["id"], "an ended job closes its stream"
    finally:
        await heard.connection.close()


async def test_an_upload_commits_without_notifying_anyone(job_store, job_pool):
    """The upload's own transaction sends nothing: no notify lock at its commit.

    The process's notifier holds the wake-ups instead. Here nothing sends
    them, so whatever is heard was sent by the upload itself.
    """
    job = await _create_job(job_store)
    claim = await _claim(job_store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None
    outbox = NotifyOutbox()
    held = Storage(job_pool, wakes=ProcessWakes(outbox))
    events = await _listen(JOB_EVENTS_CHANNEL)
    owners = await _listen(OWNER_CHANGES_CHANNEL)
    try:
        assert await _nothing_heard_since(events, job_pool)
        assert await _nothing_heard_since(owners, job_pool, OWNER_CHANGES_CHANNEL)

        appended = await held.attempt_commands.append_events(
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"],
            events=[
                ("raw", {"protocol": "reply-preview", "delta": "Look"}, 1),
                (*_TOOL_CALL, 2),
                (*_ANSWER, 3),
            ],
        )

        assert appended is not None
        assert await _nothing_heard_since(events, job_pool)
        assert await _nothing_heard_since(owners, job_pool, OWNER_CHANGES_CHANNEL)
        channels, payloads = outbox.take()
        assert channels == [JOB_EVENTS_CHANNEL, OWNER_CHANGES_CHANNEL, OWNER_CHANGES_CHANNEL]
        assert payloads[0] == job["id"]
        assert json.loads(payloads[1]) == {"user": job["user_id"], "kind": "usage", "id": job["id"]}
        assert json.loads(payloads[2]) == {
            "user": job["user_id"],
            "kind": "thread",
            "id": job["thread_id"],
        }, "the answer moved the conversation, whose owner is told after the commit"
    finally:
        await events.connection.close()
        await owners.connection.close()


async def test_a_stored_event_wakes_this_process_at_once_and_another_through_its_notification(
    job_store, job_pool
):
    """Two listening processes: the one that stored the event, and another.

    The first wakes its streams before the store's call returns, and its own
    notification, coming back on its listening connection, wakes nobody a
    second time. The other is woken by that notification, for the job's
    stream and for the owner's usage.
    """
    job = await _create_job(job_store)
    claim = await _claim(job_store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None
    here_jobs, here_owners = HeardJobs(), HeardOwners()
    there_jobs, there_owners = HeardJobs(), HeardOwners()
    outbox = NotifyOutbox()
    wakes = ProcessWakes(outbox)
    wakes.serve(job_events=here_jobs, owner_changes=here_owners)
    writer = Storage(job_pool, wakes=wakes)
    listeners = [
        asyncio.create_task(listen(_dsn(), (here_jobs, here_owners), outbox)),
        asyncio.create_task(listen(_dsn(), (there_jobs, there_owners))),
    ]
    try:
        await _until(lambda: here_jobs.listening and there_jobs.listening)
        job_sentinel, owner_sentinel = await _sentinels(job_pool, 1)
        await _until(lambda: job_sentinel in here_jobs.heard and job_sentinel in there_jobs.heard)
        await _until(
            lambda: owner_sentinel in here_owners.heard and owner_sentinel in there_owners.heard
        )
        for signal in (here_jobs, here_owners, there_jobs, there_owners):
            signal.heard.clear()

        with here_jobs.subscribe(job["id"]) as here, there_jobs.subscribe(job["id"]) as there:
            here.clear()
            there.clear()
            assert await writer.attempt_commands.append_events(
                attempt_id=claim["attempt_id"],
                lease_generation=claim["lease_generation"],
                events=[(*_TOOL_CALL, 1), (*_ANSWER, 2)],
            )
            owned = [
                (job["user_id"], "usage", job["id"]),
                (job["user_id"], "thread", job["thread_id"]),
            ]
            # In this process: woken by the time the call returns.
            assert here.is_set()
            assert here_jobs.heard == [job["id"]]
            assert here_owners.heard == owned

            # In the other: by the notification this process's connection sent.
            assert await there_jobs.wait(there, 5)
            await _until(lambda: len(there_owners.heard) >= len(owned))
            assert there_jobs.heard == [job["id"]]
            assert there_owners.heard == owned

        # Its own notification came back to this process, and woke nothing:
        # the next thing it heard on each channel is a sentinel sent after it.
        job_sentinel, owner_sentinel = await _sentinels(job_pool, 2)
        await _until(
            lambda: job_sentinel in here_jobs.heard and owner_sentinel in here_owners.heard
        )
        assert here_jobs.heard == [job["id"], job_sentinel]
        assert here_owners.heard == [*owned, owner_sentinel]
        assert held_notifications(outbox) == 0
    finally:
        for task in listeners:
            task.cancel()
        await asyncio.gather(*listeners, return_exceptions=True)


async def test_every_writer_of_an_event_wakes_its_job_once_it_has_committed(job_pool):
    """Uploads, a released claim and the reaper each wake the job they wrote to.

    Each is told once its transaction committed, with the job the store
    itself names; an upload also wakes the owner of its usage, and of the
    conversation its answer moved. A write the fence refused wakes nobody.
    Heartbeat incident notices are in ``test_sandbox_incidents_store.py``.
    """
    wakes = RecordedWakes()
    store = Storage(job_pool, wakes=wakes)

    job = await _create_job(store)
    claim = await _claim(store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None
    fence = {"attempt_id": claim["attempt_id"], "lease_generation": claim["lease_generation"]}
    assert await store.attempt_commands.append_event(
        **fence, event_type="raw", payload={"protocol": "reply-preview", "delta": "Lo"}
    )
    assert (wakes.job_events, wakes.owner_changes) == ([job["id"]], []), "no usage, no usage wake"
    wakes.clear()
    assert await store.attempt_commands.append_events(**fence, events=[(*_TOOL_CALL, 1)])
    assert wakes.job_events == [job["id"]]
    assert wakes.owner_changes == [OwnerChange(job["user_id"], "usage", job["id"])]
    wakes.clear()
    # An answer moved the conversation; a child agent's reply does not.
    assert await store.attempt_commands.append_events(**fence, events=[(*_ANSWER, 2)])
    assert wakes.job_events == [job["id"]]
    assert wakes.owner_changes == [OwnerChange(job["user_id"], "thread", job["thread_id"])]
    wakes.clear()
    child = ("message", {"text": "From the child agent.", "parent_tool_use_id": "toolu_1"})
    assert await store.attempt_commands.append_events(**fence, events=[(*child, 3)])
    assert (wakes.job_events, wakes.owner_changes) == ([job["id"]], [])
    wakes.clear()
    stale = {**fence, "lease_generation": fence["lease_generation"] + 1}
    assert await store.attempt_commands.append_events(**stale, events=[(*_TOOL_CALL, 4)]) is None
    assert (wakes.job_events, wakes.owner_changes) == ([], []), "nothing stored, nobody woken"

    # A claim handed back before its turn began: the control event it stores.
    assert await store.attempt_commands.release_claim(job_id=job["id"], **fence)
    assert wakes.job_events == [job["id"]]
    wakes.clear()

    # The reaper's control event, for a lease that lapsed.
    claim = await _claim(store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None and claim["id"] == job["id"]
    await _expire_attempt(job_pool, store, claim["attempt_id"])
    reaped = await store.attempt_commands.reap_expired(max_attempts=3)
    assert [action["job_id"] for action in reaped] == [job["id"]]
    assert wakes.job_events == [job["id"]]
    assert wakes.owner_changes == []


async def test_the_event_trigger_is_gone_and_comes_back_with_a_downgrade(job_store, job_pool):
    """``0130`` drops the event trigger and keeps the state one; ``0030`` made both."""
    config = db_config()

    async def installed() -> set[str]:
        async with job_pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT tgname FROM pg_trigger WHERE tgrelid IN "
                "('agent_jobs'::regclass, 'agent_job_events'::regclass) AND NOT tgisinternal"
            )
            functions = await conn.fetch(
                "SELECT proname FROM pg_proc WHERE proname IN "
                "('agent_notify_job_event_stored', 'agent_notify_job_state_changed')"
            )
        return {row["tgname"] for row in rows} | {row["proname"] for row in functions}

    events = {"agent_job_events_stored", "agent_notify_job_event_stored"}
    states = {"agent_jobs_state_changed", "agent_notify_job_state_changed"}
    # Claimed at head: the store reads columns a downgraded schema lacks, so
    # once downgraded the event and the state change are written directly.
    job = await _create_job(job_store)
    claim = await _claim(job_store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None

    async def an_event_row_notifies(seq: int) -> bool:
        heard = await _listen()
        try:
            async with job_pool.acquire() as conn:
                await conn.execute(
                    "INSERT INTO agent_job_events (job_id, attempt_id, seq, event_type) "
                    "VALUES ($1, $2, $3, 'message')",
                    job["id"],
                    claim["attempt_id"],
                    seq,
                )
            return not await _nothing_heard_since(heard, job_pool)
        finally:
            await heard.connection.close()

    found = await installed()
    assert states <= found and not events & found
    assert not await an_event_row_notifies(1)
    try:
        downgrade_to(config, "0129_work_wake_targets")
        assert events | states <= await installed()
        assert await an_event_row_notifies(2)

        # Without 0030 nothing notifies at all: the code before it read on a clock.
        downgrade_to(config, "0029_work_available_notify")
        assert not (events | states) & await installed()
        assert {"agent_jobs_work_queued", "agent_jobs_work_released"} <= await installed()
        heard = await _listen()
        try:
            async with job_pool.acquire() as conn:
                await conn.execute(
                    "UPDATE agent_jobs SET state = 'failed' WHERE id = $1", job["id"]
                )
            assert await _nothing_heard_since(heard, job_pool)
        finally:
            await heard.connection.close()
        assert not await an_event_row_notifies(3)
    finally:
        apply_migrations(config)
    found = await installed()
    assert states <= found and not events & found


async def test_a_stored_event_wakes_its_stream_through_the_shared_listener(job_store):
    """A store with no process notifier still reaches a listening process's streams."""
    job = await _create_job(job_store)
    claim = await _claim(job_store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None
    signal = JobEventSignal()
    listener = asyncio.create_task(listen(_dsn(), (signal,)))
    try:
        with signal.subscribe(job["id"]) as woken:
            # The listener resets every stream once it is listening.
            assert await signal.wait(woken, 10)
            assert signal.listening

            assert await job_store.attempt_commands.append_event(
                attempt_id=claim["attempt_id"],
                lease_generation=claim["lease_generation"],
                event_type="message",
                payload={"text": "hello"},
            )

            assert await signal.wait(woken, 5)
    finally:
        listener.cancel()
        with pytest.raises(asyncio.CancelledError):
            await listener
