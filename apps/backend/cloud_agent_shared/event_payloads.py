"""Bound event previews while retaining their attribution and incompleteness."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any, NoReturn

from cloud_agent_shared.storable_text import storable_json

if TYPE_CHECKING:
    from collections.abc import Mapping

MAX_EVENT_PAYLOAD_BYTES = 256 * 1024
#: The most events one batch upload carries: as many as a runner coalesces, and
#: as many as the control plane accepts. A control plane must accept a larger
#: number before any runner sends one, or it refuses those runners' batches.
MAX_EVENT_BATCH_EVENTS = 100
#: Name the delegated agent an event came from: Claude Code's delegating call,
#: or the Codex thread a subagent runs in. The conversation's own events carry
#: neither.
SUBAGENT_OWNER_FIELDS = ("parent_tool_use_id", "agent_thread_id")
#: The ``lifecycle`` phase a host reports the name an agent gave its own
#: session in (:func:`session_title_payload`). The control plane may name the
#: conversation after it (``cloud_agent/api/worker_events.py``).
SESSION_TITLE = "session_title"
#: The most of that name a host reports. Claude Code keeps its own names to 200
#: characters, and the control plane keeps fewer still.
MAX_SESSION_TITLE_CHARS = 200
TRUNCATION_NOTICE = "\n\n[Content truncated: event payload exceeded 256 KiB.]"
#: How deep a stored payload nests: the payload is the first level, and each
#: object or array inside it one more. A deeper value is kept as its JSON text
#: (:func:`flattened_event_payload`). pydantic serializes a payload nested at
#: most 255 levels deep, so one stored deeper failed every later page of its
#: thread's events, and it parses JSON at most 200 deep. A tool's input follows
#: its schema, rarely more than a handful of levels deep, so 64 keeps every
#: real one whole and stays far inside both.
MAX_EVENT_PAYLOAD_DEPTH = 64
FLATTENING_NOTICE = f"\n\n[Content flattened: nested deeper than {MAX_EVENT_PAYLOAD_DEPTH} levels.]"
#: How deep a CLI line may nest for the host to read it whole (:func:`parsed_cli_line`).
#: ``json.loads`` reads about 10,000 levels, fewer on a deeper stack, and so does
#: ``json.dumps``. A line's event is encoded again on its way to the runner, in a
#: frame up to two levels deeper than the line, and parsed again there, so a line
#: read close to that limit could still fail its turn. Half of it leaves every
#: later step thousands of levels to spare, and what is stored is cut at
#: :data:`MAX_EVENT_PAYLOAD_DEPTH` levels anyway.
MAX_CLI_LINE_DEPTH = 5000
#: What a CLI line's record holds in place of an object or array nested deeper
#: than :data:`MAX_CLI_LINE_DEPTH`, or of an integer too long for ``int``.
DEPTH_NOTICE = f"[Content omitted: nested deeper than {MAX_CLI_LINE_DEPTH} levels.]"
INTEGER_NOTICE = "[Content omitted: an integer too long to read.]"
#: What an event holds in place of NaN or an infinite number, which JSON cannot
#: write but a CLI line can hold.
NUMBER_NOTICE = "[Content omitted: a number that is not finite.]"
#: The fewest characters a line nested past :data:`MAX_CLI_LINE_DEPTH` takes: each
#: level opens and closes a bracket. A shorter line is only parsed.
_SHORTEST_TOO_DEEP_LINE = 2 * (MAX_CLI_LINE_DEPTH + 1)
#: The fewest characters a payload nested past :data:`MAX_EVENT_PAYLOAD_DEPTH`
#: encodes to, and the longest text whose brackets are counted rather than its
#: payload walked (:func:`needs_flattening`).
_SHORTEST_TOO_DEEP_PAYLOAD = 2 * (MAX_EVENT_PAYLOAD_DEPTH + 1)
_LONGEST_COUNTED_TEXT = 512
#: Everything up to the next bracket outside a string, and that bracket.
_NEXT_BRACKET = re.compile(r'(?:[^"\[\]{}]++|"[^"\\]*+(?:\\.[^"\\]*+)*+")*+([\[\]{}])', re.DOTALL)
_SCALARS = frozenset({str, int, float, bool, type(None)})
_ARRAYS = (list, tuple)
_CONTAINERS = (dict, list, tuple)
_MARKERS = frozenset({"truncated", "original_payload_bytes", "truncation_notice"})
_IDENTITY = frozenset(
    {
        "id",
        "tool_use_id",
        "name",
        "phase",
        "is_error",
        "usage",
        "usage_id",
        "usage_scope",
        "native_item_id",
        "preview_id",
    }
)
_TEXT_FIELDS = frozenset({"text", "content", "output", "detail", "input"})


def subagent_owned(payload: Mapping[str, Any] | None) -> bool:
    """Whether a delegated agent, not the conversation's own, produced this event."""
    values = payload or {}
    return any(
        isinstance(values.get(field), str) and bool(values[field])
        for field in SUBAGENT_OWNER_FIELDS
    )


