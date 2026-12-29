"""The records a turn's log is made of: a span opened, grew, was noted on, or ended.

A record is written once, as the thing happens, and never changed. One writer numbers the spans it
opens, and every later record names its span by that number. It sends its records in order, so a
record of a span comes before its opening only if the opening was lost. The host's writer counts up from 1, and
the control plane's down from -1, so that neither waits for the other. What a host sends with a
number below 0 is therefore refused by whoever stores it.
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final, Literal, get_args

from cloud_agent_shared.storable_text import finite_json, storable_json
from cloud_agent_shared.trajectory.facts import Kind, is_count, is_integer, is_name, known_facts

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

#: How a span ended.
type Ending = Literal["done", "failed", "stopped"]
type State = Literal["open", "done", "failed", "stopped"]
#: How well a span's times are known. ``exact``: measured in the sandbox. ``read``: when the host
#: read it from the agent's output. ``stored``: when the database stored it, for turns from before
#: the others were recorded.
type Clock = Literal["exact", "read", "stored"]

#: The span every other one of an attempt is under: the attempt itself. It is open from the start.
ATTEMPT: Final = 0


class InvalidRecordError(ValueError):
    """A value that is no record, said without its content."""


def _need(holds: bool, rule: str) -> None:
    if not holds:
        raise InvalidRecordError(rule)


def _check(no: int, at: datetime | None) -> None:
    _need(is_integer(no), "a span has a whole number")
    _need(at is None or at.tzinfo is not None, "a time names its zone")


@dataclass(frozen=True, slots=True)
class Window:
    """A measured start and length, in place of the times the records have."""

    started_at: datetime
    duration_ms: int

    def __post_init__(self) -> None:
        """Refuse what :func:`read_record` would."""
        _need(self.started_at.tzinfo is not None, "a time names its zone")
        _need(is_count(self.duration_ms), "a length is a whole number of milliseconds")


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

    def __post_init__(self) -> None:
        """Refuse what :func:`read_record` would."""
        _check(self.no, self.at)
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
        """Refuse what :func:`read_record` would."""
        _check(self.no, self.at)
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

    def __post_init__(self) -> None:
        """Refuse what :func:`read_record` would."""
        _check(self.no, self.at)


@dataclass(frozen=True, slots=True, kw_only=True)
class End:
    """A span ended."""

    no: int
    at: datetime | None = None
    state: Ending = "done"
    #: What came out. None: the text it grew.
    output: Any = None
    facts: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse what :func:`read_record` would."""
        _check(self.no, self.at)
        _need(self.no != ATTEMPT, "the attempt itself is only noted on")


type Record = Open | Grow | Note | End

_TYPES: Final[dict[str, type[Open | Grow | Note | End]]] = {
    "open": Open,
    "grow": Grow,
    "note": Note,
    "end": End,
}
_NAMES: Final = {cls: name for name, cls in _TYPES.items()}
_REQUIRED: Final = {"no", "kind", "text"}
_KINDS: Final = get_args(Kind.__value__)
_STATES: Final = get_args(State.__value__)
_CLOCKS: Final = get_args(Clock.__value__)


def write_record(record: Record) -> dict[str, Any]:
    """``record`` as JSON values. A field that says nothing is left out."""
    value: dict[str, Any] = {"record": _NAMES[type(record)]}
    for each in fields(record):
        held = getattr(record, each.name)
        if each.name == "facts":
            held = known_facts(held)
        nothing = not held if each.name == "facts" else held is None or held == each.default
        if nothing and each.name not in _REQUIRED:
            continue
        if isinstance(held, datetime):
            held = held.isoformat()
        elif isinstance(held, Window):
            held = {"started_at": held.started_at.isoformat(), "duration_ms": held.duration_ms}
        value[each.name] = held
    return value


def read_record(value: Any) -> Record:
    """The record that ``value``, parsed from JSON, stands for.

    Text and numbers Postgres cannot store are replaced, and values that are no facts left out.

    Raises:
        InvalidRecordError: it is no record.
    """
    if not isinstance(value, dict):
        raise InvalidRecordError("a record is a JSON object")
    try:
        given = storable_json(finite_json(value))
    except RecursionError:
        raise InvalidRecordError("a record nests too deep") from None
    name = given.pop("record", None)
    cls = _TYPES.get(name) if isinstance(name, str) else None
    if cls is None:
        raise InvalidRecordError("a record is an open, a grow, a note or an end")
    known = {each.name for each in fields(cls)}
    if not given.keys() <= known or not (_REQUIRED & known) <= given.keys():
        raise InvalidRecordError("a record has fields it cannot have, or lacks one")
    if cls is End and given.get("state") == "open":
        raise InvalidRecordError("a span cannot end open")
    for name, held in given.items():
        try:
            given[name] = _READERS[name](held) if name in _READERS else held
        except (ValueError, TypeError, OverflowError):
            raise InvalidRecordError(f"a record's {name} cannot be read") from None
    return cls(**given)


def _checked(check: Callable[[Any], bool]) -> Callable[[Any], Any]:
    def read(held: Any) -> Any:
        if not check(held):
            raise ValueError
        return held

    return read


def _moment(held: Any) -> datetime:
    moment = datetime.fromisoformat(held)
    if moment.tzinfo is None:
        raise ValueError
    return moment.astimezone(UTC)


def _window(held: Any) -> Window:
    if not isinstance(held, dict) or held.keys() != {"started_at", "duration_ms"}:
        raise ValueError
    if not is_count(held["duration_ms"]):
        raise ValueError
    return Window(_moment(held["started_at"]), held["duration_ms"])


def _facts(held: Any) -> dict[str, Any]:
    if not isinstance(held, dict):
        raise ValueError
    return known_facts(held)


#: ``input`` and ``output`` are any JSON.
_READERS: Final[dict[str, Callable[[Any], Any]]] = {
    "no": _checked(is_integer),
    "kind": _checked(lambda held: held in _KINDS),
    "at": _moment,
    "clock": _checked(lambda held: held in _CLOCKS),
    "parent": _checked(is_count),
    "agent": _checked(lambda held: is_count(held) and held > ATTEMPT),
    "name": _checked(is_name),
    "state": _checked(lambda held: held in _STATES),
    "duration_ms": _checked(is_count),
    "text": _checked(lambda held: isinstance(held, str)),
    "reset": _checked(lambda held: isinstance(held, bool)),
    "window": _window,
    "facts": _facts,
}
