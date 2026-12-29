"""Cross-task usage aggregation over what each turn's agent reported.

A selection is by job creation time and a day bucket is a UTC creation day. A turn
that reported nothing stays missing, never zero. The provided models' cost
(:class:`AdminUsageProvidedCost`) is the model relay's own record at listed prices,
never derived from the agents' reports.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from cloud_agent.usage.runtime_usage import summarize_runtime_job
from cloud_agent.usage.sums import USAGE_METRICS, UsageSums, UsageUnknownRows

if TYPE_CHECKING:
    from collections.abc import Callable

#: Longest selectable window, in whole days.
MAX_USAGE_WINDOW_DAYS = 90
#: Default window when neither boundary is given.
DEFAULT_USAGE_WINDOW_DAYS = 7
#: Runs read as rows in one batch.
MAX_USAGE_RUNS = 10_000
#: Attempts read as rows in one batch, which is made smaller to stay under it.
MAX_USAGE_ATTEMPTS = 50_000
#: Bytes of the serialized response one selection may return: nothing else bounds
#: a sum of wide counters. The measured worst case was 429 KiB.
MAX_USAGE_RESPONSE_BYTES = 1024 * 1024
#: Groups shown per breakdown before the remainder is combined.
BREAKDOWN_TOP_GROUPS = 20
#: The grouped key of a job whose configured model (or owner) is empty or missing.
UNKNOWN_MODEL_GROUP = None

UsageStatus = Literal["pending", "available", "partial", "unavailable"]
#: An account's own state and its application's, as the People page names them.
AccountStatus = Literal["active", "suspended", "deleted"]
AccountAdmission = Literal["not_applied", "pending", "approved", "rejected", "revoked"]
DayBucket = tuple[datetime, datetime]


_STATUS_ORDER: tuple[UsageStatus, ...] = (
    "available",
    "partial",
    "pending",
    "unavailable",
)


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


class AdminUsageAccount(BaseModel):
    """The two states of an account a user breakdown ranks, as People shows them."""

    model_config = ConfigDict(extra="forbid")

    status: AccountStatus
    admission: AccountAdmission


class AdminUsageDayCost(BaseModel):
    """The provided models' cost of one whole UTC day, up to now for today."""

    model_config = ConfigDict(extra="forbid")

    date: str
    cost_microusd: int = Field(ge=0)
    requests: int = Field(ge=0)
    #: Of ``requests``: recorded at no cost, because no price is known for their model.
    unpriced_requests: int = Field(ge=0)


class AdminUsagePreviousCost(BaseModel):
    """The provided models' cost over as many whole UTC days, ending the day before."""

    model_config = ConfigDict(extra="forbid")

    first_day: date
    last_day: date
    cost_microusd: int = Field(ge=0)
    requests: int = Field(ge=0)
    unpriced_requests: int = Field(ge=0)


class AdminUsageProvidedCost(BaseModel):
    """What the deployment's provided models cost, as the model relay recorded it.

    Whole UTC days, narrowed only by the account and model filters: each request's tokens at

    the model's listed prices then, not the provider's bill. A turn on an owner's own

    connection is billed by that owner's provider and is not in it.
    """

    model_config = ConfigDict(extra="forbid")

    first_day: date
    last_day: date
    cost_microusd: int = Field(ge=0)
    requests: int = Field(ge=0)
    #: Of ``requests``: recorded by estimate, the provider's answer naming no usage.
    estimated_requests: int = Field(ge=0)
    #: Of ``requests``: recorded at no cost, because no price is known for their model. Only the
    #: ones a price can be ruled out for: a model priced since, or taken off its connection, is
    #: not among them.
    unpriced_requests: int = Field(ge=0)
    #: Micro-dollars for each account the user breakdown ranks that the relay recorded, without
    #: one whose requests are all ``unpriced_requests``.
    by_user: dict[str, int] = Field(default_factory=dict)
    #: The same for each model the model breakdown ranks.
    by_model: dict[str, int] = Field(default_factory=dict)
    #: Each day from ``first_day`` to ``last_day``; together they are ``cost_microusd``.
    by_day: list[AdminUsageDayCost] = Field(default_factory=list)
    #: The same filters over the UTC days just before, for the change beside the cost.
    previous: AdminUsagePreviousCost


