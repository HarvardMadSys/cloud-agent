"""The completeness guard: only a Chat answer that finished becomes a client success."""

from __future__ import annotations

import json
from typing import Any

import pytest

from cloud_agent_shared.protocol_compat.gate import prepare
from cloud_agent_shared.protocol_compat.stream import (
    ClientStream,
    client_error,
    client_response,
)

CLIENTS = ("responses", "anthropic_messages")
#: A payload position where the upstream connection breaks: the caller calls `fail()`.
BREAK = object()


def _chunk(delta: dict[str, Any] | None = None, finish: str | None = None, **choice: Any):
    return {"choices": [{"index": 0, "delta": delta or {}, "finish_reason": finish, **choice}]}


def _parse_frames(frames: list[str]) -> list[dict[str, Any]]:
    """The JSON payloads of SSE frames, in order: what a client parser reads."""
    payloads: list[dict[str, Any]] = []
    for frame in frames:
        for line in frame.splitlines():
            if line.startswith("data:"):
                data = line[5:].strip()
                if data and data != "[DONE]":
                    payloads.append(json.loads(data))
    return payloads


def _run(client: str, payloads: list[Any], *, names=None) -> list[dict]:
    stream = ClientStream(client, model="m", request_body={"model": "m"}, names=names)
    frames: list[str] = []
    for payload in payloads:
        if payload is BREAK:
            stream.fail()
        else:
            frames += stream.feed(payload)
    frames += stream.finish()
    return _parse_frames(frames)


def _outcome(client: str, events: list[dict]) -> str:
    kinds = [event.get("type") for event in events]
    if client == "responses":
        if "response.completed" in kinds:
            return "success"
        assert "response.failed" in kinds and "error" in kinds, kinds
        return "failure"
    if "message_stop" in kinds:
        assert "error" not in kinds
        return "success"
    assert kinds[-1] == "error", kinds
    return "failure"


@pytest.mark.parametrize("client", CLIENTS)
def test_a_finished_answer_succeeds_with_its_usage(client):
    events = _run(
        client,
        [
            _chunk({"role": "assistant", "content": "hel"}),
            _chunk({"content": "lo"}),
            _chunk({}, "stop"),
            {"choices": [], "usage": {"prompt_tokens": 3, "completion_tokens": 2}},
        ],
    )
    assert _outcome(client, events) == "success"
    text = "".join(
        e.get("delta", {}).get("text", "") if client == "anthropic_messages" else e.get("delta", "")
        for e in events
        if e.get("type") in ("content_block_delta", "response.output_text.delta")
    )
    assert text == "hello"


@pytest.mark.parametrize("client", CLIENTS)
@pytest.mark.parametrize(
    "payloads",
    [
        pytest.param([_chunk({"content": "hello"}, "made_up")], id="unknown-finish-reason"),
        pytest.param(
            [{"choices": [{"index": 1, "delta": {"content": "x"}, "finish_reason": "stop"}]}],
            id="only-choice-one",
        ),
        pytest.param([{"choices": ["bad"]}], id="non-object-choice"),
        pytest.param([{"choices": {"index": 0}}], id="choices-not-a-list"),
        pytest.param(
            [{"choices": [{"index": 0, "delta": [], "finish_reason": None}]}],
            id="non-object-delta",
        ),
        pytest.param([_chunk({"content": "partial"})], id="no-finish-reason"),
        pytest.param(
            [_chunk({"content": "partial"}), {"error": {"message": "leak sk-secret"}}],
            id="error-after-output",
        ),
        pytest.param(
            [_chunk({"content": "x"}, "stop"), {"error": {"message": "late"}}],
            id="error-after-finish",
        ),
        pytest.param([_chunk({"content": "x"}, "stop"), BREAK], id="break-after-finish"),
        pytest.param([], id="empty-stream"),
        pytest.param(
            [_chunk({"tool_calls": [1]}), _chunk({}, "tool_calls")], id="tool-call-not-an-object"
        ),
    ],
)
def test_anything_short_of_a_finished_answer_fails(client, payloads):
    events = _run(client, payloads)
    assert _outcome(client, events) == "failure"
    # The upstream's own words never reach the client.
    assert "sk-secret" not in json.dumps(events)


