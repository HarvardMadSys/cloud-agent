"""A provider's refusal: a full context is recognized, and nothing else is taken for one."""

from __future__ import annotations

import json
from typing import Any

import pytest

from cloud_agent_shared.protocol_compat import ANTHROPIC_MESSAGES, RESPONSES
from cloud_agent_shared.protocol_compat.refusals import full_context, takes_no_images
from cloud_agent_shared.protocol_compat.stream import ClientStream


def _openai(message: str, code: Any = None, kind: str = "invalid_request_error") -> dict[str, Any]:
    return {"error": {"message": message, "type": kind, "param": "messages", "code": code}}


_FULL: dict[str, Any] = {
    "openai": _openai(
        "This model's maximum context length is 128000 tokens. However, your messages resulted "
        "in 130504 tokens. Please reduce the length of the messages.",
        "context_length_exceeded",
    ),
    "openai-newer": _openai(
        "Your input exceeds the context window of this model. Please adjust your input and try "
        "again.",
        "context_length_exceeded",
    ),
    "code-alone": _openai("", "context_length_exceeded"),
    "vllm": {
        "object": "error",
        "message": "This model's maximum context length is 32768 tokens. However, you requested "
        "40000 tokens (39000 in the messages, 1000 in the completion). Please reduce the length "
        "of the messages or completion.",
        "type": "BadRequestError",
        "code": 400,
    },
    "sglang": _openai(
        "The input (40000 tokens) is longer than the model's context length (32768 tokens)."
    ),
    "openrouter": {
        "error": {
            "code": 400,
            "message": "This endpoint's maximum context length is 131072 tokens. However, you "
            "requested about 140000 tokens (130000 of text input, 6000 of tool input, 4000 in the "
            "output). Please reduce the length of either one.",
        }
    },
    "openrouter-nested": {
        "error": {
            "code": 400,
            "message": "Provider returned error",
            "metadata": {
                "raw": json.dumps(_openai("Please reduce the length of the messages.")),
                "provider_name": "Groq",
            },
        }
    },
    "openrouter-nested-text": {
        "error": {
            "code": 400,
            "message": "Provider returned error",
            "metadata": {"raw": "Input length 9 exceeds the maximum allowed input length of 8"},
        }
    },
    "gemini": [
        {
            "error": {
                "code": 400,
                "message": "The input token count (1196265) exceeds the maximum number of tokens "
                "allowed (1048576).",
                "status": "INVALID_ARGUMENT",
            }
        }
    ],
    "xai": {
        "code": "Client specified an invalid argument",
        "error": "This model's maximum prompt length is 131072 but the request contains 537812 "
        "tokens.",
    },
    "cerebras": {
        "message": "Please reduce the length of the messages or completion. Current length is "
        "9000 while limit is 8192",
        "type": "invalid_request_error",
        "param": "messages",
        "code": "context_length_exceeded",
    },
    "mistral": {
        "object": "error",
        "message": "Prompt contains 40000 tokens and 0 draft tokens, too large for model with "
        "32768 maximum context length",
        "type": "invalid_request_prompt",
        "code": "3051",
    },
    "kimi": _openai(
        "Invalid request: Your request exceeded model token limit: 262144 (requested: 270000)"
    ),
    "zai": {"error": {"code": "1261", "message": "Prompt exceeds max length"}},
    "dashscope": _openai(
        "<400> InternalError.Algo.InvalidParameter: Range of input length should be [1, 129024]",
        "invalid_parameter_error",
    ),
    "minimax": _openai("invalid params, context window exceeds limit (2013)"),
    "llama.cpp": {
        "error": {
            "code": 400,
            "message": "request (9000 tokens) exceeds the available context size (8192 tokens), "
            "try increasing it",
            "type": "exceed_context_size_error",
        }
    },
    "lm-studio": {
        "error": "The number of tokens to keep from the initial prompt is greater than the "
        "context length."
    },
    "tgi": {
        "error": "Input validation error: `inputs` tokens + `max_new_tokens` must be <= 4096. "
        "Given: 4000 `inputs` tokens and 200 `max_new_tokens`",
        "error_type": "validation",
    },
    "cohere": {
        "message": "too many tokens: total number of tokens in the prompt cannot exceed 128000 - "
        "received 130000."
    },
    "litellm": _openai("litellm.ContextWindowExceededError: Prompt tokens 9 > 8"),
}

