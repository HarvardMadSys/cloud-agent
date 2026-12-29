"""Admin-only observation reads, separate from owner content and controls."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

from fastapi import Depends, HTTPException, Path, Query
from pydantic import AwareDatetime, ValidationError

from cloud_agent.api._admin_router import admin_router
from cloud_agent.api._job_views import _attempt_duration_ms, _attempt_resources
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
    AdminRunCounts,
    AdminRunDetail,
    AdminRunFailure,
    AdminRunList,
    RunCursor,
    RunFilters,
    check_run_steps,
    resolve_run_window,
)
from cloud_agent.schemas.resources import (
    AgentAttemptTelemetry,
    AttemptResources,
    TurnResourceSummary,
)
from cloud_agent.usage.turn_report import summarize_job_rollups, usage_source
from cloud_agent_shared.turn_resources import summarize_turn_resources

if TYPE_CHECKING:
    from cloud_agent.ports.admin_queries import AdminRunQueries

logger = get_logger(__name__)


class _AdminRunsStorage(Protocol):
    """The capabilities this module's handlers reach the storage layer for."""

    admin_runs: AdminRunQueries


router = admin_router("/admin/agent/runs")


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


def _resources_with_turn_summary(telemetry: dict[str, Any]) -> AttemptResources | None:
    """Shape one attempt's resources, adding the derived whole-turn window.

    A malformed snapshot yields no ``turn_summary`` instead of failing the page.
    """
    resources = _attempt_resources(telemetry)
    if resources is None:
        return None
    summary = summarize_turn_resources(
        telemetry.get("turn_summary"),
        attempt_terminal=bool(telemetry.get("attempt_terminal")),
        received_at=telemetry.get("turn_summary_received_at"),
    )
    if summary is None:
        return resources
    try:
        turn_summary = TurnResourceSummary.model_validate(summary)
    except ValidationError:
        logger.warning("agent_admin_turn_summary_unreadable")
        return resources
    return resources.model_copy(update={"turn_summary": turn_summary})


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


@router.get("/{job_id}/attempts/{attempt_id}/resources", response_model=AgentAttemptTelemetry)
async def get_admin_resources(
    job_id: str = Path(max_length=256),
    attempt_id: int = Path(ge=1, le=2**63 - 1),
    _admin: str = Depends(verify_admin_access),
    queries: AdminRunQueries = Depends(get_admin_run_queries),
) -> AgentAttemptTelemetry:
    """Read measured resources for this execution identity, retaining gaps and scope."""
    telemetry = await queries.resources(job_id, attempt_id)
    if telemetry is None:
        raise HTTPException(status_code=404, detail="Run execution not found.")
    return AgentAttemptTelemetry(
        attempt_id=telemetry["attempt_id"],
        attempt_no=telemetry["attempt_no"],
        continuity_mode=telemetry.get("continuity_mode"),
        context_status=telemetry.get("context_status"),
        duration_ms=_attempt_duration_ms(telemetry),
        resources=_resources_with_turn_summary(telemetry),
    )
