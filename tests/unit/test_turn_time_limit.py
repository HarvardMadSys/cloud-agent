"""A turn that its time limit stops ends as the owner's Stop does: the chat goes on."""

from __future__ import annotations

import threading

import pytest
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
        supervisor.settle_shared.assert_called_once()
        control.settle_chat_sandbox.assert_called_once()
        control.abandon_chat_sandbox.assert_not_called()
        said += " of 60 seconds; send a message to continue"
    else:
        supervisor.settle_shared.assert_not_called()
        assert control.abandon_chat_sandbox.call_args.kwargs["lost"] is True
    assert finish.call_args.args[:2] == ("failed", said)
