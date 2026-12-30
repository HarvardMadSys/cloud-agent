"""The read-mostly catalogue behind the sidebar: sessions, conversations, projects."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, HTTPException, Query

from cloud_agent.api._job_views import _iso, _job_response
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api._project_filter import (
    ProjectIdFilter,
    TemporaryFilter,
    require_single_project_filter,
)
from cloud_agent.api._sensitive_routes import never_cached
from cloud_agent.api.deps import get_storage, require_store
from cloud_agent.domain.read_receipts import READ_RECEIPT_BATCH_SIZE
from cloud_agent.domain.source_control import REPO_PATTERN
from cloud_agent.logging_utils import get_logger
from cloud_agent.schemas.conversations import (
    AgentConversation,
    AgentConversationListResponse,
    AgentNotificationJob,
    AgentNotificationStateResponse,
    AgentNotificationThread,
    AgentProject,
    AgentProjectListResponse,
    AgentReadReceipt,
    AgentReadReceiptsRequest,
    AgentReadReceiptsResponse,
)

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage


router = APIRouter(prefix="/v1", dependencies=[Depends(never_cached)])

logger = get_logger("cloud_agent.api.routes")


@router.get("/read-receipts", response_model=AgentReadReceiptsResponse)
async def list_agent_read_receipts(
    cursor: int | None = Query(None, ge=0, le=9223372036854775807),
    limit: int = Query(READ_RECEIPT_BATCH_SIZE, ge=1, le=READ_RECEIPT_BATCH_SIZE),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> AgentReadReceiptsResponse:
    """Restore account read progress, including chats outside the sidebar page."""
    page = await require_store(store).conversation_queries.list_read_receipts(
        user_id=user["user_id"], after=cursor, limit=limit
    )
    return AgentReadReceiptsResponse(user_id=user["user_id"], **page)


@router.post("/read-receipts", response_model=AgentReadReceiptsResponse)
async def merge_agent_read_receipts(
    body: AgentReadReceiptsRequest,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> AgentReadReceiptsResponse:
    """Persist explicit completed attempts without ever marking later results read."""
    receipts = await require_store(store).conversation_commands.merge_read_receipts(
        user_id=user["user_id"], receipts=[receipt.model_dump() for receipt in body.receipts]
    )
    return AgentReadReceiptsResponse(
        user_id=user["user_id"], receipts=[AgentReadReceipt.model_validate(row) for row in receipts]
    )


@router.get("/notifications/state", response_model=AgentNotificationStateResponse)
async def get_agent_notification_state(
    limit: int = Query(200, ge=1, le=200),
    cursor: str | None = Query(None, min_length=1, max_length=32768),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> AgentNotificationStateResponse:
    """Bootstrap live turns, then page only durable owner changes."""
    try:
        page = await require_store(store).conversation_queries.notification_state(
            user_id=user["user_id"], cursor=cursor, limit=limit
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    observed_at = _iso(page["observed_at"])
    if observed_at is None:
        raise RuntimeError("Notification-state read omitted its observation time.")
    return AgentNotificationStateResponse(
        mode=page["mode"],
        jobs=[
            AgentNotificationJob.model_validate(
                {
                    **job,
                    "finished_at": _iso(job.get("finished_at")),
                    "updated_at": _iso(job.get("updated_at")),
                }
            )
            for job in page["jobs"]
        ],
        threads=[AgentNotificationThread.model_validate(thread) for thread in page["threads"]],
        deleted_job_ids=page["deleted_job_ids"],
        deleted_thread_ids=page["deleted_thread_ids"],
        observed_at=observed_at,
        next_cursor=page["next_cursor"],
        change_cursor=page["change_cursor"],
        reset_required=page["reset_required"],
    )


@router.get("/search/tasks", response_model=AgentConversationListResponse)
async def list_agent_conversations(
    q: str = Query("", max_length=200),
    repo: str | None = Query(None, pattern=REPO_PATTERN, max_length=140),
    project_id: ProjectIdFilter = None,
    temporary: TemporaryFilter = False,
    include_archived: bool = Query(False),
    pinned: bool | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    cursor: str | None = Query(None, min_length=1, max_length=2048),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> AgentConversationListResponse:
    """Search owned conversation titles and repositories across all history."""
    require_single_project_filter(repo, temporary, project_id)
    job_store = require_store(store)
    try:
        page = await job_store.conversation_queries.list_conversations(
            user_id=user["user_id"],
            q=q.strip(),
            repo=repo,
            **({"project_id": project_id} if project_id is not None else {}),
            include_archived=include_archived,
            pinned=pinned,
            limit=limit,
            cursor=cursor,
            temporary=temporary,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return AgentConversationListResponse(
        conversations=[
            AgentConversation(
                job=_job_response(item["job"]),
                title=item["title"],
                archived=item["archived"],
                last_activity_at=_iso(item["last_activity_at"]),
                forked_from_thread_id=item["forked_from_thread_id"],
            )
            for item in page["conversations"]
        ],
        next_cursor=page["next_cursor"],
    )


@router.get("/task-groups", response_model=AgentProjectListResponse)
async def list_agent_projects(
    archived: bool = Query(False),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> AgentProjectListResponse:
    """Summarize the caller's projects for the sidebar's task tree."""
    job_store = require_store(store)
    projects = await job_store.conversation_queries.list_projects(
        user_id=user["user_id"], archived=archived
    )
    return AgentProjectListResponse(
        projects=[
            AgentProject(
                repo=project["repo"],
                project_id=project.get("project_id"),
                project_name=project.get("project_name"),
                project_revision=project.get("project_revision"),
                repositories=project.get("repositories") or [],
                task_count=project["task_count"],
                active_count=project["active_count"],
                last_activity_at=_iso(project["last_activity_at"]),
                pinned_at=_iso(project.get("pinned_at")),
                refresh_token=project.get("refresh_token"),
                membership_token=project.get("membership_token"),
            )
            for project in projects
        ]
    )
