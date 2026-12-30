"""Reading a chat's transcript: its thread, its messages and its statistics."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query

from cloud_agent.api._job_views import _iso
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api._sensitive_routes import never_cached
from cloud_agent.api._task_ids import ThreadOfTask, TurnOfTask  # noqa: TC001 — FastAPI resolves it.
from cloud_agent.api._thread_history import message_response
from cloud_agent.api.deps import get_storage, require_store
from cloud_agent.api.errors import no_such_thread_error, typed_error
from cloud_agent.domain.attempt_totals import ThreadStats, thread_stats
from cloud_agent.domain.thread_history import THREAD_DETAIL_CHARS
from cloud_agent.schemas.conversations import (
    AgentSideChat,
    AgentSideChatsResponse,
)
from cloud_agent.schemas.messages import AgentThreadMessageResponse
from cloud_agent_shared import log_context

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage


router = APIRouter(prefix="/v1", dependencies=[Depends(never_cached)])


@router.get("/tasks/{task_id}/transcript/{message_id}", response_model=AgentThreadMessageResponse)
async def get_agent_thread_message(
    job_id: TurnOfTask,
    message_id: int = Path(..., ge=1, le=2**63 - 1),
    offset: int = Query(0, ge=0, le=2**31 - 2),
    limit: int = Query(THREAD_DETAIL_CHARS, ge=1, le=THREAD_DETAIL_CHARS),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> AgentThreadMessageResponse:
    """Read one message in bounded Unicode-character chunks, scoped to its owner."""
    message = await require_store(store).conversation_queries.get_thread_message_chunk(
        job_id=job_id,
        user_id=user["user_id"],
        message_id=message_id,
        offset=offset,
        limit=limit,
    )
    if message is None:
        raise HTTPException(status_code=404, detail="Thread message not found")
    log_context.add(job_id=job_id)
    return message_response(message, offset)


@router.get("/tasks/{task_id}/side-chats", response_model=AgentSideChatsResponse)
async def list_agent_side_chats(
    thread_id: ThreadOfTask,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> AgentSideChatsResponse:
    """List the side chats opened beside a conversation, archived ones too.

    The task lists leave them out, and each takes a place in the conversation's sandbox until it
    is deleted.
    """
    rows = await require_store(store).conversation_queries.list_side_chats(
        thread_id=thread_id, user_id=user["user_id"]
    )
    if rows is None:
        raise no_such_thread_error(thread_id)
    log_context.add(thread_id=thread_id)
    return AgentSideChatsResponse(
        side_chats=[
            AgentSideChat(**{**row, "last_activity_at": _iso(row["last_activity_at"])})
            for row in rows
        ]
    )


@router.get("/tasks/{task_id}/stats", response_model=ThreadStats)
async def get_agent_thread_stats(
    job_id: TurnOfTask,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> ThreadStats:
    """The tokens of the conversation that a job is in, and how fast its answers were written.

    What the runtime does not report comes back ``null`` rather than zero.
    """
    turns = await require_store(store).trajectories.conversation(job_id, user_id=user["user_id"])
    if turns is None:
        raise typed_error(404, "not_found", f"No thread for {job_id}")
    log_context.add(job_id=job_id)
    return thread_stats(turns.values())