def test_a_length_finish_is_incomplete_not_completed():
    events = _run("responses", [_chunk({"content": "cut"}, "length")])
    kinds = [event["type"] for event in events]
    assert "response.incomplete" in kinds and "response.completed" not in kinds


def test_a_tool_call_streams_as_a_function_call_and_messages_tool_use():
    payloads = [
        _chunk(
            {
                "tool_calls": [
                    {
                        "index": 0,
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "f", "arguments": '{"a":'},
                    }
                ]
            }
        ),
        _chunk({"tool_calls": [{"index": 0, "function": {"arguments": "1}"}}]}),
        _chunk({}, "tool_calls"),
    ]
    responses = _run("responses", payloads)
    done = [e["item"] for e in responses if e["type"] == "response.output_item.done"]
    assert done == [
        {
            "type": "function_call",
            "id": done[0]["id"],
            "call_id": "call_1",
            "name": "f",
            "arguments": '{"a":1}',
            "status": "completed",
        }
    ]
    messages = _run("anthropic_messages", payloads)
    starts = [e for e in messages if e["type"] == "content_block_start"]
    assert starts[0]["content_block"]["type"] == "tool_use"
    assert starts[0]["content_block"]["id"] == "call_1"
    stop = next(e for e in messages if e["type"] == "message_delta")
    assert stop["delta"]["stop_reason"] == "tool_use"


def test_namespaced_calls_come_back_under_their_namespace():
    request = {
        "model": "m",
        "input": "go",
        "tools": [
            {
                "type": "namespace",
                "name": "mcp__session",
                "tools": [{"type": "function", "name": "lookup", "parameters": {}}],
            }
        ],
    }
    prepared = prepare("responses", request, "m")
    flat = prepared.chat["tools"][0]["function"]["name"]
    assert flat == "mcp__session__lookup"
    events = _run(
        "responses",
        [
            _chunk(
                {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "c1",
                            "type": "function",
                            "function": {"name": flat, "arguments": "{}"},
                        }
                    ]
                }
            ),
            _chunk({}, "tool_calls"),
        ],
        names=prepared.names,
    )
    items = [e["item"] for e in events if e["type"] in ("response.output_item.done",)]
    final = next(e["response"] for e in events if e["type"] == "response.completed")
    for item in [*items, *final["output"]]:
        assert (item["name"], item["namespace"]) == ("lookup", "mcp__session")


@pytest.mark.parametrize("client", CLIENTS)
def test_a_non_streamed_answer_must_be_finished_and_choice_zero(client):
    finished = {
        "choices": [
            {"index": 0, "message": {"role": "assistant", "content": "hi"}, "finish_reason": "stop"}
        ]
    }
    assert client_response(client, finished, model="m", request_body={}) is not None
    for broken in (
        {"choices": [{"index": 0, "message": {"content": "hi"}, "finish_reason": {"x": 1}}]},
        {"choices": [{"index": 0, "message": {"tool_calls": "bad"}, "finish_reason": "stop"}]},
        {"choices": [{"index": 0, "message": {"content": "hi"}, "finish_reason": None}]},
        {"choices": [{"index": 1, "message": {"content": "hi"}, "finish_reason": "stop"}]},
        {"choices": [{"index": 0, "message": {"content": "hi"}, "finish_reason": "made_up"}]},
        {"choices": []},
        {"choices": "bad"},
    ):
        assert client_response(client, broken, model="m", request_body={}) is None


def test_errors_take_each_client_shape_with_only_the_given_message():
    assert client_error("anthropic_messages", 429, "slow down") == {
        "type": "error",
        "error": {"type": "rate_limit_error", "message": "slow down"},
    }
    body = client_error("responses", 502, "unreachable")
    assert body["error"]["type"] == "server_error" and body["error"]["message"] == "unreachable"


