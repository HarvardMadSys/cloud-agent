"""A turn its owner's cap holds back is no wait for a Host, for the metrics and the monitor.

Each test writes when the owner's turns ran, since how long the owner was at
the cap is read from there. ``test_metrics_queries.py`` and
``test_queue_health.py`` cover the same reads without a cap.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from tests.support.agent_jobs import create_job, reserve_shared_chat
from tests.support.follow_ups import append_follow_up
from tests.support.held_claims import recorded
from tests.support.local_accounts import LOCAL_SECRET, make_account
from tests.support.queue_health import enrol_host
from tests.support.sandbox_restores import covered

from cloud_agent.accounts import config as account_config
from cloud_agent.deployment.operational_health import queue_alarm

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_ALERT_AFTER_S = 600


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setenv(account_config.ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)


@pytest.fixture(autouse=True)
async def _host(job_store):
    """One Host that could run every turn of these tests."""
    await enrol_host(job_store)


async def _queued(pool: Any, store: Storage, owner: str, *, minutes: float) -> str:
    """A turn sent ``minutes`` ago that is still queued."""
    job = await create_job(store, user_id=owner)
    await pool.execute(
        "UPDATE agent_jobs SET created_at = NOW() - $2 * INTERVAL '1 minute' WHERE id = $1",
        job["id"],
        minutes,
    )
    await _age(pool, job["id"], minutes=minutes)
    return job["id"]


async def _age(pool: Any, job_id: str, *, minutes: float) -> None:
    """Make the turn's last write ``minutes`` old, which is what the monitor goes by."""
    await pool.execute(
        "UPDATE agent_jobs SET updated_at = NOW() - $2 * INTERVAL '1 minute' WHERE id = $1",
        job_id,
        minutes,
    )


async def _ran(
    pool: Any,
    store: Storage,
    owner: str,
    *,
    start: float,
    end: float | None,
    job: str = "",
    status: str = "finished",
) -> None:
    """A turn that ran from ``start`` to ``end`` minutes ago, or runs still."""
    turn = job or (await create_job(store, user_id=owner))["id"]
    await pool.execute(
        "UPDATE agent_jobs SET state = $2, native_turn_no = turn_no WHERE id = $1",
        turn,
        "running" if end is None else "failed",
    )
    await pool.execute(
        "INSERT INTO agent_attempts (job_id, thread_id, attempt_no, lease_owner, "
        "lease_generation, lease_expires_at, status, started_at, finished_at) "
        "SELECT id, thread_id, 1, 'w', 1, NOW() + INTERVAL '1 hour', $2, "
        "NOW() - $3 * INTERVAL '1 minute', NOW() - $4 * INTERVAL '1 minute' "
        "FROM agent_jobs WHERE id = $1",
        turn,
        "running" if end is None else status,
        start,
        end,
    )


async def _account(pool: Any, store: Storage, own: int | None) -> str:
    owner = await make_account(store, "owner@example.com")
    await pool.execute(
        "UPDATE agent_local_accounts SET max_running_turns = $2 WHERE id = $1", owner, own
    )
    return owner


