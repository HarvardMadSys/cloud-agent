"""The time a request body carries, held as one instant in UTC."""

from __future__ import annotations

from datetime import MAXYEAR, UTC, datetime
from typing import Annotated

from pydantic import AfterValidator

#: Why a time later than the last instant UTC holds is refused.
_TOO_LATE = "Choose an earlier time: this one is later than the server can store."
#: Why a time earlier than the first instant UTC holds is refused.
_TOO_EARLY = "Choose a later time: this one is earlier than the server can store."


def _in_utc(value: datetime) -> datetime:
    """Read a time without an offset as UTC, convert one with an offset, or refuse it.

    Read as this server's local time, a time without an offset would name an
    instant that depends on the host's time zone (in the year 1, on its local
    mean time), so it is read as UTC, the zone the web client writes every
    time in. An offset is less than a day, so only a time with one on the
    first or the last day a ``datetime`` holds can fail to convert: before
    the year 1 in UTC, or after the year 9999. Its year says which.
    """
    if value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    try:
        return value.astimezone(UTC)
    except OverflowError:
        raise ValueError(_TOO_LATE if value.year == MAXYEAR else _TOO_EARLY) from None


#: A request body's time, held as an instant in UTC, or a 422 that says which way to move.
#:
#: Held converted rather than as given: what reads such a field compares it as
#: an instant and stores it in a ``timestamptz``, which keeps no offset, so the
#: offset given is never read. The conversion, the one step that can fail, fails
#: here as a validation error, and leaves a reader nothing to convert, least of
#: all a time without an offset, which the store's encoder reads in this
#: server's zone.
UtcDatetime = Annotated[datetime, AfterValidator(_in_utc)]
