"""The Usage page's state names, limits, sample intervals and windows."""

from datetime import UTC, date, datetime, timedelta, timezone
from itertools import pairwise

import pytest

from cloud_agent.usage.owner_usage import (
    MAX_SAMPLE_GAP_SECONDS,
    container_state,
    cpu_limit_cores,
    measured_interval,
    memory_limit_bytes,
    utc_day_shares,
)
from cloud_agent.usage.usage_range import bucket_size, buckets, resolve_range

NOW = datetime(2026, 10, 15, 13, 30, tzinfo=UTC)
MIDNIGHT = datetime(2026, 10, 15, tzinfo=UTC)


@pytest.mark.parametrize(
    ("state", "deletion_state", "expected"),
    [
        ("running", "none", "running"),
        ("cold", "none", "stored"),
        ("stopped", "archived", "deleting"),
        ("stopped", "failed", "stopped"),
        ("a-state-added-later", "none", "unavailable"),
    ],
)
def test_every_stored_state_reads_as_one_owner_state(state, deletion_state, expected):
    assert container_state(state, deletion_state) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("4G", 4 * 1024**3),
        ("4gb", 4 * 1024**3),
        ("1.5g", int(1.5 * 1024**3)),
        ("1048576", 1024**2),
        ("0", None),
        ("four gigabytes", None),
    ],
)
def test_docker_memory_limits_read_in_binary_units(value, expected):
    assert memory_limit_bytes(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [("1.5", 1.5), (" 4 ", 4.0), ("0", None), ("nan", None), ("", None)],
)
def test_cpu_limits_are_positive_core_counts(value, expected):
    assert cpu_limit_cores(value) == expected


def test_a_sample_stands_for_the_gap_since_the_previous_one():
    """Hosts report every other 15-second sample, so the gap is about 30 seconds."""
    assert (
        measured_interval(
            sampled_at=NOW,
            previous_sampled_at=NOW - timedelta(seconds=30),
            cpu_window_seconds=15.0,
        )
        == 30.0
    )


@pytest.mark.parametrize(
    ("previous", "window", "expected"),
    [
        # A container's first sample after it starts: only its own window.
        (None, None, 0.0),
        # Lost reports: the gap is not assumed to be continuous use.
        (NOW - timedelta(seconds=MAX_SAMPLE_GAP_SECONDS + 1), 15.0, 15.0),
        (NOW - timedelta(hours=2), 300.0, MAX_SAMPLE_GAP_SECONDS),
        # A clock that went backwards proves nothing about the gap either.
        (NOW + timedelta(seconds=5), 15.0, 15.0),
    ],
)
def test_a_sample_without_a_usable_gap_stands_for_its_own_window(previous, window, expected):
    assert (
        measured_interval(sampled_at=NOW, previous_sampled_at=previous, cpu_window_seconds=window)
        == expected
    )


@pytest.mark.parametrize(
    ("ended_at", "seconds", "expected"),
    [
        # Ten seconds after midnight: the other twenty were used the day before.
        (
            MIDNIGHT + timedelta(seconds=10),
            30.0,
            [(date(2026, 10, 14), 20.0), (date(2026, 10, 15), 10.0)],
        ),
        # The same moment on another clock is split at the same UTC midnight.
        (
            datetime(2026, 10, 15, 8, 0, 10, tzinfo=timezone(timedelta(hours=8))),
            30.0,
            [(date(2026, 10, 14), 20.0), (date(2026, 10, 15), 10.0)],
        ),
        # Taken exactly at midnight, it stands for the end of the day before.
        (MIDNIGHT, 30.0, [(date(2026, 10, 14), 30.0)]),
        # Beginning exactly at midnight, it is all the new day's.
        (
            MIDNIGHT + timedelta(seconds=MAX_SAMPLE_GAP_SECONDS),
            MAX_SAMPLE_GAP_SECONDS,
            [(date(2026, 10, 15), MAX_SAMPLE_GAP_SECONDS)],
        ),
        (NOW, 0.0, []),
    ],
)
def test_the_time_a_sample_stands_for_is_split_at_utc_midnight(ended_at, seconds, expected):
    assert utc_day_shares(ended_at=ended_at, seconds=seconds) == expected


def test_presets_and_buckets():
    now = datetime(2026, 10, 29, 15, 4, tzinfo=UTC)
    today = resolve_range("today", first_record_at=None, now=now)
    assert today.since == datetime(2026, 10, 29, tzinfo=UTC) and today.until == now
    week = resolve_range("7d", first_record_at=None, now=now)
    assert week.since == datetime(2026, 10, 23, tzinfo=UTC)
    month = resolve_range("30d", first_record_at=None, now=now)
    assert len(buckets(month.since, month.until, month.bucket)) == 30
    long_ago = datetime(2019, 2, 3, 4, 5, tzinfo=UTC)
    every = resolve_range("all", first_record_at=long_ago, now=now)
    assert every.since == datetime(2019, 2, 3, tzinfo=UTC) and every.bucket == "month"
    spans = buckets(every.since, every.until, every.bucket)
    assert spans[0][0] == every.since and spans[-1][1] == now
    assert all(a[1] == b[0] for a, b in pairwise(spans))
    assert bucket_size(now - timedelta(days=91), now) == "day"
    assert bucket_size(now - timedelta(days=200), now) == "week"
    # A future first record (clock skew) never starts the range after today.
    assert (
        resolve_range("all", first_record_at=now + timedelta(days=2), now=now).since == today.since
    )
