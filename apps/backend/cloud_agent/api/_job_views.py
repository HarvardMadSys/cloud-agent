"""Owner-facing view construction for the agent surface: store rows become API models here."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, cast, get_args

from cloud_agent.domain.execution import QUEUED, RUNNING, SUCCEEDED
from cloud_agent.domain.sandbox_group import GroupState
from cloud_agent.goals.models import GoalView
from cloud_agent.schemas.events import EVENT_TYPE_PATTERN
from cloud_agent.schemas.jobs import (
    BASE_REF_METADATA_KEY,
    AgentJobResponse,
    AgentPullRequestSummary,
    FilesNotSaved,
)
from cloud_agent.schemas.mcp import McpBindingSummary
from cloud_agent.schemas.messages import AgentPendingMessageAttachment, AgentPendingMessageResponse
from cloud_agent.schemas.projects import ThreadRepositoryView
from cloud_agent.schemas.resources import (
    AgentAttemptSummary,
    AttemptResources,
    ProcessObservation,
    ToolCallResources,
)
from cloud_agent_shared.event_payloads import flattened_event_payload
from cloud_agent_shared.git.branches import branch_name_for
from cloud_agent_shared.runtime_catalog import runtime_forks
from cloud_agent_shared.subscriptions import is_subscription_source

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any

    from cloud_agent.schemas.jobs import NativeForkBlocker


_EVENT_PAGE_SIZE = 500


# The SSE writer validates on its own: a stored event type must not be able to
# break out of the ``event:`` field and inject frames into the owner's stream.
_SAFE_EVENT_TYPE = re.compile(EVENT_TYPE_PATTERN)


def _iso(value: Any) -> str | None:
    """Render a timestamp column as ISO-8601 (or None)."""
    return value.isoformat() if value is not None else None


def _attempt_duration_ms(telemetry: dict[str, Any] | None) -> int | None:
    """How long the selected attempt ran, or None while it still is."""
    if not telemetry:
        return None
    started, finished = telemetry.get("started_at"), telemetry.get("finished_at")
    if started is None or finished is None:
        return None
    return max(0, int((finished - started).total_seconds() * 1000))


def _attempt_resources(telemetry: dict[str, Any] | None) -> AttemptResources | None:
    """Shape the resource rollup, or None when no accounting record was reported."""
    if not telemetry or telemetry.get("sampler_version") is None:
        return None
    return AttemptResources(
        cpu_usec=telemetry.get("cpu_usec"),
        mem_peak_bytes=telemetry.get("mem_peak_bytes"),
        mem_avg_bytes=telemetry.get("mem_avg_bytes"),
        io_read_bytes=telemetry.get("io_read_bytes"),
        io_write_bytes=telemetry.get("io_write_bytes"),
        net_rx_bytes=telemetry.get("net_rx_bytes"),
        net_tx_bytes=telemetry.get("net_tx_bytes"),
        sample_count=telemetry.get("sample_count") or 0,
        coverage=float(telemetry.get("coverage") or 0.0),
        sampler_version=telemetry.get("sampler_version"),
        tool_time_ms=telemetry.get("tool_time_ms"),
        tool_calls=[ToolCallResources(**call) for call in telemetry.get("tool_calls") or []],
        tool_calls_truncated=bool(telemetry.get("tool_calls_truncated")),
        process_observer=telemetry.get("process_observer"),
        process_observation_complete=bool(telemetry.get("process_observation_complete")),
        process_events_lost=int(telemetry.get("process_events_lost") or 0),
        processes_truncated=bool(telemetry.get("processes_truncated")),
        processes=[ProcessObservation(**process) for process in telemetry.get("processes") or []],
    )


def _attempt_summary_response(telemetry: dict[str, Any]) -> AgentAttemptSummary:
    """Shape one attempt without losing its identity at the API boundary."""
    return AgentAttemptSummary(
        attempt_id=telemetry["attempt_id"],
        attempt_no=telemetry["attempt_no"],
        continuity_mode=telemetry.get("continuity_mode"),
        context_status=telemetry.get("context_status"),
        started_at=_iso(telemetry.get("started_at")),
        duration_ms=_attempt_duration_ms(telemetry),
    )


def _goal_view(goal: dict[str, Any] | None) -> GoalView | None:
    """Shape a store goal row for the owner-facing API, or ``None`` if there is none."""
    if not goal:
        return None
    return GoalView.model_validate(goal)


def mid_turn_input_supported(job: Mapping[str, Any]) -> bool:
    """Whether a message can be sent into ``job``'s turn while it runs: not while it stops."""
    if job.get("cancel_requested"):
        return False
    sandbox = job.get("thread_sandbox") or {}
    return sandbox.get("mid_turn_input_capable") is True


