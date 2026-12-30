"""The triggers that tell waiting hosts there may be work, against Postgres.

Queueing, requeueing and ending a job notify; a claim or a statement that
changes no state does not. Negative answers are exact: Postgres delivers
notifications in commit order, so if a sentinel sent afterwards is the next one
heard, nothing was sent before it.
"""

from __future__ import annotations

import asyncio
import contextlib
from urllib.parse import quote

import asyncpg
import pytest
from tests.support.agent_jobs import (
    claim_job as _claim,
    create_job as _create_job,
    reserve_retained_chat as _reserve_retained_chat,
)
from tests.support.audit import BY_ADMIN
from tests.support.db import db_config
from tests.support.follow_ups import append_follow_up

from cloud_agent.domain.host_pool import room_for_a_turn
from cloud_agent.workers.notifications import listen
from cloud_agent.workers.work_signal import WorkSignal

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_SENTINEL = "sentinel"


class Heard:
    """A connection listening on the channel, and what it has heard so far."""

    def __init__(self, connection: asyncpg.Connection) -> None:
        self.connection = connection
        self.payloads: asyncio.Queue[str] = asyncio.Queue()

    async def next(self) -> str:
        return await asyncio.wait_for(self.payloads.get(), 30)


async def _listen() -> Heard:
    heard = Heard(await asyncpg.connect(**db_config()))
    await heard.connection.add_listener(
        WorkSignal.channel, lambda _c, _pid, _channel, payload: heard.payloads.put_nowait(payload)
    )
    return heard


async def _nothing_heard_since(heard: Heard, pool) -> bool:
    async with pool.acquire() as conn:
        await conn.execute("SELECT pg_notify($1, $2)", WorkSignal.channel, _SENTINEL)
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
            job_id=job["id"], attempt_id=claim["attempt_id"], retry_after_seconds=0
        )
        assert await heard.next() == f":{job['id']}", "a claim handed back is work again"

        claim = await _claim(job_store, worker_id="w2", lease_ttl_seconds=60)
        assert claim is not None
        assert await _nothing_heard_since(heard, job_pool)
        assert await job_store.attempt_commands.transition(
            job_id=job["id"],
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"],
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


async def test_a_new_chat_names_the_pinned_host_while_new_chats_are_pinned(job_store, job_pool):
    """Only that host can take a conversation with no group yet; a group's host still wins.

    The other hosts are not woken for work they could not claim.
    """
    retained, claim, sandbox = await _reserve_retained_chat(job_store)
    await job_store.host_pool.register_host(
        host="runner-b", credential_hash="runner-b-credential-hash", slots_total=4
    )
    await job_store.host_pool.record_host_heartbeat(host="runner-b")
    assert await job_store.host_pool.set_active_runner_host(host="runner-b", **BY_ADMIN)
    heard = await _listen()
    try:
        job = await _create_job(job_store)
        assert await heard.next() == "runner-b", "a new chat goes where new chats are pinned"

        assert await job_store.attempt_commands.release_claim(
            job_id=retained["id"], attempt_id=claim["attempt_id"], retry_after_seconds=0
        )
        assert await heard.next() == "runner-a", "a retained chat's turn runs where its group is"

        assert await job_store.host_pool.set_active_runner_host(host=None, **BY_ADMIN)
        async with job_pool.acquire() as conn:
            await conn.execute("UPDATE agent_jobs SET state = 'cancelled' WHERE id = $1", job["id"])
        assert await heard.next() == f":{job['id']}", "unpinned, any host may take it"

        async with job_pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_sandboxes SET state = 'lost' WHERE id = $1", sandbox["sandbox_id"]
            )
            await conn.execute(
                "UPDATE agent_jobs SET state = 'cancelled' WHERE id = $1", retained["id"]
            )
        assert await heard.next() == f":{retained['id']}", (
            "a group on no host leaves the turn to any"
        )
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


def _dsn() -> str:
    config = db_config()
    return (
        f"postgresql://{quote(str(config['user']), safe='')}:"
        f"{quote(str(config['password']), safe='')}@{config['host']}:{config['port']}/"
        f"{config['database']}"
    )


async def test_a_new_chat_wakes_one_waiting_host_through_the_listener(job_store):
    """Not all of them: one host's claim takes it, and the rest keep waiting."""
    signal = WorkSignal()
    before_listening = signal.token_for("runner-a")
    listener = asyncio.create_task(listen(_dsn(), (signal,)))
    hosts = ["runner-a", "runner-b", "runner-c"]
    parked: dict[str, asyncio.Task[str]] = {}
    try:
        # The listener announces itself once it is listening.
        await asyncio.wait_for(signal.wait(before_listening, 10, host="runner-a"), 10)
        parked = {
            host: asyncio.create_task(signal.wait(signal.token_for(host), 20 + index, host=host))
            for index, host in enumerate(hosts)
        }
        await asyncio.sleep(0)

        await _create_job(job_store)

        woken = await asyncio.wait_for(parked["runner-a"], 15)
        assert woken == signal.token_for("runner-a"), "the wait that ends soonest"
        await asyncio.sleep(0.2)
        assert not parked["runner-b"].done() and not parked["runner-c"].done()
    finally:
        for task in parked.values():
            task.cancel()
        listener.cancel()
        with pytest.raises(asyncio.CancelledError):
            await listener


