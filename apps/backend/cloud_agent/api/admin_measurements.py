"""Reading stored operation measurements back, for administrators."""

from __future__ import annotations

from typing import Any, Protocol

from fastapi import APIRouter, Depends, Query, Request, Response

from cloud_agent.api.deps import get_storage, require_store, verify_admin_access
from cloud_agent.api.errors import typed_error
from cloud_agent.logging_utils import get_logger
from cloud_agent.measurement import measurement_writer
from cloud_agent.schemas._datetimes import (
    UtcDatetime,  # noqa: TC001 — FastAPI resolves this at runtime.
)
from cloud_agent.schemas.measurement_views import (
    MeasurementDetail,
    MeasurementPage,
    MeasurementRunSummary,
    MeasurementWriterStatus,
    ProfilingRunCatalogue,
    published,
)
from cloud_agent_shared.storable_fields import DbBigint

logger = get_logger(__name__)

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200
MAX_RUNS = 200

#: The selectors the sample list accepts; FastAPI drops an unknown query parameter silently, so
#: a mistyped one is refused.
_MEASUREMENT_LIST_QUERY = frozenset(
    {
        "run_id",
        "operation",
        "request_kind",
        "coverage_scope",
        "outcome",
        "collection_complete",
        "job_id",
        "thread_id",
        "attempt_id",
        "interaction_id",
        "after",
        "limit",
    }
)


class _MeasurementStorage(Protocol):
    """The one capability this module's handlers reach the storage layer for."""

    operation_measurements: Any


def _reject_unknown_query(request: Request, allowed: frozenset[str]) -> None:
    """Refuse a selector this endpoint does not accept, before any work."""
    unknown = sorted(set(request.query_params) - allowed)
    if unknown:
        raise typed_error(
            422, "unexpected_query_parameter", f"Unsupported query parameter: {unknown[0]}."
        )


def _no_store(response: Response) -> None:
    """A cached measurement is a measurement read at a time nobody chose."""
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/admin/agent",
    dependencies=[Depends(_no_store), Depends(verify_admin_access)],
)


@router.get("/profiling-runs", **published(ProfilingRunCatalogue))
async def list_profiling_runs(
    store: _MeasurementStorage | None = Depends(get_storage),
    since: UtcDatetime | None = None,
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_RUNS),
) -> dict[str, Any]:
    """Return the experiment catalogue, most recent first."""
    runs = await require_store(store).operation_measurements.list_profiling_runs(
        since=since, limit=limit
    )
    return {"runs": runs, "count": len(runs), "limit": limit}


@router.get("/profiling-runs/{run_id}/summary", **published(MeasurementRunSummary))
async def summarize_profiling_run(
    run_id: str,
    store: _MeasurementStorage | None = Depends(get_storage),
    group_by: list[str] | None = Query(None),
) -> dict[str, Any]:
    """Return counts and percentiles over a whole experiment."""
    try:
        groups = await require_store(store).operation_measurements.summarize_operation_measurements(
            run_id=run_id, group_by=group_by
        )
    except ValueError as exc:
        raise typed_error(422, "invalid_group_by", str(exc)) from exc
    return {"run_id": run_id, "groups": groups}


@router.get("/measurements", **published(MeasurementPage))
async def list_measurements(
    request: Request,
    store: _MeasurementStorage | None = Depends(get_storage),
    run_id: str | None = Query(None, max_length=128),
    operation: list[str] | None = Query(None),
    request_kind: list[str] | None = Query(None),
    coverage_scope: list[str] | None = Query(None),
    outcome: str | None = Query(None, max_length=64),
    collection_complete: bool | None = None,
    job_id: str | None = Query(None, max_length=128),
    thread_id: str | None = Query(None, max_length=128),
    attempt_id: DbBigint | None = Query(
        None, ge=0, description="One execution's startup samples; startup records carry one."
    ),
    interaction_id: str | None = Query(
        None,
        max_length=128,
        description="Every request of one logical interaction, such as a terminal open.",
    ),
    after: str | None = Query(
        None, description="Opaque cursor: the measurement_id to continue after."
    ),
    limit: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
) -> dict[str, Any]:
    """Return one page of measurement summaries, newest first."""
    _reject_unknown_query(request, _MEASUREMENT_LIST_QUERY)
    capability = require_store(store).operation_measurements
    keyset = None
    if after:
        anchor = await capability.get_operation_measurement(after)
        if anchor is None:
            raise typed_error(404, "unknown_cursor", "No such measurement.")
        keyset = (anchor["received_at"], anchor["measurement_id"])
    rows = await capability.list_operation_measurements(
        run_id=run_id,
        operations=operation,
        request_kinds=request_kind,
        coverage_scopes=coverage_scope,
        outcome=outcome,
        collection_complete=collection_complete,
        job_id=job_id,
        thread_id=thread_id,
        attempt_id=attempt_id,
        interaction_id=interaction_id,
        after=keyset,
        limit=limit + 1,
    )
    has_more = len(rows) > limit
    rows = rows[:limit]
    body: dict[str, Any] = {
        "measurements": rows,
        "count": len(rows),
        "limit": limit,
        "next_cursor": rows[-1]["measurement_id"] if has_more and rows else None,
    }
    if not rows:
        body["empty_reason"] = (
            "no stored samples match this selection; the experiment may be off, "
            "unselected, undelivered, or from a producer version that does not "
            "report measurements"
        )
    return body


@router.get("/measurement-writer", **published(MeasurementWriterStatus))
async def measurement_writer_status() -> dict[str, Any]:
    """Return this replica's bounded diagnostic-writer state and loss counts."""
    local = measurement_writer.writer()
    return {
        "scope": "this_control_plane_process",
        "running": local.running,
        "pending": local.pending,
        "in_flight": local.in_flight,
        "queued_bytes": local.queued_bytes,
        "counts": local.counts.as_dict(),
    }


@router.get("/measurements/{measurement_id}", **published(MeasurementDetail))
async def get_measurement(
    measurement_id: str,
    store: _MeasurementStorage | None = Depends(get_storage),
) -> dict[str, Any]:
    """Return one measurement with the record it was frozen from."""
    row = await require_store(store).operation_measurements.get_operation_measurement(
        measurement_id
    )
    if row is None:
        raise typed_error(404, "not_found", "No such measurement.")
    return row
