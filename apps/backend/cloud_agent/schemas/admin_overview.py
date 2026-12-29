"""The admin Overview's response: what no other admin read gives in one request."""

from __future__ import annotations

from datetime import datetime  # noqa: TC003 — Pydantic resolves annotations at runtime.

from pydantic import BaseModel, Field

from cloud_agent.domain.usage_sums import AdminUsageAggregate  # noqa: TC001 — resolved at runtime.
from cloud_agent.schemas.audit import AdminAuditLogEntry  # noqa: TC001 — resolved at runtime.
from cloud_agent.usage.admin_usage import AdminUsageBreakdown  # noqa: TC001 — resolved at runtime.


class OverviewPendingApplications(BaseModel):
    """Applications waiting for review, as the Users page's Waiting view counts them."""

    count: int
    oldest_submitted_at: datetime | None = Field(
        None, description="When the application that has waited longest was submitted."
    )
    names: list[str] = Field(
        description="Up to three who have waited longest: each account's own name, else its email, "
        "login name or phone."
    )


class OverviewTurns(BaseModel):
    """The turns that have not ended."""

    running: int
    waiting: int = Field(
        description="Turns waiting to be started. One that waits for an earlier turn of its own "
        "conversation is not counted."
    )


class OverviewHostTurns(BaseModel):
    """How many of the counted turns one host had."""

    host: str
    name: str = Field(description="The server name the host reports, else its id.")
    count: int


class OverviewFailedTurns(BaseModel):
    """Turns created in the window that ended failed."""

    count: int
    since: datetime
    until: datetime
    most_on: OverviewHostTurns | None = Field(
        description="The host most of them last ran on; null when no host had taken any."
    )


class OverviewSandboxDeletion(BaseModel):
    """A sandbox whose deletion has not finished."""

    sandbox_id: str
    requested_at: datetime


class OverviewUnfinishedDeletions(BaseModel):
    """Sandbox deletions requested over six hours ago that have not finished.

    Also those whose automatic retries stopped, which wait for an administrator.
    """

    count: int
    oldest: list[OverviewSandboxDeletion] = Field(
        description="Up to three, the longest waiting first."
    )


class AdminOverview(BaseModel):
    """The admin Overview's counts."""

    generated_at: datetime
    pending_applications: OverviewPendingApplications
    turns: OverviewTurns
    failed_turns: OverviewFailedTurns
    unfinished_deletions: OverviewUnfinishedDeletions
    # The page of the release before reads this, and may be open while the service is updated.
    # Step Z1 of the admin redesign removes it.
    sensitive_events: list[AdminAuditLogEntry] = Field(
        description="Replaced by the Audit log's ``kind=change`` and removed soon: the latest "
        "``SENSITIVE_ACTIONS`` taken by people, newest first."
    )


# Step Z1 of the admin redesign removes this, with its route.
class OverviewTopUsers(BaseModel):
    """The accounts with the most reported tokens over the window, as the Usage page ranks them."""

    since: datetime
    until: datetime
    generated_at: datetime
    summary: AdminUsageAggregate = Field(
        description="Every turn created in the window, as the Usage page's ``summary`` counts it."
    )
    by_user: AdminUsageBreakdown = Field(
        description="The first accounts of the Usage page's ``by_user`` breakdown for the window."
    )