def _files_saved(job: Mapping[str, Any]) -> bool | None:
    if job.get("files_point"):
        return True
    return False if job.get("files_point_reason") else None


def _files_not_saved(job: Mapping[str, Any]) -> FilesNotSaved | None:
    """The host's reason as an owner reads it; what only an admin can act on is ``failed``."""
    if _files_saved(job) is not False:
        return None
    reason = str(job["files_point_reason"])
    return cast("FilesNotSaved", reason) if reason in get_args(FilesNotSaved) else "failed"


def _native_state(sandbox: dict[str, Any]) -> Any:
    """The chat's native session state; a lost group refuses every follow-up of its chats."""
    if sandbox.get("state") == GroupState.LOST:
        return "lost"
    return sandbox.get("native_state")


def native_fork_blocker(
    job: Mapping[str, Any], sandbox: dict[str, Any]
) -> NativeForkBlocker | None:
    """Why ``job`` is not a Fork anchor now, or None when it is one.

    The first check that fails is the reason shown, so they run in the order an
    owner can act on.
    """
    if not sandbox:
        return "workspace"
    if job.get("state") in (QUEUED, RUNNING) or sandbox.get("active_attempt_id") is not None:
        return "running"
    if sandbox.get("fork_operation_id") is not None or _native_state(sandbox) == "fork_preparing":
        return "forking"
    if job.get("state") != SUCCEEDED:
        return "not_succeeded"
    # A turn on its owner's own subscription is no Fork anchor (session_fork).
    if not runtime_forks(str(job.get("runtime") or "")):
        return "runtime"
    if is_subscription_source(job.get("model_connection_id")):
        return "subscription"
    if sandbox.get("native_fork_capable") is not True:
        return "host"
    native_turn_no = job.get("native_turn_no")
    if (
        _native_state(sandbox) != "ready"
        or not sandbox.get("last_settled_job_id")
        or not isinstance(native_turn_no, int)
        or isinstance(native_turn_no, bool)
        or native_turn_no <= 0
    ):
        return "session"
    return None


