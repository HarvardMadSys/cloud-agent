"""The owner's view of a job: create, read, list, cancel, archive, pin, rename."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any, Protocol

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query

from cloud_agent.api._job_views import (
    _attempt_resources,
    _attempt_summary_response,
    _goal_view,
    _iso,
    _job_response,
)
from cloud_agent.api._owner_auth import _owned_job, _require_owned_job, require_agent_owner
from cloud_agent.api._parameters import IdempotencyKey  # noqa: TC001 — FastAPI resolves it.
from cloud_agent.api._project_filter import (
    ProjectIdFilter,
    TemporaryFilter,
    require_single_project_filter,
)
from cloud_agent.api._workspace_access import _registered_sandbox_manager, _workspace_id
from cloud_agent.api.deps import (
    get_agent_app_credentials,
    get_owner_directory,
    get_source_control,
    get_storage,
    require_store,
)
from cloud_agent.application.job_admission import create_job_as
from cloud_agent.application.pending_messages import settle_queue_when_possible
from cloud_agent.application.terminal_coordination import resume_settled_terminal
from cloud_agent.application.turn_stop import interrupt_stopped_turn
from cloud_agent.domain.execution import RUNNING, TERMINAL_STATES
from cloud_agent.domain.source_control import REPO_PATTERN
from cloud_agent.goals.controller import start_goal
from cloud_agent.goals.models import GOAL_REPORT_RUNTIMES, GOAL_UNSUPPORTED, GoalConflict
from cloud_agent.logging_utils import get_logger
from cloud_agent.schemas.conversations import (
    AgentThreadArchiveResponse,
    AgentThreadPinResponse,
    AgentThreadRenameRequest,
    AgentThreadRenameResponse,
)
from cloud_agent.schemas.goals import (
    GoalClearedResponse,
    GoalRequest,
    GoalResponse,
    GoalRevisionRequest,
)
from cloud_agent.schemas.jobs import (
    AgentJobCancelResponse,
    AgentJobCreate,
    AgentJobListResponse,
    AgentJobResponse,
)
from cloud_agent.schemas.resources import (
    MAX_TRAJECTORY_TIMING_ATTEMPTS,
    AgentAttemptTelemetry,
    AgentTrajectoryAttemptTiming,
    AgentTrajectoryJobTiming,
    AgentTrajectoryTimingRequest,
    AgentTrajectoryTimingResponse,
)
from cloud_agent.source_control.source_control_runtime import (
    SourceControlRuntime,  # noqa: TC001 — FastAPI resolves it.
)
from cloud_agent_shared import log_context

if TYPE_CHECKING:
    from cloud_agent.domain.execution import JobRow
    from cloud_agent.ports import (
        AttachmentRepository,
        AttemptCommands,
        ConversationCommands,
        ConversationQueries,
        ExecutionQueries,
        GoalRepository,
        HostPoolRepository,
        McpConnectionRepository,
        ModelConnectionRepository,
        PendingMessageRepository,
        ProjectRepository,
        SandboxRepository,
        SkillRepository,
        SourceControlRepository as SourceControlPort,
    )
    from cloud_agent.source_control.source_control_runtime import GitHubAppSource


from cloud_agent.api._environment_route_policy import EnvironmentSensitiveRoute
from cloud_agent.api.errors import no_such_thread_error, typed_error

router = APIRouter(prefix="/v1/agent")

logger = get_logger("cloud_agent.api.routes")

#: How long a Stop that ended its turn waits for the chat's host to resume the terminals, as
#: long as one of a running turn waits for the interrupt.
CANCEL_RESUME_TIMEOUT_S = 5.0


class _JobsStorage(Protocol):
    attachments: AttachmentRepository
    attempt_commands: AttemptCommands
    conversation_commands: ConversationCommands
    conversation_queries: ConversationQueries
    execution_queries: ExecutionQueries
    goals: GoalRepository
    host_pool: HostPoolRepository
    mcp: McpConnectionRepository
    model_connections: ModelConnectionRepository
    pending_messages: PendingMessageRepository
    projects: ProjectRepository
    sandbox: SandboxRepository
    skills: SkillRepository

    source_control: SourceControlPort


async def create_agent_job(
    body: AgentJobCreate,
    idempotency_key: IdempotencyKey | None = Header(None, alias="Idempotency-Key"),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _JobsStorage | None = Depends(get_storage),
    app_credentials: Any | None = Depends(get_agent_app_credentials),
) -> AgentJobResponse:
    """Queue a new agent job for the authenticated user.

    A resend with the same ``Idempotency-Key`` returns the job the first send created; the same
    key under different content is a 409 ``idempotency_conflict``.
    """
    job_store = require_store(store)
    job = await create_job_as(
        body,
        user,
        job_store=job_store,
        app_credentials=app_credentials,
        client_request_id=idempotency_key,
    )
    log_context.add(job_id=job["id"], thread_id=job.get("thread_id"))
    return _job_response(job)


@router.get("/jobs", response_model=AgentJobListResponse)
async def list_agent_jobs(
    limit: int = Query(50, ge=1, le=200),
    archived: bool = Query(False),
    repo: str | None = Query(None, pattern=REPO_PATTERN, max_length=140),
    project_id: ProjectIdFilter = None,
    temporary: TemporaryFilter = False,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _JobsStorage | None = Depends(get_storage),
) -> AgentJobListResponse:
    """List jobs from the authenticated user's active or archived threads."""
    require_single_project_filter(repo, temporary, project_id)
    job_store = require_store(store)
    jobs = await job_store.conversation_queries.list_jobs(
        user_id=user["user_id"],
        limit=limit,
        archived=archived,
        repo=repo,
        **({"project_id": project_id} if project_id is not None else {}),
        temporary=temporary,
    )
    return AgentJobListResponse(jobs=[_job_response(job) for job in jobs])


