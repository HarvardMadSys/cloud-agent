"""Admin-only conversation navigation over existing execution observations."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import Depends, HTTPException, Path, Query
from pydantic import AwareDatetime  # noqa: TC002 — FastAPI resolves annotations at runtime.

from cloud_agent.api._admin_router import admin_router
from cloud_agent.api.deps import get_owner_directory, get_required_storage
from cloud_agent.application.turn_wait import turn_wait
from cloud_agent.domain.cursors import cursor_scope, decode_cursor
from cloud_agent.schemas.admin_conversations import (
    AdminConversationDetail,
    AdminConversationList,
    ConversationCursor,
    ConversationTurnsCursor,
    turns_scope,
)
from cloud_agent.schemas.admin_observability import AdminTurnWait, RunFilters, resolve_run_window

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage


router = admin_router("/admin/agent/conversations")


@router.get("", response_model=AdminConversationList)
async def list_admin_conversations(
    since: AwareDatetime | None = None,
    until: AwareDatetime | None = None,
    filters: RunFilters = Depends(),
    cursor: str | None = Query(None, max_length=2048),
    limit: int = Query(50, ge=1, le=200),
    store: Storage = Depends(get_required_storage),
) -> AdminConversationList:
    """List distinct conversations in a bounded turn-creation cohort."""
    try:
        parsed = decode_cursor(
            cursor, ConversationCursor, cursor_scope(["conversations", filters.model_dump()])
        )
        since, until = resolve_run_window(since=since, until=until, cursor=parsed)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return await store.admin_conversations.list_conversations(
        filters=filters,
        since=since,
        until=until,
        cursor=parsed,
        limit=limit,
    )


@router.get("/{thread_id}", response_model=AdminConversationDetail)
async def get_admin_conversation(
    thread_id: str = Path(max_length=256),
    since: AwareDatetime | None = None,
    until: AwareDatetime | None = None,
    filters: RunFilters = Depends(),
    cursor: str | None = Query(None, max_length=2048),
    limit: int = Query(50, ge=1, le=200),
    store: Storage = Depends(get_required_storage),
    owners: Any = Depends(get_owner_directory),
) -> AdminConversationDetail:
    """Read a conversation's full turn history with an optional match context."""
    try:
        if (since is None) != (until is None):
            raise ValueError("Provide both ends of the time window.")
        if since is not None:
            since, until = resolve_run_window(since=since, until=until, cursor=None)
        parsed = decode_cursor(
            cursor, ConversationTurnsCursor, turns_scope(thread_id, filters, since, until)
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    detail = await store.admin_conversations.detail(
        thread_id, filters=filters, since=since, until=until, cursor=parsed, limit=limit
    )
    if detail is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    if parsed is None and detail.turns:
        newest = detail.turns[0]
        wait = await turn_wait(store.host_pool, owners, job_id=newest.id, state=newest.state)
        detail.wait = None if wait is None else AdminTurnWait.model_validate(wait)
    return detail
