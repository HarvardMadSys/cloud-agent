"""OpenCode and Kilo go on after the owner skips a question, with the real CLIs.

They run as in ``test_http_agent_early_stop_cli.py``. The model is a local server that asks a
question first and answers what it reads next.
"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, Any

import pytest
from tests.external.test_http_agent_early_stop_cli import cli, launch

from cloud_agent_host.drivers import TurnInput

if TYPE_CHECKING:
    from collections.abc import Iterator

__all__ = ["cli", "launch"]

pytestmark = pytest.mark.external

_QUESTION = {
    "question": "Which one?",
    "header": "Choice",
    "options": [{"label": "A", "description": "a"}, {"label": "B", "description": "b"}],
}


class _Model(BaseHTTPRequestHandler):
    """Asks a question, and says "I go on." once the last message is the tool's result."""

    def log_message(self, *args: Any) -> None:
        del args

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        delta: dict[str, Any] = {"content": "I go on."}
        finish = "stop"
        if "tools" in body and "Ask me." in json.dumps(body["messages"][-1]):
            arguments = json.dumps({"questions": [_QUESTION]})
            function = {"name": "question", "arguments": arguments}
            delta = {"tool_calls": [{"index": 0, "id": "c0", "type": "function"}]}
            delta["tool_calls"][0]["function"] = function
            finish = "tool_calls"
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for choice in (
            {"index": 0, "delta": delta, "finish_reason": None},
            {"index": 0, "delta": {}, "finish_reason": finish},
        ):
            chunk = {"id": "c", "object": "chat.completion.chunk", "choices": [choice]}
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")


@pytest.fixture(scope="module")
def model_url() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Model)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/v1"
    server.shutdown()
    server.server_close()


def _ask(session: Any, act: Any) -> Any:
    """Run a turn that asks a question, for which ``act`` is called with the turn and it."""
    turn = session.start_turn(TurnInput(prompt="Ask me.", model="m"))

    asked = threading.Event()

    def respond() -> None:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            for question in turn.pending_questions():
                asked.set()
                act(turn, question["request_id"])
                return
            time.sleep(0.05)
        turn.interrupt()

    threading.Thread(target=respond, daemon=True).start()
    list(turn.iter_events())
    assert asked.is_set(), "the agent asked no question"
    return turn.wait()


def test_the_agent_goes_on_after_a_skipped_question(launch):
    def skip(turn: Any, request_id: str) -> None:
        turn.deliver_question_answer(turn.claim_question_answer(request_id, {}, reject=True))

    result = _ask(launch(), skip)

    assert (result.status, result.final_output) == ("completed", "I go on.")


def test_a_stop_during_a_question_still_ends_the_turn(launch):
    result = _ask(launch(), lambda turn, _request_id: turn.interrupt())

    assert result.status == "cancelled"
    assert result.native_turn_settled
    assert result.final_output != "I go on."