@router.post("/jobs/trajectory-telemetry", response_model=AgentTrajectoryTimingResponse)
async def get_agent_trajectory_telemetry(
    body: AgentTrajectoryTimingRequest,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _JobsStorage | None = Depends(get_storage),
) -> AgentTrajectoryTimingResponse:
    """Read compact timing for a bounded set of the caller's turns."""
    job_store = require_store(store)
    result = await job_store.execution_queries.trajectory_timings(
        job_ids=body.job_ids,
        user_id=user["user_id"],
        max_attempts=MAX_TRAJECTORY_TIMING_ATTEMPTS,
    )
    if result["owned_count"] != len(body.job_ids):
        raise HTTPException(status_code=404, detail="Job not found")
    if result["attempt_count"] > MAX_TRAJECTORY_TIMING_ATTEMPTS:
        raise HTTPException(status_code=413, detail="Too many attempts in trajectory batch")
    attempts_by_job: dict[str, list[AgentTrajectoryAttemptTiming]] = {
        job_id: [] for job_id in body.job_ids
    }
    for timing in result["attempts"]:
        attempts_by_job[timing["job_id"]].append(
            AgentTrajectoryAttemptTiming(
                **_attempt_summary_response(timing).model_dump(),
                tool_time_ms=timing.get("tool_time_ms"),
                tool_calls_truncated=bool(timing.get("tool_calls_truncated")),
                tool_timing_exact=bool(timing.get("tool_timing_exact")),
            )
        )
    return AgentTrajectoryTimingResponse(
        jobs=[
            AgentTrajectoryJobTiming(job_id=job_id, attempts=attempts_by_job[job_id])
            for job_id in body.job_ids
        ]
    )


@router.get("/jobs/{job_id}", response_model=AgentJobResponse)
async def get_agent_job(
    job_id: str,
    include_resources: bool = Query(True),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _JobsStorage | None = Depends(get_storage),
) -> AgentJobResponse:
    """Fetch one of the caller's agent jobs, with what it has spent so far."""
    job_store = require_store(store)
    job = await _owned_job(job_store.conversation_queries, job_id, user)
    # The round count is derived, so only this read, which the goal band renders from, pays for
    # it.
    if job.get("goal") is not None:
        job = {**job, "goal": await job_store.goals.get_goal(thread_id=str(job["thread_id"]))}
    attempt_telemetry = await job_store.execution_queries.job_attempts_telemetry(job_id=job_id)
    telemetry = attempt_telemetry[-1] if attempt_telemetry else None
    if telemetry and include_resources:
        telemetry = await job_store.execution_queries.job_turn_telemetry(
            job_id=job_id, attempt_id=attempt_telemetry[-1]["attempt_id"]
        )
    return _job_response(
        job,
        telemetry,
        attempt_telemetry,
    )


