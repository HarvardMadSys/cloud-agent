"""What one Claude Code result reports for its turn, subagents and compactions included.

A result carries two counts. ``usage`` holds the calls of the main conversation since the prompt.
``modelUsage`` holds every call, by model, but adds up over the native session, earlier processes
included (measured with 2.1.337). A result is therefore counted as the growth of ``modelUsage``
since the last one.

The growth needs a known start. Where there is none, or the growth is smaller than ``usage``, the
result counts as ``usage``: a figure may be too low, never too high.

``total_cost_usd`` adds up in the same way, and is reported as its growth. There is no smaller figure
to fall back on, so without a known start the cost is ``None``.
"""

from __future__ import annotations

import math
from dataclasses import replace
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from cloud_agent_host.cli_events.harness_event import HarnessEvent

#: Each counter in ``modelUsage`` and the one it is in ``usage``.
_COUNTERS = {
    "inputTokens": "input_tokens",
    "outputTokens": "output_tokens",
    "cacheReadInputTokens": "cache_read_input_tokens",
    "cacheCreationInputTokens": "cache_creation_input_tokens",
}


class SessionUsage:
    """The running totals of one Claude Code process."""

    def __init__(self, *, resumed: bool) -> None:
        #: What the last result had counted; ``None`` when that is unknown, as at the start of a
        #: process that resumes a session.
        self._totals: dict[str, int] | None = (
            None if resumed else dict.fromkeys(_COUNTERS.values(), 0)
        )
        #: The same of ``total_cost_usd``.
        self._cost: float | None = None if resumed else 0.0
        #: Whether a call was reported after the last result, by its own record.
        self._reported_since = False
        #: Whether the next result may be of the last turn, which counted its calls already.
        self._may_be_late = False
        self._last_result: str | None = None

    def start_turn(self) -> None:
        """Note whether the last turn counted calls that no result has covered yet.

        A Stop can end a turn before the result of the query it interrupts, for example while
        Claude reports on a background agent. The next turn then reads that result first, before
        the ``init`` of a query of its own.
        """
        if self._reported_since:
            self._totals = self._cost = None
            self._may_be_late = True
        self._reported_since = False

    def count(self, record: dict[str, Any] | None, event: HarnessEvent) -> HarnessEvent:
        """The event of ``record``, with everything spent since the last result if it is one."""
        if record is None or record.get("type") != "result":
            if record is not None and record.get("subtype") == "init":
                self._may_be_late = False
            self._reported_since = self._reported_since or bool(event.payload.get("usage"))
            return event
        self._reported_since = False
        native_id = record.get("uuid")
        if isinstance(native_id, str) and native_id == self._last_result:
            return _with_cost(replace(event, payload={**event.payload, "usage": None}), None)
        self._last_result = native_id if isinstance(native_id, str) else None
        if self._may_be_late:
            self._may_be_late = False
            self._totals = _totals(record.get("modelUsage"))
            self._cost = _cost(record.get("total_cost_usd"))
            return _with_cost(replace(event, payload={**event.payload, "usage": None}), None)
        reported = event.payload.get("usage")
        usage: dict[str, Any] = reported if isinstance(reported, dict) else {}
        if record.get("modelUsage") == {} and not any(map(usage.get, _COUNTERS.values())):
            return event  # Ended before its first call.
        event = _with_cost(event, self._cost_since(record))
        before, self._totals = self._totals, _totals(record.get("modelUsage"))
        if before is None or self._totals is None or not usage:
            return event
        spent = {name: total - before[name] for name, total in self._totals.items()}
        # No growth at all is a result written again.
        if any(spent.values()) and any(
            spent[name] < (_count(usage.get(name)) or 0) for name in spent
        ):
            return _with_cost(event, None)
        return replace(event, payload={**event.payload, "usage": {**usage, **spent}})

    def _cost_since(self, record: dict[str, Any]) -> float | None:
        """What was spent since the last result, to a millionth of a dollar, if that is known."""
        before, self._cost = self._cost, _cost(record.get("total_cost_usd"))
        if before is None or self._cost is None or self._cost < before:
            return None
        return round(self._cost - before, 6)


def _with_cost(event: HarnessEvent, cost: float | None) -> HarnessEvent:
    """``event`` with this cost, if it is of a kind that reports one."""
    if event.payload.get("reported_cost_usd") is None:
        return event
    return replace(event, payload={**event.payload, "reported_cost_usd": cost})


def _totals(models: object) -> dict[str, int] | None:
    """The counters of a ``modelUsage`` added over its models; ``None`` unless each has all."""
    if not isinstance(models, dict) or not models:
        return None
    totals = dict.fromkeys(_COUNTERS.values(), 0)
    for model in models.values():
        for theirs, ours in _COUNTERS.items():
            count = _count(model.get(theirs)) if isinstance(model, dict) else None
            if count is None:
                return None
            totals[ours] += count
    return totals


def _cost(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return value if math.isfinite(value) and value >= 0 else None


def _count(value: object) -> int | None:
    return value if type(value) is int and value >= 0 else None
