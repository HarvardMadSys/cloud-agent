"""Bounded Postgres reads for cross-task usage aggregation.

A selection reads a job cohort and its attempts' usage in one repeatable-read view. An
attempt's usage is its thread-stats rollup, cached against its newest event; a missing or
stale one is reduced in the same read and stored afterwards. Every owner's sums come from
one statement over the rollups that are current, and only the other runs are read as rows.

The statements are module constants so that a plan review exercises what the route runs.
"""

from __future__ import annotations

import time
from contextlib import aclosing
from typing import TYPE_CHECKING, Any, override

from cloud_agent.domain.execution import TERMINAL_STATES
from cloud_agent.domain.thread_stats import (
    ATTEMPT_ROLLUP_VERSION,
    DISJOINT_INPUT_RUNTIMES,
    INCLUSIVE_INPUT_RUNTIMES,
)
from cloud_agent.logging_utils import get_logger
from cloud_agent.ports.admin_queries import (
    AdminUsageQueries,
    OwnerSumsPart,
    UsageQueryTooLarge,
    UsageQueryUnavailable,
)
from cloud_agent.storage._sql.attempt_rollups import (
    STALE_STATE_SQL,
    RefreshedRollups,
    partition_attempt_rollups,
    refresh_attempt_rollups,
    store_attempt_rollups,
)
from cloud_agent.storage.repositories.admin._common import read_view
from cloud_agent.usage.sums import USAGE_METRICS

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, AsyncIterator
    from datetime import date, datetime

    import asyncpg

    from cloud_agent.domain.thread_stats import AttemptStatsRollup

logger = get_logger(__name__)

#: Identities are returned whole: truncated, two models could merge into one group and a
#: filter link would match nothing.
_JOB_COLUMNS = """
    j.id, j.user_id, j.thread_id, j.model, j.runtime, t.repo, j.state, j.created_at
"""

_FILTERS_SQL = """
      AND ($3::text IS NULL OR j.user_id = $3)
      AND ($4::text IS NULL OR j.model = $4)
      AND ($5::text IS NULL OR j.runtime = $5)
      AND ($6::text IS NULL OR t.repo = $6)
"""

#: The runs created in ``[$1, $2)`` and matching filters ``$3`` to ``$6``, without a Fork's
#: copies of its source's turns.
_SELECTED_RUNS_SQL = f"""
    FROM agent_jobs j JOIN agent_threads t ON t.id = j.thread_id
    WHERE j.created_at >= $1 AND j.created_at < $2
      AND j.fork_source_job_id IS NULL
    {_FILTERS_SQL}
"""

_COHORT_SQL = f"""
    SELECT {_JOB_COLUMNS}
    {_SELECTED_RUNS_SQL}
    ORDER BY j.created_at, j.id
    LIMIT $7
"""

#: The same cohort in ``(created_at, id)`` order after a keyset, optionally narrowed to some
#: conversations or runs, for a history too large for one selection.
_COHORT_BATCH_SQL = f"""
    SELECT {_JOB_COLUMNS}
    {_SELECTED_RUNS_SQL}
      AND ($8::text[] IS NULL OR j.thread_id = ANY($8::text[]))
      AND ($9::timestamptz IS NULL OR (j.created_at, j.id) > ($9::timestamptz, $10::text))
      AND ($11::text[] IS NULL OR j.id = ANY($11::text[]))
    ORDER BY j.created_at, j.id
    LIMIT $7
"""


#: How many attempts the selection holds, counted before any is read.
_ATTEMPT_COUNT_SQL = """
    SELECT COUNT(*)
    FROM agent_attempts a
    WHERE a.job_id = ANY($1::text[])
"""

