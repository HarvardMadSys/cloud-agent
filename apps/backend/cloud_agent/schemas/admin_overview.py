"""The admin Overview's response: what no other admin read gives in one request."""

from __future__ import annotations

from datetime import datetime  # noqa: TC003 — Pydantic resolves annotations at runtime.

from pydantic import BaseModel, Field

from cloud_agent.schemas.audit import AdminAuditLogEntry  # noqa: TC001 — resolved at runtime.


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
        description=(
            "The latest actions in ``cloud_agent.domain.audit.SENSITIVE_ACTIONS`` taken by "
            "people (administrators and break-glass access), newest first."
        )
    )
