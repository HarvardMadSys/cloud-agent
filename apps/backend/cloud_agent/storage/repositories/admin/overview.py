"""The admin Overview's counts: applications waiting, and turns that failed.

Each is one bounded aggregate over an indexed column. The applications are
counted as the Users page counts its Waiting view
(``agent_local_admissions.status``), and the turns as the admin runs list
selects them for ``state=failed`` in a creation-time window, so the Overview's
number and the list it links to agree.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime

    import asyncpg


class PostgresAdminOverviewQueries:
    """Read-only counts for the admin Overview."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Use the Agent database's existing connection pool."""
        self._pool = pool

    async def pending_applications(self) -> tuple[int, datetime | None]:
        """How many applications wait for review, and when the oldest was submitted."""
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT count(*) AS waiting, min(submitted_at) AS oldest "
                "FROM agent_local_admissions WHERE status = 'pending'"
            )
        if row is None:  # pragma: no cover - an aggregate always returns a row
            return 0, None
        return int(row["waiting"]), row["oldest"]

    async def failed_turns(self, *, since: datetime, until: datetime) -> int:
        """How many turns created in ``[since, until)`` ended failed."""
        async with self._pool.acquire() as conn:
            count = await conn.fetchval(
                "SELECT count(*) FROM agent_jobs "
                "WHERE state = 'failed' AND created_at >= $1 AND created_at < $2",
                since,
                until,
            )
        return int(count or 0)