class HostLoop:
    """A host as the control plane sees it: it claims, and waits after a claim that found nothing."""

    def __init__(self, store, signal: WorkSignal, host: str, *, wait_s: float) -> None:
        self.store, self.signal, self.host, self.wait_s = store, signal, host, wait_s
        self.took: list[str] = []
        #: Set once its wait is about to be parked.
        self.waiting = asyncio.Event()

    async def run(self) -> None:
        token: str | None = None
        while True:
            claim = await _claim(
                self.store, worker_id=self.host, lease_ttl_seconds=60, host=self.host
            )
            self.signal.claim_answered(self.host, claimed=claim and claim["id"])
            if claim is not None:
                self.took.append(claim["id"])
                continue
            row = await self.store.host_pool.authenticate_host(
                host=self.host, credential_hash=f"{self.host}-credential-hash"
            )
            if token == self.signal.token_for(self.host):
                self.waiting.set()
            token = await self.signal.wait(
                token, self.wait_s, host=self.host, room=room_for_a_turn(row)
            )


@contextlib.asynccontextmanager
async def _small_and_large(store, pool, *, small_wait_s: float = 60.0):
    """A host with 8 CPUs and one with 32, both waiting; the small one's wait ends first."""
    signal = WorkSignal()
    small = HostLoop(store, signal, "runner-small", wait_s=small_wait_s)
    large = HostLoop(store, signal, "runner-large", wait_s=90.0)
    before_listening = signal.token_for(small.host)
    tasks = [asyncio.create_task(listen(_dsn(), (signal,)))]
    try:
        await asyncio.wait_for(signal.wait(before_listening, 10, host=small.host), 10)
        for loop, cpus in ((small, 8), (large, 32)):
            # Enrolls it.
            assert not await _claim(store, worker_id="w", lease_ttl_seconds=60, host=loop.host)
            async with pool.acquire() as conn:
                await conn.execute(
                    "UPDATE agent_runner_hosts SET capacity_snapshot = "
                    "jsonb_build_object('cpu_logical_count', $2::int) WHERE host = $1",
                    loop.host,
                    cpus,
                )
            tasks.append(asyncio.create_task(loop.run()))
            await asyncio.wait_for(loop.waiting.wait(), 10)
        yield small, large
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def _taken(*loops: HostLoop, count: int) -> None:
    async with asyncio.timeout(10):
        while sum(len(loop.took) for loop in loops) < count:
            await asyncio.sleep(0.01)


async def test_new_chats_start_on_the_large_host_while_it_has_more_room(job_store, job_pool):
    """The fourth leaves both hosts 8 CPUs for a turn; until then the large one has more."""
    async with _small_and_large(job_store, job_pool) as (small, large):
        jobs = []
        for count in range(1, 4):
            large.waiting.clear()
            jobs.append((await _create_job(job_store))["id"])
            await _taken(small, large, count=count)
            await asyncio.wait_for(large.waiting.wait(), 10)

        assert large.took == jobs
        assert small.took == []


async def test_a_new_chat_starts_elsewhere_at_once_when_the_large_host_is_paused(
    job_store, job_pool
):
    """It still waits for work, for the turns of its sandboxes, and is woken first."""
    async with _small_and_large(job_store, job_pool) as (small, large):
        async with job_pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_runner_hosts SET status = 'draining' WHERE host = $1", large.host
            )
        job = await _create_job(job_store)
        # Sooner than either host's own wait ends.
        await _taken(small, large, count=1)

        assert small.took == [job["id"]]


async def test_chats_that_arrive_together_are_each_taken_once(job_store, job_pool):
    """The small host's own claims race the wake-ups of the large one all along."""
    async with _small_and_large(job_store, job_pool, small_wait_s=0.01) as (small, large):
        jobs = await asyncio.gather(
            *(_create_job(job_store, user_id=f"user-{index}") for index in range(12))
        )
        await _taken(small, large, count=len(jobs))

        assert sorted(small.took + large.took) == sorted(job["id"] for job in jobs)
        async with job_pool.acquire() as conn:
            assert await conn.fetchval("SELECT COUNT(*) FROM agent_attempts") == len(jobs)
