"""A turn its owner stopped opens no residency, against real Postgres.

Stop sets the job's ``cancel_requested`` flag and leaves the rest to the host:
the turn stays ``running``, and its heartbeat keeps renewing the lease while
the host releases the activation and settles the turn. Establishing a
residency read the lease and not the flag, so in that window the host could
still open a residency, or rotate the one it held, and the route that asks for
one answers with the owner's model key. It reads the flag now, through the
same live-attempt fence every relay reads.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.support.host_pool import enrol as _enrol, resident_chat as _resident_chat

if TYPE_CHECKING:
    import asyncpg

    from cloud_agent.storage.assembly import Storage
    from cloud_agent.storage.repositories.host_pool import PostgresHostPoolRepository

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_HOST = "runner-a"


async def _establish(store: Storage, job: dict, claim: dict) -> dict | None:
    """What the residency route asks for before it hands the host a key."""
    return await store.residency.establish_residency(
        thread_id=job["thread_id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        host=_HOST,
        runtime_id="claude-code",
        runtime_version=None,
        ttl_seconds=60,
    )


async def _stop(store: Storage, job: dict, claim: dict) -> None:
    """Stop the turn as its owner does: the host still holds, and renews, its lease."""
    assert await store.attempt_commands.request_cancel(job_id=job["id"], user_id="u1") == "running"
    beat = await store.attempt_commands.heartbeat(
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        lease_ttl_seconds=60,
    )
    assert beat["ok"] is True and beat["cancel_requested"] is True


async def test_a_stopped_turn_cannot_open_a_residency(
    host_pool_store: Storage, hosts: PostgresHostPoolRepository
):
    await _enrol(host_pool_store, _HOST, hosts=hosts)
    job, claim, _sandbox = await _resident_chat(host_pool_store, _HOST, hosts=hosts)

    await _stop(host_pool_store, job, claim)

    assert await _establish(host_pool_store, job, claim) is None


async def test_a_stopped_turn_cannot_rotate_its_residency(
    host_pool_db: asyncpg.Pool, host_pool_store: Storage, hosts: PostgresHostPoolRepository
):
    """Rotating mints a new generation, and the route a new key with it."""
    await _enrol(host_pool_store, _HOST, hosts=hosts)
    job, claim, _sandbox = await _resident_chat(host_pool_store, _HOST, hosts=hosts)
    held = await _establish(host_pool_store, job, claim)
    assert held is not None
    fence = {
        "job_id": job["id"],
        "attempt_id": claim["attempt_id"],
        "lease_generation": claim["lease_generation"],
        "residency_generation": held["generation"],
    }
    assert await host_pool_store.credential_queries.resolve_model_credential(**fence) is not None

    await _stop(host_pool_store, job, claim)

    assert await _establish(host_pool_store, job, claim) is None
    async with host_pool_db.acquire() as conn:
        generation = await conn.fetchval(
            "SELECT residency_generation FROM agent_thread_sandbox_memberships "
            "WHERE thread_id = $1",
            job["thread_id"],
        )
    assert generation == held["generation"]
    # The relays refuse the stopped turn by the same fence, so the two agree.
    assert await host_pool_store.credential_queries.resolve_model_credential(**fence) is None
