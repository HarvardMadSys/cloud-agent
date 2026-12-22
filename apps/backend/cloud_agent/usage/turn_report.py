"""A job's usage: what its agent reported about its own model calls, each counted once."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field

from cloud_agent.domain.thread_stats import (
    rollup_normalized_input_tokens,
    rollup_token_totals,
)
from cloud_agent_shared.model_connections import is_operator_connection_id

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cloud_agent.domain.thread_stats import AttemptStatsRollup


class RuntimeUsage(BaseModel):
    """The agent's own token report for one job; ``None`` is unknown, never zero."""

    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None
    reasoning_tokens: int | None = None
    normalized_input_tokens: int | None = None


class JobUsageResponse(BaseModel):
    """What one owner's run reported about its model use."""

    runtime: RuntimeUsage
    #: The owner's own connection (``personal``) or one the deployment pays for.
    source: Literal["personal", "provided"] | None = None
    version: str | None = Field(
        default=None,
        description=(
            "Orders two reads of one job's usage, asked for or pushed: the one whose "
            "version compares greater as a string saw everything the other did. Opaque."
        ),
    )


def summarize_job_rollups(
    *,
    rollups: Sequence[AttemptStatsRollup],
    runtime: str | None,
    source: Literal["personal", "provided"] | None = None,
) -> JobUsageResponse:
    """One accounting definition for owner and admin reads of a turn."""
    return JobUsageResponse(
        runtime=RuntimeUsage.model_validate(
            {
                **rollup_token_totals(rollups),
                "normalized_input_tokens": rollup_normalized_input_tokens(
                    runtime=runtime, rollups=rollups
                ),
            }
        ),
        source=source,
    )


def usage_source(connection_id: object) -> Literal["personal", "provided"] | None:
    """Whose connection a turn named: ``None`` for a turn that named none."""
    if not connection_id:
        return None
    return "provided" if is_operator_connection_id(connection_id) else "personal"
