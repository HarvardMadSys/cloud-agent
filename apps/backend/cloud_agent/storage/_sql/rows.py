"""Row decoding shared by the store and the admin read models."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, cast

from cloud_agent.logging_utils import get_logger

if TYPE_CHECKING:
    from cloud_agent.domain.execution import JobRow
    from cloud_agent.domain.sandbox_group import ThreadSandboxRow

logger = get_logger(__name__)


def load_json(value: Any) -> Any:
    """Decode a JSONB column that asyncpg may hand back as str or object."""
    if isinstance(value, (str, bytes)):
        try:
            return json.loads(value)
        except (json.JSONDecodeError, ValueError):
            logger.warning("Failed to decode agent job JSON column", exc_info=True)
            return None
    return value


def sandbox_row_to_dict(row: Any) -> ThreadSandboxRow:
    """Decode a ``THREAD_SANDBOX_SOURCE`` row's JSON columns: its peers and its checkpoint."""
    result = dict(row)
    result["group_members"] = load_json(result["group_members"]) or []
    result["restore"] = load_json(result["restore"])
    result["workspace_pull_requests"] = load_json(result.get("workspace_pull_requests")) or []
    return cast("ThreadSandboxRow", result)


def thread_goal(row: Any) -> dict[str, Any] | None:
    """The conversation's live goal, or ``None`` when it has none.

    Its own key, so the conversation's current objective is never confused with
    the snapshot a turn ran against. ``JOB_SELECT`` aliases the thread's
    goal id and revision because the job has its own; a goal-only read selects
    the plain names.
    """
    if row.get("goal_objective") is None:
        return None
    goal_id = row.get("thread_goal_id")
    if goal_id is None:
        goal_id = row.get("goal_id")
    revision = row.get("thread_goal_revision")
    if revision is None:
        revision = row.get("goal_revision")
    return {
        "goal_id": goal_id,
        "objective": row["goal_objective"],
        "state": row["goal_state"],
        "pause_reason": row.get("goal_pause_reason"),
        "pause_detail": row.get("goal_pause_detail"),
        "revision": revision or 0,
        "max_rounds": row.get("goal_max_rounds"),
        # Counted only by a goal read; zero in a list read means "not fetched".
        "rounds_used": row.get("goal_rounds_used") or 0,
        "completion_basis": row.get("goal_completion_basis"),
        "completed_by_job_id": row.get("goal_completed_by_job_id"),
        "created_at": row.get("goal_created_at"),
        "updated_at": row.get("goal_updated_at"),
    }


def job_row_to_dict(row: Any) -> JobRow:
    """Convert an ``agent_jobs`` row to a plain dict."""
    return {
        "id": row["id"],
        "thread_id": row["thread_id"],
        "parent_job_id": row["parent_job_id"],
        "turn_no": row["turn_no"],
        "native_turn_no": row["native_turn_no"],
        "user_id": row["user_id"],
        "repo": row["repo"],
        "project_id": row.get("project_id"),
        "project_name": row.get("project_name"),
        "thread_repositories": load_json(row.get("thread_repositories")) or [],
        "base_sha": row["base_sha"],
        "task_prompt": row["task_prompt"],
        "title": row.get("title") or row.get("session_title"),
        "title_source": row.get("title_source"),
        "environment_binding_id": row.get("environment_binding_id"),
        "runtime": row["runtime"],
        "model": row["model"],
        "model_connection_id": row.get("model_connection_id"),
        "execution_profile": row["execution_profile"],
        "reasoning_effort": row["reasoning_effort"],
        "state": row["state"],
        "conversation_state": row.get("conversation_state"),
        "waiting_for_sign_in": row.get("waiting_for_sign_in") or False,
        "cancel_requested": row["cancel_requested"],
        "terminal_resume_pending": row["terminal_resume_pending"],
        "current_attempt_id": row["current_attempt_id"],
        "published_pr_url": row["published_pr_url"],
        "detail": row["detail"],
        "revision": row.get("revision") or 0,
        "thread_revision": row.get("thread_revision") or 0,
        "metadata": load_json(row["metadata"]),
        "skills": load_json(row.get("skills")),
        "attachments": load_json(row.get("attachments")),
        "plugins": load_json(row.get("plugins")) or [],
        "fork_source_job_id": row["fork_source_job_id"],
        # This turn's immutable goal snapshot, unlike the live ``goal`` below.
        "turn_source": row.get("turn_source") or "human",
        "goal_round": row.get("goal_round"),
        "goal_round_kind": row.get("goal_round_kind"),
        "round_goal_revision": row.get("goal_revision"),
        "goal_id": row.get("goal_id"),
        "goal_report_parse": row.get("goal_report_parse"),
        "goal_report_outcome": row.get("goal_report_outcome"),
        "goal_report_reason": row.get("goal_report_reason"),
        "goal_report_detail": row.get("goal_report_detail"),
        "files_point": row.get("files_point"),
        "files_point_reason": row.get("files_point_reason"),
        "input_seq_at_create": row.get("input_seq_at_create") or 0,
        "thread_user_input_seq": row.get("thread_user_input_seq") or 0,
        "goal": thread_goal(row),
        "mcp_bindings": load_json(row.get("mcp_bindings")) or [],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "pinned_at": row.get("pinned_at"),
        "archived_at": row.get("archived_at"),
        "deleted_at": row.get("deleted_at"),
        "thread_sandbox": load_json(row.get("thread_sandbox")),
    }