@router.get("/jobs/{job_id}/attempts/{attempt_id}/telemetry", response_model=AgentAttemptTelemetry)
async def get_agent_attempt_telemetry(
    job_id: str,
    attempt_id: int = Path(..., ge=1),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _JobsStorage | None = Depends(get_storage),
) -> AgentAttemptTelemetry:
    """Read measurements for one attempt belonging to the caller's job."""
    job_store = require_store(store)
    await _require_owned_job(job_store.conversation_queries, job_id, user)
    telemetry = await job_store.execution_queries.job_turn_telemetry(
        job_id=job_id, attempt_id=attempt_id
    )
    if telemetry is None:
        raise HTTPException(status_code=404, detail="Attempt not found")
    return AgentAttemptTelemetry(
        **_attempt_summary_response(telemetry).model_dump(),
        resources=_attempt_resources(telemetry),
    )


@router.post("/jobs/{job_id}/cancel", response_model=AgentJobCancelResponse)
async def cancel_agent_job(
    job_id: str,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _JobsStorage | None = Depends(get_storage),
    source_control: SourceControlRuntime | None = Depends(get_source_control),
    owners: Any = Depends(get_owner_directory),
) -> AgentJobCancelResponse:
    """Request cancellation of one of the caller's agent jobs.

    A running job is flagged, and its host asked to interrupt the turn now. Waiting messages are
    paused by the same commit until the owner continues. Stop answers whether or not the GitHub
    App or the host can be reached.
    """
    job_store = require_store(store)
    owned = await _owned_job(job_store.conversation_queries, job_id, user)
    state = await job_store.attempt_commands.request_cancel(job_id=job_id, user_id=user["user_id"])
    if state == RUNNING:
        stopping = await job_store.conversation_queries.get_job(job_id)
        if stopping is not None:
            await interrupt_stopped_turn(job_store.host_pool, stopping)
    await _settle_after_cancel(
        job_store,
        owned,
        owners=owners,
        github_app=None if source_control is None else source_control.github,
    )
    if state in TERMINAL_STATES:
        await _resume_terminals_after_cancel(job_store, owned)
    job = await job_store.conversation_queries.get_job(job_id)
    return AgentJobCancelResponse(
        id=job_id,
        state=state or ("unknown" if job is None else job.get("state", "unknown")),
        cancel_requested=job is not None and bool(job.get("cancel_requested")),
    )


async def _settle_after_cancel(
    job_store: _JobsStorage,
    job: JobRow,
    *,
    owners: Any,
    github_app: GitHubAppSource | None,
) -> None:
    """Act on a cancel that may already have ended a turn; the sweep repeats a failure."""
    thread_id = job.get("thread_id")
    if thread_id is None:
        return
    try:
        await settle_queue_when_possible(
            job_store,
            thread_id=str(thread_id),
            owners=owners,
            github_app=github_app,
        )
    except Exception:
        logger.warning(
            "agent_pending_queue_settle_failed",
            extra={
                "event": "agent_pending_queue_settle_failed",
                "job_id": job.get("id"),
                "thread_id": thread_id,
            },
            exc_info=True,
        )


async def _resume_terminals_after_cancel(job_store: _JobsStorage, job: JobRow) -> None:
    """Resume the terminals of a turn the cancel ended; the terminal replay retries a failure.

    The cancel has committed, and Stop must report it: a host that does not answer in time is
    left to the replay too.
    """
    job_id = str(job["id"])
    try:
        resumed = True
        if job.get("thread_sandbox") is not None:
            async with asyncio.timeout(CANCEL_RESUME_TIMEOUT_S):
                resumed = await resume_settled_terminal(
                    _workspace_id(job),
                    job_id=job_id,
                    sandbox_manager=await _registered_sandbox_manager(job_store, job),
                )
        if resumed:
            await job_store.sandbox.mark_terminal_resume_complete(job_id=job_id)
    except Exception:
        logger.warning(
            "agent_terminal_settled_resume_failed",
            extra={"event": "agent_terminal_settled_resume_failed", "job_id": job_id},
            exc_info=True,
        )


