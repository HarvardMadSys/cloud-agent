"""The records a turn's log is made of: a span opened, grew, was noted on, or ended.

A record is written once, as the thing happens, and never changed. One writer numbers the spans it
opens, and every later record names its span by that number. It sends its records in order, so a
record of a span comes before its opening only if the opening was lost. The host's writer counts up
from 1, and the control plane's down from -1, so that neither waits for the other. What a host sends
with a number below 0 is therefore refused by whoever stores it.

``facts`` are the small typed values a span holds. ``data`` is anything else that was said, by name:
it stays in the log, for whoever opens the record.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, fields
from datetime import UTC, datetime
from typing import Any, Final, Literal, get_args

from cloud_agent_shared.event_payloads import flattened_event_payload
from cloud_agent_shared.storable_text import storable_json, storable_text
from cloud_agent_shared.trajectory.facts import (
    MAX_NAME_CHARS,
    Kind,
    is_count,
    is_integer,
    known_facts,
)

#: How a span ended.
type Ending = Literal["done", "failed", "stopped"]
type State = Literal["open", "done", "failed", "stopped"]
#: How well a span's times are known. ``exact``: measured in the sandbox. ``read``: when the host
#: read it from the agent's output. ``stored``: when the database stored it, for turns from before
#: the others were recorded.
type Clock = Literal["exact", "read", "stored"]

#: The span every other one of an attempt is under: the attempt itself. It is open from the start.
ATTEMPT: Final = 0
#: The highest number of a span: its column in the database is a 32-bit integer.
MAX_NO: Final = 2**31 - 1


class InvalidRecordError(ValueError):
    """A value that is no record, said without its content."""


def _need(holds: bool, rule: str) -> None:
    if not holds:
        raise InvalidRecordError(rule)


def known_time(at: datetime | None) -> datetime | None:
    """``at`` in UTC, as records hold it. None for a time without a zone or that no clock shows."""
    try:
        moment = at.astimezone(UTC) if at is not None and at.tzinfo is not None else None
    except OverflowError:
        return None
    # Postgres reads the last moment of the year 9999 as infinity.
    return moment if moment is not None and 1970 <= moment.year < 9999 else None


def _utc(at: datetime) -> datetime:
    moment = known_time(at)
    if moment is None:
        raise InvalidRecordError("a time names its zone and is plausible")
    return moment


def _name(held: str) -> str | None:
    return storable_text(held)[:MAX_NAME_CHARS] or None


def _content(held: Any) -> Any:
    """``held`` as JSON that Postgres and the API take.

    Text and numbers they refuse are replaced, and what nests too deep for them is its JSON text.
    """
    if isinstance(held, str):
        return storable_text(held)
    try:
        text = json.dumps(flattened_event_payload({"": held})[""])
        return storable_json(json.loads(text, parse_constant=lambda _number: None))
    except (TypeError, ValueError, RecursionError):
        raise InvalidRecordError("an input or output is JSON") from None


def _facts(held: Mapping[str, Any]) -> dict[str, Any]:
    stored = {
        name: _content(value) for name, value in held.items() if isinstance(value, str | dict)
    }
    return known_facts({**held, **stored})


#: The form each field of a record is stored in.
_STORED_FORMS: Final[Mapping[str, Callable[[Any], Any]]] = {
    "at": _utc,
    "name": _name,
    "text": storable_text,
    "input": _content,
    "output": _content,
    "facts": _facts,
    "data": _content,
}


def _settle(record: Open | Grow | Note | End) -> None:
    """Refuse a record that cannot be, and bring the values of any other into their stored form.

    A record is therefore equal to what is read back of it, whoever made it. The exception is a
    float of 1e16 or more in a text's place: Postgres gives ``1e23`` back as the whole number.
    """
    for each in fields(record):
        held = getattr(record, each.name)
        check = _CHECKS.get(each.name)
        if held is None and each.default is None:
            continue
        _need(check is None or check(held), f"a record cannot have this {each.name}")
        if each.name in _STORED_FORMS:
            object.__setattr__(record, each.name, _STORED_FORMS[each.name](held))


@dataclass(frozen=True, slots=True)
class Window:
    """A start and a length known better than the times the records have, in place of those."""

    started_at: datetime
    duration_ms: int
    clock: Literal["exact", "read"] = "exact"

    def __post_init__(self) -> None:
        """See :func:`_settle`."""
        object.__setattr__(self, "started_at", _utc(self.started_at))
        _need(is_count(self.duration_ms), "a length is a whole number of milliseconds")
        _need(self.clock in ("exact", "read"), "a window is measured, or read by the host")


@dataclass(frozen=True, slots=True, kw_only=True)
class Open:
    """A span began. One that is already over when it is written has a ``state`` too."""

    no: int
    kind: Kind
    at: datetime | None = None
    clock: Clock = "read"
    #: The span that caused it, which is older. Its own times say whether it ran inside it.
    parent: int = ATTEMPT
    #: The tool call whose subagent it belongs to. None for the main agent.
    agent: int | None = None
    #: The tool, the model, the program or the event.
    name: str | None = None
    input: Any = None
    state: State = "open"
    duration_ms: int | None = None
    output: Any = None
    facts: Mapping[str, Any] = field(default_factory=dict)
    data: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """See :func:`_settle`."""
        _settle(self)
        _need(self.no != ATTEMPT and self.kind != "attempt", "the attempt is open from the start")
        if self.no < ATTEMPT:
            uncaused = self.parent == ATTEMPT and self.agent is None
            _need(uncaused, "a span of the control plane is caused by nothing in the turn")
        else:
            older = ATTEMPT <= self.parent < self.no
            older = older and (self.agent is None or ATTEMPT < self.agent < self.no)
            _need(older, "a span is caused by an older one")
        if self.state == "open":
            unfinished = self.duration_ms is None and self.output is None
            _need(unfinished, "an open span has no length and no output")


@dataclass(frozen=True, slots=True, kw_only=True)
class Grow:
    """A piece of a span's text arrived."""

    no: int
    text: str
    at: datetime | None = None
    #: The piece takes the place of the text so far.
    reset: bool = False

    def __post_init__(self) -> None:
        """See :func:`_settle`."""
        _settle(self)
        _need(self.no != ATTEMPT, "the attempt itself is only noted on")


