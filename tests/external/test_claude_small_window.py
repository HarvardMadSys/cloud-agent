"""A Claude chat on a model smaller than the CLI assumes, with the size its provider lists.

The fake provider counts two characters as one token, as the usage of its answers says, and
refuses what is longer than the model's window. The chat goes on past that size either way. What
the listing changes is that the CLI compacts first, where the model is large enough for that.

Run by hand with ``pytest -m external tests/external/test_claude_small_window.py`` after a Claude
Code version bump.
"""

from __future__ import annotations

import dataclasses
import json
from typing import Any

import pytest
from tests.external.test_claude_usage_totals import _Chat, _Model, _text, _tool

from cloud_agent_host.drivers import TurnInput
from cloud_agent_host.runtimes.live import get_driver

pytestmark = pytest.mark.external


class _SmallModel(_Model):
    """A provider whose model reads ``window`` tokens; ``calls`` says what became of each."""

    def __init__(self, window: int) -> None:
        self.calls: list[str] = []
        super().__init__(lambda number, body: self._answer(number, body, window))
        handler = self._server.RequestHandlerClass
        answered = handler.do_POST

        def do_post(request: Any) -> None:
            try:
                answered(request)
            except ValueError as refusal:
                message = f"prompt is too long: {refusal} tokens > {window} maximum"
                error = {"type": "invalid_request_error", "message": message}
                content = json.dumps({"type": "error", "error": error}).encode()
                request.send_response(400)
                request.send_header("Content-Type", "application/json")
                request.send_header("Content-Length", str(len(content)))
                request.end_headers()
                request.wfile.write(content)

        handler.do_POST = do_post

    def _answer(self, number: int, body: dict[str, Any], window: int) -> dict[str, Any]:
        size = len(json.dumps(body["messages"])) // 2
        last = json.dumps(body["messages"][-1])
        if size > window:
            self.calls.append("refused")
            raise ValueError(size)
        if "detailed summary" in last:
            self.calls.append("summary")
            return _text("<summary>all good</summary>", (size, 0, 0, 50))
        self.calls.append("answered")
        if "tool_result" in last:
            return _text("ok", (size, 0, 0, 10))
        # Another digit each time, so that no two outputs are the same.
        command = f"head -c {window // 5} /dev/zero | tr '\\0' {number % 10}"
        arguments = {"command": command, "description": "Print"}
        return _tool("Bash", arguments, (size, 0, 0, 10), call_id=f"toolu_{number}")


@pytest.mark.parametrize(
    ("window", "model", "refuses"),
    [
        (128_000, "glm-4.6", False),
        # A name the CLI knows, behind a provider that gives it less.
        (128_000, "claude-sonnet-4-6", False),
        (64_000, "glm-4.6", True),
    ],
)
def test_a_chat_goes_on_past_a_small_window(tmp_path, window, model, refuses):
    provider = _SmallModel(window)
    chat = _Chat(tmp_path, provider)
    chat.session.close()
    chat._context = dataclasses.replace(chat._context, model_context_length=window)
    chat.session = get_driver("claude-code").launch_live(chat._context)
    answers, windows = [], set()
    try:
        for number in range(14):
            turn = chat.session.start_turn(TurnInput(prompt=f"message {number}", model=model))
            for event in turn.iter_events():
                windows |= set((event.payload.get("context_windows") or {}).values())
            result = turn.wait()
            answers.append((result.status, result.final_output))
    finally:
        chat.close()
        provider.close()

    assert answers == [("completed", "ok")] * 14
    assert provider.calls.count("summary") >= 1
    assert ("refused" in provider.calls) is refuses
    assert windows == {window}
