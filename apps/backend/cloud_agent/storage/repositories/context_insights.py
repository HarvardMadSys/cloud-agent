"""An owner's conversations compared by what their model requests carried.

Everything but the owner's prompts comes from what each attempt adds up to.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from cloud_agent.domain.context_insights import (
    ContextActivityDay,
    ContextComposition,
    ContextInsightsSummary,
    ContextProject,
    ContextRange,
    ContextRanking,
    ConversationContext,
    RankingPlace,
    RecordedCategory,
    RecordedComposition,
    RecordedShare,
)
from cloud_agent.storage._sql.attempt_totals import (
    CONTEXT_COLUMNS_SQL,
    JOIN_CONTEXT_SQL,
    JOIN_TOTALS_SQL,
)
from cloud_agent.storage._sql.text_sizes import token_estimate_join_sql

if TYPE_CHECKING:
    from collections.abc import Iterable

    import asyncpg

    from cloud_agent.domain.context_insights import ContextSort

#: Each statement is planned for its own filters: a plan for any of them ran for seconds. No JIT,
#: because compiling took longer than running. Session state must never stay on a pooled connection
#: (``bootstrap/lifespan._release_as_is``).
_SETTINGS_SQL: Final = """
    SET LOCAL statement_timeout = '5s'; SET LOCAL plan_cache_mode = force_custom_plan;
    SET LOCAL jit = off
"""


def _range_runs_sql(f: int, *, day: bool = True, prompt: bool = False) -> str:
    """The owner's runs in a range, as the usage history selects them, filtered.

    ``$1`` to ``$3`` are the owner and the range.

    ``$f`` is the search (title or repository), ``$f+1`` one repository, ``$f+2`` only the
    temporary workspaces, ``$f+3`` one named project, and with ``day`` ``$f+4``/``$f+5`` one
    UTC day inside the range.

    Each conversation is read by its key, behind ``OFFSET 0``: joined freely, the planner
    scanned a whole partial index for every run.
    """
    q, repo, temporary, project = f"${f}", f"${f + 1}", f"${f + 2}", f"${f + 3}"
    day_sql = (
        f"AND (${f + 4}::timestamptz IS NULL"
        f" OR (j.created_at >= ${f + 4} AND j.created_at < ${f + 5}::timestamptz))"
        if day
        else ""
    )
    return f"""
    SELECT j.id, j.thread_id, j.created_at, j.runtime, j.model, t.repo, t.project_id{
        ", j.task_prompt" if prompt else ""
    }
    FROM agent_jobs j
    CROSS JOIN LATERAL (
        SELECT t.repo, t.project_id, t.title, t.deleted_at FROM agent_threads t WHERE t.id = j.thread_id OFFSET 0
    ) t
    WHERE j.user_id = $1 AND j.created_at >= $2 AND j.created_at < $3
      AND j.fork_source_job_id IS NULL AND t.deleted_at IS NULL
      AND ({q}::text = '' OR POSITION(LOWER({q}) IN LOWER(COALESCE(t.title, ''))) > 0
           OR POSITION(LOWER({q}) IN LOWER(COALESCE(t.repo, ''))) > 0)
      AND ({repo}::text IS NULL OR t.repo = {repo})
      AND (NOT {temporary}::boolean OR (t.repo IS NULL AND t.project_id IS NULL))
      AND ({project}::text IS NULL OR t.project_id = {project})
      {day_sql}
    """


def _per_thread_sql(f: int) -> str:
    """Each matching conversation's runs summarized, and its number in the sort ``$4``."""
    return f"""
    WITH runs AS ({_range_runs_sql(f)}),
    -- Each run's attempts, and what the conversation's newest request ran on.
    read AS (
        SELECT r.*, a.id AS attempt_id, {CONTEXT_COLUMNS_SQL},
               FIRST_VALUE((r.runtime, r.model)) OVER (
                   PARTITION BY r.thread_id ORDER BY context.latest_request_at DESC NULLS LAST
               ) AS newest_ran_on
        FROM runs r
        LEFT JOIN agent_attempts a ON a.job_id = r.id
        {JOIN_CONTEXT_SQL}
    ),
    per_thread AS (
        SELECT r.thread_id,
               COUNT(DISTINCT r.id) AS turns,
               MAX(r.created_at) AS last_turn_at,
               ARRAY_AGG(DISTINCT r.runtime) AS runtimes,
               ARRAY_AGG(DISTINCT r.model) AS models,
               COUNT(r.attempt_id) AS attempts,
               COALESCE(SUM(r.requests), 0) AS main_requests,
               COALESCE(SUM(r.subagent_requests), 0) AS subagent_requests,
               MAX(r.peak_prompt_tokens) AS peak_prompt_tokens,
               -- The size of the newest request that has a known one.
               (ARRAY_AGG(r.latest_prompt_tokens ORDER BY r.latest_request_at DESC)
                    FILTER (WHERE r.latest_request_at IS NOT NULL))[1]
                   AS latest_prompt_tokens,
               -- The window last reported for that request's agent and model: a running turn
               -- may not have reported its own yet.
               (ARRAY_AGG(r.context_window ORDER BY r.latest_request_at DESC NULLS LAST)
                    FILTER (WHERE r.context_window IS NOT NULL
                              AND (r.runtime, r.model) IS NOT DISTINCT FROM r.newest_ran_on))[1]
                   AS context_window,
               COALESCE(SUM(r.compactions), 0) AS compactions
        FROM read r
        GROUP BY r.thread_id
    ),
    ranked AS (
        SELECT pt.*,
               CASE $4::text
                   WHEN 'peak' THEN COALESCE(pt.peak_prompt_tokens, -1)
                   WHEN 'compactions' THEN pt.compactions
                   WHEN 'requests' THEN pt.main_requests
                   ELSE 0
               END AS sort_number
        FROM per_thread pt
    )
    """