async def _set_agent_thread_archived(
    *,
    job_id: str,
    archived: bool,
    user: dict[str, Any],
    store: _JobsStorage | None,
) -> AgentThreadArchiveResponse:
    """Set archive state without exposing whether another user's job exists."""
    job_store = require_store(store)
    result = await job_store.conversation_commands.set_thread_archived(
        job_id=job_id,
        user_id=user["user_id"],
        archived=archived,
    )
    if result is None:
        raise typed_error(404, "not_found", f"No such agent job: {job_id}")
    log_context.add(job_id=job_id, thread_id=result["thread_id"])
    return AgentThreadArchiveResponse(
        thread_id=result["thread_id"],
        archived=archived,
        archived_at=_iso(result["archived_at"]),
    )


@router.post("/jobs/{job_id}/archive", response_model=AgentThreadArchiveResponse)
async def archive_agent_thread(
    job_id: str,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _JobsStorage | None = Depends(get_storage),
) -> AgentThreadArchiveResponse:
    """Archive the entire task thread containing an owned job."""
    return await _set_agent_thread_archived(job_id=job_id, archived=True, user=user, store=store)


@router.delete("/jobs/{job_id}/archive", response_model=AgentThreadArchiveResponse)
async def restore_agent_thread(
    job_id: str,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _JobsStorage | None = Depends(get_storage),
) -> AgentThreadArchiveResponse:
    """Restore the entire task thread containing an owned job."""
    return await _set_agent_thread_archived(job_id=job_id, archived=False, user=user, store=store)


@router.patch("/jobs/{job_id}/title", response_model=AgentThreadRenameResponse)
async def rename_agent_thread(
    job_id: str,
    body: AgentThreadRenameRequest,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _JobsStorage | None = Depends(get_storage),
) -> AgentThreadRenameResponse:
    """Rename the entire conversation containing an owned job."""
    result = await require_store(store).conversation_commands.set_thread_title(
        job_id=job_id, user_id=user["user_id"], title=body.title
    )
    if result is None:
        raise typed_error(404, "not_found", f"No such agent job: {job_id}")
    log_context.add(job_id=job_id, thread_id=result["thread_id"])
    return AgentThreadRenameResponse(**result)


async def _set_agent_thread_pinned(
    *,
    job_id: str,
    pinned: bool,
    user: dict[str, Any],
    store: _JobsStorage | None,
) -> AgentThreadPinResponse:
    """Set pin state without exposing whether another user's job exists."""
    job_store = require_store(store)
    result = await job_store.conversation_commands.set_thread_pinned(
        job_id=job_id,
        user_id=user["user_id"],
        pinned=pinned,
    )
    if result is None:
        raise typed_error(404, "not_found", f"No such agent job: {job_id}")
    log_context.add(job_id=job_id, thread_id=result["thread_id"])
    return AgentThreadPinResponse(
        thread_id=result["thread_id"],
        pinned=pinned,
        pinned_at=_iso(result["pinned_at"]),
    )


def _goal_conflict_error() -> HTTPException:
    """A goal write made against a revision the goal has already moved past."""
    return typed_error(
        409,
        "goal_revision_conflict",
        "This goal changed while you were editing it. Reload and try again.",
    )


async def _require_goal_support(
    job_store: _JobsStorage, thread_id: str, user: dict[str, Any]
) -> None:
    """Refuse a goal that would pause after one round: the agent cannot say how it goes."""
    state = await job_store.goals.get_thread_goal_state(
        user_id=user["user_id"], thread_id=thread_id
    )
    if state is None:
        raise no_such_thread_error(thread_id)
    log_context.add(thread_id=thread_id)
    if state["runtime"] not in GOAL_REPORT_RUNTIMES:
        raise typed_error(400, "goal_unsupported", GOAL_UNSUPPORTED)


def _goal_response(thread_id: str, goal: dict[str, Any]) -> GoalResponse:
    return GoalResponse(thread_id=thread_id, goal=_goal_view(goal), revision=int(goal["revision"]))


