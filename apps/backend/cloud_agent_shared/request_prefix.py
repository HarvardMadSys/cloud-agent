"""The size of what a model request sends ahead of the conversation.

The member's loopback service measures each request's system prompt and tool
schemas as it passes and writes a record on the CLI's stderr, where the host
reads it. A record holds sizes and a fingerprint, never text.

The system prompt is what the CLI sends in its protocol's own place for one:
``system`` (Anthropic Messages), ``instructions`` and the ``system`` and
``developer`` messages that open ``input`` (Responses), or those that open
``messages`` (Chat Completions).

Standard library only (Python 3.11): the loopback service imports it from the
helper zipapp the host installs.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from cloud_agent_shared.protocol_compat import ANTHROPIC_MESSAGES, CHAT_COMPLETIONS, RESPONSES
from cloud_agent_shared.text_tokens import split_counts

RECORD_VERSION = 1
#: Starts every record line; no CLI writes an ASCII record separator first for a
#: person to read.
RECORD_MARKER = "\x1emodel-request-prefix "
#: Marker and newline included.
MAX_RECORD_BYTES = 64 * 1024
#: The largest tools are kept and the rest counted.
MAX_TOOL_ENTRIES = 200
#: A larger request body is not measured.
MAX_MEASURED_BODY_BYTES = 16 * 1024 * 1024
LABEL_CHARS = 200
MODEL_CHARS = 256
MODES = ("passthrough", "translated")
PROTOCOLS = (ANTHROPIC_MESSAGES, RESPONSES, CHAT_COMPLETIONS)
_FINGERPRINT_CHARS = 32
#: A model POST's path ends in its protocol's endpoint;
#: ``/messages/count_tokens`` and ``/responses/compact`` are not requests the
#: model answers.
_PATH_PROTOCOLS = (
    ("/chat/completions", CHAT_COMPLETIONS),
    ("/responses", RESPONSES),
    ("/messages", ANTHROPIC_MESSAGES),
)
_SYSTEM_ROLES = frozenset({"system", "developer"})


def protocol_for_path(path: str) -> str | None:
    """The model protocol a POST to ``path`` speaks, or None for any other endpoint."""
    path = path.split("?", 1)[0].rstrip("/")
    for suffix, protocol in _PATH_PROTOCOLS:
        if path.endswith(suffix):
            return protocol
    return None


def _texts(content: Any) -> list[str]:
    """The text of a message's content: a string, or the text of its parts."""
    if isinstance(content, str):
        return [content]
    if not isinstance(content, list):
        return []
    return [
        part["text"]
        for part in content
        if isinstance(part, dict) and isinstance(part.get("text"), str)
    ]


def _leading_system(items: Any) -> list[Any]:
    """The ``system`` and ``developer`` messages a message list opens with."""
    leading: list[Any] = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict) or item.get("role") not in _SYSTEM_ROLES:
            break
        leading.append(item)
    return leading


def system_prompt(protocol: str, body: dict[str, Any]) -> tuple[Any, list[str]]:
    """(the system prompt as sent, its texts) of one request ``body``."""
    if protocol == ANTHROPIC_MESSAGES:
        sent = body.get("system")
        return sent, _texts(sent)
    if protocol == RESPONSES:
        instructions = body.get("instructions")
        leading = _leading_system(body.get("input"))
        texts = [instructions] if isinstance(instructions, str) else []
        for message in leading:
            texts.extend(_texts(message.get("content")))
        return [instructions, leading], texts
    leading = _leading_system(body.get("messages"))
    return leading, [text for message in leading for text in _texts(message.get("content"))]


def _tool_name(tool: dict[str, Any]) -> str:
    function = tool.get("function")
    for value in (
        tool.get("name"),
        function.get("name") if isinstance(function, dict) else None,
        tool.get("type"),
    ):
        if isinstance(value, str) and value:
            return value[:LABEL_CHARS]
    return "tool"


