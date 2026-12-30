"""A conversation's File Activity: one read for the Context view's section."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, HTTPException, Query

from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api._sensitive_routes import never_cached
from cloud_agent.api._task_ids import TurnOfTask  # noqa: TC001 — FastAPI resolves it.
from cloud_agent.api.deps import get_storage, require_store
from cloud_agent.api.errors import typed_error
from cloud_agent.file_activity.files import (
    DEFAULT_FILE_PAGE,
    DEFAULT_OPERATION_PAGE,
    MAX_FILE_PAGE,
    MAX_OPERATION_PAGE,
    MAX_SEARCH_CHARS,
    read_file_activity,
    read_file_operations,
)
from cloud_agent.file_activity.models import (
    FileActivityView,
    FileOperationsPage,
    FilterKey,
    SortKey,
)
from cloud_agent_shared import log_context

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage


router = APIRouter(prefix="/v1", tags=["file-activity"], dependencies=[Depends(never_cached)])


def _not_found(job_id: str) -> HTTPException:
    return typed_error(404, "not_found", f"No thread for {job_id}")


def _invalid(message: str) -> HTTPException:
    return typed_error(422, "invalid_filter", message)


@router.get(
    "/tasks/{task_id}/file-activity",
    response_model=FileActivityView,
    response_model_exclude_none=False,
)
async def get_file_activity(
    job_id: TurnOfTask,
    sort: SortKey = Query("active", description="active, lines, latest, path or name"),
    filter: FilterKey = Query("all", description="all, read, written, searched or images"),
    q: str = Query(
        "",
        max_length=MAX_SEARCH_CHARS,
        description="A case-insensitive substring of a file path.",
    ),
    cursor: str | None = Query(None, max_length=2048),
    limit: int = Query(DEFAULT_FILE_PAGE, ge=1, le=MAX_FILE_PAGE),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> FileActivityView:
    """One page of the caller's conversation's File Activity."""
    file_store = require_store(store)
    try:
        view = await read_file_activity(
            file_store.tool_calls,
            job_id,
            user_id=user["user_id"],
            sort=sort,
            filter=filter,
            q=q,
            cursor=cursor,
            limit=limit,
        )
    except ValueError as exc:
        raise _invalid(str(exc)) from exc
    if view is None:
        raise _not_found(job_id)
    log_context.add(job_id=job_id)
    return view


@router.get(
    "/tasks/{task_id}/file-activity/operations",
    response_model=FileOperationsPage,
)
async def get_file_operations(
    job_id: TurnOfTask,
    path: str = Query(..., min_length=1, max_length=4096),
    cursor: str | None = Query(None, max_length=2048),
    limit: int = Query(DEFAULT_OPERATION_PAGE, ge=1, le=MAX_OPERATION_PAGE),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> FileOperationsPage:
    """One page of one file's recorded operations; ``path`` is only ever compared as a string."""
    file_store = require_store(store)
    try:
        page = await read_file_operations(
            file_store.tool_calls,
            job_id,
            user_id=user["user_id"],
            path=path,
            cursor=cursor,
            limit=limit,
        )
    except ValueError as exc:
        raise _invalid(str(exc)) from exc
    if page is None:
        raise _not_found(job_id)
    log_context.add(job_id=job_id)
    return page
