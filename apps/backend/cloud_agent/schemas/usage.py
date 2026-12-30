"""What the agent of one turn reported about its use of models."""

from __future__ import annotations

from pydantic import BaseModel, Field

from cloud_agent.domain.attempt_totals import (
    TokenCounts,  # noqa: TC001 — Pydantic resolves this at runtime.
)
from cloud_agent.domain.usage_sums import (
    UsageSource,  # noqa: TC001 — Pydantic resolves this at runtime.
)


class JobUsageResponse(BaseModel):
    """What one owner's run reported about its model use."""

    runtime: TokenCounts
    #: The owner's own connection (``personal``) or one the deployment pays for.
    source: UsageSource | None = None
    version: str | None = Field(
        default=None,
        description=(
            "Orders two reads of one job's usage, asked for or pushed: the one whose "
            "version compares greater as a string saw everything the other did. Opaque."
        ),
    )