_CONVERSATION = "why does it say: maximum context length is 65536 tokens, prompt is too long?"
_OTHER: dict[str, Any] = {
    "max-tokens-openai": _openai(
        "max_tokens is too large: 32000. This model supports at most 16384 completion tokens, "
        "whereas you provided 32000.",
        "invalid_value",
    ),
    "max-tokens-deepseek": _openai(
        "Invalid max_tokens value, the valid range of max_tokens is [1, 8192]"
    ),
    "max-tokens-dashscope": _openai("Range of max_tokens should be [1, 8192]"),
    "one-long-string": _openai(
        "Invalid 'messages[3].content': string too long. Expected a string with maximum length "
        "10485760, but got a string with length 11000000 instead.",
        "string_above_max_length",
    ),
    "tokens-per-minute": _openai(
        "Request too large for model `m` on tokens per minute (TPM): Limit 6000, Requested 9000, "
        "please reduce your message size and try again.",
        "rate_limit_exceeded",
        "tokens",
    ),
    "tokens-per-minute-says-messages": _openai(
        "Rate limit reached: 9000 tokens per minute. Reduce the length of the messages."
    ),
    "no-images": _openai("Invalid content type. image_url is only supported by certain models."),
    "a-tool": _openai("Invalid schema for function 'Bash': maximum depth exceeded"),
    "a-model": _openai("The model `m` does not exist", "model_not_found"),
    "tool-call-ids": _openai(
        "An assistant message with 'tool_calls' must be followed by tool "
        "messages responding to each 'tool_call_id'."
    ),
    "answer-limit": _openai(
        "max_tokens (32000) exceeds the maximum number of tokens allowed (8192)"
    ),
    "answer-limit-named": _openai(
        "Invalid max_completion_tokens: the maximum context length is not the limit here"
    ),
    "policy": _openai("The response was filtered.", "content_filter"),
    # Validation errors repeat what was sent, and so whatever the conversation is about.
    "echo-fastapi": {"detail": [{"loc": ["messages", 0], "input": _CONVERSATION, "msg": "bad"}]},
    "echo-vllm": {
        "object": "error",
        "message": f"[{{'type': 'missing', 'loc': ('body',), 'input': '{_CONVERSATION}'}}]",
        "code": 400,
    },
    "echo-pydantic": {
        "message": f"1 validation error for Request\nmessages.0\n  input_value='{_CONVERSATION}'"
    },
    "echo-elsewhere": {**_openai("Invalid request"), "request": {"messages": [_CONVERSATION]}},
    "empty": {},
    "a-list": [],
    "not-an-object": "maximum context length",
}


@pytest.mark.parametrize("name", _FULL)
def test_a_full_context_is_recognized(name):
    full = full_context(json.dumps(_FULL[name]).encode())
    assert full is not None
    assert "too long" in full.message(ANTHROPIC_MESSAGES, 32000)
    assert "context window" in full.message(RESPONSES)


@pytest.mark.parametrize("name", _OTHER)
def test_another_refusal_is_not_taken_for_a_full_context(name):
    assert full_context(json.dumps(_OTHER[name]).encode()) is None


@pytest.mark.parametrize("body", [b"", b"<html>maximum context length</html>", b"\xff{", b"[1]"])
def test_an_unreadable_refusal_has_no_reason(body):
    assert full_context(body) is None


def test_claude_code_is_told_the_counts_it_compacts_by():
    full = full_context(_FULL["openai"])
    assert full is not None
    assert full.message(ANTHROPIC_MESSAGES, 32000) == (
        "prompt is too long: 130504 tokens > 128000 maximum"
    )