def test_a_long_answer_streamed_a_token_at_a_time_arrives_exactly():
    """Text and arguments built from thousands of tiny deltas come out whole and unchanged."""
    pieces = [("ab", "\r\n", "é", "🙂", '"q"', "\\", "\u2028", "x\ry")[i % 8] for i in range(2_000)]
    text, arguments = "".join(pieces), "".join(reversed(pieces))
    payloads = [_chunk({"content": piece, "reasoning_content": piece}) for piece in pieces]
    payloads.append(
        _chunk({"tool_calls": [{"index": 0, "id": "call_1", "function": {"name": "f"}}]})
    )
    payloads += [
        _chunk({"tool_calls": [{"index": 0, "function": {"arguments": piece}}]})
        for piece in reversed(pieces)
    ]
    payloads.append(_chunk(finish="tool_calls"))
    events = _run("responses", payloads)

    by_type: dict[str, list[dict]] = {}
    for event in events:
        by_type.setdefault(event["type"], []).append(event)
    assert "".join(e["delta"] for e in by_type["response.output_text.delta"]) == text
    assert [e["text"] for e in by_type["response.output_text.done"]] == [text]
    assert [e["arguments"] for e in by_type["response.function_call_arguments.done"]] == [arguments]
    # The reasoning that came between the pieces did not cut the text up.
    message, call = by_type["response.completed"][0]["response"]["output"]
    assert message["content"][0]["text"] == text
    assert call["arguments"] == arguments


def _responses_items(payloads: list[Any]) -> list[tuple[str, str]]:
    """What a client is given, in order, checking that no delta goes to the wrong item.

    Codex gives a text or reasoning delta to the item it was told of last.
    """
    current, items, texts = None, [], {}
    for event in _run("responses", payloads):
        item = event.get("item") or {}
        if event["type"] == "response.output_item.added":
            current = item["id"]
            items.append((item["type"], current))
        elif event["type"].endswith("_text.delta"):
            assert event["item_id"] == current
            texts[current] = texts.get(current, "") + event["delta"]
    return [(kind, texts.get(item_id, "")) for kind, item_id in items]


@pytest.mark.parametrize("field", ["reasoning_content", "reasoning", "thinking"])
def test_codex_is_told_of_thinking_as_it_comes_and_in_its_place(field):
    """A silent stream is one Codex gives up on, however busy the provider is."""
    stream = ClientStream("responses", model="m", request_body={"model": "m"})
    stream.feed(_chunk({"role": "assistant"}))
    assert all("summary_text.delta" in stream.feed(_chunk({field: "a"}))[-1] for _ in range(3))
    assert _responses_items(
        [
            _chunk({field: "plan "}),
            _chunk({field: "it"}),
            _chunk({"content": "Doing it."}),
            _chunk({field: "check"}),
            _chunk({"tool_calls": [{"index": 0, "id": "c", "function": {"name": "f"}}]}),
            _chunk(finish="tool_calls"),
        ]
    ) == [
        ("reasoning", "plan it"),
        ("message", "Doing it."),
        ("reasoning", "check"),
        ("function_call", ""),
    ]


def test_an_answer_between_pieces_of_thinking_is_one_message():
    chunks = [_chunk({key: f"{key[0]}{n}"}) for n in range(3) for key in ("content", "reasoning")]
    assert _responses_items([*chunks, _chunk(finish="stop")]) == [
        ("message", "c0c1c2"),
        ("reasoning", "r0r1r2"),
    ]


def test_white_space_before_the_answer_is_no_message_of_its_own():
    call = {"tool_calls": [{"index": 0, "id": "c", "function": {"name": "f"}}]}
    begun = [_chunk({"content": "\n"}), _chunk({"reasoning": "a"}), _chunk({"content": "\n"})]
    thinking = ("reasoning", "ab")
    begun.append(_chunk({"reasoning": "b"}))
    assert _responses_items([*begun, _chunk({"content": " hi"}), _chunk(finish="stop")]) == [
        thinking,
        ("message", "\n\n hi"),
    ]
    assert _responses_items([*begun, _chunk(call), _chunk(finish="tool_calls")]) == [
        thinking,
        ("function_call", ""),
    ]


