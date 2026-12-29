"""Owner-scoped context reads: one conversation, and every conversation in a range.

Attempt profiles (``agent_attempt_context_profiles``) are a derived cache of the event
ledger: a read refreshes the stale ones. Every statement names the owner, so a conversation
that is not theirs, or is deleted, reads as absent.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any, override

from cloud_agent.context.context_dna import MAX_DNA_REQUESTS, DnaBands, window_bands
from cloud_agent.context.context_insights import InsightsFilters
from cloud_agent.context.context_profile import (
    CONTENT_CATEGORIES,
    CONTEXT_PROFILE_VERSION,
    ContextProfileAccumulator,
)
from cloud_agent.context.context_request import (
    LocatedRequest,
    RequestComposition,
    assemble_request,
    locate_request,
)
from cloud_agent.context.context_view import request_points
from cloud_agent.ports.context_queries import ContextQueries
from cloud_agent.storage._sql.context import (
    CONTEXT_EVENT_PAYLOAD_SQL,
    COUNTED_TEXT_JOIN_SQL,
    ascii_count_sql,
    cjk_count_sql,
    token_estimate_join_sql,
)
from cloud_agent.storage._sql.context_reductions import (
    COVERED_SQL,
    ContextReduction,
    KeptReductions,
)
from cloud_agent.storage._sql.rows import load_json

if TYPE_CHECKING:
    from datetime import datetime

    import asyncpg

    from cloud_agent.context.context_insights import ContextInsightsCursor, ContextSort


#: Events one page of a profile refresh reads.
CONTEXT_EVENT_PAGE_SIZE = 1_000
#: How long one statement of an insights page may run, in milliseconds.
INSIGHTS_STATEMENT_TIMEOUT_MS = 5_000

_THREAD_ROWS_SQL = f"""
    /* thread_context_rows */
    WITH owned AS MATERIALIZED (
        SELECT j.thread_id
        FROM agent_jobs j
        JOIN agent_threads t ON t.id = j.thread_id
        WHERE j.id = $1 AND j.user_id = $2 AND t.deleted_at IS NULL
    )
    SELECT owned.thread_id,
           j.id AS job_id, j.turn_no, j.created_at, j.runtime, j.model, j.state,
           (j.fork_source_job_id IS NOT NULL) AS copied,
           length(j.task_prompt) AS prompt_chars,
           prompt.tokens::bigint AS prompt_tokens,
           a.id AS attempt_id, a.attempt_no, a.status = 'running' AS attempt_running,
           latest.event_seq,
           p.event_seq AS profile_seq, p.reducer_version, p.profile
    FROM owned
    JOIN agent_jobs j ON j.thread_id = owned.thread_id AND j.user_id = $2
    {token_estimate_join_sql("COALESCE(j.task_prompt, '')", "prompt")}
    LEFT JOIN agent_attempts a ON a.job_id = j.id
    LEFT JOIN LATERAL (
        SELECT e.seq AS event_seq
        FROM agent_job_events e
        WHERE e.attempt_id = a.id
        ORDER BY e.seq DESC
        LIMIT 1
    ) latest ON TRUE
    LEFT JOIN agent_attempt_context_profiles p ON p.attempt_id = a.id
    ORDER BY j.turn_no, a.attempt_no, a.id
"""

_EVENTS_SQL = f"""
    /* context_profile_events */
    SELECT e.id, e.seq, e.event_type, e.created_at, e.xmin::text::bigint AS written_by,
           {CONTEXT_EVENT_PAYLOAD_SQL.strip()} AS payload
    FROM agent_job_events e
    {COUNTED_TEXT_JOIN_SQL.strip()}
    WHERE e.attempt_id = $1
      AND ($2::integer IS NULL OR e.seq > $2)
      AND e.seq <= $3
    ORDER BY e.seq
    LIMIT $4
