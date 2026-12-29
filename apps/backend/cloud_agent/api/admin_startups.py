"""How turns start: figures over a time window, and the startups themselves."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import Depends, HTTPException, Query
from pydantic import AwareDatetime  # noqa: TC002 — FastAPI resolves this at runtime.

from cloud_agent.api._admin_router import admin_router
from cloud_agent.api.deps import get_storage, require_store
from cloud_agent.api.errors import typed_error
from cloud_agent.domain.cursors import cursor_scope, decode_cursor
from cloud_agent.ports.admin_queries import StartupWindowTooWide
from cloud_agent.schemas.admin_observability import resolve_run_window
from cloud_agent.schemas.admin_startups import (
    AdminStartupList,
    AdminStartupSummary,
    StartupCursor,
    StartupFilters,
    StartupListFilters,
    StartupState,
    resolve_startup_window,
)
from cloud_agent_shared.storable_fields import (
    DbBigint,
)

if TYPE_CHECKING:
    from cloud_agent.ports.admin_queries import AdminStartupQueries
    from cloud_agent.storage.assembly import Storage

_OR_UNKNOWN = "`unknown` selects the startups it was not recorded for."

router = admin_router("/admin/agent/startups")


def get_admin_startup_queries(
    store: Storage | None = Depends(get_storage),
) -> AdminStartupQueries:
    """The one capability these routes reach the storage layer for."""
    return require_store(store).admin_startups


@router.get("", response_model=AdminStartupList)
async def list_admin_startups(
    since: AwareDatetime | None = None,
    until: AwareDatetime | None = None,
    runtime: str | None = Query(None, max_length=128),
    runtime_version: str | None = Query(None, max_length=128, description=_OR_UNKNOWN),
    execution_profile: str | None = Query(None, max_length=64),
    path: str | None = Query(None, max_length=128, description=_OR_UNKNOWN),
    host: str | None = Query(None, max_length=256),
    state: StartupState | None = None,
    job_id: str | None = Query(None, max_length=256),
    thread_id: str | None = Query(None, max_length=256),
    attempt_id: DbBigint | None = Query(None, ge=1),
    cursor: str | None = Query(None, max_length=2048),
    limit: int = Query(50, ge=1, le=200),
    queries: AdminStartupQueries = Depends(get_admin_startup_queries),
) -> AdminStartupList:
    """List startups, newest first, of the last seven days unless a window is given.

    With `job_id`, `thread_id` or `attempt_id` and no `since`, they are listed from any time. The
    stages of one are in its attempt's trajectory.
    """
    filters = StartupListFilters(
        runtime=runtime,
        runtime_version=runtime_version,
        execution_profile=execution_profile,
        path=path,
        host=host,
        state=state,
        job_id=job_id,
        thread_id=thread_id,
        attempt_id=attempt_id,
    )
    try:
        parsed = decode_cursor(cursor, StartupCursor, cursor_scope(filters.model_dump()))
        begin, end = resolve_startup_window(
            filters=filters, since=since, until=until, cursor=parsed
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return await queries.list_startups(
        filters=filters, since=begin, until=end, cursor=parsed, limit=limit
    )


@router.get("/summary", response_model=AdminStartupSummary)
async def summarize_admin_startups(
    since: AwareDatetime | None = None,
    until: AwareDatetime | None = None,
    runtime: str | None = Query(None, max_length=128),
    runtime_version: str | None = Query(None, max_length=128, description=_OR_UNKNOWN),
    execution_profile: str | None = Query(None, max_length=64),
    path: str | None = Query(None, max_length=128, description=_OR_UNKNOWN),
    host: str | None = Query(None, max_length=256),
    queries: AdminStartupQueries = Depends(get_admin_startup_queries),
) -> AdminStartupSummary:
    """Count the startups of a window, and say how long they and their stages took."""
    filters = StartupFilters(
        runtime=runtime,
        runtime_version=runtime_version,
        execution_profile=execution_profile,
        path=path,
        host=host,
    )
    try:
        begin, end = resolve_run_window(since=since, until=until, cursor=None)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    try:
        return await queries.summary(filters=filters, since=begin, until=end)
    except StartupWindowTooWide:
        raise typed_error(
            422,
            "window_too_wide",
            "This period has too many startups to sum up. Choose a shorter one.",
        ) from None
