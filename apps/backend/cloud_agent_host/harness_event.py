"""One item of a turn's stream, importable without the drivers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

#: Yielded for a stdout line the dialect adapter had no event for; never uploaded.
LINE = "line"

#: In a :data:`LINE` event's payload, the id of a tool call about to run: for a CLI that announces
#: the call itself only once it is running.
STARTING_CALL = "starting_tool_use_id"


@dataclass(frozen=True)
class HarnessEvent:
    """One item of a turn's stream; floor events carry no ``raw_line``."""

    event_type: str
    payload: dict[str, Any] = field(default_factory=dict)
    raw_line: str | None = None
    #: When it happened, on the host's monotonic clock; None for "as it is read".
    mono: float | None = None
