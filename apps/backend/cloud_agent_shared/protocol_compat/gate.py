"""What a translated request may carry, and the Chat Completions request it becomes.

The vendored kernels skip what they do not recognize, so every request passes
this gate first. It refuses with a client-shaped 400 a request that asks for
what a Chat Completions upstream cannot do. It admits the stateless subset: the
whole conversation replayed, function tools, text and images. Entries of the
conversation with no Chat form are not refused, since the client would send them
again with every message: ``history.py`` makes them text or leaves them out.

Not forwarded, knowingly: prior reasoning, which only some providers take and is kept
beside the request for them (``kept_answers.py``); generation hints with no Chat
equivalent; and client bookkeeping, which identifies the client device. The client's own reasoning level is not either,
since Claude Code sends ``high`` unasked: the level the *turn* chose goes out as
``reasoning_effort``, and none at Auto.

The model is locked: a request naming another is refused, never rewritten.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from . import ANTHROPIC_MESSAGES, RESPONSES
from ._messages import merge_leading_system_messages
from .history import carry_messages, carry_responses
from .kept_answers import take_reasoning
from .messages_chat import anthropic_request_to_openai
from .namespaces import NameCollision, ToolNames, flatten_request
from .responses_chat import (
    responses_input_to_messages,
    responses_request_to_chat_params,
)
from .tool_images import move_tool_images

_RESPONSES_STATEFUL = ("previous_response_id", "conversation", "prompt")
_TEXT_FORMATS = frozenset({"text", "json_object", "json_schema"})
_MESSAGES_UNSUPPORTED_FIELDS = ("mcp_servers", "container")


class CompatRejected(Exception):
    """A request this layer will not translate; the message is safe to show."""

    def __init__(self, message: str, *, status: int = 400) -> None:
        """Carry the client-facing reason and the HTTP status to answer with."""
        super().__init__(message)
        self.message = message
        self.status = status


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise CompatRejected(message)


def _check_model(body: dict[str, Any], model: str) -> None:
    requested = body.get("model")
    _require(
        requested in (None, model),
        f"This compatibility endpoint serves only the model {model!r}.",
    )


def _type_name(value: Any) -> str:
    kind = value.get("type") if isinstance(value, dict) else None
    return str(kind) if kind is not None else type(value).__name__


def _check_responses_tools(body: dict[str, Any]) -> None:
    tools = body.get("tools")
    if tools is None:
        return
    _require(isinstance(tools, list), "tools must be a list.")
    unsupported = sorted(
        {_type_name(t) for t in tools if not isinstance(t, dict) or t.get("type") != "function"}
    )
    _require(
        not unsupported,
        "A Chat Completions upstream runs function tools only; unsupported: "
        + ", ".join(unsupported),
    )
    choice = body.get("tool_choice")
    _require(
        choice is None
        or isinstance(choice, str)
        or (isinstance(choice, dict) and choice.get("type") == "function"),
        "Only auto, none, required or a function tool_choice can be translated.",
    )


def _check_items_that_ask(body: dict[str, Any]) -> None:
    """Refuse what an item of the input asks of the provider; most are only a record."""
    value = body.get("input")
    items = [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []
    # Beside a list of tools it is what an earlier connection's model was offered. The list
    # is empty when Codex asks for a summary, and absent when the item is the offer itself.
    _require(
        body.get("tools") is not None or all(i.get("type") != "additional_tools" for i in items),
        "Codex offers this model its tools in a form that only the Responses API has. Use a "
        "model connection that offers the Responses API for it.",
    )
    _require(
        not items or items[-1].get("type") != "compaction_trigger",
        "A Chat Completions upstream cannot compact a conversation.",
    )


def _check_responses_input(value: Any) -> None:
    if value is None or isinstance(value, str):
        return
    _require(isinstance(value, list), "input must be a string or a list of items.")
    _require(
        all(isinstance(item, (str, dict)) for item in value),
        "Every input item must be an object.",
    )


def check_responses(body: dict[str, Any], model: str) -> None:
    """Refuse a Responses request a Chat Completions upstream cannot honor."""
    _check_model(body, model)
    for field in _RESPONSES_STATEFUL:
        _require(
            body.get(field) is None,
            f"{field} needs server-side state; this endpoint replays the full input instead.",
        )
    _require(not body.get("background"), "Background responses are not supported.")
    _check_responses_tools(body)
    _check_responses_input(body.get("input"))
    text = body.get("text")
    fmt = text.get("format") if isinstance(text, dict) else None
    _require(
        not isinstance(fmt, dict) or fmt.get("type") in _TEXT_FORMATS,
        "Only text, json_object and json_schema output formats can be translated.",
    )


def _apply_effort(params: dict[str, Any], reasoning_effort: str) -> None:
    """The turn's level, or none at Auto."""
    if reasoning_effort:
        params["reasoning_effort"] = reasoning_effort


