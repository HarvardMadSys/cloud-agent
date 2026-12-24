"""Responses API requests and answers, as Chat Completions ones and back. No I/O."""

from __future__ import annotations

import io
import json
import time
import uuid
from typing import TYPE_CHECKING, Any

from ._token_utils import normalize_usage

if TYPE_CHECKING:
    from collections.abc import Iterator


def new_response_id() -> str:
    """Return a fresh Responses object id (``resp_...``)."""
    return f"resp_{uuid.uuid4().hex}"


def _msg_item_id() -> str:
    return f"msg_{uuid.uuid4().hex}"


def _fc_item_id() -> str:
    return f"fc_{uuid.uuid4().hex}"


def _reasoning_item_id() -> str:
    return f"rs_{uuid.uuid4().hex}"


def _content_parts_to_text_or_blocks(content: Any) -> Any:
    """Responses content as chat content, a lone text part collapsed to a plain string."""
    if content is None:
        return None
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return content

    blocks: list[dict[str, Any]] = []
    for part in content:
        if isinstance(part, str):
            blocks.append({"type": "text", "text": part})
            continue
        if not isinstance(part, dict):
            continue
        ptype = part.get("type")
        if ptype in ("input_text", "output_text", "text", "summary_text"):
            blocks.append({"type": "text", "text": part.get("text", "")})
        elif ptype in ("input_image", "image_url", "image"):
            image = _image_part_to_block(part)
            if image is not None:
                blocks.append(image)

    if not blocks:
        return ""
    if len(blocks) == 1 and blocks[0].get("type") == "text":
        return blocks[0]["text"]
    return blocks


def _image_part_to_block(part: dict[str, Any]) -> dict[str, Any] | None:
    """One image part as a chat ``image_url`` block, or ``None`` without a URL."""
    image_url = part.get("image_url")
    detail = part.get("detail")
    if isinstance(image_url, str):
        url_obj: dict[str, Any] = {"url": image_url}
    elif isinstance(image_url, dict):
        url_obj = dict(image_url)
    else:
        return None
    if detail and "detail" not in url_obj:
        url_obj["detail"] = detail
    return {"type": "image_url", "image_url": url_obj}


def _function_call_output_to_content(output: Any) -> Any:
    """A tool's output as chat tool content: parts as message content is, others serialized."""
    if isinstance(output, str):
        return output
    if isinstance(output, list):
        return _content_parts_to_text_or_blocks(output)
    return json.dumps(output)


def responses_input_to_messages(
    input_value: Any, *, instructions: str | None = None
) -> list[dict[str, Any]]:
    """Translate the Responses ``input`` and ``instructions`` to chat messages.

    A ``function_call`` joins the assistant message before it, and its output
    becomes a ``tool`` message.
    """
    messages: list[dict[str, Any]] = []
    if instructions:
        messages.append({"role": "system", "content": instructions})

    if input_value is None:
        return messages

    if isinstance(input_value, str):
        messages.append({"role": "user", "content": input_value})
        return messages

    if not isinstance(input_value, list):
        # Be permissive: stringify anything unexpected as a user turn.
        messages.append({"role": "user", "content": str(input_value)})
        return messages

    for item in input_value:
        if not isinstance(item, dict):
            if isinstance(item, str):
                messages.append({"role": "user", "content": item})
            continue
        _append_input_item(messages, item)
    return messages


def _append_input_item(messages: list[dict[str, Any]], item: dict[str, Any]) -> None:
    """Append one input item as chat; ``reasoning`` has no chat form and is skipped."""
    itype = item.get("type")
    if itype in (None, "message"):
        role = item.get("role", "user")
        if role == "developer":
            role = "system"
        content = _content_parts_to_text_or_blocks(item.get("content"))
        messages.append({"role": role, "content": content})
    elif itype == "function_call":
        tool_call = {
            "id": item.get("call_id") or item.get("id") or "",
            "type": "function",
            "function": {
                "name": item.get("name", ""),
                "arguments": item.get("arguments", "") or "",
            },
        }
        # Attach to a trailing assistant message with no content, or open one.
        if messages and messages[-1].get("role") == "assistant" and not messages[-1].get("content"):
            messages[-1].setdefault("tool_calls", []).append(tool_call)
        else:
            messages.append({"role": "assistant", "content": None, "tool_calls": [tool_call]})
    elif itype == "function_call_output":
        messages.append(
            {
                "role": "tool",
                "tool_call_id": item.get("call_id") or item.get("id") or "",
                "content": _function_call_output_to_content(item.get("output")),
            }
        )


