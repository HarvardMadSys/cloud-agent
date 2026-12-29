"""How the runner ends a turn whose agent was cut short, and when the chat goes on after it."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from tests.unit.test_agent_runner import (
    _run_shared_boundary_case,
    _status_error,
    _virtual_clock,
)

from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.turn import (
    group_reservation,
    shared_live_attempt,
    turn_stream,
)
from cloud_agent_shared.interrupted_runs import (
    MESSAGE_NOT_SENT_GUIDANCE,
    RUN_INTERRUPTED,
    RUN_INTERRUPTED_GUIDANCE,
)
from cloud_agent_shared.runtime_catalog import registered_runtimes, runtime_resumes_interrupted

_KEPT = {"context_status": "restored"}


def _cut_short(monkeypatch, *, code=1, runtime="codex", found="same-container", kept=_KEPT, **more):
    """Run one admitted turn whose agent ended without a result; ``found`` is what Docker has."""
    extra = more.pop("configure", None)

    def configure(control, supervisor, finish):
        manager = group_reservation.ChatSandboxManager(None)
        if isinstance(found, Exception):
            manager.inspect.side_effect = found
        else:
            manager.inspect.return_value = found and SimpleNamespace(container_id=found)
        control.abandon_chat_sandbox.return_value = kept
        if extra is not None:
            extra(control, supervisor, finish)

    return _run_shared_boundary_case(monkeypatch, code, None, runtime, configure=configure, **more)


def test_only_the_agents_tested_for_it_go_on():
    assert [name for name in registered_runtimes() if runtime_resumes_interrupted(name)] == [
        "claude-code",
        "codex",
        "kilo",
        "opencode",
        "pi",
    ]


@pytest.mark.parametrize("found", ["same-container", SandboxError("Docker did not answer")])
def test_the_chat_goes_on_after_a_turn_that_was_cut_short(monkeypatch, found):
    result, control, supervisor, finish = _cut_short(monkeypatch, found=found)

    assert result == 1
    released = supervisor.abandon_shared.call_args.kwargs
    assert (released["lost"], released["interrupted_job_id"]) == (False, "ajob_1")
    sent = control.abandon_chat_sandbox.call_args.kwargs
    assert (sent["lost"], sent["interrupted"]) == (True, True)
    expected = f"{RUN_INTERRUPTED_GUIDANCE} (agent exited 1: API error)"
    assert finish.call_args.args[:2] == ("failed", expected)


def test_a_stop_that_cut_the_agent_short_says_so(monkeypatch):
    """The control plane keeps the detail of the report over the one of the end."""
    result, control, _supervisor, finish = _cut_short(monkeypatch, code=130)

    assert result == 0
    assert control.abandon_chat_sandbox.call_args.kwargs["detail"] == RUN_INTERRUPTED_GUIDANCE
    assert finish.call_args.args[0] == "cancelled"


@pytest.mark.parametrize("found", [None, "another-container"])
def test_a_chat_whose_container_is_gone_is_lost(monkeypatch, found):
    _result, control, supervisor, finish = _cut_short(monkeypatch, found=found)

    assert supervisor.abandon_shared.call_args.kwargs["lost"] is True
    assert "interrupted" not in control.abandon_chat_sandbox.call_args.kwargs
    assert finish.call_args.args[:2] == ("failed", "agent exited 1: API error")


@pytest.mark.parametrize("kept", [{"context_status": "lost"}, {}])
def test_nothing_says_the_chat_goes_on_if_the_control_plane_gave_it_up(monkeypatch, kept):
    """As an older control plane does, and one that finds the lease expired."""
    _result, _control, _supervisor, finish = _cut_short(monkeypatch, kept=kept)

    assert finish.call_args.args[:2] == ("failed", "agent exited 1: API error")


def _first_turn(monkeypatch, *, saved, ends, code=1, found="same-container"):
    """Run a chat's first turn, which ends as ``ends`` says once its agent saved the prompt."""

    def configure(control, supervisor, _finish):
        reserve = control.reserve_chat_sandbox.side_effect
        control.reserve_chat_sandbox.side_effect = lambda seed: {
            **reserve(seed),
            "last_settled_job_id": None,
            "native_session_id": None,
        }

        def prepared(attempt):
            attempt.base_sha, attempt.reused_workspace = "b" * 40, False

        def stream(*, on_saved_session, **_kwargs):
            if saved is not None:
                on_saved_session(saved)
            if ends == "manager gone":
                raise shared_live_attempt.SandboxManagerError(502, "connection refused")
            return turn_stream._TurnOutcome(code, "API error", [], None, None)

        monkeypatch.setattr(shared_live_attempt._SharedLiveAttempt, "_prepare_workspace", prepared)
        monkeypatch.setattr(
            shared_live_attempt._SharedLiveAttempt, "_record_initial_archive", lambda _attempt: None
        )
        monkeypatch.setattr(shared_live_attempt, "_stream_shared_agent_turn", stream)
        if ends == "not settled":
            supervisor.settle_shared.side_effect = shared_live_attempt.SandboxManagerError(
                409, "activation lease is stale"
            )

    return _cut_short(monkeypatch, configure=configure, code=code, found=found)