def _compact(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _counts(text: str) -> list[int]:
    """``[characters, ASCII, CJK]`` of ``text``."""
    ascii_chars, cjk, _ = split_counts(text)
    return [len(text), ascii_chars, cjk]


def fingerprint(system: Any, tools: Any) -> str:
    """Names one exact prefix: the system prompt and tools as sent, in order."""
    canonical = json.dumps(
        {"system": system, "tools": tools}, ensure_ascii=False, sort_keys=True, default=str
    )
    return hashlib.sha256(canonical.encode("utf-8", "surrogatepass")).hexdigest()[
        :_FINGERPRINT_CHARS
    ]


def measure(protocol: str, body: Any, *, mode: str) -> dict[str, Any] | None:
    """The whole record of one request's prefix; None for a body that is no model request."""
    if protocol not in PROTOCOLS or mode not in MODES or not isinstance(body, dict):
        return None
    sent, texts = system_prompt(protocol, body)
    tools = body.get("tools")
    tools = [tool for tool in tools if isinstance(tool, dict)] if isinstance(tools, list) else []
    system = [0, 0, 0]
    for text in texts:
        system = [a + b for a, b in zip(system, _counts(text), strict=True)]
    sized = sorted(
        ((_tool_name(tool), _counts(_compact(tool))) for tool in tools),
        key=lambda named: -named[1][0],
    )
    totals = [sum(counts[index] for _, counts in sized) for index in range(3)]
    entries: list[list[Any]] = [[name, *counts] for name, counts in sized]
    model = body.get("model")
    return {
        "v": RECORD_VERSION,
        "fp": fingerprint(sent, tools),
        "protocol": protocol,
        "mode": mode,
        "model": model[:MODEL_CHARS] if isinstance(model, str) and model else None,
        "system": {"chars": system[0], "ascii": system[1], "cjk": system[2], "parts": len(texts)},
        "tools": {"count": len(tools), "chars": totals[0], "ascii": totals[1], "cjk": totals[2]},
        "entries": entries[:MAX_TOOL_ENTRIES],
        "entries_omitted": max(0, len(entries) - MAX_TOOL_ENTRIES),
    }


def record_line(record: dict[str, Any]) -> bytes:
    """One record as the line the meter writes."""
    return (RECORD_MARKER + _compact(record) + "\n").encode("utf-8", "surrogatepass")


def _whole(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _part(value: Any, keys: tuple[str, ...]) -> dict[str, int] | None:
    if not isinstance(value, dict):
        return None
    counts = {key: _whole(value.get(key)) for key in keys}
    if any(count is None for count in counts.values()):
        return None
    return {key: count for key, count in counts.items() if count is not None}


def _entry(value: Any) -> list[Any] | None:
    if not isinstance(value, list) or len(value) != 4 or not isinstance(value[0], str):
        return None
    counts = [_whole(count) for count in value[1:]]
    if any(count is None for count in counts):
        return None
    return [value[0][:LABEL_CHARS], *counts]


def read_record(line: str) -> dict[str, Any] | None:
    """A record from one stderr line, checked and bounded; None for anything else."""
    if not line.startswith(RECORD_MARKER) or len(line.encode("utf-8", "replace")) > (
        MAX_RECORD_BYTES
    ):
        return None
    try:
        value = json.loads(line[len(RECORD_MARKER) :])
    except (ValueError, RecursionError):
        return None
    if not isinstance(value, dict) or value.get("v") != RECORD_VERSION:
        return None
    fp = value.get("fp")
    if not isinstance(fp, str) or not 0 < len(fp) <= 64 or not fp.isalnum():
        return None
    if value.get("repeat") is True:
        return {"fp": fp, "repeat": True}
    return _whole_record(value, fp)


def _whole_record(value: dict[str, Any], fp: str) -> dict[str, Any] | None:
    system = _part(value.get("system"), ("chars", "ascii", "cjk", "parts"))
    tools = _part(value.get("tools"), ("count", "chars", "ascii", "cjk"))
    entries = value.get("entries")
    omitted = _whole(value.get("entries_omitted"))
    if (
        value.get("protocol") not in PROTOCOLS
        or value.get("mode") not in MODES
        or system is None
        or tools is None
        or omitted is None
        or not isinstance(entries, list)
        or len(entries) > MAX_TOOL_ENTRIES
    ):
        return None
    checked = [_entry(entry) for entry in entries]
    if any(entry is None for entry in checked):
        return None
    model = value.get("model")
    return {
        "fp": fp,
        "protocol": value["protocol"],
        "mode": value["mode"],
        "model": model[:MODEL_CHARS] if isinstance(model, str) and model else None,
        "system": system,
        "tools": tools,
        "entries": checked,
        "entries_omitted": omitted,
    }
