"""Read JSON that a sandbox wrote or could have written.

``json.loads`` raises RecursionError, which is not a ValueError, for input
nested past Python's recursion limit: about 1,000 levels on Python 3.11 and
10,000 on 3.12. A few kilobytes of brackets reach it, so a reader that expects
only malformed JSON would let a sandbox's line escape as an unexpected error.

Scripts the host runs inside a sandbox cannot import this module. Those that
read such data catch RecursionError themselves.
"""

from __future__ import annotations

import json
from typing import Any


def load_guest_json(raw: str | bytes) -> Any:
    """``json.loads(raw)``, raising ValueError for everything it cannot read.

    That covers text that is not JSON, bytes that are not Unicode, an integer
    too long for ``int`` and nesting too deep to follow.
    """
    try:
        return json.loads(raw)
    except RecursionError as exc:
        raise ValueError("JSON is nested too deeply") from exc


__all__ = ["load_guest_json"]
