"""How turns start, read from the stages that were recorded of every attempt.

A window is one of ``agent_attempts.started_at``, the control plane's own clock. A stage's times are
its host's, and one whose beginning was not told has none.
"""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING, Any, Final

import asyncpg

from cloud_agent.domain.cursors import cursor_scope, encode_cursor
from cloud_agent.domain.startups import StartupWindowTooWide, recorded_as, stage_part
from cloud_agent.domain.trajectory import stage_standing
from cloud_agent.schemas.admin_startups import (
    NOT_RECORDED,
    AdminStartup,
    AdminStartupGroup,
    AdminStartupList,
    AdminStartupStage,
    AdminStartupSummary,
    AdminStartupTotals,
    StartupCursor,
    StartupFilters,
    StartupListFilters,
)
from cloud_agent.storage._sql.server_names import server_name_sql
from cloud_agent.storage.repositories.admin._common import read_view

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

#: About how many startups a summary reads the stages of, at most. Each has some 25, on pages of its
#: own. With so many, the 95th percentile lies between the 94th and the 96th of all of them.
MAX_STARTUPS_READ: Final = 3_000

#: How many attempts one page of the list looks at for startups that match, at most. A filter that
#: few of them pass, such as ``lost``, would otherwise go through the whole window.
MAX_ATTEMPTS_WALKED: Final = 20_000

#: The startup of the attempt ``a``, as the row ``s``, for a page of the list. The limit has it
#: looked up for one attempt after the other. Of all spans, few are a stage that failed. For that
#: filter the planner would otherwise expect few rows, and read and sort every startup there is.
_STARTUP_OF_A = """
    LATERAL (
        SELECT state, duration_ms, facts FROM agent_spans
        WHERE attempt_id = a.id AND kind = 'stage' AND name = 'startup'
        LIMIT 1
    ) AS s ON TRUE
"""


def _selected_sql(first: int) -> str:
    """Whether the attempt ``a`` matches the :class:`StartupFilters` bound from ``$first`` on."""
    selectors = (
        "j.runtime",
        f"COALESCE(a.runtime_version, '{NOT_RECORDED}')",
        "t.execution_profile",
        f"COALESCE(s.facts->>'startup_path', '{NOT_RECORDED}')",
        "a.host_id",
    )
    return " AND ".join(
        f"(${number}::text IS NULL OR {selector} = ${number})"
        for number, selector in enumerate(selectors, first)
    )


def _filter_values(filters: StartupFilters) -> tuple[str | None, ...]:
    return (
        filters.runtime,
        filters.runtime_version,
        filters.execution_profile,
        filters.path,
        filters.host,
    )


#: The index of the stages is in the order of the attempts, so this reads one entry of it.
_RECORDED_SINCE_SQL = """
    SELECT a.started_at FROM agent_spans s JOIN agent_attempts a ON a.id = s.attempt_id
    WHERE s.kind = 'stage' AND s.name = 'startup' ORDER BY s.attempt_id LIMIT 1
"""

_LENGTHS_SQL = """
    COUNT(state) AS count, COUNT(*) FILTER (WHERE state = 'failed') AS failed,
    PERCENTILE_CONT(ARRAY[0.5, 0.95]) WITHIN GROUP (ORDER BY duration_ms)
        FILTER (WHERE state = 'done') AS percentiles
"""

#: The attempts of a window, and the numbers of the first and the last of them.
_WINDOW_SQL = """
    SELECT COUNT(*) AS attempts, MIN(id) AS lowest, MAX(id) AS highest FROM agent_attempts
    WHERE started_at >= $1 AND started_at < $2
"""

#: Three kinds of row: one for each way that an attempt and its startup were recorded to stand, one
#: for them all, and one for each group. The numbers ``$3`` to ``$4`` are those of the window's
#: attempts. They keep the planner from reading every startup there is, whatever the window.
_FIGURES_SQL = f"""
    WITH attempt AS (
        SELECT a.id, a.status, j.runtime, a.runtime_version, t.execution_profile,
               s.facts->>'startup_path' AS path, s.state, s.duration_ms
        FROM agent_attempts a
        JOIN agent_jobs j ON j.id = a.job_id
        JOIN agent_threads t ON t.id = a.thread_id
        LEFT JOIN agent_spans s ON s.attempt_id = a.id AND s.kind = 'stage' AND s.name = 'startup'
            AND s.attempt_id BETWEEN $3 AND $4
        WHERE a.started_at >= $1 AND a.started_at < $2 AND {_selected_sql(5)}
    )
    SELECT GROUPING(status) = 0 AS by_state, GROUPING(runtime) = 0 AS by_group,
           state, status, COUNT(*) AS attempts,
           runtime, runtime_version, execution_profile, path,
           {_LENGTHS_SQL},
           MIN(duration_ms) FILTER (WHERE state = 'done') AS min_ms,
           MAX(duration_ms) FILTER (WHERE state = 'done') AS max_ms,
           CASE WHEN GROUPING(status, runtime) = 3
                THEN ARRAY_AGG(id) FILTER (WHERE state IS NOT NULL) END AS started
    FROM attempt
    GROUP BY GROUPING SETS (
        (state, status), (), (runtime, runtime_version, execution_profile, path)
    )
    HAVING GROUPING(runtime) = 1 OR COUNT(state) > 0
    ORDER BY count DESC, runtime, runtime_version, execution_profile, path
"""