"""

_STORE_SQL = """
    /* context_profile_store */
    INSERT INTO agent_attempt_context_profiles
        (attempt_id, event_seq, reducer_version, main_requests, subagent_requests,
         peak_prompt_tokens, latest_prompt_tokens, latest_observed_at, context_window,
         compactions, profile)
    SELECT attempt_id, event_seq, reducer_version, main_requests, subagent_requests,
           peak_prompt_tokens, latest_prompt_tokens, latest_observed_at, context_window,
           compactions, profile
    FROM jsonb_to_recordset($1::jsonb) AS refreshed(
        attempt_id bigint,
        event_seq integer,
        reducer_version integer,
        main_requests integer,
        subagent_requests integer,
        peak_prompt_tokens bigint,
        latest_prompt_tokens bigint,
        latest_observed_at timestamptz,
        context_window bigint,
        compactions integer,
        profile jsonb
    )
    -- One order for every read that stores the same attempts, or two of them deadlock.
    ORDER BY attempt_id
    ON CONFLICT (attempt_id) DO UPDATE
    SET event_seq = EXCLUDED.event_seq,
        reducer_version = EXCLUDED.reducer_version,
        main_requests = EXCLUDED.main_requests,
        subagent_requests = EXCLUDED.subagent_requests,
        peak_prompt_tokens = EXCLUDED.peak_prompt_tokens,
        latest_prompt_tokens = EXCLUDED.latest_prompt_tokens,
        latest_observed_at = EXCLUDED.latest_observed_at,
        context_window = EXCLUDED.context_window,
        compactions = EXCLUDED.compactions,
        profile = EXCLUDED.profile,
        updated_at = NOW()
    WHERE agent_attempt_context_profiles.event_seq <= EXCLUDED.event_seq
"""


def _range_runs_sql(f: int, *, day: bool = True, prompt: bool = False) -> str:
    """The owner's runs in a range, as the usage history selects them, filtered.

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


_STALE_SQL = f"""
    /* context_insights_stale */
    WITH runs AS ({_range_runs_sql(6)})
    SELECT a.id AS attempt_id, a.job_id, a.status = 'running' AS running, latest.event_seq
    FROM runs r
    JOIN agent_attempts a ON a.job_id = r.id
    CROSS JOIN LATERAL (
        SELECT e.seq AS event_seq
        FROM agent_job_events e
        WHERE e.attempt_id = a.id
        ORDER BY e.seq DESC
        LIMIT 1
    ) latest
    LEFT JOIN agent_attempt_context_profiles p ON p.attempt_id = a.id
    WHERE p.attempt_id IS NULL OR p.event_seq <> latest.event_seq
       OR p.reducer_version <> $4
    ORDER BY r.created_at DESC, a.id DESC
    LIMIT $5
"""


def _per_thread_sql(f: int) -> str:
    """Each matching conversation's runs summarized, and its sort number (``$5``)."""
    return f"""
    WITH runs AS ({_range_runs_sql(f)}),
    -- Each run's attempts, and what the conversation's newest request ran on.
    read AS (
        SELECT r.*, a.id AS attempt_id, p.attempt_id IS NOT NULL AS profiled,
               p.main_requests, p.subagent_requests, p.peak_prompt_tokens, p.latest_prompt_tokens,
               p.latest_observed_at, p.context_window, p.compactions,
               FIRST_VALUE((r.runtime, r.model)) OVER (
                   PARTITION BY r.thread_id ORDER BY p.latest_observed_at DESC NULLS LAST
               ) AS newest_ran_on
        FROM runs r
        LEFT JOIN agent_attempts a ON a.job_id = r.id
        LEFT JOIN agent_attempt_context_profiles p
            ON p.attempt_id = a.id AND p.reducer_version = $4
    ),
    per_thread AS (
        SELECT r.thread_id,
               COUNT(DISTINCT r.id) AS turns,
               MAX(r.created_at) AS last_turn_at,
               ARRAY_AGG(DISTINCT r.runtime) AS runtimes,
               ARRAY_AGG(DISTINCT r.model) AS models,
               COUNT(r.attempt_id) AS attempts,
               -- An attempt without events has nothing to read: it is as read
               -- as one whose profile is stored.
               COUNT(r.attempt_id) FILTER (
                   WHERE r.profiled
                      OR NOT EXISTS (SELECT 1 FROM agent_job_events e WHERE e.attempt_id = r.attempt_id)
               ) AS attempts_profiled,
               COALESCE(SUM(r.main_requests), 0) AS main_requests,
               COALESCE(SUM(r.subagent_requests), 0) AS subagent_requests,
               MAX(r.peak_prompt_tokens) AS peak_prompt_tokens,
               -- The newest request's, which is NULL when its size was not reported.
               (ARRAY_AGG(r.latest_prompt_tokens ORDER BY r.latest_observed_at DESC)
                    FILTER (WHERE r.latest_observed_at IS NOT NULL))[1]
                   AS latest_prompt_tokens,
               -- The window last reported for that request's agent and model: a running turn
               -- may not have reported its own yet.
               (ARRAY_AGG(r.context_window ORDER BY r.latest_observed_at DESC NULLS LAST)
                    FILTER (WHERE r.context_window IS NOT NULL
                              AND (r.runtime, r.model) IS NOT DISTINCT FROM r.newest_ran_on))[1]
                   AS context_window,
               COALESCE(SUM(r.compactions), 0) AS compactions
        FROM read r
        GROUP BY r.thread_id
    ),
    ranked AS (
        SELECT pt.*,
               CASE $5::text
                   WHEN 'peak' THEN COALESCE(pt.peak_prompt_tokens, -1)
                   WHEN 'compactions' THEN pt.compactions
                   WHEN 'requests' THEN pt.main_requests
                   ELSE 0
               END AS sort_number
        FROM per_thread pt
    )
    """


