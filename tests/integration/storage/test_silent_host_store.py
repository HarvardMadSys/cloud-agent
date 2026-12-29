"""Real Postgres checks for the groups of a Host that stopped heartbeating."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import pytest
from tests.support.agent_jobs import shared_claim_attestation as _shared_claim_attestation
from tests.support.db import wait_for_lock_wait
from tests.support.follow_ups import append_follow_up
from tests.support.sandbox_restores import (
    ARCHIVE_HOST as _ARCHIVE_HOST,
    BASE as _BASE,
    RESTORE_HOST as _RESTORE_HOST,
    ROW_NOT_SHARED_LIVE as _ROW_NOT_SHARED_LIVE,
    claim_on_host as _claim,
    covered as _covered,
    enrol_host as _host,
    register_again as _register_again,
    settled_stopped_group as _settled_stopped_group,
    state as _state,
)

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _silent_for(pool, seconds: int, host: str = "runner-a") -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_runner_hosts SET last_heartbeat_at = NOW() - make_interval(secs => $2) "
            "WHERE host = $1",
            host,
            seconds,
        )


async def _follow_up(pool, job: dict) -> dict:
    follow_up = await append_follow_up(
        pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None
    return follow_up


async def test_another_host_takes_a_long_silent_hosts_covered_group_at_its_claim(
    job_pool, job_store: Storage
):
    """A machine that died does not keep its chats waiting for its return."""
    job, _ = await _covered(job_pool, job_store)
    follow_up = await _follow_up(job_pool, job)
    await _host(job_store, "runner-c", _RESTORE_HOST)

    await _silent_for(job_pool, 600)
    assert await _claim(job_store, "runner-c", _RESTORE_HOST) is None
    assert (await _state(job_pool))["state"] == "stopped"

    await _silent_for(job_pool, 7200)
    claim = await _claim(job_store, "runner-c", _RESTORE_HOST)

    assert claim is not None and claim["id"] == follow_up["id"]
    state = await _state(job_pool)
    assert state["state"] == "restoring" and state["host"] == "runner-c"
    # It keeps its credential: it may only be partitioned.
    assert (await job_store.host_pool.get_host(host="runner-a"))["enrolled"]


async def test_a_host_that_registered_again_keeps_its_group_until_its_first_heartbeat(
    job_pool, job_store: Storage
):
    """Its heartbeat starts over; one that then stays silent loses the group after all."""
    job, _ = await _covered(job_pool, job_store)
    follow_up = await _follow_up(job_pool, job)
    await _host(job_store, "runner-c", _RESTORE_HOST)
    await _register_again(job_pool, job_store, "runner-a")

    assert await _claim(job_store, "runner-c", _RESTORE_HOST) is None
    state = await _state(job_pool)
    assert state["state"] == "stopped" and state["host"] == "runner-a"

    await job_pool.execute(
        "UPDATE agent_runner_hosts SET last_seen_at = NOW() - INTERVAL '2 hours' "
        "WHERE host = 'runner-a'"
    )
    claim = await _claim(job_store, "runner-c", _RESTORE_HOST)
    assert claim is not None and claim["id"] == follow_up["id"]


async def test_a_silent_host_with_no_other_host_continues_with_its_group_on_return(
    job_pool, job_store: Storage
):
    """Nothing moves without a taker, so the Host that comes back still has it."""
    job, group = await _covered(job_pool, job_store)
    follow_up = await _follow_up(job_pool, job)
    await _silent_for(job_pool, 7200)
    # A host that cannot restore takes nothing.
    await _host(job_store, "runner-b", _ROW_NOT_SHARED_LIVE)
    assert await _claim(job_store, "runner-b", _ARCHIVE_HOST) is None

    await _silent_for(job_pool, 0)
    claim = await _claim(job_store, "runner-a", _ARCHIVE_HOST)

    assert claim is not None and claim["id"] == follow_up["id"]
    state = await _state(job_pool)
    assert state["state"] == "stopped" and state["host"] == "runner-a"
    assert state["container_id"] == group["container_id"]


async def test_a_claim_that_finds_no_slot_leaves_the_group_with_its_silent_host(
    job_pool, job_store: Storage
):
    job, _ = await _covered(job_pool, job_store)
    await _follow_up(job_pool, job)
    await _host(job_store, "runner-c", _RESTORE_HOST)
    await _silent_for(job_pool, 7200)

    # A stale credential is refused at the slot, after the hand-over.
    refused = await job_store.attempt_commands.claim_job(
        worker_id="runner-c-worker",
        lease_ttl_seconds=60,
        host="runner-c",
        host_credential_hash="stale-hash",
        claim_attestation={
            **_shared_claim_attestation(),
            "sandbox_image_digest": _BASE,
            "runner_capabilities": _RESTORE_HOST,
            "sandbox_archive_settings_applied_revision": 1,
        },
    )

    assert refused is None
    state = await _state(job_pool)
    assert state["state"] == "stopped" and state["host"] == "runner-a"


async def test_a_silent_hosts_group_without_a_covering_checkpoint_stays(
    job_pool, job_store: Storage
):
    job, _ = await _settled_stopped_group(job_pool, job_store)
    await _follow_up(job_pool, job)
    await _host(job_store, "runner-c", _RESTORE_HOST)
    await _silent_for(job_pool, 7200)

    assert await _claim(job_store, "runner-c", _RESTORE_HOST) is None
    assert (await _state(job_pool))["state"] == "stopped"


async def test_a_turn_a_host_claimed_before_going_silent_keeps_its_group(
    job_pool, job_store: Storage
):
    """The reaper requeues that turn first; only then may the group move."""
    job, _ = await _covered(job_pool, job_store)
    await _follow_up(job_pool, job)
    assert await _claim(job_store, "runner-a", _ARCHIVE_HOST) is not None
    await _host(job_store, "runner-c", _RESTORE_HOST)

    await _silent_for(job_pool, 7200)

    assert await _claim(job_store, "runner-c", _RESTORE_HOST) is None
    assert (await _state(job_pool))["state"] == "stopped"


async def test_silent_hosts_are_taken_offline_in_the_order_a_save_locks_them(
    job_pool, job_store: Storage
):
    """A save of two servers locks them by name, and must not wait for what waits for it."""
    for host in ("runner-z", "runner-a"):
        await _host(job_store, host, _RESTORE_HOST)
        await _silent_for(job_pool, 600, host)

    async with job_pool.acquire() as conn, conn.transaction():
        await conn.execute("SELECT 1 FROM agent_runner_hosts WHERE host = 'runner-a' FOR UPDATE")
        reaping = asyncio.create_task(
            job_store.host_pool.reap_offline_hosts(interval_seconds=15, missed_intervals=3)
        )
        await wait_for_lock_wait(job_pool, "status = 'offline'")
        await conn.execute(
            "SELECT 1 FROM agent_runner_hosts WHERE host = 'runner-z' FOR UPDATE NOWAIT"
        )

    assert set(await reaping) == {"runner-a", "runner-z"}
