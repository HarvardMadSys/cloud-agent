"""pi repeats a whole run's messages, images included, on the line that ends the run."""

from __future__ import annotations

import sys

import pytest
from tests.support.process_backend import ProcessBackend

from cloud_agent_host.bounded_output import MAX_PROTOCOL_LINE_BYTES
from cloud_agent_host.cli_connection import ExactBaseUrl
from cloud_agent_host.container.sandbox import SandboxError, SandboxSpec
from cloud_agent_host.drivers import LaunchContext, TurnInput
from cloud_agent_host.runtimes.live import get_driver

#: A program that answers as pi 0.73.1 does. The first prompt reads images that pass the limit
#: together, and the word in it says how the run ends.
_PI = """
import json, sys
def say(**record):
    # No blanks, as JSON.stringify writes it.
    print(json.dumps(record, separators=(",", ":")), flush=True)
image = {"role": "toolResult", "toolCallId": "c", "toolName": "read",
         "content": [{"type": "image", "data": "A" * (LIMIT // 4)}]}
for line in sys.stdin:
    command = json.loads(line)
    answer = {"type": "response", "id": command["id"], "command": command["type"], "success": True}
    if command["type"] == "get_state":
        say(**answer, data={"sessionId": "pi-a", "isStreaming": False, "isCompacting": False})
        continue
    say(**answer)
    word = command["message"]
    say(type="agent_start")
    if word == "one-line":
        say(type="message_end", message={**image, "content": "A" * LIMIT})
    count = 0 if word == "short" else 5
    for _ in range(count):
        say(type="message_end", message=image)
    end = {"role": "assistant", "stopReason": "stop"}
    if word == "failed":
        end = {"role": "assistant", "stopReason": "error", "errorMessage": "400: too many images"}
    say(type="message_update",
        assistantMessageEvent={"type": "text_end", "contentIndex": 0, "content": "saw " + word})
    say(type="message_end", message=end)
    say(type="turn_end", message=end, toolResults=[image] * count)
    say(type="agent_end", messages=[*[image] * count, end])
"""


@pytest.fixture
def session(tmp_path):
    program = _PI.replace("LIMIT", str(MAX_PROTOCOL_LINE_BYTES))
    backend = ProcessBackend(acknowledged_unsafe=True)

    def spawn(_argv, _env):
        argv = [sys.executable, "-c", program]
        return backend.spawn(SandboxSpec(argv=argv, workdir=str(tmp_path), live_input=True))

    context = LaunchContext(
        workdir=str(tmp_path),
        model_base_url=ExactBaseUrl("https://models.test/v1"),
        credential="key",
        state_dir=str(tmp_path),
        spawn_live=spawn,
    )
    opened = get_driver("pi").launch_live(context)
    yield opened
    opened.close()


def _turn(session, prompt):
    turn = session.start_turn(TurnInput(prompt=prompt, model="m"))
    events = list(turn.iter_events())
    errors = [event.payload["text"] for event in events if event.event_type == "error"]
    return turn.wait(), errors


def test_a_run_whose_messages_pass_the_line_limit_together_completes(session):
    result, errors = _turn(session, "images")
    assert (result.status, result.final_output, errors) == ("completed", "saw images", [])
    assert result.native_turn_settled
    # The process and the chat's context are as they were.
    assert _turn(session, "short")[0].final_output == "saw short"


def test_such_a_run_that_failed_says_why(session):
    result, errors = _turn(session, "failed")
    assert (result.status, errors) == ("failed", ["400: too many images"])
    assert result.native_turn_settled
    assert _turn(session, "short")[0].status == "completed"


def test_one_message_past_the_limit_is_still_refused(session):
    with pytest.raises(SandboxError, match="exceeds the byte limit"):
        _turn(session, "one-line")
