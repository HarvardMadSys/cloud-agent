"""Regression tests carried over from HarvardMadSys/hybridInference (MIT).

Source: ``tests/unit/serving/test_responses_translator.py`` at commit
df40a9a82a6d5a39a9ffbdfebde3650f94cb5146; see
``apps/backend/cloud_agent_shared/protocol_compat/NOTICE.md``. They guard the
vendored kernel, trimmed to what this repository uses, against drift.
"""

from __future__ import annotations

import json
import re

import pytest

from cloud_agent_shared.protocol_compat._messages import merge_leading_system_messages
from cloud_agent_shared.protocol_compat.responses_chat import (
    ResponsesStreamTranslator,
    chat_response_to_responses,
    responses_input_to_messages,
    responses_request_to_chat_params,
)

# --- request: input -> messages -------------------------------------------


def test_input_string_with_instructions():
    msgs = responses_input_to_messages("hello", instructions="be nice")
    assert msgs == [
        {"role": "system", "content": "be nice"},
        {"role": "user", "content": "hello"},
    ]


def test_input_string_no_instructions():
    assert responses_input_to_messages("hi") == [{"role": "user", "content": "hi"}]


def test_input_multimodal_parts():
    msgs = responses_input_to_messages(
        [
            {
                "type": "message",
                "role": "user",
                "content": [
                    {"type": "input_text", "text": "what is this"},
                    {"type": "input_image", "image_url": "http://x/y.png"},
                ],
            }
        ]
    )
    assert msgs == [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "what is this"},
                {"type": "image_url", "image_url": {"url": "http://x/y.png"}},
            ],
        }
    ]


def test_input_image_url_object_with_detail():
    msgs = responses_input_to_messages(
        [
            {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_image", "image_url": {"url": "u"}, "detail": "high"}],
            }
        ]
    )
    assert msgs[0]["content"][0] == {
        "type": "image_url",
        "image_url": {"url": "u", "detail": "high"},
    }


def test_input_function_call_roundtrip():
    msgs = responses_input_to_messages(
        [
            {"type": "message", "role": "user", "content": "weather?"},
            {
                "type": "function_call",
                "call_id": "call_1",
                "name": "get_weather",
                "arguments": '{"city":"sf"}',
            },
            {"type": "function_call_output", "call_id": "call_1", "output": "sunny"},
        ]
    )
    assert msgs == [
        {"role": "user", "content": "weather?"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "get_weather", "arguments": '{"city":"sf"}'},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "call_1", "content": "sunny"},
    ]


def test_input_developer_role_mapped_to_system():
    msgs = responses_input_to_messages(
        [{"type": "message", "role": "developer", "content": "be terse"}]
    )
    assert msgs == [{"role": "system", "content": "be terse"}]


def test_merge_leading_system_noop_when_already_single_and_first():
    msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}]
    assert merge_leading_system_messages(msgs) == msgs


def test_merge_leading_system_noop_when_no_system():
    msgs = [{"role": "user", "content": "hi"}]
    assert merge_leading_system_messages(msgs) == msgs


def test_merge_leading_system_preserves_extra_keys():
    # Hoisting/merging must not drop fields beyond role/content (e.g. `name`).
    msgs = [
        {"role": "user", "content": "hi"},
        {"role": "system", "content": "be terse", "name": "policy"},
    ]
    assert merge_leading_system_messages(msgs) == [
        {"role": "system", "content": "be terse", "name": "policy"},
        {"role": "user", "content": "hi"},
    ]

    # Two leading system messages collapse into one: sglang rejects more.
    msgs2 = [
        {"role": "system", "content": "top-level", "name": "policy"},
        {"role": "system", "content": "be terse"},
        {"role": "user", "content": "hi"},
    ]
    assert merge_leading_system_messages(msgs2) == [
        {"role": "system", "content": "top-level\n\nbe terse", "name": "policy"},
        {"role": "user", "content": "hi"},
    ]


