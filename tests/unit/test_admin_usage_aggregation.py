"""The Usage pages' groups, days and windows, over sums that were read."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest
from tests.support.usage import reported_run

from cloud_agent.domain.usage_sums import (
    USAGE_METRICS,
    AdminUsageAggregate,
    UsageSums,
    UsageUnknownRows,
)
from cloud_agent.usage.admin_usage import (
    BREAKDOWN_TOP_GROUPS,
    MAX_USAGE_WINDOW_DAYS,
    bucket_days,
    ranked_breakdown,
    resolve_usage_window,
)
from cloud_agent.usage.usage_range import bucket_key, buckets

SILENT = AdminUsageAggregate(run_count=1, active_runs=1, status_counts={"pending": 1})


def timezone_offset(hours: int) -> timezone:
    """An explicit offset, so equivalent local boundaries select the same days."""
    return timezone(timedelta(hours=hours))


def test_day_buckets_cover_every_intersecting_utc_day_without_overlap():
    since = datetime(2026, 9, 9, 23, 59, tzinfo=UTC)
    until = datetime(2026, 9, 11, 0, 30, tzinfo=UTC)
    days = buckets(since, until, "day")
    # The first and last buckets return the intersection, never a day outside
    # the selection the administrator asked for.
    assert days == [
        (since, datetime(2026, 9, 10, tzinfo=UTC)),
        (datetime(2026, 9, 10, tzinfo=UTC), datetime(2026, 9, 11, tzinfo=UTC)),
        (datetime(2026, 9, 11, tzinfo=UTC), until),
    ]
    assert [bucket_key(start, "day") for start, _ in days] == [
        "2026-09-09",
        "2026-09-10",
        "2026-09-11",
    ]


def test_day_buckets_end_on_the_calendars_last_day():
    since = datetime(9999, 12, 30, 12, tzinfo=UTC)
    until = datetime(9999, 12, 31, 23, 59, 59, tzinfo=UTC)
    assert buckets(since, until, "day") == [
        (since, datetime(9999, 12, 31, tzinfo=UTC)),
        (datetime(9999, 12, 31, tzinfo=UTC), until),
    ]


def test_an_equivalent_offset_has_the_same_days():
    utc = buckets(datetime(2026, 9, 10, tzinfo=UTC), datetime(2026, 9, 12, tzinfo=UTC), "day")
    offset = buckets(
        datetime(2026, 9, 10, 9, tzinfo=timezone_offset(9)),
        datetime(2026, 9, 12, 9, tzinfo=timezone_offset(9)),
        "day",
    )
    assert offset == utc
    assert [bucket_key(start, "day") for start, _ in offset] == ["2026-09-10", "2026-09-11"]


def test_a_day_without_runs_stays_with_no_totals():
    usage = {"2026-09-10": reported_run(tokens_out=10), "2026-09-12": reported_run(tokens_out=5)}
    spans = buckets(datetime(2026, 9, 10, tzinfo=UTC), datetime(2026, 9, 13, tzinfo=UTC), "day")
    first, empty, last = bucket_days(usage, spans)
    assert (first.date, first.usage) == ("2026-09-10", usage["2026-09-10"])
    assert (empty.date, empty.usage) == ("2026-09-11", AdminUsageAggregate(run_count=0))
    assert (last.date, last.usage, last.until) == (
        "2026-09-12",
        usage["2026-09-12"],
        datetime(2026, 9, 13, tzinfo=UTC),
    )


def test_a_week_is_named_by_its_monday_though_the_range_starts_later():
    since, until = datetime(2026, 9, 10, tzinfo=UTC), datetime(2026, 9, 15, tzinfo=UTC)
    usage = {"2026-09-07": reported_run(tokens_out=10), "2026-09-14": reported_run(tokens_out=5)}
    days = bucket_days(usage, buckets(since, until, "week"), "week")
    assert [(day.date, day.since, day.usage.run_count) for day in days] == [
        ("2026-09-07", since, 1),
        ("2026-09-14", datetime(2026, 9, 14, tzinfo=UTC), 1),
    ]


def test_groups_rank_by_reported_tokens_and_unreported_ranks_last():
    groups = ranked_breakdown(
        {
            "light": reported_run(tokens_out=1),
            "unreported": SILENT,
            "heavy": reported_run(tokens_in=150, tokens_out=50),
            "no input told": reported_run(tokens_out=100, cache_read=900),
            None: reported_run(tokens_out=0),
        }
    )
    ranked = [group.key for group in groups.groups]
    assert ranked == ["heavy", "no input told", "light", None, "unreported"]
    assert groups.groups[-1].usage == SILENT
    assert (groups.group_count, groups.other) == (5, None)


def test_equal_volumes_tie_break_on_the_whole_key_in_utf8_order():
    long_key = "owner-" + "x" * 300
    shared_prefix = long_key[:260]
    even = dict.fromkeys(["zeta", None, "alpha", "Ünicode"], reported_run(tokens_out=50))
    # A full key is never truncated into another group.
    small = dict.fromkeys([long_key, shared_prefix], reported_run(tokens_out=1))
    groups = ranked_breakdown(even | small)
    # UTF-8 byte order puts ASCII before multi-byte keys, whatever the database
    # collation would have done with the same strings.
    assert [group.key for group in groups.groups] == [
        "alpha",
        "zeta",
        "Ünicode",
        None,
        shared_prefix,
        long_key,
    ]


def test_more_than_twenty_groups_are_ranked_and_the_remainder_is_aggregated():
    usage = {
        f"owner-{index:03d}": reported_run(tokens_out=index)
        for index in range(1, BREAKDOWN_TOP_GROUPS + 5)
    }
    groups = ranked_breakdown({**usage, "silent": SILENT})
    assert groups.group_count == BREAKDOWN_TOP_GROUPS + 5
    assert len(groups.groups) == BREAKDOWN_TOP_GROUPS
    assert groups.groups[0].key == f"owner-{BREAKDOWN_TOP_GROUPS + 4:03d}"
    assert groups.other is not None and groups.other.key is None
    assert groups.other.usage == AdminUsageAggregate(
        run_count=5,
        active_runs=1,
        totals=UsageSums(**dict.fromkeys(USAGE_METRICS) | {"tokens_out": 1 + 2 + 3 + 4}),
        # A metric that no run told stays unknown, with each report that lacked it.
        unknown_rows=UsageUnknownRows(**dict.fromkeys(USAGE_METRICS, 4) | {"tokens_out": 0}),
        status_counts={"available": 4, "partial": 0, "pending": 1, "unavailable": 0},
    )


def test_no_groups_are_an_empty_breakdown():
    groups = ranked_breakdown({})
    assert (groups.group_count, groups.groups, groups.other) == (0, [], None)


def test_resolve_usage_window_defaults_bounds_and_rejects_bad_windows():
    now = datetime(2026, 9, 10, 12, tzinfo=UTC)
    since, until = resolve_usage_window(since=None, until=None, now=now)
    assert until == now
    assert since == now - timedelta(days=7)
    since, until = resolve_usage_window(since=None, until=now, now=None)
    assert since == now - timedelta(days=7)

    offset = timezone_offset(9)
    since, until = resolve_usage_window(
        since=datetime(2026, 9, 10, 9, tzinfo=offset), until=datetime(2026, 9, 11, 9, tzinfo=offset)
    )
    assert since == datetime(2026, 9, 10, tzinfo=UTC)
    assert until == datetime(2026, 9, 11, tzinfo=UTC)

    for bad in (
        (datetime(2026, 9, 10, tzinfo=UTC), datetime(2026, 9, 10, tzinfo=UTC)),
        (datetime(2026, 9, 11, tzinfo=UTC), datetime(2026, 9, 10, tzinfo=UTC)),
        (
            datetime(2026, 9, 1, tzinfo=UTC),
            datetime(2026, 9, 1, tzinfo=UTC) + timedelta(days=MAX_USAGE_WINDOW_DAYS + 1),
        ),
        # Past the calendar's edges in UTC: no default week before the year 1,
        # no UTC instant for a boundary whose offset crosses an edge.
        (None, datetime(1, 1, 3, tzinfo=UTC)),
        # Nor days before the first to compare a window with.
        (datetime(1, 1, 1, tzinfo=UTC), datetime(1, 1, 3, tzinfo=UTC)),
        (datetime(1, 1, 1, tzinfo=timezone_offset(1)), datetime(1, 1, 2, tzinfo=UTC)),
        (
            datetime(9999, 12, 31, tzinfo=UTC),
            datetime(9999, 12, 31, 23, tzinfo=timezone_offset(-5)),
        ),
    ):
        with pytest.raises(ValueError):
            resolve_usage_window(since=bad[0], until=bad[1])
