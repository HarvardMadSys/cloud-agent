"""Job row projections, and the statements built from them."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import asyncpg

from cloud_agent.domain.execution import EVENT_ATTEMPT_ABORTED, FAILED
from cloud_agent.domain.sandbox_group import GroupState
from cloud_agent.domain.turn_endings import CONTEXT_LOST, not_run_because
from cloud_agent.storage._sql.goals import PAUSE_GOALS_SQL
from cloud_agent.storage._sql.rows import job_row_to_dict
from cloud_agent.storage._sql.sandbox import THREAD_SANDBOX_SOURCE

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Any

    from cloud_agent.domain.execution import JobRow

# What a job shares with every other turn of its conversation lives on the
# thread, so every read of a job joins ``agent_threads t`` and reports the
# thread's values (``THREAD_CONFIG_COLUMNS``) under the job's keys.
JOB_OWN_COLUMNS = (
    "id, thread_id, parent_job_id, turn_no, native_turn_no, user_id, base_sha, task_prompt, "
    "runtime, model, model_connection_id, reasoning_effort, state, "
    "cancel_requested, terminal_resume_pending, current_attempt_id, "
    "published_pr_url, detail, "
    "metadata, skills, attachments, fork_source_job_id, "
    "turn_source, goal_round, goal_round_kind, goal_revision, goal_id, "
    "goal_report_parse, goal_report_outcome, goal_report_reason, goal_report_detail, "
    "files_point, files_point_reason, input_seq_at_create, created_at, updated_at, revision"
)

# The thread's ``goal_id``, ``goal_revision`` and ``revision`` are aliased:
# ``agent_jobs`` has its own, and a row carrying two columns of one name keeps
# only the later.
THREAD_PROJECT_COLUMNS = (
    "t.project_id, "
    "CASE WHEN t.project_id IS NULL THEN NULL "
    "ELSE (SELECT p.name FROM agent_projects p WHERE p.id = t.project_id) END AS project_name, "
    "CASE WHEN t.project_id IS NULL THEN '[]'::jsonb "
    "ELSE COALESCE((SELECT jsonb_agg(jsonb_build_object("
    "'repo', tr.repo, 'mount_path', tr.mount_path, 'base_sha', tr.base_sha, 'ordinal', tr.ordinal"
    ") ORDER BY tr.ordinal) FROM agent_thread_repositories tr WHERE tr.thread_id = t.id), "
    "'[]'::jsonb) END AS thread_repositories"
)

THREAD_CONFIG_COLUMNS = (
    f"t.repo, {THREAD_PROJECT_COLUMNS}, t.execution_profile, t.plugins, t.environment_binding_id, "
    "t.goal_id AS thread_goal_id, t.goal_objective, t.goal_state, t.goal_pause_reason, "
    "t.goal_pause_detail, t.goal_revision AS thread_goal_revision, "
    "t.goal_max_rounds, t.goal_completion_basis, t.goal_completed_by_job_id, "
    "t.goal_created_at, t.goal_updated_at, "
    "t.user_input_seq AS thread_user_input_seq, "
    "t.revision AS thread_revision"
)

# Probe the unfinished-turn index before the latest-turn index: a cancelled
# queued follow-up must not hide work that is still running earlier in the chat.
#
# By the conversation alone: given the redundant owner too, Postgres combines
# each probe with the owner's index and reads the ids of all their turns.
CONVERSATION_STATE_SQL = """
COALESCE(
    (SELECT active.state FROM agent_jobs active
     WHERE active.thread_id = j.thread_id
       AND active.state IN ('queued', 'running')
     ORDER BY CASE WHEN active.state = 'running' THEN 0 ELSE 1 END, active.turn_no DESC
     LIMIT 1),
    (SELECT CASE WHEN latest.state = 'failed' THEN 'failed' ELSE 'idle' END
     FROM agent_jobs latest
     WHERE latest.thread_id = j.thread_id
     ORDER BY latest.turn_no DESC LIMIT 1)
)"""

#: Whether turn ``j`` runs and waits for its owner to sign in to its agent.
WAITING_FOR_SIGN_IN_SQL = """
(j.state = 'running' AND EXISTS (
    SELECT 1 FROM agent_attempts waiting
    WHERE waiting.id = j.current_attempt_id AND waiting.waiting_for_sign_in))"""


def release_reason_sql(attempt: str) -> str:
    """SQL: why ``attempt``, which must be ``aborted``, went back to the queue.

    A control plane from before ``0193_release_reason`` left the reason only in the attempt's
    ``attempt_aborted`` event. That is the attempt's last event, so reading them from the end
    finds it in one row. Step 6 of the trajectory's plan copies the reasons still missing, and
    this fallback goes with it ("The count of returned turns" in
    ``docs/agents/specs/2026-12-29-what-is-recorded.md``).

    Args:
        attempt: A trusted SQL alias of an ``agent_attempts`` row.
    """
    return f"""COALESCE({attempt}.release_reason, (
        SELECT released.payload->>'reason' FROM agent_job_events released
        WHERE released.attempt_id = {attempt}.id
          AND released.event_type = '{EVENT_ATTEMPT_ABORTED}'
        ORDER BY released.seq DESC LIMIT 1))"""


QUALIFIED_JOB_COLUMNS = (
    ", ".join(f"j.{column.strip()}" for column in JOB_OWN_COLUMNS.split(","))
    + ", "
    + THREAD_CONFIG_COLUMNS
    + f", {CONVERSATION_STATE_SQL} AS conversation_state"
    + f", {WAITING_FOR_SIGN_IN_SQL} AS waiting_for_sign_in"
)

MCP_BINDING_COLUMNS = "COALESCE(b.mcp_bindings, '[]'::jsonb) AS mcp_bindings"

MCP_BINDING_JOIN = (
    "LEFT JOIN LATERAL ("
    "SELECT jsonb_agg(jsonb_build_object("
    "'connection_id', tb.connection_id, 'alias', tb.alias, 'label', c.label"
    ") ORDER BY tb.alias) AS mcp_bindings "
    "FROM agent_mcp_thread_bindings tb "
    "JOIN agent_mcp_connections c ON c.id = tb.connection_id "
    "WHERE tb.thread_id = t.id"
    ") b ON TRUE"
)

JOB_SELECT = (
    f"SELECT {QUALIFIED_JOB_COLUMNS}, {MCP_BINDING_COLUMNS} "
    f"FROM agent_jobs j JOIN agent_threads t ON t.id = j.thread_id {MCP_BINDING_JOIN}"
)


# Owner polling reads need identities, not up to 128 KiB of instructions per turn.
SKILL_SUMMARY_SQL = """CASE WHEN j.skills IS NULL THEN NULL ELSE COALESCE(
    (SELECT jsonb_agg(item - 'instructions' ORDER BY ordinal)
     FROM jsonb_array_elements(j.skills) WITH ORDINALITY AS entries(item, ordinal)),
    '[]'::jsonb) END AS skills"""
QUALIFIED_JOB_SUMMARY_COLUMNS = QUALIFIED_JOB_COLUMNS.replace("j.skills", SKILL_SUMMARY_SQL)
JOB_SUMMARY_SELECT = JOB_SELECT.replace(QUALIFIED_JOB_COLUMNS, QUALIFIED_JOB_SUMMARY_COLUMNS)


async def read_job(conn: Any, job_id: str) -> JobRow | None:
    """Read one job on a caller-owned connection."""
    row = await conn.fetchrow(
        f"""
        SELECT {QUALIFIED_JOB_SUMMARY_COLUMNS}, t.title, t.title_source, t.pinned_at,
               t.archived_at, t.deleted_at, to_jsonb(s) AS thread_sandbox
        FROM agent_jobs j
        LEFT JOIN agent_threads t ON t.id = j.thread_id
        LEFT JOIN {THREAD_SANDBOX_SOURCE} ON s.thread_id = j.thread_id
        WHERE j.id = $1
        """,
        job_id,
    )
    return job_row_to_dict(row) if row else None


#: Of a session row ``t``: a Fork is in flight, the one thing that refuses a permanent deletion.
#: It is a short shared-workspace transition another chat may depend on.
SESSION_FORKING_SQL = """(
    EXISTS (
        SELECT 1 FROM agent_session_forks f
        WHERE (f.source_thread_id = t.session_id OR f.target_thread_id = t.session_id)
          AND f.state IN ('preparing', 'materialized')
    ) OR EXISTS (
        SELECT 1 FROM agent_thread_sandbox_memberships m
        WHERE m.thread_id = t.session_id AND m.fork_operation_id IS NOT NULL
    )
)"""


def first_unfinished_turn(job: str) -> str:
    """SQL: whether turn ``job`` is the oldest unfinished turn of its conversation.

    A conversation runs its turns one at a time and in order, so no later turn
    is handed out while an earlier one is queued or running.
    """
    return f"""NOT EXISTS (
        SELECT 1 FROM agent_jobs earlier
        WHERE earlier.thread_id = {job}.thread_id
          AND earlier.turn_no < {job}.turn_no
          AND earlier.state IN ('queued', 'running')
    )"""


def runnable_queued_turn(job: str, *, including_backoff: bool = False) -> str:
    """SQL: whether queued turn ``job`` may be handed to a Host, whichever asks, in parentheses.

    An automatic goal round must still be for the goal its conversation is
    working toward: one queued for an objective the owner has since replaced,
    paused or cleared must never run. ``sweep_goal_scheduling`` cancels what
    this skips. Each caller adds what it needs of the Host and of the turn's
    group. ``including_backoff`` also admits a turn in claim backoff, which no
    claim hands out yet but which is still waiting for a Host.
    """
    backoff = (
        ""
        if including_backoff
        else f" AND ({job}.claim_retry_at IS NULL OR {job}.claim_retry_at <= clock_timestamp())"
    )
    return f"""({job}.state = 'queued' AND {job}.cancel_requested = FALSE{backoff}
      AND {first_unfinished_turn(job)}
      AND (
            {job}.turn_source <> 'goal'
            OR EXISTS (
                SELECT 1 FROM agent_threads goal_thread
                WHERE goal_thread.id = {job}.thread_id
                  AND goal_thread.deleted_at IS NULL
                  AND goal_thread.goal_state = 'active'
                  AND goal_thread.goal_id = {job}.goal_id
                  AND goal_thread.goal_revision = {job}.goal_revision
            )
      )
    )"""


async def try_lock_queued_turns(conn: Any, thread_ids: Sequence[str]) -> bool:
    """Lock these chats' queued turns, or return ``False`` at once when a claim holds one.

    A claim holds the queued turn it hands out while it waits for the turn's
    group. A writer that fails the queued turns of a group a claim may take
    calls this once it holds the group, before it writes. The savepoint leaves
    a refused transaction usable.
    """
    try:
        async with conn.transaction():
            await conn.execute(
                "SELECT id FROM agent_jobs WHERE thread_id = ANY($1::text[]) "
                "AND state = 'queued' ORDER BY id FOR NO KEY UPDATE NOWAIT",
                thread_ids,
            )
    except asyncpg.LockNotAvailableError:
        return False
    return True


@dataclass(frozen=True, slots=True)
class ChangedTurn:
    """A turn whose state a statement wrote."""

    job_id: str
    thread_id: str
    state: str


async def fail_unrunnable_follow_ups(
    conn: Any,
    *,
    thread_id: str,
    cause: str = CONTEXT_LOST,
) -> list[ChangedTurn]:
    """Fail a chat's queued turns once its context is LOST: no claim ever takes them.

    ``cause`` completes a sentence: what lost the context. The chat's active goal
    pauses with it, because a round that failed in the queue asks for no other
    and the goal would stay active with nothing to run. Every LOST transition
    calls this in the transaction that fences the sandbox row, holding the
    conversation's lock.
    """
    failed = await conn.fetch(
        """
            UPDATE agent_jobs
            SET state = 'failed', detail = $2, updated_at = NOW()
            WHERE thread_id = $1 AND state = 'queued'
            RETURNING id
            """,
        thread_id,
        not_run_because(cause),
    )
    if failed:
        await pause_goal_without_context(conn, thread_id=thread_id, cause=cause)
    return [ChangedTurn(row["id"], thread_id, FAILED) for row in failed]


async def pause_goal_without_context(conn: Any, *, thread_id: str, cause: str) -> None:
    """Pause a chat's active goal once a turn failed because the context is LOST."""
    await conn.execute(
        PAUSE_GOALS_SQL, [thread_id], "context_lost", f"no round can run because {cause}"
    )