def test_merge_leading_system_hoists_mid_transcript_stray():
    # A stray system message mid-history is hoisted to the front.
    msgs = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello"},
        {"role": "system", "content": "be terse"},
        {"role": "user", "content": "again"},
    ]
    assert merge_leading_system_messages(msgs) == [
        {"role": "system", "content": "be terse"},
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello"},
        {"role": "user", "content": "again"},
    ]


def test_input_function_call_output_non_string_serialized():
    msgs = responses_input_to_messages(
        [{"type": "function_call_output", "call_id": "c", "output": {"k": 1}}]
    )
    assert msgs == [{"role": "tool", "tool_call_id": "c", "content": '{"k": 1}'}]


def test_input_function_call_output_part_list_is_translated_like_message_content():
    """The spec's array form: text and images, as Codex sends a screenshot tool's result."""
    image = "data:image/png;base64,iVBORw0KGgo"
    msgs = responses_input_to_messages(
        [
            {
                "type": "function_call_output",
                "call_id": "c",
                "output": [
                    {"type": "input_text", "text": "Captured 1 image"},
                    {"type": "input_image", "image_url": image},
                ],
            },
            {
                "type": "function_call_output",
                "call_id": "d",
                "output": [{"type": "input_text", "text": "done"}],
            },
        ]
    )
    assert msgs == [
        {
            "role": "tool",
            "tool_call_id": "c",
            "content": [
                {"type": "text", "text": "Captured 1 image"},
                {"type": "image_url", "image_url": {"url": image}},
            ],
        },
        {"role": "tool", "tool_call_id": "d", "content": "done"},
    ]


# --- request: params -------------------------------------------------------


def test_params_full_mapping():
    params = responses_request_to_chat_params(
        {
            "max_output_tokens": 100,
            "temperature": 0.5,
            "top_p": 0.9,
            "reasoning": {"effort": "high"},
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": "Foo",
                    "schema": {"type": "object"},
                    "strict": True,
                }
            },
            "tools": [
                {
                    "type": "function",
                    "name": "f",
                    "description": "d",
                    "parameters": {"type": "object"},
                },
                {"type": "web_search"},
            ],
            "tool_choice": {"type": "function", "name": "f"},
        }
    )
    assert params["max_tokens"] == 100
    assert params["temperature"] == 0.5
    assert params["top_p"] == 0.9
    assert "reasoning_effort" not in params
    assert params["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "Foo", "schema": {"type": "object"}, "strict": True},
    }
    assert params["tools"] == [
        {
            "type": "function",
            "function": {"name": "f", "description": "d", "parameters": {"type": "object"}},
        }
    ]
    assert params["tool_choice"] == {"type": "function", "function": {"name": "f"}}


def test_params_json_object_format():
    params = responses_request_to_chat_params({"text": {"format": {"type": "json_object"}}})
    assert params["response_format"] == {"type": "json_object"}


def test_params_text_format_yields_no_response_format():
    params = responses_request_to_chat_params({"text": {"format": {"type": "text"}}})
    assert "response_format" not in params


def test_params_tool_choice_string_passthrough():
    params = responses_request_to_chat_params({"tool_choice": "required"})
    assert params["tool_choice"] == "required"


# --- non-streaming response translation ------------------------------------


def test_chat_response_text():
    chat = {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "model": "glm-4.7",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "Hello world"},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 9, "completion_tokens": 3, "total_tokens": 12},
    }
    r = chat_response_to_responses(
        chat,
        response_id="resp_1",
        created_at=123,
        model="glm-4.7",
        request_body={"instructions": "x"},
    )
    assert r["object"] == "response"
    assert r["status"] == "completed"
    assert r["id"] == "resp_1"
    assert r["instructions"] == "x"
    assert r["output"][0]["type"] == "message"
    assert r["output"][0]["content"][0] == {
        "type": "output_text",
        "text": "Hello world",
        "annotations": [],
    }
    assert r["usage"] == {
        "input_tokens": 9,
        "input_tokens_details": {"cached_tokens": 0},
        "output_tokens": 3,
        "output_tokens_details": {"reasoning_tokens": 0},
        "total_tokens": 12,
    }


