"""What one malformed line from an Agent CLI costs its turn, and its chat."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import pytest
from tests.support.archive_policy import hooked_supervisor
from tests.support.bridge_clock import pass_bridge_close_at_once
from tests.support.owners import launch_connection
from tests.support.runtime_lines import (
    ANSWER,
    SESSION_ID,
    closing_lines,
    opened_session,
    well_formed_lines,
)
from tests.support.supervisor_stand_ins import StandInManager, StandInTransportFactory
from tests.unit.test_agent_runner import _run_shared_boundary_case, _Stream
from tests.unit.test_shared_session_supervisor import _members, _spec

from cloud_agent_host.container.chat_sandbox_models import RetainedChatLost
from cloud_agent_host.launch.facets import ResidentLaunch
from cloud_agent_host.manager_api import turns
from cloud_agent_host.resident.resident_transport import ResidentTransport
from cloud_agent_host.turn import shared_live_attempt, turn_stream
from cloud_agent_host.turn.run_failure import SANDBOX_FAILED
from cloud_agent_shared.contract.manager_members import (
    RESUME_UNDER_LEASE,
    SETTLE,
    SUSPEND_UNDER_LEASE,
    SettledSession,
)


class _Factory(StandInTransportFactory):
    """Opens the runtime's real session over a process that prints ``lines``."""

    def __init__(self, state_dir: str, lines: list[dict[str, Any]]) -> None:
        super().__init__()
        self._state_dir = state_dir
        self._lines = lines

    def open(
        self, spec: Any, launch: ResidentLaunch, *, deadline=None, **options
    ) -> ResidentTransport[Any]:  # type: ignore[override]
        del spec
        process, session = opened_session(launch.runtime_id, self._state_dir)
        process.feed += [json.dumps(line) for line in self._lines]
        return ResidentTransport(launch=launch, session=session)


class _Host:
    """The sandbox manager's supervisor and turn route, as the runner's client calls them."""

    def __init__(self, runtime_id: str, state_dir: str, lines: list[dict[str, Any]]) -> None:
        self.owner = hooked_supervisor(
            StandInManager(),  # type: ignore[arg-type]
            transport_factory=_Factory(state_dir, lines),  # type: ignore[arg-type]
        )
        self.lease = self.acquire(1)
        self.owner.ensure_resident(
            "athr_source",
            self.lease.token,
            ResidentLaunch(
                thread_id="athr_source",
                runtime_id=runtime_id,
                runtime_version=None,
                native_session_id=SESSION_ID,
                model="m",
                reasoning_effort=None,
                credential="provider-key",
                residency_generation=1,
                **launch_connection(runtime_id),
            ),
        )

    def acquire(self, attempt: int) -> Any:
        return self.owner.acquire(
            _spec(),
            thread_id="athr_source",
            owner=f"attempt:{attempt}",
            activation_generation=attempt,
            has_settled_context=True,
            manifest=[replace(_members()[0], native_session_id=SESSION_ID)],
        )

    def start_turn(self, *_args: Any, **_kwargs: Any) -> _Stream:
        token = self.lease.token
        turn = self.owner.start_turn(
            "athr_source", token, prompt="go", model="m", reasoning_effort=None
        )
        frames = turns._TurnStream(self.owner, "athr_source", token, turn).frames()
        return _Stream(json.loads(frame) for frame in frames if frame)

    def abandon(self, _thread_id: str, *, token: str, lost: bool) -> None:
        del token
        self.owner.abandon("athr_source", self.lease.token, lost=lost)

    def send_step(self, call: Any, _thread_id: str, request: Any, **options: Any) -> Any:
        if call in {SUSPEND_UNDER_LEASE, RESUME_UNDER_LEASE}:
            return {"ok": True}
        assert (call, options) == (SETTLE, {"reading": SettledSession})
        settled = self.owner.settle(
            "athr_source",
            self.lease.token,
            job_id=request.job_id,
            context_status=request.context_status,
        )
        return {"native_session_id": settled.native_session_id}


def _run_attempt(monkeypatch, runtime_id: str, host: _Host) -> tuple[int, Any, Any]:
    """Run the runner's whole attempt on ``host``; its exit code, control plane and outcome."""

    def configure(control, supervisor, _finish):
        control.lease_lost = False
        supervisor.start_shared_turn.side_effect = host.start_turn
        supervisor.abandon_shared.side_effect = host.abandon
        supervisor.send_step.side_effect = host.send_step
        monkeypatch.setattr(
            shared_live_attempt,
            "_stream_shared_agent_turn",
            turn_stream._stream_shared_agent_turn,
        )

    code, control, _supervisor, finish = _run_shared_boundary_case(
        monkeypatch, None, None, runtime_id, configure=configure
    )
    return code, control, finish


