"""Reading what a model request used out of the provider's answer, in each API's shape."""

from __future__ import annotations

import json

import pytest

from cloud_agent.domain import model_usage
from cloud_agent.domain.model_usage import (
    AUDIO_TOKEN_ESTIMATE,
    CHAT,
    IMAGE_TOKEN_ESTIMATE,
    MESSAGES,
    RESPONSES,
    VIDEO_TOKEN_ESTIMATE,
    TokenUsage,
    UsageReader,
    billable_output,
    estimated_prompt_tokens,
)

_EVENTS = "text/event-stream; charset=utf-8"
_JSON = "application/json"


def _sse(*events: dict | str, ending: str = "\n\n") -> bytes:
    """An event stream of ``events``, each a ``data:`` line."""
    lines = [
        f"data: {event if isinstance(event, str) else json.dumps(event)}{ending}"
        for event in events
    ]
    return "".join(lines).encode()


def _read(api: str, body: bytes, *, content_type: str, step: int | None = None) -> UsageReader:
    reader = UsageReader(api, content_type=content_type)
    if step is None:
        reader.feed(body)
    else:
        for start in range(0, len(body), step):
            reader.feed(body[start : start + step])
    return reader


# -- Chat Completions ----------------------------------------------------------

_CHAT_STREAM = _sse(
    {"choices": [{"delta": {"content": "Hel"}}], "usage": None},
    {"choices": [{"delta": {"content": 'lo, "usage" and all'}}]},
    {
        "choices": [],
        "usage": {
            "prompt_tokens": 1200,
            "completion_tokens": 300,
            "total_tokens": 1500,
            "prompt_tokens_details": {"cached_tokens": 1000},
            "completion_tokens_details": {"reasoning_tokens": 120},
        },
    },
    "[DONE]",
)


@pytest.mark.parametrize("step", [1])
def test_a_chat_stream_names_its_usage_on_the_last_chunk(step) -> None:
    reader = _read(CHAT, _CHAT_STREAM, content_type=_EVENTS, step=step)

    # Reasoning is part of the completion count here: the total says so.
    assert reader.usage() == TokenUsage(prompt=1200, cache_read=1000, output=300)
    assert not reader.billed(0)[1]
    # An answer read to its end is billed what it named.
    assert reader.produced_tokens > 0
    assert reader.billed(1) == (TokenUsage(prompt=1200, cache_read=1000, output=300), False)


def test_a_plain_chat_answer_names_its_usage_on_the_body() -> None:
    body = json.dumps(
        {
            "choices": [{"message": {"content": "Hello"}}],
            "usage": {"prompt_tokens": 40, "completion_tokens": 5, "total_tokens": 45},
        }
    ).encode()

    reader = _read(CHAT, body, content_type=_JSON, step=11)

    assert reader.usage() == TokenUsage(prompt=40, output=5)
    assert not reader.billed(0)[1]


def test_a_gateway_that_names_cache_and_reasoning_beside_the_counts_is_read_too() -> None:
    # The same facts outside the ``…_details`` records, as some gateways write them.
    usage = {
        "prompt_tokens": 900,
        "completion_tokens": 50,
        "total_tokens": 1010,
        "reasoning_tokens": 60,
        "cache_read_tokens": 700,
        "cached_tokens": 700,
        "cache_write_tokens": 100,
    }

    reader = _read(CHAT, _sse({"choices": [], "usage": usage}, "[DONE]"), content_type=_EVENTS)

    # The total counts reasoning on top of the completion, so it is charged too.
    assert reader.usage() == TokenUsage(prompt=900, cache_read=700, cache_write=100, output=110)


@pytest.mark.parametrize(
    ("completion", "reasoning", "total", "billed"),
    [
        # Included in the completion count.
        (300, 120, 1300, 300),
        # Counted on top of it.
        (300, 120, 1420, 420),
        # No total: the dearer reading.
        (300, 120, None, 420),
    ],
)
def test_reasoning_is_charged_once(completion, reasoning, total, billed) -> None:
    assert (
        billable_output(prompt=1000, completion=completion, reasoning=reasoning, total=total)
        == billed
    )


# -- Responses -----------------------------------------------------------------

_RESPONSE_USAGE = {
    "input_tokens": 5000,
    "input_tokens_details": {"cached_tokens": 4000},
    "output_tokens": 800,
    "output_tokens_details": {"reasoning_tokens": 500},
    "total_tokens": 5800,
}


