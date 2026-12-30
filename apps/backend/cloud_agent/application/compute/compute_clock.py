"""The clock the compute workflows read, and how they read a stored time."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any


def now() -> datetime:
    """The current time, in UTC."""
    return datetime.now(UTC)


def moment(value: Any) -> datetime | None:
    """A stored time as a ``datetime``: ``None`` stays ``None``, text is ISO 8601."""
    if value is None:
        return None
    return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
