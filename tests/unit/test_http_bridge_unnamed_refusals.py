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
from tests.unit.test_http_bridge_turn_errors import BRIDGE, Server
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


@pytest.mark.parametrize("name", _FULL)
def test_a_full_context_is_recognized(name: str) -> None:
    assert BRIDGE["is_full_context"](_refused(_FULL[name]))
    # In a stream the servers leave out the code, and what a gateway's upstream said.
    if name not in {"code-alone", "openrouter-nested", "openrouter-nested-text"}:
        assert BRIDGE["is_full_context"](_refused_in_stream(_FULL[name]))


@pytest.mark.parametrize("name", _OTHER)
def test_another_refusal_is_not_taken_for_a_full_context(name: str) -> None:
    assert not BRIDGE["is_full_context"](_refused(_OTHER[name]))
    if name != "not-an-object":
        assert not BRIDGE["is_full_context"](_refused_in_stream(_OTHER[name]))


@pytest.mark.parametrize("error", [None, {}, {"name": "APIError"}, {"data": {"message": 5}}])
def test_an_error_without_words_is_no_full_context(error: Any) -> None:
    assert not BRIDGE["is_full_context"](error)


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


@pytest.mark.parametrize(
    ("error", "words"),
    [
        (_refused({"error": {"message": "too long", "code": 400}}), "too long"),
        (_refused("too long"), "too long"),
        (_refused({"code": 400}), "Unprocessable Content"),
        (_refused_in_stream({"error": {"message": "too long"}}), "too long"),
        ({"name": "UnknownError", "data": {"message": '{"message": "too long"}'}}, "too long"),
        ({"name": "ContextOverflowError", "data": {"message": "too long"}}, "too long"),
        ({"name": "UnknownError", "data": {"message": 5}}, None),
        ({"name": "UnknownError"}, None),
    ],
)
def test_the_providers_words_are_found(error: dict[str, Any], words: str | None) -> None:
    assert BRIDGE["_provider_words"](error) == words


@pytest.mark.parametrize("block", range(10))
def test_a_chat_goes_on_after_any_turns(block: int) -> None:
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


class Kilo(Server):
    """A Kilo session whose last answer used ``used`` tokens."""

    def __init__(self, used: int, **info: Any) -> None:
        super().__init__("kilo")
        self.answer()
        self.status("idle")
        tokens = {"input": used - 30, "output": 10, "cache": {"read": 15, "write": 5}}
        self.ids = iter(f"m-{number}" for number in range(9))
        self.add("user", [{"type": "text", "text": "earlier"}])
        self.add("assistant", [], finish="stop", tokens=tokens, **info)
        self.add("assistant", [], error={"name": "MessageAbortedError"})

    def add(self, role: str, parts: list[dict[str, Any]], **info: Any) -> dict[str, Any]:
        message_id = next(self.ids)
        owned = {"messageID": message_id, "sessionID": "session-a"}
        parts = [{**part, "id": f"p-{message_id}", **owned} for part in parts]
        message = {"info": {"id": message_id, "role": role, **info}, "parts": parts}
        self.history.append(message)
        return message

    def _request(self, method: str, path: str, payload: Any = None, *, timeout: float = 30) -> Any:
        if method == "POST" and path.endswith("/message"):
            return self.add("user", payload["parts"])
        return super()._request(method, path, payload, timeout=timeout)


@pytest.mark.parametrize(
    ("listed", "used", "info", "kept"),
    [
        ("65536", 65_536, {}, True),
        ("65536", 65_535, {}, False),
        ("65536", 90_000, {"summary": True}, False),
        # Kilo is told no size, or none so small, and then waits for a refusal.
        ("", 90_000, {}, False),
        ("many", 90_000, {}, False),
        ("24000", 90_000, {}, False),
    ],
)
def test_a_message_to_a_model_with_a_smaller_window_is_kept(
    monkeypatch, listed, used, info, kept
) -> None:
    """Kilo compacts before it sends one, and the model got only a summary of the message."""
    monkeypatch.setenv("KILO_GATEWAY_CONTEXT_WINDOW", listed)
    server = Kilo(used, **info)
    server.start("turn-b")

    assert server.asked["snapshotInitialization"] == "wait"
    if not kept:
        assert [part["text"] for part in server.asked["parts"]] == ["hello"]
        return
    prompt, request = server.history[-2:]
    assert [part["text"] for part in prompt["parts"]] == ["hello"]
    # The request that Kilo makes for a refusal: it then repeats the message before it.
    [part] = request["parts"]
    assert (part["type"], part["auto"], part["overflow"]) == ("compaction", True, True)
    assert (server.asked["messageID"], server.asked["parts"]) == (request["info"]["id"], [])


def test_a_message_is_sent_once_when_the_compaction_cannot_be_asked_for(monkeypatch) -> None:
    monkeypatch.setenv("KILO_GATEWAY_CONTEXT_WINDOW", "65536")
    server = Kilo(90_000)

    def fails() -> None:
        raise BRIDGE["BridgeError"]("the server is busy")

    server.bridge._ask_to_compact = fails
    server.start("turn-b")

    assert server.asked["parts"] == []
    assert server.asked["messageID"] == server.history[-1]["info"]["id"]
    assert [part["text"] for part in server.history[-1]["parts"]] == ["hello"]


def test_the_wrapper_tells_kilo_the_sizes_that_the_bridge_expects_it_to_know() -> None:
    root = Path(__file__).resolve().parents[2]
    line = f"MIN_TOLD_CONTEXT_WINDOW = {BRIDGE['MIN_TOLD_CONTEXT_WINDOW']:_}"
    assert line in (root / "deploy/sandbox" / KiloRuntime.binary).read_text()
