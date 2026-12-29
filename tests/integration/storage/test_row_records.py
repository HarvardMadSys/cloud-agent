"""What the recorder of rows and locks sees of a call, and what it refuses."""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING

import pytest
from tests.support.row_records import recorder

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import asyncpg

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_INSERT = (
    "INSERT INTO agent_compute_allocations (id, name, provider_id, mode, observed_state) "
    "SELECT replace(gen_random_uuid()::text, '-', ''), 'rows', 'p', 'provision', 'ready' "
    "FROM generate_series(1, $1)"
)


async def test_a_record_lists_locks_in_order_then_changes(job_pool) -> None:
    async with job_pool.acquire() as conn:
        await conn.execute(_INSERT, 1)
    async with (
        recorder(job_pool, delays_s={60}) as watched,
        watched.watching(),
        watched.pool.acquire() as conn,
        conn.transaction(),
    ):
        await conn.execute("SELECT pg_advisory_xact_lock_shared(1), pg_advisory_xact_lock(2)")
        await conn.execute("SELECT 1 FROM agent_compute_allocations FOR KEY SHARE")
        await conn.execute(
            "UPDATE agent_compute_allocations SET observed_state = 'released', "
            "observed_at = created_at, expires_at = NOW() + INTERVAL '1 minute', "
            "updated_at = NOW(), name = replace(gen_random_uuid()::text, '-', '')"
        )
    assert (
        watched.text
        == """locks, in order
  - advisory lock: exclusive
    advisory lock: share
  - agent_compute_allocations #1: key share
  - agent_compute_allocations #1: no key update

rows
agent_compute_allocations #1: updated
  name: "rows" -> "random-1"
  observed_state: "ready" -> "released"
  expires_at: null -> in 60 s
  observed_at: null -> = created_at, updated_at
  renewed updated_at
"""
    )


async def _on_two_connections(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as first, first.transaction(), pool.acquire() as second:
        await first.execute("SELECT 1")
        await second.execute("SELECT 1")


async def _on_two_connections_unnoticed(pool: asyncpg.Pool) -> None:
    with contextlib.suppress(AssertionError):
        await _on_two_connections(pool)


async def _prepared(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as conn:
        await conn.prepare("SELECT 1")


async def _through_a_cursor(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as conn, conn.transaction():
        async for _ in conn.cursor("SELECT 1"):
            pass


async def _two_rows_at_once(pool: asyncpg.Pool) -> None:
    await pool.execute(_INSERT, 2)


async def _an_unknown_delay(pool: asyncpg.Pool) -> None:
    await pool.execute(_INSERT, 1)
    await pool.execute(
        "UPDATE agent_compute_allocations SET expires_at = NOW() + INTERVAL '61 seconds'"
    )


@pytest.mark.parametrize(
    ("call", "refusal"),
    [
        (_on_two_connections, "two connections"),
        (_on_two_connections_unnoticed, "two connections"),
        (_prepared, "does not see"),
        (_through_a_cursor, "does not see"),
        (_two_rows_at_once, "nothing tells which of two agent_compute_allocations is older"),
        (_an_unknown_delay, "none of the known delays"),
    ],
)
async def test_what_a_record_cannot_tell_is_refused(
    job_pool, call: Callable[[asyncpg.Pool], Awaitable[None]], refusal: str
) -> None:
    async with recorder(job_pool, delays_s={60}) as watched:
        with pytest.raises(AssertionError, match=refusal):
            async with watched.watching():
                await call(watched.pool)
