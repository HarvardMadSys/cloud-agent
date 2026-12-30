"""What usage adds up to: the token metrics it is told in, and the sums of many turns, by group and day."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime  # noqa: TC003 — Pydantic resolves annotations at runtime.
from typing import TYPE_CHECKING, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

USAGE_METRICS: Final = ("tokens_in", "tokens_out", "cache_read", "cache_write", "reasoning")

#: What a chart of usage has one bar for.
BucketSize = Literal["day", "week", "month"]
#: Whose connection a turn used: its owner's (``personal``), or one the deployment pays for.
UsageSource = Literal["personal", "provided"]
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


class AdminUsageGroup(BaseModel):
    """One breakdown row; its key is the complete stored identity."""

    model_config = ConfigDict(extra="forbid")

    key: str | None = None
    usage: AdminUsageAggregate


class AdminUsageBreakdown(BaseModel):
    """The largest groups by reported tokens and the remainder as one row."""

    model_config = ConfigDict(extra="forbid")

    group_count: int = Field(ge=0)
    groups: list[AdminUsageGroup]
    other: AdminUsageGroup | None = None


class AdminUsageDay(BaseModel):
    """One UTC creation day, clipped to the selected window.

    A run counts here in full by its creation time, whenever its usage happened.
    """

    model_config = ConfigDict(extra="forbid")

    date: str
    since: datetime
    until: datetime
    usage: AdminUsageAggregate


class UsageQueryUnavailable(Exception):
    """The usage could not be read in time."""


#: What usage can be summed by. ``bucket`` is the UTC day, week or month a turn was created in, and
#: its first day names it.
UsageKey = Literal["user_id", "model", "bucket", "thread_id"]


@dataclass(frozen=True, slots=True, kw_only=True)
class UsageSelection:
    """The turns created in ``[since, until)`` that match every filter given."""

    since: datetime
    until: datetime
    user_id: str | None = None
    model: str | None = None
    runtime: str | None = None
    repo: str | None = None
    thread_ids: Sequence[str] | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class SummedUsage:
    """The usage of a selection, every turn counted once in all and once by each key asked for."""

    total: AdminUsageAggregate
    #: A key without turns is absent. None is the key of turns that have none.
    by: Mapping[UsageKey, Mapping[str | None, AdminUsageAggregate]]
