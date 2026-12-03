"""A request body's time is one UTC instant on every host, or a 422 that says which way to move.

``UtcDatetime`` reads a time without an offset as UTC and holds every time it
accepts in UTC, so what reads the field compares and stores the same instant
whatever this server's time zone, and has nothing left to convert.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import TypeAdapter, ValidationError

from cloud_agent.schemas._datetimes import UtcDatetime

TIME = TypeAdapter(UtcDatetime)
#: What a time after the last instant UTC holds is refused with.
EARLIER = "Value error, Choose an earlier time: this one is later than the server can store."
#: What a time before the first instant UTC holds is refused with.
LATER = "Value error, Choose a later time: this one is earlier than the server can store."


@pytest.mark.parametrize(
    ("given", "held"),
    [
        ("2026-06-01T12:00:00Z", datetime(2026, 6, 1, 12, tzinfo=UTC)),
        ("2026-06-01T12:00:00+05:30", datetime(2026, 6, 1, 6, 30, tzinfo=UTC)),
        (
            datetime(2026, 6, 1, 12, tzinfo=timezone(timedelta(hours=-4))),
            datetime(2026, 6, 1, 16, tzinfo=UTC),
        ),
        # The first and the last instant UTC holds, given with an offset.
        ("0001-01-01T00:01:00+00:01", datetime(1, 1, 1, tzinfo=UTC)),
        (
            "9999-12-31T23:58:59.999999-00:01",
            datetime(9999, 12, 31, 23, 59, 59, 999999, tzinfo=UTC),
        ),
    ],
)
def test_a_time_with_an_offset_is_held_converted_to_utc(given, held) -> None:
    value = TIME.validate_python(given)
    assert value == held
    assert value.tzinfo is UTC


@pytest.mark.parametrize(
    ("given", "held"),
    [
        # Read as New York's local time, this would be 17:00 in UTC,
        ("2026-01-01T12:00:00", datetime(2026, 1, 1, 12, tzinfo=UTC)),
        # and this, in the year 1, by its local mean time, 16:56:02.
        ("0001-01-02T12:00:00", datetime(1, 1, 2, 12, tzinfo=UTC)),
        (datetime(2026, 1, 1, 12), datetime(2026, 1, 1, 12, tzinfo=UTC)),
        # The first and the last instant a datetime holds.
        ("0001-01-01T00:00:00", datetime(1, 1, 1, tzinfo=UTC)),
        (
            "9999-12-31T23:59:59.999999",
            datetime(9999, 12, 31, 23, 59, 59, 999999, tzinfo=UTC),
        ),
    ],
)
def test_a_time_without_an_offset_is_read_as_utc_in_any_server_zone(new_york, given, held) -> None:
    value = TIME.validate_python(given)
    assert value == held
    assert value.tzinfo is UTC


@pytest.mark.parametrize(
    ("given", "refusal"),
    [
        # After the last instant UTC holds.
        ("9999-12-31T23:00:00-05:00", EARLIER),
        ("9999-12-31T23:59:00-00:01", EARLIER),
        (datetime(9999, 12, 31, 23, tzinfo=timezone(timedelta(hours=-5))), EARLIER),
        # Before the first.
        ("0001-01-01T00:30:00+05:00", LATER),
        ("0001-01-01T00:00:59.999999+00:01", LATER),
        (datetime(1, 1, 1, tzinfo=timezone(timedelta(hours=5))), LATER),
    ],
)
def test_a_time_utc_cannot_hold_is_refused_with_which_way_to_move(given, refusal) -> None:
    with pytest.raises(ValidationError) as refused:
        TIME.validate_python(given)
    assert [(error["type"], error["msg"]) for error in refused.value.errors()] == [
        ("value_error", refusal)
    ]
