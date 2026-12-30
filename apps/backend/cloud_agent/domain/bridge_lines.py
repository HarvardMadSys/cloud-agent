"""Lines of OpenCode's and Kilo's server that a host stored as they came, as events."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any, Final

from cloud_agent_shared.step_usage import step_usage

if TYPE_CHECKING:
    from collections.abc import Mapping

#: What OpenCode and Kilo each say in place of a reason.
_NO_REASON: Final = ("unknown", "other")
_PART: Final = '"message.part.updated"'
_COMPACTED: Final = '"session.compacted"'
#: In a line that was cut to size: the call, and what it printed up to there, with the closing quote
#: if the line goes on after it. Quotes in a command or its output are escaped, so neither can look
#: like one of these.
_CALL_ID: Final = re.compile(r'"callID":\s*"([^"\\]+)"')
_OUTPUT: Final = re.compile(r'"output":\s*"((?:[^"\\]|\\u[0-9a-fA-F]{4}|\\["\\/bfnrt])*)("?)')


def bridge_event(payload: Mapping[str, Any]) -> tuple[str, dict[str, Any]] | None:
    """The type and payload of the event that a ``raw`` event's line stands for.

    That is the end of a model's answer and what it cost, all that a running command has printed so
    far, and a compaction.
    """
    text = payload.get("text")
    if "protocol" in payload or not isinstance(text, str):
        return None
    if _PART not in text and _COMPACTED not in text:
        return None
    try:
        event = json.loads(text)["event"]
        if event["type"] == "session.compacted":
            return "lifecycle", {"phase": "compact_boundary", "completed": True}
        part = event["properties"]["part"]
        kind, state = part["type"], part.get("state")
    except (ValueError, RecursionError):
        return _cut_output(text)
    except (AttributeError, KeyError, TypeError):
        return None
    if kind == "step-finish":
        usage, reason = step_usage(part), part.get("reason")
        # An answer that broke off has no counts and no reason. One whose provider counts
        # nothing has a reason.
        broke_off = usage is None and reason in _NO_REASON
        told = {"stop_reason": reason, "cost": part.get("cost"), "is_error": broke_off or None}
        return "usage", {**(usage or {}), **told}
    metadata = state.get("metadata") if isinstance(state, dict) else None
    output = metadata.get("output") if isinstance(metadata, dict) else None
    if not isinstance(output, str) or state.get("status") != "running":
        return None
    # The host names a call by its part where a call before it had the same id.
    named = {"tool_use_id": part.get("callID"), "part_id": part.get("id")}
    return "tool_output", {**named, "text": output, "reset": True}


def _cut_output(text: str) -> tuple[str, dict[str, Any]] | None:
    call, output = _CALL_ID.search(text), _OUTPUT.search(text)
    if call is None or output is None:
        return None
    printed = json.loads(f'"{output[1]}"', strict=False)
    cut = not output[2] or None
    return "tool_output", {"tool_use_id": call[1], "text": printed, "reset": True, "truncated": cut}