@dataclass(frozen=True, slots=True, kw_only=True)
class Note:
    """Something was learned about a span, while it ran or after it.

    A later value counts. A window is for a span that ended.
    """

    no: int
    at: datetime | None = None
    window: Window | None = None
    facts: Mapping[str, Any] = field(default_factory=dict)
    data: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """See :func:`_settle`."""
        _settle(self)


@dataclass(frozen=True, slots=True, kw_only=True)
class End:
    """A span ended."""

    no: int
    at: datetime | None = None
    state: Ending = "done"
    #: What came out. None: the text it grew.
    output: Any = None
    facts: Mapping[str, Any] = field(default_factory=dict)
    data: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """See :func:`_settle`."""
        _settle(self)
        _need(self.no != ATTEMPT, "the attempt itself is only noted on")
        _need(self.state != "open", "a span cannot end open")


type Record = Open | Grow | Note | End

_TYPES: Final[dict[str, type[Open | Grow | Note | End]]] = {
    "open": Open,
    "grow": Grow,
    "note": Note,
    "end": End,
}
_NAMES: Final = {cls: name for name, cls in _TYPES.items()}
_REQUIRED: Final = {"no", "kind", "text"}


def write_record(record: Record) -> dict[str, Any]:
    """``record`` as JSON values. A field that says nothing is left out."""
    value: dict[str, Any] = {"record": _NAMES[type(record)]}
    for each in fields(record):
        held = getattr(record, each.name)
        by_name = each.name in ("facts", "data")
        nothing = not held if by_name else held is None or held == each.default
        if nothing and each.name not in _REQUIRED:
            continue
        if isinstance(held, datetime):
            held = held.isoformat()
        elif isinstance(held, Window):
            held = {
                "started_at": held.started_at.isoformat(),
                "duration_ms": held.duration_ms,
                **({} if held.clock == "exact" else {"clock": held.clock}),
            }
        value[each.name] = held
    return value


def read_record(value: Any) -> Record:
    """The record that ``value``, parsed from JSON, stands for.

    What cannot be stored is replaced, and values that are no facts are left out. Stored records are
    never changed, so what this refuses may become less in a later release and never more.

    Raises:
        InvalidRecordError: it is no record.
    """
    if not isinstance(value, dict):
        raise InvalidRecordError("a record is a JSON object")
    given = dict(value)
    name = given.pop("record", None)
    cls = _TYPES.get(name) if isinstance(name, str) else None
    if cls is None:
        raise InvalidRecordError("a record is an open, a grow, a note or an end")
    known = {each.name for each in fields(cls)}
    if not given.keys() <= known or not (_REQUIRED & known) <= given.keys():
        raise InvalidRecordError("a record has fields it cannot have, or lacks one")
    if None in (held for name, held in given.items() if name not in ("input", "output")):
        raise InvalidRecordError("a field that says nothing is left out")
    if "at" in given:
        given["at"] = _moment(given["at"])
    if "window" in given:
        given["window"] = _window(given["window"])
    return cls(**given)


def _moment(held: Any) -> datetime:
    try:
        return datetime.fromisoformat(held)
    except (TypeError, ValueError):
        raise InvalidRecordError("a time is written as ISO 8601") from None


def _window(held: Any) -> Window:
    if not isinstance(held, dict) or held.keys() - {"clock"} != {"started_at", "duration_ms"}:
        raise InvalidRecordError("a window is a start and a length")
    return Window(**{**held, "started_at": _moment(held["started_at"])})


def _one_of(words: tuple[str, ...]) -> Callable[[Any], bool]:
    return lambda held: isinstance(held, str) and held in words


#: What a field must be. ``input`` and ``output`` are any JSON, which their stored form checks.
_CHECKS: Final[Mapping[str, Callable[[Any], bool]]] = {
    "no": lambda held: is_integer(held) and abs(held) <= MAX_NO,
    "kind": _one_of(get_args(Kind.__value__)),
    "at": lambda held: isinstance(held, datetime),
    "clock": _one_of(get_args(Clock.__value__)),
    "parent": is_count,
    "agent": is_count,
    "name": lambda held: isinstance(held, str),
    "state": _one_of(get_args(State.__value__)),
    "duration_ms": is_count,
    "text": lambda held: isinstance(held, str),
    "reset": lambda held: isinstance(held, bool),
    "window": lambda held: isinstance(held, Window),
    "facts": lambda held: isinstance(held, Mapping),
    "data": lambda held: isinstance(held, Mapping),
}