#: Each attempt of the cohort, its newest event, its cached rollup and, when
#: that is stale, the state to resume it from.
_ATTEMPT_ROLLUPS_SQL = f"""
    SELECT a.job_id,
           a.id AS attempt_id,
           a.attempt_no,
           latest.event_seq,
           rollup.event_seq AS rollup_event_seq,
           rollup.reducer_version,
           rollup.rollup,
           {STALE_STATE_SQL}
    FROM agent_attempts a
    LEFT JOIN LATERAL (
        SELECT e.seq AS event_seq
        FROM agent_job_events e
        WHERE e.attempt_id = a.id
        ORDER BY e.seq DESC
        LIMIT 1
    ) latest ON TRUE
    LEFT JOIN agent_attempt_thread_stats rollup ON rollup.attempt_id = a.id
    WHERE a.job_id = ANY($1::text[])
    ORDER BY a.job_id, a.attempt_no
"""


def _counter_sql(name: str) -> str:
    """One counter of the rollup ``r``; ``NULL`` where the agent reported none."""
    value = f"r.rollup->'{name}'"
    return f"CASE WHEN jsonb_typeof({value}) = 'number' THEN ({value})::numeric END"


#: What one reporting attempt adds to each metric, as ``summarize_runtime_job`` counts it:
#: input is known only where the runtime's counters (``$4`` inclusive, ``$5`` disjoint) say.
_METRICS_SQL = {
    "tokens_in": f"""CASE
                       WHEN j.runtime = ANY($4::text[]) THEN {_counter_sql("input_tokens")}
                       WHEN j.runtime = ANY($5::text[]) THEN {_counter_sql("input_tokens")}
                           + {_counter_sql("cache_read_tokens")}
                           + {_counter_sql("cache_write_tokens")}
                   END""",
    "tokens_out": _counter_sql("output_tokens"),
    "cache_read": _counter_sql("cache_read_tokens"),
    "cache_write": _counter_sql("cache_write_tokens"),
    "reasoning": _counter_sql("reasoning_tokens"),
}

#: Each owner's runs created in ``[$1, $2)``, summed as ``AdminUsageAggregate`` counts them, a
#: Fork's copies left out. A run is summed here only when the rollup of every attempt with events
#: is current; the ids of an owner's other runs come in a row of their own (``stale``).
_OWNER_SUMS_SQL = f"""
    WITH runs AS (
        SELECT j.id, NULLIF(j.user_id, '') AS user_id, j.state = ANY($3::text[]) AS ended, usage.*
        FROM agent_jobs j
        CROSS JOIN LATERAL (
            SELECT COALESCE(BOOL_OR(
                       latest.event_seq IS NOT NULL
                       AND (r.event_seq IS DISTINCT FROM latest.event_seq
                            OR r.reducer_version <> $6
                            OR jsonb_typeof(r.rollup->'saw_usage') IS DISTINCT FROM 'boolean')
                   ), FALSE) AS stale,
                   COUNT(*) AS attempts,
                   COUNT(report.seen) AS reports,
                   {", ".join(f"SUM(report.{m}) AS {m}, COUNT(report.{m}) AS {m}_known" for m in _METRICS_SQL)}
            FROM agent_attempts a
            LEFT JOIN LATERAL (
                SELECT e.seq AS event_seq
                FROM agent_job_events e
                WHERE e.attempt_id = a.id
                ORDER BY e.seq DESC
                LIMIT 1
            ) latest ON TRUE
            LEFT JOIN agent_attempt_thread_stats r ON r.attempt_id = a.id
            LEFT JOIN LATERAL (
                SELECT TRUE AS seen, {", ".join(f"{sql} AS {m}" for m, sql in _METRICS_SQL.items())}
                WHERE latest.event_seq IS NOT NULL AND r.rollup->'saw_usage' = 'true'::jsonb
            ) report ON TRUE
            WHERE a.job_id = j.id
        ) usage
        WHERE j.created_at >= $1 AND j.created_at < $2
          AND j.fork_source_job_id IS NULL
    )
    SELECT user_id,
           stale,
           COUNT(*) AS run_count,
           COUNT(*) FILTER (WHERE NOT ended) AS active_runs,
           COUNT(*) FILTER (WHERE reports = 0 AND NOT ended) AS pending,
           COUNT(*) FILTER (WHERE reports = 0 AND ended) AS unavailable,
           COUNT(*) FILTER (WHERE reports > 0 AND reports < attempts AND ended) AS partial,
           SUM(reports) AS reports,
           {", ".join(f"SUM({m}) AS {m}, SUM({m}_known) AS {m}_known" for m in _METRICS_SQL)},
           ARRAY_AGG(id) FILTER (WHERE stale) AS stale_ids
    FROM runs
    GROUP BY user_id, stale
"""

