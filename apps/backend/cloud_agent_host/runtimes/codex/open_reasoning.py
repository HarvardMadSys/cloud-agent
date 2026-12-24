"""The end of a translated answer's reasoning items, which Codex does not report.

The translator leaves them open, so that Codex does not keep them in the chat
(``protocol_compat/responses_chat.py``). Codex streams such an item and goes on to the next
one, and without its end the record would show the thinking as still under way.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any


@dataclass
class _Open:
    """One thread's reasoning item, and what was streamed of its summary."""

    item_id: str
    #: The notification's fields besides the item: whose thread and turn it is.
    place: dict[str, Any]
    #: Each part's pieces, by its index.
    parts: dict[int, list[str]] = field(default_factory=dict)


class OpenReasoning:
    """Follows the reasoning items of a process's threads.

    For translated answers only: a tool call of theirs starts after the whole answer, so an item
    that starts always follows the reasoning.
    """

    def __init__(self) -> None:
        """Start with none open."""
        self._open: dict[str, _Open] = {}

    def ended_before(self, value: dict[str, Any], *, own_thread: str | None) -> str | None:
        """The ``item/completed`` line that Codex left out before ``value``, if it did.

        A notification that names no thread is of ``own_thread``.
        """
        params = value.get("params")
        method = value.get("method")
        if not isinstance(params, dict) or not isinstance(method, str):
            return None
        thread = str(params.get("threadId") or own_thread or "")
        held = self._open.get(thread)
        if method == "item/reasoning/summaryTextDelta":
            self._add(held, params)
            return None
        if method == "turn/started":
            # What a turn that was cut off left open is not this one's.
            self._open.pop(thread, None)
        if method not in {"item/started", "turn/completed", "error"}:
            return None
        item = params.get("item")
        item = item if isinstance(item, dict) else {}
        self._open.pop(thread, None)
        if method == "item/started" and item.get("type") == "reasoning" and item.get("id"):
            place = {key: params[key] for key in ("threadId", "turnId") if key in params}
            self._open[thread] = _Open(str(item["id"]), place)
        if held is None or not held.parts:
            return None
        summary = ["".join(pieces) for _, pieces in sorted(held.parts.items())]
        ended = {"type": "reasoning", "id": held.item_id, "summary": summary, "content": []}
        return json.dumps({"method": "item/completed", "params": {**held.place, "item": ended}})

    @staticmethod
    def _add(held: _Open | None, params: dict[str, Any]) -> None:
        delta, part = params.get("delta"), params.get("summaryIndex", 0)
        if (
            held is not None
            and params.get("itemId") == held.item_id
            and isinstance(delta, str)
            and isinstance(part, int)
        ):
            held.parts.setdefault(part, []).append(delta)
