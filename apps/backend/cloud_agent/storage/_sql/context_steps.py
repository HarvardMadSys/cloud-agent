"""What the requests of an attempt's agent carried, read from its spans and its log.

A request carries what was said, done and told before it in its attempt, since the last compaction
if there was one, and what the attempts of earlier turns left. This module alone knows the first
part of that rule. The second needs no more than an attempt's order and its totals.
"""

from __future__ import annotations

from typing import Final

from cloud_agent.domain.carried_context import CATEGORIES, CONTEXT_TOTALS, PLATFORM

#: The events of a compaction. One that is over and did not fail happened.
COMPACTIONS_SQL: Final = "('compaction_start', 'compact_boundary')"
#: Whether ``s`` stands for a request: an answer that is over, or whose request has a known size. One
#: that was cut before its size was told is not counted.
_COUNTED: Final = "s.kind = 'answer' AND (s.facts ? 'prompt_tokens' OR s.state = 'done')"

#: The texts of a span, once the records that opened and ended it are joined with
#: :data:`JOIN_LOG_SQL`. The output of one whose end has none is the text it grew since the last
#: reset.
INPUT_SQL: Final = "opening.value->>'input'"
OUTPUT_SQL: Final = """COALESCE(ending.value->>'output', (
    SELECT STRING_AGG(piece.text, '' ORDER BY piece.seq) FILTER (WHERE piece.resets = 0)
    FROM (
        SELECT r.seq, r.value->>'text' AS text,
               COUNT(*) FILTER (WHERE r.value ? 'reset') OVER (
                   ORDER BY r.seq ROWS BETWEEN 1 FOLLOWING AND UNBOUNDED FOLLOWING
               ) AS resets
        FROM agent_records r
        WHERE r.attempt_id = s.attempt_id AND r.no = s.no AND r.record = 'grow'
              AND r.seq > s.opened AND (s.ended IS NULL OR r.seq < s.ended)
    ) AS piece
))"""
JOIN_LOG_SQL: Final = """
    LEFT JOIN agent_records opening ON opening.attempt_id = s.attempt_id AND opening.seq = s.opened
    LEFT JOIN agent_records ending ON ending.attempt_id = s.attempt_id AND ending.seq = s.ended
"""

_TEXT: Final = """
    s.attempt_id, s.no, s.name, '{side}' AS side, {place} AS place, {category} AS category,
    s.{side}_estimate::bigint AS tokens, s.{side}_chars AS chars,
    (s.facts->'{side}_truncated') IS NOT DISTINCT FROM 'true' AS cut,
    {platform} AS platform, {compacts} AS compacts
"""

#: The texts and the requests of the main agent in the attempts that ``{{spans}}`` selects spans
#: ``s`` of, each at its place in the log. The ``tokens`` of a request are its reported size. The
#: output of a call that returned while its work went on was there from about its start.
_STEPS: Final = f"""
    SELECT {
    _TEXT.format(
        side="input",
        place="s.opened",
        category="CASE s.kind WHEN 'tool' THEN 'tool_calls' ELSE 'user' END",
        platform="FALSE",
        compacts="FALSE",
    )
}
    FROM agent_spans s
    WHERE {{spans}} AND s.agent IS NULL AND s.kind IN ('tool', 'message') AND s.input_chars > 0
    UNION ALL
    SELECT {
    _TEXT.format(
        side="output",
        place="CASE WHEN s.facts ? 'returned_ms' THEN s.opened ELSE s.ended END",
        category='''CASE s.kind WHEN 'tool' THEN 'tool_results' WHEN 'text' THEN 'assistant'
                                ELSE 'reasoning' END''',
        platform="FALSE",
        compacts="FALSE",
    )
}
    FROM agent_spans s
    WHERE {{spans}} AND s.agent IS NULL
          AND s.kind IN ('tool', 'text', 'thinking') AND s.output_chars > 0
    UNION ALL
    SELECT {
    _TEXT.format(
        side="output",
        place="s.ended",
        category=f"""CASE
        WHEN s.name IN {COMPACTIONS_SQL} OR s.name = 'compaction_summary' THEN 'summary'
        WHEN s.name = 'tool_result' THEN 'tool_results'
        WHEN s.name = '{PLATFORM}skills' OR 'Skill' = (
            SELECT cause.name FROM agent_spans cause
            WHERE cause.attempt_id = s.attempt_id AND cause.no = s.parent AND cause.kind = 'tool'
        ) THEN 'skill'
        ELSE 'inject' END""",
        platform=f"STARTS_WITH(s.name, '{PLATFORM}')",
        compacts=f"s.name IN {COMPACTIONS_SQL}",
    )
}
    FROM agent_spans s
    WHERE {{spans}} AND s.agent IS NULL AND s.kind = 'event' AND s.state = 'done'
          AND (s.name IN {COMPACTIONS_SQL}
               OR s.output_chars > 0 AND (
                   s.name IN ('compaction_summary', 'context_injection', 'tool_result')
                   OR STARTS_WITH(s.name, '{PLATFORM}')))
    UNION ALL
    SELECT s.attempt_id, s.no, NULL, 'request', s.opened, NULL, (s.facts->'prompt_tokens')::bigint, 0,
           FALSE, FALSE, FALSE
    FROM agent_spans s
    WHERE {{spans}} AND s.agent IS NULL AND {_COUNTED}
"""

