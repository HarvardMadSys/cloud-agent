"""The time a request body carries, held as one instant in UTC."""

from __future__ import annotations

from datetime import MAXYEAR, UTC, datetime
from typing import Annotated

from pydantic import AfterValidator, AwareDatetime

_TOO_LATE = "Choose an earlier time: this one is later than the server can store."
_TOO_EARLY = "Choose a later time: this one is earlier than the server can store."


def _in_utc(value: datetime) -> datetime:
    """Read a time without an offset as UTC, and convert or refuse one with an offset.

    Only one on the first or last day a ``datetime`` holds can fail to convert.
    """
    if value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    try:
        return value.astimezone(UTC)
    except OverflowError:
        raise ValueError(_TOO_LATE if value.year == MAXYEAR else _TOO_EARLY) from None


#: Held converted, so no reader meets a time without an offset, which the store's encoder
#: would read in this server's zone.
UtcDatetime = Annotated[datetime, AfterValidator(_in_utc)]

#: The same for a time that has to come with its offset.
AwareUtcDatetime = Annotated[AwareDatetime, AfterValidator(_in_utc)]
