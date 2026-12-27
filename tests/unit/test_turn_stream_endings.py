"""How one relayed turn ends: which frame, silence or broken stream decides its outcome."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from tests.unit.test_agent_runner import _JOB, _Control, _Supervisor

from cloud_agent_host.control_plane_client import ControlPlane
from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.turn import turn_stream
from cloud_agent_host.turn.run_failure import SANDBOX_FAILED
from cloud_agent_shared import operation_profiling
from cloud_agent_shared.subscriptions import SIGN_IN_REQUIRED

_COMPLETED = {"kind": "result", "status": "completed", "exit_code": 0}
_FAILED_CALL = {
    "kind": "event",
    "event_type": "tool_result",
    "payload": {"tool_use_id": "t1", "is_error": True, "content": "denied"},
}


def _relay(frames: Any, *, control: Any = None, timeout_s: float = 30, **options: Any) -> Any:
    supervisor = _Supervisor(frames)
    try:
        return turn_stream._stream_shared_agent_turn(
            supervisor=supervisor,
            job=_JOB,
            control=control or _Control(),
            heart=SimpleNamespace(cancel_requested=False, lease_lost=False),
            lease_token="lease",
            timeout_s=timeout_s,
            **options,
        )
    finally:
        assert supervisor.stream.closed is True


def test_an_interrupted_turn_that_never_answers_is_given_up_after_the_drain(monkeypatch):
    """No frame comes after the timeout's interrupt: the turn ends as timed out, with no result."""
    monkeypatch.setattr(turn_stream, "_SHARED_TURN_INTERRUPT_DRAIN_S", -1.0)
    control = _Control()

    outcome = _relay([_COMPLETED], control=control, timeout_s=-1.0)

    assert tuple(outcome) == (124, "", [], None, None)
    assert control.events == [
        ("lifecycle", {"phase": "turn_started"}),
        ("error", {"text": "agent exceeded -1s"}),
    ]


def test_a_stream_that_breaks_after_its_result_keeps_the_result():
    def frames():
        yield _COMPLETED
        raise RuntimeError("connection reset")

    assert tuple(_relay(frames())) == (0, "", [], _COMPLETED, None)


def test_a_transport_error_after_the_result_keeps_the_result():
    control = _Control()

    outcome = _relay(
        [_FAILED_CALL, _COMPLETED, {"kind": "client_error", "detail": "reset"}], control=control
    )

    assert tuple(outcome) == (0, "", ["denied"], _COMPLETED, None)
    # The turn still ends as its result says, its failed calls counted.
    assert control.events[-1] == ("error", {"detail": "1 tool call failed", "first": "denied"})


@pytest.mark.parametrize(
    ("frames", "detail"),
    [
        ([{"kind": "client_error", "detail": "connection reset"}], "connection reset"),
        ([{"kind": "client_error"}], "shared turn failed"),
        ([{"kind": "surprise"}], "shared turn returned an unknown frame"),
        ([{"kind": None}], "shared turn returned an unknown frame"),
        ([_COMPLETED, {"kind": "surprise"}], "shared turn returned an unknown frame"),
        ([], "shared turn ended without a result"),
    ],
)
def test_a_stream_that_proves_no_ending_fails_the_turn(frames, detail):
    with pytest.raises(SandboxManagerError, match=detail) as caught:
        _relay(frames)

    assert caught.value.status_code == 502


def test_a_sandbox_failure_ends_the_turn_without_counting_its_failed_calls():
    control = _Control()
    error = {"kind": "error"}

    outcome = _relay([_FAILED_CALL, error, _COMPLETED], control=control)

    assert outcome[0] == 1
    assert tuple(outcome)[1:] == ("", ["denied"], error, SANDBOX_FAILED)
    assert [kind for kind, _payload in control.events] == ["lifecycle", "tool_result"]