#: ``place`` is the number of a stage within its attempt, which is the order they were told in.
#: Each attempt's stages are read by themselves: joined for all attempts at once, the stages would
#: have to be sorted again for every level they are nested.
_STAGES_SQL = f"""
    SELECT name, within, {_LENGTHS_SQL}, AVG(place)::float8 AS place
    FROM UNNEST($1::bigint[]) AS picked(id) CROSS JOIN LATERAL (
        WITH RECURSIVE span AS MATERIALIZED (
            SELECT no, parent, name, state, duration_ms FROM agent_spans
            WHERE attempt_id = picked.id AND kind = 'stage'
        ), stage AS (
            SELECT s.no AS place, s.name, NULL::text AS within, s.name AS outermost,
                   s.state, s.duration_ms
            FROM span startup JOIN span s ON s.parent = startup.no
            WHERE startup.name = 'startup'
            UNION ALL
            SELECT s.no, s.name, stage.outermost, stage.outermost, s.state, s.duration_ms
            FROM stage JOIN span s ON s.parent = stage.place
        )
        SELECT * FROM stage
    ) AS stage
    GROUP BY name, within
"""

#: The attempts whose startups a list may have, newest first. The rest of the filters are of the
#: startup, the turn or the conversation, which have to be looked up.
_WALK_SQL = """
    SELECT * FROM agent_attempts
    WHERE ($1::timestamptz IS NULL OR started_at >= $1) AND started_at < $2
      AND ($3::text IS NULL OR job_id = $3)
      AND ($4::text IS NULL OR thread_id = $4)
      AND ($5::bigint IS NULL OR id = $5)
      AND ($6::text[] IS NULL OR status = ANY($6))
      AND ($7::timestamptz IS NULL OR (started_at, id) < ($7, $8::bigint))
    ORDER BY started_at DESC, id DESC
"""

_LIST_SQL = f"""
    SELECT a.id AS attempt_id, a.attempt_no, a.job_id, j.turn_no, a.thread_id,
           LEFT(a.host_id, 256) AS host,
           CASE WHEN a.host_id IS NOT NULL
                THEN {server_name_sql("h", "a.host_id")} END AS physical_host,
           j.runtime, a.runtime_version, t.execution_profile,
           s.facts->>'startup_path' AS path,
           s.facts->>'container_action' AS container_action,
           s.facts->>'resident_action' AS resident_action,
           s.facts->>'workspace_action' AS workspace_action,
           a.started_at, s.duration_ms, s.state, a.status
    FROM ({_WALK_SQL} LIMIT $15) AS a
    JOIN {_STARTUP_OF_A}
    JOIN agent_jobs j ON j.id = a.job_id
    JOIN agent_threads t ON t.id = a.thread_id
    LEFT JOIN agent_runner_hosts h ON h.host = a.host_id
    WHERE ($9::text IS NULL OR s.state = $9) AND {_selected_sql(10)}
    ORDER BY a.started_at DESC, a.id DESC
    LIMIT $16
"""

#: The last attempt that a page looked at, if it stopped at the most it may.
_WALKED_TO_SQL = f"{_WALK_SQL} OFFSET $9::bigint - 1 LIMIT 1"


