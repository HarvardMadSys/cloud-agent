"""The admin Overview: the numbers no other admin read gives in one request."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Protocol

from fastapi import APIRouter, Depends, Response

from cloud_agent.api.admin_audit import _entry as audit_entry
from cloud_agent.api.deps import get_storage, require_store, verify_admin_access
from cloud_agent.api.owner_usage import usage_error
from cloud_agent.domain.audit import PEOPLE, SENSITIVE_ACTIONS
from cloud_agent.logging_utils import get_logger
from cloud_agent.ports.admin_queries import UsageQueryTooLarge, UsageQueryUnavailable
from cloud_agent.schemas.admin_overview import (
    AdminOverview,
    OverviewFailedTurns,
    OverviewPendingApplications,
    OverviewTopUsers,
)
from cloud_agent.usage.admin_usage import DEFAULT_USAGE_WINDOW_DAYS, ranked_breakdown
from cloud_agent.usage.usage_batches import window_usage

if TYPE_CHECKING:
    from cloud_agent.ports import AuditLogQueries
    from cloud_agent.ports.admin_queries import AdminOverviewQueries, AdminUsageQueries

logger = get_logger(__name__)

FAILED_TURNS_WINDOW = timedelta(hours=24)

SENSITIVE_EVENTS = 6

TOP_USERS_WINDOW = timedelta(days=DEFAULT_USAGE_WINDOW_DAYS)

TOP_USERS = 5


class _OverviewStorage(Protocol):
    """The capabilities this module reaches the storage layer for."""

    admin_overview: AdminOverviewQueries
    admin_usage: AdminUsageQueries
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


@router.get("/top-users", response_model=OverviewTopUsers)
async def get_overview_top_users(
    store: _OverviewStorage = Depends(_overview_storage),
) -> OverviewTopUsers:
    """The accounts with the most reported tokens over the last 7 days."""
    until = datetime.now(UTC)
    since = until - TOP_USERS_WINDOW
    try:
        usage = await window_usage(store.admin_usage, since=since, until=until)
    except UsageQueryTooLarge:
        raise usage_error(422, "usage_query_too_large", "This usage is too large to sum.") from None
    except UsageQueryUnavailable:
        logger.warning("agent_admin_overview_usage_read_failed")
        raise usage_error(
            503,
            "usage_temporarily_unavailable",
            "Usage could not be read right now. Please try again.",
        ) from None
    return OverviewTopUsers(
        since=since,
        until=until,
        generated_at=until,
        summary=usage.summary,
        by_user=ranked_breakdown(usage.by_user, top=TOP_USERS),
    )
