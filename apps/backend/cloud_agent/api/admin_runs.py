"""Admin-only observation reads, separate from owner content and controls."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import Depends, HTTPException, Path, Query
from pydantic import AwareDatetime, ValidationError

from cloud_agent.api._admin_router import admin_router
from cloud_agent.api._trajectory_views import trajectory_fields
from cloud_agent.api.deps import (
    get_owner_directory,
    get_storage,
    require_store,
    verify_admin_access,
)
from cloud_agent.application.turn_wait import turn_wait
from cloud_agent.domain.attempt_totals import session_statistics, sum_tokens
from cloud_agent.domain.cursors import cursor_scope, decode_cursor
from cloud_agent.logging_utils import get_logger
from cloud_agent.schemas.admin_observability import (
    AdminAttempt,
    AdminRun,
    AdminRunCounts,
    AdminRunDetail,
    AdminRunFailure,
    AdminRunList,
    AdminTurnWait,
    RunCursor,
    RunFilters,
    check_run_steps,
    resolve_run_window,
)
from cloud_agent.schemas.resources import TurnResourceSummary
from cloud_agent.schemas.trajectory import MAX_SPANS, AdminAttemptTrajectory
from cloud_agent.schemas.usage import JobUsageResponse
from cloud_agent.usage.turn_report import usage_source
from cloud_agent_shared.trajectory.facts import (
    Kind,  # noqa: TC001 â FastAPI resolves it.
)
from cloud_agent_shared.trajectory.records import ATTEMPT
from cloud_agent_shared.turn_resources import summarize_turn_resources

if TYPE_CHECKING:
    from cloud_agent.domain.trajectory import AttemptTrajectory
    from cloud_agent.ports.admin_queries import AdminRunQueries
    from cloud_agent.storage.assembly import Storage

logger = get_logger(__name__)


router = admin_router("/admin/agent/runs")


def get_admin_run_queries(
    store: Storage | None = Depends(get_storage),
) -> AdminRunQueries:
    """Expose only purpose-built projections to the default admin routes."""
    return require_store(store).admin_runs


async def _run(queries: AdminRunQueries, job_id: str) -> dict[str, Any]:
    row = await queries.get_run(job_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Run not found.")
    return row


@router.get("", response_model=AdminRunList)
async def list_admin_runs(
    since: AwareDatetime | None = None,
    until: AwareDatetime | None = None,
    user_id: str | None = Query(None, max_length=256),
    repo: str | None = Query(None, max_length=256),
    state: str | None = Query(None, max_length=64),
    runtime: str | None = Query(None, max_length=128),
    model: str | None = Query(None, max_length=256),
    host: str | None = Query(None, max_length=256),
    cursor: str | None = Query(None, max_length=2048),
    limit: int = Query(50, ge=1, le=200),
    _admin: str = Depends(verify_admin_access),
    queries: AdminRunQueries = Depends(get_admin_run_queries),
) -> AdminRunList:
    """List metadata across owners in a bounded, creation-time window."""
    filters = RunFilters(
        user_id=user_id, repo=repo, state=state, runtime=runtime, model=model, host=host
    )
    try:
        parsed = decode_cursor(cursor, RunCursor, cursor_scope(filters.model_dump()))
        since, until = resolve_run_window(since=since, until=until, cursor=parsed)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return await queries.list_runs(
        filters=filters, since=since, until=until, cursor=parsed, limit=limit
    )


@router.get("/counts", response_model=AdminRunCounts)
async def count_admin_runs(
    since: AwareDatetime | None = None,
    until: AwareDatetime | None = None,
    user_id: str | None = Query(None, max_length=256),
    repo: str | None = Query(None, max_length=256),
    runtime: str | None = Query(None, max_length=128),
    model: str | None = Query(None, max_length=256),
    host: str | None = Query(None, max_length=256),
    step_hours: int = Query(6, ge=1, le=24 * 7),
    _admin: str = Depends(verify_admin_access),
    queries: AdminRunQueries = Depends(get_admin_run_queries),
) -> AdminRunCounts:
    """Count the turns of the list by when they were created, and how many of them failed.

    It takes no state: what failed is told beside all that were created.
    """
    filters = RunFilters(
        user_id=user_id, repo=repo, state=None, runtime=runtime, model=model, host=host
    )
    try:
        since, until = resolve_run_window(since=since, until=until, cursor=None)
        check_run_steps(since=since, until=until, step_hours=step_hours)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return await queries.count_runs(
        filters=filters, since=since, until=until, step_hours=step_hours
    )


@router.get("/{job_id}", response_model=AdminRunDetail)
async def get_admin_run(
    job_id: str = Path(max_length=256),
    _admin: str = Depends(verify_admin_access),
    storage: Storage | None = Depends(get_storage),
    owners: Any = Depends(get_owner_directory),
) -> AdminRunDetail:
    """Read a turn's metadata and its agent's usage report; never its stored failure message."""
    store = require_store(storage)
    run = await _run(store.admin_runs, job_id)
    attempts = await store.trajectories.turn(job_id)
    reason = run.get("failure_reason")
    wait = await turn_wait(store.host_pool, owners, job_id=job_id, state=run["state"])
    return AdminRunDetail(
        run=AdminRun.model_validate(run),
        attempts=[
            AdminAttempt.model_validate(row) for row in await store.admin_runs.attempts(job_id)
        ],
        usage=JobUsageResponse(
            runtime=sum_tokens(attempts),
            # Which connection it was stays the owner's.
            source=usage_source(run.get("model_connection_id")),
        ),
        session_statistics=session_statistics(attempts),
        sandbox_id=run.get("sandbox_id"),
        failure=(
            AdminRunFailure(reason=reason, exit_code=run.get("failure_exit_code"))
            if reason is not None
            else None
        ),
        wait=None if wait is None else AdminTurnWait.model_validate(wait),
    )


@router.get(
    "/{job_id}/attempts/{attempt_id}/trajectory",
    response_model=AdminAttemptTrajectory,
)
async def get_admin_attempt_trajectory(
    job_id: str = Path(max_length=256),
    attempt_id: int = Path(ge=1, le=2**63 - 1),
    kind: list[Kind] = Query(
        ["tool", "process"],
        description="The kinds of span to read, such as `stage` for the startup. The attempt "
        "itself always comes with them.",
    ),
    _admin: str = Depends(verify_admin_access),
    store: Storage | None = Depends(get_storage),
) -> AdminAttemptTrajectory:
    """An attempt's spans with what the sandbox measured, and no text."""
    trajectory = await require_store(store).trajectories.attempt(
        job_id=job_id, attempt_id=attempt_id, kinds=("attempt", *kind), limit=MAX_SPANS
    )
    if trajectory is None:
        raise HTTPException(status_code=404, detail="Run execution not found.")
    return AdminAttemptTrajectory(
        **trajectory_fields(trajectory), member_window=_member_window(trajectory)
    )


def _member_window(trajectory: AttemptTrajectory) -> TurnResourceSummary | None:
    """What the sandbox measured of the attempt. One that cannot be read is not shown."""
    measured = next(
        (span.facts.get("member_window") for span in trajectory.spans if span.no == ATTEMPT), None
    )
    summary = summarize_turn_resources(
        measured, attempt_terminal=trajectory.attempt.status != "running"
    )
    try:
        return None if summary is None else TurnResourceSummary.model_validate(summary)
    except ValidationError:
        logger.warning("agent_admin_turn_summary_unreadable")
        return None
