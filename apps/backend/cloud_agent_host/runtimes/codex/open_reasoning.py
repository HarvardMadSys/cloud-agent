"""The end of a translated answer's reasoning items, which Codex does not report.

The translator leaves them open, so that Codex does not keep them in the chat
(``protocol_compat/responses_chat.py``). Codex streams such an item and goes on to the next
one, and without its end the record would show the thinking as still under way.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from cloud_agent_host.bounded_output import HeldOutput

if TYPE_CHECKING:
    from collections.abc import Iterator

#: What comes after a reasoning item and never within it. Codex reports the usage of an answer
#: when it has read the whole of it, and that is the last word on an answer that ends with its
#: reasoning, or whose tool call has no item.
_AFTER_REASONING = frozenset(
    {"item/started", "thread/tokenUsage/updated", "turn/completed", "error"}
)


@dataclass
class _Open:
    """One thread's reasoning item, and what was streamed of its summary."""

    item_id: str
    #: The notification's fields besides the item: whose thread and turn it is.
    place: dict[str, Any]
    #: Each part's pieces, by its index.
    parts: dict[int, list[str]] = field(default_factory=dict)

    def texts(self) -> Iterator[str]:
        """Every text kept of it."""
        yield self.item_id
        yield from map(str, self.place.values())
        for pieces in self.parts.values():
            yield from pieces


class OpenReasoning:
    """Follows the reasoning items of a process's threads.

    For translated answers only: a tool call of theirs starts after the whole answer, so an item
    that starts always follows the reasoning.
    """

    def __init__(self) -> None:
        """Start with none open."""
        self._open: dict[str, _Open] = {}
        self._held = HeldOutput("unfinished thinking")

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
            self._close(thread)
        if method not in _AFTER_REASONING:
            return None
        item = params.get("item")
        item = item if isinstance(item, dict) else {}
        self._close(thread)
        if method == "item/started" and item.get("type") == "reasoning" and item.get("id"):
            place = {key: params[key] for key in ("threadId", "turnId") if key in params}
            opened = self._open[thread] = _Open(str(item["id"]), place)
            for text in opened.texts():
                self._held.hold(text)
        if held is None or not held.parts:
            return None
        summary = ["".join(pieces) for _, pieces in sorted(held.parts.items())]
        ended = {"type": "reasoning", "id": held.item_id, "summary": summary, "content": []}
        return json.dumps({"method": "item/completed", "params": {**held.place, "item": ended}})

    def _close(self, thread: str) -> None:
        held = self._open.pop(thread, None)
        for text in held.texts() if held is not None else ():
            self._held.release(text)

    def _add(self, held: _Open | None, params: dict[str, Any]) -> None:
        delta, part = params.get("delta"), params.get("summaryIndex", 0)
        if (
            held is not None
            and params.get("itemId") == held.item_id
            and isinstance(delta, str)
            and isinstance(part, int)
        ):
            self._held.hold(delta)
            held.parts.setdefault(part, []).append(delta)