async def _goal_to_change(
    job_store: _JobsStorage,
    thread_id: str,
    user: dict[str, Any],
    body: GoalRevisionRequest | None,
) -> dict[str, Any]:
    """The owner's goal, or the refusal of a change to none or to an outdated revision."""
    state = await job_store.goals.get_thread_goal_state(
        user_id=user["user_id"], thread_id=thread_id
    )
    if state is None:
        raise no_such_thread_error(thread_id)
    log_context.add(thread_id=thread_id)
    goal: dict[str, Any] | None = state["goal"]
    if goal is None:
        raise typed_error(
            409, "goal_missing", "This conversation has had its goal cleared. Set a new one first."
        )
    if body is not None and body.revision not in (None, int(state["revision"])):
        raise _goal_conflict_error()
    return goal


@router.get("/threads/{thread_id}/goal", response_model=GoalResponse)
async def get_agent_goal(
    thread_id: str,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _JobsStorage | None = Depends(get_storage),
) -> GoalResponse:
    """The conversation's goal, if any, and the revision the next write is made against."""
    job_store = require_store(store)
    state = await job_store.goals.get_thread_goal_state(
        user_id=user["user_id"], thread_id=thread_id
    )
    if state is None:
        raise no_such_thread_error(thread_id)
    log_context.add(thread_id=thread_id)
    return GoalResponse(
        thread_id=thread_id,
        goal=_goal_view(state["goal"]),
        revision=int(state["revision"]),
    )


async def _started_goal(
    store: _JobsStorage,
    thread_id: str,
    goal: dict[str, Any],
    owners: Any,
    source_control: SourceControlRuntime | None,
) -> dict[str, Any]:
    """Queue the first round of ``goal``, just written, and return the goal as that left it."""
    await start_goal(
        store=store,
        thread_id=thread_id,
        github_app=None if source_control is None else source_control.github,
        owners=owners,
    )
    try:
        # A cleared goal is another request's doing, and this one wrote what it was asked to.
        return await store.goals.get_goal(thread_id=thread_id) or goal
    except Exception:
        logger.warning(
            "agent_goal_reread_failed",
            extra={"event": "agent_goal_reread_failed", "thread_id": thread_id},
            exc_info=True,
        )
        return goal


@router.put("/threads/{thread_id}/goal", response_model=GoalResponse)
async def set_agent_goal(
    thread_id: str,
    body: GoalRequest,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _JobsStorage | None = Depends(get_storage),
    owners: Any = Depends(get_owner_directory),
    source_control: SourceControlRuntime | None = Depends(get_source_control),
) -> GoalResponse:
    """Create, replace or edit the conversation's completion condition.

    A new objective is a new authorization: it mints a new goal and starts the round count over.
    Editing only the bound leaves both alone, unless the goal was complete: that authorizes it
    again, as a new goal. The goal is active afterwards, except that a paused one stays paused
    until it is resumed. A write against an outdated ``revision`` is refused with a 409; omitted,
    it overwrites whatever the goal currently says. A 400 refuses a goal for an agent that cannot
    report its progress.
    """
    job_store = require_store(store)
    await _require_goal_support(job_store, thread_id, user)
    try:
        goal = await job_store.goals.set_goal(
            thread_id=thread_id,
            user_id=user["user_id"],
            goal=body.goal,
            expected_revision=body.revision,
        )
    except GoalConflict as exc:
        raise _goal_conflict_error() from exc
    if goal is None:
        raise no_such_thread_error(thread_id)
    logger.info(
        "agent_goal_set",
        extra={
            "event": "agent_goal_set",
            "thread_id": thread_id,
            "goal_id": goal["goal_id"],
            "goal_revision": goal["revision"],
            "max_rounds": goal["max_rounds"],
        },
    )
    if goal["state"] == "active":
        goal = await _started_goal(job_store, thread_id, goal, owners, source_control)
    return _goal_response(thread_id, goal)


