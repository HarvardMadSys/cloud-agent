"""One item of a turn's stream, importable without the drivers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

#: Yielded for a stdout line the dialect adapter had no event for; never uploaded.
LINE = "line"


@dataclass(frozen=True)
class HarnessEvent:
    """One item of a turn's stream; floor events carry no ``raw_line``."""

    event_type: str
    payload: dict[str, Any] = field(default_factory=dict)
    raw_line: str | None = None