_PAGE_SQL = f"""
    /* context_insights_page */
    {_per_thread_sql(10)}
    SELECT ranked.*, t.title, t.repo, (t.archived_at IS NOT NULL) AS archived,
           (SELECT j.id FROM agent_jobs j
            WHERE j.thread_id = ranked.thread_id ORDER BY j.turn_no DESC LIMIT 1)
               AS latest_job_id
    FROM ranked
    JOIN agent_threads t ON t.id = ranked.thread_id
    WHERE $6::bigint IS NULL
       OR (ranked.sort_number, ranked.last_turn_at, ranked.thread_id)
          < ($6::bigint, $7::timestamptz, $8::text)
    ORDER BY ranked.sort_number DESC, ranked.last_turn_at DESC, ranked.thread_id DESC
    LIMIT $9
"""

_SUMMARY_SQL = f"""
    /* context_insights_summary */
    {_per_thread_sql(6)}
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

_PENDING_SQL = f"""
    /* context_insights_pending */
    SELECT COUNT(*) FROM ({_STALE_SQL}) pending
"""

#: Activity per UTC day of the filtered runs; the heatmap chooses the day, so no day filter.
_ACTIVITY_SQL = f"""
    /* context_insights_activity */
    WITH runs AS ({_range_runs_sql(5, day=False)})
    SELECT (r.created_at AT TIME ZONE 'UTC')::date AS day,
           COUNT(DISTINCT r.id) AS turns,
           COUNT(DISTINCT r.thread_id) AS conversations,
           COALESCE(SUM(p.main_requests), 0) AS main_requests,
           COALESCE(SUM(p.compactions), 0) AS compactions,
           MAX(p.peak_prompt_tokens) AS peak_prompt_tokens,
           COALESCE(SUM((p.profile->'totals'->'main'->>'prompt_tokens')::bigint), 0)::bigint
               AS prompt_tokens
    FROM runs r
    LEFT JOIN agent_attempts a ON a.job_id = r.id
    LEFT JOIN agent_attempt_context_profiles p
        ON p.attempt_id = a.id AND p.reducer_version = $4
    GROUP BY 1
    ORDER BY 1
"""

#: The projects of the runs the search and day select, the project filter aside.
_PROJECTS_SQL = f"""
    /* context_insights_projects */
    WITH runs AS ({_range_runs_sql(5)})
    SELECT r.repo, r.project_id,
           (SELECT p.name FROM agent_projects p WHERE p.id = r.project_id) AS project_name,
           COUNT(DISTINCT r.thread_id) AS conversations,
           COUNT(DISTINCT r.id) AS turns,
           COALESCE(SUM(p.main_requests), 0) AS main_requests,
           COALESCE(SUM(p.compactions), 0) AS compactions,
           MAX(p.peak_prompt_tokens) AS peak_prompt_tokens,
           MAX(r.created_at) AS last_turn_at
    FROM runs r
    LEFT JOIN agent_attempts a ON a.job_id = r.id
    LEFT JOIN agent_attempt_context_profiles p
        ON p.attempt_id = a.id AND p.reducer_version = $4
    GROUP BY r.repo, r.project_id
    ORDER BY conversations DESC, turns DESC, r.repo NULLS LAST, r.project_id NULLS LAST