@pytest.mark.parametrize(
    ("ends", "code"), [("agent gone", 1), ("manager gone", 1), ("not settled", 0), ("stopped", 130)]
)
def test_a_first_turn_goes_on_from_the_session_its_agent_had_saved(monkeypatch, ends, code):
    _result, control, supervisor, finish = _first_turn(
        monkeypatch, saved="native-new", ends=ends, code=code
    )

    assert supervisor.abandon_shared.call_args.kwargs["interrupted_job_id"] == "ajob_1"
    sent = control.abandon_chat_sandbox.call_args.kwargs
    assert (sent["interrupted"], sent["native_session_id"]) == (True, "native-new")
    # The next message measures its changes from the commit this turn was given.
    assert finish.call_args.kwargs["base_sha"] == "b" * 40
    if code != 130:
        assert finish.call_args.args[1].startswith(RUN_INTERRUPTED_GUIDANCE)


@pytest.mark.parametrize(
    "case",
    [{"saved": None}, {"found": "another-container"}, {"found": None}],
    ids=["nothing saved", "another container", "no container"],
)
def test_a_first_turn_that_was_cut_short_is_lost(monkeypatch, case):
    _result, control, supervisor, finish = _first_turn(
        monkeypatch, **{"saved": "native-new", "ends": "agent gone", **case}
    )

    assert supervisor.abandon_shared.call_args.kwargs["lost"] is True
    sent = control.abandon_chat_sandbox.call_args.kwargs
    assert not {"interrupted", "native_session_id"} & set(sent)
    assert RUN_INTERRUPTED_GUIDANCE not in finish.call_args.args[1]


def test_a_later_turn_names_no_session_of_its_own(monkeypatch):
    """The control plane has the chat's, and keeps it."""
    _result, control, _supervisor, _finish = _cut_short(monkeypatch)

    assert "native_session_id" not in control.abandon_chat_sandbox.call_args.kwargs


def test_a_sandbox_manager_that_restarted_before_the_settlement(monkeypatch):
    """It no longer knows the turn, whose result had arrived."""

    def configure(_control, supervisor, _finish):
        supervisor.settle_shared.side_effect = shared_live_attempt.SandboxManagerError(
            409, "activation lease is stale"
        )

    result, control, _supervisor, finish = _cut_short(monkeypatch, code=0, configure=configure)

    assert result == 2
    assert control.abandon_chat_sandbox.call_args.kwargs["interrupted"] is True
    assert finish.call_args.args[1].startswith(RUN_INTERRUPTED_GUIDANCE)


def test_the_report_is_sent_again_while_the_control_plane_restarts(monkeypatch):
    monkeypatch.setattr(turn_stream.time, "sleep", lambda _seconds: None)

    def configure(control, _supervisor, _finish):
        control.abandon_chat_sandbox.side_effect = [
            shared_live_attempt.httpx.ConnectError("connection refused"),
            _KEPT,
        ]

    _result, control, _supervisor, finish = _cut_short(monkeypatch, configure=configure)

    assert control.abandon_chat_sandbox.call_count == 2
    assert finish.call_args.args[1].startswith(RUN_INTERRUPTED_GUIDANCE)


def test_an_agent_that_answers_from_another_session_loses_the_chat(monkeypatch):
    def configure(_control, supervisor, _finish):
        supervisor.settle_shared.side_effect = None
        supervisor.settle_shared.return_value = {"native_session_id": "another-session"}

    _result, control, _supervisor, _finish = _cut_short(monkeypatch, code=0, configure=configure)

    assert "interrupted" not in control.abandon_chat_sandbox.call_args.kwargs