@pytest.mark.parametrize(
    ("written_for_the_owner", "reported"),
    [
        (True, "sandbox failed: docker: no such container"),
        (False, SANDBOX_FAILED),
        (None, SANDBOX_FAILED),
        ("yes", SANDBOX_FAILED),
    ],
)
def test_only_a_reason_written_for_the_owner_is_quoted(caplog, written_for_the_owner, reported):
    error = {"kind": "error", "detail": "docker: no such container"}
    if written_for_the_owner is not None:
        error["owner_readable"] = written_for_the_owner

    outcome = _relay([error], control=_Control())

    assert (outcome.tail, outcome.reported_failure) == ("", reported)
    logged = [r for r in caplog.records if getattr(r, "event", None) == "run_failure_cause"]
    assert [r.getMessage().partition("turn_error: ")[2] for r in logged] == (
        [] if written_for_the_owner is True else ["'docker: no such container'"]
    )


@pytest.mark.parametrize(
    ("text", "reported"),
    [
        ("429 rate limited", "agent reported an error: 429 rate limited"),
        # The bridge said this, not the agent, so the reason is not the agent's.
        ("agent server failed: timed out", "agent server failed: timed out"),
        # Nor is this, which Admin counts as a missing sign-in.
        (f"Sign in. ({SIGN_IN_REQUIRED})", f"Sign in. ({SIGN_IN_REQUIRED})"),
    ],
)
def test_a_failed_turn_is_explained_by_whoever_reported_the_error(text, reported):
    error = {"kind": "event", "event_type": "error", "payload": {"text": text}}

    outcome = _relay([error, {"kind": "result", "status": "failed"}], control=_Control())

    assert outcome.reported_failure == reported


@pytest.mark.parametrize(
    ("result", "code"),
    [
        ({"kind": "result", "status": "failed", "exit_code": 0}, 1),
        ({"kind": "result", "status": "failed", "exit_code": 7}, 7),
        ({"kind": "result"}, 1),
        ({"kind": "result", "status": "cancelled", "exit_code": 0}, 130),
    ],
)
def test_a_result_that_is_not_completed_never_ends_the_turn_with_success(result, code):
    control = _Control()

    assert tuple(_relay([result], control=control)) == (code, "", [], result, None)
    assert control.events == [("lifecycle", {"phase": "turn_started"})]


def test_a_checkpoint_that_is_no_report_is_dropped():
    class _Reporting(_Control):
        def report_turn_resources(self, payload):
            raise AssertionError(f"reported {payload}")

    outcome = _relay(
        [{"kind": "resource_checkpoint", "turn_resources": {"schema_version": 1}}, _COMPLETED],
        control=_Reporting(),
    )

    assert outcome[0] == 0


def test_the_startup_sample_is_handed_over_before_the_turn_is_relayed(monkeypatch):
    control = _Control()
    measurement = object()
    steps: list[Any] = []
    monkeypatch.setattr(
        operation_profiling,
        "finish",
        lambda finished, *, outcome: steps.append((finished, outcome, list(control.events))),
    )

    _relay(
        [_COMPLETED],
        control=control,
        measurement=measurement,
        on_frozen=lambda frozen: steps.append((frozen, "frozen", list(control.events))),
    )

    assert steps == [(measurement, "dispatched", []), (measurement, "frozen", [])]


def test_a_running_turns_checkpoint_waits_two_seconds_at_most_for_the_control_plane():
    """The relay reads nothing while it posts one, and the client's own timeout is 30 seconds."""
    timeouts: list[dict[str, float]] = []

    def stalled(request: httpx.Request) -> httpx.Response:
        timeouts.append(request.extensions["timeout"])
        raise httpx.ReadTimeout("no answer", request=request)

    control = ControlPlane("https://control.test", "test-token")
    control.close()
    control.job_id = "ajob_1"
    control._client = httpx.Client(timeout=30, transport=httpx.MockTransport(stalled))

    class _Reporting(_Control):
        report_turn_resources = staticmethod(control.report_turn_resources)

    checkpoint = {
        **dict.fromkeys(turn_stream._TURN_RESOURCES_KEYS),
        "schema_version": 1,
        "measurement_id": "m-1",
        "state": "collecting",
        "report_seq": 1,
    }
    try:
        outcome = _relay(
            [{"kind": "resource_checkpoint", "turn_resources": checkpoint}, _COMPLETED],
            control=_Reporting(),
        )
        control.report_turn_resources({**checkpoint, "state": "final"})
    finally:
        control.close()

    assert outcome[0] == 0
    during, final = timeouts
    assert set(during.values()) == {2.0}
    # The final report is not optional, and no output waits behind it.
    assert set(final.values()) == {30}
