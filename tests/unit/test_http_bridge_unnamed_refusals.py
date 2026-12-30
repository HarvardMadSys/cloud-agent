"""A refusal for the request's length that OpenCode and Kilo take for any failed request.

They know the words of some providers only, and none inside a stream. The turn then failed,
and so did every later one of the chat.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from tests.unit import test_http_bridge_window as window
from tests.unit.protocol_compat.test_refusals import _FULL, _OTHER
from tests.unit.test_http_bridge_turn_errors import BRIDGE
from tests.unit.test_http_bridge_window import WINDOW, OpenCode, _by_hand, _history, _prompt

from cloud_agent_host.runtimes import KiloRuntime
from cloud_agent_shared.protocol_compat import refusals

__all__ = ["_by_hand"]

_WORDS = "Input validation error: `inputs` tokens + `max_new_tokens` must be <= 4096. Given: 1 `inputs` tokens"


def _refused(body: Any) -> dict[str, Any]:
    """How the servers report the answer ``body`` to a request, with a status of its own."""
    data = {"message": "Unprocessable Content", "statusCode": 422, "isRetryable": False}
    return {"name": "APIError", "data": {**data, "responseBody": json.dumps(body)}}


def _refused_in_stream(body: Any) -> dict[str, Any]:
    """The same for an answer in a stream: they know only one form of it."""
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, dict) and isinstance(error.get("message"), str):
        said = json.dumps(error["message"])
    else:
        said = f"Type validation failed: Value: {json.dumps(body)}.\nError message: [\n  {{}}\n]"
    return {"name": "UnknownError", "data": {"message": said}}


REFUSAL = _refused({"error": _WORDS, "error_type": "validation"})


@pytest.fixture(autouse=True)
def _unnamed(monkeypatch) -> None:
    monkeypatch.setattr(OpenCode, "refusal", REFUSAL)


def test_a_full_context_is_recognized() -> None:
    is_full = BRIDGE["is_full_context"]
    assert not [name for name, body in _FULL.items() if not is_full(_refused(body))]
    # In a stream the servers leave out the code, and what a gateway's upstream said.
    unsaid = {"code-alone", "openrouter-nested", "openrouter-nested-text"}
    streamed = {name for name, body in _FULL.items() if is_full(_refused_in_stream(body))}
    assert streamed >= _FULL.keys() - unsaid


def test_another_refusal_is_not_taken_for_a_full_context() -> None:
    is_full = BRIDGE["is_full_context"]
    assert not [name for name, body in _OTHER.items() if is_full(_refused(body))]
    streamed = {name for name, body in _OTHER.items() if is_full(_refused_in_stream(body))}
    assert streamed <= {"not-an-object"}


def test_an_error_without_words_is_no_full_context() -> None:
    errors = [None, {}, {"name": "APIError"}, {"data": {"message": 5}}]
    assert not [error for error in errors if BRIDGE["is_full_context"](error)]


def test_the_bridge_knows_the_words_that_the_translator_knows() -> None:
    assert BRIDGE["FULL_CONTEXT_CODES"] == refusals._CODES
    assert BRIDGE["FULL_CONTEXT_PHRASES"] == refusals._PHRASES
    assert BRIDGE["OTHER_REASONS"] == refusals._OTHER_REASONS
    for ours, theirs in (
        ("ANSWER_LIMIT", refusals._ANSWER_LIMIT),
        ("INPUT_COUNT", refusals._INPUT),
        ("OPENROUTER_INPUT_COUNT", refusals._OPENROUTER_INPUT),
        ("ECHO", refusals._ECHO),
    ):
        assert BRIDGE[ours] == theirs


def test_the_chat_is_compacted_and_the_message_is_answered() -> None:
    server = _history(*(45_000,) * 8, slow=True)

    assert server.turn(_prompt(90, 45_000)) == "answered"

    assert server.compactions == 1
    assert not window._told(server, "session.error")
    # The refused answer is gone, as after a refusal that the server knows.
    assert not any(message["info"].get("error") for message in server.history)
    server.check(None)


def test_a_model_that_refuses_every_request_is_not_asked_without_end() -> None:
    server = _history(1_000, 1_000, slow=True)
    server.move(window.OVERHEAD)

    assert server.turn("hello") == "too long"

    [diagnostic] = server.diagnostics
    assert diagnostic["detail"].startswith("The model's context window is too small for this chat")
    assert server.requests == BRIDGE["MAX_CONTEXT_OVERFLOWS"]
    assert not window._told(server, "session.error")
    server.move(WINDOW)
    assert server.turn("back to the first model") == "answered"
    server.check(None)


_ANSWER = {"error": _WORDS, "error_type": "validation"}


@pytest.mark.parametrize("plugin", [True, False])
@pytest.mark.parametrize("refusal", [_refused(_ANSWER), _refused_in_stream(_ANSWER)])
def test_the_owner_reads_why_a_chat_cannot_go_on(monkeypatch, refusal, plugin) -> None:
    """The server's own message is the name of a status, or the answer as JSON."""
    monkeypatch.setattr(OpenCode, "refusal", refusal)
    server = _history(*(45_000,) * 8, slow=True)
    server.refusing, server.plugin = True, plugin

    assert server.turn(_prompt(90, 45_000)) == "too long"

    assert not window._told(server, "session.error")
    [diagnostic] = server.diagnostics
    assert diagnostic["cause"] == "model"
    assert diagnostic["detail"].startswith("The model's context window is too small for this chat")
    assert diagnostic["detail"].endswith(f"The model provider said: {_WORDS}")


