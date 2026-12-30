"""The owner's view of a job: create, read, list, cancel, archive, pin, rename."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, Query

from cloud_agent.api._job_views import (
    _goal_view,
    _job_response,
)
from cloud_agent.api._owner_auth import _owned_job, require_agent_owner
from cloud_agent.api._project_filter import (
    ProjectIdFilter,
    TemporaryFilter,
    require_single_project_filter,
)
from cloud_agent.api._task_ids import (  # noqa: TC001 — FastAPI resolves it.
    ThreadOfTask,
    TurnId,
)
from cloud_agent.api.deps import (
    get_github_app,
    get_owner_directory,
    get_storage,
    require_store,
)
from cloud_agent.application.turns.advance import advance
from cloud_agent.application.turns.goal_start import start_goal
from cloud_agent.application.turns.turn_stop import interrupt_stopped_turn
from cloud_agent.application.workspace.chat_workspace import chat_workspace_id, registered_host
from cloud_agent.application.workspace.terminal_coordination import resume_settled_terminal
from cloud_agent.domain.execution import RUNNING, TERMINAL_STATES
from cloud_agent.domain.goals import GOAL_REPORT_RUNTIMES, GOAL_UNSUPPORTED, GoalConflict
from cloud_agent.domain.source_control import REPO_PATTERN
from cloud_agent.logging_utils import get_logger
from cloud_agent.schemas.goals import (
    GoalClearedResponse,
    GoalRequest,
    GoalResponse,
    GoalRevisionRequest,
)
from cloud_agent.schemas.jobs import (
    AgentJobCancelResponse,
    AgentJobListResponse,
    AgentJobResponse,
)
from cloud_agent.source_control.source_control_runtime import (
    GitHubAppSource,  # noqa: TC001 — FastAPI resolves it.
)
from cloud_agent_shared import log_context

if TYPE_CHECKING:
    from cloud_agent.domain.execution import JobRow
    from cloud_agent.storage.assembly import Storage


from cloud_agent.api._sensitive_routes import never_cached
from cloud_agent.api.errors import no_such_thread_error, typed_error

router = APIRouter(prefix="/v1", dependencies=[Depends(never_cached)])

logger = get_logger("cloud_agent.api.routes")

#: How long a Stop that ended its turn waits for the chat's host to resume the terminals, as
#: long as one of a running turn waits for the interrupt.
CANCEL_RESUME_TIMEOUT_S = 5.0


@router.get("/turns", response_model=AgentJobListResponse)
async def list_agent_jobs(
    limit: int = Query(50, ge=1, le=200),
    archived: bool = Query(False),
    repo: str | None = Query(None, pattern=REPO_PATTERN, max_length=140),
    project_id: ProjectIdFilter = None,
    temporary: TemporaryFilter = False,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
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


@router.get("/turns/{turn_id}", response_model=AgentJobResponse)
async def get_agent_job(
    job_id: TurnId,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> AgentJobResponse:
    """Fetch one of the caller's agent jobs, with what it has spent so far."""
    job_store = require_store(store)
    job = await _owned_job(job_store, job_id, user)
    # The round count is derived, so only this read, which the goal band renders from, pays for
    # it.
    if job.get("goal") is not None:
        job = {**job, "goal": await job_store.goals.get_goal(thread_id=str(job["thread_id"]))}
    return _job_response(job, await job_store.execution_queries.newest_attempt(job_id=job_id))


@router.post("/turns/{turn_id}/cancel", response_model=AgentJobCancelResponse)
async def cancel_agent_job(
    job_id: TurnId,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
    github_app: GitHubAppSource | None = Depends(get_github_app),
    owners: Any = Depends(get_owner_directory),
) -> AgentJobCancelResponse:
    """Request cancellation of one of the caller's agent jobs.

    A running job is flagged, and its host asked to interrupt the turn now. Waiting messages are
    paused by the same commit until the owner continues. Stop answers whether or not the GitHub
    App or the host can be reached.
    """
    job_store = require_store(store)
    owned = await _owned_job(job_store, job_id, user)
    state = await job_store.attempt_commands.request_cancel(job_id=job_id, user_id=user["user_id"])
    if state == RUNNING:
        stopping = await job_store.conversation_queries.get_job(job_id)
        if stopping is not None:
            await interrupt_stopped_turn(job_store, stopping)
    if owned.get("thread_id") is not None:
        await advance(
            job_store,
            thread_id=str(owned["thread_id"]),
            owners=owners,
            github_app=github_app,
        )
    if state in TERMINAL_STATES:
        await _resume_terminals_after_cancel(job_store, owned)
    job = await job_store.conversation_queries.get_job(job_id)
    return AgentJobCancelResponse(
        id=job_id,
        state=state or ("unknown" if job is None else job.get("state", "unknown")),
        cancel_requested=job is not None and bool(job.get("cancel_requested")),
    )


