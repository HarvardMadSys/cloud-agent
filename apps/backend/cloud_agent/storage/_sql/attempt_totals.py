"""What an attempt's spans add up to.

An attempt that is over has it stored in ``agent_attempt_totals``, so that a range of thousands of
turns is read without their spans. For any other it is added up as it is read, by the same SQL. A
missing row thus costs time and never changes a figure.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from cloud_agent.domain.attempt_totals import TOKEN_COUNTS, TOTALS, AttemptTotals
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
    "untimed_tool_calls": "(COUNT(*) FILTER (WHERE s.is_tool AND s.ran IS NULL))::integer",
    "tools_ms": """(SELECT COALESCE(SUM(UPPER(busy) - LOWER(busy)), 0)::bigint
                    FROM UNNEST(RANGE_AGG(s.ran) FILTER (WHERE s.is_tool)) AS busy)""",
    "tools_exact": "COALESCE(BOOL_AND(s.clock = 'exact') FILTER (WHERE s.is_tool), FALSE)",
    # A process can run on after everything else.
    "recorded_ms": """COALESCE(MAX(s.started + COALESCE(s.duration_ms, 0)) - MIN(s.started), 0)""",
    "first_output_at": f"""MIN(CASE
        WHEN s.is_tool THEN s.started_at
        WHEN s.kind IN ('thinking', 'text') AND s.duration_ms IS NOT NULL
            THEN s.started_at + LEAST(s.duration_ms, {_LONGEST_MS}) * INTERVAL '1 millisecond'
    END)""",
} | {
    # Not LEAST, which leaves out a null.
    name: f"""CASE WHEN {total} > {MAX_COUNT} THEN {MAX_COUNT} ELSE {total}::bigint END"""
    for name in TOKEN_COUNTS
    if (total := f"SUM((s.counts->'{name}')::bigint)")
}
# Not all the input, if a call did not say its part.
_SUMS["prompt_tokens"] = f"""CASE
    WHEN COUNT(s.counts) = COUNT(s.counts->'prompt_tokens') THEN {_SUMS["prompt_tokens"]} END"""
# Some CLIs say 0 when the answer they wrote out told no counts.
_SUMS["output_tokens"] = f"""CASE
    WHEN {_SUMS["output_tokens"]} > 0 OR NOT BOOL_OR(s.kind = 'text')
        THEN {_SUMS["output_tokens"]} END"""

#: The sums of the attempt that ``{attempt}`` names, or no row if it has no spans. The tokens are
#: those of the attempt's own span and of the answers past the ones it covers.
_SUMS_SQL: Final = f"""
    SELECT {", ".join(f"{_SUMS[name]} AS {name}" for name in TOTALS)}
    FROM (
        SELECT span.*, span.kind = 'tool' AS is_tool,
               CASE WHEN span.started + span.returned_ms IS NOT NULL
                    THEN INT8RANGE(span.started, span.started + span.returned_ms) END AS ran,
               CASE WHEN span.facts ?| ARRAY[{", ".join(f"'{name}'" for name in TOKEN_COUNTS)}]
                     AND (span.no = 0 OR span.kind = 'answer' AND span.no > span.covered)
                    THEN span.facts END AS counts
        FROM (
            SELECT no, kind, state, clock, facts, started_at, duration_ms,
                   COALESCE((facts->'returned_ms')::bigint, duration_ms) AS returned_ms,
                   CASE WHEN kind <> 'process'
                        THEN FLOOR(EXTRACT(EPOCH FROM started_at) * 1000)::bigint END AS started,
                   COALESCE((SELECT (facts->'counted_through')::bigint FROM agent_spans
                             WHERE attempt_id = {{attempt}} AND no = 0), 0) AS covered
            FROM agent_spans WHERE {{spans}}
        ) AS span
    ) AS s
    HAVING COUNT(*) > 0
"""

_COLUMNS: Final = ", ".join(TOTALS)

#: Joins the attempt ``a`` with what it adds up to, as ``totals``: nulls if it has no spans.
JOIN_TOTALS_SQL: Final = f"""
    LEFT JOIN agent_attempt_totals AS stored ON stored.attempt_id = a.id
    LEFT JOIN LATERAL (
        SELECT {", ".join(f"stored.{name}" for name in TOTALS)}
        WHERE stored.attempt_id IS NOT NULL
        UNION ALL
        SELECT * FROM ({
    _SUMS_SQL.format(attempt="a.id", spans="attempt_id = a.id AND stored.attempt_id IS NULL")
}) AS summed
    ) AS totals ON TRUE
"""
TOTALS_COLUMNS_SQL: Final = ", ".join(f"totals.{name}" for name in TOTALS)

_KEEP_SQL: Final = f"""
    INSERT INTO agent_attempt_totals (attempt_id, {_COLUMNS})
    SELECT $1, summed.* FROM ({_SUMS_SQL.format(attempt="$1", spans="attempt_id = $1")}) AS summed
    ON CONFLICT (attempt_id) DO UPDATE
    SET {", ".join(f"{name} = EXCLUDED.{name}" for name in TOTALS)}
"""


async def keep_totals(conn: asyncpg.Connection, attempt_id: int) -> None:
    """Store what the attempt adds up to. It is over, and the caller holds its row lock."""
    await conn.execute(_KEEP_SQL, attempt_id)


def totals_of_row(row: Any) -> AttemptTotals | None:
    """The totals in a row with :data:`TOTALS_COLUMNS_SQL`, or None for an attempt without spans."""
    if row["tool_calls"] is None:
        return None
    return AttemptTotals(**{name: row[name] for name in TOTALS})