"""

_CATEGORY_SUMS_SQL = ",\n           ".join(
    f"COALESCE(SUM((p.profile->'content'->'categories'->'{category}'->>'tokens')::bigint), 0)"
    f" AS {category}"
    for category in CONTENT_CATEGORIES
)

#: Each matching conversation's composition. Recorded content counts every stored item once,
#: from the attempt each turn kept.
#:
#: One row per run, read by index lookups and then summed. Joining whole-range sets, or a
#: profiles table without ``OFFSET 0``, lets a bad row estimate rescan one side for every row
#: of the other: over a minute on 10,250 runs, against a quarter of a second. An ASCII prompt
#: skips the two character-class rewrites, and ids group bytewise.
_COMPOSITION_SQL = f"""
    /* context_insights_composition */
    WITH runs AS ({_range_runs_sql(5, prompt=True)}),
    chosen AS (
        SELECT * FROM runs WHERE $11::text[] IS NULL OR thread_id = ANY($11::text[])
    )
    SELECT r.thread_id COLLATE "C" AS thread_id,
           COUNT(*) AS turns,
           -- A turn whose kept attempt stored no event has nothing to
           -- read: it is as read as one whose profile is stored.
           COUNT(*) FILTER (
               WHERE p.attempt_id IS NOT NULL
                  OR NOT EXISTS (SELECT 1 FROM agent_job_events e
                                 WHERE e.attempt_id = k.attempt_id)
           ) AS turns_profiled,
           COUNT(*) FILTER (WHERE (p.profile->'content'->>'truncated')::boolean)
               AS turns_truncated,
           COALESCE(SUM(prompt.tokens), 0) AS prompt_tokens,
           COALESCE(SUM(platform.tokens), 0) AS platform_tokens,
           {_CATEGORY_SUMS_SQL}
    FROM chosen r
    CROSS JOIN LATERAL (
        SELECT (ARRAY_AGG(a.id ORDER BY a.attempt_no DESC, a.id DESC))[1] AS attempt_id
        FROM agent_attempts a
        WHERE a.job_id = r.id
    ) k
    LEFT JOIN LATERAL (
        SELECT p.attempt_id, p.profile FROM agent_attempt_context_profiles p
        WHERE p.attempt_id = k.attempt_id AND p.reducer_version = $4 OFFSET 0
    ) p ON TRUE
    {token_estimate_join_sql("COALESCE(r.task_prompt, '')", "prompt")}
    CROSS JOIN LATERAL (
        SELECT SUM((ev->>'tokens')::bigint) AS tokens
        FROM jsonb_array_elements(COALESCE(p.profile->'events', '[]'::jsonb)) ev
        WHERE ev->>'kind' = 'injection' AND left(ev->>'source', 9) = 'platform_'
          AND ev->>'tokens' ~ '^[0-9]{{1,12}}$'
    ) platform
    GROUP BY r.thread_id COLLATE "C"
"""

#: The text of a stored content event.
_BODY_SQL = """
CROSS JOIN LATERAL (
    SELECT COALESCE(CASE e.event_type
        WHEN 'tool_use' THEN COALESCE(e.payload->>'name', '') || ' '
                             || COALESCE((e.payload->'input')::text, '')
        WHEN 'tool_result' THEN e.payload->>'content'
        WHEN 'lifecycle' THEN COALESCE(e.payload->>'summary_text', e.payload->>'text')
        ELSE e.payload->>'text'
    END, '') AS text
) body
"""

_CONTENT_EVENTS_SQL = """
    (e.event_type IN ('message', 'thinking', 'tool_use', 'tool_result', 'user_message')
     OR (e.event_type = 'lifecycle'
         AND e.payload->>'phase' IN ('compaction_summary', 'compact_boundary',
                                     'context_injection')))
"""

_COUNTS_SQL = f"""
    length(body.text) AS chars,
    {cjk_count_sql("body.text")} AS cjk,
    {ascii_count_sql("body.text")} AS ascii,
    left(body.text, 200) AS preview
"""

#: The carried attempts' content up to the request, newest first, bounded.
_REQUEST_EVENTS_SQL = f"""
    /* context_request_events */
    SELECT e.id, e.attempt_id, e.seq, e.event_type,
           e.payload->>'phase' AS phase,
           e.payload->>'usage_id' AS usage_id,
           (COALESCE(e.payload->>'parent_tool_use_id', '') <> ''
            OR COALESCE(e.payload->>'agent_thread_id', '') <> '') AS subagent,
           e.payload->>'name' AS name,
           e.payload->>'id' AS call_id,
           e.payload->>'tool_use_id' AS tool_use_id,
           {_COUNTS_SQL.strip()},
           (e.payload->>'truncated' = 'true' OR e.payload ? 'original_payload_bytes') IS TRUE
               AS truncated,
           CASE WHEN e.event_type = 'lifecycle'
                     AND COALESCE(e.payload->>'chars', e.payload->>'summary_chars') ~ '^[0-9]{{1,9}}$'
                THEN COALESCE(e.payload->>'chars', e.payload->>'summary_chars')::integer
           END AS stored_chars
    FROM agent_job_events e
    {_BODY_SQL.strip()}
    WHERE e.attempt_id = ANY($1::bigint[])
      AND (e.attempt_id <> $2 OR e.seq < $3)
      AND {_CONTENT_EVENTS_SQL.strip()}
    ORDER BY e.id DESC
    LIMIT $4
