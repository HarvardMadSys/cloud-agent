"""Re-enrolling a host's name ends what the machine it replaced was holding.

Registration upserts: enrolling a name again replaces its credential. The
turns the old machine held ran on worker tokens and residency credentials
that name no machine, and the name stayed enrolled, so the old machine went on
renewing their leases, and minting fresh credentials for them, until each was
cancelled. Now the replacement ends those leases in its own transaction, as a
revocation does, and the reaper finishes the work.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.support.host_pool import enrol, resident_chat

from cloud_agent.domain.host_pool import hash_secret

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage
    from cloud_agent.storage.repositories.host_pool import PostgresHostPoolRepository

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _leases(db, attempt_id: int, thread_id: str) -> tuple[bool, bool]:
    """Whether the attempt's lease and the chat's residency lease are still unexpired."""
    async with db.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT a.lease_expires_at > clock_timestamp() AS attempt,
                   m.residency_lease_expires_at > clock_timestamp() AS residency
            FROM agent_attempts a, agent_thread_sandbox_memberships m
            WHERE a.id = $1 AND m.thread_id = $2
            """,
            attempt_id,
            thread_id,
        )
    return bool(row["attempt"]), bool(row["residency"])


async def _held_chat(
    store: Storage, hosts: PostgresHostPoolRepository, host: str
) -> tuple[dict, dict, dict]:
    """A chat running on ``host`` with a hot residency: its job, claim and fence."""
    job, claim, _sandbox = await resident_chat(store, host, hosts=hosts)
    fence = {"attempt_id": claim["attempt_id"], "lease_generation": claim["lease_generation"]}
    residency = await store.residency.establish_residency(
        thread_id=job["thread_id"],
        **fence,
        host=host,
        runtime_id="claude-code",
        runtime_version=None,
        ttl_seconds=600,
    )
    assert residency is not None
    return job, claim, fence


async def test_a_replaced_machine_keeps_nothing_it_was_holding(
    host_pool_db, host_pool_store, hosts: PostgresHostPoolRepository
):
    await enrol(host_pool_store, "runner-a", hosts=hosts)
    job, claim, fence = await _held_chat(host_pool_store, hosts, "runner-a")
    assert await _leases(host_pool_db, claim["attempt_id"], job["thread_id"]) == (True, True)

    await hosts.register_host(host="runner-a", credential_hash=hash_secret("rebuilt-runner-a"))

    assert await _leases(host_pool_db, claim["attempt_id"], job["thread_id"]) == (False, False)
    # Its worker token keeps nothing going, and earns nothing new.
    assert await host_pool_store.attempt_commands.heartbeat(**fence, lease_ttl_seconds=600) == {
        "ok": False
    }
    assert (
        await host_pool_store.credential_queries.resolve_model_credential(job_id=job["id"], **fence)
        is None
    )
    assert (
        await host_pool_store.residency.establish_residency(
            thread_id=job["thread_id"],
            **fence,
            host="runner-a",
            runtime_id="claude-code",
            runtime_version=None,
            ttl_seconds=600,
        )
        is None
    )
    # The reaper finishes it, residency first, as after a revocation.
    lapsed = await host_pool_store.residency.reap_expired_residencies()
    assert [row["thread_id"] for row in lapsed] == [job["thread_id"]]
    reaped = await host_pool_store.attempt_commands.reap_expired(max_attempts=3)
    assert [row["attempt_id"] for row in reaped] == [claim["attempt_id"]]


async def test_a_first_enrollment_leaves_every_other_machines_work_alone(
    host_pool_db, host_pool_store, hosts: PostgresHostPoolRepository
):
    await enrol(host_pool_store, "runner-a", hosts=hosts)
    job, claim, fence = await _held_chat(host_pool_store, hosts, "runner-a")

    await enrol(host_pool_store, "runner-b", hosts=hosts)

    assert await _leases(host_pool_db, claim["attempt_id"], job["thread_id"]) == (True, True)
    assert (await host_pool_store.attempt_commands.heartbeat(**fence, lease_ttl_seconds=600))[
        "ok"
    ] is True
