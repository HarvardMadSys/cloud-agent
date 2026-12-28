"""What a replayed conversation holds that Chat Completions has no form for.

A client sends its whole history with every request, and keeps what an earlier model
connection or one of its own tools put there. A refusal for such an entry would fail
every later message, so an entry becomes text where the model has a use for it, and is
left out otherwise. What a request *asks for* (its tools, its server-side state) is
still the gate's to refuse.

The kinds are those that the pinned CLIs know (Codex 0.174.0's ``ResponseItem``, Claude
Code 2.1.337's content blocks). A kind that is not known here is named in its place, or
reported where nothing can stand in its place, since it could ask for something.
"""

from __future__ import annotations

import json
from collections import Counter
from typing import Any

_IMAGE_SOURCES = frozenset({"base64", "url"})
_TEXT_PARTS = frozenset({"input_text", "output_text", "text", "summary_text"})
_FORGOTTEN = (
    "[The earlier part of this conversation was summarized by another model provider, in a "
    "form this model cannot read. It was left out here.]"
)
#: Items that are only a record: what the model thought, what a provider's own tool did,
#: the tools and settings of an earlier request, Codex's snapshots of the workspace.
_RECORDS = frozenset(
    {
        "reasoning",
        "web_search_call",
        "image_generation_call",
        "tool_search_call",
        "tool_search_output",
        "additional_tools",
        "configuration_update",
        "compaction_trigger",
        "ghost_snapshot",
    }
)
_ITEMS = frozenset({None, "message", "function_call", "function_call_output"})
#: Blocks of an answer that are only a record, beside every ``*_tool_result``.
_ANSWER_RECORDS = frozenset(
    {"redacted_thinking", "server_tool_use", "mcp_tool_use", "fallback", "compaction"}
)
_MAX_KIND_CHARS = 64


def _left_out(what: str) -> str:
    return f"[{what} was left out here: this model connection carries only text and images.]"


def _kind(entry: dict[str, Any]) -> str:
    """An unknown kind as a plain word, fit for a log."""
    word = "".join(c for c in str(entry.get("type")) if c.isascii() and (c.isalnum() or c in "_-"))
    return word[:_MAX_KIND_CHARS] or "unnamed"


def _named(what: str, block: dict[str, Any]) -> str:
    name = block.get("title") or block.get("filename")
    return f'{what} "{name}"' if isinstance(name, str) and name else what


# -- Responses (Codex) -----------------------------------------------------------------


def _responses_part(part: Any) -> Any:
    if not isinstance(part, dict) or part.get("type") in _TEXT_PARTS:
        return part
    kind = part.get("type")
    if kind == "input_image" and part.get("image_url"):
        return part
    what = {
        "input_image": "An image",
        "input_audio": "A sound recording",
        "input_file": "A file",
        "encrypted_content": "An encrypted text",
    }.get(str(kind), f"Content of the kind {kind!r}")
    return {"type": "input_text", "text": _left_out(_named(what, part))}


def _responses_content(content: Any) -> Any:
    return [_responses_part(part) for part in content] if isinstance(content, list) else content


