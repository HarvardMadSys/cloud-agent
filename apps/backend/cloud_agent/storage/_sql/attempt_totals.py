"""What an attempt's spans add up to.

An attempt that is over has it stored in ``agent_attempt_totals``, so that a range of thousands of
turns is read without their spans. For any other it is added up as it is read, by the same SQL. A
missing row thus costs time and never changes a figure.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from cloud_agent.domain.attempt_totals import (
    PLATFORM_EVENTS,
    TOKEN_COUNTS,
    TOTALS,
    AttemptTotals,
)
from cloud_agent.domain.carried_context import CONTEXT_TOTALS, AttemptContext, Share
from cloud_agent.storage._sql.context_steps import CONTEXT_TOTALS_SQL
from cloud_agent.storage._sql.rows import load_json
from cloud_agent_shared.trajectory.events.resources import TURN_STARTED
from cloud_agent_shared.trajectory.facts import MAX_COUNT

if TYPE_CHECKING:
    import asyncpg

#: No first text took a week. A longer length was made up, and no time is so far from another.
_LONGEST_MS: Final = 7 * 24 * 3600 * 1000

#: Each sum over an attempt's spans ``s``. Times are in milliseconds since 1970, which no length
#: that a sandbox may claim takes out of range.
_SUMS: Final = {
    "tool_calls": "(COUNT(*) FILTER (WHERE s.is_tool))::integer",
    "failed_tool_calls": "(COUNT(*) FILTER (WHERE s.is_tool AND s.state = 'failed'))::integer",
    # One record told of a call and of its end: a plan that Codex changed, for one.
    "untimed_tool_calls": """(COUNT(*) FILTER (
        WHERE s.is_tool AND s.ran IS NULL
              AND (s.returned_ms IS NOT NULL OR s.opened IS DISTINCT FROM s.ended)))::integer""",
    "tools_ms": """(SELECT COALESCE(SUM(UPPER(busy) - LOWER(busy)), 0)::bigint
                    FROM UNNEST(RANGE_AGG(s.ran) FILTER (WHERE s.is_tool)) AS busy)""",
    "tools_exact": """COALESCE(
        BOOL_AND(s.is_exact) FILTER (WHERE s.is_tool AND s.ran IS NOT NULL), FALSE)""",
    # Of the spans that count for the agent's time (_TIMED_SPANS_SQL).
    "recorded_ms": """COALESCE(MAX(s.started + COALESCE(s.duration_ms, 0)) - MIN(s.started), 0)""",
    "first_output_at": f"""MIN(CASE
        WHEN s.is_tool THEN s.started_at
        WHEN s.kind IN ('thinking', 'text') AND s.state <> 'open' THEN s.started_at
            + LEAST(COALESCE(s.duration_ms, 0), {_LONGEST_MS}) * INTERVAL '1 millisecond'
    END)""",
} | {
    # Not LEAST, which leaves out a null.
    name: f"""CASE WHEN {total} > {MAX_COUNT} THEN {MAX_COUNT} ELSE {total}::bigint END"""
    for name in TOKEN_COUNTS
    if (total := f"SUM((s.counts->'{name}')::bigint)")
}
# Not all the input, if a call did not say its part. One that was cut says that it had none.
_SUMS["prompt_tokens"] = f"""CASE
    WHEN BOOL_AND(s.counts ? 'prompt_tokens' OR COALESCE(s.counts->'input_tokens' = '0', FALSE))
        THEN {_SUMS["prompt_tokens"]} END"""
# Some CLIs say 0 when the answer they wrote out told no counts.
_SUMS["output_tokens"] = f"""CASE
    WHEN {_SUMS["output_tokens"]} > 0 OR NOT BOOL_OR(s.kind = 'text')
        THEN {_SUMS["output_tokens"]} END"""

#: When a span started, in milliseconds since 1970. A length that a sandbox claims is added to it,
#: which can take a timestamp out of range.
STARTED_SQL: Final = "FLOOR(EXTRACT(EPOCH FROM started_at) * 1000)::bigint"

#: The spans that are the agent's own work.
_WORK_SQL: Final = "kind IN ('answer', 'thinking', 'text', 'tool')"
#: The spans that never say when the agent ran. A process can outlive everything else.
_BESIDE_THE_AGENT_SQL: Final = f"""(
    kind IN ('process', 'stage')
    OR kind = 'event' AND COALESCE(name, '') IN ({", ".join(f"'{name}'" for name in sorted(PLATFORM_EVENTS))})
)"""

#: The spans that ``{{spans}}`` selects with their times in milliseconds, as :data:`_SUMS` reads them:
#: ``started``, and for a tool call the range in which it ``ran``.
#:
#: Only what counts for the agent's time has ``started``: its work, and whatever else was recorded of
#: it since the prompt's handover. So neither the sandbox's start nor the platform's wrap-up counts.
#: No event ends that time: some agents tell of no result, and one can go on after a result. A run
#: from before hosts recorded ``turn_started`` begins with the CLI's ``init``, which answers the
#: prompt, or else with the first work.
_TIMED_SPANS_SQL: Final = f"""
    SELECT span.*, span.kind = 'tool' AS is_tool,
           CASE WHEN span.started + span.returned_ms IS NOT NULL
                THEN INT8RANGE(span.started, span.started + span.returned_ms) END AS ran
    FROM (
        SELECT attempt_id, no, kind, agent, state, clock, facts, started_at, duration_ms, opened,
               ended, COALESCE((facts->'returned_ms')::bigint, duration_ms) AS returned_ms,
               CASE WHEN facts ? 'returned_ms' THEN facts ? 'returned_exact'
                    ELSE clock = 'exact' END AS is_exact,
               CASE WHEN {_WORK_SQL}
                         OR started_at >= handed_over AND NOT {_BESIDE_THE_AGENT_SQL}
                    THEN {STARTED_SQL} END AS started,
               covered
        FROM (
            SELECT *,
                   MIN(started_at) FILTER (
                       WHERE {_WORK_SQL} OR kind = 'event' AND name IN ('{TURN_STARTED}', 'init')
                   ) OVER attempt AS handed_over,
                   MAX((facts->'counted_through')::bigint) FILTER (WHERE no = 0) OVER attempt
                       AS covered
            FROM agent_spans WHERE {{spans}}
            WINDOW attempt AS (PARTITION BY attempt_id)
        ) AS placed
    ) AS span
