"""What Postgres refuses to store, for a fake that keeps what a server or a sandbox sent."""

from __future__ import annotations

import json
from typing import Any

import asyncpg

from cloud_agent_shared.storable_text import is_storable_json


def refuse_unstorable(value: Any) -> None:
    """Raise as a ``text`` or ``jsonb`` column does: for NUL, a surrogate, NaN or infinity."""
    if not is_storable_json(value):
        raise asyncpg.DataError("unsupported Unicode escape sequence")
    try:
        json.dumps(value, allow_nan=False)
    except ValueError as exc:
        raise asyncpg.DataError("invalid input syntax for type json") from exc
