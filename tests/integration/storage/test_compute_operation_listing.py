"""Which operations stay listed behind the inspections that every live server gets.

The Servers page and the Overview learn that a server's renewal or update stopped only here.
"""

from __future__ import annotations

import pytest
from tests.support.compute_resources import resource

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _add(db, allocation_id: str, kind: str, state: str, *, minutes_ago: int) -> str:
    name = f"{kind}-{state}-{minutes_ago}"
    async with db.acquire() as conn:
        await conn.execute(
            """INSERT INTO agent_compute_operations
               (id,request_id,fingerprint,kind,allocation_id,state,step,created_at)
               VALUES ($1,$1,$1,$2,$3,$4,'done',NOW() - make_interval(mins => $5))""",
            name,
            kind,
            allocation_id,
            state,
            minutes_ago,
        )
    return name


async def _inspect_another_server(db, store) -> None:
    """Enough newer rows to fill the window of recent operations."""
    _, _, other = await resource(store, name="busy")
    async with db.acquire() as conn:
        await conn.execute(
            """INSERT INTO agent_compute_operations
               (id,request_id,fingerprint,kind,allocation_id,state,step,created_at)
               SELECT 'inspection-' || n, 'inspect:busy:' || n, 'inspect', 'inspect',
                      $1, 'succeeded', 'observed', NOW() + make_interval(secs => n)
               FROM generate_series(1, 200) AS n""",
            other["allocation_id"],
        )


async def _older(store) -> set[str]:
    listed = await store.compute_resources.list_operations()
    return {row["id"] for row in listed if not row["id"].startswith("inspection-")}


@pytest.mark.parametrize("kind", ["extend", "upgrade", "rotate", "retire"])
@pytest.mark.parametrize("state", ["failed", "blocked"])
async def test_what_stopped_last_on_a_live_server_stays_listed(
    host_pool_db, host_pool_store, kind, state
):
    allocation_id, _, _ = await resource(host_pool_store, name="maple")
    await _add(host_pool_db, allocation_id, kind, "failed", minutes_ago=90)
    last = await _add(host_pool_db, allocation_id, kind, state, minutes_ago=60)
    await _inspect_another_server(host_pool_db, host_pool_store)

    assert await _older(host_pool_store) == {last}


@pytest.mark.parametrize("kind", ["extend", "upgrade", "rotate"])
async def test_what_a_later_operation_made_up_for_ages_out(host_pool_db, host_pool_store, kind):
    """A renewal does by another one; an update or a replacement makes up for everything."""
    allocation_id, _, _ = await resource(host_pool_store, name="maple")
    await _add(host_pool_db, allocation_id, "extend", "failed", minutes_ago=60)
    await _add(host_pool_db, allocation_id, kind, "succeeded", minutes_ago=30)
    await _inspect_another_server(host_pool_db, host_pool_store)

    assert await _older(host_pool_store) == set()


@pytest.mark.parametrize("kind", ["upgrade", "rotate"])
async def test_a_success_counts_although_a_newer_one_of_its_kind_stopped(
    host_pool_db, host_pool_store, kind
):
    allocation_id, _, _ = await resource(host_pool_store, name="maple")
    await _add(host_pool_db, allocation_id, "extend", "failed", minutes_ago=90)
    await _add(host_pool_db, allocation_id, kind, "succeeded", minutes_ago=60)
    last = await _add(host_pool_db, allocation_id, kind, "failed", minutes_ago=30)
    await _inspect_another_server(host_pool_db, host_pool_store)

    assert await _older(host_pool_store) == {last}


async def test_what_stopped_on_a_server_that_is_gone_ages_out(host_pool_db, host_pool_store):
    allocation_id, _, _ = await resource(host_pool_store, name="maple")
    await _add(host_pool_db, allocation_id, "extend", "failed", minutes_ago=60)
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_allocations SET observed_state='terminated' WHERE id=$1",
            allocation_id,
        )
    await _inspect_another_server(host_pool_db, host_pool_store)

    assert await _older(host_pool_store) == set()
