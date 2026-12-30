"""The address of a span outside its attempt: ``<attempt id>:<number>``, for example ``812:14``.

The web app gives each step of a trajectory the same text as its key.
"""

from __future__ import annotations

import re
from typing import Final

from cloud_agent_shared.storable_fields import BIGINT_MAX, INTEGER_MAX

_SPAN_ID: Final = re.compile(r"([1-9][0-9]{0,18}):(0|[1-9][0-9]{0,9})")


def span_id(attempt_id: int, no: int) -> str:
    """The address of the attempt's span ``no``."""
    return f"{attempt_id}:{no}"


def read_span_id(text: str) -> tuple[int, int] | None:
    """The attempt and the number that ``text`` names, if :func:`span_id` can write it."""
    found = _SPAN_ID.fullmatch(text)
    if found is None:
        return None
    attempt_id, no = map(int, found.groups())
    return (attempt_id, no) if attempt_id <= BIGINT_MAX and no <= INTEGER_MAX else None
