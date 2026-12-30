"""A provider that refuses to go on without the model's earlier reasoning gets it back.

DeepSeek refuses a request with tools whose assistant messages lack the ``reasoning_content``
they came with (api-docs.deepseek.com/guides/thinking_mode), and Kimi one with such a call. No
other provider sees the field.
"""

from __future__ import annotations

import json
import re
from typing import Any

import httpx
import pytest
from tests.support.provider_shapes import provider_shapes
from tests.unit.test_protocol_translator import (
    _TOKEN,
    _binding,
    _body,
    _call,
    _path,
    _serve,
    _sse,
    upstream,  # noqa: F401
)

from cloud_agent.application.models.model_connection_check import check_connection
from cloud_agent_shared.protocol_compat import kept_answers, refusals

_DEEPSEEK = "The `reasoning_content` in the thinking mode must be passed back to the API."
_KIMI = (
    "thinking is enabled but reasoning_content is missing in assistant tool call message at index 2"
)
_ARGUMENTS = '{"command":"echo  one"}'


def _part(delta: dict[str, Any], finish: str | None = None) -> dict[str, Any]:
    return {"id": "c", "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}


def _tool_call(name: str, arguments: str) -> dict[str, Any]:
    function = {"name": name, "arguments": arguments}
    return {"tool_calls": [{"index": 0, "id": "c1", "type": "function", "function": function}]}


def _answers(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [message for message in messages if message["role"] == "assistant"]


def _refuse(handler, message: str) -> None:
    data = json.dumps({"error": {"message": message}}).encode()
    handler.send_response(400)
    handler.send_header("content-length", str(len(data)))
    handler.end_headers()
    handler.wfile.write(data)


@pytest.fixture(params=["anthropic_messages", "responses"])
def cli(request):
    """Asks as Claude Code or Codex does: ``ask(turns)``, a new translator after ``restart``."""
    binding = _binding(request.param)
    servers = []

    class Cli:
        client = request.param

        def restart(self) -> None:
            server, self.port = _serve(binding)
            servers.append(server)

        def ask(self, *turns: tuple[str, str], stream: bool = True) -> tuple[int, str]:
            """``turns`` are ``user`` and ``said`` texts, ``call`` arguments and ``result`` texts."""
            make = self._claude if self.client == "anthropic_messages" else self._codex
            entries = [make(kind, text) for kind, text in turns]
            field = "messages" if self.client == "anthropic_messages" else "input"
            body = _body(binding, **{field: entries, "stream": stream})
            return _call(self.port, _path(binding), token=_TOKEN, body=body)

        @staticmethod
        def _claude(kind: str, text: str) -> dict[str, Any]:
            if kind == "user":
                return {"role": "user", "content": text}
            if kind == "result":
                block = {"type": "tool_result", "tool_use_id": "c1", "content": text}
                return {"role": "user", "content": [block]}
            if kind == "said":
                return {"role": "assistant", "content": [{"type": "text", "text": text}]}
            use = {"type": "tool_use", "id": "c1", "name": "Bash", "input": json.loads(text)}
            return {"role": "assistant", "content": [use]}

        @staticmethod
        def _codex(kind: str, text: str) -> dict[str, Any]:
            if kind == "call":
                return {"type": "function_call", "call_id": "c1", "name": "Bash", "arguments": text}
            if kind == "result":
                return {"type": "function_call_output", "call_id": "c1", "output": text}
            return {"role": "user" if kind == "user" else "assistant", "content": text}

    made = Cli()
    made.restart()
    yield made
    for server in servers:
        server.shutdown()
        server.server_close()


def _wants_reasoning(upstream, message: str = _DEEPSEEK):  # noqa: F811
    def respond(handler, body):
        if any(not answer.get("reasoning_content") for answer in _answers(body["messages"])):
            _refuse(handler, message)
        elif body["messages"][-1]["role"] == "tool":
            upstream.stream(
                handler,
                _sse(_part({"reasoning_content": "It "}), _part({"content": "done"}, "stop")),
            )
        else:
            upstream.stream(
                handler,
                _sse(
                    _part({"reasoning_content": "I must "}),
                    _part({"reasoning_content": "run it."}),
                    _part(_tool_call("Bash", _ARGUMENTS)),
                    _part({}, "tool_calls"),
                ),
            )

    upstream.respond = respond


_FIRST = (("user", "go"),)
_SECOND = (*_FIRST, ("call", _ARGUMENTS), ("result", "one"))
_THIRD = (*_SECOND, ("said", "done"), ("user", "again"))


@pytest.mark.parametrize("message", [_DEEPSEEK, _KIMI])
def test_the_result_of_a_tool_goes_back_with_the_reasoning(upstream, cli, message) -> None:  # noqa: F811
    _wants_reasoning(upstream, message)
    assert cli.ask(*_FIRST)[0] == 200
    status, text = cli.ask(*_SECOND)
    assert status == 200 and "done" in text
    assert cli.ask(*_THIRD)[0] == 200
    sent = [_answers(request["body"]["messages"]) for request in upstream.requests]
    reasoning = [[answer.get("reasoning_content") for answer in answers] for answers in sent]
    # Refused once, and sent with the reasoning from then on.
    assert reasoning == [[], [None], ["I must run it."], ["I must run it.", "It "]]


def test_a_new_process_goes_on_without_the_text(upstream, cli) -> None:  # noqa: F811
    _wants_reasoning(upstream)
    assert cli.ask(*_FIRST)[0] == 200
    cli.restart()
    assert cli.ask(*_SECOND)[0] == 200
    (answer,) = _answers(upstream.requests[-1]["body"]["messages"])
    assert answer["reasoning_content"] == " "


def test_the_thinking_claude_code_keeps_outlives_the_process(upstream) -> None:  # noqa: F811
    _wants_reasoning(upstream)
    binding = _binding("anthropic_messages")
    server, port = _serve(binding)
    thinking = {"type": "thinking", "thinking": "I must run it.", "signature": ""}
    use = {"type": "tool_use", "id": "c1", "name": "Bash", "input": {}}
    result = {"type": "tool_result", "tool_use_id": "c1", "content": "one"}
    messages = [
        {"role": "user", "content": "go"},
        {"role": "assistant", "content": [thinking, use]},
        {"role": "user", "content": [result]},
    ]
    try:
        body = _body(binding, messages=messages)
        assert _call(port, _path(binding), token=_TOKEN, body=body)[0] == 200
    finally:
        server.shutdown()
        server.server_close()
    first, second = (_answers(request["body"]["messages"]) for request in upstream.requests)
    assert "reasoning_content" not in first[0]
    assert second[0]["reasoning_content"] == "I must run it."


def test_an_answer_that_is_not_streamed_is_remembered_too(upstream, cli) -> None:  # noqa: F811
    def respond(handler, body):
        if any(not answer.get("reasoning_content") for answer in _answers(body["messages"])):
            _refuse(handler, _DEEPSEEK)
            return
        call = _tool_call("Bash", _ARGUMENTS)["tool_calls"][0]
        message = {
            "role": "assistant",
            "content": None,
            "reasoning_content": "Hm.",
            "tool_calls": [call],
        }
        data = json.dumps(
            {
                "id": "c",
                "choices": [{"index": 0, "message": message, "finish_reason": "tool_calls"}],
            }
        ).encode()
        handler.send_response(200)
        handler.send_header("content-type", "application/json")
        handler.send_header("content-length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)

    upstream.respond = respond
    assert cli.ask(*_FIRST, stream=False)[0] == 200
    assert cli.ask(*_SECOND, stream=False)[0] == 200
    (answer,) = _answers(upstream.requests[-1]["body"]["messages"])
    assert answer["reasoning_content"] == "Hm."


def test_an_answer_without_a_message_gets_a_reply(upstream, cli) -> None:  # noqa: F811
    def respond(handler, _body):
        choice = {"index": 0, "message": None, "finish_reason": "stop"}
        data = json.dumps({"id": "c", "choices": [choice]}).encode()
        handler.send_response(200)
        handler.send_header("content-type", "application/json")
        handler.send_header("content-length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)

    upstream.respond = respond
    status, text = cli.ask(*_FIRST, stream=False)
    assert status == 200 and json.loads(text)


def test_a_refusal_that_the_reasoning_does_not_help_is_not_kept(upstream, cli) -> None:  # noqa: F811
    upstream.respond = lambda handler, _body: _refuse(handler, _DEEPSEEK)
    for _ in range(2):
        assert cli.ask(*_SECOND)[0] == 400
    answers = [_answers(request["body"]["messages"])[0] for request in upstream.requests]
    assert ["reasoning_content" in answer for answer in answers] == [False, True] * 2


@pytest.mark.parametrize("shape", provider_shapes("Bash"))
def test_a_provider_that_answers_never_sees_the_field(upstream, cli, shape) -> None:  # noqa: F811
    payloads = provider_shapes("Bash")[shape]
    upstream.respond = lambda handler, _body: upstream.stream(handler, _sse(*payloads))
    for turns in (_FIRST, _SECOND, _THIRD):
        assert cli.ask(*turns)[0] == 200
    assert len(upstream.requests) == 3
    assert "reasoning" not in json.dumps([request["body"] for request in upstream.requests])


@pytest.mark.parametrize(
    "message",
    ["Unknown field: reasoning_content", "reasoning_content is not supported", "Bad request"],
)
def test_another_refusal_does_not_ask_for_reasoning(message) -> None:
    assert not refusals.wants_reasoning(json.dumps({"error": {"message": message}}).encode())


def test_the_oldest_reasoning_is_forgotten_first(monkeypatch) -> None:
    monkeypatch.setattr(kept_answers, "MAX_KEPT_CHARS", 10)
    kept = kept_answers.KeptAnswers()
    answers = [{"role": "assistant", "content": str(n)} for n in range(3)]
    for answer in answers:
        kept.keep({**answer, "reasoning_content": "12345"})
    back = kept.given_back({"messages": answers}, None)
    assert [answer["reasoning_content"] for answer in back["messages"]] == [" ", "12345", "12345"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("refusal", "supported"),
    [(None, True), (_DEEPSEEK, True), (_KIMI, True), ("The request is invalid.", False)],
)
async def test_the_connection_check_sends_the_reasoning_when_the_translator_would(
    refusal, supported
) -> None:
    seen: list[bool] = []

    async def public(_host: str, _port: int) -> list[str]:
        return ["8.8.8.8"]

    def respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        nonce = re.search(r"check-[0-9a-f]+", request.content.decode()).group()
        answers = _answers(body["messages"])
        if not answers:
            call = _tool_call("cloud_agent_check", json.dumps({"value": nonce}))
            parts = [_part({"reasoning_content": "I call it."}), _part(call, "tool_calls")]
        else:
            seen.append("reasoning_content" in answers[0])
            if refusal and not seen[-1]:
                return httpx.Response(400, json={"error": {"message": refusal}})
            parts = [_part({"content": nonce}, "stop")]
        headers = {"content-type": "text/event-stream"}
        return httpx.Response(200, headers=headers, content=_sse(*parts))

    result = await check_connection(
        base_url="https://api.example.com/v1",
        api_key="no key",
        protocol="chat_completions",
        model="deepseek-v4-flash",
        resolve=public,
        transport=httpx.MockTransport(respond),
    )
    assert result.category == ("supported" if supported else "request_rejected")
    assert seen == ([False, True] if refusal and supported else [False])