def _convert_tools(tools: Any) -> list[dict[str, Any]]:
    """Function tools with their schema nested as chat has it; ``gate.py`` refused the rest."""
    chat_tools: list[dict[str, Any]] = []
    for tool in tools if isinstance(tools, list) else []:
        if not isinstance(tool, dict) or tool.get("type", "function") != "function":
            continue
        if "function" in tool and "name" not in tool:
            chat_tools.append(tool)
            continue
        optional = ("description", "parameters", "strict")
        fn = {"name": tool.get("name", "")} | {
            key: tool[key] for key in optional if tool.get(key) is not None
        }
        chat_tools.append({"type": "function", "function": fn})
    return chat_tools


def _convert_tool_choice(tool_choice: Any) -> Any:
    """Translate a Responses ``tool_choice`` to the chat-completions form."""
    if isinstance(tool_choice, str):
        return tool_choice  # "auto" | "none" | "required"
    if isinstance(tool_choice, dict):
        if tool_choice.get("type") == "function":
            func = tool_choice.get("function")
            name = tool_choice.get("name") or (func.get("name") if isinstance(func, dict) else None)
            if name:
                return {"type": "function", "function": {"name": name}}
        return tool_choice
    return tool_choice


def _convert_text_format(text: Any) -> dict[str, Any] | None:
    """Translate Responses ``text.format`` to a chat ``response_format``."""
    if not isinstance(text, dict):
        return None
    fmt = text.get("format")
    if not isinstance(fmt, dict):
        return None
    ftype = fmt.get("type")
    if ftype == "json_object":
        return {"type": "json_object"}
    if ftype == "json_schema":
        keys = ("name", "schema", "strict", "description")
        json_schema = {key: fmt[key] for key in keys if fmt.get(key) is not None}
        return {"type": "json_schema", "json_schema": json_schema}
    return None


def responses_request_to_chat_params(body: dict[str, Any]) -> dict[str, Any]:
    """The chat parameters of a Responses request, without its model, messages or effort."""
    params: dict[str, Any] = {}
    if body.get("max_output_tokens") is not None:
        params["max_tokens"] = body["max_output_tokens"]
    for key in (
        "temperature",
        "top_p",
        "stop",
        "seed",
        "frequency_penalty",
        "presence_penalty",
        "stream",
    ):
        if body.get(key) is not None:
            params[key] = body[key]
    response_format = _convert_text_format(body.get("text"))
    if response_format is not None:
        params["response_format"] = response_format
    chat_tools = _convert_tools(body.get("tools"))
    if chat_tools:
        params["tools"] = chat_tools
    if body.get("tool_choice") is not None:
        params["tool_choice"] = _convert_tool_choice(body["tool_choice"])
    return params


def _map_status(finish_reason: str | None) -> tuple[str, dict[str, Any] | None]:
    """Map a chat ``finish_reason`` to a Responses ``(status, incomplete)``."""
    if finish_reason == "length":
        return "incomplete", {"reason": "max_output_tokens"}
    if finish_reason == "content_filter":
        return "incomplete", {"reason": "content_filter"}
    return "completed", None


def _map_usage(chat_usage: dict[str, Any] | None) -> dict[str, Any] | None:
    """Translate chat ``usage`` to the Responses usage shape."""
    if not chat_usage:
        return None
    input_tokens = int(chat_usage.get("prompt_tokens", 0) or 0)
    output_tokens = int(chat_usage.get("completion_tokens", 0) or 0)
    total = int(chat_usage.get("total_tokens", input_tokens + output_tokens) or 0)
    normalized = normalize_usage(chat_usage) or {}
    cached = normalized.get("cache_read_tokens")
    details = normalized.get("completion_tokens_details") or {}
    reasoning = normalized.get("reasoning_tokens") or details.get("reasoning_tokens") or 0
    return {
        "input_tokens": input_tokens,
        "input_tokens_details": {"cached_tokens": cached or 0},
        "output_tokens": output_tokens,
        "output_tokens_details": {"reasoning_tokens": int(reasoning)},
        "total_tokens": total,
    }