"""

_REQUEST_PROMPTS_SQL = f"""
    /* context_request_prompts */
    SELECT j.id AS job_id, j.turn_no, {_COUNTS_SQL.strip()}
    FROM agent_jobs j
    CROSS JOIN LATERAL (SELECT COALESCE(j.task_prompt, '') AS text) body
    WHERE j.id = ANY($1::text[])
    ORDER BY j.turn_no
"""

_SUPERSEDED_SQL = f"""
    /* context_request_superseded */
    SELECT COUNT(*)
    FROM agent_job_events e
    WHERE e.attempt_id = ANY($1::bigint[]) AND {_CONTENT_EVENTS_SQL.strip()}
"""

_REQUEST_EVENT_SQL = """
    SELECT e.payload->>'usage_id' AS usage_id
    FROM agent_job_events e WHERE e.id = $1 AND e.attempt_id = $2
"""

_SNAPSHOT_SQL = """
    SELECT CASE WHEN e.payload->>'phase' = 'init'
                THEN jsonb_build_object('source', 'claude_init', 'harness', e.payload->'harness')
                ELSE e.payload->'snapshot' END AS snapshot
    FROM agent_job_events e
    WHERE e.id = $1 AND e.attempt_id = $2 AND e.event_type = 'lifecycle'
      AND e.payload->>'phase' IN ('context_snapshot', 'init')
"""

_PREFIX_SQL = """
    SELECT e.payload->'prefix' AS prefix
    FROM agent_job_events e
    WHERE e.id = $1 AND e.attempt_id = $2 AND e.event_type = 'lifecycle'
      AND e.payload->>'phase' = 'request_prefix'
"""

#: One stored event's text, only when it belongs to the caller's undeleted
#: conversation that holds ``$3``.
_EVENT_CONTENT_SQL = f"""
    /* context_event_content */
    SELECT e.id, e.event_type, e.payload->>'phase' AS phase,
           length(body.text) AS total_chars,
           substr(body.text, $4 + 1, $5) AS text,
           (e.payload->>'truncated' = 'true' OR e.payload ? 'original_payload_bytes') IS TRUE
               AS truncated
    FROM agent_job_events e
    JOIN agent_jobs j ON j.id = e.job_id
    JOIN agent_threads t ON t.id = j.thread_id
    {_BODY_SQL.strip()}
    WHERE e.id = $1 AND j.user_id = $2 AND t.deleted_at IS NULL
      AND {_CONTENT_EVENTS_SQL.strip()}
      AND j.thread_id = (
          SELECT owner_job.thread_id FROM agent_jobs owner_job
          WHERE owner_job.id = $3 AND owner_job.user_id = $2
      )
"""

#: Stored events one composition reads; past it, the oldest are not listed.
MAX_REQUEST_EVENTS = 20_000


def _summary_record(target: dict[str, Any], profile: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "main_requests",
        "subagent_requests",
        "peak_prompt_tokens",
        "latest_prompt_tokens",
        "latest_observed_at",
        "context_window",
        "compactions",
    )
    return {
        "attempt_id": target["attempt_id"],
        "event_seq": target["event_seq"],
        "reducer_version": CONTEXT_PROFILE_VERSION,
        **{key: profile["summary"][key] for key in keys},
        "profile": profile,
    }


async def _kept_reduction(
    conn: Any, target: dict[str, Any], kept: KeptReductions | None
) -> ContextReduction | None:
    """What an earlier read left of the attempt, while the events it read are stored unchanged."""
    reduction = kept.load(target["attempt_id"]) if kept is not None else None
    if kept is None or reduction is None:
        return None
    if reduction.seq is None or reduction.seq > target["event_seq"]:
        # A reader that listed the attempt later went further than this one answers for.
        return None
    stored = await conn.fetchrow(COVERED_SQL, target["attempt_id"], reduction.seq)
    if reduction.covered == tuple(stored):
        return reduction
    kept.drop(target["attempt_id"])
    return None


async def _profile_attempt(
    conn: Any, target: dict[str, Any], kept: KeptReductions | None
) -> tuple[dict[str, Any], int]:
    """Derive one attempt's profile from ordered pages; also the events read."""
    reduction = await _kept_reduction(conn, target, kept) or ContextReduction(
        ContextProfileAccumulator(attempt_id=target["attempt_id"], job_id=target["job_id"])
    )
    read = 0
    while reduction.seq is None or reduction.seq < target["event_seq"]:
        rows = await conn.fetch(
            _EVENTS_SQL,
            target["attempt_id"],
            reduction.seq,
            target["event_seq"],
            CONTEXT_EVENT_PAGE_SIZE,
        )
        if not rows:
            break
        read += len(rows)
        # On a thread: a page of long events is some 0.1 s of parsing and counting.
        await asyncio.to_thread(reduction.fold, rows)
        if len(rows) < CONTEXT_EVENT_PAGE_SIZE:
            break
    if kept is not None and target.get("running"):
        kept.keep(reduction)
    return reduction.accumulator.finish(), read