def _call(item: dict[str, Any], name: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    call = {
        "type": "function_call",
        "call_id": item.get("call_id") or item.get("id"),
        "name": name or "",
        "arguments": json.dumps(arguments, ensure_ascii=False),
    }
    return {**call, "namespace": item["namespace"]} if item.get("namespace") else call


def _responses_item(item: dict[str, Any]) -> dict[str, Any] | None:
    """The item in a kind that has a Chat form, or ``None`` when it is left out."""
    kind = item.get("type")
    if kind == "custom_tool_call":
        return _call(item, item.get("name"), {"input": item.get("input") or ""})
    if kind == "local_shell_call":
        action = item.get("action")
        command = action.get("command") if isinstance(action, dict) else None
        return _call(item, "local_shell", {"command": command or []})
    if kind == "custom_tool_call_output":
        item = {**item, "type": "function_call_output"}
    elif kind == "agent_message":
        said = {
            "type": "input_text",
            "text": f"Message from agent {item.get('author')} to {item.get('recipient')}:",
        }
        content = item.get("content")
        parts = content if isinstance(content, list) else []
        item = {"type": "message", "role": "user", "content": [said, *parts]}
    elif kind in ("compaction", "context_compaction"):
        return {"type": "message", "role": "user", "content": _FORGOTTEN}
    elif kind not in _ITEMS:
        return None
    if item.get("type") == "function_call_output":
        return {**item, "output": _responses_content(item.get("output"))}
    if item.get("type") in (None, "message"):
        return {**item, "content": _responses_content(item.get("content"))}
    return item


def _output_parts(output: Any) -> list[Any]:
    if isinstance(output, list):
        return output
    text = output if isinstance(output, str) else json.dumps(output, ensure_ascii=False)
    return [{"type": "input_text", "text": text}]


def carry_responses(body: dict[str, Any]) -> tuple[dict[str, Any], frozenset[str]]:
    """``body`` with its history in kinds that Chat Completions has, and what was unknown."""
    items = body.get("input")
    if not isinstance(items, list):
        return body, frozenset()
    unknown: set[str] = set()
    kept: list[Any] = []
    unanswered: Counter[str] = Counter()
    #: Where the last output of each call is. Codex can record more than one for a custom
    #: tool, and Chat Completions takes one. Some models use a call id again.
    outputs: dict[str, int] = {}
    for item in items:
        carried = _responses_item(item) if isinstance(item, dict) else item
        if carried is None:
            if item.get("type") not in _RECORDS:
                unknown.add(_kind(item))
            continue
        kind = carried.get("type") if isinstance(carried, dict) else None
        if kind == "function_call":
            unanswered[str(carried.get("call_id"))] += 1
        elif kind == "function_call_output":
            call_id = str(carried.get("call_id"))
            if not unanswered[call_id] and call_id in outputs:
                first = kept[outputs[call_id]]
                parts = [*_output_parts(first["output"]), *_output_parts(carried["output"])]
                kept[outputs[call_id]] = {**first, "output": parts}
                continue
            unanswered[call_id] -= 1
            outputs[call_id] = len(kept)
        kept.append(carried)
    return {**body, "input": kept}, frozenset(unknown)


# -- Messages (Claude Code) ------------------------------------------------------------


def _text(text: str) -> dict[str, Any]:
    return {"type": "text", "text": text}


def _document(block: dict[str, Any]) -> list[Any]:
    """A document's own text and images, or a note in its place."""
    source = block.get("source")
    source = source if isinstance(source, dict) else {}
    title = block.get("title")
    heading = [_text(title)] if isinstance(title, str) and title else []
    if source.get("type") == "text":
        return [*heading, _text(str(source.get("data") or ""))]
    content = source.get("content")
    if source.get("type") == "content" and isinstance(content, str):
        return [*heading, _text(content)]
    if source.get("type") == "content" and isinstance(content, list):
        return [*heading, *_blocks(content)]
    media = source.get("media_type")
    pdf = media == "application/pdf" or (source.get("type") == "url" and not media)
    note = _left_out(_named("A PDF" if pdf else "A document", block))
    return [_text(f"{note} To read it, extract its text with a tool." if pdf else note)]


def _search_result(block: dict[str, Any]) -> list[Any]:
    content = block.get("content")
    heading = " ".join(str(block[key]) for key in ("title", "source") if block.get(key))
    return [
        *([_text(heading)] if heading else []),
        *(_blocks(content) if isinstance(content, list) else []),
    ]


def _block(block: Any) -> list[Any]:
    """One block of a user's message or of a tool's result, as blocks that have a Chat form."""
    if not isinstance(block, dict):
        return [block]
    kind = block.get("type")
    if kind == "text":
        return [block]
    if kind == "image":
        source = block.get("source")
        carried = isinstance(source, dict) and source.get("type") in _IMAGE_SOURCES
        return [block if carried else _text(_left_out("An image"))]
    if kind == "document":
        return _document(block)
    if kind == "search_result":
        return _search_result(block)
    if kind == "tool_reference":
        return [_text(f"Tool found: {block.get('tool_name')}")]
    what = "A file" if kind == "container_upload" else f"Content of the kind {kind!r}"
    return [_text(_left_out(what))]


def _blocks(content: list[Any]) -> list[Any]:
    return [carried for block in content for carried in _block(block)]


def _user_block(block: Any) -> list[Any]:
    if isinstance(block, dict) and block.get("type") == "tool_result":
        content = block.get("content")
        return [{**block, "content": _blocks(content)} if isinstance(content, list) else block]
    return _block(block)


def _assistant_block(block: Any, unknown: set[str]) -> list[Any]:
    """Text, thinking and tool calls; the rest of an answer is a record of its provider's."""
    if not isinstance(block, dict) or block.get("type") in ("text", "tool_use", "thinking"):
        return [block]
    kind = str(block.get("type"))
    # A summary of what came before it, or a kind of text under another name.
    said = block.get("content" if kind == "compaction" else "text")
    if isinstance(said, str):
        return [_text(said)]
    if kind not in _ANSWER_RECORDS and not kind.endswith("_tool_result"):
        unknown.add(_kind(block))
    return []


def _system_block(block: Any, unknown: set[str]) -> list[Any]:
    if not isinstance(block, dict) or block.get("type") == "text":
        return [block]
    unknown.add(_kind(block))
    return []


def _message(message: Any, unknown: set[str]) -> Any:
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list):
        return message
    carried: list[Any] = []
    for block in content:
        if message.get("role") == "system":
            carried += _system_block(block, unknown)
        elif message.get("role") == "assistant":
            carried += _assistant_block(block, unknown)
        else:
            carried += _user_block(block)
    return {**message, "content": carried}


def carry_messages(body: dict[str, Any]) -> tuple[dict[str, Any], frozenset[str]]:
    """``body`` with its history in kinds that Chat Completions has, and what was unknown."""
    messages = body.get("messages")
    if not isinstance(messages, list):
        return body, frozenset()
    unknown: set[str] = set()
    carried = [_message(message, unknown) for message in messages]
    return {**body, "messages": carried}, frozenset(unknown)
