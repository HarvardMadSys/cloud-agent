"""Postgres projections for cross-user admin observation reads.

No default path fetches a prompt, an arbitrary event payload or a raw error; content access
is a separate, single-event operation.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.domain.cursors import cursor_scope, encode_cursor
from cloud_agent.domain.turn_failures import EXIT_CODE_PATTERN, FAILURE_PATTERNS
from cloud_agent.schemas.admin_observability import (
    AdminRun,
    AdminRunCount,
    AdminRunCounts,
    AdminRunList,
    RunCursor,
    RunFilters,
)
from cloud_agent.storage._sql.admin_workplace import ADMIN_WORKPLACE_SQL, works_in_sql
from cloud_agent.storage._sql.attempt_totals import JOIN_TOTALS_SQL
from cloud_agent.storage._sql.rows import load_json
from cloud_agent.storage._sql.server_names import server_name_sql
from cloud_agent.storage._sql.trajectory_events import whole_sql
from cloud_agent.storage.repositories.admin._common import filter_values, read_view
from cloud_agent_shared.turn_resources import summarize_run_resources

if TYPE_CHECKING:
    from datetime import datetime

    import asyncpg


_RUN_COLUMNS = f"""
    j.id, j.thread_id,
    CASE WHEN t.title_source IN ('generated', 'manual')
         THEN LEFT(t.title, 160) END AS title,
    j.turn_no,
    LEFT(j.user_id, 256) AS user_id, {ADMIN_WORKPLACE_SQL},
    LEFT(j.runtime, 128) AS runtime, LEFT(j.model, 256) AS model,
    LEFT(j.reasoning_effort, 64) AS reasoning_effort,
    j.model_connection_id,
    t.execution_profile, j.state, j.created_at, j.updated_at,
    ARRAY(SELECT DISTINCT LEFT(a.host_id, 256) FROM agent_attempts a
          WHERE a.job_id = j.id AND a.host_id IS NOT NULL
          ORDER BY 1) AS hosts,
    ARRAY(SELECT DISTINCT {server_name_sql("h", "a.host_id")}
          FROM agent_attempts a LEFT JOIN agent_runner_hosts h ON h.host = a.host_id
          WHERE a.job_id = j.id AND a.host_id IS NOT NULL
          ORDER BY 1) AS physical_hosts,
    (SELECT CASE WHEN COALESCE(BOOL_AND({whole_sql("a.id")}), TRUE)
                 THEN COALESCE(SUM(totals.tool_calls), 0)::integer END
     FROM agent_attempts a {JOIN_TOTALS_SQL} WHERE a.job_id = j.id) AS tool_calls,
    (SELECT jsonb_agg(jsonb_build_object(
                'window', s.facts->'member_window',
                'ended', a.status <> 'running')
            ORDER BY a.id)
     FROM agent_attempts a
     LEFT JOIN agent_spans s ON s.attempt_id = a.id AND s.no = 0
     WHERE a.job_id = j.id) AS resource_summary_attempts
"""

#: The runs created in ``[$1, $2)`` that match filters ``$3`` to ``$8``, without a Fork's copies
#: of its source's turns. The list and its counts select by this one text, so that they agree.
_LISTED_RUNS_SQL = f"""
    FROM agent_jobs j LEFT JOIN agent_threads t ON t.id = j.thread_id
    WHERE j.created_at >= $1 AND j.created_at < $2
      AND j.fork_source_job_id IS NULL
      AND ($3::text IS NULL OR j.user_id = $3)
      AND {works_in_sql("$4")}
      AND ($5::text IS NULL OR j.state = $5)
      AND ($6::text IS NULL OR j.runtime = $6)
      AND ($7::text IS NULL OR j.model = $7)
      AND ($8::text IS NULL OR EXISTS (
          SELECT 1 FROM agent_attempts a WHERE a.job_id = j.id AND a.host_id = $8
      ))