def _output_items_from_message(message: dict[str, Any]) -> list[dict[str, Any]]:
    """A Responses ``message`` item for the text and a ``function_call`` for each call."""
    output: list[dict[str, Any]] = []
    content = message.get("content")
    if isinstance(content, str) and content:
        output.append(
            {
                "type": "message",
                "id": _msg_item_id(),
                "status": "completed",
                "role": "assistant",
                "content": [{"type": "output_text", "text": content, "annotations": []}],
            }
        )
    for tc in message.get("tool_calls") or []:
        if not isinstance(tc, dict):
            continue
        fn = tc.get("function") or {}
        output.append(
            {
                "type": "function_call",
                "id": _fc_item_id(),
                "call_id": tc.get("id", ""),
                "name": fn.get("name", ""),
                "arguments": fn.get("arguments", "") or "",
                "status": "completed",
            }
        )
    return output


def _response_object(
    *,
    response_id: str,
    created_at: int,
    model: str,
    request_body: dict[str, Any],
    status: str,
    **fields: Any,
) -> dict[str, Any]:
    """A Responses object, echoing the request's fields as OpenAI does."""
    return {
        "id": response_id,
        "object": "response",
        "created_at": created_at,
        "status": status,
        "error": None,
        "incomplete_details": None,
        "model": model,
        "output": [],
        "previous_response_id": None,
        "store": False,
        "instructions": request_body.get("instructions"),
        "max_output_tokens": request_body.get("max_output_tokens"),
        "temperature": request_body.get("temperature"),
        "top_p": request_body.get("top_p"),
        "tools": request_body.get("tools") or [],
        "tool_choice": request_body.get("tool_choice", "auto"),
        "parallel_tool_calls": request_body.get("parallel_tool_calls", True),
        "text": request_body.get("text") or {"format": {"type": "text"}},
        "reasoning": request_body.get("reasoning") or {"effort": None, "summary": None},
        "metadata": request_body.get("metadata") or {},
        "truncation": request_body.get("truncation", "disabled"),
        **fields,
    }


def chat_response_to_responses(
    chat: dict[str, Any],
    *,
    response_id: str,
    created_at: int,
    model: str,
    request_body: dict[str, Any],
) -> dict[str, Any]:
    """Translate a ``chat.completion`` dict into a Responses object dict."""
    choice = (chat.get("choices") or [{}])[0]
    status, incomplete = _map_status(choice.get("finish_reason"))
    usage = _map_usage(chat.get("usage"))
    return _response_object(
        response_id=response_id,
        created_at=created_at,
        model=model,
        request_body=request_body,
        status=status,
        incomplete_details=incomplete,
        output=_output_items_from_message(choice.get("message") or {}),
        **({} if usage is None else {"usage": usage}),
    )