async def _queue(store: Storage, cap: int, *, exceptions: bool = False) -> tuple[int, int]:
    """How many turns wait for a Host, and for how many whole minutes the first has."""
    reading = await store.metrics.read_deployment(
        since=None,
        followed=(),
        max_running_turns_per_user=cap,
        running_turn_exceptions=exceptions,
    )
    return reading.queued, int(reading.oldest_wait_s // 60)


async def _health(store: Storage, cap: int, *, exceptions: bool = False) -> dict[str, int]:
    return await store.host_pool.queue_health(
        expected_deployment_sha="test-deployment",
        queue_alert_after_s=_ALERT_AFTER_S,
        max_running_turns_per_user=cap,
        running_turn_exceptions=exceptions,
    )


async def _old(store: Storage, cap: int, *, exceptions: bool = False) -> int:
    """How many turns the monitor finds old, all of which the Host could run."""
    health = await _health(store, cap, exceptions=exceptions)
    assert health["unavailable"] == 0
    return health["queued"]


async def test_the_turns_of_an_owner_at_the_cap_do_not_wait_for_a_host(job_pool, job_store):
    for _ in range(2):
        await _ran(job_pool, job_store, "busy", start=90, end=None)
    for _ in range(3):
        await _queued(job_pool, job_store, "busy", minutes=60)
    await _queued(job_pool, job_store, "other", minutes=15)

    assert await _queue(job_store, 0) == (4, 60)
    assert await _old(job_store, 0) == 4
    for cap in (1, 2):
        assert await _queue(job_store, cap) == (1, 15)
        assert await _old(job_store, cap) == 1
    # One place is left, and the owner was never at a cap of three.
    assert await _queue(job_store, 3) == (2, 60)
    assert await _queue(job_store, 10) == (4, 60)
    assert await _old(job_store, 3) == 4


async def test_a_turn_waits_for_a_host_from_when_its_owner_left_the_cap(job_pool, job_store):
    """Not from when it was sent, nor from a later end that was no way out of the cap."""
    await _ran(job_pool, job_store, "busy", start=90, end=None)
    await _ran(job_pool, job_store, "busy", start=80, end=30)
    await _ran(job_pool, job_store, "busy", start=70, end=5)
    for _ in range(4):
        await _queued(job_pool, job_store, "busy", minutes=60)

    assert await _queue(job_store, 0) == (4, 60)
    # Three ran until 30 minutes ago, and two until 5 minutes ago.
    assert await _queue(job_store, 3) == (2, 30)
    assert await _queue(job_store, 2) == (1, 5)
    assert await _queue(job_store, 4) == (3, 60)
    # The monitor counts what has waited for ten minutes.
    assert await _old(job_store, 3) == 4
    assert await _old(job_store, 2) == 0


@pytest.mark.parametrize("cap", [0, 1])
async def test_a_turn_only_a_removed_host_could_run_does_not_wait_for_a_host(
    job_pool, job_store, cap
):
    held, _, _ = await reserve_shared_chat(job_store, user_id="busy")
    await job_pool.execute(
        "UPDATE agent_sandboxes SET state = 'stopped', container_id = 'container-aa'"
    )
    await job_pool.execute(
        "UPDATE agent_jobs SET state = 'queued', created_at = NOW() - INTERVAL '60 minutes' "
        "WHERE id = $1",
        held["id"],
    )
    # A silent host may come back, so the turn waits for it.
    await job_pool.execute(
        "UPDATE agent_runner_hosts SET status = 'offline', "
        "last_heartbeat_at = NOW() - INTERVAL '11 minutes' WHERE host = 'shared-runner'"
    )
    assert await _queue(job_store, cap) == (1, 60)

    assert await job_store.host_pool.remove_host(host="shared-runner", force=True) == "ok"
    assert await _queue(job_store, cap) == (0, 0)
    # Nor does it take the one place its owner's cap leaves from a turn that can run.
    await _queued(job_pool, job_store, "busy", minutes=20)
    assert await _queue(job_store, cap) == (1, 20)


@pytest.mark.parametrize("cap", [0, 1])
async def test_a_turn_of_a_removed_hosts_saved_sandbox_waits_for_any_host(job_pool, job_store, cap):
    job, _ = await covered(job_pool, job_store)
    turn = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id=job["user_id"], prompt="Later"
    )
    assert turn is not None
    await job_pool.execute(
        "UPDATE agent_runner_hosts SET last_heartbeat_at = NOW() - INTERVAL '11 minutes' "
        "WHERE host = 'runner-a'"
    )
    assert await job_store.host_pool.remove_host(host="runner-a", force=True) == "ok"
    assert await job_pool.fetchval("SELECT state FROM agent_sandboxes") == "cold"
    assert (await _queue(job_store, cap))[0] == 1


async def test_a_place_goes_to_a_turn_a_claim_would_hand_out(job_pool, job_store):
    await _ran(job_pool, job_store, "busy", start=90, end=None)
    held_back = await _queued(job_pool, job_store, "busy", minutes=60)
    await _queued(job_pool, job_store, "busy", minutes=20)
    await job_pool.execute(
        "UPDATE agent_jobs SET claim_retry_at = NOW() + INTERVAL '1 minute' WHERE id = $1",
        held_back,
    )
    assert await _queue(job_store, 2) == (1, 20)
    assert await _queue(job_store, 3) == (2, 60)


@pytest.mark.parametrize(
    ("own", "default", "waiting"),
    [(None, 0, (2, 60)), (None, 1, (0, 0)), (0, 1, (2, 60)), (1, 0, (0, 0)), (2, 1, (1, 60))],
)
async def test_an_accounts_own_cap_decides(job_pool, job_store, own, default, waiting):
    owner = await _account(job_pool, job_store, own)
    await _ran(job_pool, job_store, owner, start=90, end=None)
    for _ in range(2):
        await _queued(job_pool, job_store, owner, minutes=60)
    assert await _queue(job_store, default, exceptions=True) == waiting
    assert await _old(job_store, default, exceptions=True) == (2 if waiting[0] else 0)


@pytest.mark.parametrize(("own", "minutes"), [(None, 1), (0, 59), (3, 59), (1, 1)])
async def test_a_start_wait_leaves_out_the_time_at_the_cap(job_pool, job_store, own, minutes):
    """The turn was sent an hour ago and started a minute ago, a minute after a place was free."""
    before = await job_pool.fetchval("SELECT NOW() - INTERVAL '3 minutes'")
    owner = await _account(job_pool, job_store, own)
    await _ran(job_pool, job_store, owner, start=90, end=2)
    turn = await _queued(job_pool, job_store, owner, minutes=60)
    await _ran(job_pool, job_store, owner, start=1, end=0.5, job=turn)

    async def wait(**cap: Any) -> int:
        reading = await job_store.metrics.read_deployment(since=before, followed=[turn], **cap)
        (waited,) = [row.start_wait_s for row in reading.turns if row.turn_id == turn]
        return round(waited / 60)

    assert await wait() == 59
    assert await wait(max_running_turns_per_user=1, running_turn_exceptions=True) == minutes