def test_stream_reasoning_is_not_output():
    # Each of the three field names upstreams put reasoning under.
    chunks = [
        'data: {"choices":[{"index":0,"delta":{"reasoning_content":"think "}}]}\n\n',
        'data: {"choices":[{"index":0,"delta":{"thinking":"ponder "}}]}\n\n',
        'data: {"choices":[{"index":0,"delta":{"reasoning":"more"}}]}\n\n',
        'data: {"choices":[{"index":0,"delta":{"content":"hi"}}]}\n\n',
        'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\n',
    ]
    final, joined = _collect(chunks)
    assert final["output"][0]["content"][0]["text"] == "hi"
    assert "think" not in joined
    assert "ponder" not in joined


def test_chat_response_nested_usage_details_preserved():
    chat = {
        "choices": [
            {"index": 0, "message": {"role": "assistant", "content": "x"}, "finish_reason": "stop"}
        ],
        "usage": {
            "prompt_tokens": 20,
            "completion_tokens": 8,
            "total_tokens": 28,
            "prompt_tokens_details": {"cached_tokens": 12},
            "completion_tokens_details": {"reasoning_tokens": 5},
        },
    }
    r = chat_response_to_responses(chat, response_id="r", created_at=1, model="m", request_body={})
    assert r["usage"]["input_tokens_details"]["cached_tokens"] == 12
    assert r["usage"]["output_tokens_details"]["reasoning_tokens"] == 5


@pytest.mark.parametrize(
    ("provider_usage", "cached_tokens"),
    [
        pytest.param({"prompt_cache_hit_tokens": 7}, 7, id="deepseek"),
        pytest.param({"cache_read_input_tokens": 8}, 8, id="anthropic"),
        pytest.param({"prompt_tokens_details": {"cached_tokens": 9}}, 9, id="nested-openai"),
    ],
)
def test_chat_response_emits_provider_cache_usage(provider_usage, cached_tokens):
    chat = {
        "choices": [
            {"index": 0, "message": {"role": "assistant", "content": "x"}, "finish_reason": "stop"}
        ],
        "usage": {
            "prompt_tokens": 20,
            "completion_tokens": 5,
            "total_tokens": 25,
            **provider_usage,
        },
    }

    response = chat_response_to_responses(
        chat, response_id="r", created_at=1, model="m", request_body={}
    )

    assert response["usage"]["input_tokens_details"]["cached_tokens"] == cached_tokens


@pytest.mark.parametrize(
    ("provider_usage", "cached_tokens"),
    [
        pytest.param({"prompt_cache_hit_tokens": 7}, 7, id="deepseek"),
        pytest.param({"cache_read_input_tokens": 8}, 8, id="anthropic"),
        pytest.param({"prompt_tokens_details": {"cached_tokens": 9}}, 9, id="nested-openai"),
    ],
)
def test_stream_translator_emits_provider_cache_usage(provider_usage, cached_tokens):
    usage = {
        "prompt_tokens": 20,
        "completion_tokens": 5,
        "total_tokens": 25,
        **provider_usage,
    }
    chunks = [
        "data: "
        + json.dumps(
            {
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                "usage": usage,
            }
        )
        + "\n\n"
    ]

    final, _joined = _collect(chunks)

    assert final["usage"]["input_tokens_details"]["cached_tokens"] == (cached_tokens)


def test_chat_response_length_is_incomplete():
    chat = {
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "x"},
                "finish_reason": "length",
            }
        ]
    }
    r = chat_response_to_responses(chat, response_id="r", created_at=1, model="m", request_body={})
    assert r["status"] == "incomplete"
    assert r["incomplete_details"] == {"reason": "max_output_tokens"}