@router.post("/threads/{thread_id}/goal/pause", response_model=GoalResponse)
async def pause_agent_goal(
    thread_id: str,
    body: GoalRevisionRequest | None = None,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _JobsStorage | None = Depends(get_storage),
) -> GoalResponse:
    """Stop the goal continuing itself and cancel its queued rounds, not the running turn."""
    job_store = require_store(store)
    goal = await _goal_to_change(job_store, thread_id, user, body)
    if goal["state"] == "active":
        paused = await job_store.goals.pause_goal(
            thread_id=thread_id, revision=int(goal["revision"]), reason="user"
        )
        if paused is None:
            raise _goal_conflict_error()
        goal = paused
    logger.info(
        "agent_goal_paused_by_owner",
        extra={"event": "agent_goal_paused_by_owner", "thread_id": thread_id},
    )
    return _goal_response(thread_id, goal)


@router.post("/threads/{thread_id}/goal/resume", response_model=GoalResponse)
async def resume_agent_goal(
    thread_id: str,
    body: GoalRevisionRequest | None = None,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _JobsStorage | None = Depends(get_storage),
    owners: Any = Depends(get_owner_directory),
    source_control: SourceControlRuntime | None = Depends(get_source_control),
) -> GoalResponse:
    """Start a paused goal moving again, and record the obligation to schedule.

    A goal paused at a bound its owner set is resumed without that bound: nothing else could
    clear it.
    """
    job_store = require_store(store)
    goal = await _goal_to_change(job_store, thread_id, user, body)
    if goal["state"] != "paused":
        # Active needs nothing; complete needs a new authorization, which is a set, not a
        # resume.
        return _goal_response(thread_id, goal)
    await _require_goal_support(job_store, thread_id, user)
    resumed = await job_store.goals.resume_goal(
        thread_id=thread_id, user_id=user["user_id"], revision=int(goal["revision"])
    )
    if resumed is None:
        raise _goal_conflict_error()
    logger.info(
        "agent_goal_resumed",
        extra={"event": "agent_goal_resumed", "thread_id": thread_id},
    )
    started = await _started_goal(job_store, thread_id, resumed, owners, source_control)
    return _goal_response(thread_id, started)


@router.delete("/threads/{thread_id}/goal", response_model=GoalClearedResponse)
async def clear_agent_goal(
    thread_id: str,
    body: GoalRevisionRequest | None = None,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _JobsStorage | None = Depends(get_storage),
) -> GoalClearedResponse:
    """Remove the goal, and every automatic round that was queued for it.

    One that has moved past ``revision`` since is refused with a 409.
    """
    job_store = require_store(store)
    try:
        cleared = await job_store.goals.clear_goal(
            thread_id=thread_id,
            user_id=user["user_id"],
            expected_revision=body.revision if body is not None else None,
        )
    except GoalConflict as exc:
        raise _goal_conflict_error() from exc
    state = await job_store.goals.get_thread_goal_state(
        user_id=user["user_id"], thread_id=thread_id
    )
    if state is None:
        raise no_such_thread_error(thread_id)
    log_context.add(thread_id=thread_id)
    logger.info(
        "agent_goal_cleared",
        extra={"event": "agent_goal_cleared", "thread_id": thread_id, "cleared": cleared},
    )
    return GoalClearedResponse(
        thread_id=thread_id,
        cleared=cleared,
        revision=int(state["revision"]),
    )


@router.post("/jobs/{job_id}/pin", response_model=AgentThreadPinResponse)
async def pin_agent_thread(
    job_id: str,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _JobsStorage | None = Depends(get_storage),
) -> AgentThreadPinResponse:
    """Pin the entire task thread containing an owned job."""
    return await _set_agent_thread_pinned(job_id=job_id, pinned=True, user=user, store=store)


@router.delete("/jobs/{job_id}/pin", response_model=AgentThreadPinResponse)
async def unpin_agent_thread(
    job_id: str,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _JobsStorage | None = Depends(get_storage),
) -> AgentThreadPinResponse:
    """Unpin the entire task thread containing an owned job."""
    return await _set_agent_thread_pinned(job_id=job_id, pinned=False, user=user, store=store)


router.add_api_route(
    "/jobs",
    create_agent_job,
    methods=["POST"],
    response_model=AgentJobResponse,
    status_code=201,
    responses={429: {"description": "The owner has as many turns waiting to start as allowed."}},
    route_class_override=EnvironmentSensitiveRoute,
)
