"""The metrics read against real rows: who waits, who started, who ended, and slots."""

from __future__ import annotations

import pytest
from prometheus_client import CollectorRegistry
from tests.support.agent_jobs import claim_job, create_job, settled
from tests.support.follow_ups import append_follow_up

from cloud_agent.metrics import turns as turns_module
from cloud_agent.metrics.turns import DeploymentMetrics

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _read(store, since=None, followed=()):
    return await store.metrics.read_deployment(since=since, followed=followed)


async def _finish(pool, store, claimed: dict, state: str) -> None:
    if state == "succeeded":
        await settled(pool, store, claimed["id"])
    assert await store.attempt_commands.transition(
        job_id=claimed["id"],
        from_states=("running",),
        attempt_id=claimed["attempt_id"],
        lease_generation=claimed["lease_generation"],
        to_state=state,
    )


async def test_an_empty_deployment_reads_as_nothing_waiting(job_store) -> None:
    reading = await _read(job_store)
    assert reading.queued == 0
    assert reading.oldest_wait_s == 0
    assert reading.hosts == () and reading.turns == ()


async def test_a_turn_behind_an_earlier_one_does_not_wait_for_a_host(job_pool, job_store) -> None:
    parent = await create_job(job_store)
    follow_up = await append_follow_up(
        job_pool, parent_job_id=parent["id"], user_id=parent["user_id"], prompt="Later"
    )
    await job_pool.execute(
        "UPDATE agent_jobs SET created_at = NOW() - INTERVAL '1 hour' WHERE id = $1",
        follow_up["id"],
    )
    await job_pool.execute(
        "UPDATE agent_jobs SET created_at = NOW() - INTERVAL '5 minutes', "
        "claim_retry_at = NOW() + INTERVAL '1 minute' WHERE id = $1",
        parent["id"],
    )
    reading = await _read(job_store)
    assert reading.queued == 1
    assert 300 <= reading.oldest_wait_s < 360

    await job_pool.execute(
        "UPDATE agent_jobs SET cancel_requested = TRUE WHERE id = $1", parent["id"]
    )
    assert (await _read(job_store)).queued == 0


async def test_a_follow_up_waits_from_the_end_of_the_turn_before_it(job_pool, job_store) -> None:
    baseline = (await _read(job_store)).read_at
    parent = await create_job(job_store)
    claimed = await claim_job(job_store, worker_id="w", lease_ttl_seconds=60)
    await _finish(job_pool, job_store, claimed, "failed")
    follow_up = await append_follow_up(
        job_pool, parent_job_id=parent["id"], user_id=parent["user_id"], prompt="Later"
    )
    await job_pool.execute("UPDATE agent_jobs SET created_at = NOW() - INTERVAL '1 hour'")
    await job_pool.execute(
        "UPDATE agent_attempts SET started_at = NOW() - INTERVAL '50 minutes', "
        "finished_at = NOW() - INTERVAL '2 minutes'"
    )
    assert 120 <= (await _read(job_store)).oldest_wait_s < 180

    await job_pool.execute(
        "INSERT INTO agent_attempts (job_id, thread_id, attempt_no, lease_owner, "
        "lease_generation, lease_expires_at) "
        "SELECT id, thread_id, 1, 'w', 9, NOW() + INTERVAL '1 minute' "
        "FROM agent_jobs WHERE id = $1",
        follow_up["id"],
    )
    reading = await _read(job_store, since=baseline)
    waits = {turn.turn_id: turn.start_wait_s for turn in reading.turns}
    assert 120 <= waits[follow_up["id"]] < 180