def _unheard_admission(monkeypatch, *, status, admitted, found="same-container"):
    """Run a turn whose admission gets ``status`` for an answer, though it may have landed."""
    _virtual_clock(monkeypatch)

    def configure(control, _supervisor, _finish):
        control.admit_chat_turn.side_effect = _status_error(status)
        if admitted:
            control.release_turn.side_effect = _status_error(409)

    settled = "ajob_1" if admitted else "ajob_previous"
    kept = {"context_status": "restored", "last_settled_job_id": settled}
    return _cut_short(monkeypatch, configure=configure, kept=kept, found=found)


@pytest.mark.parametrize("status", [504, 500])
def test_a_chat_goes_on_after_a_turn_that_was_admitted_unheard(monkeypatch, status):
    """No prompt was sent, but the control plane counts the turn and nobody runs it again."""
    result, control, supervisor, finish = _unheard_admission(
        monkeypatch, status=status, admitted=True
    )

    assert result == 2
    released = supervisor.abandon_shared.call_args.kwargs
    assert (released["lost"], released["interrupted_job_id"]) == (False, "ajob_1")
    sent = control.abandon_chat_sandbox.call_args.kwargs
    assert (sent["lost"], sent["interrupted"]) == (False, True)
    finish.assert_called_once()
    assert finish.call_args.args[0] == "failed"
    # Nothing of this turn ran, so it does not say that the agent may have worked.
    assert finish.call_args.args[1].startswith(MESSAGE_NOT_SENT_GUIDANCE)


def test_a_turn_whose_admission_never_landed_goes_back_to_the_queue(monkeypatch):
    result, control, supervisor, finish = _unheard_admission(
        monkeypatch, status=504, admitted=False
    )

    assert result == 0
    # A checkpoint that named this turn would not match what the control plane has settled.
    supervisor.abandon_shared.assert_called_once()
    released = supervisor.abandon_shared.call_args.kwargs
    assert released["lost"] is False
    assert "interrupted_job_id" not in released
    control.release_turn.assert_called_once_with("control_plane_unavailable")
    finish.assert_not_called()


def test_a_turn_that_was_not_admitted_does_not_say_that_it_was_interrupted(monkeypatch):
    _result, control, supervisor, finish = _unheard_admission(
        monkeypatch, status=500, admitted=False
    )

    assert "interrupted_job_id" not in supervisor.abandon_shared.call_args.kwargs

    control.release_turn.assert_not_called()
    assert finish.call_args.args[0] == "failed"
    assert RUN_INTERRUPTED not in finish.call_args.args[1]


def test_the_sandbox_is_released_if_the_control_plane_never_answers(monkeypatch):
    """Nobody can say if the turn was admitted, so the sandbox manager is not told that it was."""
    _virtual_clock(monkeypatch)
    order = []

    def configure(control, supervisor, _finish):
        def unanswered(name):
            def call(*_args, **_kwargs):
                order.append(name)
                raise _status_error(504)

            return call

        control.admit_chat_turn.side_effect = unanswered("admit")
        control.abandon_chat_sandbox.side_effect = unanswered("report")
        supervisor.abandon_shared.side_effect = lambda *_args, **_kwargs: order.append("release")

    _result, _control, supervisor, _finish = _cut_short(monkeypatch, configure=configure)

    assert (order[0], order[-2:], order.count("release")) == ("admit", ["report", "release"], 1)
    released = supervisor.abandon_shared.call_args.kwargs
    assert released["lost"] is False
    assert "interrupted_job_id" not in released


def test_a_stop_during_an_unheard_admission_keeps_the_chat(monkeypatch):
    _virtual_clock(monkeypatch)

    class _Stopped:
        lease_lost = False
        ttl = 30.0
        asked = False

        @property
        def cancel_requested(self) -> bool:
            return self.asked

    heart = _Stopped()

    def configure(control, _supervisor, _finish):
        def unanswered(**_kwargs):
            heart.asked = True
            raise _status_error(504)

        control.admit_chat_turn.side_effect = unanswered

    _result, control, _supervisor, finish = _cut_short(
        monkeypatch, configure=configure, heart=heart
    )

    sent = control.abandon_chat_sandbox.call_args.kwargs
    assert (sent["lost"], sent["interrupted"]) == (False, True)
    assert sent["detail"] == MESSAGE_NOT_SENT_GUIDANCE
    assert finish.call_args.args[0] == "cancelled"


def test_a_chat_whose_container_is_gone_is_not_said_to_go_on(monkeypatch):
    _result, control, _supervisor, _finish = _unheard_admission(
        monkeypatch, status=504, admitted=True, found=None
    )

    sent = control.abandon_chat_sandbox.call_args.kwargs
    assert sent["lost"] is False
    assert "interrupted" not in sent
