"""What OpenCode and Kilo report of one model request, in its ``step-finish`` part."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

#: Starts the ``usage_id`` of such a request, which ends with its part's id.
STEP_USAGE_ID = "step:"


def _count(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def step_usage(part: Mapping[str, Any]) -> dict[str, Any] | None:
    """A ``step-finish`` part as a ``usage`` payload; ``None`` when it counted nothing.

    The CLI counts reasoning beside the output, and writes 0 for what an endpoint left out.
    The payload's output includes the reasoning, as every other agent's does.
    """
    tokens = part.get("tokens")
    tokens = tokens if isinstance(tokens, Mapping) else {}
    cache = tokens.get("cache")
    cache = cache if isinstance(cache, Mapping) else {}
    given, written, reasoning = (
        _count(tokens.get(key)) for key in ("input", "output", "reasoning")
    )
    read, stored = _count(cache.get("read")), _count(cache.get("write"))
    part_id = part.get("id")
    if (
        given is None
        or not any((given, written, reasoning, read, stored))
        or not isinstance(part_id, str)
        or not part_id
    ):
        return None
    output = None if written is None else written + (reasoning or 0)
    return {
        "input_tokens": given,
        "output_tokens": output,
        "cache_read_tokens": read,
        "cache_write_tokens": stored,
        "reasoning_output_tokens": reasoning,
        "usage_id": f"{STEP_USAGE_ID}{part_id}",
        "text": f"{given} in / {output or 0} out tokens",
    }


def stored_step_usage(text: str) -> dict[str, Any] | None:
    """The usage in a stored bridge line, as chats hold it from before the host counted steps."""
    try:
        line = json.loads(text)
        event = line["event"]
        part = event["properties"]["part"]
        if event["type"] != "message.part.updated" or part["type"] != "step-finish":
            return None
    except (ValueError, KeyError, TypeError):
        return None
    return step_usage(part)
