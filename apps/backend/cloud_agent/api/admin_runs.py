"""Admin-only observation reads, separate from owner content and controls."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response
from pydantic import AwareDatetime, ValidationError

from cloud_agent.api._trajectory_views import trajectory_fields
from cloud_agent.api.deps import (
    get_storage,
    require_store,
    verify_admin_access,
)
from cloud_agent.domain.cursors import cursor_scope, decode_cursor
from cloud_agent.domain.thread_stats import reduce_attempts, summarize_session_statistics
from cloud_agent.logging_utils import get_logger
from cloud_agent.schemas.admin_observability import (
    AdminAttempt,
    AdminRun,
    AdminRunDetail,
    AdminRunFailure,
    AdminRunList,
    RunCursor,
    RunFilters,
    resolve_run_window,
)
from cloud_agent.schemas.resources import TurnResourceSummary
from cloud_agent.schemas.trajectory import MAX_SPANS, AdminAttemptTrajectory
from cloud_agent.usage.turn_report import summarize_job_rollups, usage_source
from cloud_agent_shared.trajectory.records import ATTEMPT
from cloud_agent_shared.turn_resources import summarize_turn_resources

if TYPE_CHECKING:
    from cloud_agent.domain.trajectory import AttemptTrajectory
    from cloud_agent.ports import Trajectories
    from cloud_agent.ports.admin_queries import AdminRunQueries

logger = get_logger(__name__)


class _AdminRunsStorage(Protocol):
    """The capabilities this module's handlers reach the storage layer for."""

    admin_runs: AdminRunQueries
    trajectories: Trajectories


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/admin/agent/runs",
    dependencies=[Depends(_no_store), Depends(verify_admin_access)],
)


def get_admin_run_queries(
    store: _AdminRunsStorage | None = Depends(get_storage),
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


@router.get("/{job_id}", response_model=AdminRunDetail)
async def get_admin_run(
    job_id: str = Path(max_length=256),
    _admin: str = Depends(verify_admin_access),
    queries: AdminRunQueries = Depends(get_admin_run_queries),
) -> AdminRunDetail:
    """Read a turn's metadata and its agent's usage report; never its stored failure message."""
    run = await _run(queries, job_id)
    runtime_inputs = await queries.usage_inputs(job_id)
    usage = summarize_job_rollups(
        rollups=reduce_attempts(runtime_inputs["events"]),
        runtime=run["runtime"],
        # Which connection it was stays the owner's.
        source=usage_source(run.get("model_connection_id")),
    )
    reason = run.get("failure_reason")
    return AdminRunDetail(
        run=AdminRun.model_validate(run),
        attempts=[AdminAttempt.model_validate(row) for row in await queries.attempts(job_id)],
        usage=usage,
        session_statistics=summarize_session_statistics(**runtime_inputs),
        sandbox_id=run.get("sandbox_id"),
        failure=(
            AdminRunFailure(reason=reason, exit_code=run.get("failure_exit_code"))
            if reason is not None
            else None
        ),
    )


@router.get(
    "/{job_id}/attempts/{attempt_id}/trajectory",
    response_model=AdminAttemptTrajectory,
)
async def get_admin_attempt_trajectory(
    job_id: str = Path(max_length=256),
    attempt_id: int = Path(ge=1, le=2**63 - 1),
    _admin: str = Depends(verify_admin_access),
    store: _AdminRunsStorage | None = Depends(get_storage),
) -> AdminAttemptTrajectory:
    """An attempt's tool calls and processes with what the sandbox measured, and no text."""
    trajectory = await require_store(store).trajectories.attempt(
        job_id=job_id, attempt_id=attempt_id, kinds=("attempt", "tool", "process"), limit=MAX_SPANS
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
        measured, attempt_terminal=trajectory.time.status != "running"
    )
    try:
        return None if summary is None else TurnResourceSummary.model_validate(summary)
    except ValidationError:
        logger.warning("agent_admin_turn_summary_unreadable")
        return None