@pytest.mark.parametrize(
    "message",
    [
        "'max_tokens' or 'max_completion_tokens' is too large: 32000. This model's maximum context "
        "length is 40000 tokens and your request has 20000 input tokens (32000 > 40000 - 20000).",
        "This model's maximum context length is 40000 tokens. However, you requested 52000 tokens "
        "(20000 in the messages, 32000 in the completion).",
        "Requested token count exceeds the model's maximum context length of 40000 tokens. You "
        "requested a total of 52000 tokens: 20000 tokens from the input messages and 32000 tokens "
        "for the completion.",
        "`inputs` tokens + `max_new_tokens` must be <= 40000. Given: 20000 `inputs` tokens and "
        "32000 `max_new_tokens`",
        "This endpoint's maximum context length is 40000 tokens. However, you requested about "
        "52000 tokens (15000 of text input, 5000 of tool input, 32000 in the output).",
    ],
)
def test_a_request_that_only_leaves_too_little_room_for_the_answer_is_not_compacted(message):
    """Claude Code asks for a shorter answer on these words, and keeps the conversation."""
    full = full_context(_openai(message))
    assert full is not None
    assert full.message(ANTHROPIC_MESSAGES, 32000) == (
        "input length and `max_tokens` exceed context limit: 20000 + 32000 > 40000"
    )


#: vLLM, word for word: 0.18 and 0.19 count no further than where the request no longer
#: fits, or only the characters; 0.16 and 0.17 do the same and do not say so.
_COUNTED_NO_FURTHER = {
    "0.18": "This model's maximum context length is 65536 tokens. However, you requested 32000 "
    "output tokens and your prompt contains at least 33537 input tokens, for a total of at least "
    "65537 tokens. Please reduce the length of the input prompt or the number of requested output "
    "tokens.",
    "0.18-characters": "This model's maximum context length is 65536 tokens. However, you "
    "requested 32000 output tokens and your prompt contains 5000000 characters (more than 4292608 "
    "characters, which is the upper bound for 33536 input tokens). Please reduce the length of "
    "the input prompt or the number of requested output tokens.",
    "0.16": "You passed 33537 input tokens and requested 32000 output tokens. However, the "
    "model's context length is only 65536 tokens, resulting in a maximum input length of 33536 "
    "tokens. Please reduce the length of the input prompt.",
    "0.16-characters": "You passed 5000000 input characters and requested 32000 output tokens. "
    "However, the model's context length is only 65536 tokens, resulting in a maximum input "
    "length of 33536 tokens (at most 4292608 characters). Please reduce the length of the input "
    "prompt.",
}


@pytest.mark.parametrize("version", _COUNTED_NO_FURTHER)
def test_an_input_of_unknown_length_gets_half_the_answer_before_a_summary(version):
    full = full_context(_openai(_COUNTED_NO_FURTHER[version], 400, "BadRequestError"))
    assert full is not None
    assert full.message(ANTHROPIC_MESSAGES, 32000) == (
        "input length and `max_tokens` exceed context limit: 49536 + 32000 > 65536"
    )


def test_half_of_a_short_answer_is_no_help():
    message = _COUNTED_NO_FURTHER["0.18"].replace("32000", "6000").replace("33537", "59537")
    full = full_context(_openai(message))
    assert full is not None and full.message(ANTHROPIC_MESSAGES, 6000) == "prompt is too long"


@pytest.mark.parametrize(
    "message",
    [
        "This model's maximum context length is 65536 tokens. However, you requested 32000 output "
        "tokens and your prompt contains 40000 input tokens, for a total of 72000 tokens (40000 + "
        "32000 = 72000 > 65536). Please reduce the length of the input prompt or the number of "
        "requested output tokens.",
        "You passed 40000 input tokens and requested 32000 output tokens. However, the model's "
        "context length is only 65536 tokens, resulting in a maximum input length of 33536 "
        "tokens. Please reduce the length of the input prompt.",
        "input length and `max_tokens` exceed context limit: 40000 + 32000 > 65536, decrease "
        "input length or `max_tokens` and try again",
    ],
    ids=["vllm-0.18", "vllm-0.16", "anthropic"],
)
def test_a_counted_input_keeps_its_count(message):
    full = full_context(_openai(message))
    assert full is not None
    assert full.message(ANTHROPIC_MESSAGES, 32000) == (
        "input length and `max_tokens` exceed context limit: 40000 + 32000 > 65536"
    )


def test_a_context_with_no_room_for_an_answer_is_full():
    full = full_context(
        _openai("maximum context length is 40000 tokens (39000 in the messages, 9 in the output)")
    )
    assert full is not None and full.message(ANTHROPIC_MESSAGES, 32000) == "prompt is too long"


