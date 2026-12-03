"""Bound event previews while retaining their attribution and incompleteness."""

from __future__ import annotations

import json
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
TRUNCATION_NOTICE = "\n\n[Content truncated: event payload exceeded 256 KiB.]"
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
    """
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
