"""The time ranges an owner's Usage page offers, and the buckets they are drawn in.

Ranges are whole UTC calendar days up to now. ``all`` starts at the day of the owner's
earliest retained record and is never narrowed. The bars are chosen here, so the browser
never merges or sums them.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from typing import Literal

from pydantic import BaseModel, ConfigDict

from cloud_agent.domain.usage_sums import BucketSize  # noqa: TC001 — Pydantic resolves it.

RangePreset = Literal["today", "7d", "30d", "all"]

_PRESET_DAYS: dict[str, int] = {"today": 1, "7d": 7, "30d": 30}
#: The most bars drawn per day; then per ISO week, then per month.
MAX_DAY_BUCKETS = 92
MAX_WEEK_BUCKETS = 156

Bucket = tuple[datetime, datetime]


class UsageRange(BaseModel):
    """The interval one read covers."""

    model_config = ConfigDict(extra="forbid")

    preset: RangePreset
    since: datetime
    until: datetime
    bucket: BucketSize
    first_record_at: datetime | None = None


def _midnight(value: datetime) -> datetime:
    return value.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)


def bucket_size(since: datetime, until: datetime) -> BucketSize:
    """The coarsest bar a range needs to stay readable and its response bounded."""
    days = (_midnight(until - timedelta(microseconds=1)) - _midnight(since)).days + 1
    if days <= MAX_DAY_BUCKETS:
        return "day"
    if days <= MAX_WEEK_BUCKETS * 7:
        return "week"
    return "month"


def bucket_start(value: datetime, size: BucketSize) -> datetime:
    """The start of the bucket an instant falls in."""
    day = _midnight(value)
    if size == "week":
        return day - timedelta(days=day.weekday())
    if size == "month":
        return day.replace(day=1)
    return day


def _next_start(start: datetime, size: BucketSize) -> datetime:
    if size == "day":
        return start + timedelta(days=1)
    if size == "week":
        return start + timedelta(days=7)
    year, month = (start.year + 1, 1) if start.month == 12 else (start.year, start.month + 1)
    return start.replace(year=year, month=month)


def buckets(since: datetime, until: datetime, size: BucketSize) -> list[Bucket]:
    """Every bucket intersecting ``[since, until)``, clipped to it."""
    last = bucket_start(until - timedelta(microseconds=1), size)
    starts = [bucket_start(since, size)]
    # Never past the last one: the calendar may have no day after it.
    while starts[-1] < last:
        starts.append(_next_start(starts[-1], size))
    return list(pairwise([since, *starts[1:], until]))


def bucket_key(value: datetime, size: BucketSize) -> str:
    """Name the bucket a run created at ``value`` is counted in."""
    return bucket_start(value, size).date().isoformat()


def resolve_range(
    preset: RangePreset,
    *,
    first_record_at: datetime | None,
    now: datetime | None = None,
) -> UsageRange:
    """Resolve a preset against now and, for ``all``, the owner's first record."""
    until = (now or datetime.now(UTC)).astimezone(UTC)
    today = _midnight(until)
    first = first_record_at.astimezone(UTC) if first_record_at is not None else None
    if preset == "all":
        since = min(_midnight(first), today) if first is not None else today
    else:
        since = today - timedelta(days=_PRESET_DAYS[preset] - 1)
    return UsageRange(
        preset=preset,
        since=since,
        until=until,
        bucket=bucket_size(since, until),
        first_record_at=first if preset == "all" else None,
    )


def bucket_dates(spans: list[Bucket]) -> list[tuple[date, date]]:
    """Each bucket's first day and the day after its last, for day-keyed tables."""
    result = []
    for start, end in spans:
        last = _midnight(end - timedelta(microseconds=1))
        result.append((_midnight(start).date(), last.date() + timedelta(days=1)))
    return result
