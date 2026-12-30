"""A tool call that Google signed goes back signed, from every CLI, and from no other provider.

Gemini 3 and later refuse a tool's result when a call since the last user text comes back
without its ``extra_content`` (ai.google.dev/gemini-api/docs/thought-signatures).
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from tests.support.provider_shapes import provider_shapes
from tests.unit.test_output_limit import _script, needs_node
from tests.unit.test_protocol_translator import _sse, upstream  # noqa: F401
from tests.unit.test_reasoning_sent_back import (
    _ARGUMENTS,
    _FIRST,
    _SECOND,
    _THIRD,
    _part,
    _tool_call,
    cli,  # noqa: F401
)

from cloud_agent_shared.protocol_compat import kept_answers

_SIGNED = {"google": {"thought_signature": "c2lnbmF0dXJl"}}
_PLACEHOLDER = {"google": {"thought_signature": "skip_thought_signature_validator"}}
_REFUSAL = [
    {
        "error": {
            "code": 400,
            "message": "Function call is missing a thought_signature in functionCall parts. This "
            "is required for tools to work correctly.",
            "status": "INVALID_ARGUMENT",
        }
    }
]


def _signed_call() -> list[dict[str, Any]]:
    """An answer with two calls, of which Google signs the first."""
    first = _tool_call("Bash", _ARGUMENTS)["tool_calls"][0]
    second = {**first, "index": 1, "id": "c2"}
    calls = [{**first, "extra_content": _SIGNED}, second]
    return [_part({"tool_calls": calls}), _part({}, "tool_calls")]


def _extras(body: dict[str, Any]) -> list[Any]:
    """The signature of each call since the last user text."""
    messages = body["messages"]
    last = max(at for at, message in enumerate(messages) if message["role"] == "user")
    calls = [call for message in messages[last:] for call in message.get("tool_calls") or []]
    return [call.get("extra_content") for call in calls]


def _google(upstream) -> None:  # noqa: F811
    def respond(handler, body):
        extras = _extras(body)
        if extras and not extras[0]:
            data = json.dumps(_REFUSAL).encode()
            handler.send_response(400)
            handler.send_header("content-length", str(len(data)))
            handler.end_headers()
            handler.wfile.write(data)
        elif extras:
            upstream.stream(handler, _sse(_part({"content": "done"}, "stop")))
        else:
            upstream.stream(handler, _sse(*_signed_call()))

    upstream.respond = respond


def test_a_signed_call_goes_back_signed(upstream, cli) -> None:  # noqa: F811
    _google(upstream)
    assert cli.ask(*_FIRST)[0] == 200
    status, text = cli.ask(*_SECOND)
    assert status == 200 and "done" in text
    assert [_extras(request["body"]) for request in upstream.requests] == [[], [_SIGNED]]


def test_a_signature_that_is_lost_is_replaced_once_refused(upstream, cli) -> None:  # noqa: F811
    _google(upstream)
    assert cli.ask(*_FIRST)[0] == 200
    cli.restart()
    for _ in range(2):
        assert cli.ask(*_SECOND)[0] == 200
    extras = [_extras(request["body"]) for request in upstream.requests]
    assert extras == [[], [None], [_PLACEHOLDER], [_PLACEHOLDER]]


def test_a_provider_that_signs_nothing_never_sees_the_field(upstream, cli) -> None:  # noqa: F811
    seen = {}
    for shape, payloads in provider_shapes("Bash").items():
        cli.restart()
        answer = _sse(*payloads)
        upstream.respond = lambda handler, _body, answer=answer: upstream.stream(handler, answer)
        statuses = [cli.ask(*turns)[0] for turns in (_FIRST, _SECOND, _THIRD)]
        named = ["extra_content" in json.dumps(request["body"]) for request in upstream.requests]
        seen[shape] = (statuses, named)
        upstream.requests.clear()
    assert seen == dict.fromkeys(seen, ([200] * 3, [False] * 3))


def test_an_answer_with_malformed_calls_is_not_remembered() -> None:
    remembered = []
    for calls in ("text", {"id": "c1"}, ["text"], [{"id": "c1", "function": "text"}]):
        kept = kept_answers.KeptAnswers()
        answer = {"role": "assistant", "content": "a", "reasoning_content": "r"}
        kept.keep({**answer, "tool_calls": calls})
        if kept.signed({"messages": [{"role": "assistant", "content": "a"}]}) is not None:
            remembered.append(calls)
    assert remembered == []


@pytest.mark.parametrize("calls", ["text", {"id": "c1"}, ["text"]])
def test_malformed_calls_do_not_drop_the_connection(upstream, cli, calls) -> None:  # noqa: F811
    def respond(handler, _body):
        message = {"role": "assistant", "content": "hello", "tool_calls": calls}
        choice = {"index": 0, "message": message, "finish_reason": "stop"}
        data = json.dumps({"id": "c", "choices": [choice]}).encode()
        handler.send_response(200)
        handler.send_header("content-type", "application/json")
        handler.send_header("content-length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)

    upstream.respond = respond
    status, text = cli.ask(*_FIRST, stream=False)
    assert status == 502 and "could not be read" in text


# -- OpenCode, Kilo and pi: the script their wrappers load ---------------------------------


def _bodies(model: str) -> tuple[dict[str, Any], dict[str, Any]]:
    calls = _tool_call("Bash", _ARGUMENTS)["tool_calls"]
    user = {"role": "user", "content": "go"}
    result = {"role": "tool", "tool_call_id": "c1", "content": "one"}
    answer = {"role": "assistant", "content": None, "tool_calls": calls}
    return (
        {"model": model, "messages": [user]},
        {"model": model, "messages": [user, answer, result]},
    )


def _unsigned(body: dict[str, Any]) -> Any:
    return _REFUSAL if None in _extras(body)[:1] else None


@needs_node
def test_the_script_gives_the_signature_back() -> None:
    stream = _sse(*_signed_call())
    answers, received = _script(_unsigned, *_bodies("gemini-3-pro"), answer=stream)
    # The CLI reads the answer as it came.
    assert answers == [[200, stream.decode()]] * 2
    assert [_extras(body) for body in received] == [[], [_SIGNED]]


def _step(number: int) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    """A call as streamed in two pieces, as the CLI sends it back, and its signature."""
    extra = {"google": {"thought_signature": f"signature-{number}"}}
    pieces = [f'{{"b": {number}, ', '"a": {"d": 1, "c": 2}}']
    call = {"id": "call_0", "type": "function", "function": {"name": "Bash"}}
    streamed = [
        {"index": 0, **call, "function": {"name": "Bash", "arguments": pieces[0]}},
        {"index": 0, "function": {"arguments": pieces[1]}, "extra_content": extra},
    ]
    arguments = json.dumps({"a": {"c": 2, "d": 1}, "b": number})
    return streamed, {**call, "function": {"name": "Bash", "arguments": arguments}}, extra


@needs_node
def test_the_script_tells_two_calls_with_one_id_apart() -> None:
    steps = [_step(1), _step(2)]
    answers = [
        _sse(*[_part({"tool_calls": [piece]}) for piece in streamed], _part({}, "tool_calls"))
        for streamed, _call, _extra in steps
    ]
    result = {"role": "tool", "tool_call_id": "call_0", "content": "one"}
    messages: list[dict[str, Any]] = [{"role": "user", "content": "go"}]
    bodies = [{"model": "gemini-3-pro", "messages": list(messages)}]
    for _streamed, call, _extra in steps:
        messages += [{"role": "assistant", "content": None, "tool_calls": [call]}, result]
        bodies.append({"model": "gemini-3-pro", "messages": list(messages)})
    _answers, received = _script(_unsigned, *bodies, answer=[*answers, b"ok"])
    extras = [extra for _streamed, _call, extra in steps]
    assert [_extras(body) for body in received] == [[], extras[:1], extras]


@needs_node
def test_the_script_forgets_the_oldest_signature_first() -> None:
    calls = [
        {
            "index": number,
            "id": f"c{number}",
            "function": {"name": "Bash", "arguments": "{}"},
            "extra_content": _SIGNED,
        }
        for number in range(10_001)
    ]
    first, _second = _bodies("gemini-3-pro")

    def back(call: str) -> dict[str, Any]:
        sent = {"id": call, "type": "function", "function": {"name": "Bash", "arguments": "{}"}}
        return {
            "model": "gemini-3-pro",
            "messages": [*first["messages"], {"role": "assistant", "tool_calls": [sent]}],
        }

    stream = _sse(_part({"tool_calls": calls}, "tool_calls"))
    bodies = [first, back("c0"), back("c1"), back("c10000")]
    _answers, received = _script(lambda _body: None, *bodies, answer=[stream, b"ok"])
    assert [_extras(body) for body in received[1:]] == [[None], [_SIGNED], [_SIGNED]]


@needs_node
def test_the_script_replaces_a_signature_that_is_lost_once_refused() -> None:
    _first, second = _bodies("gemini-3-pro")
    answers, received = _script(_unsigned, second, second)
    assert answers == [[200, "ok"]] * 2
    assert [_extras(body) for body in received] == [[None], [_PLACEHOLDER], [_PLACEHOLDER]]


@needs_node
def test_the_script_changes_nothing_for_a_provider_that_signs_nothing() -> None:
    bodies, streams = [], []
    for model in ("m", "gemini-2.5-pro"):
        for payloads in provider_shapes("Bash").values():
            bodies += _bodies(model)
            streams += [_sse(*payloads)] * 2
    answers, received = _script(lambda _body: None, *bodies, answer=streams)
    assert received == bodies
    assert answers == [[200, stream.decode()] for stream in streams]