def test_the_providers_words_are_found() -> None:
    cases = [
        (_refused({"error": {"message": "too long", "code": 400}}), "too long"),
        (_refused("too long"), "too long"),
        (_refused({"detail": "too long"}), "too long"),
        (_refused({"code": 400}), "Unprocessable Content"),
        (_refused_in_stream({"error": {"message": "too long"}}), "too long"),
        ({"name": "UnknownError", "data": {"message": '{"message": "too long"}'}}, "too long"),
        ({"name": "ContextOverflowError", "data": {"message": "too long"}}, "too long"),
        ({"name": "UnknownError", "data": {"message": 5}}, None),
        ({"name": "UnknownError"}, None),
    ]
    assert [(error, BRIDGE["_provider_words"](error)) for error, _ in cases] == cases


@pytest.mark.parametrize("block", range(4))
def test_a_chat_goes_on_after_any_turns(block: int) -> None:
    """The first of the blocks that ``test_http_bridge_window`` runs with a named refusal."""
    window.test_a_chat_goes_on_after_any_turns(block)


@pytest.mark.parametrize("history", window.MANY.values(), ids=window.MANY)
def test_a_chat_too_long_to_be_summarized_at_once_goes_on(history: tuple[int, ...]) -> None:
    server = _history(*history, slow=True)
    server.move(120_000)

    assert server.turn(_prompt(500, 5_000)) == "answered"

    assert len(server.pieces) > 1
    assert [line["bridge"] for line in server.emitted].count("summarizing") == 1


@pytest.mark.parametrize("stopped", ["before", "after"])
def test_nothing_is_left_of_a_compaction_that_the_owner_stopped(stopped: str) -> None:
    """The next message was then answered with an answer to the stopped one."""
    server = _history(1_000, 1_000, slow=True)
    before = [message["info"]["id"] for message in server.history]
    server.bridge.command({"id": "turn-x", "type": "turn", "prompt": "hello"})
    prompt = server.add("user", {"type": "text", "text": "hello"})
    server.status("busy")
    server.add("assistant", error=REFUSAL)
    server.event("session.error", error=REFUSAL)
    server.status("idle")
    [work], server.asked = window.WORK, {}
    window.WORK.clear()
    if stopped == "before":
        server.bridge._errors.stopped = True
    else:
        ask = server.bridge._ask_to_compact

        def ask_then_stop() -> dict[str, Any]:
            asked = ask()
            server.bridge._errors.stopped = True
            return asked

        server.bridge._ask_to_compact = ask_then_stop
    work()

    assert server.asked == {}
    assert server.bridge._turn_id is None
    assert [m["info"]["id"] for m in server.history] == [*before, prompt["info"]["id"]]


def test_the_wrapper_tells_kilo_the_sizes_that_the_bridge_expects_it_to_know() -> None:
    root = Path(__file__).resolve().parents[2]
    line = f"MIN_TOLD_CONTEXT_WINDOW = {BRIDGE['MIN_TOLD_CONTEXT_WINDOW']:_}"
    assert line in (root / "deploy/sandbox" / KiloRuntime.binary).read_text()