#: The two states People shows for each account a user breakdown names.
_ACCOUNT_STATES_SQL = """
    SELECT a.id, a.status, m.status AS admission
    FROM agent_local_accounts a
    JOIN agent_local_admissions m ON m.account_id = a.id
    WHERE a.id = ANY($1::text[])
"""

#: The relay's record of provided-model requests over whole UTC days ``[$1, $2]``, narrowed by
#: account ``$3`` and model ``$4``: their sum, and the part for each account of ``$5`` and each
#: model of ``$6``.
_PROVIDED_COST_SQL = """
    SELECT CASE GROUPING(user_id, model) WHEN 3 THEN 'total' WHEN 1 THEN 'user' ELSE 'model' END
               AS level,
           user_id,
           model,
           COALESCE(SUM(cost_microusd), 0)::bigint AS cost_microusd,
           COALESCE(SUM(requests), 0)::bigint AS requests,
           COALESCE(SUM(estimated_requests), 0)::bigint AS estimated_requests
    FROM agent_operator_model_usage
    WHERE day BETWEEN $1 AND $2 AND requests > 0
      AND ($3::text IS NULL OR user_id = $3)
      AND ($4::text IS NULL OR model = $4)
    GROUP BY GROUPING SETS ((), (user_id), (model))
    HAVING GROUPING(user_id, model) = 3
        OR (GROUPING(user_id) = 0 AND user_id = ANY($5::text[]))
        OR (GROUPING(model) = 0 AND model = ANY($6::text[]))
"""


#: The smallest batch a batched read shrinks to before refusing.
MIN_BATCH_RUNS = 100


