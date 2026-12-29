"""The admin Overview: the numbers no other admin read gives in one request."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from fastapi import Depends

from cloud_agent.api._admin_router import admin_router
from cloud_agent.api.admin_audit import _entry as audit_entry
from cloud_agent.api.deps import get_required_storage, verify_admin_access
from cloud_agent.api.owner_usage import usage_error
from cloud_agent.domain.admin_tokens import is_named_token
from cloud_agent.domain.audit import PEOPLE, SENSITIVE_ACTIONS
from cloud_agent.logging_utils import get_logger
from cloud_agent.ports.admin_queries import UsageQueryUnavailable, UsageSelection
from cloud_agent.schemas.admin_overview import (
    AdminOverview,
    OverviewFailedTurns,
    OverviewHostTurns,
    OverviewPendingApplications,
    OverviewSandboxDeletion,
    OverviewTopUsers,
    OverviewTurns,
    OverviewUnfinishedDeletions,
)
from cloud_agent.usage.admin_usage import DEFAULT_USAGE_WINDOW_DAYS, ranked_breakdown

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

logger = get_logger(__name__)

FAILED_TURNS_WINDOW = timedelta(hours=24)

#: As the Audit log calls a request without news stale.
UNFINISHED_AFTER = timedelta(hours=6)

#: How many applicants and how many sandboxes are named.
NAMED = 3

SENSITIVE_EVENTS = 6

# COMPAT(remove-after=2027-01-31): they go with ``/top-users`` below.
TOP_USERS_WINDOW = timedelta(days=DEFAULT_USAGE_WINDOW_DAYS)
TOP_USERS = 5


router = admin_router("/admin/agent/overview")


@router.get("", response_model=AdminOverview)
async def get_admin_overview(
    actor: str = Depends(verify_admin_access),
    store: Storage = Depends(get_required_storage),
) -> AdminOverview:
    """Who waits for approval, what runs now, what failed in 24 hours and what stands open.

    A named token gets the count of applications without the names: it may not read accounts.
    """
    now = datetime.now(UTC)
    since = now - FAILED_TURNS_WINDOW
    pending = await store.admin_overview.pending_applications(named=NAMED)
    turns = await store.admin_overview.unfinished_turns()
    failed = await store.admin_overview.failed_turns(since=since, until=now)
    most = failed.most_on
    deletions = await store.admin_overview.unfinished_deletions(
        before=now - UNFINISHED_AFTER, named=NAMED
    )
    sensitive = await store.audit_log.list_admin_actions(
        actions=SENSITIVE_ACTIONS, actor_types=PEOPLE, limit=SENSITIVE_EVENTS
    )
    return AdminOverview(
        generated_at=now,
        pending_applications=OverviewPendingApplications(
            count=pending.count,
            oldest_submitted_at=pending.oldest_submitted_at,
            names=[] if is_named_token(actor) else pending.names,
        ),
        turns=OverviewTurns(running=turns.running, waiting=turns.waiting),
        failed_turns=OverviewFailedTurns(
            count=failed.count,
            since=since,
            until=now,
            most_on=OverviewHostTurns(host=most.host, name=most.name, count=most.count)
            if most
            else None,
        ),
        unfinished_deletions=OverviewUnfinishedDeletions(
            count=deletions.count,
            oldest=[
                OverviewSandboxDeletion(sandbox_id=one.sandbox_id, requested_at=one.requested_at)
                for one in deletions.oldest
            ],
        ),
        sensitive_events=[audit_entry(row) for row in sensitive],
    )


# COMPAT(remove-after=2027-01-31): no page is open any more that was loaded
# before the Overview took its most active users from the figures of Usage.
@router.get("/top-users", response_model=OverviewTopUsers, deprecated=True)
async def get_overview_top_users(
    store: Storage = Depends(get_required_storage),
) -> OverviewTopUsers:
    """The accounts with the most reported tokens over the last 7 days, as Usage lists them."""
    until = datetime.now(UTC)
    since = until - TOP_USERS_WINDOW
    try:
        usage = await store.admin_usage.sums(
            UsageSelection(since=since, until=until), by=("user_id",)
        )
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
        summary=usage.total,
        by_user=ranked_breakdown(usage.by["user_id"], top=TOP_USERS),
    )