#: Take the conversation's row before any of its jobs'. The order is **attempt
#: -> conversation -> job** (:mod:`cloud_agent.storage` has the rest): the goal
#: writers take the conversation before its jobs, and an event append takes the
#: attempt before the conversation. Any other order deadlocks with one of them.
_LOCK_CONVERSATION_BY_JOB = """
SELECT t.id FROM agent_threads t
JOIN agent_jobs j ON j.thread_id = t.id
WHERE j.id = $1
FOR NO KEY UPDATE OF t
"""


async def lock_conversation_by_job(conn: Any, *, job_id: str) -> str | None:
    """Lock the conversation this job belongs to, or ``None`` if it has none.

    Called first in a transaction that may end a turn.
    """
    return await conn.fetchval(_LOCK_CONVERSATION_BY_JOB, job_id)


#: The conversations with a queued turn that cannot keep its native session:
#: the chat's context or its group is lost. ``$1`` narrows it to the children
#: of one turn.
_DISCONTINUOUS_THREADS_SQL = f"""
    SELECT DISTINCT child.thread_id
    FROM agent_jobs child
    JOIN agent_jobs parent ON parent.id = child.parent_job_id
    JOIN agent_thread_sandbox_memberships m ON m.thread_id = child.thread_id
    JOIN agent_sandboxes g ON g.id = m.sandbox_id
    WHERE child.state = 'queued'
      AND ($1::text IS NULL OR parent.id = $1)
      AND (
            m.context_status = 'lost' OR m.native_state = 'lost'
            OR g.state = {GroupState.LOST.sql}
      )
"""