async def refresh_profiles(
    conn: Any,
    targets: list[dict[str, Any]],
    *,
    event_budget: int | None = None,
    kept: KeptReductions | None = None,
) -> dict[int, dict[str, Any]]:
    """Derive and store profiles for stale attempts; the new ones by attempt id.

    ``event_budget`` stops new attempts from starting; a started one is always finished.
    With ``kept``, a running attempt goes on from what the last read of it left there.
    """
    refreshed: dict[int, dict[str, Any]] = {}
    records = []
    read = 0
    for target in targets:
        if event_budget is not None and read >= event_budget:
            break
        profile, count = await _profile_attempt(conn, target, kept)
        read += count
        refreshed[target["attempt_id"]] = profile
        records.append(_summary_record(target, profile))
    if records:
        await conn.execute(_STORE_SQL, json.dumps(records, default=str))
    return refreshed


#: Each read is planned for its own optional filters: the composition's generic plan ran past
#: the timeout. No JIT: compiling took longer than running. Session state must never stay on a
#: pooled connection (``bootstrap/lifespan._release_as_is``).
_READ_SETTINGS_SQL = "SET {scope}plan_cache_mode = force_custom_plan; SET {scope}jit = off"


class PostgresContextQueries(ContextQueries):
    """The context reads behind the Context view and the Usage page's insights."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Share the existing pool."""
        self._pool = pool
        self._kept = KeptReductions()

    @override
    async def thread_context(self, *, job_id: str, user_id: str) -> dict[str, Any] | None:
        async with self._pool.acquire() as conn:
            rows = [dict(row) for row in await conn.fetch(_THREAD_ROWS_SQL, job_id, user_id)]
            if not rows:
                return None
            stale = [
                {
                    "attempt_id": int(row["attempt_id"]),
                    "job_id": str(row["job_id"]),
                    "event_seq": int(row["event_seq"]),
                    "running": row["attempt_running"],
                }
                for row in rows
                if row["attempt_id"] is not None
                and row["event_seq"] is not None
                and (
                    row["profile_seq"] != row["event_seq"]
                    or row["reducer_version"] != CONTEXT_PROFILE_VERSION
                )
            ]
            refreshed = await refresh_profiles(conn, stale, kept=self._kept) if stale else {}
        for row in rows:
            if row["attempt_id"] is not None and not row["attempt_running"]:
                self._kept.drop(int(row["attempt_id"]))
        # On a thread: decoding every stored profile grows with the conversation.
        return await asyncio.to_thread(_thread_result, rows, refreshed)

    @override
    async def insights_page(
        self,
        *,
        user_id: str,
        since: datetime,
        until: datetime,
        sort: ContextSort,
        cursor: ContextInsightsCursor | None,
        limit: int,
        refresh_attempts: int,
        refresh_events: int,
        pending_cap: int,
        filters: InsightsFilters | None = None,
    ) -> dict[str, Any]:
        chosen = filters or InsightsFilters()
        runs = chosen.params()
        async with self._pool.acquire() as conn:
            await conn.execute(f"SET statement_timeout = {INSIGHTS_STATEMENT_TIMEOUT_MS}")
            await conn.execute(_READ_SETTINGS_SQL.format(scope=""))
            try:
                stale = [
                    dict(row)
                    for row in await conn.fetch(
                        _STALE_SQL,
                        user_id,
                        since,
                        until,
                        CONTEXT_PROFILE_VERSION,
                        refresh_attempts,
                        *runs,
                    )
                ]
                refreshed = await refresh_profiles(
                    conn, stale, event_budget=refresh_events, kept=self._kept
                )
                for target in stale:
                    if target["attempt_id"] in refreshed and not target["running"]:
                        self._kept.drop(target["attempt_id"])
            finally:
                await conn.execute("RESET statement_timeout; RESET plan_cache_mode; RESET jit")
            async with conn.transaction(isolation="repeatable_read", readonly=True):
                await conn.execute(f"SET LOCAL statement_timeout = {INSIGHTS_STATEMENT_TIMEOUT_MS}")
                await conn.execute(_READ_SETTINGS_SQL.format(scope="LOCAL "))
                page = [
                    dict(row)
                    for row in await conn.fetch(
                        _PAGE_SQL,
                        user_id,
                        since,
                        until,
                        CONTEXT_PROFILE_VERSION,
                        sort,
                        cursor.number if cursor else None,
                        cursor.at if cursor else None,
                        cursor.thread_id if cursor else None,
                        limit + 1,
                        *runs,
                    )
                ]
                summary = dict(
                    await conn.fetchrow(
                        _SUMMARY_SQL, user_id, since, until, CONTEXT_PROFILE_VERSION, sort, *runs
                    )
                )
                pending = int(
                    await conn.fetchval(
                        _PENDING_SQL,
                        user_id,
                        since,
                        until,
                        CONTEXT_PROFILE_VERSION,
                        pending_cap + 1,
                        *runs,
                    )
                )
                details: dict[str, Any] = {}
                if cursor is None:
                    details["activity"] = [
                        dict(row)
                        for row in await conn.fetch(
                            _ACTIVITY_SQL,
                            user_id,
                            since,
                            until,
                            CONTEXT_PROFILE_VERSION,
                            *chosen.params(day=False),
                        )
                    ]
                    details["projects"] = [
                        dict(row)
                        for row in await conn.fetch(
                            _PROJECTS_SQL,
                            user_id,
                            since,
                            until,
                            CONTEXT_PROFILE_VERSION,
                            *chosen.params(project=False),
                        )
                    ]
                composition = [
                    dict(row)
                    for row in await conn.fetch(
                        _COMPOSITION_SQL,
                        user_id,
                        since,
                        until,
                        CONTEXT_PROFILE_VERSION,
                        *runs,
                        None if cursor is None else [row["thread_id"] for row in page],
                    )
                ]
        return {
            "page": page,
            "summary": summary,
            "pending": pending,
            "refreshed": len(refreshed),
            "composition": composition,
            **details,
        }

    @override
    async def request_composition(
        self, *, job_id: str, user_id: str, event_id: int
    ) -> RequestComposition | None:
        thread = await self.thread_context(job_id=job_id, user_id=user_id)
        if thread is None:
            return None
        # On a thread, before taking a connection: CPU work that grows with the conversation.
        located = await asyncio.to_thread(_located_request, thread, event_id)
        if located is None:
            return None
        async with (
            self._pool.acquire() as conn,
            conn.transaction(isolation="repeatable_read", readonly=True),
        ):
            await conn.execute("SET LOCAL statement_timeout = '10s'")
            reads = await _request_reads(conn, located, event_id)
        return await asyncio.to_thread(_composition, located, reads)

    @override
    async def dna_bands(
        self, *, job_id: str, user_id: str, first: int, last: int
    ) -> DnaBands | None:
        thread = await self.thread_context(job_id=job_id, user_id=user_id)
        if thread is None:
            return None
        # As in ``request_composition``.
        located = await asyncio.to_thread(_window_requests, thread, first, last)
        if not located:
            return DnaBands(requests=[])
        attempts = sorted({key for item in located for key in item.carried_attempts})
        jobs = sorted({job for item in located for job in item.carried_jobs})
        end = located[-1].point
        async with (
            self._pool.acquire() as conn,
            conn.transaction(isolation="repeatable_read", readonly=True),
        ):
            await conn.execute("SET LOCAL statement_timeout = '10s'")
            events = await conn.fetch(
                _REQUEST_EVENTS_SQL, attempts, end.attempt_id, end.seq, MAX_REQUEST_EVENTS
            )
            prompts = [dict(row) for row in await conn.fetch(_REQUEST_PROMPTS_SQL, jobs)]
        return await asyncio.to_thread(_window_bands, located, prompts, events)

    @override
    async def event_content(
        self, *, job_id: str, user_id: str, event_id: int, offset: int, limit: int
    ) -> dict[str, Any] | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(_EVENT_CONTENT_SQL, event_id, user_id, job_id, offset, limit)
        return dict(row) if row is not None else None


