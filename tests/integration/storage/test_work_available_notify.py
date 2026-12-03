"""The triggers that tell waiting hosts there may be work, against Postgres.

A notification that is missing costs a host the rest of its wait; one that is
extra costs every idle host a claim. So both directions are asserted: queueing,
requeueing and ending a job notify, and a claim or a statement that changes no
state does not. Negative answers are made exact with a sentinel: Postgres
delivers notifications in commit order, so if the sentinel sent afterwards is
the next one heard, nothing was sent before it.
"""

from __future__ import annotations

import asyncio
from urllib.parse import quote

import asyncpg
import pytest
from tests.support.agent_jobs import (
    claim_job as _claim,
    create_job as _create_job,
    reserve_retained_chat as _reserve_retained_chat,
)
from tests.support.db import db_config
from tests.support.follow_ups import append_follow_up
from tests.support.migrations import apply_migrations, downgrade_to

from cloud_agent.workers.notifications import listen
from cloud_agent.workers.work_signal import CHANNEL, WorkSignal

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_SENTINEL = "sentinel"


class Heard:
    """A connection listening on the channel, and what it has heard so far."""

    def __init__(self, connection: asyncpg.Connection) -> None:
        self.connection = connection
        self.payloads: asyncio.Queue[str] = asyncio.Queue()

    async def next(self) -> str:
        return await asyncio.wait_for(self.payloads.get(), 5)


async def _listen() -> Heard:
    heard = Heard(await asyncpg.connect(**db_config()))
    await heard.connection.add_listener(
        CHANNEL, lambda _c, _pid, _channel, payload: heard.payloads.put_nowait(payload)
    )
    return heard


async def _nothing_heard_since(heard: Heard, pool) -> bool:
    async with pool.acquire() as conn:
        await conn.execute("SELECT pg_notify($1, $2)", CHANNEL, _SENTINEL)
    return await heard.next() == _SENTINEL


async def test_queueing_requeueing_and_ending_notify_and_claiming_does_not(job_store, job_pool):
    heard = await _listen()
    try:
        job = await _create_job(job_store)
        assert await heard.next() == f":{job['id']}", "a new message is work, its turn named"
        assert await _nothing_heard_since(heard, job_pool), "one notification per transaction"

        claim = await _claim(job_store, worker_id="w1", lease_ttl_seconds=60)
        assert claim is not None and claim["id"] == job["id"]
        assert await _nothing_heard_since(heard, job_pool), "a claim makes nothing claimable"

        assert await job_store.attempt_commands.release_claim(
            job_id=job["id"], attempt_id=claim["attempt_id"]
        )
        assert await heard.next() == f":{job['id']}", "a claim handed back is work again"

        claim = await _claim(job_store, worker_id="w2", lease_ttl_seconds=60)
        assert claim is not None
        assert await _nothing_heard_since(heard, job_pool)
        assert await job_store.attempt_commands.transition(
            job_id=job["id"],
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"],
            from_states=("running",),
            to_state="failed",
            detail="the agent exited",
        )
        # Nothing is queued behind it, so the turn itself is named.
        assert await heard.next() == f":{job['id']}", "an ended turn may release a follow-up"

        async with job_pool.acquire() as conn:
            await conn.execute("UPDATE agent_jobs SET state = 'queued' WHERE FALSE")
            await conn.execute("UPDATE agent_jobs SET state = state")
        assert await _nothing_heard_since(heard, job_pool), "no state changed, so no work appeared"
    finally:
        await heard.connection.close()


async def test_a_turn_only_its_groups_host_can_take_names_that_host(job_store, job_pool):
    """The other hosts are not woken for work they could not claim."""
    job, claim, sandbox = await _reserve_retained_chat(job_store)
    heard = await _listen()
    try:
        assert await job_store.attempt_commands.release_claim(
            job_id=job["id"], attempt_id=claim["attempt_id"]
        )
        assert await heard.next() == "runner-a", "its group lives on runner-a"

        async with job_pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_sandboxes SET state = 'lost' WHERE id = $1", sandbox["sandbox_id"]
            )
            await conn.execute("UPDATE agent_jobs SET state = 'cancelled' WHERE id = $1", job["id"])
        assert await heard.next() == f":{job['id']}", "a group on no host leaves the turn to any"
    finally:
        await heard.connection.close()


async def test_a_new_chat_names_the_pinned_host_while_new_chats_are_pinned(job_store, job_pool):
    """Only that host can take a conversation with no group yet; a group's host still wins."""
    retained, claim, _sandbox = await _reserve_retained_chat(job_store)
    await job_store.host_pool.register_host(
        host="runner-b", credential_hash="runner-b-credential-hash", slots_total=4
    )
    await job_store.host_pool.record_host_heartbeat(host="runner-b")
    assert await job_store.host_pool.set_active_runner_host(host="runner-b")
    heard = await _listen()
    try:
        job = await _create_job(job_store)
        assert await heard.next() == "runner-b", "a new chat goes where new chats are pinned"

        assert await job_store.attempt_commands.release_claim(
            job_id=retained["id"], attempt_id=claim["attempt_id"]
        )
        assert await heard.next() == "runner-a", "a retained chat's turn runs where its group is"

        assert await job_store.host_pool.set_active_runner_host(host=None)
        async with job_pool.acquire() as conn:
            await conn.execute("UPDATE agent_jobs SET state = 'cancelled' WHERE id = $1", job["id"])
        assert await heard.next() == f":{job['id']}", "unpinned, any host may take it"
    finally:
        await heard.connection.close()