async def fail_discontinuous_follow_ups(
    conn: Any,
    *,
    parent_job_id: str | None = None,
) -> list[ChangedTurn]:
    """Fail queued descendants that cannot preserve native continuity.

    A chat whose own context or whose group is lost is never claimed again.
    Terminal writers scope this to the parent they just changed; the periodic
    sweep handles the rest, such as a Fork sibling's queued turns.

    Failing a turn writes its conversation's activity time, so the
    conversations are taken first, in id order and ``SKIP LOCKED``: a terminal
    writer holds its own already, and one somebody else holds is left to the
    sweep's next pass.
    """
    candidates = await conn.fetch(_DISCONTINUOUS_THREADS_SQL, parent_job_id)
    if not candidates:
        return []
    held = await conn.fetch(
        "SELECT id FROM agent_threads WHERE id = ANY($1::text[]) "
        "ORDER BY id FOR NO KEY UPDATE SKIP LOCKED",
        [row["thread_id"] for row in candidates],
    )
    if not held:
        return []
    invalid = await conn.fetch(
        f"""
            WITH invalid_threads AS ({_DISCONTINUOUS_THREADS_SQL})
            UPDATE agent_jobs pending
            SET state = 'failed',
                detail = 'not run because the chat''s sandbox was lost',
                updated_at = NOW()
            FROM invalid_threads invalid
            WHERE pending.thread_id = invalid.thread_id
              AND pending.thread_id = ANY($2::text[])
              AND pending.state = 'queued'
            RETURNING pending.id, pending.thread_id
            """,
        parent_job_id,
        [row["id"] for row in held],
    )
    failed_threads = sorted({str(row["thread_id"]) for row in invalid})
    if failed_threads:
        await conn.execute(
            PAUSE_GOALS_SQL,
            failed_threads,
            "context_lost",
            "the conversation's session is gone; it cannot be resumed from a transcript",
        )
    return [ChangedTurn(row["id"], row["thread_id"], FAILED) for row in invalid]
