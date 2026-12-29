"""A Claude Code turn whose fixed API key the provider refuses ends in seconds, and says why.

The CLI (2.1.337) tries a 401 again as often as it does a busy provider, for six minutes. The
stand-in answers an interrupt as that release does.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from tests.support.model_urls import connection_url
from tests.unit.test_live_sessions import _LiveProcess

from cloud_agent_host.cli_connection import SubscriptionBaseUrl
from cloud_agent_host.drivers import LaunchContext, TurnInput
from cloud_agent_host.runtimes import ClaudeCodeRuntime
from cloud_agent_host.runtimes.claude.session import KEY_REFUSED_TEXT
from cloud_agent_host.runtimes.live import driver_for


def _retry(attempt: int, status: int | None) -> dict[str, Any]:
    return {
        "type": "system",
        "subtype": "api_retry",
        "attempt": attempt,
        "max_retries": 15,
        "retry_delay_ms": 500,
        "error_status": status,
    }


def _agent_retry(attempt: int, status: int | None, agent: str = "a1") -> dict[str, Any]:
    """A retry inside a subagent, which the CLI reports as that agent's progress."""
    retry = _retry(attempt, status)
    return {
        "type": "tool_progress",
        "tool_use_id": "agent_msg_1",
        "tool_name": "Agent",
        "parent_tool_use_id": f"call-{agent}",
        "subagent_retry": {"agent_id": agent, "attempt": attempt, "error_status": status},
        "session_id": "s",
        "uuid": f"{agent}-{retry['attempt']}",
    }


def _result(**fields: Any) -> dict[str, Any]:
    return {"type": "result", "subtype": "success", "is_error": False, "result": "", **fields}


_ANSWER = [
    {"type": "assistant", "message": {"content": [{"type": "text", "text": "hello"}]}},
    _result(result="hello"),
]


class _Claude(_LiveProcess):
    """A CLI that writes ``records``, and ends the turn at once when it is interrupted."""

    def __init__(self, *records: dict[str, Any], ends: bool = True) -> None:
        super().__init__()
        self.ends = ends
        self.feed = [json.dumps(record) for record in records]
        self.interrupts = 0

    def write_line(self, text: str) -> None:
        super().write_line(text)
        request = json.loads(text)
        if (request.get("request") or {}).get("subtype") != "interrupt":
            return
        self.interrupts += 1
        response = {"subtype": "success", "request_id": request["request_id"]}
        text_block = {"type": "text", "text": "[Request interrupted by user]"}
        self.feed = [
            json.dumps(record)
            for record in (
                {"type": "control_response", "response": response},
                # With the prompt answered, no result has to follow.
                {"type": "user", "message": {"role": "user", "content": [text_block]}},
                _result(
                    subtype="error_during_execution",
                    is_error=True,
                    terminal_reason="aborted_streaming",
                ),
            )[: 3 if self.ends else 2]
        ]


def _turn(claude: _Claude, tmp_path, *, subscription: bool = False, provided: bool = False):
    context = LaunchContext(
        workdir="/w",
        model_base_url=SubscriptionBaseUrl("https://claude.test")
        if subscription
        else connection_url("claude-code"),
        credential="",
        provided=provided,
        state_dir=str(tmp_path),
        member_config_dir=str(tmp_path),
        spawn_live=lambda _argv, _env: claude,
    )
    session = driver_for(ClaudeCodeRuntime()).launch_live(context)
    return session, session.start_turn(TurnInput(prompt="go", model="m"))


def _errors(events) -> list[str]:
    return [event.payload["text"] for event in events if event.event_type == "error"]


def test_a_key_refused_three_times_in_a_row_ends_the_turn_and_is_named(tmp_path):
    claude = _Claude(*(_retry(attempt, 401) for attempt in range(1, 16)))
    session, turn = _turn(claude, tmp_path)
    events = list(turn.iter_events())

    result = turn.wait()
    # Not stopped by the owner, and settled by the CLI itself, so the chat is kept.
    assert (result.status, result.native_turn_settled) == ("failed", True)
    assert _errors(events) == [KEY_REFUSED_TEXT]
    retries = [event for event in events if event.payload.get("phase") == "api_retry"]
    assert (len(retries), claude.interrupts) == (3, 1)
    assert "interrupted by user" not in json.dumps([event.payload for event in events])
    # A process that retried closes with its turn, and the next one resumes the session.
    assert session.retire_after_turn