async def _resume_terminals_after_cancel(job_store: Storage, job: JobRow) -> None:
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
                    chat_workspace_id(job),
                    job_id=job_id,
                    sandbox_manager=await registered_host(job_store, job),
                )
        if resumed:
            await job_store.sandbox.mark_terminal_resume_complete(job_id=job_id)
    except Exception:
        logger.warning(
            "agent_terminal_settled_resume_failed",
            extra={"event": "agent_terminal_settled_resume_failed", "job_id": job_id},
            exc_info=True,
        )


async def _require_goal_support(job_store: Storage, thread_id: str, user: dict[str, Any]) -> None:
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
    job_store: Storage,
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
        raise GoalConflict
    return goal


@router.get("/tasks/{task_id}/goal", response_model=GoalResponse)
async def get_agent_goal(
    thread_id: ThreadOfTask,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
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
    store: Storage,
    thread_id: str,
    goal: dict[str, Any],
    owners: Any,
    github_app: GitHubAppSource | None,
) -> dict[str, Any]:
    """Queue the first round of ``goal``, just written, and return the goal as that left it."""
    await start_goal(
        store,
        thread_id=thread_id,
        owners=owners,
        github_app=github_app,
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


@router.put("/tasks/{task_id}/goal", response_model=GoalResponse)
async def set_agent_goal(
    thread_id: ThreadOfTask,
    body: GoalRequest,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
    owners: Any = Depends(get_owner_directory),
    github_app: GitHubAppSource | None = Depends(get_github_app),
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
    goal = await job_store.goals.set_goal(
        thread_id=thread_id,
        user_id=user["user_id"],
        goal=body.goal,
        expected_revision=body.revision,
    )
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
        goal = await _started_goal(job_store, thread_id, goal, owners, github_app)
    return _goal_response(thread_id, goal)


@router.post("/tasks/{task_id}/goal/pause", response_model=GoalResponse)
async def pause_agent_goal(
    thread_id: ThreadOfTask,
    body: GoalRevisionRequest | None = None,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> GoalResponse:
    """Stop the goal continuing itself and cancel its queued rounds, not the running turn."""
    job_store = require_store(store)
    goal = await _goal_to_change(job_store, thread_id, user, body)
    if goal["state"] == "active":
        paused = await job_store.goals.pause_goal(
            thread_id=thread_id, revision=int(goal["revision"]), reason="user"
        )
        if paused is None:
            raise GoalConflict
        goal = paused
    logger.info(
        "agent_goal_paused_by_owner",
        extra={"event": "agent_goal_paused_by_owner", "thread_id": thread_id},
    )
    return _goal_response(thread_id, goal)


@router.post("/tasks/{task_id}/goal/resume", response_model=GoalResponse)
async def resume_agent_goal(
    thread_id: ThreadOfTask,
    body: GoalRevisionRequest | None = None,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
    owners: Any = Depends(get_owner_directory),
    github_app: GitHubAppSource | None = Depends(get_github_app),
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
        raise GoalConflict
    logger.info(
        "agent_goal_resumed",
        extra={"event": "agent_goal_resumed", "thread_id": thread_id},
    )
    started = await _started_goal(job_store, thread_id, resumed, owners, github_app)
    return _goal_response(thread_id, started)


@router.delete("/tasks/{task_id}/goal", response_model=GoalClearedResponse)
async def clear_agent_goal(
    thread_id: ThreadOfTask,
    body: GoalRevisionRequest | None = None,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> GoalClearedResponse:
    """Remove the goal, and every automatic round that was queued for it.

    One that has moved past ``revision`` since is refused with a 409.
    """
    job_store = require_store(store)
    cleared = await job_store.goals.clear_goal(
        thread_id=thread_id,
        user_id=user["user_id"],
        expected_revision=body.revision if body is not None else None,
    )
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