class PostgresAdminUsageQueries(AdminUsageQueries):
    """Read-only aggregates over the Agent database's existing pool."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Reuse the pool the rest of the control plane already holds."""
        self._pool = pool

    @override
    async def selection(
        self,
        *,
        since: datetime,
        until: datetime,
        user_id: str | None,
        model: str | None,
        runtime: str | None,
        repo: str | None,
        max_runs: int,
        max_attempts: int,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        try:
            async with read_view(self._pool) as conn:
                cohort = [
                    dict(row)
                    for row in await conn.fetch(
                        _COHORT_SQL, since, until, user_id, model, runtime, repo, max_runs + 1
                    )
                ]
                if len(cohort) > max_runs:
                    raise UsageQueryTooLarge
                attempts, rollups, stale = await self._attempt_usage(
                    conn, cohort=cohort, max_attempts=max_attempts
                )
        except UsageQueryTooLarge:
            raise
        except Exception as error:
            raise UsageQueryUnavailable from error
        if stale:
            await self._keep_rollups(stale, rollups)
        return cohort, _attempt_rows(attempts, rollups)

    async def _attempt_usage(
        self,
        conn: asyncpg.Connection,
        *,
        cohort: list[dict[str, Any]],
        max_attempts: int,
    ) -> tuple[list[dict[str, Any]], list[AttemptStatsRollup], list[dict[str, Any]]]:
        """Count, then read, this cohort's attempts and their rollups."""
        job_ids = [row["id"] for row in cohort]
        if int(await conn.fetchval(_ATTEMPT_COUNT_SQL, job_ids)) > max_attempts:
            raise UsageQueryTooLarge
        rows = await conn.fetch(_ATTEMPT_ROLLUPS_SQL, job_ids)
        attempts = [
            {
                "job_id": str(row["job_id"]),
                "attempt_id": int(row["attempt_id"]),
                "attempt_no": int(row["attempt_no"]),
            }
            for row in rows
        ]
        rollups, stale = partition_attempt_rollups(rows)
        if stale:
            rollups.extend(await refresh_attempt_rollups(conn, stale))
        return attempts, rollups, stale

    @override
    async def batched_selection(
        self,
        *,
        since: datetime,
        until: datetime,
        user_id: str,
        thread_ids: list[str] | None,
        max_runs: int,
        max_attempts: int,
        deadline: float,
    ) -> AsyncIterator[tuple[list[dict[str, Any]], list[dict[str, Any]]]]:
        refreshed = RefreshedRollups()
        try:
            async with (
                read_view(self._pool) as conn,
                aclosing(
                    self._batches(
                        conn,
                        refreshed,
                        since=since,
                        until=until,
                        user_id=user_id,
                        thread_ids=thread_ids,
                        max_runs=max_runs,
                        max_attempts=max_attempts,
                        deadline=deadline,
                    )
                ) as batches,
            ):
                async for batch in batches:
                    yield batch
        except (UsageQueryTooLarge, UsageQueryUnavailable):
            raise
        except Exception as error:
            raise UsageQueryUnavailable from error
        if refreshed.targets:
            await self._keep_rollups(refreshed.targets, refreshed.rollups)

    async def _batches(
        self,
        conn: asyncpg.Connection,
        refreshed: RefreshedRollups,
        *,
        since: datetime,
        until: datetime,
        user_id: str | None = None,
        thread_ids: list[str] | None = None,
        job_ids: list[str] | None = None,
        max_runs: int,
        max_attempts: int,
        deadline: float,
    ) -> AsyncGenerator[tuple[list[dict[str, Any]], list[dict[str, Any]]]]:
        """The selection's bounded batches, read in the caller's view."""
        after: tuple[datetime, str] | None = None
        size = max_runs
        while True:
            if time.monotonic() > deadline:
                raise UsageQueryUnavailable
            cohort = [
                dict(row)
                for row in await conn.fetch(
                    _COHORT_BATCH_SQL,
                    since,
                    until,
                    user_id,
                    None,
                    None,
                    None,
                    size,
                    thread_ids,
                    after[0] if after else None,
                    after[1] if after else None,
                    job_ids,
                )
            ]
            if not cohort:
                break
            try:
                attempts, rollups, stale = await self._attempt_usage(
                    conn, cohort=cohort, max_attempts=max_attempts
                )
            except UsageQueryTooLarge:
                if size <= MIN_BATCH_RUNS:
                    raise
                size = max(MIN_BATCH_RUNS, size // 2)
                continue
            refreshed.add(stale, rollups)
            yield cohort, _attempt_rows(attempts, rollups)
            if len(cohort) < size:
                break
            after = (cohort[-1]["created_at"], cohort[-1]["id"])

    @override
    async def owner_sums(
        self,
        *,
        since: datetime,
        until: datetime,
        max_runs: int,
        max_attempts: int,
        deadline: float,
    ) -> AsyncIterator[OwnerSumsPart]:
        refreshed = RefreshedRollups()
        try:
            async with read_view(self._pool) as conn:
                sums, stale_ids = await self._current_sums(
                    conn, since=since, until=until, deadline=deadline
                )
                yield sums, [], []
                if stale_ids:
                    async with aclosing(
                        self._batches(
                            conn,
                            refreshed,
                            since=since,
                            until=until,
                            job_ids=stale_ids,
                            max_runs=max_runs,
                            max_attempts=max_attempts,
                            deadline=deadline,
                        )
                    ) as batches:
                        async for cohort, rows in batches:
                            yield [], cohort, rows
        except (UsageQueryTooLarge, UsageQueryUnavailable):
            raise
        except Exception as error:
            raise UsageQueryUnavailable from error
        if refreshed.targets:
            await self._keep_rollups(refreshed.targets, refreshed.rollups)

    async def _current_sums(
        self, conn: asyncpg.Connection, *, since: datetime, until: datetime, deadline: float
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """Each owner's sums, and the runs they leave out because a rollup is not current.

        One statement reads the whole window, so it may run until the read's own deadline.
        """
        remaining_ms = int((deadline - time.monotonic()) * 1000)
        if remaining_ms <= 0:
            raise UsageQueryUnavailable
        timeout = await conn.fetchval("SHOW statement_timeout")
        await conn.execute("SELECT set_config('statement_timeout', $1, TRUE)", f"{remaining_ms}ms")
        rows = await conn.fetch(
            _OWNER_SUMS_SQL,
            since,
            until,
            list(TERMINAL_STATES),
            sorted(INCLUSIVE_INPUT_RUNTIMES),
            sorted(DISJOINT_INPUT_RUNTIMES),
            ATTEMPT_ROLLUP_VERSION,
        )
        await conn.execute("SELECT set_config('statement_timeout', $1, TRUE)", timeout)
        return (
            [_owner_row(row) for row in rows if not row["stale"]],
            [job_id for row in rows if row["stale"] for job_id in row["stale_ids"]],
        )

    @override
    async def account_states(self, account_ids: list[str]) -> dict[str, tuple[str, str]]:
        if not account_ids:
            return {}
        try:
            async with read_view(self._pool) as conn:
                rows = await conn.fetch(_ACCOUNT_STATES_SQL, account_ids)
        except Exception as error:
            raise UsageQueryUnavailable from error
        return {str(row["id"]): (str(row["status"]), str(row["admission"])) for row in rows}

    @override
    async def provided_cost(
        self,
        *,
        first_day: date,
        last_day: date,
        user_id: str | None,
        model: str | None,
        user_ids: list[str],
        models: list[str],
    ) -> list[dict[str, Any]]:
        try:
            async with read_view(self._pool) as conn:
                rows = await conn.fetch(
                    _PROVIDED_COST_SQL, first_day, last_day, user_id, model, user_ids, models
                )
        except Exception as error:
            raise UsageQueryUnavailable from error
        return [dict(row) for row in rows]

    async def _keep_rollups(
        self, stale: list[dict[str, Any]], rollups: list[AttemptStatsRollup]
    ) -> None:
        """Store the rollups this read reduced; a failure only costs the next read."""
        refreshed = {target["attempt_id"] for target in stale}
        try:
            async with self._pool.acquire() as conn:
                await store_attempt_rollups(
                    conn, stale, [rollup for rollup in rollups if rollup.attempt_id in refreshed]
                )
        except Exception:
            logger.warning("agent_usage_rollup_store_failed", exc_info=True)


def _attempt_rows(
    attempts: list[dict[str, Any]], rollups: list[AttemptStatsRollup]
) -> list[dict[str, Any]]:
    """Each attempt with its reported counters; one without events reported nothing."""
    by_attempt = {rollup.attempt_id: rollup for rollup in rollups}
    rows = []
    for attempt in attempts:
        rollup = by_attempt.get(attempt["attempt_id"])
        rows.append(
            {
                **attempt,
                "saw_usage": bool(rollup and rollup.saw_usage),
                "input_tokens": rollup.input_tokens if rollup else None,
                "output_tokens": rollup.output_tokens if rollup else None,
                "cache_read_tokens": rollup.cache_read_tokens if rollup else None,
                "cache_write_tokens": rollup.cache_write_tokens if rollup else None,
                "reasoning_tokens": rollup.reasoning_tokens if rollup else None,
            }
        )
    return rows


def _owner_row(row: Any) -> dict[str, Any]:
    """One owner's sums, under the names of ``AdminUsageAggregate``'s fields."""
    reports = int(row["reports"])
    settled = {status: int(row[status]) for status in ("partial", "pending", "unavailable")}
    known = {name: int(row[f"{name}_known"]) for name in USAGE_METRICS}
    return {
        "user_id": row["user_id"],
        "run_count": int(row["run_count"]),
        "active_runs": int(row["active_runs"]),
        "status_counts": {
            "available": int(row["run_count"]) - sum(settled.values()),
            **settled,
        },
        "totals": {name: int(row[name]) if known[name] else None for name in USAGE_METRICS}
        if reports
        else None,
        "unknown_rows": {name: reports - known[name] for name in USAGE_METRICS}
        if reports
        else None,
    }
