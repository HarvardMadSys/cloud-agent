"""A model provider that keeps failing under Grok Build 1.0.92, which repeats requests itself."""

from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING, Any

import pytest
from tests.unit.test_acp_session import (
    _MODEL,
    _AcpProcess,
    _answer,
    _opened,
    _session,
    _shown,
    _text,
    _unasked,
    _update,
)

from cloud_agent_host.cli_events.normalized_event import ERROR, LIFECYCLE, MESSAGE
from cloud_agent_host.drivers import TurnInput
from cloud_agent_host.runtimes.acp import session as acp

if TYPE_CHECKING:
    from collections.abc import Iterator

    from cloud_agent_host.cli_events.harness_event import HarnessEvent

_REASON = "API error (status 500 Internal Server Error): x: overloaded"
_FAILED = f"Grok Build could not run the turn: {_REASON}"
_CANCELLED = {"stopReason": "cancelled"}
_UNTIL_CANCELLED = {"method": "until cancelled"}


class _FailingVendor(_AcpProcess):
    """Reports come some time apart, and what follows a cancel waits for it."""

    def lines(self) -> Iterator[str]:
        for line in super().lines():
            if json.loads(line) == _UNTIL_CANCELLED:
                self.wait_until(lambda: "session/cancel" in self.methods())
                continue
            if "retry_state" in line:
                time.sleep(0.2)
            yield line


@pytest.fixture(autouse=True)
def _short_limits(monkeypatch) -> None:
    monkeypatch.setattr(acp, "FAILING_S", 0.02)
    monkeypatch.setattr(acp, "CANCEL_TAKES_S", 0.02)
    monkeypatch.setattr(acp, "TAKES_RESULT_S", 0.02)


def _notifies(session_id: str, **update: Any) -> dict:
    return {
        "jsonrpc": "2.0",
        "method": "_x.ai/session_notification",
        "params": {"sessionId": session_id, "update": update},
    }


def _retry(attempt: object, session_id: str = "sess-1", reason: object = _REASON) -> dict:
    return _notifies(
        session_id,
        sessionUpdate="retry_state",
        type="retrying",
        attempt=attempt,
        max_retries=50,
        reason=reason,
    )


def _finished(agent: str, *, wakes: bool = False) -> dict:
    return _notifies(
        "sess-1", sessionUpdate="subagent_finished", subagent_id=agent, will_wake=wakes
    )


def _says(text: str) -> dict:
    return _update("agent_message_chunk", content=_text(text))


def _done(request_id: str) -> dict:
    return _answer(request_id, {"stopReason": "end_turn"})


def _turn(session) -> tuple[str, list[HarnessEvent]]:
    turn = session.start_turn(TurnInput(prompt="go", model=_MODEL))
    events = _shown(list(turn.iter_events()))
    return turn.wait().status, events


def _texts(events: list[HarnessEvent], kind: str) -> list[str]:
    return [event.payload["text"] for event in events if event.event_type == kind]


def _spawned(agent: str) -> dict:
    return _notifies("sess-1", sessionUpdate="subagent_spawned", subagent_id=agent)


def _subagent_says(text: str) -> dict:
    said = _says(text)
    said["params"]["sessionId"] = "sess-sub"
    return said


@pytest.mark.parametrize("meanwhile", [[], [_subagent_says("I look.")]], ids=["alone", "subagent"])
def test_a_turn_whose_vendor_keeps_failing_ends_with_the_reason(tmp_path, meanwhile) -> None:
    """The session goes on: the next message is answered in it."""
    process = _FailingVendor(
        *_opened(),
        *[_retry(1), *meanwhile, _retry(2), _UNTIL_CANCELLED, _answer("prompt-3", _CANCELLED)],
        *[_says("Back."), _done("prompt-4")],
    )
    session, spawned = _session(process, tmp_path)

    status, events = _turn(session)

    assert (status, _texts(events, ERROR)) == ("failed", [_FAILED])
    assert process.methods().count("session/cancel") == 1
    # The prompt is not sent once more, as one that a cancel met by chance is.
    assert process.methods().count("session/prompt") == 1
    status, events = _turn(session)
    assert (status, _texts(events, MESSAGE), len(spawned)) == ("completed", ["Back."], 1)


_CALL = {"toolCallId": "c1", "title": "make", "kind": "execute"}


@pytest.mark.parametrize(
    "lines",
    [
        [
            _update("tool_call", **_CALL),
            _spawned("a1"),
            _retry(1, "sess-sub"),
            _retry(2, "sess-sub"),
            _update("tool_call_update", toolCallId="c1", status="completed"),
            _finished("a1"),
            _says("Done."),
            _done("prompt-3"),
        ],
        [
            _spawned("a1"),
            _says("Done."),
            _done("prompt-3"),
            _unasked(_retry(1, "sess-sub")),
            _unasked(_retry(2, "sess-sub")),
            _unasked(_finished("a1")),
        ],
        [
            _update("tool_call", **_CALL),
            _retry(1),
            _retry(2),
            _update("tool_call_update", toolCallId="c1", status="completed"),
            _says("Done."),
            _done("prompt-3"),
        ],
    ],
    ids=["a subagent beside a command", "a subagent after the answer", "a request beside a call"],
)
def test_failures_that_are_not_the_main_agents_end_nothing(tmp_path, lines) -> None:
    process = _FailingVendor(*_opened(), *lines)

    status, events = _turn(_session(process, tmp_path)[0])

    assert (status, _texts(events, MESSAGE)) == ("completed", ["Done."])
    assert "session/cancel" not in process.methods()


def test_an_answer_stands_though_the_vendor_fails_once_a_subagent_is_done(tmp_path) -> None:
    wake = "subagent-completed-a1"
    runs = {"sessionId": "sess-1", "runningPromptId": wake}
    process = _FailingVendor(
        *_opened(),
        _spawned("a1"),
        _says("Done."),
        _done("prompt-3"),
        _unasked(_finished("a1", wakes=True)),
        _unasked({"jsonrpc": "2.0", "method": "_x.ai/queue/changed", "params": runs}),
        _unasked(_retry(1)),
        _unasked(_retry(2)),
        _unasked(_UNTIL_CANCELLED),
        _unasked(_notifies("sess-1", sessionUpdate="turn_completed", prompt_id=wake)),
    )

    status, events = _turn(_session(process, tmp_path)[0])

    assert (status, _texts(events, MESSAGE), _texts(events, ERROR)) == ("completed", ["Done."], [])
    assert process.methods().count("session/cancel") == 1


def test_an_answer_between_two_failures_begins_the_time_again(tmp_path) -> None:
    process = _FailingVendor(
        *_opened(),
        _retry(1),
        _update("tool_call", toolCallId="c1", title="ls", kind="execute", status="completed"),
        _retry(1),
        _says("Done."),
        _done("prompt-3"),
    )

    status, events = _turn(_session(process, tmp_path)[0])

    assert (status, _texts(events, MESSAGE)) == ("completed", ["Done."])
    assert "session/cancel" not in process.methods()


def test_each_retry_is_shown_with_its_reason(tmp_path) -> None:
    lines = [_retry(1), _says("One."), _retry({"no": "count"}, reason=None), _says("Two.")]
    process = _FailingVendor(*_opened(), *lines, _done("prompt-3"))

    _, events = _turn(_session(process, tmp_path)[0])

    assert [event.payload for event in events if event.event_type == LIFECYCLE] == [
        {"phase": "api_retry", "attempt": 1, "max_retries": 50, "message": _REASON},
        {"phase": "api_retry", "max_retries": 50, "message": ""},
    ]