class ResponsesStreamTranslator:
    """Feed OpenAI SSE chunks, read Responses SSE events, then :meth:`finalize`."""

    def __init__(
        self,
        *,
        response_id: str,
        created_at: int,
        model: str,
        request_body: dict[str, Any],
    ) -> None:
        self._response_id = response_id
        self._created_at = created_at
        self._model = model
        self._request_body = request_body

        self._seq = 0
        self._created_emitted = False
        self._next_output_index = 0

        self._cur_text_id: str | None = None
        self._cur_text_index = 0
        # Text and arguments arrive a token at a time; ``+=`` would copy all of
        # it every time.
        self._cur_text = io.StringIO()
        #: White space the answer began with, for its first text: some models send it before
        #: they think or call a tool, where it is no message.
        self._leading_space = ""
        #: The open reasoning item, by id; never open at the same time as a text block, since
        #: Codex gives every delta to the item it was told of last.
        self._cur_reasoning_id: str | None = None
        self._cur_reasoning_index = 0
        self._cur_reasoning = io.StringIO()
        #: Reasoning that came while a text block was open, for when it closes: closing the
        #: text for it would cut one answer into many messages.
        self._held_reasoning = io.StringIO()
        #: Finished items with the index each was streamed under.
        self._output: list[tuple[int, dict[str, Any]]] = []
        self._tool_calls: dict[int, dict[str, Any]] = {}

        self._finish_reason: str | None = None
        self._usage: dict[str, Any] | None = None
        self._error: dict[str, Any] | None = None

    def _skeleton(self, status: str, **fields: Any) -> dict[str, Any]:
        return _response_object(
            response_id=self._response_id,
            created_at=self._created_at,
            model=self._model,
            request_body=self._request_body,
            status=status,
            **fields,
        )

    def _emit(self, event_type: str, extra: dict[str, Any]) -> str:
        payload = {"type": event_type, "sequence_number": self._seq, **extra}
        self._seq += 1
        return f"event: {event_type}\ndata: {json.dumps(payload)}\n\n"

    def keepalive(self) -> str:
        """An event that says only that the provider is still at work, as OpenAI sends it.

        Codex counts the time since the last event, and a comment is none.
        """
        return self._emit("keepalive", {})

    def feed(self, chunk: str) -> Iterator[str]:
        """Process one upstream SSE chunk; yield Responses SSE events."""
        for line in chunk.splitlines():
            line = line.strip()
            if not line:
                continue
            if line.startswith(":"):
                yield ": keepalive\n\n"
                continue
            if not line.startswith("data:"):
                continue
            data = line[len("data:") :].strip()
            if not data or data == "[DONE]":
                continue
            try:
                obj = json.loads(data)
            except ValueError:
                continue
            yield from self._process_obj(obj)

    def _process_obj(self, obj: dict[str, Any]) -> Iterator[str]:
        if not isinstance(obj, dict):
            return

        error = obj.get("error")
        if isinstance(error, dict):
            self._error = {
                "code": str(error.get("code") or "server_error"),
                "message": error.get("message") or "upstream error",
            }
            return

        if not self._created_emitted:
            self._created_emitted = True
            yield self._emit("response.created", {"response": self._skeleton("in_progress")})
            yield self._emit("response.in_progress", {"response": self._skeleton("in_progress")})

        if obj.get("usage"):
            self._usage = obj["usage"]

        choices = obj.get("choices") or []
        if not choices:
            return
        choice = choices[0]
        delta = choice.get("delta") or {}
        if choice.get("finish_reason"):
            self._finish_reason = choice["finish_reason"]

        content = delta.get("content")
        text = content if isinstance(content, str) else ""
        reasoning = (
            delta.get("reasoning_content") or delta.get("reasoning") or delta.get("thinking")
        )
        if isinstance(reasoning, str) and reasoning:
            if self._cur_text_id is not None:
                self._held_reasoning.write(reasoning)
            else:
                yield from self._feed_reasoning(reasoning)
        if text:
            yield from self._feed_text(text)

        tool_calls = delta.get("tool_calls")
        if tool_calls:
            yield from self._feed_tool_calls(tool_calls)

    def _feed_reasoning(self, text: str) -> Iterator[str]:
        """Stream reasoning as a summary, the part of a reasoning item that clients show."""
        if self._cur_reasoning_id is None:
            self._cur_reasoning_id = _reasoning_item_id()
            self._cur_reasoning_index = self._next_output_index
            self._next_output_index += 1
            self._cur_reasoning = io.StringIO()
            item = {"type": "reasoning", "id": self._cur_reasoning_id, "summary": []}
            yield self._emit(
                "response.output_item.added",
                {"output_index": self._cur_reasoning_index, "item": item},
            )
            yield self._emit(
                "response.reasoning_summary_part.added",
                {**self._reasoning_place(), "part": {"type": "summary_text", "text": ""}},
            )
        self._cur_reasoning.write(text)
        yield self._emit(
            "response.reasoning_summary_text.delta", {**self._reasoning_place(), "delta": text}
        )

    def _reasoning_place(self) -> dict[str, Any]:
        return {
            "item_id": self._cur_reasoning_id,
            "output_index": self._cur_reasoning_index,
            "summary_index": 0,
        }

    def _close_reasoning(self) -> Iterator[str]:
        """End the summary, but never the item: Codex keeps each finished item in the chat.

        This one has no ``encrypted_content``, which only the provider that reasoned could give,
        and a Responses provider the chat moves to later may refuse it. Codex shows the thinking
        without the end of its item, and the answer's ``output`` leaves it out.
        """
        if self._cur_reasoning_id is None:
            return
        text = self._cur_reasoning.getvalue()
        part = {"type": "summary_text", "text": text}
        place = self._reasoning_place()
        yield self._emit("response.reasoning_summary_text.done", {**place, "text": text})
        yield self._emit("response.reasoning_summary_part.done", {**place, "part": part})
        self._cur_reasoning_id = None

    def _feed_text(self, content: str) -> Iterator[str]:
        if self._cur_text_id is None:
            content = self._leading_space + content
            self._leading_space = "" if content.strip() else content
            if self._leading_space:
                return
        yield from self._close_reasoning()
        if self._cur_text_id is None:
            self._cur_text_id = _msg_item_id()
            self._cur_text_index = self._next_output_index
            self._next_output_index += 1
            self._cur_text = io.StringIO()
            item = {
                "type": "message",
                "id": self._cur_text_id,
                "status": "in_progress",
                "role": "assistant",
                "content": [],
            }
            yield self._emit(
                "response.output_item.added",
                {"output_index": self._cur_text_index, "item": item},
            )
            yield self._emit(
                "response.content_part.added",
                {
                    "item_id": self._cur_text_id,
                    "output_index": self._cur_text_index,
                    "content_index": 0,
                    "part": {"type": "output_text", "text": "", "annotations": []},
                },
            )
        self._cur_text.write(content)
        yield self._emit(
            "response.output_text.delta",
            {
                "item_id": self._cur_text_id,
                "output_index": self._cur_text_index,
                "content_index": 0,
                "delta": content,
            },
        )

    def _feed_tool_calls(self, tool_calls: list[dict[str, Any]]) -> Iterator[str]:
        yield from self._close_text_block()
        yield from self._close_reasoning()
        self._leading_space = ""
        for tc in tool_calls:
            if not isinstance(tc, dict):
                continue
            idx = tc.get("index", 0)
            fn = tc.get("function") or {}
            is_new = idx not in self._tool_calls
            if is_new:
                self._tool_calls[idx] = {
                    "item_id": _fc_item_id(),
                    "output_index": self._next_output_index,
                    "call_id": "",
                    "name": "",
                    "arguments": io.StringIO(),
                }
                self._next_output_index += 1
            state = self._tool_calls[idx]
            if tc.get("id"):
                state["call_id"] = tc["id"]
            if fn.get("name"):
                state["name"] += fn["name"]
            if is_new:
                yield self._emit(
                    "response.output_item.added",
                    {
                        "output_index": state["output_index"],
                        "item": {
                            "type": "function_call",
                            "id": state["item_id"],
                            "call_id": state["call_id"],
                            "name": state["name"],
                            "arguments": "",
                            "status": "in_progress",
                        },
                    },
                )
            arg_delta = fn.get("arguments")
            if arg_delta:
                state["arguments"].write(arg_delta)
                yield self._emit(
                    "response.function_call_arguments.delta",
                    {
                        "item_id": state["item_id"],
                        "output_index": state["output_index"],
                        "delta": arg_delta,
                    },
                )

    def _close_text_block(self) -> Iterator[str]:
        item_id, text_oi = self._cur_text_id, self._cur_text_index
        if item_id is None:
            return
        text = self._cur_text.getvalue()
        self._cur_text_id = None
        yield self._emit(
            "response.output_text.done",
            {
                "item_id": item_id,
                "output_index": text_oi,
                "content_index": 0,
                "text": text,
            },
        )
        part = {"type": "output_text", "text": text, "annotations": []}
        yield self._emit(
            "response.content_part.done",
            {
                "item_id": item_id,
                "output_index": text_oi,
                "content_index": 0,
                "part": part,
            },
        )
        item = {
            "type": "message",
            "id": item_id,
            "status": "completed",
            "role": "assistant",
            "content": [part],
        }
        yield self._emit("response.output_item.done", {"output_index": text_oi, "item": item})
        self._output.append((text_oi, item))
        held = self._held_reasoning.getvalue()
        if held:
            self._held_reasoning = io.StringIO()
            yield from self._feed_reasoning(held)

    def finalize(self) -> Iterator[str]:
        """Emit the closing events, and ``response.completed``, ``.incomplete`` or ``.failed``."""
        yield from self._close_text_block()
        if self._error is not None:
            failed = self._skeleton("failed", error=self._error)
            yield self._emit("response.failed", {"response": failed})
            yield self._emit("error", self._error)
            return

        yield from self._close_reasoning()
        for call in self._tool_calls.values():
            arguments = call["arguments"].getvalue()
            item = {
                "type": "function_call",
                "id": call["item_id"],
                "call_id": call["call_id"],
                "name": call["name"],
                "arguments": arguments,
                "status": "completed",
            }
            where = {"output_index": call["output_index"]}
            yield self._emit(
                "response.function_call_arguments.done",
                {"item_id": call["item_id"], **where, "arguments": arguments},
            )
            yield self._emit("response.output_item.done", {**where, "item": item})
            self._output.append((call["output_index"], item))

        status, incomplete = _map_status(self._finish_reason)
        usage = _map_usage(self._usage)
        final = self._skeleton(
            status,
            incomplete_details=incomplete,
            output=[item for _, item in sorted(self._output, key=lambda pair: pair[0])],
            **({} if usage is None else {"usage": usage}),
        )
        yield self._emit(f"response.{status}", {"response": final})


def now_ts() -> int:
    """Return the current Unix timestamp (seconds)."""
    return int(time.time())
