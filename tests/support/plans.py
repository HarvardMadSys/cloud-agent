"""How reads are planned: many runs on one connection, and the rows a plan went over.

asyncpg prepares each statement once per pooled connection, and after five runs
Postgres may switch a prepared statement to a generic plan, made without the
parameters' values. Whether a read is still planned for the values it was given
shows only after more runs than that on one connection, opened with the
service's session settings and released as its pool releases them.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import asyncpg
from tests.support.db import db_config

from cloud_agent.bootstrap.lifespan import DATABASE_SESSION_SETTINGS, _release_as_is

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

#: Past the five runs after which Postgres may choose a generic plan.
RUNS = 7

#: What every prepared statement of a read planned for its values reports.
PLANNED_EVERY_RUN = {"generic_plans": 0, "custom_plans": RUNS}


async def read_on_one_connection(
    read: Callable[[asyncpg.Pool], Awaitable[Any]], statement: str
) -> tuple[list[Any], list[dict[str, int]], str]:
    """Run ``read`` :data:`RUNS` times on a one-connection pool.

    Returns each run's answer; how each prepared statement containing
    ``statement`` was planned, in the order they were prepared; and the
    connection's ``plan_cache_mode`` afterwards, which a read must not change.
    """
    pool = await asyncpg.create_pool(
        **db_config(),
        min_size=1,
        max_size=1,
        server_settings=DATABASE_SESSION_SETTINGS,
        reset=_release_as_is,
    )
    try:
        answers = [await read(pool) for _ in range(RUNS)]
        async with pool.acquire() as conn:
            plans = await conn.fetch(
                "SELECT generic_plans, custom_plans FROM pg_prepared_statements"
                " WHERE statement LIKE $1 ORDER BY prepare_time",
                f"%{statement}%",
            )
            setting = await conn.fetchval("SHOW plan_cache_mode")
    finally:
        await pool.close()
    return answers, [dict(row) for row in plans], setting


def rows_handled(plan: dict[str, Any]) -> int:
    """The most rows that one step of ``plan`` went over in all its runs, by ``EXPLAIN ANALYZE``."""
    each_run = plan["Actual Rows"] + sum(
        plan.get(f"Rows Removed by {what}", 0) for what in ("Filter", "Join Filter")
    )
    return max(each_run * plan["Actual Loops"], *map(rows_handled, plan.get("Plans", [])), 0)
