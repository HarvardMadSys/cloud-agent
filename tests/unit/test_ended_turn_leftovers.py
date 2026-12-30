"""What a turn was still writing when it ended is not shown in the next turn of its process."""

from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.pi_process import PiProcess, pi_answer
from tests.unit.test_held_back_updates import FIRST, LAST, _codex, _command, _grok, _pi
from tests.unit.test_live_sessions import (
    _json_runtime_turn,
    _live,
    _LiveProcess,
    _turn_lines,
)
from tests.unit.test_runtime_context_events import _bridge_turn

from cloud_agent_host.cli_events.reply_preview import ReplyPreview
from cloud_agent_host.drivers import TurnInput
from cloud_agent_host.runtimes import ClaudeCodeRuntime, KiloRuntime, OpencodeRuntime
from cloud_agent_host.runtimes.live import driver_for
from cloud_agent_host.runtimes.pi import turn as pi_turn

if TYPE_CHECKING:
    from cloud_agent_host.cli_events.harness_event import HarnessEvent

_NEXT = TurnInput(prompt="next", model="m")


def _overdue(turn: Any) -> list[HarnessEvent]:
    """What the turn stores of itself once every limit has passed."""
    time.sleep(ReplyPreview.INTERVAL_S)
    return turn.overdue_events(lambda: True)


def _shows(events: list[HarnessEvent], text: str) -> bool:
    return any(text in json.dumps(event.payload) for event in events)


_RETRIED = {"type": "agent_end", "messages": [], "willRetry": True}
_WAITS = {"type": "auto_retry_start", "attempt": 1, "delayMs": 2000, "errorMessage": "500"}
_GIVEN_UP = {"type": "auto_retry_end", "success": False}


def test_pi_stopped_before_a_retry_leaves_no_text_of_the_failed_answer(tmp_path):
    process = PiProcess("session-a")
    session, turn = _json_runtime_turn("pi", process, tmp_path)
    process.say({"type": "agent_start"}, {"type": "message_start"}, *_pi(), _RETRIED, _WAITS)
    events = []
    for event in turn.lines():
        events.append(event)
        if event.payload.get("phase") == "api_retry":
            turn.interrupt()
            process.say(_GIVEN_UP)
    assert turn.wait().native_turn_settled
    assert _shows(events, "one ")

    assert _overdue(session.start_turn(_NEXT)) == []
    session.close()


def test_pi_whose_run_ended_without_a_word_leaves_no_block_to_the_next_answer(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(pi_turn, "PI_BUSY_S", 0.1)
    monkeypatch.setattr(pi_turn, "PI_SILENCE_S", 0.1)
    monkeypatch.setattr(pi_turn, "PI_RESUME_S", 0.1)
    process = PiProcess("session-a")
    session, turn = _json_runtime_turn("pi", process, tmp_path)

    def block(text: str) -> dict[str, Any]:
        ended = {"type": "thinking_end", "contentIndex": 0, "content": text}
        return {"type": "message_update", "assistantMessageEvent": ended}

    process.say({"type": "agent_start"}, block("of the first turn"))
    assert (turn.wait().status, turn.wait().native_turn_settled) == ("failed", True)

    second = session.start_turn(_NEXT)
    answer = {"role": "assistant", "stopReason": "stop", "responseId": "r2"}
    process.say(
        pi_answer("prompt", second.protocol_turn_id),
        {"type": "agent_start"},
        block("of the second turn"),
        {"type": "message_end", "message": answer},
        {"type": "agent_end", "messages": [answer]},
    )
    thinking = [event.payload["text"] for event in second.lines() if event.event_type == "thinking"]
    assert thinking == ["of the second turn"]
    session.close()


def test_claude_stopped_in_its_answer_to_an_agent_leaves_none_of_it(tmp_path):
    """The turn has had a ``result``, so the answer to the Stop ends it."""
    process = _LiveProcess()
    session = driver_for(ClaudeCodeRuntime()).launch_live(_live(process, tmp_path)[0])

    def running(*tasks: str) -> dict[str, Any]:
        listed = [{"task_id": task, "task_type": "local_agent"} for task in tasks]
        return {"type": "system", "subtype": "background_tasks_changed", "tasks": listed}

    def stream(kind: str, **fields: Any) -> dict[str, Any]:
        return {"type": "stream_event", "event": {"type": kind, "index": 0, **fields}}

    def written(text: str) -> dict[str, Any]:
        return stream("content_block_delta", delta={"type": "text_delta", "text": text})

    done = {"type": "system", "subtype": "task_notification", "task_id": "a", "status": "completed"}
    process.feed = _turn_lines(
        running("a"),
        {"type": "result", "subtype": "success"},
        running(),
        done,
        {"type": "system", "subtype": "init"},
        stream("message_start", message={"id": "m2"}),
        stream("content_block_start", content_block={"type": "text"}),
        written("one "),
        written(LAST),
        {"type": "control_response", "response": {"subtype": "success"}},
    )
    turn = session.start_turn(TurnInput(prompt="go", model="m"))
    for event in turn.lines():
        if _shows([event], "one "):
            turn.interrupt()
    assert turn.wait().native_turn_settled
    assert not session.retire_after_turn

    second = session.start_turn(_NEXT)
    assert _overdue(second) == []
    # What Claude had written of it by then is not the next answer either.
    process.feed = _turn_lines(written("late"), {"type": "result", "subtype": "success"})
    assert not _shows(list(second.lines()), "late")


def _codex_end(status: str) -> dict[str, Any]:
    return {"method": "turn/completed", "params": {"turn": {"id": "turn-a", "status": status}}}


@pytest.mark.parametrize(
    ("runtime_id", "written", "end"),
    [
        *(
            pytest.param("codex", _codex(method), _codex_end(status), id=f"codex-{name}-{status}")
            for status in ("interrupted", "failed")
            for name, method in (
                ("command", "item/commandExecution/outputDelta"),
                ("reasoning", "item/reasoning/summaryTextDelta"),
                ("answer", "item/agentMessage/delta"),
            )
        ),
        pytest.param(
            "grok", _grok(), {"id": "prompt-3", "result": {"stopReason": "cancelled"}}, id="grok"
        ),
    ],
)
def test_a_turn_that_ended_leaves_nothing_to_the_next(tmp_path, runtime_id, written, end):
    process = _LiveProcess()
    session, turn = _json_runtime_turn(runtime_id, process, tmp_path)
    process.feed = _turn_lines(*written, end)
    assert _shows(list(turn.lines()), "one ")
    assert turn.wait().native_turn_settled

    process.feed = _turn_lines({"id": "turn-4", "result": {"turn": {"id": "turn-b"}}})
    assert _overdue(session.start_turn(_NEXT)) == []


@pytest.mark.parametrize("status", ["cancelled", "failed"])
@pytest.mark.parametrize("runtime", [OpencodeRuntime, KiloRuntime])
def test_a_command_of_an_ended_turn_leaves_nothing_to_the_next(tmp_path, runtime, status):
    process, turn, turn_id = _bridge_turn(tmp_path, runtime)
    updates = [_command(turn_id, printed) for printed in ("", "", FIRST, LAST)]
    process.feed = _turn_lines(
        *updates, {"bridge": "settled", "turn_id": turn_id, "status": status}
    )
    assert _shows(list(turn.lines()), FIRST)
    assert turn.wait().native_turn_settled

    following = TurnInput(prompt="next", model="deepseek-v4-flash")
    assert _overdue(turn._session.start_turn(following)) == []
