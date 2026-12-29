"""Reading a chat's transcript: its thread, its messages and its statistics."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

from fastapi import APIRouter, Depends, HTTPException, Path, Query

from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api._thread_history import message_response, thread_response
from cloud_agent.api.deps import get_storage, require_store
from cloud_agent.api.errors import typed_error
from cloud_agent.domain.attempt_totals import ThreadStats, thread_stats
from cloud_agent.domain.thread_history import THREAD_DETAIL_CHARS, THREAD_PAGE_MAX, THREAD_PAGE_SIZE
from cloud_agent.schemas.conversations import AgentThreadResponse
from cloud_agent.schemas.messages import AgentThreadMessageResponse

if TYPE_CHECKING:
    from cloud_agent.ports import ConversationQueries
    from cloud_agent.ports.trajectories import Trajectories


router = APIRouter(prefix="/v1/agent")


class _ThreadsStorage(Protocol):
    """The capabilities the reading surface reaches for."""

    conversation_queries: ConversationQueries
    trajectories: Trajectories


@router.get("/jobs/{job_id}/thread", response_model=AgentThreadResponse)
async def get_agent_thread(
    job_id: str,
    cursor: str | None = Query(None, max_length=512, description="Continue toward older history."),
    after: str | None = Query(
        None, max_length=512, description="Read newer history from sync_cursor."
    ),
    limit: int = Query(THREAD_PAGE_SIZE, ge=1, le=THREAD_PAGE_MAX),
    anchor: bool = Query(
        False, description="Start at the selected job instead of the newest turn."
    ),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _ThreadsStorage | None = Depends(get_storage),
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
    return thread_response(thread)


@router.get(
    "/jobs/{job_id}/thread/messages/{message_id}", response_model=AgentThreadMessageResponse
)
async def get_agent_thread_message(
    job_id: str,
    message_id: int = Path(..., ge=1, le=2**63 - 1),
    offset: int = Query(0, ge=0, le=2**31 - 2),
    limit: int = Query(THREAD_DETAIL_CHARS, ge=1, le=THREAD_DETAIL_CHARS),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _ThreadsStorage | None = Depends(get_storage),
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
    return message_response(message, offset)


@router.get("/jobs/{job_id}/thread/stats", response_model=ThreadStats)
async def get_agent_thread_stats(
    job_id: str,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _ThreadsStorage | None = Depends(get_storage),
) -> ThreadStats:
    """The tokens of the conversation that a job is in, and how fast its answers were written.

    What the runtime does not report comes back ``null`` rather than zero.
    """
    turns = await require_store(store).trajectories.conversation(job_id, user_id=user["user_id"])
    if turns is None:
        raise typed_error(404, "not_found", f"No thread for {job_id}")
    return thread_stats(turns.values())