_PAGE_SQL: Final = f"""
    {_per_thread_sql(9)}
    SELECT ranked.*, t.title, t.repo, (t.archived_at IS NOT NULL) AS archived,
           (SELECT j.id FROM agent_jobs j
            WHERE j.thread_id = ranked.thread_id ORDER BY j.turn_no DESC LIMIT 1)
               AS latest_job_id
    FROM ranked
    JOIN agent_threads t ON t.id = ranked.thread_id
    WHERE $5::bigint IS NULL
       OR (ranked.sort_number, ranked.last_turn_at, ranked.thread_id)
          < ($5::bigint, $6::timestamptz, $7::text)
    ORDER BY ranked.sort_number DESC, ranked.last_turn_at DESC, ranked.thread_id DESC
    LIMIT $8
"""

_SUMMARY_SQL: Final = f"""
    {_per_thread_sql(5)}
    SELECT COUNT(*) AS conversations,
           COUNT(*) FILTER (WHERE peak_prompt_tokens IS NOT NULL OR compactions > 0)
               AS conversations_observed,
           COALESCE(SUM(turns), 0) AS turns,
           COALESCE(SUM(main_requests), 0) AS main_requests,
           COALESCE(SUM(subagent_requests), 0) AS subagent_requests,
           COALESCE(SUM(compactions), 0) AS compactions,
           MAX(peak_prompt_tokens) AS peak_prompt_tokens,
           (SELECT COUNT(*) FROM agent_jobs j JOIN agent_threads t ON t.id = j.thread_id
            WHERE j.user_id = $1 AND j.created_at >= $2 AND j.created_at < $3
              AND j.fork_source_job_id IS NULL AND t.deleted_at IS NOT NULL)
               AS deleted_conversation_runs
    FROM ranked
"""

#: Activity per UTC day of the filtered runs; the heatmap chooses the day, so no day filter.
_ACTIVITY_SQL: Final = f"""
    WITH runs AS ({_range_runs_sql(4, day=False)})
    SELECT (r.created_at AT TIME ZONE 'UTC')::date AS day,
           COUNT(DISTINCT r.id) AS turns,
           COUNT(DISTINCT r.thread_id) AS conversations,
           COALESCE(SUM(context.requests), 0) AS main_requests,
           COALESCE(SUM(context.compactions), 0) AS compactions,
           MAX(context.peak_prompt_tokens) AS peak_prompt_tokens,
           COALESCE(SUM(totals.prompt_tokens), 0)::bigint AS prompt_tokens
    FROM runs r
    LEFT JOIN agent_attempts a ON a.job_id = r.id
    {JOIN_TOTALS_SQL}
    {JOIN_CONTEXT_SQL}
    GROUP BY 1
    ORDER BY 1
"""

#: The projects of the runs the search and day select, the project filter aside.
_PROJECTS_SQL: Final = f"""
    WITH runs AS ({_range_runs_sql(4)})
    SELECT r.repo, r.project_id,
           (SELECT p.name FROM agent_projects p WHERE p.id = r.project_id) AS project_name,
           COUNT(DISTINCT r.thread_id) AS conversations,
           COUNT(DISTINCT r.id) AS turns,
           COALESCE(SUM(context.requests), 0) AS main_requests,
           COALESCE(SUM(context.compactions), 0) AS compactions,
           MAX(context.peak_prompt_tokens) AS peak_prompt_tokens,
           MAX(r.created_at) AS last_turn_at
    FROM runs r
    LEFT JOIN agent_attempts a ON a.job_id = r.id
    {JOIN_CONTEXT_SQL}
    GROUP BY r.repo, r.project_id
    ORDER BY conversations DESC, turns DESC, r.repo NULLS LAST, r.project_id NULLS LAST
"""

