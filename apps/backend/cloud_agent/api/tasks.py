"""Tasks: list, create, read, change, archive and delete them."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query

from cloud_agent.api._environment_route_policy import EnvironmentSensitiveRoute
from cloud_agent.api._job_views import _iso, _job_response
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api._parameters import IdempotencyKey  # noqa: TC001 — FastAPI resolves it.
from cloud_agent.api._project_filter import (
    ProjectIdFilter,
    TemporaryFilter,
    require_single_project_filter,
)
from cloud_agent.api._sensitive_routes import never_cached
from cloud_agent.api._task_ids import TurnOfTask  # noqa: TC001 — FastAPI resolves it.
from cloud_agent.api._thread_history import thread_response
from cloud_agent.api.deps import get_agent_app_credentials, get_storage, require_store
from cloud_agent.api.errors import typed_error
from cloud_agent.application.messages.job_admission import create_job_as
from cloud_agent.application.residency import close_released_residencies
from cloud_agent.domain.source_control import REPO_PATTERN
from cloud_agent.domain.thread_history import THREAD_PAGE_MAX, THREAD_PAGE_SIZE
from cloud_agent.schemas.conversations import (
    AgentSessionArchiveRequest,
    AgentSessionArchiveResponse,
    AgentSessionDeleteResponse,
    AgentSessionListResponse,
    AgentSessionResponse,
    AgentSessionSelection,
    AgentSessionState,
    AgentThreadArchiveResponse,
    AgentThreadResponse,
    TaskChange,
    TaskChanged,
)
from cloud_agent.schemas.jobs import AgentJobCreate, AgentJobResponse
from cloud_agent_shared import log_context

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage


router = APIRouter(prefix="/v1", dependencies=[Depends(never_cached)])


@router.get("/tasks", response_model=AgentSessionListResponse)
async def list_agent_sessions(
    limit: int = Query(50, ge=1, le=200),
    archived: bool = Query(False),
    include_summary: bool = Query(True),
    cursor: str | None = Query(None, max_length=1024),
    search: str | None = Query(None, max_length=200, pattern=r"^[^\x00]*$"),
    repo: str | None = Query(None, pattern=REPO_PATTERN, max_length=140),
    project_id: ProjectIdFilter = None,
    temporary: TemporaryFilter = False,
    state: AgentSessionState | None = Query(None),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> AgentSessionListResponse:
    """Search complete conversations by stable title, project and display state."""
    require_single_project_filter(repo, temporary, project_id)
    job_store = require_store(store)
    try:
        result = await job_store.conversation_queries.list_sessions(
            user_id=user["user_id"],
            archived=archived,
            limit=limit,
            cursor=cursor,
            search=(search.strip() or None) if search is not None else None,
            repo=repo,
            **({"project_id": project_id} if project_id is not None else {}),
            state=state,
            include_summary=include_summary,
            temporary=temporary,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return AgentSessionListResponse(
        sessions=[
            AgentSessionResponse(
                thread_id=session["thread_id"],
                title=session["title"],
                archived_at=_iso(session["archived_at"]),
                job=_job_response(session["job"]),
                can_delete=session["can_delete"],
            )
            for session in result["sessions"]
        ],
        total=result["total"],
        next_cursor=result["next_cursor"],
        projects=result["projects"],
    )


async def create_agent_job(
    body: AgentJobCreate,
    idempotency_key: IdempotencyKey | None = Header(None, alias="Idempotency-Key"),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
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


router.add_api_route(
    "/tasks",
    create_agent_job,
    methods=["POST"],
    response_model=AgentJobResponse,
    status_code=201,
    responses={429: {"description": "The owner has as many turns waiting to start as allowed."}},
    route_class_override=EnvironmentSensitiveRoute,
)


@router.post("/tasks/archive", response_model=AgentSessionArchiveResponse)
async def archive_agent_sessions(
    body: AgentSessionArchiveRequest,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> AgentSessionArchiveResponse:
    """Archive or unarchive an explicit owner-selected snapshot atomically."""
    result = await require_store(store).conversation_commands.set_sessions_archived(
        thread_ids=body.thread_ids, user_id=user["user_id"], archived=body.archived
    )
    return AgentSessionArchiveResponse(
        sessions=[
            AgentThreadArchiveResponse(
                thread_id=session["thread_id"],
                archived=body.archived,
                archived_at=_iso(session["archived_at"]),
            )
            for session in result["sessions"]
        ]
    )


@router.post("/tasks/delete", response_model=AgentSessionDeleteResponse)
async def delete_agent_sessions(
    body: AgentSessionSelection,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> AgentSessionDeleteResponse:
    """Permanently hide sessions from their owner, retaining audit data."""
    job_store = require_store(store)
    result = await job_store.conversation_commands.delete_sessions(
        thread_ids=body.thread_ids, user_id=user["user_id"]
    )
    await close_released_residencies(
        job_store,
        result.get("released_residencies") or [],
        result.get("stopping_turns") or [],
    )
    return AgentSessionDeleteResponse(thread_ids=result["thread_ids"])


@router.get("/tasks/{task_id}", response_model=AgentThreadResponse)
async def get_agent_thread(
    job_id: TurnOfTask,
    cursor: str | None = Query(None, max_length=512, description="Continue toward older history."),
    after: str | None = Query(
        None, max_length=512, description="Read newer history from sync_cursor."
    ),
    limit: int = Query(THREAD_PAGE_SIZE, ge=1, le=THREAD_PAGE_MAX),
    anchor: bool = Query(
        False, description="Start at the selected job instead of the newest turn."
    ),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> AgentThreadResponse:
    """Return a bounded recent history page; follow cursors for explicit backfill.

    Wide messages are explicit previews with a chunked detail endpoint.
    """
    job_store = require_store(store)
    try:
        thread = await job_store.conversation_queries.get_thread_for_job(
            job_id=job_id,
            user_id=user["user_id"],
            cursor=cursor,
            after=after,
            limit=limit,
            anchor=anchor,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if thread is None:
        raise typed_error(404, "not_found", f"No thread for {job_id}")
    log_context.add(job_id=job_id, thread_id=thread["id"])
    return thread_response(thread)


@router.patch("/tasks/{task_id}", response_model=TaskChanged)
async def change_task(
    job_id: TurnOfTask,
    body: TaskChange,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> TaskChanged:
    """Rename, archive, restore, pin or unpin a task, one of them a request.

    Its side chats are archived and restored with it.
    """
    commands = require_store(store).conversation_commands
    whose = {"job_id": job_id, "user_id": user["user_id"]}
    if body.title is not None:
        result = await commands.set_thread_title(**whose, title=body.title)
    elif body.archived is not None:
        result = await commands.set_thread_archived(**whose, archived=body.archived)
    else:
        result = await commands.set_thread_pinned(**whose, pinned=bool(body.pinned))
    if result is None:
        raise typed_error(404, "not_found", f"No such agent job: {job_id}")
    log_context.add(job_id=job_id, thread_id=result["thread_id"])
    return TaskChanged(
        thread_id=result["thread_id"],
        title=result.get("title"),
        archived=body.archived,
        archived_at=_iso(result.get("archived_at")),
        pinned=body.pinned,
        pinned_at=_iso(result.get("pinned_at")),
    )