async def test_turns_are_counted_from_real_transitions(job_pool, job_store, monkeypatch) -> None:
    """One waiting at the first read, one that began and ended between reads, and one cancelled."""
    monkeypatch.setattr(turns_module, "READ_TTL_S", 0.0)
    registry = CollectorRegistry()
    metrics = DeploymentMetrics(job_store.metrics, registry)

    def finished(result: str, host: str = "runner-a") -> float | None:
        return registry.get_sample_value(
            "cloud_agent_turns_finished_total", {"result": result, "host": host}
        )

    before = await create_job(job_store)
    before_claim = await claim_job(job_store, worker_id="w", lease_ttl_seconds=60)
    assert before_claim["id"] == before["id"]
    await _finish(job_pool, job_store, before_claim, "failed")
    waiting = await create_job(job_store, user_id="user-2")
    await metrics.refresh()
    assert finished("failed") == 0, "a turn that ended before the first read was counted"

    claimed = await claim_job(job_store, worker_id="w", lease_ttl_seconds=60)
    assert claimed["id"] == waiting["id"]
    await _finish(job_pool, job_store, claimed, "succeeded")
    await create_job(job_store, user_id="user-3")
    await _finish(
        job_pool,
        job_store,
        await claim_job(job_store, worker_id="w", lease_ttl_seconds=60),
        "failed",
    )
    cancelled = await create_job(job_store, user_id="user-4")
    await job_store.attempt_commands.request_cancel(job_id=cancelled["id"], user_id="user-4")
    for _ in range(3):
        await metrics.refresh()
        assert (finished("succeeded"), finished("failed")) == (1, 1)
        assert (finished("cancelled"), finished("cancelled", host="")) == (0, 1)
        assert registry.get_sample_value("cloud_agent_turn_start_wait_seconds_count") == 2


async def test_a_turn_is_reported_with_the_host_of_its_last_attempt(job_pool, job_store) -> None:
    turn = await create_job(job_store)

    async def host() -> str | None:
        [read] = (await _read(job_store, followed=[turn["id"]])).turns
        return read.host

    assert await host() is None
    first = await claim_job(job_store, worker_id="w", lease_ttl_seconds=60, host="runner-a")
    assert await host() == "runner-a"
    assert await job_store.attempt_commands.release_claim(
        job_id=turn["id"], attempt_id=first["attempt_id"]
    )
    assert await host() == "runner-a", "back in the queue, its last attempt is still that one"
    second = await claim_job(job_store, worker_id="w", lease_ttl_seconds=60, host="runner-b")
    assert second["id"] == turn["id"]
    await _finish(job_pool, job_store, second, "failed")
    assert await host() == "runner-b"


async def test_a_forks_copies_and_deleted_turns_are_not_reported(job_pool, job_store) -> None:
    baseline = (await _read(job_store)).read_at
    source = await create_job(job_store)
    claimed = await claim_job(job_store, worker_id="w", lease_ttl_seconds=60)
    await _finish(job_pool, job_store, claimed, "failed")
    copied = await create_job(job_store)
    await job_pool.execute(
        "UPDATE agent_jobs SET state = 'failed', fork_source_job_id = $2 WHERE id = $1",
        copied["id"],
        source["id"],
    )
    reading = await _read(job_store, since=baseline, followed=["ajob_gone"])
    assert [turn.turn_id for turn in reading.turns] == [source["id"]]


async def test_slots_are_the_ones_a_claim_counts(job_pool, job_store) -> None:
    await create_job(job_store)
    await claim_job(job_store, worker_id="w", lease_ttl_seconds=60)
    for host, slots in (("draining", 4), ("silent", 4)):
        await job_store.host_pool.register_host(host=host, credential_hash=host, slots_total=slots)
    await job_pool.execute(
        "UPDATE agent_runner_hosts SET slots_desired = 2 WHERE host = 'runner-a'"
    )
    await job_pool.execute(
        "UPDATE agent_runner_hosts SET status = CASE host "
        "WHEN 'silent' THEN 'offline' ELSE 'draining' END WHERE host <> 'runner-a'"
    )
    hosts = {host.host: host for host in (await _read(job_store)).hosts}
    assert set(hosts) == {"runner-a", "draining"}
    assert (hosts["runner-a"].slots, hosts["runner-a"].used) == (2, 1)
    assert (hosts["draining"].slots, hosts["draining"].used) == (4, 0)


async def test_the_read_waits_for_no_lock(job_pool, job_store) -> None:
    """Claims and policy changes hold these rows; a scrape neither waits for them nor holds them."""
    await create_job(job_store)
    async with job_pool.acquire() as conn, conn.transaction():
        await conn.execute("SELECT 1 FROM agent_runner_policy FOR UPDATE")
        await conn.execute("SELECT 1 FROM agent_jobs FOR UPDATE")
        assert (await _read(job_store)).queued == 1
    assert job_store.metrics.pool_usage().in_use == 0
