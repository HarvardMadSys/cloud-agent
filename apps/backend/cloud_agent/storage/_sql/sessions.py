"""Session paging, and the cursors that address it."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from cloud_agent.domain.cursors import cursor_scope
from cloud_agent.storage._sql.jobs import (
    MCP_BINDING_COLUMNS,
    MCP_BINDING_JOIN,
    QUALIFIED_JOB_COLUMNS,
)


def session_query(*, archived: bool, filter_repo: bool = False) -> str:
    """Filter project rows before looking up each conversation's latest turn.

    ``$2`` must bind the same ``archived``. Archived conversations sort by
    their own column, so ``idx_agent_threads_archive_history`` reads one page
    of them in order; the others sort by their latest turn.
    """
    sort_at = "t.archived_at" if archived else "j.created_at"
    repo_filter = (
        "AND ($5::text IS NULL OR t.repo = $5) "
        "AND (NOT $9::boolean OR (t.repo IS NULL AND t.project_id IS NULL)) "
        "AND ($10::text IS NULL OR t.project_id = $10)"
        if filter_repo
        else ""
    )
    return f"""
WITH latest AS (
    SELECT {QUALIFIED_JOB_COLUMNS}, {MCP_BINDING_COLUMNS}, t.id AS session_id, t.title AS session_title, t.title_source,
           t.archived_at, t.pinned_at, {sort_at} AS sort_at,
           CASE
               WHEN j.state = 'queued' THEN 'queued'
               WHEN j.state = 'running' THEN 'running'
               WHEN j.state = 'succeeded' AND NULLIF(j.published_pr_url, '') IS NOT NULL THEN 'done'
               WHEN j.state = 'succeeded' THEN 'needs_review'
               ELSE j.state
           END AS display_state
    FROM agent_threads t
    CROSS JOIN LATERAL (
        SELECT * FROM agent_jobs latest_job
        WHERE latest_job.thread_id = t.id AND latest_job.user_id = $1
        ORDER BY latest_job.turn_no DESC, latest_job.id DESC
        LIMIT 1
    ) j
    {MCP_BINDING_JOIN}
    WHERE t.user_id = $1 AND t.deleted_at IS NULL AND t.side_chat_of IS NULL
      AND (($2 AND t.archived_at IS NOT NULL) OR (NOT $2 AND t.archived_at IS NULL))
      AND ($3::text IS NULL OR STRPOS(LOWER(t.title), LOWER($3)) > 0)
      {repo_filter}
), matched AS (
    SELECT * FROM latest
    WHERE $4::text IS NULL
       OR CASE WHEN $4 IN ('done', 'needs_review', 'cancelled')
               THEN display_state ELSE conversation_state END = $4
)
"""


def session_cursor_scope(
    user_id: str,
    archived: bool,
    search: str | None,
    repo: str | None,
    state: str | None,
    *,
    temporary: bool = False,
    project_id: str | None = None,
) -> str:
    """Bind pagination to the same owner's filter selection."""
    parts: list[Any] = [user_id, archived, search, repo, state, temporary]
    if project_id is not None:
        parts.append(project_id)
    return cursor_scope(parts)


class SessionCursor(BaseModel):
    """Continue a session list after one conversation, not an offset into a moving list."""

    model_config = ConfigDict(extra="forbid", strict=True)

    scope: str
    at: AwareDatetime
    id: str = Field(min_length=1, max_length=128)


class ConversationListCursor(BaseModel):
    """Continue the conversation list after one conversation, pinned ones first."""

    model_config = ConfigDict(extra="forbid", strict=True)

    v: Literal[1] = 1
    scope: str
    pin: AwareDatetime | None
    activity: AwareDatetime
    thread: str = Field(min_length=1, max_length=128)