@pytest.mark.parametrize("client", [RESPONSES, ANTHROPIC_MESSAGES])
def test_a_full_context_said_inside_the_stream_reaches_the_client(client):
    stream = ClientStream(client, model="m", request_body={"max_tokens": 32000})
    assert stream.feed(_FULL["openai"]) == []
    said = "".join(stream.finish())
    assert not stream.succeeded
    if client == RESPONSES:
        assert '"code": "context_length_exceeded"' in said
    else:
        assert "prompt is too long: 130504 tokens > 128000 maximum" in said
        assert '"type": "invalid_request_error"' in said
    assert "reduce the length" not in said


_TEXT_ONLY = {
    "openai": "Invalid content type. image_url is only supported by certain models.",
    "deepseek": "Failed to deserialize the JSON body into the target type: messages[4]: unknown "
    "variant `image_url`, expected `text` at line 1 column 2035",
    "openrouter": "No endpoints found that support image input",
    "vllm": "qwen3-8b is not a multimodal model",
    "vllm-limit": "At most 0 image(s) may be provided in one prompt.",
    "sglang": "image input is not supported for this model",
    "llama.cpp": "image input is not supported - hint: if this is unexpected, you may need to "
    "provide the mmproj",
    "mistral": "Image input is not enabled for this model",
    "groq": "'messages.2' : for 'role:user' the following must be satisfied[('messages.2.content' "
    ": value must be a string)]",
    "content-type": "Content type 'image_url' is not supported by this model",
    "does-not-support": "The model `m` does not support image inputs.",
    "gateway": "Only 'text' content type is supported.",
    "litellm": "litellm.BadRequestError: OpenAIException - glm-4.6 does not support images",
    "bare": "Images are not supported",
    "two-sentences": "This model doesn't support image input. Remove the image and try again.",
    "chinese": "该模型不支持图片",
}


@pytest.mark.parametrize("name", _TEXT_ONLY)
def test_a_model_that_reads_no_images_is_recognized(name):
    assert takes_no_images(json.dumps(_openai(_TEXT_ONLY[name])).encode())
    assert takes_no_images(json.dumps({"error": _TEXT_ONLY[name]}).encode())


@pytest.mark.parametrize(
    "message",
    [
        "Invalid value for 'temperature': must be at most 2.",
        "This model does not support image format image/webp.",
        "Unsupported image format. Images must be PNG or JPEG.",
        "The model does not support image URLs, please send base64 data.",
        "At most 1 image(s) may be provided in one request.",
        "Invalid request: prepare image failed: failed to decode image",
        "The image data you provided does not represent a valid image.",
        "messages.4: image exceeds 5 MB maximum",
        "Your request was rejected by the safety system. The image may be against our policy.",
        "Cannot process image at index 0.",
        "cannot read image: invalid data",
        "The model cannot read image: invalid data",
        "The model cannot process image at index 0",
        "The model cannot process image",
        "The model cannot read image - invalid data",
        "This model does not support images larger than 5 MB",
        "Image inputs are not supported for batch requests",
        "Animated images are not supported",
        "CMYK images are not supported",
        "Failed to process image: image content is not supported",
        "GIF: images are not supported",
        "image/webp - image is not supported",
        "Invalid image data: image data is not supported",
        "Remote images are not supported",
        "Image inputs are not supported in JSON mode",
        "JSON mode: image inputs are not supported",
        "When tools are used, this model does not support images.",
        "Tool calling with image inputs is not supported",
        "This model does not support image detail 'original'",
        "Images are not supported in the system message",
        "'messages.0' : for 'role:system' the following must be satisfied[('messages.0.content' : "
        "value must be a string)]",
        "At most 10 image(s) may be provided in one prompt.",
        "This model does not support tools.",
        "tool_choice is not supported for this model",
        "This model's maximum context length is 65536 tokens. However, your messages resulted in "
        "70211 tokens.",
    ],
)
def test_another_refusal_does_not_make_a_model_text_only(message):
    assert not takes_no_images(json.dumps(_openai(message)).encode())


@pytest.mark.parametrize("body", [b"", b"image input is not supported", b"[]", b"{}", b"null"])
def test_only_an_error_object_says_that_a_model_reads_no_images(body):
    assert not takes_no_images(body)