def session_title_payload(title: object) -> dict[str, Any] | None:
    """The ``lifecycle`` payload reporting the name an agent gave its session.

    ``None`` for anything but text with a visible character in it, such as an
    agent clearing its name.
    """
    if not isinstance(title, str) or not title.strip():
        return None
    return {"phase": SESSION_TITLE, "title": title[:MAX_SESSION_TITLE_CHARS]}


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _size(value: Any) -> int:
    return len(_json(value).encode("utf-8"))


_NOTICE_BYTES = _size(TRUNCATION_NOTICE)


def _preview(value: Any, byte_budget: int) -> str:
    """Fit a visibly truncated preview, counting JSON escapes and UTF-8 bytes.

    The longest prefix that fits is found in one pass. A JSON string's body
    is each character's escape or UTF-8 bytes in turn, so the text is encoded
    once as that body, cut where the bytes left beside the notice run out,
    and decoded back, less a character or escape the cut split.
    """
    text = value if isinstance(value, str) else _json(value)
    if text.endswith(TRUNCATION_NOTICE):
        text = text[: -len(TRUNCATION_NOTICE)]
    room = max(byte_budget - _NOTICE_BYTES, 0)
    # A character takes at least one byte, so no more than ``room`` of them fit.
    kept = text[:room]
    body = _json(kept)[1:-1].encode("utf-8")
    if len(body) > room:
        escaped = _without_split_escape(body[:room].decode("utf-8", "ignore"))
        kept = text[: len(json.loads(f'"{escaped}"'))]
    return kept + TRUNCATION_NOTICE


def _without_split_escape(escaped: str) -> str:
    """A cut JSON string body, less an escape sequence the cut split at its end."""
    start = escaped.rfind("\\")
    if start < 0:
        return escaped
    # A run of backslashes pairs up from its start, each pair one escaped
    # backslash, so the last backslash opens an escape only if the run is odd.
    head = escaped[: start + 1]
    if (len(head) - len(head.rstrip("\\"))) % 2 == 0:
        return escaped
    whole = 6 if escaped[start + 1 : start + 2] == "u" else 2
    return escaped if len(escaped) - start >= whole else escaped[:start]


class EncodedEventPayload(dict[str, Any]):
    """A bounded payload, with the JSON text it was measured as.

    The text is what the store writes, so the mapping is read-only. The guard
    is shallow: nested values are the parsed objects themselves, and nothing
    may change them in place either, or the store would write something other
    than what the reads of the mapping saw.
    """

    __slots__ = ("json",)

    def __init__(self, payload: Mapping[str, Any], text: str) -> None:
        """Hold a shallow copy of ``payload``, and ``text``, its JSON."""
        super().__init__(payload)
        self.json = text

    def __reduce__(self) -> tuple[type[EncodedEventPayload], tuple[dict[str, Any], str]]:
        """Copy and pickle through ``__init__``, which the read-only methods leave alone."""
        return type(self), (dict(self), self.json)

    def _read_only(self, *_args: object, **_kwargs: object) -> NoReturn:
        raise TypeError("an encoded event payload is read-only")

    __setitem__ = __delitem__ = __ior__ = _read_only
    clear = pop = popitem = setdefault = update = _read_only