#: The same with ``compactions``, how many there were by then. What a request carries of its
#: attempt are the texts before it with the same number.
CONTEXT_STEPS_SQL: Final = f"""
    SELECT steps.*,
           COUNT(*) FILTER (WHERE steps.compacts) OVER (
               PARTITION BY steps.attempt_id ORDER BY steps.place, steps.side
               ROWS UNBOUNDED PRECEDING
           )::integer AS compactions
    FROM ({_STEPS}) AS steps
"""

#: The requests with the tokens by category that each carried of its attempt, in ``carried``.
CARRIED_SQL: Final = f"""
    SELECT sums.*
    FROM (
        SELECT steps.attempt_id, steps.no, steps.side, steps.place, steps.compactions,
               ARRAY[{
    ", ".join(
        f"COALESCE(SUM(steps.tokens) FILTER (WHERE steps.category = '{category}') OVER before, 0)"
        for category in CATEGORIES
    )
}]::bigint[] AS carried
        FROM ({CONTEXT_STEPS_SQL}) AS steps
        WINDOW before AS (
            PARTITION BY steps.attempt_id, steps.compactions ORDER BY steps.place, steps.side
            ROWS UNBOUNDED PRECEDING
        )
    ) AS sums
    WHERE sums.side = 'request'
"""

#: Of the last request whose size is known.
_LAST: Final = """(ARRAY_AGG(steps.{what} ORDER BY steps.place DESC)
        FILTER (WHERE steps.side = 'request' AND steps.tokens IS NOT NULL))[1]"""
_TOTALS: Final = {
    "requests": "COUNT(*) FILTER (WHERE side = 'request')::integer",
    "subagent_requests": f"""(
        SELECT COUNT(*)::integer FROM agent_spans s
        WHERE {{spans}} AND s.agent IS NOT NULL AND {_COUNTED})""",
    "peak_prompt_tokens": "MAX(tokens) FILTER (WHERE side = 'request')",
    "latest_prompt_tokens": _LAST.format(what="tokens"),
    "latest_request_at": f"""(
        SELECT s.started_at FROM agent_spans s
        WHERE {{spans}} AND s.no = {_LAST.format(what="no")})""",
    # Where only the end of the attempt told it, it stands on the attempt.
    "context_window": """(
        SELECT (s.facts->'context_window')::bigint FROM agent_spans s
        WHERE {spans} AND s.agent IS NULL AND s.facts ? 'context_window'
        ORDER BY s.no DESC LIMIT 1)""",
    "compactions": "COALESCE(MAX(compactions), 0)",
    "recorded": f"""(
        SELECT COALESCE(JSONB_OBJECT_AGG(category, JSONB_BUILD_ARRAY(tokens, items)), '{{{{}}}}')
        FROM (SELECT CASE WHEN platform THEN '{PLATFORM}' ELSE '' END || category AS category,
                     SUM(tokens) AS tokens, COUNT(*) AS items
              FROM steps WHERE side <> 'request' AND chars > 0 GROUP BY 1) AS shares)""",
    "carried": """(
        SELECT COALESCE(JSONB_OBJECT_AGG(category, tokens), '{{}}')
        FROM (SELECT category, SUM(tokens) AS tokens
              FROM steps WHERE side <> 'request' AND chars > 0
                               AND compactions = (SELECT MAX(compactions) FROM steps)
              GROUP BY 1) AS shares)""",
    "texts_cut": "COALESCE(BOOL_OR(cut), FALSE)",
}

#: One row: what the attempt whose spans ``s`` ``{spans}`` selects adds up to.
CONTEXT_TOTALS_SQL: Final = f"""
    WITH steps AS MATERIALIZED ({CONTEXT_STEPS_SQL})
    SELECT {", ".join(f"{_TOTALS[name]} AS {name}" for name in CONTEXT_TOTALS)} FROM steps
"""
