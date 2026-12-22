"""Shape normalization for OpenAI-style chat message lists."""

from __future__ import annotations

from typing import Any


def flatten_text_content(content: Any) -> str:
    """A chat message's ``content`` as text: a string, a block, or a list of either.

    A block counts by its ``text`` key, whatever its ``type`` says.
    """
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        content = [content]
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict) and isinstance(part.get("text"), str):
                parts.append(part["text"])
        return "\n".join(p for p in parts if p)
    return "" if content is None else str(content)


def merge_leading_system_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Collapse every ``system`` message into a single leading one.

    sglang and vLLM refuse a request with more than one, or with one that is not
    first. Returns the argument itself when it is already in that shape.
    """
    systems = [m for m in messages if m.get("role") == "system"]
    if len(systems) <= 1 and (not systems or messages[0].get("role") == "system"):
        return messages
    others = [m for m in messages if m.get("role") != "system"]
    if len(systems) == 1:
        return [systems[0], *others]
    merged_text = "\n\n".join(
        t for t in (flatten_text_content(m.get("content")) for m in systems) if t
    )
    leading = dict(systems[0])
    leading["content"] = merged_text
    return [leading, *others]