"""

#: The sums of the attempt whose spans ``{spans}`` selects, or no row if it has none. The tokens are
#: those of the attempt's own span and of the answers past the ones it covers.
_SUMS_SQL: Final = f"""
    SELECT {", ".join(f"{_SUMS[name]} AS {name}" for name in TOTALS)}
    FROM (
        SELECT timed.*,
               CASE WHEN timed.facts ?| ARRAY[{", ".join(f"'{name}'" for name in TOKEN_COUNTS)}]
                     AND (timed.no = 0
                          OR timed.kind = 'answer' AND timed.no > COALESCE(timed.covered, 0))
                    THEN timed.facts END AS counts
        FROM ({_TIMED_SPANS_SQL}) AS timed
    ) AS s
    HAVING COUNT(*) > 0
"""

#: Whose thinking, texts and calls the model took a known time to write, as rows of :data:`_WRITTEN`.
_WRITTEN: Final = {
    "reasoning": ("kind = 'thinking'", "s.duration_ms"),
    "text": ("kind = 'text'", "s.duration_ms"),
    "toolarg": ("is_tool", "(s.facts->'written_ms')::bigint"),
}
#: When each of the attempts ``$1`` ran and what it did then (``context.context_timing``).
ATTEMPT_TIMES_SQL: Final = f"""
    SELECT s.attempt_id, MIN(s.started) AS started,
           MAX(s.started + COALESCE(s.duration_ms, 0)) AS ended,
           (SELECT COALESCE(ARRAY_AGG(ARRAY[LOWER(busy), UPPER(busy)] ORDER BY busy), '{{}}')
            FROM UNNEST(RANGE_AGG(s.ran) FILTER (WHERE s.is_tool)) AS busy
            WHERE NOT ISEMPTY(busy)) AS tools,
           {_SUMS["tool_calls"]} AS tool_calls,
           {_SUMS["untimed_tool_calls"]} AS untimed_tool_calls,
           {
    ", ".join(
        f'''COALESCE(SUM({length}) FILTER (WHERE s.{which} AND s.agent IS NULL), 0)::bigint
                AS {name}_ms,
            COUNT({length}) FILTER (WHERE s.{which} AND s.agent IS NULL) AS {name}'''
        for name, (which, length) in _WRITTEN.items()
    )
}
    FROM ({_TIMED_SPANS_SQL.format(spans="attempt_id = ANY($1::bigint[])")}) AS s
    GROUP BY s.attempt_id
    HAVING MIN(s.started) IS NOT NULL
