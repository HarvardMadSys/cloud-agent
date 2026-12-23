"""What the admin read models share."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    import asyncpg

    from cloud_agent.schemas.admin_observability import RunFilters


@asynccontextmanager
async def read_view(pool: asyncpg.Pool) -> AsyncIterator[asyncpg.Connection]:
    """One read-only, repeatable-read view whose statements run five seconds at most.

    Most of its statements bind each filter an administrator may set as
    ``$n IS NULL OR column = $n``. The plan PostgreSQL caches for any values estimates one row
    for that, and reads a whole window to sort it; planned for the values bound, the same
    statement follows an index and stops at its limit.
    """
    async with (
        pool.acquire() as conn,
        conn.transaction(isolation="repeatable_read", readonly=True),
    ):
        await conn.execute(
            "SET LOCAL statement_timeout = '5s'; SET LOCAL plan_cache_mode = 'force_custom_plan'"
        )
        yield conn


def filter_values(filters: RunFilters) -> tuple[str | None, ...]:
    """The filters in the order the run and conversation statements bind them."""
    return (
        filters.user_id,
        filters.repo,
        filters.state,
        filters.runtime,
        filters.model,
        filters.host,
    )