def _job_response(
    job: Mapping[str, Any],
    telemetry: dict[str, Any] | None = None,
    attempt_telemetry: list[dict[str, Any]] | None = None,
) -> AgentJobResponse:
    """Shape a store job row for the owner-facing API."""
    # A row stored before ``MAX_JOB_METADATA_DEPTH`` may nest deeper than a response can.
    metadata = dict(flattened_event_payload(job.get("metadata") or {}))
    base_ref = metadata.pop(BASE_REF_METADATA_KEY, None)
    if not isinstance(base_ref, str):
        base_ref = None
    sandbox = job.get("thread_sandbox") or {}
    fork_blocker = native_fork_blocker(job, sandbox)
    return AgentJobResponse(
        id=job["id"],
        thread_id=job["thread_id"],
        parent_job_id=job.get("parent_job_id"),
        turn_no=job["turn_no"],
        repo=job["repo"],
        project_id=job.get("project_id"),
        project_name=job.get("project_name"),
        repositories=[
            ThreadRepositoryView(
                repo=entry["repo"],
                mount_path=entry["mount_path"],
                base_sha=entry.get("base_sha"),
                ordinal=int(entry.get("ordinal", idx)),
            )
            for idx, entry in enumerate(job.get("thread_repositories") or [])
        ],
        task_prompt=job["task_prompt"],
        thread_preview=bool(job.get("thread_preview")),
        title=job.get("title"),
        title_source=job.get("title_source"),
        runtime=job["runtime"],
        model=job["model"],
        model_connection_id=job.get("model_connection_id"),
        execution_profile=job.get("execution_profile", "trusted-v1"),
        reasoning_effort=job.get("reasoning_effort"),
        base_ref=base_ref,
        base_sha=job["base_sha"],
        # A temporary workspace publishes nothing, so it has no branch.
        output_branch=(
            None
            if job["repo"] is None and not job.get("project_id")
            else branch_name_for(sandbox.get("origin_thread_id") or job["thread_id"])
        ),
        state=job["state"],
        conversation_state=job["conversation_state"],
        waiting_for_sign_in=bool(job.get("waiting_for_sign_in")),
        cancel_requested=job["cancel_requested"],
        current_attempt_id=job["current_attempt_id"],
        published_pr_url=job["published_pr_url"],
        revision=job["revision"],
        thread_revision=job.get("thread_revision") or 0,
        detail=job["detail"],
        forked_from_job_id=job.get("fork_source_job_id"),
        turn_source=job.get("turn_source") or "human",
        goal_round=job.get("goal_round"),
        goal_report_parse=job.get("goal_report_parse"),
        goal_report_outcome=job.get("goal_report_outcome"),
        goal_report_detail=job.get("goal_report_reason") or job.get("goal_report_detail"),
        files_saved=_files_saved(job),
        files_not_saved=_files_not_saved(job),
        goal=_goal_view(job.get("goal")),
        metadata=metadata or None,
        mcp_bindings=[McpBindingSummary(**entry) for entry in (job.get("mcp_bindings") or [])],
        skills=job.get("skills") or [],
        attachments=job.get("attachments") or [],
        plugins=job.get("plugins") or [],
        created_at=_iso(job["created_at"]),
        updated_at=_iso(job["updated_at"]),
        pinned_at=_iso(job.get("pinned_at")),
        archived_at=_iso(job.get("archived_at")),
        telemetry_attempt_id=(telemetry or {}).get("attempt_id"),
        continuity_mode=(telemetry or {}).get("continuity_mode"),
        context_status=(telemetry or {}).get("context_status"),
        resident_state=sandbox.get("resident_state"),
        sandbox_id=sandbox.get("sandbox_id"),
        workspace_shared=bool(sandbox),
        native_state=_native_state(sandbox),
        fork_anchor_job_id=sandbox.get("fork_anchor_job_id"),
        native_fork_available=fork_blocker is None,
        native_fork_unavailable=fork_blocker,
        mid_turn_input_supported=mid_turn_input_supported(job),
        workspace_pr_url=sandbox.get("workspace_pr_url"),
        workspace_pull_requests=[
            AgentPullRequestSummary(**pr) for pr in (sandbox.get("workspace_pull_requests") or [])
        ],
        workspace_epoch=sandbox.get("workspace_epoch"),
        started_at=_iso((telemetry or {}).get("started_at")),
        finished_at=_iso((telemetry or {}).get("finished_at")),
        duration_ms=_attempt_duration_ms(telemetry),
        resources=_attempt_resources(telemetry),
        attempt_telemetry=[
            _attempt_summary_response(attempt) for attempt in (attempt_telemetry or [])
        ],
    )


def _pending_response(message: dict[str, Any]) -> AgentPendingMessageResponse:
    """Shape a waiting message for its owner, without its idempotency key."""
    return AgentPendingMessageResponse(
        id=message["id"],
        thread_id=message["thread_id"],
        position=message["position"],
        state=message["state"],
        revision=message["revision"],
        prompt=message["prompt"],
        skill_ids=message.get("skill_ids"),
        attachment_ids=message.get("attachment_ids"),
        attachments=[
            AgentPendingMessageAttachment(**attachment)
            for attachment in message.get("attachments") or []
        ],
        model=message.get("model"),
        model_connection_id=message.get("model_connection_id"),
        reasoning_effort=message.get("reasoning_effort"),
        last_error=message.get("last_error"),
        created_at=_iso(message.get("created_at")),
        updated_at=_iso(message.get("updated_at")),
    )