"""

#: The row of the attempt ``a``, as ``{name}``. It is read by its key, behind ``OFFSET 0``: joined
#: freely, a planner that takes the table for empty reads a whole index of it for every attempt.
_KEPT_ROW_SQL: Final = """
    LEFT JOIN LATERAL (
        SELECT * FROM agent_attempt_totals WHERE attempt_id = a.id OFFSET 0
    ) AS {name} ON TRUE
"""

#: Joins the attempt ``a`` with what it adds up to, as ``totals``: nulls if it has no spans.
JOIN_TOTALS_SQL: Final = f"""
    {_KEPT_ROW_SQL.format(name="stored")}
    LEFT JOIN LATERAL (
        SELECT {", ".join(f"stored.{name}" for name in TOTALS)}
        WHERE stored.attempt_id IS NOT NULL
        UNION ALL
        SELECT * FROM ({
    _SUMS_SQL.format(spans="attempt_id = a.id AND stored.attempt_id IS NULL")
}) AS summed
    ) AS totals ON TRUE
"""
TOTALS_COLUMNS_SQL: Final = ", ".join(f"totals.{name}" for name in TOTALS)

#: Joins the attempt ``a`` with what its requests carried, as ``context``. Each has a row.
JOIN_CONTEXT_SQL: Final = f"""
    {_KEPT_ROW_SQL.format(name="kept")}
    LEFT JOIN LATERAL (
        SELECT {", ".join(f"kept.{name}" for name in CONTEXT_TOTALS)}
        WHERE kept.requests IS NOT NULL
        UNION ALL
        SELECT * FROM ({CONTEXT_TOTALS_SQL.format(spans="s.attempt_id = a.id")}) AS summed
        WHERE kept.requests IS NULL
    ) AS context ON TRUE
"""
CONTEXT_COLUMNS_SQL: Final = ", ".join(f"context.{name}" for name in CONTEXT_TOTALS)

_KEPT: Final = (*TOTALS, *CONTEXT_TOTALS)
_KEEP_SQL: Final = f"""
    INSERT INTO agent_attempt_totals (attempt_id, {", ".join(_KEPT)})
    SELECT $1, summed.*, context.*
    FROM ({_SUMS_SQL.format(spans="attempt_id = $1")}) AS summed,
         ({CONTEXT_TOTALS_SQL.format(spans="s.attempt_id = $1")}) AS context
    ON CONFLICT (attempt_id) DO UPDATE
    SET {", ".join(f"{name} = EXCLUDED.{name}" for name in _KEPT)}
"""


async def keep_totals(conn: asyncpg.Connection, attempt_id: int) -> None:
    """Store what the attempt adds up to. It is over, and the caller holds its row lock."""
    await conn.execute(_KEEP_SQL, attempt_id)


def totals_of_row(row: Any) -> AttemptTotals | None:
    """The totals in a row with :data:`TOTALS_COLUMNS_SQL`, or None for an attempt without spans."""
    if row["tool_calls"] is None:
        return None
    return AttemptTotals(**{name: row[name] for name in TOTALS})


def context_of_row(row: Any) -> AttemptContext:
    """What an attempt's requests carried, from a row with :data:`CONTEXT_COLUMNS_SQL`."""
    told = {name: row[name] for name in CONTEXT_TOTALS}
    recorded, carried = load_json(told["recorded"]), load_json(told["carried"])
    told["recorded"] = {category: Share(*share) for category, share in recorded.items()}
    return AttemptContext(**told | {"carried": carried})