class AdminUsageResponse(BaseModel):
    """One read view's totals, UTC day buckets and two independent breakdowns."""

    model_config = ConfigDict(extra="forbid")

    # The breakdowns partition the same runs as ``summary``. Adding the user and
    # model breakdowns together would double count every run.
    summary: AdminUsageAggregate
    days: list[AdminUsageDay]
    by_user: AdminUsageBreakdown
    by_model: AdminUsageBreakdown
    #: Each account ``by_user`` ranks; an owner with no local account is absent.
    accounts: dict[str, AdminUsageAccount] = Field(default_factory=dict)
    #: Null while narrowed by agent or repository, which the relay does not record.
    provided_cost: AdminUsageProvidedCost | None = None


def resolve_usage_window(
    *,
    since: datetime | None,
    until: datetime | None,
    now: datetime | None = None,
) -> tuple[datetime, datetime]:
    """Complete and bound a creation-time selection, in UTC.

    ``until`` defaults to ``now`` and ``since`` to seven days before it.

    Raises:
        ValueError: If the window is empty, longer than the allowed span, or

            reaches past the calendar's edges in UTC, itself or with the days
            before it that it is compared with.
    """
    until = until or now or datetime.now(UTC)
    try:
        since = since or until - timedelta(days=DEFAULT_USAGE_WINDOW_DAYS)
        if since.tzinfo is None or until.tzinfo is None:
            raise ValueError("Time window boundaries must include a time zone.")
        since, until = since.astimezone(UTC), until.astimezone(UTC)
    except OverflowError:
        raise ValueError("Use a time window between the years 1 and 9999, in UTC.") from None
    if not since < until:
        raise ValueError("Use a time window whose start is before its end.")
    if until - since > timedelta(days=MAX_USAGE_WINDOW_DAYS):
        raise ValueError(f"Use a time window of at most {MAX_USAGE_WINDOW_DAYS} days.")
    first_day, last_day = window_days(since=since, until=until)
    try:
        days_before(first_day=first_day, last_day=last_day)
    except OverflowError:
        raise ValueError(
            "Use a later time window: it is compared with the days before it."
        ) from None
    return since, until


def window_days(*, since: datetime, until: datetime) -> tuple[date, date]:
    """The first and last UTC day ``[since, until)`` touches, as :func:`day_buckets` has them."""
    return _day_start(since).date(), _day_start(until - timedelta(microseconds=1)).date()


def days_before(*, first_day: date, last_day: date) -> tuple[date, date]:
    """As many UTC days as ``[first_day, last_day]``, ending the day before ``first_day``."""
    count = (last_day - first_day).days + 1
    return first_day - timedelta(days=count), first_day - timedelta(days=1)


def _day_start(value: datetime) -> datetime:
    """The UTC midnight of the creation day, whatever the offset given."""
    return value.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)


def day_buckets(*, since: datetime, until: datetime) -> list[DayBucket]:
    """Every UTC creation day intersecting ``[since, until)``, clipped to it."""
    first = _day_start(since)
    last = _day_start(until - timedelta(microseconds=1))
    buckets: list[DayBucket] = []
    day = first
    # The last day ends at ``until``: the calendar may have no day after it.
    while day < last:
        next_day = day + timedelta(days=1)
        buckets.append((max(day, since), next_day))
        day = next_day
    buckets.append((max(last, since), until))
    return buckets


def day_key(created_at: datetime) -> str:
    """Name the UTC day a run is counted under, from its creation time."""
    return created_at.astimezone(UTC).date().isoformat()


def _sum_known(parts: list[UsageSums]) -> UsageSums | None:
    """Add known values only, leaving each unknown metric unknown."""
    if not parts:
        return None
    known = {
        name: [value for part in parts if (value := getattr(part, name)) is not None]
        for name in USAGE_METRICS
    }
    return UsageSums.model_validate(
        {name: sum(values) if values else None for name, values in known.items()}
    )


