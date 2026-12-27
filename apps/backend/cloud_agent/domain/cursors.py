"""Opaque pagination cursors, refused unless their scope matches the request's filters."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
from datetime import UTC, datetime
from typing import Annotated, Any, TypeVar

from pydantic import AfterValidator, BaseModel, Field, ValidationError

from cloud_agent_shared.storable_fields import BIGINT_MAX, BIGINT_MIN

_Cursor = TypeVar("_Cursor", bound=BaseModel)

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
