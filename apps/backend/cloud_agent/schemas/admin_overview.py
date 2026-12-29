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


class OverviewFailedTurns(BaseModel):
    """Turns created in the window that ended failed."""

    count: int
    since: datetime
    until: datetime


class AdminOverview(BaseModel):
    """The admin Overview's counts and its latest sensitive actions."""

    generated_at: datetime
    pending_applications: OverviewPendingApplications
    failed_turns: OverviewFailedTurns
    sensitive_events: list[AdminAuditLogEntry] = Field(
        description="The latest ``SENSITIVE_ACTIONS`` taken by people, newest first."
    )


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
