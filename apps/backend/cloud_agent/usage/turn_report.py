"""What a turn's agent reported about its own model calls, each counted once."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from cloud_agent.domain.attempt_totals import (
    TokenCounts,  # noqa: TC001 — Pydantic resolves this at runtime.
)
from cloud_agent_shared.model_connections import is_operator_connection_id

UsageSource = Literal["personal", "provided"]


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


def usage_source(connection_id: object) -> UsageSource | None:
    """Whose connection a turn named: ``None`` for a turn that named none."""
    if not connection_id:
        return None
    return "provided" if is_operator_connection_id(connection_id) else "personal"
