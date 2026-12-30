"""A turn that its time limit stops ends as the owner's Stop does: the chat goes on."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest
from tests.support.runner_fakes import settlements
from tests.unit.test_agent_runner import _run_shared_boundary_case

from cloud_agent_host.turn import shared_live_attempt, turn_stream

_STREAM_TURN = turn_stream._stream_shared_agent_turn


class _WaitingForAnAnswer:
    """The sandbox manager's stream of a turn whose agent asked its owner a question.

    Nothing more comes until the runner interrupts it.
    """

    def __init__(self, *, settled: bool) -> None:
        self.interrupted = threading.Event()
        self._settled = settled

    def frames(self):
        yield {"kind": "question_changed"}
        assert self.interrupted.wait(20)
        yield {
            "kind": "result",
            "status": "cancelled",
            "exit_code": 130,
            "native_turn_settled": self._settled,
        }

    def close(self) -> None:
        self.interrupted.set()


@pytest.mark.parametrize("settled", [True, False])
def test_the_chat_goes_on_after_the_time_limit_when_the_cli_ended_the_turn(monkeypatch, settled):
    monkeypatch.setenv("AGENT_TIMEOUT_S", "60")
    stream = _WaitingForAnAnswer(settled=settled)

    def configure(control, supervisor, _finish):
        control.lease_lost = False
        control.job_id = "ajob_1"
        supervisor.start_shared_turn.side_effect = lambda *_a, **_k: stream
        supervisor.interrupt_shared.side_effect = lambda *_a, **_k: stream.interrupted.set()
        monkeypatch.setattr(
            shared_live_attempt,
            "_stream_shared_agent_turn",
            # The limit has passed when the first frame arrives.
            lambda **kwargs: _STREAM_TURN(**{**kwargs, "timeout_s": 0.0}),
        )

    code, control, supervisor, finish = _run_shared_boundary_case(
        monkeypatch, 0, None, "claude-code", configure=configure
    )

    assert code == 1
    supervisor.interrupt_shared.assert_called_once()
    said = "shared Agent CLI turn exceeded its execution timeout"
    if settled:
        assert len(settlements(supervisor)) == 1
        control.settle_chat_sandbox.assert_called_once()
        control.abandon_chat_sandbox.assert_not_called()
        said += " of 60 seconds; send a message to continue"
    else:
        assert settlements(supervisor) == []
        assert control.abandon_chat_sandbox.call_args.kwargs["lost"] is True
    assert finish.call_args.args[:2] == ("failed", said)
    events = [call.args[0].payload for call in control.append_event.call_args_list]
    assert {"text": "agent exceeded 0s"} in events


@pytest.mark.parametrize(
    ("frame", "stopped", "ends"),
    [
        # The agent finished by itself before the interrupt reached it.
        ({"status": "completed", "exit_code": 0}, False, (0, "succeeded", None)),
        (
            {"status": "failed", "exit_code": 1},
            False,
            (1, "failed", "agent reported an error: 402"),
        ),
        # Its owner stopped it after the limit, before it answered.
        ({"status": "cancelled", "exit_code": 130}, True, (0, "cancelled", "cancelled by owner")),
    ],
    ids=["completed", "failed", "stopped"],
)
def test_a_turn_that_ends_another_way_at_the_limit_says_how(monkeypatch, frame, stopped, ends):
    interrupted = threading.Event()

    class Heart:
        lease_lost, ttl = False, 120.0
        cancel_requested = False

    heart = Heart()

    def frames():
        yield {"kind": "question_changed"}
        assert interrupted.wait(20)
        heart.cancel_requested = stopped
        if frame["status"] == "failed":
            yield {"kind": "event", "event_type": "error", "payload": {"text": "402"}}
        yield {"kind": "result", "native_turn_settled": True, **frame}

    def configure(control, supervisor, _finish):
        control.lease_lost = False
        control.job_id = "ajob_1"
        supervisor.start_shared_turn.side_effect = lambda *_a, **_k: SimpleNamespace(
            frames=frames, close=interrupted.set
        )
        supervisor.interrupt_shared.side_effect = lambda *_a, **_k: interrupted.set()
        monkeypatch.setattr(
            shared_live_attempt,
            "_stream_shared_agent_turn",
            lambda **kwargs: _STREAM_TURN(**{**kwargs, "timeout_s": 0.0}),
        )

    code, control, supervisor, finish = _run_shared_boundary_case(
        monkeypatch, 0, None, "claude-code", configure=configure, heart=heart
    )

    assert len(settlements(supervisor)) == 1
    control.abandon_chat_sandbox.assert_not_called()
    state, detail = finish.call_args.args[:2]
    assert (code, state) == ends[:2]
    assert ends[2] is None or detail == ends[2]
    events = [call.args[0] for call in control.append_event.call_args_list]
    assert not [event for event in events if "agent exceeded" in str(event.payload)]
    phases = [event.payload.get("phase") for event in events]
    assert phases.count("cancelled_by_owner") == int(stopped)
