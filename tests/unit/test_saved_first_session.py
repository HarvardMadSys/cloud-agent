"""When each agent's session holds a chat's first prompt, and how the runner hears of it.

Killed before that, Codex, OpenCode, Kilo and Pi open the same session again without a word that
the prompt is not in it, so the chat would seem to go on and remember nothing. Claude Code refuses
such a session. Seen with the real CLIs, in the next request to the model.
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


def _bridge(event_type: str, **properties: object) -> dict:
    event = {"type": event_type, "properties": properties}
    return {"bridge": "event", "turn_id": "turn-1", "event": event}


def _message(role: str, session_id: str = "session-a") -> dict:
    info = {"id": f"msg_{role}_{session_id}", "role": role, "sessionID": session_id}
    return _bridge("message.updated", info=info)


_PROMPT_PART = {"id": "p", "messageID": "msg_user_session-a", "sessionID": "session-a"}


def _item(method: str, kind: str, thread_id: str = "thread-a") -> dict:
    params = {"threadId": thread_id, "turnId": "t", "item": {"id": "i", "type": kind}}
    return {"method": method, "params": params}


_CODEX_TURN = {"threadId": "thread-a", "turn": {"id": "t"}}


def _pi_message(kind: str, role: str) -> dict:
    return {"type": kind, "message": {"role": role, "content": [{"type": "text", "text": "Hi"}]}}


@pytest.mark.parametrize(
    ("runtime_id", "before", "then"),
    [
        (
            "codex",
            [
                {"method": "turn/started", "params": _CODEX_TURN},
                _item("item/completed", "userMessage", "thread-of-a-subagent"),
                _item("item/started", "userMessage"),
            ],
            _item("item/completed", "userMessage"),
        ),
        (
            # The prompt's message is stored and reported before its text is.
            "opencode",
            [
                _message("user"),
                _bridge(
                    "message.part.updated", part={**_PROMPT_PART, "type": "text", "text": "Hi"}
                ),
                _message("assistant", "session-of-a-subagent"),
            ],
            _message("assistant"),
        ),
        (
            # pi reports a message just before it writes it, and writes nothing before an answer.
            "pi",
            [
                _pi_message("message_end", "user"),
                _pi_message("message_start", "assistant"),
                _pi_message("message_end", "assistant"),
            ],
            {"type": "turn_end"},
        ),
    ],
    ids=["codex", "opencode", "pi"],
)
def test_an_agent_names_its_session_once_the_prompt_is_in_it(tmp_path, runtime_id, before, then):
    process = _LiveProcess() if runtime_id == "codex" else _process_of(runtime_id)
    session, turn = _json_runtime_turn(runtime_id, process, tmp_path)
    session_id = session.runtime.session_id
    assert session_id

    def read(record: dict) -> None:
        turn.events_for_line(json.dumps(record))
        session.line_settles_turn(json.dumps(record), turn)

    for record in before:
        read(record)
        assert turn.saved_session_id is None
    read(then)

    assert turn.saved_session_id == session_id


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
