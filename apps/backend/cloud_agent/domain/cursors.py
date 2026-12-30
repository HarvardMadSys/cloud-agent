"""Opaque pagination cursors, refused unless their scope matches the request's filters."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
from bisect import bisect_right
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Annotated, Any, TypeVar

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError

from cloud_agent_shared.storable_fields import BIGINT_MAX, BIGINT_MIN

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

_Cursor = TypeVar("_Cursor", bound=BaseModel)
_Item = TypeVar("_Item")

#: The longest cursor that holds a :data:`DatabaseSnapshot`, which lists transactions.
LONGEST_SNAPSHOT_CURSOR = 32768


def _valid_snapshot(value: str) -> str:
    lower, upper, active = value.split(":")
    xmin, xmax = int(lower), int(upper)
    xip = [int(item) for item in active.split(",")] if active else []
    if not 0 < xmin <= xmax < 2**64:
        raise ValueError("Invalid transaction range.")
    if xip != sorted(set(xip)) or any(not xmin <= xid < xmax for xid in xip):
        raise ValueError("Invalid in-progress transactions.")
    return value


#: A PostgreSQL snapshot in a cursor, refused here when PostgreSQL could not parse it.
DatabaseSnapshot = Annotated[
    str,
    Field(max_length=8192, pattern=r"^[0-9]+:[0-9]+:([0-9]+(,[0-9]+)*)?$"),
    AfterValidator(_valid_snapshot),
]


def cursor_scope(values: Any) -> str:
    """Bind an opaque cursor to the same query; this is not authentication."""
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def encode_cursor(cursor: BaseModel) -> str:
    """Encode a small, versioned cursor without exposing arbitrary SQL values."""
    return base64.urlsafe_b64encode(cursor.model_dump_json().encode()).decode().rstrip("=")


def refuse_unstorable_values(cursor: BaseModel) -> None:
    """Raise ``ValueError`` for a value no query can take.

    That is a time without a zone or one UTC cannot hold, a number past a ``bigint``, or text with NUL.
    """
    for _, value in cursor:
        if isinstance(value, int) and not BIGINT_MIN <= value <= BIGINT_MAX:
            raise ValueError("Invalid cursor number.")
        if isinstance(value, str) and "\x00" in value:
            raise ValueError("Invalid cursor text.")
        if isinstance(value, datetime):
            if value.tzinfo is None:
                raise ValueError("Invalid cursor time.")
            try:
                value.astimezone(UTC)
            except OverflowError:
                raise ValueError("Invalid cursor time.") from None


def decode_cursor(
    cursor: str | None, schema: type[_Cursor], scope: str, *, longest: int = 2048
) -> _Cursor | None:
    """Reject malformed, oversized or filter-mismatched cursors before SQL."""
    if cursor is None:
        return None
    try:
        if not cursor or len(cursor) > longest:
            raise ValueError
        raw = base64.b64decode(cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True)
        parsed = schema.model_validate_json(raw)
        if getattr(parsed, "scope", None) != scope:
            raise ValueError
        refuse_unstorable_values(parsed)
        return parsed
    except (ValueError, binascii.Error, ValidationError):
        raise ValueError("Invalid pagination cursor for these filters.") from None


class PlaceCursor(BaseModel):
    """Where a page of a list that is sorted in memory ended."""

    model_config = ConfigDict(extra="forbid")

    scope: str
    place: tuple[int | str, ...]


def page_of(
    items: Iterable[_Item],
    *,
    place: Callable[[_Item], tuple[int | str, ...]],
    cursor: str | None,
    limit: int,
    scope: str,
) -> tuple[list[_Item], str | None]:
    """The items after ``cursor`` in the order of ``place``, and the cursor of the next page.

    Every item needs a place of its own. The page goes on from there when items were added.

    Raises:
        ValueError: the cursor is malformed or belongs to another list.
    """
    ordered = sorted(items, key=place)
    after = decode_cursor(cursor, PlaceCursor, scope)
    start = 0
    if after is not None:
        try:
            start = bisect_right(ordered, after.place, key=place)
        except TypeError:
            # A number stands where this list has a text.
            raise ValueError("Invalid pagination cursor for these filters.") from None
    page = ordered[start : start + limit]
    more = start + limit < len(ordered)
    return page, encode_cursor(PlaceCursor(scope=scope, place=place(page[-1]))) if more else None