def _thread_result(
    rows: list[dict[str, Any]], refreshed: dict[int, dict[str, Any]]
) -> dict[str, Any]:
    jobs: dict[str, dict[str, Any]] = {}
    attempts: list[dict[str, Any]] = []
    for row in rows:
        jobs.setdefault(
            str(row["job_id"]),
            {
                "job_id": str(row["job_id"]),
                "turn_no": row["turn_no"],
                "created_at": row["created_at"],
                "runtime": row["runtime"],
                "model": row["model"],
                "state": row["state"],
                "copied": row["copied"],
                "prompt_chars": row["prompt_chars"],
                "prompt_tokens": row["prompt_tokens"],
            },
        )
        if row["attempt_id"] is None:
            continue
        attempt_id = int(row["attempt_id"])
        if attempt_id in refreshed:
            profile: Any = refreshed[attempt_id]
        elif row["event_seq"] is None:
            profile = None
        else:
            profile = load_json(row["profile"])
        attempts.append(
            {"attempt_id": attempt_id, "job_id": str(row["job_id"]), "profile": profile}
        )
    return {
        "thread_id": str(rows[0]["thread_id"]),
        "jobs": list(jobs.values()),
        "attempts": attempts,
    }


def _located_request(thread: Mapping[str, Any], event_id: int) -> LocatedRequest | None:
    """The listed request ``event_id`` reported, located in its conversation."""
    jobs, attempts = thread["jobs"], thread["attempts"]
    point = request_points(jobs=jobs, attempts=attempts).find(event_id)
    return None if point is None else locate_request(point=point, jobs=jobs, attempts=attempts)