async def test_an_ended_turn_names_the_turn_its_end_releases(job_store, job_pool):
    """A claim of that turn is what settles the change; the ended one is never claimed."""
    job = await _create_job(job_store)
    claim = await _claim(job_store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None and claim["id"] == job["id"]
    follow = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id=job["user_id"], prompt="and then"
    )
    assert follow is not None and follow.get("error") is None
    heard = await _listen()
    try:
        async with job_pool.acquire() as conn:
            await conn.execute("UPDATE agent_jobs SET state = 'cancelled' WHERE id = $1", job["id"])
        assert await heard.next() == f":{follow['id']}"
    finally:
        await heard.connection.close()


async def test_the_triggers_go_with_a_downgrade_and_come_back_with_the_upgrade(job_store, job_pool):
    """Without them hosts are back to polling: the wait still times out."""
    config = db_config()

    async def triggers() -> set[str]:
        async with job_pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT tgname FROM pg_trigger "
                "WHERE tgrelid = 'agent_jobs'::regclass AND NOT tgisinternal"
            )
            function = await conn.fetchval(
                "SELECT count(*) FROM pg_proc WHERE proname = 'agent_notify_work_available'"
            )
        return {row["tgname"] for row in rows} | ({"function"} if function else set())

    assert {"agent_jobs_work_queued", "agent_jobs_work_released", "function"} <= await triggers()
    # Created at head: the store reads columns a downgraded schema lacks, so
    # once downgraded the queued follow-up is written the way the schema allows.
    job = await _create_job(job_store)
    try:
        downgrade_to(config, "0028_host_settings")
        assert not {"agent_jobs_work_queued", "agent_jobs_work_released", "function"} & (
            await triggers()
        )
        heard = await _listen()
        try:
            async with job_pool.acquire() as conn:
                await conn.execute(
                    "INSERT INTO agent_jobs (id, thread_id, user_id, turn_no, parent_job_id, "
                    "task_prompt, runtime, model, state) "
                    "VALUES ($1, $2, $3, 2, $4, 'a follow-up', 'claude-code', 'glm-5.1', 'queued')",
                    f"{job['id']}_next",
                    job["thread_id"],
                    job["user_id"],
                    job["id"],
                )
            assert await _nothing_heard_since(heard, job_pool)
        finally:
            await heard.connection.close()
    finally:
        apply_migrations(config)
    assert {"agent_jobs_work_queued", "agent_jobs_work_released", "function"} <= await triggers()


async def test_a_queued_job_wakes_a_waiting_host_through_the_listener(job_store):
    config = db_config()
    dsn = (
        f"postgresql://{quote(str(config['user']), safe='')}:"
        f"{quote(str(config['password']), safe='')}@{config['host']}:{config['port']}/"
        f"{config['database']}"
    )
    signal = WorkSignal()
    before_listening = signal.token
    listener = asyncio.create_task(listen(dsn, (signal,)))
    try:
        # The listener announces itself once it is listening.
        await asyncio.wait_for(signal.wait(before_listening, 10), 10)
        held = signal.token
        parked = asyncio.create_task(signal.wait(held, 30))
        await asyncio.sleep(0)

        await _create_job(job_store)

        assert await asyncio.wait_for(parked, 5) != held
    finally:
        listener.cancel()
        with pytest.raises(asyncio.CancelledError):
            await listener


async def test_a_new_chat_wakes_one_waiting_host_through_the_listener(job_store):
    """Not all of them: one host's claim takes it, and the rest keep waiting."""
    config = db_config()
    dsn = (
        f"postgresql://{quote(str(config['user']), safe='')}:"
        f"{quote(str(config['password']), safe='')}@{config['host']}:{config['port']}/"
        f"{config['database']}"
    )
    signal = WorkSignal()
    before_listening = signal.token
    listener = asyncio.create_task(listen(dsn, (signal,)))
    hosts = ["runner-a", "runner-b", "runner-c"]
    parked: dict[str, asyncio.Task[str]] = {}
    try:
        await asyncio.wait_for(signal.wait(before_listening, 10), 10)
        parked = {
            host: asyncio.create_task(signal.wait(signal.token_for(host), 20 + index, host=host))
            for index, host in enumerate(hosts)
        }
        await asyncio.sleep(0)

        await _create_job(job_store)

        woken = await asyncio.wait_for(parked["runner-a"], 5)
        assert woken == signal.token_for("runner-a"), "the wait that ends soonest"
        await asyncio.sleep(0.2)
        assert not parked["runner-b"].done() and not parked["runner-c"].done()
    finally:
        for task in parked.values():
            task.cancel()
        listener.cancel()
        with pytest.raises(asyncio.CancelledError):
            await listener