def _changed(runtime_id: str, found: str, changed: str) -> dict[str, Any]:
    """The runtime's first well-formed line holding the JSON ``found``, with ``changed`` there."""
    text = next(
        text
        for line in well_formed_lines(runtime_id)
        if found in (text := json.dumps(line, separators=(",", ":")))
    )
    return json.loads(text.replace(found, changed))


_REPORTED = [
    # The line as it should be: the turn ends the same way.
    ("codex", '"summary":["First.","Second."]', '"summary":["First.","Second."]'),
    ("codex", '"summary":["First.","Second."]', '"summary":7'),
    ("codex", '"receiverThreadIds":["child-1"]', '"receiverThreadIds":true'),
    ("opencode", '"status":"running"', '"status":["running"]'),
    ("kilo", '"output":"a.py"', '"output":["a.py"]'),
    ("pi", '"reason":"threshold"', '"reason":["threshold"]'),
    ("claude-code", '"tasks":[{"task_id":"b1","task_type":"local_bash"}]', '"tasks":7'),
]


@pytest.mark.parametrize(("runtime_id", "found", "changed"), _REPORTED)
def test_a_line_that_only_reports_costs_the_turn_nothing(
    monkeypatch, tmp_path, runtime_id, found, changed
):
    lines = [_changed(runtime_id, found, changed), *closing_lines(runtime_id)]
    host = _Host(runtime_id, str(tmp_path), lines)

    code, control, finish = _run_attempt(monkeypatch, runtime_id, host)

    # Raises RetainedChatLost when the turn was given up as lost.
    host.acquire(4)
    control.abandon_chat_sandbox.assert_not_called()
    control.settle_chat_sandbox.assert_called_once()
    assert (code, finish.call_args.args[0]) == (0, "succeeded")
    answers = [
        call.args[0].payload["text"]
        for call in control.append_event.call_args_list
        if call.args[0].event_type == "message"
    ]
    assert answers == [ANSWER]


def _closing(runtime_id: str, found: str, changed: str) -> list[dict[str, Any]]:
    """The runtime's closing lines with the JSON ``found`` in them ``changed``."""
    text = json.dumps(closing_lines(runtime_id), separators=(",", ":"))
    assert found in text
    return json.loads(text.replace(found, changed))


_TEXT = json.dumps(ANSWER)


@pytest.mark.parametrize(
    ("runtime_id", "found", "changed"),
    [
        ("codex", f'"text":{_TEXT}', '"text":{"x":1}'),
        ("opencode", f'"text":{_TEXT}', '"text":["x"]'),
        ("kilo", '"role":"assistant"', '"role":["assistant"]'),
        ("pi", f'"content":{_TEXT}', '"content":{"x":1}'),
        ("pi", '"stopReason":"stop"', '"stopReason":["error"]'),
        ("claude-code", f'"text":{_TEXT}', '"text":{"x":1}'),
        ("claude-code", '"is_error":false', '"is_error":[]'),
    ],
)
def test_an_answer_or_outcome_nobody_could_read_fails_the_turn_and_keeps_the_chat(
    monkeypatch, tmp_path, runtime_id, found, changed
):
    """The CLI ended the turn itself, so its process and history are as after any failed turn."""
    host = _Host(runtime_id, str(tmp_path), _closing(runtime_id, found, changed))

    code, control, finish = _run_attempt(monkeypatch, runtime_id, host)

    host.acquire(4)
    control.abandon_chat_sandbox.assert_not_called()
    control.settle_chat_sandbox.assert_called_once()
    assert (code, finish.call_args.args[0]) == (1, "failed")
    assert "could not be read" in finish.call_args.args[1]


@pytest.mark.parametrize(
    ("runtime_id", "found", "changed"),
    [
        ("codex", '"method":"turn/completed"', '"method":["turn/completed"]'),
        ("opencode", '"bridge":"settled"', '"bridge":["settled"]'),
        ("kilo", '"type":"message.updated"', '"type":{}'),
        ("pi", '"type":"agent_end"', '"type":["agent_end"]'),
        ("claude-code", '"type":"result"', '"type":["result"]'),
    ],
)
def test_a_line_of_unreadable_kind_fails_the_turn_at_once(
    monkeypatch, tmp_path, runtime_id, found, changed
):
    """It may have been the turn's end, so nothing tells whether the CLI still works: it is lost."""
    pass_bridge_close_at_once(monkeypatch)
    host = _Host(runtime_id, str(tmp_path), _closing(runtime_id, found, changed))

    code, control, finish = _run_attempt(monkeypatch, runtime_id, host)

    with pytest.raises(RetainedChatLost):
        host.acquire(4)
    control.settle_chat_sandbox.assert_not_called()
    assert (code, finish.call_args.args[0]) == (1, "failed")
    assert finish.call_args.args[1] == SANDBOX_FAILED
