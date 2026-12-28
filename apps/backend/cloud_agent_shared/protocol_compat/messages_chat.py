"""Anthropic Messages requests and answers, as Chat Completions ones and back. No I/O."""

from __future__ import annotations

import json
import uuid
from typing import TYPE_CHECKING, Any

from ._token_utils import extract_cache_tokens, usage_count

if TYPE_CHECKING:
    from collections.abc import Iterator


def anthropic_request_to_openai(
    body: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Return a Messages request's chat messages, and its other fields as chat parameters."""
    body = normalize_inline_system(body)
    messages: list[dict[str, Any]] = []

    if system_text := _flatten_system(body.get("system")):
        messages.append({"role": "system", "content": system_text})

    for msg in body.get("messages", []):
        if isinstance(msg, dict):
            messages.extend(_translate_message(msg))

    return messages, _translate_params(body)


def normalize_inline_system(body: dict[str, Any]) -> dict[str, Any]:
    """Move every ``role: "system"`` message out of ``messages``.

    Clients send them there although the format reserves a top-level field, and
    strict providers refuse one after a user message. Before the first message
    it joins ``system``. A later one becomes a ``<system-reminder>`` block in the
    user message beside it, or in one of its own: hoisted, it would change the
    start of the prompt and miss the prefix cache for the whole conversation.
    """
    messages = body.get("messages")
    if not isinstance(messages, list) or not any(_is_system_message(m) for m in messages):
        return body

    hoisted, kept = _split_inline_system(messages)
    normalized = dict(body)
    normalized["messages"] = kept
    if hoisted:
        existing = body.get("system")
        if isinstance(existing, str):
            hoisted.insert(0, {"type": "text", "text": existing})
        elif isinstance(existing, list):
            hoisted[:0] = existing
        normalized["system"] = hoisted
    return normalized


def _split_inline_system(messages: list[Any]) -> tuple[list[dict[str, Any]], list[Any]]:
    """The leading system blocks to hoist, and the messages with later ones as reminders."""
    hoisted: list[dict[str, Any]] = []
    kept: list[Any] = []
    pending: list[dict[str, Any]] = []
    # The latest message in `kept`; a non-dict entry is no message.
    previous = -1
    for message in messages:
        if not isinstance(message, dict):
            kept.append(message)
            continue
        if message.get("role") != "system":
            if pending:
                if message.get("role") == "user":
                    message = _with_reminders(message, pending, at_end=False)
                else:
                    kept.append({"role": "user", "content": pending})
                pending = []
            kept.append(message)
            previous = len(kept) - 1
            continue
        blocks = _system_text_blocks(message.get("content"))
        if previous < 0:
            hoisted.extend(blocks)
        elif blocks:
            reminders = [_as_system_reminder(b) for b in blocks]
            if kept[previous].get("role") == "user":
                kept[previous] = _with_reminders(kept[previous], reminders, at_end=True)
            else:
                pending.extend(reminders)
    if pending:
        kept.append({"role": "user", "content": pending})
    return hoisted, kept


def _is_system_message(message: Any) -> bool:
    return isinstance(message, dict) and message.get("role") == "system"


def _system_text_blocks(content: Any) -> list[dict[str, Any]]:
    """A system message's non-empty text blocks; nothing else has a place in a system field."""
    if isinstance(content, str):
        return [{"type": "text", "text": content}] if content else []
    if isinstance(content, list):
        return [
            b for b in content if isinstance(b, dict) and b.get("type") == "text" and b.get("text")
        ]
    return []


def _as_system_reminder(block: dict[str, Any]) -> dict[str, Any]:
    return {**block, "text": f"<system-reminder>\n{block['text']}\n</system-reminder>"}


def _with_reminders(
    message: dict[str, Any], reminders: list[dict[str, Any]], *, at_end: bool
) -> dict[str, Any]:
    """Return a copy of user ``message`` carrying ``reminders``.

    When not at the end, they go after any leading ``tool_result`` blocks, whose
    ``tool`` messages must directly follow the assistant's ``tool_calls``.
    """
    content = message.get("content")
    if isinstance(content, str):
        blocks: list[Any] = [{"type": "text", "text": content}] if content else []
    elif isinstance(content, list):
        blocks = list(content)
    elif isinstance(content, dict):
        blocks = [content]
    else:
        blocks = []
    if at_end:
        split = len(blocks)
    else:
        split = 0
        while split < len(blocks) and _is_tool_result(blocks[split]):
            split += 1
    return {**message, "content": [*blocks[:split], *reminders, *blocks[split:]]}


def _is_tool_result(block: Any) -> bool:
    return isinstance(block, dict) and block.get("type") == "tool_result"


def _flatten_system(system: Any) -> str | None:
    if not system:
        return None
    if isinstance(system, str):
        return system
    if isinstance(system, list):
        parts = []
        for block in system:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(block.get("text", ""))
        return "\n\n".join(p for p in parts if p) or None
    return None


def _normalize_tool_input(raw: Any) -> dict[str, Any]:
    """The input as an object, or an empty one.

    Clients can echo a malformed raw string, and one poisoned historical call
    must not wedge every later turn.
    """
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (ValueError, RecursionError):
            return {}
        if isinstance(parsed, dict):
            return parsed
    return {}


def _translate_message(msg: dict[str, Any]) -> list[dict[str, Any]]:
    """One Anthropic message as chat messages, each ``tool_result`` as a ``tool`` one."""
    role = msg.get("role")
    content = msg.get("content")

    if isinstance(content, str):
        return [{"role": role, "content": content}]

    if not isinstance(content, list):
        return [{"role": role, "content": ""}]

    text_parts: list[dict[str, Any]] = []
    tool_calls: list[dict[str, Any]] = []
    tool_results: list[dict[str, Any]] = []
    text_only_buffer: list[str] = []

    for block in content:
        _bucket_block(block, text_parts, tool_calls, tool_results, text_only_buffer)

    # Tool messages must directly follow the assistant's tool_calls, so they go
    # before any text of the same turn, such as a <system-reminder>.
    out = tool_results
    thinking = "".join(
        str(block.get("thinking") or "")
        for block in content
        if isinstance(block, dict) and block.get("type") == "thinking"
    )
    has_image = any(p.get("type") == "image_url" for p in text_parts)
    if text_parts or tool_calls:
        primary: dict[str, Any] = {"role": role}
        if has_image:
            primary["content"] = text_parts
        else:
            joined = "\n\n".join(t for t in text_only_buffer if t)
            primary["content"] = joined if text_only_buffer else None
        if tool_calls:
            primary["tool_calls"] = tool_calls
        if thinking:
            primary["reasoning_content"] = thinking
        out.append(primary)

    return out


def _bucket_block(
    block: Any,
    text_parts: list[dict[str, Any]],
    tool_calls: list[dict[str, Any]],
    tool_results: list[dict[str, Any]],
    text_only_buffer: list[str],
) -> None:
    """Sort one content block into its chat bucket; ``gate.py`` refused what this ignores."""
    if isinstance(block, str):
        text_parts.append({"type": "text", "text": block})
        text_only_buffer.append(block)
        return
    if not isinstance(block, dict):
        return
    btype = block.get("type")

    if btype == "text":
        text_parts.append({"type": "text", "text": block.get("text", "")})
        text_only_buffer.append(block.get("text", ""))

    elif btype == "image":
        url = _image_block_to_url(block.get("source", {}))
        if url is not None:
            text_parts.append({"type": "image_url", "image_url": {"url": url}})

    elif btype == "tool_use":
        tool_calls.append(
            {
                "id": block.get("id", ""),
                "type": "function",
                "function": {
                    "name": block.get("name", ""),
                    "arguments": json.dumps(_normalize_tool_input(block.get("input", {}))),
                },
            }
        )

    elif btype == "tool_result":
        content = block.get("content")
        result_text = _flatten_tool_result_content(content)
        if block.get("is_error"):
            # OpenAI tool messages have no error flag.
            result_text = f"[tool error]\n{result_text}" if result_text else "[tool error]"
        images = _tool_result_images(content)
        tool_results.append(
            {
                "role": "tool",
                "tool_call_id": block.get("tool_use_id", ""),
                # ``tool_images`` moves the parts to the user message after the
                # tool messages.
                "content": [{"type": "text", "text": result_text}, *images]
                if images
                else result_text,
            }
        )


def _image_block_to_url(source: dict[str, Any]) -> str | None:
    src_type = source.get("type")
    if src_type == "url":
        return source.get("url")
    if src_type == "base64":
        media_type = source.get("media_type", "application/octet-stream")
        data = source.get("data", "")
        return f"data:{media_type};base64,{data}"
    return None


def _tool_result_images(content: Any) -> list[dict[str, Any]]:
    """The tool result's image blocks as chat image parts, in order."""
    if not isinstance(content, list):
        return []
    parts: list[dict[str, Any]] = []
    for block in content:
        if isinstance(block, dict) and block.get("type") == "image":
            url = _image_block_to_url(block.get("source") or {})
            if url is not None:
                parts.append({"type": "image_url", "image_url": {"url": url}})
    return parts


def _flatten_tool_result_content(content: Any) -> str:
    """The text of an Anthropic ``tool_result``, joined with newlines."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if not isinstance(block, dict):
                continue
            btype = block.get("type")
            if btype == "text":
                text_val = block.get("text")
                if isinstance(text_val, str):
                    parts.append(text_val)
        return "\n".join(p for p in parts if p)
    return ""


def _translate_params(body: dict[str, Any]) -> dict[str, Any]:
    params: dict[str, Any] = {}
    if body.get("max_tokens") is not None:
        params["max_tokens"] = body["max_tokens"]
    if body.get("temperature") is not None:
        params["temperature"] = body["temperature"]
    if body.get("top_p") is not None:
        params["top_p"] = body["top_p"]
    if body.get("stop_sequences") is not None:
        params["stop"] = body["stop_sequences"]
    if body.get("stream"):
        params["stream"] = True
    if body.get("tools"):
        params["tools"] = [_translate_tool(t) for t in body["tools"]]
    if "tool_choice" in body:
        tc = _translate_tool_choice(body["tool_choice"])
        if tc is not None:
            params["tool_choice"] = tc
    return params


def _translate_tool_choice(tc: Any) -> Any:
    """Translate Anthropic tool_choice to OpenAI tool_choice format."""
    if not isinstance(tc, dict):
        return None
    t = tc.get("type")
    if t == "auto":
        return "auto"
    if t == "any":
        return "required"
    if t == "tool" and tc.get("name"):
        return {"type": "function", "function": {"name": tc["name"]}}
    return None


def _translate_tool(tool: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": tool.get("name", ""),
            "description": tool.get("description", ""),
            "parameters": tool.get("input_schema", {"type": "object", "properties": {}}),
        },
    }


_FINISH_REASON_MAP = {
    "stop": "end_turn",
    "length": "max_tokens",
    "tool_calls": "tool_use",
    "content_filter": "refusal",
}


def _parse_tool_arguments(raw: Any) -> dict[str, Any]:
    """A tool call's ``arguments`` as an object; some deployments return one already decoded."""
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw or "{}")
    except (json.JSONDecodeError, TypeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def openai_response_to_anthropic(resp: dict[str, Any], *, model: str) -> dict[str, Any]:
    """Translate an OpenAI ChatCompletion response to Anthropic Messages format."""
    choice = (resp.get("choices") or [{}])[0]
    message = choice.get("message") or {}
    content_blocks: list[dict[str, Any]] = []

    # Without it, an answer cut short while thinking would be empty.
    reasoning = message.get("reasoning_content")
    if reasoning:
        content_blocks.append({"type": "thinking", "thinking": reasoning, "signature": ""})

    text = message.get("content")
    if text:
        content_blocks.append({"type": "text", "text": text})

    for tc in message.get("tool_calls") or []:
        fn = tc.get("function") or {}
        content_blocks.append(
            {
                "type": "tool_use",
                "id": tc.get("id", ""),
                "name": fn.get("name", ""),
                "input": _parse_tool_arguments(fn.get("arguments")),
            }
        )

    finish = choice.get("finish_reason") or "stop"
    stop_reason = _FINISH_REASON_MAP.get(finish, "end_turn")
    # Some providers finish a tool call with "stop". One truncated at max_tokens
    # stays max_tokens, so it does not look complete.
    if stop_reason == "end_turn" and any(b.get("type") == "tool_use" for b in content_blocks):
        stop_reason = "tool_use"

    raw_id = resp.get("id") or ""
    if raw_id.startswith("msg_"):
        msg_id = raw_id
    elif raw_id:
        msg_id = f"msg_{raw_id}"
    else:
        msg_id = f"msg_{uuid.uuid4().hex[:24]}"

    usage_in = resp.get("usage") or {}
    cache_read, cache_write = extract_cache_tokens(usage_in)
    prompt_tokens = int(usage_in.get("prompt_tokens", 0) or 0)
    # OpenAI's prompt_tokens includes cached tokens; Anthropic's input_tokens
    # does not.
    input_tokens = max(0, prompt_tokens - (cache_read or 0) - (cache_write or 0))
    anthropic_usage: dict[str, int] = {
        "input_tokens": input_tokens,
        "output_tokens": int(usage_in.get("completion_tokens", 0) or 0),
    }
    if cache_read is not None:
        anthropic_usage["cache_read_input_tokens"] = cache_read
    if cache_write is not None:
        anthropic_usage["cache_creation_input_tokens"] = cache_write

    return {
        "id": msg_id,
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": content_blocks,
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": anthropic_usage,
    }


def _is_whole_object(pieces: list[str]) -> bool:
    """Whether a call's argument fragments so far make one JSON object."""
    # Asked for each piece of text that waits, so the whole is parsed only when it can have ended.
    last = next((piece.rstrip() for piece in reversed(pieces) if piece.strip()), "")
    if not last.endswith("}"):
        return False
    try:
        return isinstance(json.loads("".join(pieces)), dict)
    except json.JSONDecodeError:
        return False


class OpenAIToAnthropicStreamTranslator:
    """Feed OpenAI SSE chunks, read Anthropic SSE frames, then :meth:`finalize`.

    OpenAI reports usage only in its last chunk, so ``message_start`` carries
    zeros and the terminal ``message_delta`` the real counts.
    """

    def __init__(self, *, model: str) -> None:
        self.model = model
        self._message_id = f"msg_{uuid.uuid4().hex[:24]}"
        self._started = False
        self._closed = False
        self._current_thinking_index: int | None = None
        self._current_text_index: int | None = None
        #: The open tool blocks' Anthropic index, by OpenAI tool index.
        self._tool_blocks: dict[int, int] = {}
        #: Every tool call's arguments so far, by OpenAI tool index.
        self._tool_arguments: dict[int, list[str]] = {}
        #: Thinking and text, by kind, that wait for an open call's arguments to be whole.
        self._held: list[tuple[str, str]] = []
        self._next_index = 0
        self._finish_reason: str | None = None
        self._usage: dict[str, int] = {"input_tokens": 0, "output_tokens": 0}
        self._buffer = b""

    def feed(self, chunk: bytes) -> Iterator[bytes]:
        """Consume one OpenAI SSE chunk and yield zero or more Anthropic SSE frames."""
        self._buffer += chunk
        while b"\n\n" in self._buffer:
            frame, self._buffer = self._buffer.split(b"\n\n", 1)
            yield from self._handle_frame(frame)

    def finalize(self) -> Iterator[bytes]:
        """Close what is open and emit the terminal message_delta and message_stop."""
        if self._closed:
            return
        if not self._started:
            yield from self._emit_message_start()
        yield from self._emit_held()
        yield from self._close_blocks()
        stop_reason = _FINISH_REASON_MAP.get(self._finish_reason or "stop", "end_turn")
        # As in ``openai_response_to_anthropic``: a tool call finished with "stop".
        if stop_reason == "end_turn" and self._tool_arguments:
            stop_reason = "tool_use"
        yield self._sse(
            "message_delta",
            {
                "type": "message_delta",
                "delta": {"stop_reason": stop_reason, "stop_sequence": None},
                "usage": dict(self._usage),
            },
        )
        yield self._sse("message_stop", {"type": "message_stop"})
        self._closed = True

    def _handle_frame(self, frame: bytes) -> Iterator[bytes]:
        for line in frame.split(b"\n"):
            if not line.startswith(b"data: "):
                continue
            payload = line[len(b"data: ") :].strip()
            if not payload or payload == b"[DONE]":
                continue
            try:
                obj = json.loads(payload)
            except json.JSONDecodeError:
                continue
            yield from self._handle_chunk(obj)

    def _handle_chunk(self, obj: dict[str, Any]) -> Iterator[bytes]:
        usage = obj.get("usage")
        if usage:
            cache_read, cache_write = extract_cache_tokens(usage)
            prompt_tokens = usage_count(usage.get("prompt_tokens"), field="prompt_tokens")
            input_tokens = max(0, prompt_tokens - (cache_read or 0) - (cache_write or 0))
            if "prompt_tokens" in usage:
                self._usage["input_tokens"] = input_tokens
            if usage.get("completion_tokens") is not None:
                self._usage["output_tokens"] = usage_count(
                    usage["completion_tokens"], field="completion_tokens"
                )
            if cache_read is not None:
                self._usage["cache_read_input_tokens"] = cache_read
            if cache_write is not None:
                self._usage["cache_creation_input_tokens"] = cache_write

        choices = obj.get("choices") or []
        if not choices:
            return
        choice = choices[0]
        delta = choice.get("delta") or {}

        if not self._started:
            yield from self._emit_message_start()

        yield from self._handle_delta(delta)

        fr = choice.get("finish_reason")
        if fr:
            self._finish_reason = fr

    def _handle_delta(self, delta: dict[str, Any]) -> Iterator[bytes]:
        reasoning = (
            delta.get("reasoning_content") or delta.get("reasoning") or delta.get("thinking")
        )
        if isinstance(reasoning, str) and reasoning:
            self._held.append(("thinking", reasoning))

        text = delta.get("content")
        if text:
            self._held.append(("text", text))

        # Before the calls when none is in the middle of its arguments, else once they are whole.
        if self._held and self._arguments_whole():
            yield from self._emit_held()
        for tc in delta.get("tool_calls") or []:
            yield from self._emit_tool_call_delta(tc)
        if self._held and self._arguments_whole():
            yield from self._emit_held()

    def _arguments_whole(self) -> bool:
        """Whether no open tool block still lacks a part of its arguments.

        Text closes the open tool blocks, and some providers send a line break before a call's last
        brace. A block closed there would leave the brace to start a second call, without a name.
        """
        return all(_is_whole_object(self._tool_arguments[idx]) for idx in self._tool_blocks)

    def _emit_held(self) -> Iterator[bytes]:
        held, self._held = self._held, []
        for kind, text in held:
            yield from self._emit_thinking(text) if kind == "thinking" else self._emit_text(text)

    def _start_block(self, index: int, block: dict[str, Any]) -> bytes:
        payload = {"type": "content_block_start", "index": index, "content_block": block}
        return self._sse("content_block_start", payload)

    def _delta(self, index: int, delta: dict[str, Any]) -> bytes:
        payload = {"type": "content_block_delta", "index": index, "delta": delta}
        return self._sse("content_block_delta", payload)

    def _close_blocks(self, *, tools: bool = True) -> Iterator[bytes]:
        """Close the open thinking and text blocks; tool blocks may stay open together."""
        indexes = [self._current_thinking_index, self._current_text_index]
        self._current_thinking_index = self._current_text_index = None
        if tools:
            indexes += self._tool_blocks.values()
            self._tool_blocks.clear()
        for index in indexes:
            if index is not None:
                payload = {"type": "content_block_stop", "index": index}
                yield self._sse("content_block_stop", payload)

    def _take_index(self) -> int:
        self._next_index += 1
        return self._next_index - 1

    def _emit_message_start(self) -> Iterator[bytes]:
        self._started = True
        yield self._sse(
            "message_start",
            {
                "type": "message_start",
                "message": {
                    "id": self._message_id,
                    "type": "message",
                    "role": "assistant",
                    "model": self.model,
                    "content": [],
                    "stop_reason": None,
                    "stop_sequence": None,
                    "usage": dict(self._usage),
                },
            },
        )

    def _emit_thinking(self, text: str) -> Iterator[bytes]:
        if self._current_thinking_index is None:
            yield from self._close_blocks()
            self._current_thinking_index = self._take_index()
            yield self._start_block(
                self._current_thinking_index,
                {"type": "thinking", "thinking": "", "signature": ""},
            )
        yield self._delta(
            self._current_thinking_index, {"type": "thinking_delta", "thinking": text}
        )

    def _emit_text(self, text: str) -> Iterator[bytes]:
        if self._current_text_index is None:
            yield from self._close_blocks()
            self._current_text_index = self._take_index()
            yield self._start_block(self._current_text_index, {"type": "text", "text": ""})
        yield self._delta(self._current_text_index, {"type": "text_delta", "text": text})

    def _emit_tool_call_delta(self, tc: dict[str, Any]) -> Iterator[bytes]:
        idx = tc.get("index", 0)
        fn = tc.get("function") or {}
        if idx not in self._tool_blocks:
            if idx in self._tool_arguments and not fn.get("name"):
                return  # White space after a call whose arguments were whole.
            yield from self._close_blocks(tools=False)
            self._tool_blocks[idx] = self._take_index()
            self._tool_arguments[idx] = []
            yield self._start_block(
                self._tool_blocks[idx],
                {
                    "type": "tool_use",
                    "id": tc.get("id", ""),
                    "name": fn.get("name", ""),
                    "input": {},
                },
            )
        partial = fn.get("arguments")
        # Some providers send the whole arguments object in one delta.
        if isinstance(partial, dict):
            partial = json.dumps(partial)
        if partial and isinstance(partial, str):
            self._tool_arguments[idx].append(partial)
            yield self._delta(
                self._tool_blocks[idx], {"type": "input_json_delta", "partial_json": partial}
            )

    def _sse(self, event: str, payload: dict[str, Any]) -> bytes:
        return f"event: {event}\ndata: {json.dumps(payload)}\n\n".encode()