def test_chat_response_tool_calls():
    chat = {
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_9",
                            "type": "function",
                            "function": {"name": "g", "arguments": "{}"},
                        }
                    ],
                },
                "finish_reason": "tool_calls",
            }
        ]
    }
    r = chat_response_to_responses(chat, response_id="r", created_at=1, model="m", request_body={})
    assert r["output"][0]["type"] == "function_call"
    assert r["output"][0]["call_id"] == "call_9"
    assert r["output"][0]["name"] == "g"


# --- streaming -------------------------------------------------------------


def _collect(chunks):
    t = ResponsesStreamTranslator(
        response_id="resp_s", created_at=1, model="glm-4.7", request_body={}
    )
    out = []
    for c in chunks:
        out.extend(t.feed(c))
    out.extend(t.finalize())
    ended = next(e for e in reversed(out) if e.startswith("event: response."))
    return json.loads(ended.split("data: ", 1)[1])["response"], "".join(out)


def _output_item_added_events(joined: str) -> list[dict]:
    return [
        json.loads(line[len("data: ") :])
        for line in joined.splitlines()
        if line.startswith("data: ") and '"response.output_item.added"' in line
    ]


def test_stream_text_event_sequence():
    chunks = [
        'data: {"choices":[{"index":0,"delta":{"role":"assistant"}}]}\n\n',
        'data: {"choices":[{"index":0,"delta":{"content":"Hel"}}]}\n\n',
        'data: {"choices":[{"index":0,"delta":{"content":"lo"}}]}\n\n',
        'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}],'
        '"usage":{"prompt_tokens":3,"completion_tokens":2,"total_tokens":5}}\n\n',
        "data: [DONE]\n\n",
    ]
    final, joined = _collect(chunks)
    for ev in (
        "response.created",
        "response.in_progress",
        "response.output_item.added",
        "response.content_part.added",
        "response.output_text.delta",
        "response.output_text.done",
        "response.content_part.done",
        "response.output_item.done",
        "response.completed",
    ):
        assert f"event: {ev}" in joined, ev
    assert '"delta": "Hel"' in joined
    assert final["output"][0]["content"][0]["text"] == "Hello"
    assert final["usage"]["output_tokens"] == 2


def test_stream_keepalive_comment_forwarded():
    # Upstream keepalive comments are forwarded so idle streams stay alive.
    t = ResponsesStreamTranslator(response_id="r", created_at=1, model="m", request_body={})
    assert list(t.feed(": keepalive\n\n")) == [": keepalive\n\n"]


def test_stream_tool_call():
    chunks = [
        'data: {"choices":[{"index":0,"delta":{"role":"assistant"}}]}\n\n',
        'data: {"choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"id":"call_7",'
        '"type":"function","function":{"name":"get_weather","arguments":""}}]}}]}\n\n',
        'data: {"choices":[{"index":0,"delta":{"tool_calls":[{"index":0,'
        '"function":{"arguments":"{\\"c\\":1}"}}]}}]}\n\n',
        'data: {"choices":[{"index":0,"delta":{},"finish_reason":"tool_calls"}]}\n\n',
    ]
    final, joined = _collect(chunks)
    assert '"type": "function_call"' in joined
    assert '"name": "get_weather"' in joined
    assert "event: response.function_call_arguments.delta" in joined
    assert "event: response.function_call_arguments.done" in joined
    # With no text, the tool call is the first item, at output_index 0.
    added = _output_item_added_events(joined)
    assert added and added[0]["output_index"] == 0
    assert added[0]["item"]["type"] == "function_call"
    fc = final["output"][0]
    assert fc["type"] == "function_call"
    assert fc["arguments"] == '{"c":1}'