def merge_aggregates(parts: list[AdminUsageAggregate]) -> AdminUsageAggregate:
    """Combine aggregates of disjoint cohorts into the aggregate of their union, exactly."""
    merged = AdminUsageAggregate(run_count=0)
    for part in parts:
        merged.run_count += part.run_count
        merged.active_runs += part.active_runs
        for status, count in part.status_counts.items():
            merged.status_counts[status] += count
    merged.totals = _sum_known([part.totals for part in parts if part.totals is not None])
    unknown = [part.unknown_rows for part in parts if part.unknown_rows is not None]
    if unknown:
        merged.unknown_rows = UsageUnknownRows.model_validate(
            {name: sum(getattr(row, name) for row in unknown) for name in USAGE_METRICS}
        )
    return merged


#: One job and its usage, reduced once and added to any number of cohorts.
Prepared = tuple[dict[str, Any], AdminUsageAggregate]


def prepare_jobs(rows: list[dict[str, Any]], *, terminal_states: tuple[str, ...]) -> list[Prepared]:
    """Reduce each job's usage once, for reuse by every reduction."""
    prepared: list[Prepared] = []
    for row in rows:
        terminal = row.get("state") in terminal_states
        reported = summarize_runtime_job(row, terminal=terminal)
        usage = AdminUsageAggregate(
            run_count=1,
            active_runs=int(not terminal),
            totals=reported.totals,
            unknown_rows=reported.unknown_rows,
        )
        usage.status_counts[reported.status] = 1
        prepared.append((row, usage))
    return prepared


def _key_order(key: str | None) -> tuple[int, bytes]:
    """Order groups by their complete key, with an unknown key last."""
    return (1, b"") if key is None else (0, key.encode("utf-8"))


def _volume_order(usage: AdminUsageAggregate) -> int:
    """Reported tokens in and out: the only volume every source shares."""
    totals = usage.totals
    return 0 if totals is None else (totals.tokens_in or 0) + (totals.tokens_out or 0)


def _ranked(groups: dict[str | None, AdminUsageAggregate]) -> list[AdminUsageGroup]:
    """Sort groups by reported tokens descending; a group with none ranks last."""
    ranked = sorted(
        groups.items(),
        key=lambda item: (
            item[1].totals is None,
            -_volume_order(item[1]),
            _key_order(item[0]),
        ),
    )
    return [AdminUsageGroup(key=key, usage=usage) for key, usage in ranked]


def ranked_breakdown(
    groups: dict[str | None, AdminUsageAggregate], *, top: int = BREAKDOWN_TOP_GROUPS
) -> AdminUsageBreakdown:
    """The ``top`` groups by reported tokens, and the rest merged into one."""
    ranked = _ranked(groups)
    rest = [group.usage for group in ranked[top:]]
    return AdminUsageBreakdown(
        group_count=len(groups),
        groups=ranked[:top],
        other=AdminUsageGroup(key=None, usage=merge_aggregates(rest)) if rest else None,
    )


def grouped_aggregates(
    prepared: list[Prepared], key: Callable[[dict[str, Any]], Any]
) -> dict[Any, AdminUsageAggregate]:
    """Aggregate prepared jobs per ``key(row)``."""
    cohorts: dict[Any, list[AdminUsageAggregate]] = {}
    for row, usage in prepared:
        cohorts.setdefault(key(row), []).append(usage)
    return {name: merge_aggregates(group) for name, group in cohorts.items()}


def days_breakdown(
    by_day: dict[str, AdminUsageAggregate], *, buckets: list[DayBucket]
) -> list[AdminUsageDay]:
    """The aggregates of :func:`day_key` days in calendar order, keeping empty days visible."""
    return [
        AdminUsageDay(
            date=day_key(start),
            since=start,
            until=end,
            usage=by_day.get(day_key(start)) or AdminUsageAggregate(run_count=0),
        )
        for start, end in buckets
    ]
