"""Bound event previews while retaining their attribution and incompleteness."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any, NoReturn

from cloud_agent_shared.storable_text import storable_json

if TYPE_CHECKING:
    from collections.abc import Mapping

MAX_EVENT_PAYLOAD_BYTES = 256 * 1024
#: The most events one batch upload carries.
MAX_EVENT_BATCH_EVENTS = 100
#: Name the delegated agent an event came from: Claude Code's delegating call,
#: or the Codex thread a subagent runs in.
SUBAGENT_OWNER_FIELDS = ("parent_tool_use_id", "agent_thread_id")
#: The ``lifecycle`` phase that reports the name an agent gave its own session.
SESSION_TITLE = "session_title"
#: As many characters as Claude Code keeps of its own names.
MAX_SESSION_TITLE_CHARS = 200
TRUNCATION_NOTICE = "\n\n[Content truncated: event payload exceeded 256 KiB.]"
#: How deep a stored payload nests; a deeper value is kept as its JSON text.
#: pydantic serializes at most 255 levels and parses 200, so one stored deeper
#: would fail every later page of its thread's events. Real tool inputs nest a
#: handful.
MAX_EVENT_PAYLOAD_DEPTH = 64
FLATTENING_NOTICE = f"\n\n[Content flattened: nested deeper than {MAX_EVENT_PAYLOAD_DEPTH} levels.]"
#: How deep a CLI line may nest to be read whole. ``json.loads`` and
#: ``json.dumps`` manage about 10,000 levels, fewer on a deeper stack, and the
#: event is encoded and parsed again on its way to the runner, so half leaves
#: room.
MAX_CLI_LINE_DEPTH = 5000
#: Stands for an object or array nested deeper than that.
DEPTH_NOTICE = f"[Content omitted: nested deeper than {MAX_CLI_LINE_DEPTH} levels.]"
INTEGER_NOTICE = "[Content omitted: an integer too long to read.]"
#: Stands for NaN or an infinite number, which JSON cannot write.
NUMBER_NOTICE = "[Content omitted: a number that is not finite.]"
#: The fewest characters a line nested past the limit takes; a shorter one is
#: only parsed.
_SHORTEST_TOO_DEEP_LINE = 2 * (MAX_CLI_LINE_DEPTH + 1)
#: The fewest characters a payload nested past the limit encodes to; brackets
#: are counted in a text no longer than this, and a longer payload is walked.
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


def codex_usage_is_estimate(usage: Mapping[str, Any]) -> bool:
    """Whether a Codex ``tokenUsage`` holds Codex's own estimate and no model request.

    After compacting, and when a request exceeds the window, Codex 0.174.0 sends a total
    with every count beside it 0: in ``last``, or in ``total`` once it stands for a full
    window. A request whose endpoint reported no counts has no total either.
    """
    return any(
        isinstance(counts, dict)
        and counts.get("inputTokens") == 0
        and counts.get("outputTokens") == 0
        and isinstance(counts.get("totalTokens"), int)
        and counts["totalTokens"] > 0
        for counts in (usage.get("last"), usage.get("total"))
    )


def session_title_payload(title: object) -> dict[str, Any] | None:
    """The payload reporting the name an agent gave its session; ``None`` without visible text."""
    if not isinstance(title, str) or not title.strip():
        return None
    return {"phase": SESSION_TITLE, "title": title[:MAX_SESSION_TITLE_CHARS]}


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _size(value: Any) -> int:
    return len(_json(value).encode("utf-8"))


_NOTICE_BYTES = _size(TRUNCATION_NOTICE)


def _preview(value: Any, byte_budget: int) -> str:
    """Fit a visibly truncated preview, counting JSON escapes and UTF-8 bytes in one pass."""
    text = value if isinstance(value, str) else _json(value)
    if text.endswith(TRUNCATION_NOTICE):
        text = text[: -len(TRUNCATION_NOTICE)]
    room = max(byte_budget - _NOTICE_BYTES, 0)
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
    # In a run of backslashes only an odd last one opens an escape.
    head = escaped[: start + 1]
    if (len(head) - len(head.rstrip("\\"))) % 2 == 0:
        return escaped
    whole = 6 if escaped[start + 1 : start + 2] == "u" else 2
    return escaped if len(escaped) - start >= whole else escaped[:start]


class EncodedEventPayload(dict[str, Any]):
    """A bounded payload, with the JSON text it was measured as, which the store writes.

    Read-only, but only at the top: nothing may change nested values either.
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

    Oversized events keep identity and usage ahead of bulk content, whose large
    values become labelled previews. Text Postgres cannot store is replaced
    first. Nesting is left as it is.
    """
    payload = storable_json(payload)
    original_bytes = _size(payload)
    if original_bytes <= MAX_EVENT_PAYLOAD_BYTES:
        return payload
    return _truncated(payload, original_bytes)


def encode_event_payload(payload: dict[str, Any]) -> EncodedEventPayload:
    r"""Bound and flatten a payload parsed from JSON, encoding it once for the store.

    Only a payload whose text holds an escaped NUL or a surrogate is copied and
    replaced. Nothing else may hold ``payload``.
    """
    try:
        text: str | None = _json(payload)
    except RecursionError:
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

    Only for a payload already redacted. Workers choose the depth, so the walks
    keep their own stacks rather than recursing.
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
    """Whether :func:`flattened_event_payload` would change ``payload``, encoded in ``text``."""
    if len(text) < _SHORTEST_TOO_DEEP_PAYLOAD:
        return False
    if len(text) <= _LONGEST_COUNTED_TEXT and (
        text.count("{") + text.count("[") <= MAX_EVENT_PAYLOAD_DEPTH
    ):
        return False
    return _nested_past(payload, MAX_EVENT_PAYLOAD_DEPTH)


#: The last long line walked and what it was read as: the sandbox manager reads
#: one Claude line object in several places.
_last_long_line: tuple[str, str] = ("", "")
#: A long line is kept only when it holds at least one object or array per this
#: many characters. One that is mostly text is cheap to walk again, and keeping
#: it alive slowed parsing the next.
_CHARACTERS_PER_KEPT_CONTAINER = 2048


def parsed_cli_line(line: str) -> Any:
    """``json.loads(line)``, less what the host could not pass on.

    Objects and arrays nested past :data:`MAX_CLI_LINE_DEPTH` and integers too
    long for ``int`` become notices. A line that is not JSON raises
    JSONDecodeError.
    """
    global _last_long_line
    if len(line) < _SHORTEST_TOO_DEEP_LINE:
        try:
            return json.loads(line)
        except json.JSONDecodeError:
            raise
        except (RecursionError, ValueError):
            # Brackets too deep that so short a line cannot close, or an integer
            # too long for ``int``.
            return json.loads(_readable(line))
    last, text = _last_long_line
    if last is line:
        return json.loads(text)
    try:
        value = json.loads(line)
    except json.JSONDecodeError:
        raise
    except (RecursionError, ValueError):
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
    """``line`` as JSON :func:`parsed_cli_line` reads whole, its notices in place."""
    return json.dumps(json.loads(_cut(line), parse_int=_integer))


def _integer(digits: str) -> int | str:
    try:
        return int(digits)
    except ValueError:
        return INTEGER_NOTICE


def _cut(line: str) -> str:
    """``line`` with too deep objects and arrays replaced by a notice, read bracket by bracket."""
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
    # Left unclosed when cut off past the depth, for ``json.loads`` to refuse.
    pieces.append(notice if level > MAX_CLI_LINE_DEPTH else line[kept:])
    return "".join(pieces)


def _nested_past(value: Any, depth: int) -> bool:
    """Whether an object or array in ``value`` lies deeper than ``depth`` levels."""
    return _containers_within(value, depth) is None


def _containers_within(value: Any, depth: int) -> int | None:
    """How many objects and arrays ``value`` holds, or None if one lies deeper than ``depth``."""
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
    """The UTF-8 size of JSON ``text``, or ``None`` when it may hold a NUL or a surrogate."""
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
    # Keep incompleteness visible whichever text field the UI uses.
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
            current_bytes -= key_bytes + value_bytes + 2
        if current_bytes <= MAX_EVENT_PAYLOAD_BYTES:
            return bounded
    return bounded
