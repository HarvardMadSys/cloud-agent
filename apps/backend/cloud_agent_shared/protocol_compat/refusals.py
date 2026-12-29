"""Which refusals of a Chat Completions provider name a reason that can be acted on.

One is a full context, one a model that takes no images, one a model whose tools need the
Responses API, one a model that wants its earlier reasoning back, and one a model that wants
its tool calls back signed. Two are about the
longest answer a request asks for: its field has another name for the model, or it is too long.

Claude Code and Codex know a full context only by the words of their own provider's API.
Claude Code then summarizes the conversation and goes on. A provider's text is not passed
on, since it may echo the request or the key, so this module recognizes the refusal and
says it in the client's own words. Of the provider's text only token counts are used.

The phrases are those of the providers' documentation, of the open-source servers, and of
the lists that Claude Code 2.1.337, pi and LiteLLM keep for the same purpose.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from . import ANTHROPIC_MESSAGES

#: Error codes of a 429 that no short wait ends: the account behind the key has nothing left to
#: spend. The last is a gateway's, for its limit of a day or a month.
_QUOTA_USED_UP = (
    b'"insufficient_quota"',
    b'"exceeded_current_quota_error"',
    b'"budget_exceeded"',
)
#: The statuses a provider refuses a request's size with.
STATUSES = frozenset({400, 413, 422})
CODE = "context_length_exceeded"
#: Codex shows a text of its own for the code.
_MESSAGE = "The conversation no longer fits the model's context window."

_CODES = frozenset({CODE, "model_context_window_exceeded", "exceed_context_size_error"})
_PHRASES = (
    "maximum context length",  # OpenAI, Azure, vLLM, SGLang, DeepSeek, OpenRouter, Mistral
    "maximum context limit",
    "the model's context length is only",  # vLLM 0.16 and 0.17
    "exceed context limit",  # Anthropic
    "exceeds the context window",  # OpenAI
    "context window exceeds limit",  # MiniMax
    "contextwindowexceedederror",  # LiteLLM
    "prompt is too long",  # Anthropic, Fireworks
    "prompt too long",  # Z.ai, Ollama
    "prompt exceeds max length",  # Z.ai
    "input is too long for requested model",  # Amazon Bedrock
    "exceeds the maximum number of tokens allowed",  # Gemini
    "maximum prompt length",  # xAI
    "reduce the length of the messages",  # Groq, Cerebras
    "maximum allowed input length",  # OpenRouter
    "longer than the model's context length",  # Together
    "longer than the maximum model length",  # vLLM
    "exceeds the available context size",  # llama.cpp
    "greater than the context length",  # LM Studio
    "exceeded model token limit",  # Kimi
    "range of input length should be",  # DashScope
    "input tokens exceed the configured limit",  # OpenAI
    "`inputs` tokens + `max_new_tokens` must be",  # Text Generation Inference
    "tokens in the prompt cannot exceed",  # Cohere
    "prompt token count of",  # GitHub Copilot
)
#: Said beside one of the phrases by a refusal that has another reason.
_OTHER_REASONS = (
    "rate limit",
    "too many requests",
    "per minute",
    "string too long",
    "policy_blocked",
    "dlp_request_denied",
)
#: What the client asked for as the longest answer. A refusal of that alone is no full context.
_ANSWER_LIMIT = re.compile(r"\bmax_(?:completion_|output_|new_)?tokens\b|maxoutputtokens")
#: The sentences that name the longest answer a model gives, quotes taken off. The reported
#: texts: OpenAI and Azure (community.openai.com/t/1111015), Anthropic
#: (github.com/ChatGPTNextWeb/NextChat/issues/4964), DeepSeek
#: (github.com/musistudio/claude-code-router/issues/1249), Groq
#: (github.com/higress-group/higress/issues/2900), and Alibaba Cloud's own list
#: (alibabacloud.com/help/en/model-studio/error-code).
_LONGEST_ANSWER = re.compile(
    r"\bmax_(?:completion_)?tokens is too large: \d+\. this model supports at most (\d+) "
    r"completion tokens"
    r"|\bmax_tokens: \d+ > (\d+), which is the maximum allowed number of output tokens"
    r"|\brange of max_(?:completion_)?tokens (?:is|should be) \[1,\s*(\d+)\]"
    r"|\bmax_(?:completion_)?tokens must be less than or equal to (\d+), the maximum value"
)
#: OpenAI's reasoning models take only ``max_completion_tokens``, on Azure too
#: (learn.microsoft.com/azure/foundry/openai/how-to/reasoning), and say so in this sentence.
_OTHER_NAME = re.compile(
    r"\bmax_tokens is not supported with this model\. use max_completion_tokens instead"
)
#: OpenAI's text for a model whose tools need the Responses API: "Function tools with
#: reasoning_effort are not supported for <model> in /v1/chat/completions. To use function
#: tools, use /v1/responses or set reasoning_effort to 'none'."
#: (learn.microsoft.com/azure/foundry/openai/how-to/reasoning)
_TOOLS_NEED_RESPONSES = re.compile(r"\bfunction tools\b.{0,200}\buse /v1/responses\b", re.DOTALL)
_UNSIGNED = re.compile(r"\bmissing a thought_signature\b")
#: The reported texts of DeepSeek (github.com/dataelement/Clawith/issues/570) and Kimi
#: (github.com/MoonshotAI/kimi-agent-sdk/issues/169).
_REASONING = re.compile(
    r"\breasoning_content (?:in the thinking mode )?must be passed back"
    r"|\bthinking is enabled but reasoning_content is missing in assistant"
)
#: The statuses a provider refuses an image with: OpenRouter's is 404, llama.cpp's 500.
NO_IMAGE_STATUSES = frozenset({400, 404, 415, 422, 500, 501})
_IMAGES = r"(?:images?|image_url|input_image|vision|multi-?modal)(?: (?:inputs?|contents?|data))?"
_FOR_THE_MODEL = (
    r"(?: (?:for|by|with) (?:(?:this|the|your) )?(?:\w+ )?model(?: [\w./:-]*\d[\w./:-]*)?)?"
)
#: The sentences that say of a model as a whole that it reads no images, quotes taken off.
#: Each has to be all of its sentence: "images are not supported in JSON mode", "animated
#: images are not supported" and "cannot read image: invalid data" come from models that see.
_NO_IMAGES = re.compile(
    r"(?:.*(?:: | - ))?(?:"  # the name of a gateway, a library or a field
    rf"{_IMAGES} (?:is|are) not (?:supported|enabled){_FOR_THE_MODEL}"  # SGLang, Mistral
    r"|image_url is only supported by certain models"  # OpenAI
    r"|(?:.*\bmodel\b.*|\S*\d\S*) (?:does not|doesnt|cannot|cant)(?: currently)? "
    rf"(?:(?:support|accept) (?:any )?{_IMAGES}|(?:read|process) (?:any )?images)"
    r"|.*\bnot a (?:multi-?modal|vision) model(?: none)?"  # vLLM
    r"|at most 0 image\(?s?\)? may be provided in one (?:prompt|request)"  # vLLM
    r"|no endpoints found that support image inputs?"  # OpenRouter
    r"|unknown variant image_url, expected text(?: at line \d+ column \d+)?"  # DeepSeek
    r"|.*\bcontent ?:? (?:value )?must be a string[\])]*"  # Groq
    r"|unexpected item type in content"  # DashScope
    rf"|content type image_url is not supported{_FOR_THE_MODEL}"
    r"|only text (?:content type|content|input) is supported"
    r"|.*模型不支持(?:图片|图像)(?:输入)?"
    r")(?: - hint: .*)?"  # llama.cpp
)
_SENTENCE_END = re.compile(r"[.!;](?:\s+|$)|。|\n")
#: A refusal that names one of these is about one way to use the model, or one picture.
_IN_PART = re.compile(
    r"\b(?:json (?:mode|schema|object)|mode|tools?|functions?|system|assistant|stream(?:ing)?|"
    r"details?|index|when|while|together|formats?|gif|jpe?g|png|webp|image data|"
    r"(?:invalid|failed to \w+) (?:the )?images?)\b"
)
#: A validation error repeats the request, and so what the conversation says.
_ECHO = re.compile(r"\s*(?:\[\s*\{|\d+ validation errors?\b)")
_MAX_TEXT_CHARS = 1000

_LIMIT = re.compile(
    r"(?:context length (?:is only|is|of)|`max_new_tokens` must be <="
    r"|exceed context limit: \d+ \+ \d+ >) (\d+)"
)
_INPUT = re.compile(
    r"(\d+) (?:in the messages|input tokens|tokens from the input messages|`inputs` tokens)"
    r"|(?:resulted in|exceed context limit:) (\d+) (?:tokens|\+)"
)
_OPENROUTER_INPUT = re.compile(r"(\d+) of (?:text|tool|image) input")
#: vLLM stops counting where the request no longer fits, or counts only characters.
_NOT_COUNTED = re.compile(r"at least \d+ input tokens|\d+ (?:input )?characters")
#: What Claude Code needs beside the input to answer at all: it keeps 1,000 tokens free, and
#: gives up under 3,000 for the answer.
_MIN_ROOM = 4000


@dataclass(frozen=True)
class FullContext:
    """A refusal for the request's size, with the counts it named."""

    limit: int | None = None
    input: int | None = None
    #: The input is longer than what the counts say, by an unknown length.
    not_counted: bool = False

    def message(self, client: str, max_tokens: Any = None) -> str:
        """What ``client`` reads as this refusal; ``max_tokens`` is what it asked for."""
        if client != ANTHROPIC_MESSAGES:
            return _MESSAGE
        if self.limit is not None and isinstance(max_tokens, int):
            # Counted no further than this, whether or not the refusal says so (vLLM 0.16).
            uncounted = self.not_counted or self.input == self.limit - max_tokens + 1
            if uncounted and max_tokens // 2 >= _MIN_ROOM:
                # Claude Code then asks for half as much, and for a summary only in the end.
                return _less_room(self.limit - max_tokens // 2, max_tokens, self.limit)
            if uncounted:
                return "prompt is too long"
        if self.limit is None or self.input is None or self.not_counted:
            return "prompt is too long"
        if self.input > self.limit:
            return f"prompt is too long: {self.input} tokens > {self.limit} maximum"
        if isinstance(max_tokens, int) and self.limit - self.input >= _MIN_ROOM:
            # Only the room for the answer does not fit. Claude Code then asks for less.
            return _less_room(self.input, max_tokens, self.limit)
        return "prompt is too long"


def _less_room(used: int, max_tokens: int, limit: int) -> str:
    """Anthropic's words, at which Claude Code asks for the room that is left."""
    return f"input length and `max_tokens` exceed context limit: {used} + {max_tokens} > {limit}"


def _errors(answer: Any) -> list[dict[str, Any]]:
    """The objects an error answer keeps its reason in, a gateway's nested one included."""
    if isinstance(answer, list):  # Gemini
        answer = answer[0] if answer else None
    if not isinstance(answer, dict):
        return []
    found = [answer]
    error = answer.get("error")
    if isinstance(error, dict):
        found.append(error)
        metadata = error.get("metadata")
        raw = metadata.get("raw") if isinstance(metadata, dict) else None  # OpenRouter
        if isinstance(raw, str):
            nested = _parsed(raw)
            found += _errors(nested) if isinstance(nested, dict) else [{"message": raw}]
    return found


def _parsed(raw: str | bytes) -> Any:
    try:
        return json.loads(raw)
    except (ValueError, RecursionError):
        return None


def _said(answer: Any) -> tuple[set[str], list[str]]:
    """The error codes and the texts of an answer."""
    codes: set[str] = set()
    texts: list[str] = []
    for error in _errors(answer):
        codes.update(str(error[key]) for key in ("code", "type") if error.get(key))
        for key in ("message", "error", "detail"):
            text = error.get(key)
            if isinstance(text, str) and not _ECHO.match(text):
                texts.append(text[:_MAX_TEXT_CHARS].lower())
    return codes, texts


def full_context(answer: Any) -> FullContext | None:
    """What an error answer says about a full context; ``None`` when it has another reason.

    ``answer`` is the body as it came, or an error object out of a stream.
    """
    parsed = _parsed(answer) if isinstance(answer, bytes) else answer
    codes, texts = _said(parsed)
    if any(reason in text for text in texts for reason in _OTHER_REASONS):
        return None
    named = [
        text
        for text in texts
        if any(phrase in text for phrase in _PHRASES)
        and (
            not _ANSWER_LIMIT.search(text) or _INPUT.search(text) or _OPENROUTER_INPUT.search(text)
        )
    ]
    if not named and not codes & _CODES:
        return None
    for text in named:
        limit, sent = _LIMIT.search(text), _INPUT.search(text)
        parts = _OPENROUTER_INPUT.findall(text)
        used = sum(map(int, parts)) if parts else int(sent[1] or sent[2]) if sent else None
        if limit and _NOT_COUNTED.search(text):
            return FullContext(int(limit[1]), used, not_counted=True)
        if limit and used is not None:
            return FullContext(int(limit[1]), used)
    return FullContext()


def full_context_in(payload: dict[str, Any] | None) -> FullContext | None:
    """The same of one payload of a stream."""
    return full_context(payload) if payload and payload.get("error") is not None else None


def quota_used_up(answer: bytes) -> bool:
    """Whether a 429 says that the account has nothing left to spend."""
    return any(code in answer for code in _QUOTA_USED_UP)


def takes_no_images(answer: bytes) -> bool:
    """Whether an error answer says that the model reads no images, whatever they are."""
    _codes, texts = _said(_parsed(answer))
    return any(
        not _IN_PART.search(text)
        and any(map(_NO_IMAGES.fullmatch, _SENTENCE_END.split(re.sub(r"[`'\"]", "", text))))
        for text in texts
    )


def _unquoted(answer: Any) -> list[str]:
    parsed = _parsed(answer) if isinstance(answer, bytes) else answer
    return [re.sub(r"[`'\"]", "", text) for text in _said(parsed)[1]]


def longest_answer(answer: Any, asked: Any) -> str | None:
    """What Claude Code reads as a refusal of an answer of ``asked`` tokens; else ``None``.

    At Anthropic's words it asks for the length they name, now and from then on.
    """
    if not isinstance(asked, int):
        return None
    for text in _unquoted(answer):
        if found := _LONGEST_ANSWER.search(text):
            most = int(next(filter(None, found.groups())))
            if 0 < most < asked:
                return (
                    f"max_tokens: {asked} > {most}, which is the maximum allowed number of "
                    "output tokens for this model"
                )
    return None


def takes_completion_tokens(answer: Any) -> bool:
    """Whether an error answer asks for ``max_completion_tokens`` in place of ``max_tokens``."""
    return any(map(_OTHER_NAME.search, _unquoted(answer)))


def tools_need_responses(answer: Any) -> bool:
    """Whether an error answer names the Responses API as the one with tools for its model."""
    return any(map(_TOOLS_NEED_RESPONSES.search, _unquoted(answer)))


def wants_reasoning(answer: Any) -> bool:
    """Whether an error answer asks for the ``reasoning_content`` of the earlier answers."""
    return any(map(_REASONING.search, _unquoted(answer)))


def wants_signature(answer: Any) -> bool:
    """Whether an error answer misses the signature of an earlier tool call."""
    return any(map(_UNSIGNED.search, _unquoted(answer)))