class PostgresAdminStartupQueries:
    """Bounded reads of the recorded startups across every owner."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Use the Agent database's existing connection pool."""
        self._pool = pool

    async def summary(
        self, *, filters: StartupFilters, since: datetime, until: datetime
    ) -> AdminStartupSummary:
        """Sum up the startups of the attempts claimed in ``[since, until)``.

        The stages alone are from one startup in some, when there are very many, and the answer
        says in how many.

        Raises:
            StartupWindowTooWide: If the window has too many to read in time.
        """
        attempts, one_in = 0, 1
        figures: list[asyncpg.Record] = []
        stages: list[asyncpg.Record] = []
        try:
            async with read_view(self._pool) as conn:
                recorded_since = await conn.fetchval(_RECORDED_SINCE_SQL)
                if recorded_since is not None and recorded_since < until:
                    begin = max(since, recorded_since)
                    window = await conn.fetchrow(_WINDOW_SQL, begin, until)
                    attempts = window["attempts"]
                    figures = await conn.fetch(
                        _FIGURES_SQL,
                        begin,
                        until,
                        window["lowest"],
                        window["highest"],
                        *_filter_values(filters),
                    )
                    started: list[int] = next(
                        (row["started"] for row in figures if row["started"]), []
                    )
                    one_in = max(1, -(-len(started) // MAX_STARTUPS_READ))
                    stages = await conn.fetch(_STAGES_SQL, _one_in(one_in, started))
        except asyncpg.QueryCanceledError:
            raise StartupWindowTooWide from None
        return AdminStartupSummary(
            since=since,
            until=until,
            recorded_since=recorded_since,
            attempts=attempts,
            never_started=sum(
                row["attempts"]
                for row in figures
                if row["by_state"]
                and row["state"] is None
                and row["status"] in ("superseded", "aborted")
            ),
            startups=_totals(figures),
            groups=[
                AdminStartupGroup(**_named(row), **_lengths(row))
                for row in figures
                if row["by_group"]
            ],
            stages_one_in=one_in,
            stages=_in_order(stages),
        )

    async def list_startups(
        self,
        *,
        filters: StartupListFilters,
        since: datetime | None,
        until: datetime,
        cursor: StartupCursor | None,
        limit: int,
    ) -> AdminStartupList:
        """The startups of the attempts claimed in ``[since, until)``, and a keyset page of them.

        An attempt whose process never started has none. A page looks at a bounded number of
        attempts: with a filter that few pass it can be short, or empty, and still have a cursor.
        """
        state, statuses = (None, None) if filters.state is None else recorded_as(filters.state)
        walk = (
            since,
            until,
            filters.job_id,
            filters.thread_id,
            filters.attempt_id,
            statuses,
            cursor.started_at if cursor else None,
            cursor.attempt_id if cursor else None,
        )
        async with read_view(self._pool) as conn:
            rows = await conn.fetch(
                _LIST_SQL,
                *walk,
                state,
                *_filter_values(filters),
                MAX_ATTEMPTS_WALKED,
                limit + 1,
            )
            if len(rows) > limit:
                last = rows[limit - 1]["started_at"], rows[limit - 1]["attempt_id"]
            else:
                walked_to = await conn.fetchrow(_WALKED_TO_SQL, *walk, MAX_ATTEMPTS_WALKED)
                last = walked_to and (walked_to["started_at"], walked_to["id"])
        return AdminStartupList(
            startups=[
                AdminStartup.model_validate(
                    {**row, "state": stage_standing(row["state"], row["status"])}
                )
                for row in rows[:limit]
            ],
            since=since,
            until=until,
            next_cursor=last
            and encode_cursor(
                StartupCursor(
                    scope=cursor_scope(filters.model_dump()),
                    since=since,
                    until=until,
                    started_at=last[0],
                    attempt_id=last[1],
                )
            ),
        )


def _one_in(many: int, attempts: Sequence[int]) -> list[int]:
    """One in ``many`` of the attempts, always the same ones.

    They are picked by a hash of their number. Every tenth could miss an agent, if a script starts
    turns for each in rotation.
    """
    return [number for number in attempts if number * 2_654_435_761 % 2**32 * many < 2**32]


def _figures(row: Any) -> dict[str, Any]:
    p50, p95 = row["percentiles"] or (None, None)
    return {"count": row["count"], "failed": row["failed"], "p50_ms": p50, "p95_ms": p95}


def _lengths(row: Any) -> dict[str, Any]:
    return _figures(row) | {"min_ms": row["min_ms"], "max_ms": row["max_ms"]}


def _named(row: Any) -> dict[str, Any]:
    return {name: row[name] for name in ("runtime", "runtime_version", "execution_profile", "path")}


def _totals(figures: Sequence[Any]) -> AdminStartupTotals:
    stand: Counter[str] = Counter()
    lengths: dict[str, Any] = {
        "count": 0,
        "failed": 0,
        "p50_ms": None,
        "p95_ms": None,
        "min_ms": None,
        "max_ms": None,
    }
    for row in figures:
        if row["by_state"] and row["state"] is not None:
            stand[stage_standing(row["state"], row["status"])] += row["count"]
        elif not row["by_state"] and not row["by_group"]:
            lengths = _lengths(row)
    return AdminStartupTotals(
        **lengths,
        done=stand["done"],
        stopped=stand["stopped"],
        lost=stand["lost"],
        open=stand["open"],
    )


def _in_order(stages: Sequence[Any]) -> list[AdminStartupStage]:
    """The stages by their mean place in an attempt, those inside a stage after it."""
    outermost = {row["name"]: row["place"] for row in stages if row["within"] is None}

    def place(row: Any) -> tuple[float, str, bool, float]:
        around = row["within"] if row["within"] is not None else row["name"]
        return outermost.get(around, 0.0), around or "", row["within"] is not None, row["place"]

    return [
        AdminStartupStage(
            name=row["name"], within=row["within"], part=stage_part(row["within"]), **_figures(row)
        )
        for row in sorted(stages, key=place)
    ]