def responses_chat_request(
    body: dict[str, Any], model: str, reasoning_effort: str = ""
) -> Prepared:
    """The Chat Completions request for a gated Responses request, and its tool names."""
    _check_items_that_ask(body)
    body, left_out = carry_responses(body)
    try:
        body, names = flatten_request(body)
    except NameCollision:
        raise CompatRejected(
            "Two tools would share one name on a Chat Completions upstream."
        ) from None
    check_responses(body, model)
    instructions = body.get("instructions")
    messages = responses_input_to_messages(
        body.get("input"), instructions=instructions if isinstance(instructions, str) else None
    )
    params = responses_request_to_chat_params(body)
    _apply_effort(params, reasoning_effort)
    if isinstance(body.get("parallel_tool_calls"), bool) and params.get("tools"):
        params["parallel_tool_calls"] = body["parallel_tool_calls"]
    chat = _chat_body(model, move_tool_images(merge_leading_system_messages(messages)), params)
    return Prepared(chat=chat, names=names if names else None, left_out=left_out)


def _check_messages_tools(body: dict[str, Any]) -> None:
    tools = body.get("tools") or []
    _require(isinstance(tools, list), "tools must be a list.")
    server = sorted(
        {
            _type_name(t)
            for t in tools
            if not isinstance(t, dict) or t.get("type") not in (None, "custom") or not t.get("name")
        }
    )
    _require(
        not server,
        "A Chat Completions upstream runs client tools only; unsupported: " + ", ".join(server),
    )


def _check_system(system: Any) -> None:
    if system is None or isinstance(system, str):
        return
    _require(isinstance(system, list), "system must be a string or a list of text blocks.")
    for block in system:
        _require(
            isinstance(block, dict) and block.get("type") == "text",
            "Only text system blocks can be translated.",
        )


def check_messages(body: dict[str, Any], model: str) -> None:
    """Refuse a Messages request a Chat Completions upstream cannot honor."""
    _check_model(body, model)
    for field in _MESSAGES_UNSUPPORTED_FIELDS:
        _require(not body.get(field), f"{field} is not supported on a Chat Completions upstream.")
    _check_system(body.get("system"))
    _check_messages_tools(body)
    messages = body.get("messages")
    if not isinstance(messages, list):
        raise CompatRejected("messages must be a list.")
    for message in messages:
        _require(isinstance(message, dict), "Every message must be an object.")
        if message.get("role") == "system":
            _check_system(message.get("content"))


def messages_chat_request(body: dict[str, Any], model: str, reasoning_effort: str = "") -> Prepared:
    """The Chat Completions request for a gated Anthropic Messages request."""
    body, left_out = carry_messages(body)
    check_messages(body, model)
    messages, params = anthropic_request_to_openai(body)
    _apply_effort(params, reasoning_effort)
    choice = body.get("tool_choice")
    if isinstance(choice, dict) and choice.get("type") == "none":
        params["tool_choice"] = "none"
    reasoning = take_reasoning(messages)
    chat = _chat_body(model, move_tool_images(messages), params)
    return Prepared(chat=chat, left_out=left_out, reasoning=reasoning)


@dataclass(frozen=True)
class Prepared:
    """A gated request as Chat Completions, with what restoring its answer needs."""

    chat: dict[str, Any]
    #: The flat names of namespaced Responses tools; ``None`` when there are none.
    names: ToolNames | None = None
    #: The unknown kinds of entry that the conversation held and the request does not.
    left_out: frozenset[str] = frozenset()
    #: The reasoning that the conversation held, by its answer; no part of the request.
    reasoning: dict[str, str] | None = None


def _chat_body(
    model: str, messages: list[dict[str, Any]], params: dict[str, Any]
) -> dict[str, Any]:
    _require(bool(messages), "The request has no messages to send.")
    body = {**params, "model": model, "messages": messages}
    if body.get("stream"):
        body["stream"] = True
        # Usage arrives in a final chunk only when asked for.
        body["stream_options"] = {"include_usage": True}
    else:
        body.pop("stream", None)
    return body


def prepare(client: str, body: Any, model: str, reasoning_effort: str = "") -> Prepared:
    """Gate ``body`` from ``client`` and build its request; the effort is empty at Auto."""
    _require(isinstance(body, dict), "The request body must be a JSON object.")
    if client == RESPONSES:
        return responses_chat_request(body, model, reasoning_effort)
    if client == ANTHROPIC_MESSAGES:
        return messages_chat_request(body, model, reasoning_effort)
    raise ValueError(f"unknown client protocol {client!r}")
