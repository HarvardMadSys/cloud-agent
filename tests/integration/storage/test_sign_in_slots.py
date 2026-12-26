"""A sign-in made before a task fills a slot of its host until it ends or its time is up."""

from __future__ import annotations

import asyncio

import pytest
from tests.support.host_pool import claim_job, create_job, enrol

from cloud_agent.ports.change_wakes import WORK_CHANNEL
from cloud_agent.storage._sql.host_slots import SLOTS_BESIDE_TURNS_SQL

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _hold(store, slot_id: str = "s1", *, host: str = "runner-a", max_s: float = 600) -> bool:
    return await store.subscription_logins.hold_sign_in_slot(
        slot_id=slot_id, host=host, max_s=max_s
    )


async def _used(store, host: str = "runner-a") -> int:
    rows, *_ = await store.host_pool.runner_pool()
    return next(row["slots_used"] for row in rows if row["host"] == host)


async def _claim(store):
    return await claim_job(store, worker_id="w", lease_ttl_seconds=60, host="runner-a")


async def test_a_full_host_takes_no_sign_in_and_a_sign_in_keeps_a_turn_waiting(job_store):
    await enrol(job_store, "runner-a", job_store.host_pool, slots_total=1)
    await create_job(job_store)

    assert await _hold(job_store)
    assert await _used(job_store) == 1
    assert not await _hold(job_store, "s2")
    assert await _claim(job_store) is None

    await job_store.subscription_logins.release_sign_in_slot(slot_id="s1")
    assert await _used(job_store) == 0
    assert await _claim(job_store) is not None
    # The turn has the only slot now.
    assert not await _hold(job_store, "s3")


async def test_the_lower_of_a_hosts_two_limits_counts(job_store, job_pool):
    await enrol(job_store, "runner-a", job_store.host_pool, slots_total=8)
    await job_pool.execute("UPDATE agent_runner_hosts SET slots_desired = 1")
    assert await _hold(job_store)
    assert not await _hold(job_store, "s2")


async def test_sign_ins_that_come_together_do_not_overfill_a_host(job_store):
    await enrol(job_store, "runner-a", job_store.host_pool, slots_total=2)
    held = await asyncio.gather(*(_hold(job_store, f"s{i}") for i in range(6)))
    assert sum(held) == 2 and await _used(job_store) == 2


async def test_a_slot_nobody_gives_back_ends_by_itself(job_store, job_pool):
    await enrol(job_store, "runner-a", job_store.host_pool, slots_total=1)
    assert await _hold(job_store, max_s=600)
    await job_pool.execute("UPDATE agent_sign_in_slots SET expires_at = NOW()")
    assert await _used(job_store) == 0
    assert await _hold(job_store, "s2")
    assert await job_pool.fetchval("SELECT array_agg(id) FROM agent_sign_in_slots") == ["s2"]


@pytest.mark.parametrize("state", ["draining", "held", "pinned elsewhere", "unknown"])
async def test_a_host_that_takes_no_new_sandbox_takes_no_sign_in(job_store, job_pool, state):
    await enrol(job_store, "runner-a", job_store.host_pool, slots_total=4)
    host = "runner-a"
    if state == "draining":
        await job_pool.execute("UPDATE agent_runner_hosts SET status = 'draining'")
    elif state == "held":
        async with job_pool.acquire() as conn, conn.transaction():
            await conn.execute("SET LOCAL session_replication_role = replica")
            await conn.execute(
                "INSERT INTO agent_host_admission_holds "
                "(host, allocation_id, purpose, source_id, scope) "
                "VALUES ('runner-a', 'alloc', 'lease_deadline', 'src', 'new_groups')"
            )
    elif state == "pinned elsewhere":
        await enrol(job_store, "runner-b", job_store.host_pool, slots_total=4)
        await job_pool.execute(
            "INSERT INTO agent_runner_policy (id, active_host) VALUES (TRUE, 'runner-b') "
            "ON CONFLICT (id) DO UPDATE SET active_host = 'runner-b'"
        )
    else:
        host = "runner-c"
    assert not await _hold(job_store, host=host)
    assert await job_pool.fetchval("SELECT COUNT(*) FROM agent_sign_in_slots") == 0


async def test_a_host_with_a_sign_in_is_not_idle(job_store, job_pool):
    """Removing it waits for the sign-in, and metrics and autoscaling count it."""
    hosts = job_store.host_pool
    await enrol(job_store, "runner-a", hosts, slots_total=4)
    assert await _hold(job_store)
    reading = await job_store.metrics.read_deployment(since=None, followed=[])
    assert [host.used for host in reading.hosts] == [1]
    rows = await job_pool.fetch(SLOTS_BESIDE_TURNS_SQL)
    assert [tuple(row) for row in rows] == [("runner-a", 1)]

    assert await hosts.remove_host(host="runner-a") == "draining"
    assert await hosts.finish_host_removals() == []
    await job_store.subscription_logins.release_sign_in_slot(slot_id="s1")
    assert await hosts.finish_host_removals() == ["runner-a"]


async def test_giving_a_slot_back_tells_its_host_once(job_store, job_pool):
    await enrol(job_store, "runner-a", job_store.host_pool, slots_total=1)
    assert await _hold(job_store)
    heard: list[str] = []
    async with job_pool.acquire() as conn:
        await conn.add_listener(WORK_CHANNEL, lambda *args: heard.append(args[-1]))
        await job_store.subscription_logins.release_sign_in_slot(slot_id="s1")
        await job_store.subscription_logins.release_sign_in_slot(slot_id="s1")
        await conn.fetchval("SELECT 1")
        await asyncio.sleep(0.05)
        await conn.reset()
    assert heard == ["runner-a"]