def _window_requests(thread: Mapping[str, Any], first: int, last: int) -> list[LocatedRequest]:
    """The listed requests ``first``..``last`` that an event reported, located."""
    jobs, attempts = thread["jobs"], thread["attempts"]
    points = request_points(jobs=jobs, attempts=attempts).listed(first, last)
    return [
        locate_request(point=point, jobs=jobs, attempts=attempts)
        for point in points[:MAX_DNA_REQUESTS]
    ]


def _window_bands(
    located: list[LocatedRequest],
    prompts: list[dict[str, Any]],
    records: Sequence[Mapping[str, Any]],
) -> DnaBands:
    """The window's bands from its read; its rows become dicts here, not on the loop."""
    events = [dict(row) for row in records]
    return window_bands(
        located,
        prompts=prompts,
        events=events,
        events_capped=len(events) >= MAX_REQUEST_EVENTS,
    )


#: A composition's reads: the request's usage id, the carried rows as read, the
#: carried turns' prompts, the superseded attempts' entry count, the CLI's own
#: account and the measured prefix's record.
_Reads = tuple[str | None, Sequence[Mapping[str, Any]], list[dict[str, Any]], int, Any, Any]


def _composition(located: LocatedRequest, reads: _Reads) -> RequestComposition:
    """The request's composition; the rows become dicts here, not on the loop."""
    usage_id, records, prompts, superseded, snapshot, prefix = reads
    events = [dict(row) for row in records]
    return assemble_request(
        located=located,
        usage_id=usage_id,
        prompts=prompts,
        events=events,
        superseded=superseded,
        snapshot=snapshot if isinstance(snapshot, dict) else None,
        events_capped=len(events) >= MAX_REQUEST_EVENTS,
        prefix_record=prefix if isinstance(prefix, dict) else None,
    )


async def _request_reads(conn: Any, located: LocatedRequest, event_id: int) -> _Reads:
    """The reads one request's composition needs, from one snapshot."""
    point = located.point
    usage_id = await conn.fetchval(_REQUEST_EVENT_SQL, event_id, point.attempt_id)
    events = await conn.fetch(
        _REQUEST_EVENTS_SQL,
        list(located.carried_attempts),
        point.attempt_id,
        point.seq,
        MAX_REQUEST_EVENTS,
    )
    prompts = [dict(row) for row in await conn.fetch(_REQUEST_PROMPTS_SQL, located.carried_jobs)]
    superseded = 0
    if located.superseded_attempts:
        superseded = await conn.fetchval(_SUPERSEDED_SQL, located.superseded_attempts)
    snapshot = None
    if located.snapshot_event_id is not None:
        snapshot = load_json(
            await conn.fetchval(_SNAPSHOT_SQL, located.snapshot_event_id, point.attempt_id)
        )
    prefix = None
    prefix_event = (located.prefix or {}).get("event_id")
    if isinstance(prefix_event, int):
        prefix = load_json(await conn.fetchval(_PREFIX_SQL, prefix_event, point.attempt_id))
    return usage_id, events, prompts, superseded, snapshot, prefix