"""


def _fold_run_resource_summary(row: dict[str, Any]) -> dict[str, Any]:
    """Fold one run row's per-attempt snapshots through the shared reducer.

    A run with no measured attempt keeps ``None``: "not measured here" is not zero.
    """
    attempts = load_json(row.pop("resource_summary_attempts", None)) or []
    row["resource_summary"] = summarize_run_resources(
        [item["window"] for item in attempts],
        terminal_by_attempt=[item["ended"] for item in attempts],
    )
    return row


class PostgresAdminRunQueries:
    """Content-free run metadata and attempts, kept separate from ownership-enforcing store reads.

    Nothing here is fenced by ownership: its routes require an Agent administrator.
    """

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Use the Agent database's existing connection pool."""
        self._pool = pool

    async def list_runs(
        self,
        *,
        filters: RunFilters,
        since: datetime,
        until: datetime,
        cursor: RunCursor | None,
        limit: int,
    ) -> AdminRunList:
        """A creation-time window of runs and a keyset page within it.

        A Fork's copies of its source's turns are left out: they never ran.
        ``Storage.admin_conversations.detail`` returns them.
        """
        async with read_view(self._pool) as conn:
            rows = await conn.fetch(
                f"""
                SELECT {_RUN_COLUMNS}
                {_LISTED_RUNS_SQL}
                  AND ($9::timestamptz IS NULL OR (j.created_at, j.id) < ($9, $10::text))
                ORDER BY j.created_at DESC, j.id DESC
                LIMIT $11
                """,
                since,
                until,
                *filter_values(filters),
                cursor.created_at if cursor else None,
                cursor.job_id if cursor else None,
                limit + 1,
            )
        page = [
            AdminRun.model_validate(_fold_run_resource_summary(dict(row))) for row in rows[:limit]
        ]
        next_cursor = None
        if len(rows) > limit:
            last = page[-1]
            next_cursor = encode_cursor(
                RunCursor(
                    scope=cursor_scope(filters.model_dump()),
                    since=since,
                    until=until,
                    created_at=last.created_at,
                    job_id=last.id,
                )
            )
        return AdminRunList(runs=page, since=since, until=until, next_cursor=next_cursor)

    async def count_runs(
        self, *, filters: RunFilters, since: datetime, until: datetime, step_hours: int
    ) -> AdminRunCounts:
        """Count the runs that :meth:`list_runs` lists, by the step they were created in.

        Steps are counted from midnight UTC, so one of 24 hours is a UTC day.
        """
        async with read_view(self._pool) as conn:
            rows = await conn.fetch(
                f"""
                SELECT date_bin(make_interval(hours => $9), j.created_at,
                                TIMESTAMPTZ '2001-01-01 00:00:00+00') AS since,
                       COUNT(*) AS turns,
                       COUNT(*) FILTER (WHERE j.state = 'failed') AS failed
                {_LISTED_RUNS_SQL}
                GROUP BY 1 ORDER BY 1
                """,
                since,
                until,
                *filter_values(filters),
                step_hours,
            )
        return AdminRunCounts(
            since=since,
            until=until,
            step_hours=step_hours,
            counts=[AdminRunCount.model_validate(dict(row)) for row in rows],
        )

    async def get_run(self, job_id: str) -> dict[str, Any] | None:
        """Fetch the list's metadata fields, the session's sandbox and a failure's reason name.

        Never SELECT *, and never a failure's stored message. For a failed turn
        the reason is the name of the first failure pattern its stored message
        matches, and the exit code the message names; the message itself stays
        in the database (:mod:`cloud_agent.domain.turn_failures`).
        """
        reasons, patterns = zip(*FAILURE_PATTERNS, strict=True)
        async with read_view(self._pool) as conn:
            row = await conn.fetchrow(
                f"""SELECT {_RUN_COLUMNS},
                    (SELECT m.sandbox_id FROM agent_thread_sandbox_memberships m
                     WHERE m.thread_id = j.thread_id) AS sandbox_id,
                    CASE WHEN j.state <> 'failed' THEN NULL
                         WHEN j.detail IS NULL OR BTRIM(j.detail) = '' THEN 'not_recorded'
                         ELSE COALESCE((
                             SELECT r.reason
                             FROM unnest($2::text[], $3::text[]) WITH ORDINALITY
                                  AS r(reason, pattern, n)
                             WHERE j.detail ~ r.pattern
                             ORDER BY r.n LIMIT 1
                         ), 'unrecognized') END AS failure_reason,
                    CASE WHEN j.state = 'failed'
                         THEN substring(j.detail FROM $4)::integer END AS failure_exit_code
                FROM agent_jobs j LEFT JOIN agent_threads t ON t.id = j.thread_id
                WHERE j.id = $1""",
                job_id,
                list(reasons),
                list(patterns),
                EXIT_CODE_PATTERN,
            )
        if row is None:
            return None
        return _fold_run_resource_summary(dict(row))

    async def attempts(self, job_id: str) -> list[dict[str, Any]]:
        """Read execution identities and their server names, without credentials or failure text."""
        async with read_view(self._pool) as conn:
            rows = await conn.fetch(
                f"""
                SELECT a.id AS attempt_id, a.attempt_no, LEFT(a.host_id, 256) AS host,
                       CASE WHEN a.host_id IS NOT NULL
                            THEN {server_name_sql("h", "a.host_id")} END AS physical_host,
                       a.status, a.started_at, a.finished_at
                FROM agent_attempts a LEFT JOIN agent_runner_hosts h ON h.host = a.host_id
                WHERE a.job_id = $1 ORDER BY a.attempt_no, a.id
                """,
                job_id,
            )
        return [dict(row) for row in rows]
