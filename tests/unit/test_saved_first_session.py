"""When each agent's session holds a chat's first prompt, and how the runner hears of it.

Killed before that, OpenCode, Kilo and Pi open the same session again without a word that it is
empty, so the chat would seem to go on and remember nothing. Claude Code and Codex refuse a
session they have not saved. Seen with the real CLIs.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from tests.support.sandbox_manager_stand_ins import QuestionlessTurn
from tests.unit.test_agent_runner import _JOB, _Control, _Supervisor
from tests.unit.test_live_sessions import (
    _json_runtime_turn,
    _live,
    _LiveProcess,
    _process_of,
    _turn_lines,
)

from cloud_agent_host.drivers import HarnessEvent, TurnInput
from cloud_agent_host.manager_api.turns import _TurnStream
from cloud_agent_host.runtimes import ClaudeCodeRuntime
from cloud_agent_host.runtimes.live import driver_for
from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.turn import turn_stream


def _bridge_message(role: str) -> dict:
    info = {"id": f"msg_{role}", "role": role, "sessionID": "session-a"}
    return {
        "bridge": "event",
        "turn_id": "turn-1",
        "event": {"type": "message.updated", "properties": {"info": info}},
    }


def _pi_message(kind: str) -> dict:
    content = [{"type": "text", "text": "Working"}]
    return {"type": kind, "message": {"role": "assistant", "content": content}}


_BUSY = {"type": "session.status", "properties": {"status": {"type": "busy"}}}


@pytest.mark.parametrize(
    ("runtime_id", "before", "saved"),
    [
        ("opencode", {"bridge": "event", "turn_id": "turn-1", "event": _BUSY}, "user"),
        ("pi", _pi_message("message_start"), "message_end"),
    ],
)
def test_an_agent_names_its_session_once_the_prompt_is_in_it(tmp_path, runtime_id, before, saved):
    process = _process_of(runtime_id)
    session, turn = _json_runtime_turn(runtime_id, process, tmp_path)
    assert session.runtime.session_id == "session-a"

    turn.events_for_line(json.dumps(before))
    turn._session.line_settles_turn(json.dumps(before), turn)
    assert turn.saved_session_id is None

    last = _pi_message(saved) if runtime_id == "pi" else _bridge_message(saved)
    turn.events_for_line(json.dumps(last))
    turn._session.line_settles_turn(json.dumps(last), turn)
    assert turn.saved_session_id == "session-a"


def test_codex_names_its_session_at_once(tmp_path):
    _session, turn = _json_runtime_turn("codex", _LiveProcess(), tmp_path)

    assert turn.saved_session_id == "thread-a"


def test_claude_code_names_its_session_with_its_first_line(tmp_path):
    process = _LiveProcess()
    context, _spawned = _live(process, tmp_path)
    session = driver_for(ClaudeCodeRuntime()).launch_live(context)
    process.feed = _turn_lines(
        {"type": "system", "subtype": "init", "session_id": "session-c"},
        {"type": "result", "subtype": "success", "session_id": "session-c"},
    )
    turn = session.start_turn(TurnInput(prompt="Hello", model="m"))
    assert turn.saved_session_id is None

    list(turn.lines())

    assert turn.saved_session_id == "session-c"


def test_an_agent_on_acp_names_none(tmp_path):
    """No resume of it was tested."""
    _session, turn = _json_runtime_turn("grok", _LiveProcess(), tmp_path)

    assert turn.saved_session_id is None


class _SavingTurn(QuestionlessTurn):
    """Its agent saves the prompt between its two events."""

    def lines(self):
        yield HarnessEvent("assistant_text", {"text": "one"})
        self.saved_session_id = "session-a"
        yield HarnessEvent("assistant_text", {"text": "two"})

    @staticmethod
    def wait():
        raise RuntimeError("the agent is gone")


class _Owner:
    @staticmethod
    def take_reported_checkpoint(_thread_id, _turn):
        return None

    @staticmethod
    def abort_turn(_thread_id, _token, _turn):
        return None


def test_the_manager_names_the_session_on_the_frame_of_an_event():
    turn = _SavingTurn()

    frames = [
        json.loads(frame) for frame in _TurnStream(_Owner(), "t", "l", turn).frames() if frame
    ]

    events = [frame for frame in frames if frame["kind"] == "event"]
    assert [event["payload"]["text"] for event in events] == ["one", "two"]
    assert events[-1]["saved_session_id"] == "session-a"


@pytest.mark.parametrize("named", [True, False])
def test_the_runner_has_the_session_when_the_manager_is_killed(named):
    """An earlier manager names none, and the chat's first turn is then lost as before."""
    event = {"kind": "event", "event_type": "assistant_text", "payload": {"text": "one"}}
    broken = {"kind": "client_error", "detail": "connection refused"}
    heard: list[str] = []

    with pytest.raises(SandboxManagerError):
        turn_stream._stream_shared_agent_turn(
            supervisor=_Supervisor(
                [{**event, "saved_session_id": "session-a"} if named else event, broken]
            ),
            job=_JOB,
            control=_Control(),
            heart=SimpleNamespace(cancel_requested=False, lease_lost=False),
            lease_token="lease",
            timeout_s=30,
            on_saved_session=heard.append,
        )

    assert heard == (["session-a"] if named else [])
