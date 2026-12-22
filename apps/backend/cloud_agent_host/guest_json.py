"""Read JSON that a sandbox wrote or could have written."""

from __future__ import annotations

import json
from typing import Any


def load_guest_json(raw: str | bytes) -> Any:
    """``json.loads(raw)``, raising ValueError for everything it cannot read.

    ``json.loads`` raises RecursionError, no ValueError, for a few kilobytes of brackets.
    """
    try:
        return json.loads(raw)
    except RecursionError as exc:
        raise ValueError("JSON is nested too deeply") from exc
