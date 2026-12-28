"""What a provider gave with its answers and may refuse to go on without.

A reasoning model can want its reasoning back with the answer it led to. DeepSeek refuses a
request with tools otherwise (api-docs.deepseek.com/guides/thinking_mode), and Kimi one with a
call that lacks it. Other providers refuse the field, so it goes only to one that asked for it
in a refusal.

Google signs the first tool call of an answer, in the call's ``extra_content``, and Gemini 3
and later refuse the result of a call that comes back unsigned
(ai.google.dev/gemini-api/docs/thought-signatures). What a provider sent there goes back to it.

Claude Code keeps the reasoning in the conversation. Codex keeps none that did not come
encrypted from its own provider, so the translator remembers it while its process lives.
"""

from __future__ import annotations

import hashlib
import json
from collections import OrderedDict
from typing import Any

FIELD = "reasoning_content"
#: What stands for reasoning nobody kept: an empty text is refused like a missing one. LiteLLM
#: sends the same to DeepSeek and to Kimi.
_NONE_KEPT = " "
#: What Google takes for a call whose signature is lost.
_NO_SIGNATURE = {"google": {"thought_signature": "skip_thought_signature_validator"}}
#: How many signed calls one process remembers.
_MAX_SIGNED = 10_000
#: How much of it one process remembers.
MAX_KEPT_CHARS = 16 * 1024 * 1024


def _first_call(message: dict[str, Any]) -> dict[str, Any] | None:
    """An answer's first tool call; ``None`` also for one in no form a provider documents."""
    calls = message.get("tool_calls")
    first = calls[0] if isinstance(calls, list) and calls else None
    if not isinstance(first, dict) or not isinstance(first.get("function") or {}, dict):
        return None
    return first


def _key(message: dict[str, Any]) -> str:
    """An answer as both the provider's stream and the client's history name it.

    By its first call, or else its text. An id alone is not enough, since some providers use
    one again.
    """
    call = _first_call(message)
    if call is not None:
        arguments = (call.get("function") or {}).get("arguments") or "{}"
        try:
            arguments = json.dumps(json.loads(arguments), sort_keys=True)
        except (ValueError, RecursionError, TypeError):
            arguments = str(arguments)
        name = f"{call.get('id')}\n{arguments}"
    else:
        name = str(message.get("content") or "").strip()
    return hashlib.sha256(name.encode(errors="replace")).hexdigest()


def take_reasoning(messages: list[dict[str, Any]]) -> dict[str, str]:
    """Take the reasoning out of chat ``messages``: by answer, what their client kept."""
    kept: dict[str, str] = {}
    for message in messages:
        if text := message.pop(FIELD, None):
            kept[_key(message)] = text
    return kept


class KeptAnswers:
    """What came with the answers that passed through one process, the latest of them.

    One thread at a time may call ``keep``.
    """

    def __init__(self) -> None:
        self._texts: OrderedDict[str, str] = OrderedDict()
        self._chars = 0
        self._signed: OrderedDict[str, dict[str, Any]] = OrderedDict()

    def keep(self, message: dict[str, Any]) -> None:
        """Remember an answer's reasoning and its first call's signature, if it had any."""
        extra = (_first_call(message) or {}).get("extra_content")
        if isinstance(extra, dict):
            self._signed[_key(message)] = extra
            if len(self._signed) > _MAX_SIGNED:
                self._signed.popitem(last=False)
        text = message.get(FIELD)
        if not text:
            return
        key = _key(message)
        self._chars += len(text) - len(self._texts.pop(key, ""))
        self._texts[key] = text
        while self._chars > MAX_KEPT_CHARS:
            self._chars -= len(self._texts.popitem(last=False)[1])

    def signed(self, chat: dict[str, Any], *, lost: bool = False) -> dict[str, Any] | None:
        """``chat`` with the calls signed as they came; ``None`` when that changes nothing.

        ``lost`` is for a provider that refused an unsigned call: it gets the placeholder.
        """
        if not self._signed and not lost:
            return None
        messages: list[dict[str, Any]] = []
        for message in chat["messages"]:
            calls = message.get("tool_calls")
            if calls and "extra_content" not in calls[0]:
                extra = self._signed.get(_key(message)) or (_NO_SIGNATURE if lost else None)
                if extra:
                    calls = [{**calls[0], "extra_content": extra}, *calls[1:]]
                    message = {**message, "tool_calls": calls}
            messages.append(message)
        return {**chat, "messages": messages} if messages != chat["messages"] else None

    def given_back(
        self, chat: dict[str, Any], sent: dict[str, str] | None
    ) -> dict[str, Any] | None:
        """``chat`` with the reasoning of every answer; ``None`` when it holds no answer.

        ``sent`` is what the client sent of it.
        """
        messages: list[dict[str, Any]] = []
        for message in chat["messages"]:
            if message.get("role") == "assistant":
                key = _key(message)
                text = (sent or {}).get(key) or self._texts.get(key) or _NONE_KEPT
                message = {**message, FIELD: text}
            messages.append(message)
        return {**chat, "messages": messages} if messages != chat["messages"] else None


class AnswerParts:
    """A streamed answer put together as its provider would have it back."""

    def __init__(self) -> None:
        self._pieces: dict[str, list[str]] = {FIELD: [], "content": [], "arguments": []}
        self._call: int | None = None
        self._id = ""
        self._extra: Any = None

    def add(self, delta: dict[str, Any]) -> None:
        """Take one ``delta`` whose tool calls have indexes of their own."""
        self._add("content", delta.get("content"))
        self._add(FIELD, reasoning_of(delta))
        for call in delta.get("tool_calls") or []:
            if self._call is None:
                self._call = call["index"]
            if call["index"] == self._call:
                self._id = call.get("id") or self._id
                self._extra = call.get("extra_content") or self._extra
                self._add("arguments", (call.get("function") or {}).get("arguments"))

    def _add(self, name: str, piece: Any) -> None:
        if isinstance(piece, str):
            self._pieces[name].append(piece)

    def message(self) -> dict[str, Any]:
        """The answer so far, with its first tool call alone."""
        text = {name: "".join(pieces) for name, pieces in self._pieces.items()}
        message: dict[str, Any] = {
            "role": "assistant",
            "content": text["content"],
            FIELD: text[FIELD],
        }
        if self._call is not None:
            function = {"arguments": text["arguments"]}
            call = {"id": self._id, "function": function, "extra_content": self._extra}
            message["tool_calls"] = [call]
        return message


def reasoning_of(message: dict[str, Any]) -> str:
    """An answer's reasoning, or a piece of it, under each name that providers give it."""
    texts = (message.get(name) for name in (FIELD, "reasoning", "thinking"))
    return next((text for text in texts if text and isinstance(text, str)), "")