@pytest.mark.parametrize("ending", ["response.completed", "response.incomplete"])
def test_a_responses_stream_names_its_usage_on_the_event_that_ends_it(ending) -> None:
    stream = _sse(
        {"type": "response.created", "response": {"id": "resp_1", "usage": None}},
        {"type": "response.output_text.delta", "delta": "Hi"},
        {"type": ending, "response": {"id": "resp_1", "usage": _RESPONSE_USAGE}},
    )

    reader = _read(RESPONSES, stream, content_type=_EVENTS, step=13)

    assert reader.usage() == TokenUsage(prompt=5000, cache_read=4000, output=800)
    assert not reader.billed(0)[1]


# -- Messages ------------------------------------------------------------------

_MESSAGE_START = {
    "type": "message_start",
    "message": {
        "id": "msg_1",
        "usage": {
            "input_tokens": 30,
            "cache_read_input_tokens": 9000,
            "cache_creation_input_tokens": 500,
            "output_tokens": 1,
        },
    },
}


@pytest.mark.parametrize("ending", ["\r\n\r\n"])
def test_a_messages_stream_names_its_input_first_and_its_output_last(ending) -> None:
    stream = _sse(
        _MESSAGE_START,
        {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Hi"}},
        {"type": "message_delta", "delta": {}, "usage": {"output_tokens": 420}},
        {"type": "message_stop"},
        ending=ending,
    )

    reader = _read(MESSAGES, stream, content_type=_EVENTS, step=17)

    # Its input count leaves the cached tokens out; a price list counts them in.
    assert reader.usage() == TokenUsage(prompt=9530, cache_read=9000, cache_write=500, output=420)
    assert not reader.billed(0)[1]


def test_a_plain_messages_answer_names_its_usage_on_the_body() -> None:
    body = json.dumps(
        {"type": "message", "usage": {"input_tokens": 12, "output_tokens": 7}}
    ).encode()

    reader = _read(MESSAGES, body, content_type=_JSON)

    assert reader.usage() == TokenUsage(prompt=12, output=7)
    assert not reader.billed(0)[1]


# -- answers that end early, or name nothing ----------------------------------


@pytest.mark.parametrize(
    ("api", "body", "content_type"),
    [
        # A stream that ended before its usage chunk, and one that never sends one.
        (CHAT, _sse({"choices": [{"delta": {"content": "Hel"}}]}), _EVENTS),
        (CHAT, _sse({"choices": [{"delta": {"content": "Hello"}}]}, "[DONE]"), _EVENTS),
        (RESPONSES, _sse({"type": "response.output_text.delta", "delta": "Hi"}), _EVENTS),
        # A plain answer cut off in the middle, and one that is not JSON.
        (CHAT, b'{"choices": [{"message": {"content": "Hel', _JSON),
        (CHAT, b"<html>gateway timeout</html>", "text/html"),
        # A usage record that names nothing a count can be read from.
        (CHAT, b'{"usage": {"prompt_tokens": "many", "completion_tokens": -4}}', _JSON),
        (CHAT, b'{"usage": {"prompt_tokens": true}}', _JSON),
    ],
)
def test_an_answer_that_names_no_usage_has_none(api, body, content_type) -> None:
    reader = _read(api, body, content_type=content_type)

    assert reader.usage() is None
    assert reader.billed(0)[1]


_OVERLOADED = {"type": "overloaded_error", "message": "Overloaded"}
_BUSY = {"error": _OVERLOADED}
_FAILED = {"type": "response.failed", "response": {**_BUSY, "output": [], "usage": None}}
_ERROR = {"type": "error", **_BUSY}


def _delta(**fields: object) -> dict:
    return {"choices": [{"index": 0, "delta": fields, "finish_reason": None}]}


def _added(**item: object) -> dict:
    item = {"id": "item_1", "status": "in_progress", **item}
    return {"type": "response.output_item.added", "output_index": 0, "item": item}


@pytest.mark.parametrize(
    ("api", "events"),
    [
        (CHAT, [_BUSY]),
        (CHAT, [_delta(role="assistant", content=""), _BUSY, "[DONE]"]),
        (CHAT, [{**_delta(role="assistant", content="", tool_calls=[]), **_BUSY}]),
        (CHAT, [{"choices": [{"index": 0, "delta": {}, **_BUSY}], **_BUSY}]),
        (MESSAGES, [_ERROR]),
        (MESSAGES, [{"type": "message_start", "message": {"content": []}}, _ERROR]),
        (
            MESSAGES,
            [
                {"type": "content_block_start", "content_block": {"type": "text", "text": ""}},
                _ERROR,
            ],
        ),
        (RESPONSES, [{"type": "response.created", "response": {"output": []}}, _FAILED]),
        (RESPONSES, [_added(type="reasoning", summary=[]), _FAILED]),
        (RESPONSES, [{"type": "keepalive", "sequence_number": 3}, _ERROR]),
        (RESPONSES, [_BUSY]),
    ],
)
def test_a_stream_of_the_providers_error_alone_was_not_served(api, events) -> None:
    assert _read(api, _sse(*events), content_type=_EVENTS).refused


@pytest.mark.parametrize(
    ("api", "events"),
    [
        # Cut off, or finished, without an error.
        (CHAT, []),
        (CHAT, [{**_delta(content=""), "error": None}, "[DONE]"]),
        # With usage named.
        (MESSAGES, [{"type": "message_start", "message": {"usage": {"input_tokens": 9}}}, _ERROR]),
        # After output, in whatever form.
        (CHAT, [_delta(content="Hi"), _BUSY]),
        (CHAT, [_delta(content=[{"type": "text", "text": "Hi"}]), _BUSY]),
        (CHAT, [_delta(function_call={"name": "f", "arguments": ""}), _BUSY]),
        (CHAT, [_delta(reasoning_details=[{"type": "reasoning.encrypted", "data": "a"}]), _BUSY]),
        (CHAT, [_delta(audio={"id": "audio_1", "data": "UklG"}), _BUSY]),
        (CHAT, [_delta(something_new="Hi"), _BUSY]),
        (CHAT, ["{not json", _BUSY]),
        (
            MESSAGES,
            [
                {
                    "type": "content_block_start",
                    "content_block": {"type": "redacted_thinking", "data": "a"},
                },
                _ERROR,
            ],
        ),
        (
            MESSAGES,
            [
                {
                    "type": "content_block_delta",
                    "delta": {"type": "signature_delta", "signature": "a"},
                },
                _ERROR,
            ],
        ),
        (RESPONSES, [_added(type="function_call", name="f", arguments=""), _FAILED]),
        (
            RESPONSES,
            [{"type": "response.output_item.done", "item": {"type": "message"}}, _FAILED],
        ),
        (
            RESPONSES,
            [
                {
                    "type": "response.image_generation_call.partial_image",
                    "partial_image_b64": "iVBO",
                },
                _ERROR,
            ],
        ),
        (
            RESPONSES,
            [{**_FAILED, "response": {**_BUSY, "output": [{"type": "message"}]}}],
        ),
    ],
)
def test_a_stream_that_may_have_served_something_is_recorded(api, events) -> None:
    assert not _read(api, _sse(*events), content_type=_EVENTS).refused


@pytest.mark.parametrize(
    ("answer", "refused"),
    [
        (_BUSY, True),
        ({**_BUSY, "choices": [{"message": {"role": "assistant", "content": ""}}]}, True),
        ({**_BUSY, "choices": [{"message": {"role": "assistant", "content": "Hi"}}]}, False),
        ({**_BUSY, "output": [{"type": "message"}]}, False),
        ({"id": "answer"}, False),
    ],
)
def test_a_plain_answer_is_refused_by_the_same_rule(answer, refused) -> None:
    reader = _read(CHAT, json.dumps(answer).encode(), content_type=_JSON)
    assert reader.refused is refused


def test_a_line_too_long_to_read_may_have_held_output(monkeypatch) -> None:
    monkeypatch.setattr("cloud_agent.domain.model_usage.MAX_READ_BYTES", 200)
    assert not _read(CHAT, _sse(_delta(content="x" * 300), _BUSY), content_type=_EVENTS).refused


def test_an_encoded_answer_is_not_read() -> None:
    body = json.dumps({"usage": {"prompt_tokens": 40, "completion_tokens": 5}}).encode()
    for encoding in ("gzip", "br", "zstd"):
        reader = UsageReader(CHAT, content_type=_JSON, content_encoding=encoding)
        reader.feed(body)
        assert reader.usage() is None
    reader = UsageReader(CHAT, content_type=_JSON, content_encoding="identity")
    reader.feed(body)
    assert reader.usage() == TokenUsage(prompt=40, output=5)


def test_a_line_too_long_to_keep_is_let_go_by_and_the_next_one_is_read(monkeypatch) -> None:
    monkeypatch.setattr(model_usage, "MAX_READ_BYTES", 256)
    long_event = {"choices": [{"delta": {"content": "x" * 600}}], "usage": {"prompt_tokens": 1}}
    stream = _sse(long_event, {"choices": [], "usage": {"prompt_tokens": 9}}, "[DONE]")

    reader = _read(CHAT, stream, content_type=_EVENTS, step=50)

    # The long line was not held, so what it said is not known; the short one is.
    assert reader.usage() == TokenUsage(prompt=9)
    assert not reader.billed(0)[1]


def test_a_plain_answer_too_large_to_keep_is_not_read(monkeypatch) -> None:
    monkeypatch.setattr(model_usage, "MAX_READ_BYTES", 64)
    body = json.dumps(
        {"choices": [{"message": {"content": "y" * 200}}], "usage": {"prompt_tokens": 3}}
    ).encode()

    reader = _read(CHAT, body, content_type=_JSON, step=16)

    assert reader.usage() is None
    assert reader.billed(0)[1]


def test_usage_text_inside_an_answer_is_not_mistaken_for_the_record() -> None:
    # The model wrote JSON that looks like a usage record; it arrives escaped, as text.
    said = json.dumps({"usage": {"prompt_tokens": 999999}})
    stream = _sse(
        {"choices": [{"delta": {"content": said}}]},
        {"choices": [], "usage": {"prompt_tokens": 20, "completion_tokens": 4, "total_tokens": 24}},
        "[DONE]",
    )

    reader = _read(CHAT, stream, content_type=_EVENTS)

    assert reader.usage() == TokenUsage(prompt=20, output=4)


def test_reading_never_fails_the_answer_it_reads(monkeypatch) -> None:
    deep = b"[" * 100_000 + b"]" * 100_000
    reader = _read(CHAT, deep, content_type=_JSON)
    assert reader.usage() is None and reader.billed(0)[1]
    nested = b"data: " + b'{"usage":' * 50_000 + b"1" + b"}" * 50_000 + b"\n\n"
    reader = _read(CHAT, nested, content_type=_EVENTS)
    assert reader.usage() is None

    # Whatever goes wrong inside it, the reader gives up rather than raise.
    reader = UsageReader(CHAT, content_type=_EVENTS)

    def broken(_self: UsageReader) -> None:
        raise RuntimeError("a bug in the reader")

    monkeypatch.setattr(UsageReader, "_line", broken)
    reader.feed(_CHAT_STREAM)
    reader.feed(_CHAT_STREAM)
    assert reader.usage() is None and reader.billed(0)[1]


# -- estimates ----------------------------------------------------------------


def test_a_requests_text_is_taken_as_one_token_per_four_bytes() -> None:
    assert estimated_prompt_tokens(None) == 0
    assert estimated_prompt_tokens({}) == 0
    assert estimated_prompt_tokens("abcd") == 1
    assert estimated_prompt_tokens("abcde") == 2
    # Keys are text the model reads too, as a tool's schema is; numbers are not counted.
    assert estimated_prompt_tokens({"abcd": "efgh", "n": 123456789}) == 3
    body = {
        "model": "m",
        "messages": [{"role": "user", "content": [{"type": "text", "text": "x" * 4000}]}],
    }
    assert 1000 < estimated_prompt_tokens(body) < 1020
    # Bytes, not characters: text outside ASCII takes more of them.
    assert estimated_prompt_tokens("\u6a21\u578b" * 2) == 3
    # Long text is still text: it has whitespace in it, as source code and prose do.
    assert estimated_prompt_tokens("word " * 2000) == 2500
    # A schema's type that is not a media type is text.
    schema = {"type": "object", "properties": {"kind": {"type": ["string", "null"]}}}
    assert estimated_prompt_tokens(schema) > 0


def test_media_counts_as_the_gateways_flat_amount_whatever_its_size() -> None:
    megabytes = "A" * 3_000_000
    # The blocks the three APIs embed an image in, a clip of audio and a video.
    for block, flat in (
        ({"type": "image_url", "image_url": {"url": "data:image/png;base64," + megabytes}}, 85),
        ({"type": "input_image", "image_url": "data:image/png;base64,AAAA"}, 85),
        (
            {
                "type": "image",
                "source": {"type": "base64", "media_type": "image/png", "data": megabytes},
            },
            85,
        ),
        ({"type": "input_audio", "input_audio": {"data": megabytes, "format": "wav"}}, 200),
        ({"type": "video_url", "video_url": {"url": "https://example.com/v.mp4"}}, 1000),
    ):
        assert estimated_prompt_tokens(block) == flat
    assert (IMAGE_TOKEN_ESTIMATE, AUDIO_TOKEN_ESTIMATE, VIDEO_TOKEN_ESTIMATE) == (85, 200, 1000)
    # A file in base64 outside a media block, as a document's source is, is taken as an image.
    assert estimated_prompt_tokens(megabytes) == IMAGE_TOKEN_ESTIMATE
    assert estimated_prompt_tokens("data:application/pdf;base64,JVBERi0x") == IMAGE_TOKEN_ESTIMATE
    two = {"content": [megabytes, megabytes, {"type": "text", "text": "abcd"}]}
    # 23 bytes of keys and text beside the two files.
    assert estimated_prompt_tokens(two) == 2 * IMAGE_TOKEN_ESTIMATE + 6


# -- what an answer is billed for --------------------------------------------


def test_a_cut_off_chat_stream_is_billed_its_estimated_input_and_what_it_produced() -> None:
    stream = _sse(
        {"choices": [{"delta": {"role": "assistant", "content": "x" * 400}}]},
        {"choices": [{"delta": {"reasoning_content": "y" * 200}}]},
        {
            "choices": [
                {
                    "delta": {
                        "tool_calls": [
                            {"index": 0, "function": {"name": "read", "arguments": "z" * 96}}
                        ]
                    }
                }
            ]
        },
    )

    reader = _read(CHAT, stream, content_type=_EVENTS, step=31)

    # 400 + 200 + 4 + 96 bytes of output, at four bytes a token.
    assert reader.produced_tokens == 175
    assert reader.usage() is None
    assert reader.billed(1234) == (TokenUsage(prompt=1234, output=175), True)


def test_a_cut_off_responses_stream_is_billed_what_its_deltas_produced() -> None:
    stream = _sse(
        {"type": "response.output_text.delta", "delta": "a" * 40},
        {"type": "response.reasoning_summary_text.delta", "delta": "b" * 40},
        {"type": "response.function_call_arguments.delta", "delta": "c" * 40},
        # Audio arrives in base64, which is no measure of its tokens.
        {"type": "response.audio.delta", "delta": "d" * 4000},
    )

    reader = _read(RESPONSES, stream, content_type=_EVENTS)

    assert reader.produced_tokens == 30
    assert reader.billed(10) == (TokenUsage(prompt=10, output=30), True)


def test_a_cut_off_messages_stream_keeps_its_named_input_and_counts_what_it_produced() -> None:
    stream = _sse(
        _MESSAGE_START,
        {"type": "content_block_start", "content_block": {"type": "tool_use", "name": "Edit"}},
        {
            "type": "content_block_delta",
            "delta": {"type": "input_json_delta", "partial_json": "p" * 36},
        },
        {"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": "t" * 40}},
        {
            "type": "content_block_delta",
            "delta": {"type": "signature_delta", "signature": "s" * 400},
        },
    )

    reader = _read(MESSAGES, stream, content_type=_EVENTS)

    # Cut short, it has named its input but is not complete.
    assert reader.usage() == TokenUsage(prompt=9530, cache_read=9000, cache_write=500, output=1)
    assert reader.billed(0)[1]
    # Its input as named; its output the more of the named 1 and the 4 + 36 + 40 bytes produced.
    assert reader.billed(999) == (
        TokenUsage(prompt=9530, cache_read=9000, cache_write=500, output=20),
        True,
    )


def test_a_plain_answer_cut_off_is_billed_its_estimated_input_alone() -> None:
    reader = _read(CHAT, b'{"choices": [{"message": {"content": "Hel', content_type=_JSON)

    assert reader.billed(50) == (TokenUsage(prompt=50, output=0), True)