#: The key of each category in what an attempt recorded, except for the owner's prompts and the
#: texts of the platform.
_RECORDED_AS: Final[dict[RecordedCategory, str]] = {
    "user_messages": "user",
    "assistant": "assistant",
    "reasoning": "reasoning",
    "tool_calls": "tool_calls",
    "tool_results": "tool_results",
    "compaction_summary": "summary",
    "injected": "inject",
    "skills": "skill",
}


def _tokens_sql(*keys: str) -> str:
    shares = " + ".join(f"COALESCE((context.recorded->'{key}'->>0)::bigint, 0)" for key in keys)
    return f"COALESCE(SUM({shares}), 0)::bigint"


#: What each matching conversation recorded, from the last attempt of each turn.
_COMPOSITION_SQL: Final = f"""
    WITH runs AS ({_range_runs_sql(4, prompt=True)})
    SELECT r.thread_id COLLATE "C" AS thread_id, COUNT(*) AS turns,
           COUNT(*) FILTER (WHERE context.texts_cut) AS turns_truncated,
           SUM(prompt.tokens)::bigint AS turn_prompts,
           {_tokens_sql("platform_inject", "platform_skill")} AS platform_context,
           {", ".join(f"{_tokens_sql(key)} AS {name}" for name, key in _RECORDED_AS.items())}
    FROM (SELECT * FROM runs WHERE $10::text[] IS NULL OR thread_id = ANY($10::text[])) AS r
    LEFT JOIN LATERAL (
        SELECT id FROM agent_attempts WHERE job_id = r.id ORDER BY attempt_no DESC, id DESC LIMIT 1
    ) AS a ON TRUE
    {JOIN_CONTEXT_SQL}
    {token_estimate_join_sql("COALESCE(r.task_prompt, '')", "prompt")}
    GROUP BY r.thread_id COLLATE "C"
"""
_CATEGORIES: Final[tuple[RecordedCategory, ...]] = (
    "turn_prompts",
    "platform_context",
    *_RECORDED_AS,
)


class PostgresContextInsights:
    """Ranks the conversations of a range."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    async def ranking(
        self, runs: ContextRange, *, sort: ContextSort, after: RankingPlace | None, limit: int
    ) -> ContextRanking:
        """``limit`` conversations with runs in the range, after the place that a page ended at.

        The page and the sums come from one moment. The first page also has what every matching
        conversation adds up to by day, by project and by the kinds of its texts.
        """
        owned = (runs.user_id, runs.since, runs.until)
        filters = runs.filters
        project = (filters.repo, filters.temporary, filters.project_id)
        day = (filters.day_since, filters.day_until)
        chosen = (filters.q, *project, *day)
        async with (
            self._pool.acquire() as conn,
            conn.transaction(isolation="repeatable_read", readonly=True),
        ):
            await conn.execute(_SETTINGS_SQL)
            rows = await conn.fetch(
                _PAGE_SQL, *owned, sort, *(after or (None,) * 3), limit + 1, *chosen
            )
            summary = await conn.fetchrow(_SUMMARY_SQL, *owned, sort, *chosen)
            listed = rows[:limit]
            composed = await conn.fetch(
                _COMPOSITION_SQL,
                *owned,
                *chosen,
                None if after is None else [row["thread_id"] for row in listed],
            )
            activity = projects = None
            if after is None:
                activity = await conn.fetch(_ACTIVITY_SQL, *owned, filters.q, *project)
                projects = await conn.fetch(
                    _PROJECTS_SQL, *owned, filters.q, None, False, None, *day
                )
        recorded = {row["thread_id"]: _composition([row]) for row in composed}
        return ContextRanking(
            conversations=[_conversation(row, recorded) for row in listed],
            following=RankingPlace(
                listed[-1]["sort_number"], listed[-1]["last_turn_at"], listed[-1]["thread_id"]
            )
            if len(rows) > limit
            else None,
            summary=ContextInsightsSummary(**summary),
            activity=None if activity is None else [ContextActivityDay(**row) for row in activity],
            projects=None if projects is None else [ContextProject(**row) for row in projects],
            composition=_composition(composed) if after is None else None,
        )


def _conversation(row: Any, recorded: dict[str, ContextComposition]) -> ConversationContext:
    told = {name: row[name] for name in ConversationContext.model_fields if name in row}
    for name in ("runtimes", "models"):
        told[name] = sorted(filter(None, told[name]))
    return ConversationContext(**told, composition=recorded.get(row["thread_id"]))


def _composition(rows: Iterable[Any]) -> ContextComposition:
    """What several conversations recorded together."""
    rows = list(rows)
    tokens = {name: sum(row[name] for row in rows) for name in _CATEGORIES}
    return ContextComposition(
        recorded=RecordedComposition(
            categories=[
                RecordedShare(key=key, tokens=held) for key, held in tokens.items() if held
            ],
            total_tokens=sum(tokens.values()),
            turns=sum(row["turns"] for row in rows),
            turns_truncated=sum(row["turns_truncated"] for row in rows),
        )
    )
