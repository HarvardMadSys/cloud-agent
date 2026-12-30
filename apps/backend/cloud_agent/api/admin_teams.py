"""The admin Teams page, read-only: every team, who is in it, and what happened to it.

An email that cannot be read is left out rather than failing the page.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from fastapi import Depends, HTTPException, Query

from cloud_agent.api._admin_router import admin_router
from cloud_agent.api.deps import get_owner_directory, get_required_storage
from cloud_agent.api.errors import typed_error
from cloud_agent.application.accounts.teams import (
    admin_audit_events,
    admin_team_detail,
    admin_team_summaries,
)
from cloud_agent.domain.teams import ADMIN_TEAM_PAGE_LIMIT, AUDIT_PAGE_LIMIT, TeamNotFound
from cloud_agent.schemas.teams import (
    AdminTeamAuditListResponse,
    AdminTeamDetailResponse,
    AdminTeamListResponse,
)
from cloud_agent_shared.storable_fields import DbBigint

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

MAX_QUERY_CHARS = 256
MAX_TEAM_ID_CHARS = 64


router = admin_router("/admin/agent/teams")


def _not_found(exc: TeamNotFound) -> HTTPException:
    return typed_error(404, "not_found", exc.message)


@router.get("", response_model=AdminTeamListResponse)
async def list_teams(
    q: str | None = Query(None, max_length=MAX_QUERY_CHARS),
    state: Literal["active", "deleted", "all"] = Query("active"),
    limit: int = Query(50, ge=1, le=ADMIN_TEAM_PAGE_LIMIT),
    before: str | None = Query(
        None,
        min_length=1,
        max_length=MAX_TEAM_ID_CHARS,
        description="The id of the last team the previous page showed.",
    ),
    store: Storage = Depends(get_required_storage),
    owners: Any = Depends(get_owner_directory),
) -> AdminTeamListResponse:
    """Teams newest first."""
    query = (q or "").strip() or None
    rows, more = await store.team_admin.list_teams_for_admin(
        query=query, state=state, limit=limit, before=before
    )
    return AdminTeamListResponse(
        teams=await admin_team_summaries(store, owners, rows),
        next_before=rows[-1].id if more else None,
    )


@router.get("/{team_id}", response_model=AdminTeamDetailResponse)
async def get_team(
    team_id: str,
    store: Storage = Depends(get_required_storage),
    owners: Any = Depends(get_owner_directory),
) -> AdminTeamDetailResponse:
    """One team in any state: members past and present, open requests, links."""
    try:
        detail = await store.team_admin.get_team_for_admin(team_id)
    except TeamNotFound as exc:
        raise _not_found(exc) from exc
    return await admin_team_detail(store, owners, detail)


@router.get("/{team_id}/audit-events", response_model=AdminTeamAuditListResponse)
async def list_team_audit_events(
    team_id: str,
    before: DbBigint | None = Query(None, ge=1),
    limit: int = Query(50, ge=1, le=AUDIT_PAGE_LIMIT),
    store: Storage = Depends(get_required_storage),
    owners: Any = Depends(get_owner_directory),
) -> AdminTeamAuditListResponse:
    """A team's audit events, newest first, a page at a time."""
    try:
        events = await store.team_admin.list_team_audit_for_admin(
            team_id, before=before, limit=limit + 1
        )
    except TeamNotFound as exc:
        raise _not_found(exc) from exc
    page = events[:limit]
    return AdminTeamAuditListResponse(
        events=await admin_audit_events(store, owners, page),
        next_before=page[-1].id if len(events) > limit else None,
    )
