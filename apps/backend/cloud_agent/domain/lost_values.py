"""Which values of an event are in no record of its log, by a search that knows no rule of the reader.

A log that is made again shows that the reader's rules give the same each time, not that they leave
nothing out. So each value of an event is looked for as it came: first in the event's own records,
then in the whole log, which says once what events repeat. A number can be another's by chance, so
one turn may hide a loss. Many turns do not.
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime
from typing import TYPE_CHECKING, Any, Final

from cloud_agent_shared.trajectory.records import Window

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping

    from cloud_agent_shared.trajectory.records import Record

#: The fields of a record that say what happened. The numbers of spans in the others would pass for
#: values of an event.
_SAY: Final = (
    "at",
    "name",
    "duration_ms",
    "window",
    "input",
    "output",
    "text",
    "facts",
    "data",
)
#: Fields whose content the agent or a tool has made. Names in them are theirs, and are not told.
_FREE: Final = frozenset(
    {"arguments", "content", "contentItems", "input", "output", "result", "structured_output"}
)
#: What the log says in another form, by the type of the event. The reader's tests cover each.
_SAID_OTHERWISE: Final[Mapping[str, frozenset[str]]] = {
    # The ending of the call.
    "tool_result": frozenset({"is_error"}),
    "tool_use": frozenset({"is_error"}),
    "model_request": frozenset({"outcome"}),
    # A phase that ends what another began.
    "lifecycle": frozenset({"phase"}),
    # The counts in words.
    "usage": frozenset({"text"}),
    # Where a stage is, when it began, how long it took and how it ended.
    "stage": frozenset(
        {
            "facts.seconds",
            "stages[].started_at",
            "stages[].state",
            "stages[].within",
            "state",
            "within",
        }
    ),
    # Places in the report. The log has the numbers of the spans.
    "report": frozenset(
        {"processes[].process_seq", "processes[].tool_call_seqs[]", "tool_calls[].call_seq"}
    ),
    # What kind of a line it is, and Codex's own words for how things stand.
    "raw": frozenset(
        {
            "protocol",
            "text",
            "notification.method",
            "notification.params.item.status",
            "notification.params.item.type",
            "notification.params.plan[].status",
            "notification.params.willRetry",
            "text.bridge",
            "text.event.type",
            "text.event.properties.part.state.status",
            "text.event.properties.part.type",
            # OpenCode's own numbers of its lines. The conversation has that of its session.
            "text.event.properties.part.id",
            "text.event.properties.part.messageID",
            "text.event.properties.part.sessionID",
            "text.turn_id",
        }
    ),
}


class LostValues:
    """Gathers what the events of one attempt say, and what their records keep of it."""

    def __init__(self) -> None:
        """Nothing is said yet."""
        #: The hashes of the values that records have. The texts of a long turn are large.
        self._kept: set[int] = set()
        self._sought: Counter[tuple[str, int | None]] = Counter()

    def look(self, source: str, said: Mapping[str, Any], records: Iterable[Record]) -> None:
        """Look for each value that an event of the type ``source`` said in the ``records`` of it."""
        kept, texts = set[tuple[bool, Any]](), list[str]()
        for record in records:
            for each in _SAY:
                for _, value in _values(getattr(record, each, None)):
                    kept.add(_mark(value))
                    if isinstance(value, str):
                        texts.append(value)
                        # A line of the log, whose text is JSON.
                        kept.update(_mark(inner) for _, inner in _values(_parsed(value)))
        self._kept.update(hash(value) for truth, value in kept if not truth)
        if "notification" in said:
            # The text is the same line again, as Codex wrote it.
            said = {name: value for name, value in said.items() if name != "text"}
        otherwise = _SAID_OTHERWISE.get(source, frozenset())
        for path, value in _missing(said, kept, texts):
            if path not in otherwise:
                # That something is true or false elsewhere says nothing.
                place = None if isinstance(value, bool) else hash(value)
                self._sought[f"{source} {path}", place] += 1

    def lost(self) -> dict[str, int]:
        """How often the log lacks a value of each field, by the type of the event and its path."""
        lost: Counter[str] = Counter()
        for (name, place), times in self._sought.items():
            if place is None or place not in self._kept:
                lost[name] += times
        return dict(sorted(lost.items()))


def _mark(value: Any) -> tuple[bool, Any]:
    return isinstance(value, bool), value


def _missing(
    said: Any, kept: set[tuple[bool, Any]], texts: list[str], path: str = ""
) -> Iterator[tuple[str, Any]]:
    for at, value in _values(said, path):
        if _mark(value) in kept:
            continue
        if isinstance(value, datetime):
            # What a record has no place for is JSON, which has no times.
            value = value.isoformat()
        if isinstance(value, str):
            if any(value in text for text in texts):
                continue
            if inner := _parsed(value):
                yield from _missing(inner, kept, texts, at)
                continue
        yield at, value


def _parsed(text: Any) -> Any:
    """What ``text`` holds, if it is JSON and not a single value."""
    if not isinstance(text, str) or not text.lstrip().startswith(("{", "[")):
        return None
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        return None


def _values(held: Any, path: str = "") -> Iterator[tuple[str, Any]]:
    """Each value in ``held`` that is not empty, with the names that lead to it."""
    # No recursion: a tool may print JSON of any depth.
    left = [(path, True, held)]
    while left:
        path, named, value = left.pop()
        if isinstance(value, dict):
            for name, inner in value.items():
                step = f"{path}.{name}" if path else name
                left.append((step if named else path, named and name not in _FREE, inner))
        elif isinstance(value, list | tuple):
            step = f"{path}[]" if named else path
            left.extend((step, named, inner) for inner in value)
        elif isinstance(value, Window):
            left.append((path, named, value.started_at))
            left.append((path, named, value.duration_ms))
        elif value is not None and value != "":
            yield path, value