def test_a_provider_without_reasoning_sends_no_reasoning_item():
    empty = {"content": "hi", "reasoning_content": "", "reasoning": None}
    assert _responses_items([_chunk(empty), _chunk(finish="stop")]) == [("message", "hi")]


@pytest.mark.parametrize("end", [_chunk({"content": "hi"}, "stop"), BREAK], ids=["whole", "cut"])
def test_codex_is_never_given_a_finished_reasoning_item(end):
    """It would keep one in the chat, for a provider that did not make it to refuse."""
    events = _run("responses", [_chunk({"reasoning_content": "think"}), end])
    assert "response.reasoning_summary_text.delta" in [event["type"] for event in events]
    finished = [e["item"]["type"] for e in events if e["type"] == "response.output_item.done"]
    assert finished == (["message"] if end is not BREAK else [])
    output = events[-1].get("response", {}).get("output", [])
    assert "reasoning" not in [item["type"] for item in output]


def _piece(index=None, call_id=None, name=None, arguments=""):
    """One streamed piece of a tool call; what is ``None`` is left out."""
    function = {"arguments": arguments, **({"name": name} if name else {})}
    call = {"index": index, "id": call_id}
    return {
        **{key: value for key, value in call.items() if value is not None},
        "function": function,
    }


def _streamed_calls(client: str, pieces: list[dict]) -> list[tuple[str, str, str]]:
    """Each call the client is given: its id, name and whole arguments."""
    chunks = [_chunk({"tool_calls": [piece]}) for piece in pieces]
    events = _run(client, [*chunks, _chunk({}, "tool_calls")])
    assert _outcome(client, events) == "success"
    if client == "responses":
        output = next(e["response"]["output"] for e in events if e["type"] == "response.completed")
        return [(item["call_id"], item["name"], item["arguments"]) for item in output]
    calls: dict[int, list[str]] = {}
    for event in events:
        if event["type"] == "content_block_start":
            block = event["content_block"]
            calls[event["index"]] = [block["id"], block["name"], ""]
        elif event["type"] == "content_block_delta":
            calls[event["index"]][2] += event["delta"]["partial_json"]
    return [(call_id, name, arguments) for call_id, name, arguments in calls.values()]


@pytest.mark.parametrize("client", CLIENTS)
@pytest.mark.parametrize("index", [None, 0], ids=["missing", "repeated"])
def test_parallel_calls_without_their_own_index_stay_apart(client, index):
    pieces = [
        _piece(index, "a", "read", '{"p":'),
        _piece(index, arguments="1}"),
        _piece(index, "b", "list", '{"q":'),
        _piece(index, arguments="2}"),
    ]
    assert _streamed_calls(client, pieces) == [
        ("a", "read", '{"p":1}'),
        ("b", "list", '{"q":2}'),
    ]


@pytest.mark.parametrize("client", CLIENTS)
def test_calls_that_share_an_index_and_come_in_turns_stay_apart(client):
    pieces = [
        _piece(0, "a", "tool", '{"p":'),
        _piece(0, "b", "tool", '{"q":'),
        _piece(0, "a", arguments="1}"),
        _piece(0, "b", arguments="2}"),
    ]
    assert _streamed_calls(client, pieces) == [
        ("a", "tool", '{"p":1}'),
        ("b", "tool", '{"q":2}'),
    ]


@pytest.mark.parametrize("client", CLIENTS)
@pytest.mark.parametrize(
    "later",
    [
        pytest.param([_piece(0, "a", "", "{}")], id="same-id"),
        pytest.param([_piece(0, "", "", "{}")], id="empty-id"),
        pytest.param([_piece(None, None, None, "{}")], id="index-only-at-first"),
    ],
)
def test_a_call_in_pieces_stays_one_call(client, later):
    assert _streamed_calls(client, [_piece(0, "a", "read"), *later]) == [("a", "read", "{}")]