def test_stream_split_tool_name_accumulates():
    chunks = [
        'data: {"choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"id":"c",'
        '"function":{"name":"get_"}}]}}]}\n\n',
        'data: {"choices":[{"index":0,"delta":{"tool_calls":[{"index":0,'
        '"function":{"name":"weather"}}]}}]}\n\n',
        'data: {"choices":[{"index":0,"delta":{},"finish_reason":"tool_calls"}]}\n\n',
    ]
    final, _ = _collect(chunks)
    assert final["output"][0]["name"] == "get_weather"


def test_tool_choice_function_not_a_dict_does_not_raise():
    # A malformed nested tool_choice (function is a string) must not AttributeError.
    params = responses_request_to_chat_params(
        {"tool_choice": {"type": "function", "function": "f"}}
    )
    assert "tool_choice" in params


def test_stream_length_finish_emits_incomplete_terminal():
    chunks = [
        'data: {"choices":[{"index":0,"delta":{"content":"partial"}}]}\n\n',
        'data: {"choices":[{"index":0,"delta":{},"finish_reason":"length"}]}\n\n',
    ]
    final, joined = _collect(chunks)
    assert "event: response.incomplete" in joined
    assert "event: response.completed" not in joined
    assert final["status"] == "incomplete"
    assert final["incomplete_details"] == {"reason": "max_output_tokens"}


def test_stream_tool_before_text_orders_final_output_by_index():
    # function_call takes output_index 0, and the later message 1.
    chunks = [
        'data: {"choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"id":"c",'
        '"type":"function","function":{"name":"f","arguments":"{}"}}]}}]}\n\n',
        'data: {"choices":[{"index":0,"delta":{"content":"hi"}}]}\n\n',
        'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\n',
    ]
    final, _ = _collect(chunks)
    assert [o["type"] for o in final["output"]] == ["function_call", "message"]


def test_stream_text_tool_text_keeps_both_messages():
    # text -> tool call -> more text: two distinct message items plus the tool,
    # each attributed to its own output_index and id.
    chunks = [
        'data: {"choices":[{"index":0,"delta":{"content":"first"}}]}\n\n',
        'data: {"choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"id":"c",'
        '"type":"function","function":{"name":"f","arguments":"{}"}}]}}]}\n\n',
        'data: {"choices":[{"index":0,"delta":{"content":"second"}}]}\n\n',
        'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\n',
    ]
    final, joined = _collect(chunks)
    added = _output_item_added_events(joined)
    assert [(a["output_index"], a["item"]["type"]) for a in added] == [
        (0, "message"),
        (1, "function_call"),
        (2, "message"),
    ]
    out = final["output"]
    assert [o["type"] for o in out] == ["message", "function_call", "message"]
    assert out[0]["content"][0]["text"] == "first"
    assert out[2]["content"][0]["text"] == "second"
    # Distinct message item ids.
    assert out[0]["id"] != out[2]["id"]


def test_stream_error_emits_failed():
    final, joined = _collect(['data: {"error":{"message":"boom","code":500}}\n\n'])
    assert "event: response.failed" in joined
    assert "event: error" in joined
    assert '"message": "boom"' in joined
    assert final["error"]["message"] == "boom"


def test_stream_empty_finalizes_completed():
    final, joined = _collect([])
    assert final["status"] == "completed"
    assert final["output"] == []
    assert "event: response.completed" in joined


def test_stream_events_are_well_formed_sse():
    _, joined = _collect(['data: {"choices":[{"index":0,"delta":{"content":"hi"}}]}\n\n'])
    # Every event block is "event: <type>\ndata: {json}\n\n".
    blocks = [b for b in joined.split("\n\n") if b.strip()]
    for b in blocks:
        lines = b.split("\n")
        assert lines[0].startswith("event: ")
        assert lines[1].startswith("data: ")
        json.loads(lines[1][len("data: ") :])
    # Sequence numbers are monotonic from zero.
    seqs = [int(x) for x in re.findall(r'"sequence_number": (\d+)', joined)]
    assert seqs == sorted(seqs)
    assert seqs[0] == 0