def bound_event_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Keep the complete JSON payload within 256 KiB, including its markers.

    Small events are unchanged. Oversized events keep identity/usage ahead of
    bulk content; large structured values become labelled text previews. A
    field is omitted only when the other fields leave no room for its preview.
    This bounds multi-field payloads and huge keys as well as single strings.

    Text Postgres cannot store is replaced first, by :func:`storable_json`:
    tool output holding NUL or half a surrogate pair is an event like any
    other, and the bound is counted in UTF-8, which has no surrogates.

    Nesting is left as it is; payloads are flattened after redaction
    (:func:`flattened_event_payload`).
    """
    payload = storable_json(payload)
    original_bytes = _size(payload)
    if original_bytes <= MAX_EVENT_PAYLOAD_BYTES:
        return payload
    return _truncated(payload, original_bytes)


def encode_event_payload(payload: dict[str, Any]) -> EncodedEventPayload:
    r""":func:`bound_event_payload` for a payload parsed from JSON, encoded once.

    The bound encodes the payload to measure it, and that text is kept for the
    store, which used to encode the payload again. The text also says whether
    anything needs replacing: the encoder always escapes NUL as ``\u0000``,
    and only text holding a surrogate cannot be encoded as UTF-8. So only a
    payload holding one of them is copied and replaced as
    :func:`bound_event_payload` does it. Any other keeps the values it was
    parsed with, in a shallow copy: this is for a payload nothing else holds,
    as a request's is.

    A payload nested deeper than :data:`MAX_EVENT_PAYLOAD_DEPTH` is flattened
    (:func:`flattened_event_payload`) and encoded again, so nothing deeper is
    stored: what a worker sends has been redacted already.
    """
    try:
        text: str | None = _json(payload)
    except RecursionError:
        # Nested past what ``json.dumps`` encodes, which flattening brings within.
        text = None
    if text is None or (
        len(text) >= _SHORTEST_TOO_DEEP_PAYLOAD and needs_flattening(payload, text)
    ):
        payload = flattened_event_payload(payload)
        text = _json(payload)
    size = _storable_size(text)
    if size is None:
        payload = storable_json(payload)
        text = _json(payload)
        size = len(text.encode("utf-8"))
    if size > MAX_EVENT_PAYLOAD_BYTES:
        payload = _truncated(payload, size)
        text = _json(payload)
    return EncodedEventPayload(payload, text)


def flattened_event_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """``payload``, each value nested past :data:`MAX_EVENT_PAYLOAD_DEPTH` kept as JSON text.

    Such a value is replaced, as an oversized one is, by its JSON text and a
    notice, and the payload is otherwise copied as it is; one nested no deeper
    is returned itself. Workers choose how deep what they report nests, so the
    walks keep their own stacks rather than recursing.

    Only for a payload already redacted.
    """
    if not _nested_past(payload, MAX_EVENT_PAYLOAD_DEPTH):
        return payload
    pending: list[tuple[Any, dict[Any, Any] | list[Any], int]] = []

    def kept(item: Any, depth: int) -> Any:
        if not isinstance(item, dict | list | tuple):
            return item
        if depth > MAX_EVENT_PAYLOAD_DEPTH:
            return _json(item) + FLATTENING_NOTICE
        copy: dict[Any, Any] | list[Any] = {} if isinstance(item, dict) else []
        pending.append((item, copy, depth))
        return copy

    flattened = kept(payload, 1)
    while pending:
        source, copy, depth = pending.pop()
        if isinstance(copy, dict):
            for key, item in source.items():
                copy[key] = kept(item, depth + 1)
        else:
            copy.extend(kept(item, depth + 1) for item in source)
    return flattened


def needs_flattening(payload: Any, text: str) -> bool:
    """Whether :func:`flattened_event_payload` would change ``payload``, encoded in ``text``.

    ``text`` is JSON that holds the payload's encoding, alone or in a larger
    value. A payload nests no deeper than that holds opening brackets, so a
    short text is counted, which costs less than walking the payload; a longer
    one is walked, which costs what its objects and arrays do, not its text.
    """
    if len(text) < _SHORTEST_TOO_DEEP_PAYLOAD:
        return False
    if len(text) <= _LONGEST_COUNTED_TEXT and (
        text.count("{") + text.count("[") <= MAX_EVENT_PAYLOAD_DEPTH
    ):
        return False
    return _nested_past(payload, MAX_EVENT_PAYLOAD_DEPTH)


#: The last long line :func:`parsed_cli_line` walked, and the text it read it as:
#: the line itself, or what it was rewritten to. The sandbox manager reads one
#: Claude line in several places, all of the same line object.
_last_long_line: tuple[str, str] = ("", "")
#: A long line is kept for its next read when its walk met at least one object
#: or array per this many characters, so that walking it again would cost more
#: than about a twentieth of parsing it. A line with fewer is mostly text: it
#: is walked again, since keeping it alive made parsing the next one slower.
_CHARACTERS_PER_KEPT_CONTAINER = 2048


def parsed_cli_line(line: str) -> Any:
    """``json.loads(line)``, less what the host could not pass on.

    Each object or array nested past :data:`MAX_CLI_LINE_DEPTH` becomes
    :data:`DEPTH_NOTICE`, and each integer too long for ``int`` (past 4,300
    digits) :data:`INTEGER_NOTICE`; the rest of the record is read as it is,
    so a parser reads it as the record it is. A line that is not JSON raises
    JSONDecodeError.

    A line too short to hold a record nested that deep is only parsed, unless
    ``json.loads`` refuses it. A longer one is also walked, and what one of many
    objects and arrays was read as is kept for the next read of the same line
    object.
    """
    global _last_long_line
    if len(line) < _SHORTEST_TOO_DEEP_LINE:
        try:
            return json.loads(line)
        except json.JSONDecodeError:
            raise
        except (RecursionError, ValueError):
            # Brackets ``json.loads`` follows too deep, which so short a line
            # cannot close, or an integer too long for ``int``.
            return json.loads(_readable(line))
    last, text = _last_long_line
    if last is line:
        return json.loads(text)
    try:
        value = json.loads(line)
    except json.JSONDecodeError:
        raise
    except (RecursionError, ValueError):
        # Nested past what ``json.loads`` reads, or an integer too long for ``int``.
        pass
    else:
        containers = _containers_within(value, MAX_CLI_LINE_DEPTH)
        if containers is not None:
            kept = containers * _CHARACTERS_PER_KEPT_CONTAINER >= len(line)
            _last_long_line = (line, line) if kept else ("", "")
            return value
    text = _readable(line)
    _last_long_line = (line, text)
    return json.loads(text)


def _readable(line: str) -> str:
    """``line`` as JSON :func:`parsed_cli_line` reads whole, its notices in place.

    Raises JSONDecodeError for a line that is not JSON.
    """
    return json.dumps(json.loads(_cut(line), parse_int=_integer))


def _integer(digits: str) -> int | str:
    try:
        return int(digits)
    except ValueError:
        return INTEGER_NOTICE


def _cut(line: str) -> str:
    """``line`` with each object or array nested past MAX_CLI_LINE_DEPTH replaced by its notice.

    Read bracket by bracket rather than parsed, so it reads a line nested past
    what ``json.loads`` does; what is replaced is not read. Brackets inside a
    string are passed over with it.
    """
    notice = json.dumps(DEPTH_NOTICE)
    pieces: list[str] = []
    kept = level = 0
    position = 0
    while (match := _NEXT_BRACKET.match(line, position)) is not None:
        position = match.end()
        if match.group(1) in "[{":
            level += 1
            if level == MAX_CLI_LINE_DEPTH + 1:
                pieces.append(line[kept : match.start(1)])
            continue
        if level == MAX_CLI_LINE_DEPTH + 1:
            pieces.append(notice)
            kept = match.end()
        level -= 1
    # A line cut off past the depth is left unclosed, for ``json.loads`` to refuse.
    pieces.append(notice if level > MAX_CLI_LINE_DEPTH else line[kept:])
    return "".join(pieces)


def _nested_past(value: Any, depth: int) -> bool:
    """Whether an object or array in ``value`` lies deeper than ``depth`` levels."""
    return _containers_within(value, depth) is None


def _containers_within(value: Any, depth: int) -> int | None:
    """How many objects and arrays ``value`` holds, or None if one lies deeper than ``depth``.

    A level at a time: each level's objects and arrays are gathered in one
    pass over the last's, which passes a string or a number over by its type.
    """
    level = [value]
    containers = 0
    for _ in range(depth):
        level = [
            child
            for item in level
            for child in (
                item.values()
                if isinstance(item, dict)
                else item
                if isinstance(item, _ARRAYS)
                else ()
            )
            if type(child) not in _SCALARS
        ]
        if not level:
            return containers
        containers += len(level)
    return None if any(isinstance(item, _CONTAINERS) for item in level) else containers


def _storable_size(text: str) -> int | None:
    """The UTF-8 size of JSON ``text``, or ``None`` when it holds a NUL or a surrogate.

    Text that held a backslash before ``u0000`` also reads as holding a NUL:
    its payload is then replaced as for one, which changes nothing.
    """
    if "\\u0000" in text:
        return None
    if text.isascii():
        return len(text)
    try:
        return len(text.encode("utf-8"))
    except UnicodeEncodeError:
        return None


def _truncated(payload: dict[str, Any], original_bytes: int) -> dict[str, Any]:
    """A storable payload of ``original_bytes`` brought within the bound."""
    bounded = dict(payload)
    bounded.update(
        truncated=True,
        original_payload_bytes=original_bytes,
        truncation_notice=TRUNCATION_NOTICE.strip(),
    )
    # Keep incompleteness visible even when the UI uses a different text field
    # or stores the assistant message without the rest of the event metadata.
    for key in _TEXT_FIELDS & bounded.keys():
        if isinstance(bounded[key], str):
            bounded[key] += TRUNCATION_NOTICE
    current_bytes = _size(bounded)
    entries = [
        (key, _size(key) + 2, _size(value)) for key, value in bounded.items() if key not in _MARKERS
    ]
    entries.sort(key=lambda entry: (entry[0] in _IDENTITY, -sum(entry[1:])))
    for key, key_bytes, value_bytes in entries:
        budget = MAX_EVENT_PAYLOAD_BYTES - (current_bytes - value_bytes)
        if budget >= _NOTICE_BYTES:
            bounded[key] = _preview(bounded[key], budget)
            return bounded
        if key in _TEXT_FIELDS and value_bytes > _NOTICE_BYTES:
            bounded[key] = TRUNCATION_NOTICE
            current_bytes -= value_bytes - _NOTICE_BYTES
        else:
            del bounded[key]
            # Markers ensure the object still has other fields: remove the
            # key/value pair and its comma-space separator.
            current_bytes -= key_bytes + value_bytes + 2
        if current_bytes <= MAX_EVENT_PAYLOAD_BYTES:
            return bounded
    return bounded
