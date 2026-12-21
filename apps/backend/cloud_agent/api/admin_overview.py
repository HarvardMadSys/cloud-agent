"""The admin Overview: the numbers no other admin read gives in one request.

The Overview page reads its server and usage cards from their own routes. This
route answers the rest in one read: how many applications wait and since when,
how many turns failed in the last 24 hours, and the latest sensitive actions
people took (:data:`cloud_agent.domain.audit.SENSITIVE_ACTIONS`), read as the
Audit log reads them.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Protocol

from fastapi import APIRouter, Depends, Response

from cloud_agent.api.admin_audit import _entry as audit_entry
from cloud_agent.api.deps import get_storage, require_store, verify_admin_access
from cloud_agent.domain.audit import PEOPLE, SENSITIVE_ACTIONS
from cloud_agent.schemas import AdminOverview, OverviewFailedTurns, OverviewPendingApplications

if TYPE_CHECKING:
    from cloud_agent.ports import AuditLogQueries
    from cloud_agent.ports.admin_queries import AdminOverviewQueries

#: How far back the failed-turns count looks.
FAILED_TURNS_WINDOW = timedelta(hours=24)

#: How many sensitive actions the Overview lists.
SENSITIVE_EVENTS = 6


class _OverviewStorage(Protocol):
    """The capabilities this module reaches the storage layer for."""

    admin_overview: AdminOverviewQueries
    audit_log: AuditLogQueries


def _overview_storage(store: _OverviewStorage | None = Depends(get_storage)) -> _OverviewStorage:
    """The storage layer, or 503."""
    return require_store(store)


def _no_store(response: Response) -> None:
    """Counts and who did what are current-state information; never cache them."""
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/admin/agent/overview",
    dependencies=[Depends(_no_store), Depends(verify_admin_access)],
)


@router.get("", response_model=AdminOverview)
async def get_admin_overview(
    store: _OverviewStorage = Depends(_overview_storage),
) -> AdminOverview:
    """Applications waiting, turns failed in the last 24 hours, and recent sensitive actions."""
    now = datetime.now(UTC)
    since = now - FAILED_TURNS_WINDOW
    waiting, oldest = await store.admin_overview.pending_applications()
    failed = await store.admin_overview.failed_turns(since=since, until=now)
    rows = await store.audit_log.list_admin_actions(
        actions=SENSITIVE_ACTIONS, actor_types=PEOPLE, limit=SENSITIVE_EVENTS
    )
    return AdminOverview(
        generated_at=now,
        pending_applications=OverviewPendingApplications(count=waiting, oldest_submitted_at=oldest),
        failed_turns=OverviewFailedTurns(count=failed, since=since, until=now),
        sensitive_events=[audit_entry(row) for row in rows],
    )
