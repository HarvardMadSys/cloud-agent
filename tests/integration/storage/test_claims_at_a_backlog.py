"""What a claim costs while much work waits in its queue.

PostgreSQL plans it from statistics that are older than the backlog, and expects a few open rows.
A plan that reads one list again for each row of another is then as good as any to it.
"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.agent_jobs import create_job
from tests.support.goal_wakeups import arm_test_wakeup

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


async def _chats(conn: Any, prefix: str, *, turns: str, wakeups: str) -> None:
    """Chats of 50 owners, each with a turn and a goal wakeup in these states."""
    owner, chat = f"'{prefix}-owner-' || n % 50", f"'{prefix}-' || n"
    await _fill(
        conn,
        "agent_threads",
        prefix,
        user_id=owner,
        title="'chat'",
        title_source="'fallback'",
        execution_profile="'trusted-v1'",
    )
    await _fill(
        conn,
        "agent_jobs",
        prefix,
        thread_id=chat,
        user_id=owner,
        turn_no="1",
        native_turn_no="1",
        task_prompt="'go on'",
        runtime="'claude-code'",
        model="'glm-5.1'",
        state=f"'{turns}'",
    )
    await _fill(
        conn,
        "agent_goal_wakeups",
        prefix,
        thread_id=chat,
        revision="1",
        trigger="'owner'",
        trigger_ref=chat,
        state=f"'{wakeups}'",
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


@pytest.mark.usefixtures("new_table_files")
@pytest.mark.parametrize("counted_since", [False, True])
@pytest.mark.parametrize(("limit", "taken"), [(20, 0), (21, 1)])
async def test_a_claim_reads_each_goal_wakeup_once(job_pool, limit, taken, counted_since) -> None:
    """Also while every owner has as many queued turns as they may, 20 of them."""
    claimed, read = await _claim_at_a_backlog(
        job_pool,
        lambda store: store.goal_wakeups.claim_wakeups(max_queued_turns_per_user=limit, limit=1),
        "UPDATE agent_goal_wakeups",
        ended=lambda conn: _chats(conn, "ended", turns="succeeded", wakeups="processed"),
        due=lambda conn: _chats(conn, "due", turns="queued", wakeups="pending"),
        counted_since=counted_since,
    )
    assert len(claimed) == taken
    assert read < 10 * _ROWS


@pytest.mark.parametrize("per_user", [0, 5])
async def test_a_claim_holds_only_the_goal_wakeup_it_takes(job_pool, job_store, per_user) -> None:
    """Other claims, before the first is written, take the next ones."""
    armed = [
        await arm_test_wakeup(job_pool, job=await create_job(job_store, user_id=f"owner-{n}"))
        for n in range(3)
    ]
    options = {"limit": 1, "max_queued_turns_per_user": per_user}
    async with job_pool.acquire() as conn, conn.transaction():
        [first] = await Storage(_OnePool(conn)).goal_wakeups.claim_wakeups(**options)
        [second] = await job_store.goal_wakeups.claim_wakeups(**options)
        [third] = await job_store.goal_wakeups.claim_wakeups(**options)
        assert await job_store.goal_wakeups.claim_wakeups(**options) == []
    assert [first["id"], second["id"], third["id"]] == armed