@pytest.mark.parametrize("why", ["pinned to a dead host", "no such runtime", "no host at all"])
async def test_a_turn_no_host_serves_is_reported_while_its_owner_is_at_the_cap(
    job_pool, job_store, why
):
    """A free place would not start it, so the owner's other running turn is no reason to wait."""
    pinned = ""
    if why == "pinned to a dead host":
        parent, claim, _ = await reserve_shared_chat(job_store, user_id="busy")
        follow_up = await append_follow_up(
            job_pool, parent_job_id=parent["id"], user_id="busy", prompt="Later"
        )
        assert follow_up is not None and "error" not in follow_up
        pinned = follow_up["id"]
        await _age(job_pool, pinned, minutes=60)
        await job_pool.execute(
            "UPDATE agent_attempts SET status = 'finished', finished_at = NOW() WHERE id = $1",
            claim["attempt_id"],
        )
        await job_pool.execute("UPDATE agent_jobs SET state = 'failed' WHERE id = $1", parent["id"])
    # This one waits only for the place.
    stranded = await _queued(job_pool, job_store, "busy", minutes=60)
    await _ran(job_pool, job_store, "busy", start=90, end=None)
    assert await _health(job_store, 1) == {
        "queued": 0,
        "unavailable": 0,
        "storage_low": 0,
        "restore_failing": 0,
        "host_removed": 0,
        "running": 1,
    }

    if why == "pinned to a dead host":
        stranded = pinned
        await job_pool.execute(
            "UPDATE agent_runner_hosts SET last_heartbeat_at = NOW() - INTERVAL '10 minutes' "
            "WHERE host = 'shared-runner'"
        )
    elif why == "no such runtime":
        stranded = await _queued(job_pool, job_store, "busy", minutes=60)
        await job_pool.execute("UPDATE agent_runner_hosts SET sandbox_runtime = 'runc'")
        await job_pool.execute(
            "UPDATE agent_threads SET execution_profile = 'untrusted-kata-v1' "
            "WHERE id = (SELECT thread_id FROM agent_jobs WHERE id = $1)",
            stranded,
        )
    else:
        await job_pool.execute("DELETE FROM agent_runner_hosts")

    health = await _health(job_store, 1)
    assert health == {
        "queued": 1,
        "unavailable": 1,
        "storage_low": 0,
        "restore_failing": 0,
        "host_removed": 0,
        "running": 1,
    }
    assert queue_alarm(health) == "queued_without_host"
    # As promptly as without a cap: from the alert's age on, not from a place.
    assert (await _health(job_store, 0))["unavailable"] == 1
    await _age(job_pool, stranded, minutes=9)
    assert (await _health(job_store, 1))["unavailable"] == 0


async def test_a_turn_handed_back_again_and_again_hides_no_other(job_pool, job_store):
    """It never ran, so its end is no sign that the owner's other turns could not start."""
    for _ in range(3):
        await _queued(job_pool, job_store, "busy", minutes=60)
    await _ran(job_pool, job_store, "busy", start=0.6, end=0.5, status="aborted")
    assert await _queue(job_store, 1) == (1, 60)
    assert await _old(job_store, 1) == 3

    # One that did hold the place until its lease ran out still counts.
    await _ran(job_pool, job_store, "busy", start=8, end=5, status="superseded")
    assert await _queue(job_store, 1) == (1, 5)
    assert await _old(job_store, 1) == 0


async def test_a_start_wait_is_not_cut_short_by_a_claim_handed_back(job_pool, job_store):
    since = await job_pool.fetchval("SELECT NOW() - INTERVAL '3 minutes'")
    turn = await _queued(job_pool, job_store, "busy", minutes=60)
    await _ran(job_pool, job_store, "busy", start=2.1, end=2, status="aborted")
    await _ran(job_pool, job_store, "busy", start=1, end=0.5, job=turn)
    reading = await job_store.metrics.read_deployment(
        since=since, followed=[turn], max_running_turns_per_user=1
    )
    (waited,) = [row.start_wait_s for row in reading.turns if row.turn_id == turn]
    assert round(waited / 60) == 59


async def test_without_a_cap_no_read_looks_at_one(job_store):
    captured: list[Any] = []
    async with recorded(captured) as store:
        await _queue(store, 0)
        await _old(store, 0)
    assert not [item.query for item in captured if "max_running_turns" in item.query]
