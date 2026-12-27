"""Images a tool returned, carried the one way Chat Completions allows.

A ``tool`` message holds text only, so its images go, in order and named by call
id, in one ``user`` message right after that run of tool messages.

A provider refuses every image for a model that reads none, and the picture stays in the
conversation. ``without_images`` makes the request that such a model takes.
"""

from __future__ import annotations

from typing import Any


def _split(content: list[Any]) -> tuple[str, list[dict[str, Any]]]:
    texts: list[str] = []
    images: list[dict[str, Any]] = []
    for part in content:
        if isinstance(part, str):
            texts.append(part)
        elif isinstance(part, dict) and part.get("type") == "image_url":
            images.append(part)
        elif isinstance(part, dict) and isinstance(part.get("text"), str):
            texts.append(part["text"])
    return "\n".join(text for text in texts if text), images


#: How the note in a tool message ends, by what became of its images.
_ATTACHED = "; attached in the next message.]"
_LEFT_OUT = "; left out here, since this model does not read images.]"


def _note(count: int) -> str:
    noun = "an image" if count == 1 else f"{count} images"
    return f"[The tool returned {noun}{_ATTACHED}"


def move_tool_images(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``messages`` with every tool message's images moved to a user message after its run."""
    out: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []

    def flush() -> None:
        if pending:
            out.append({"role": "user", "content": list(pending)})
            pending.clear()

    for message in messages:
        content = message.get("content")
        if message.get("role") != "tool":
            flush()
            out.append(message)
            continue
        if not isinstance(content, list):
            out.append(message)
            continue
        text, images = _split(content)
        if not images:
            out.append({**message, "content": text})
            continue
        out.append(
            {**message, "content": f"{text}\n{_note(len(images))}" if text else _note(len(images))}
        )
        pending.append(
            {
                "type": "text",
                "text": f"Image output of tool call {message.get('tool_call_id', '')}:",
            }
        )
        pending.extend(images)
    flush()
    return out


_NOT_SHOWN = "[An image was left out here: this model does not read images.]"


def _is_image(part: Any) -> bool:
    return isinstance(part, dict) and part.get("type") == "image_url"


def without_images(chat: dict[str, Any]) -> dict[str, Any] | None:
    """``chat`` with a note in place of each image; ``None`` when it holds none."""
    found = False
    messages: list[dict[str, Any]] = []
    for message in chat["messages"]:
        content = message.get("content")
        if isinstance(content, list) and any(map(_is_image, content)):
            found = True
            # As one text: some text-only providers take no list of parts at all.
            texts = [_NOT_SHOWN if _is_image(part) else part.get("text") or "" for part in content]
            message = {**message, "content": "\n".join(texts)}
        elif message.get("role") == "tool" and str(content).endswith(_ATTACHED):
            message = {**message, "content": content.removesuffix(_ATTACHED) + _LEFT_OUT}
        messages.append(message)
    return {**chat, "messages": messages} if found else None
