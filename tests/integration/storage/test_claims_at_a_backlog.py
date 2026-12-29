"""What a claim costs while much work waits in its queue.

PostgreSQL plans it from statistics that are older than the backlog, and expects a few open rows.
A plan that reads one list again for each row of another is then as good as any to it.
"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

import pytest

from cloud_agent.storage.assembly import Storage

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    import asyncpg

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

#: Rows of each kind that a test fills in.
_ROWS = 1000


class _OnePool:
    """A pool of one connection, whose open transaction every claim joins."""

    def __init__(self, conn: Any) -> None:
        self._conn = conn

    @asynccontextmanager
    async def acquire(self) -> AsyncIterator[Any]:
        yield self._conn


async def _fill(conn: Any, table: str, prefix: str, **values: str) -> None:
    """:data:`_ROWS` rows of SQL ``values``, in which ``n`` counts."""
    row = {"id": f"'{prefix}-' || n"} | values
    await conn.execute(
        f"INSERT INTO {table} ({', '.join(row)}) "
        f"SELECT {', '.join(row.values())} FROM generate_series(1, {_ROWS}) n"
    )


async def _operations(conn: Any, prefix: str, state: str, *, servers: int = _ROWS) -> None:
    await _fill(
        conn,
        "agent_compute_operations",
        prefix,
        request_id=f"'{prefix}-' || n",
        fingerprint="'f'",
        kind="'inspect'",
        allocation_id=f"'{prefix}-server-' || n % {servers}",
        state=f"'{state}'",
    )


def _rows_handled(plan: dict[str, Any]) -> int:
    """The most rows that one step of ``plan`` went over in all its runs."""
    each_run = plan["Actual Rows"] + sum(
        plan.get(f"Rows Removed by {what}", 0) for what in ("Filter", "Join Filter")
    )
    return max(each_run * plan["Actual Loops"], *map(_rows_handled, plan.get("Plans", [])), 0)


async def _claim_at_a_backlog(
    pool: asyncpg.Pool,
    claim: Callable[[Storage], Awaitable[Any]],
    marker: str,
    *,
    ended: Callable[[Any], Awaitable[None]],
    due: Callable[[Any], Awaitable[None]],
    counted_since: bool,
) -> tuple[Any, int]:
    """What ``claim`` took, and the most rows that a step of its ``marker`` statement went over."""
    async with pool.acquire() as conn:
        filling = conn.transaction()
        await filling.start()
        # The rows that these refer to are left out.
        await conn.execute("SET LOCAL session_replication_role = replica")
        await ended(conn)
        await conn.execute("ANALYZE")
        await due(conn)
        if counted_since:
            await conn.execute("ANALYZE")
        sent: list[Any] = []
        claiming = conn.transaction()
        await claiming.start()
        with conn.query_logger(sent.append):
            claimed = await claim(Storage(_OnePool(conn)))
        await claiming.rollback()
        (statement,) = [each for each in sent if marker in each.query]
        plan = await conn.fetchval(
            f"EXPLAIN (ANALYZE, FORMAT JSON) {statement.query}", *statement.args
        )
        await filling.rollback()
    return claimed, _rows_handled(json.loads(plan)[0]["Plan"])


@pytest.mark.usefixtures("new_table_files")
@pytest.mark.parametrize("counted_since", [False, True])
async def test_a_server_operation_is_checked_against_those_of_its_server_alone(
    job_pool, counted_since
) -> None:
    async def ended(conn: Any) -> None:
        # With this index and a long history of each server, it looks cheaper to read every
        # operation that can hold a server than those of one.
        await conn.execute(
            "CREATE INDEX ON agent_compute_operations (state) WHERE state = 'unknown'"
        )
        await _operations(conn, "ended", "succeeded", servers=10)

    async def due(conn: Any) -> None:
        await _operations(conn, "due", "pending")
        await _operations(conn, "unclear", "unknown")

    claimed, read = await _claim_at_a_backlog(
        job_pool,
        lambda store: store.compute_resources.claim_operation(worker_id="worker"),
        "FOR UPDATE OF o SKIP LOCKED",
        ended=ended,
        due=due,
        counted_since=counted_since,
    )
    assert claimed is not None and claimed["id"].startswith("due-")
    assert read < 10 * _ROWS
