"""What usage adds up to: the token metrics it is told in, and the sums of many turns."""

from __future__ import annotations

from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt

USAGE_METRICS: Final = ("tokens_in", "tokens_out", "cache_read", "cache_write", "reasoning")

#: What a chart of usage has one bar for.
BucketSize = Literal["day", "week", "month"]
UsageStatus = Literal["pending", "available", "partial", "unavailable"]
_STATUS_ORDER: Final[tuple[UsageStatus, ...]] = ("available", "partial", "pending", "unavailable")


class _UsageModel(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class UsageSums(_UsageModel):
    """Known metric sums over many turns; a metric no turn reported stays null."""

    tokens_in: NonNegativeInt | None
    tokens_out: NonNegativeInt | None
    cache_read: NonNegativeInt | None
    cache_write: NonNegativeInt | None
    reasoning: NonNegativeInt | None


class UsageUnknownRows(_UsageModel):
    """How many reporting rows lack each metric; never a fabricated zero."""

    tokens_in: NonNegativeInt
    tokens_out: NonNegativeInt
    cache_read: NonNegativeInt
    cache_write: NonNegativeInt
    reasoning: NonNegativeInt


class AdminUsageAggregate(BaseModel):
    """Counts, sums and coverage for one cohort of runs and its executions."""

    model_config = ConfigDict(extra="forbid")

    run_count: int = Field(ge=0)
    totals: UsageSums | None = None
    unknown_rows: UsageUnknownRows | None = None
    status_counts: dict[UsageStatus, int] = Field(
        default_factory=lambda: dict.fromkeys(_STATUS_ORDER, 0)
    )
    active_runs: int = Field(default=0, ge=0)
