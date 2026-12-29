"""Reading what was recorded of the turns."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.domain.trajectory import AttemptTime, AttemptTrajectory
from cloud_agent.storage._sql.trajectory import SPAN_COLUMNS_SQL, span_of_row

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

    import asyncpg

    from cloud_agent_shared.trajectory.facts import Kind

#: The columns of :class:`AttemptTime` for the attempt ``a``, whose tools' time is ``tools``.
_TIME_COLUMNS = """
    a.id, a.attempt_no AS no, a.status, a.continuity_mode, a.context_status,
    a.started_at, a.finished_at, tools.ms AS tools_ms, tools.exact AS tools_exact
"""

#: How long at least one tool call of the attempt ``a`` ran, in milliseconds since 1970, which no
#: length a sandbox may claim takes out of range. A call that returned while its work went on took
#: until then. One whose only record says that it is over took no time that anybody knows of: a plan
#: that Codex changed, for one.
_TOOLS_SQL = """
    LATERAL (
        SELECT COALESCE(BOOL_AND(call.exact) FILTER (WHERE call.ran IS NOT NULL), FALSE) AS exact,
               CASE WHEN BOOL_AND(call.ran IS NOT NULL OR call.untold) THEN (
                   SELECT COALESCE(SUM(UPPER(busy) - LOWER(busy)), 0)::bigint
                   FROM UNNEST(RANGE_AGG(call.ran)) AS busy
               ) WHEN COUNT(*) = 0 AND EXISTS (
                   SELECT FROM agent_spans WHERE attempt_id = a.id
               ) THEN 0 END AS ms
        FROM (
            SELECT exact, ms IS NULL AND ended IS NOT DISTINCT FROM opened AS untold,
                   CASE WHEN started + ms IS NOT NULL THEN INT8RANGE(started, started + ms) END
                       AS ran
            FROM (
                SELECT opened, ended,
                       CASE WHEN facts ? 'returned_ms' THEN facts ? 'returned_exact'
                            ELSE clock = 'exact' END AS exact,
                       FLOOR(EXTRACT(EPOCH FROM started_at) * 1000)::bigint AS started,
                       COALESCE((facts->'returned_ms')::bigint, duration_ms) AS ms
                FROM agent_spans WHERE attempt_id = a.id AND kind = 'tool'
            ) AS tool
        ) AS call
    ) AS tools
"""

#: Up to ``$3`` attempts, and one row more for each turn that may have none.
_TIMES_SQL = f"""
    SELECT job.id AS job_id, {_TIME_COLUMNS}
    FROM agent_jobs job
    JOIN agent_threads thread ON thread.id = job.thread_id
    LEFT JOIN agent_attempts a ON a.job_id = job.id
    LEFT JOIN {_TOOLS_SQL} ON TRUE
    WHERE job.id = ANY($1::text[]) AND job.user_id = $2 AND thread.deleted_at IS NULL
    ORDER BY job.id, a.attempt_no, a.id
    LIMIT $3 + CARDINALITY($1)
"""

_ATTEMPT_SQL = f"""
    SELECT {_TIME_COLUMNS} FROM agent_attempts a, {_TOOLS_SQL} WHERE a.id = $1 AND a.job_id = $2
"""

_SPANS_SQL = f"""
    SELECT {SPAN_COLUMNS_SQL} FROM agent_spans
    WHERE attempt_id = $1 AND kind = ANY($2::text[])
    ORDER BY opened, no
    LIMIT $3
"""


class PostgresTrajectoryRepository:
    """Turns as the spans that were recorded of them."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    async def times(
        self, job_ids: Sequence[str], *, user_id: str, limit: int
    ) -> dict[str, list[AttemptTime]]:
        """The attempts of each of the user's turns ``job_ids``, oldest first.

        A turn that is not the user's, or that is in a deleted conversation, is left out. An
        answer with ``limit`` attempts or more can lack some.
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(_TIMES_SQL, job_ids, user_id, limit)
        times: dict[str, list[AttemptTime]] = {}
        for row in rows:
            attempts = times.setdefault(row["job_id"], [])
            if row["id"] is not None:
                attempts.append(_time_of_row(row))
        return times

    async def attempt(
        self, *, job_id: str, attempt_id: int, kinds: Collection[Kind], limit: int
    ) -> AttemptTrajectory | None:
        """The attempt with its first ``limit`` spans of ``kinds``, or None if the turn has no such.

        The caller has checked who may read the turn.
        """
        async with self._pool.acquire() as conn:
            # First, so that an attempt that ends meanwhile still reads as running, and is read
            # again.
            row = await conn.fetchrow(_ATTEMPT_SQL, attempt_id, job_id)
            if row is None:
                return None
            spans = await conn.fetch(_SPANS_SQL, attempt_id, list(kinds), limit + 1)
        return AttemptTrajectory(
            time=_time_of_row(row),
            spans=tuple(map(span_of_row, spans[:limit])),
            cut=len(spans) > limit,
        )


def _time_of_row(row: Any) -> AttemptTime:
    return AttemptTime(**{name: row[name] for name in AttemptTime.__slots__})