@pytest.mark.parametrize("client", CLIENTS)
def test_a_call_whose_index_comes_late_stays_one_call(client):
    pieces = [_piece(None, "a", "read"), _piece(0, arguments="{}")]
    assert _streamed_calls(client, pieces) == [("a", "read", "{}")]


@pytest.mark.parametrize(("finish", "reason"), [("stop", "tool_use"), ("length", "max_tokens")])
def test_a_streamed_call_finished_with_stop_is_still_run(finish, reason):
    called = _chunk({"tool_calls": [_piece(0, "a", "read", "{}")]})
    events = _run("anthropic_messages", [called, _chunk({}, finish)])
    (ended,) = [event for event in events if event["type"] == "message_delta"]
    assert ended["delta"]["stop_reason"] == reason


def _call(index: int, arguments: str, name: str | None = None) -> dict[str, Any]:
    call: dict[str, Any] = {"index": index, "function": {"arguments": arguments}}
    if name:
        call |= {"id": f"call_{name}", "type": "function"}
        call["function"]["name"] = name
    return call


def _blocks(events: list[dict]) -> list[tuple[str, str]]:
    """Each content block in order, as a client puts it together: its name or type, and its text."""
    blocks: dict[int, list[str]] = {}
    closed: set[int] = set()
    for event in events:
        if event["type"] == "content_block_start":
            block = event["content_block"]
            blocks[event["index"]] = [block.get("name", block["type"]), ""]
        elif event["type"] == "content_block_delta":
            assert event["index"] not in closed
            delta = event["delta"]
            blocks[event["index"]][1] += next(v for k, v in delta.items() if k != "type")
        elif event["type"] == "content_block_stop":
            closed.add(event["index"])
    assert closed == set(blocks)
    return [(kind, text) for _, (kind, text) in sorted(blocks.items())]


@pytest.mark.parametrize("field", ["content", "reasoning_content"])
@pytest.mark.parametrize("same_chunk", [False, True])
def test_text_inside_a_tool_call_does_not_split_it(field, same_chunk):
    """A provider may send the line break after a call before the call's last brace."""
    last = {"tool_calls": [_call(0, "}")]}
    between = (
        [_chunk({field: "\n", **last})] if same_chunk else [_chunk({field: "\n"}), _chunk(last)]
    )
    events = _run(
        "anthropic_messages",
        [
            _chunk({"tool_calls": [_call(0, '{"path": "a"', name="Write")]}),
            *between,
            _chunk({"tool_calls": [_call(1, '{"command": "ls"}', name="Bash")]}),
            _chunk(finish="tool_calls"),
        ],
    )

    kind = "text" if field == "content" else "thinking"
    assert _blocks(events) == [
        ("Write", '{"path": "a"}'),
        (kind, "\n"),
        ("Bash", '{"command": "ls"}'),
    ]


def test_white_space_after_a_finished_tool_call_starts_no_nameless_call():
    events = _run(
        "anthropic_messages",
        [
            _chunk({"tool_calls": [_call(0, '{"path": "a"}', name="Write")]}),
            _chunk({"tool_calls": [_call(0, "\n")]}),
            _chunk({"content": "Then:"}),
            _chunk({"tool_calls": [_call(0, "\n")]}),
            _chunk({"tool_calls": [_call(1, "{}", name="List")]}),
            _chunk(finish="tool_calls"),
        ],
    )

    assert _blocks(events) == [
        ("Write", '{"path": "a"}\n'),
        ("text", "Then:"),
        ("List", "{}"),
    ]


def test_text_after_a_tool_call_without_arguments_still_arrives():
    events = _run(
        "anthropic_messages",
        [
            _chunk({"tool_calls": [_call(0, "", name="List")]}),
            _chunk({"content": "One "}),
            _chunk({"content": "moment."}),
            _chunk(finish="tool_calls"),
        ],
    )

    assert _blocks(events) == [("List", ""), ("text", "One moment.")]
