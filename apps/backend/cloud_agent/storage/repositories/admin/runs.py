"""Postgres projections for cross-user admin observation reads.

No default path fetches a prompt, an arbitrary event payload or a raw error; content access
is a separate, single-event operation.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, override

from cloud_agent.domain.cursors import cursor_scope, encode_cursor
from cloud_agent.domain.thread_stats import TOKEN_KEY_GROUPS
from cloud_agent.domain.turn_failures import EXIT_CODE_PATTERN, FAILURE_PATTERNS
from cloud_agent.ports.admin_queries import AdminRunQueries
from cloud_agent.schemas.admin_observability import (
    AdminRun,
    AdminRunCount,
    AdminRunCounts,
    AdminRunList,
    RunCursor,
    RunFilters,
)
from cloud_agent.schemas.resources import AttemptResources, ProcessObservation, ToolCallResources
from cloud_agent.storage._sql.admin_workplace import ADMIN_WORKPLACE_SQL, works_in_sql
from cloud_agent.storage._sql.attempt_rollups import stored_step_sql, usage_event
from cloud_agent.storage._sql.rows import load_json
from cloud_agent.storage._sql.server_names import server_name_sql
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
    (SELECT COUNT(*) FROM agent_job_events e
     WHERE e.job_id = j.id AND e.event_type = 'tool_use') AS tool_calls,
    (SELECT jsonb_agg(jsonb_build_object(
                'summary', r.turn_summary,
                'received_at', r.turn_summary_received_at,
                'terminal', a.status <> 'running')
            ORDER BY a.id)
     FROM agent_attempts a
     LEFT JOIN agent_attempt_resources r ON r.attempt_id = a.id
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

# ``AttemptResources`` keys no plain column supplies: child rows, and the reducer's
# projection of ``turn_summary``.
_RESOURCE_DERIVED_FIELDS = frozenset({"tool_calls", "processes", "turn_summary"})

# Exactly the spellings the accounting understands, and numbers only, so an arbitrary object
# under a familiar usage key cannot reach the application.
_USAGE_KEYS_SQL = ", ".join(f"'{key}'" for group in TOKEN_KEY_GROUPS for key in group)
_RESOURCE_FIELDS = tuple(
    key for key in AttemptResources.model_fields if key not in _RESOURCE_DERIVED_FIELDS
)
_RESOURCE_COLUMNS = ", ".join(
    [
        *(
            f"LEFT(r.{key}, 128) AS {key}"
            if key in {"sampler_version", "process_observer"}
            else f"r.{key}"
            for key in _RESOURCE_FIELDS
        ),
        # The stored snapshot, which only the shared reducer may turn into a response.
        "r.turn_summary AS turn_summary",
    ]
)
_CALL_COLUMNS = ", ".join(
    f"LEFT({key}, 256) AS {key}" if key in {"tool_use_id", "tool_name", "timing_source"} else key
    for key in ToolCallResources.model_fields
)
_PROCESS_COLUMNS = ", ".join(
    f"LEFT({key}, 256) AS {key}" if key in {"comm", "executable"} else key
    for key in ProcessObservation.model_fields
)
_MAX_CALLS = 512
_MAX_PROCESSES = 2048


def _fold_run_resource_summary(row: dict[str, Any]) -> dict[str, Any]:
    """Fold one run row's per-attempt snapshots through the shared reducer.

    A run with no measured attempt keeps ``None``: "not measured here" is not zero.
    """
    attempts = load_json(row.pop("resource_summary_attempts", None)) or []
    row["resource_summary"] = summarize_run_resources(
        [item["summary"] for item in attempts],
        terminal_by_attempt=[bool(item["terminal"]) for item in attempts] or None,
        received_at_by_attempt=[item["received_at"] for item in attempts] or None,
    )
    return row


class PostgresAdminRunQueries(AdminRunQueries):
    """Admin-only queries, kept separate from ownership-enforcing store reads."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Use the Agent database's existing connection pool."""
        self._pool = pool

    @override
    async def list_runs(
        self,
        *,
        filters: RunFilters,
        since: datetime,
        until: datetime,
        cursor: RunCursor | None,
        limit: int,
    ) -> AdminRunList:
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

    @override
    async def count_runs(
        self, *, filters: RunFilters, since: datetime, until: datetime, step_hours: int
    ) -> AdminRunCounts:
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

    @override
    async def get_run(self, job_id: str) -> dict[str, Any] | None:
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

    @override
    async def attempts(self, job_id: str) -> list[dict[str, Any]]:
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

    @override
    async def usage_inputs(self, job_id: str) -> dict[str, Any]:
        async with read_view(self._pool) as conn:
            attempts = await conn.fetch(
                "SELECT id AS attempt_id, job_id, started_at FROM agent_attempts WHERE job_id = $1",
                job_id,
            )
            rows = await conn.fetch(
                f"""
                SELECT e.job_id, e.attempt_id, e.seq, e.event_type, e.created_at,
                       jsonb_build_object(
                           'usage', COALESCE((
                               SELECT jsonb_object_agg(key, value)
                               FROM jsonb_each(CASE
                                   WHEN jsonb_typeof(e.payload->'usage') = 'object'
                                       THEN e.payload->'usage'
                                   WHEN e.event_type = 'usage'
                                       AND jsonb_typeof(e.payload) = 'object' THEN e.payload
                                   ELSE '{{}}'::jsonb END)
                               WHERE key IN ({_USAGE_KEYS_SQL})
                                 AND jsonb_typeof(value) = 'number'
                                 AND LENGTH(value::text) <= 32
                           ), '{{}}'::jsonb),
                           'usage_id', CASE
                               WHEN jsonb_typeof(e.payload->'usage_id') = 'string'
                                 AND e.payload->>'usage_id' <> ''
                               THEN encode(sha256(convert_to(e.payload->>'usage_id', 'UTF8')), 'hex')
                           END,
                           'usage_scope', CASE WHEN e.payload->>'usage_scope' = 'attempt'
                               THEN 'attempt' END,
                           'id', CASE WHEN e.event_type = 'tool_use'
                               AND jsonb_typeof(e.payload->'id') = 'string'
                               AND e.payload->>'id' <> ''
                               THEN encode(sha256(convert_to(e.payload->>'id', 'UTF8')), 'hex')
                           END,
                           'tool_use_id', CASE WHEN e.event_type = 'tool_result'
                               AND jsonb_typeof(e.payload->'tool_use_id') = 'string'
                               AND e.payload->>'tool_use_id' <> ''
                               THEN encode(sha256(convert_to(e.payload->>'tool_use_id', 'UTF8')), 'hex')
                           END,
                           'has_text', COALESCE(e.payload->>'text', '') ~ '[^[:space:]]'
                       ) AS payload,
                       {stored_step_sql("$1")} AS step_line
                FROM agent_job_events e
                WHERE e.job_id = $1 ORDER BY e.attempt_id, e.seq
                """,
                job_id,
            )
        return {
            "job_ids": [job_id],
            "attempts": [dict(row) for row in attempts],
            "events": [usage_event(row) for row in rows],
        }

    @override
    async def resources(self, job_id: str, attempt_id: int) -> dict[str, Any] | None:
        async with read_view(self._pool) as conn:
            row = await conn.fetchrow(
                f"""
                SELECT a.id AS attempt_id, a.attempt_no, a.started_at, a.finished_at,
                       a.continuity_mode, a.context_status,
                       a.status <> 'running' AS attempt_terminal, {_RESOURCE_COLUMNS}
                FROM agent_attempts a
                LEFT JOIN agent_attempt_resources r ON r.attempt_id = a.id
                WHERE a.job_id = $1 AND a.id = $2
                """,
                job_id,
                attempt_id,
            )
            if row is None:
                return None
            telemetry = dict(row)
            telemetry["turn_summary"] = load_json(telemetry.get("turn_summary"))
            calls = await conn.fetch(
                f"SELECT {_CALL_COLUMNS} FROM agent_tool_call_resources "
                "WHERE attempt_id = $1 ORDER BY call_seq LIMIT $2",
                attempt_id,
                _MAX_CALLS + 1,
            )
            processes = await conn.fetch(
                f"SELECT {_PROCESS_COLUMNS} FROM agent_process_observations "
                "WHERE attempt_id = $1 ORDER BY process_seq LIMIT $2",
                attempt_id,
                _MAX_PROCESSES + 1,
            )
        telemetry["tool_calls"] = [dict(row) for row in calls[:_MAX_CALLS]]
        telemetry["processes"] = [dict(row) for row in processes[:_MAX_PROCESSES]]
        telemetry["tool_calls_truncated"] = bool(telemetry["tool_calls_truncated"]) or (
            len(calls) > _MAX_CALLS
        )
        telemetry["processes_truncated"] = bool(telemetry["processes_truncated"]) or (
            len(processes) > _MAX_PROCESSES
        )
        if telemetry["processes_truncated"]:
            telemetry["process_observation_complete"] = False
        return telemetry
