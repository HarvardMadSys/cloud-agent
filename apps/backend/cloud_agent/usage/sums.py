"""The token metrics usage totals share, and their sums."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, NonNegativeInt

USAGE_METRICS = ("tokens_in", "tokens_out", "cache_read", "cache_write", "reasoning")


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