@pytest.mark.parametrize(
    "retries",
    [
        [(1, 401)],
        [(1, 401), (2, 401)],
        # The provider was also busy, or another request was answered.
        [(1, 401), (2, 401), (3, 503), (4, 401), (5, 401)],
        [(1, 401), (2, 401), None, (1, 401), (2, 401)],
        [(attempt, 503) for attempt in range(1, 10)],
        [(attempt, None) for attempt in range(1, 10)],
    ],
)
def test_a_turn_whose_provider_answers_in_the_end_goes_on(tmp_path, retries):
    records = [_ANSWER[0] if retry is None else _retry(*retry) for retry in retries]
    claude = _Claude(*records, *_ANSWER)
    _session, turn = _turn(claude, tmp_path)
    events = list(turn.iter_events())

    assert turn.wait().status == "completed"
    assert _errors(events) == [] and claude.interrupts == 0


def test_a_key_refused_to_a_subagent_ends_the_turn(tmp_path):
    claude = _Claude(*(_agent_retry(attempt, 401) for attempt in range(1, 16)))
    session, turn = _turn(claude, tmp_path)
    events = list(turn.iter_events())

    assert turn.wait().status == "failed" and _errors(events) == [KEY_REFUSED_TEXT]
    assert claude.interrupts == 1 and session.retire_after_turn


@pytest.mark.parametrize("status", [401, 429, 529])
def test_a_subagents_retry_that_succeeds_keeps_the_process_and_its_commands(tmp_path, status):
    claude = _Claude(_agent_retry(1, status), *_ANSWER)
    session, turn = _turn(claude, tmp_path)
    events = list(turn.iter_events())

    assert turn.wait().status == "completed" and _errors(events) == []
    assert not session.retire_after_turn


def test_requests_of_several_agents_that_are_each_refused_twice_are_not_added_up(tmp_path):
    agents = [None, "a1", "a2"]
    claude = _Claude(
        *(
            _agent_retry(attempt, 401, agent) if agent else _retry(attempt, 401)
            for attempt in (1, 2)
            for agent in agents
        ),
        *_ANSWER,
    )
    _session, turn = _turn(claude, tmp_path)
    events = list(turn.iter_events())

    assert turn.wait().status == "completed"
    assert _errors(events) == [] and claude.interrupts == 0


@pytest.mark.parametrize("ends", [True, False])
def test_a_key_refused_after_the_answer_is_named_while_an_agent_still_works(tmp_path, ends):
    """The CLI answers a finished command then, and its answer to the interrupt ends the turn."""
    tasks = [{"task_id": "a1", "task_type": "local_agent", "status": "running"}]
    working = {"type": "system", "subtype": "background_tasks_changed", "tasks": tasks}
    claude = _Claude(working, *_ANSWER, *(_retry(n, 401) for n in range(1, 16)), ends=ends)
    _session, turn = _turn(claude, tmp_path)
    events = list(turn.iter_events())

    result = turn.wait()
    assert (result.status, result.native_turn_settled) == ("failed", True)
    assert _errors(events) == [KEY_REFUSED_TEXT] and claude.interrupts == 1


def test_a_provided_connection_has_no_key_of_the_owners_to_update(tmp_path):
    claude = _Claude(*(_retry(attempt, 401) for attempt in range(1, 10)), *_ANSWER)
    _session, turn = _turn(claude, tmp_path, provided=True)
    list(turn.iter_events())

    assert turn.wait().status == "completed" and claude.interrupts == 0


def test_a_vendor_sign_in_keeps_the_clis_own_refresh(tmp_path):
    claude = _Claude(*(_retry(attempt, 401) for attempt in range(1, 10)), *_ANSWER)
    _session, turn = _turn(claude, tmp_path, subscription=True)
    list(turn.iter_events())

    assert turn.wait().status == "completed" and claude.interrupts == 0


def test_a_stop_before_the_key_is_given_up_is_still_a_stop(tmp_path):
    claude = _Claude(*(_retry(attempt, 401) for attempt in range(1, 10)))
    _session, turn = _turn(claude, tmp_path)
    events = []
    for event in turn.iter_events():
        events.append(event)
        if event.payload.get("phase") == "api_retry" and event.payload["attempt"] == 2:
            turn.interrupt()

    assert turn.wait().status == "cancelled"
    assert KEY_REFUSED_TEXT not in _errors(events) and claude.interrupts == 1
