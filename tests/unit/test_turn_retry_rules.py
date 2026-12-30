"""What becomes of a turn that could not start, by its reason and by what came before.

Each case runs against a control plane of this release, which decides, and against one of the release
before, which does not know the question and leaves the decision to the host.
"""

from __future__ import annotations

from dataclasses import replace
from itertools import product
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock

import httpx
import pytest
from tests.support.record_plane import client_of
from tests.support.runner_fakes import decide_retries, lease_heart, tries_of
from tests.unit.test_agent_runner import (
    _JOB,
    _run_shared_boundary_case,
    _virtual_clock,
)

from cloud_agent.domain.turn_endings import fails_instead, wait_before_retry
from cloud_agent.schemas.workers import WorkerStartFailedRequest, WorkerStartFailedResponse
from cloud_agent_host.claimed_job import LeaseLost
from cloud_agent_host.container.sandbox import ContainerBackend, SandboxError
from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.turn import earlier_retry_rules, run_failure, shared_live_attempt, turn_child
from cloud_agent_host.turn.startup_requests import HandBack, NextTry, ask_next_try, release_to_queue

if TYPE_CHECKING:
    from collections.abc import Callable
    from types import SimpleNamespace

    from cloud_agent_host.claimed_job import ClaimedJob

    type _ControlPlane = Callable[[Mock, ClaimedJob], None]

_WHY = "why the turn could not start"
#: How long no host claims a turn that its host releases without a word about it, in seconds, as
#: every control plane has it.
_USUAL_WAIT_S = 30


def _tried(attempt_no: int, *, unserved: int = 0, unserved_s: float = 0.0) -> ClaimedJob:
    """A turn with what its claim says of the attempts so far."""
    return replace(_JOB, attempt_no=attempt_no, unserved_attempts=unserved, unserved_s=unserved_s)


def _release_before(control: Mock, _job: ClaimedJob) -> None:
    request = httpx.Request("POST", "https://control.internal/start-failed")
    answer = httpx.Response(404, json={"detail": "Not Found"}, request=request)
    refused = httpx.HTTPStatusError("404", request=request, response=answer)
    control.start_failed.side_effect = refused


_CONTROL_PLANES = pytest.mark.parametrize(
    "control_plane",
    [pytest.param(decide_retries, id="new"), pytest.param(_release_before, id="earlier")],
)


def _outcome(control: Mock, finish: Mock, job: ClaimedJob) -> tuple[str, Any]:
    """``("queued", seconds)`` until the next claim, or the state and the detail it ends in."""
    if not control.release_turn.called:
        return finish.call_args.args[:2]
    finish.assert_not_called()
    [released] = control.release_turn.call_args_list
    [reason] = released.args
    if isinstance(control.start_failed.side_effect, httpx.HTTPStatusError):
        return "queued", released.kwargs.get("retry_after_s", _USUAL_WAIT_S)
    assert released.kwargs == {}, "the control plane was asked to wait otherwise"
    return "queued", wait_before_retry(reason, tries_of(job))


def _run_attempt(
    monkeypatch: pytest.MonkeyPatch,
    control_plane: _ControlPlane,
    error: Exception,
    job: ClaimedJob,
    *,
    reserved: bool = True,
    heart: SimpleNamespace | None = None,
) -> tuple[int, Mock, Mock]:
    """Run an attempt that ``error`` ends before its prompt, once it has its sandbox or before.

    Returns its exit status, its control plane and the finish that it was given.
    """

    def configure(control: Any, supervisor: Any, _finish: Any) -> None:
        control_plane(control, job)
        supervisor.ready.return_value = False
        if reserved:
            monkeypatch.setattr(
                shared_live_attempt, "_resident_base_ready", Mock(side_effect=error)
            )
        else:
            control.reserve_chat_sandbox.side_effect = error

    changes = {
        name: getattr(job, name) for name in ("attempt_no", "unserved_attempts", "unserved_s")
    }
    result, control, _supervisor, finish = _run_shared_boundary_case(
        monkeypatch, 0, None, "claude-code", configure=configure, job_changes=changes, heart=heart
    )
    return result, control, finish


def _attempt(
    monkeypatch: pytest.MonkeyPatch,
    control_plane: _ControlPlane,
    error: Exception,
    job: ClaimedJob,
    *,
    reserved: bool = True,
) -> tuple[str, Any]:
    """What becomes of a turn whose attempt ``error`` ends before its prompt."""
    _result, control, finish = _run_attempt(
        monkeypatch, control_plane, error, job, reserved=reserved
    )
    return _outcome(control, finish, job)


def _run_child(
    monkeypatch: pytest.MonkeyPatch,
    control_plane: _ControlPlane,
    job: ClaimedJob,
    *,
    heart: SimpleNamespace | None = None,
) -> tuple[int, Mock]:
    """Run a turn whose host cannot read the sandbox image, before the attempt begins.

    Returns the child's exit status and its control plane.
    """
    backend = ContainerBackend(image="img")
    monkeypatch.setattr(backend, "version_stamp", Mock(side_effect=SandboxError("no Docker")))
    control = Mock(cancel_requested=False, admission_asked=False)
    control_plane(control, job)
    monkeypatch.setattr(turn_child, "ControlPlane", Mock(return_value=control))
    heart = heart or lease_heart()
    heart.start, heart.stop = Mock(), Mock()
    monkeypatch.setattr(turn_child, "Heartbeater", Mock(return_value=heart))
    manager = Mock(**{"ready.return_value": False})
    monkeypatch.setattr(turn_child, "sandbox_manager_from_env", Mock(return_value=manager))
    result = turn_child.run_turn(
        job, base_url="http://control", worker_id="runner-1", backend=backend, host="host-a"
    )
    return result, control


def _child(
    monkeypatch: pytest.MonkeyPatch, control_plane: _ControlPlane, job: ClaimedJob
) -> tuple[str, Any]:
    """What becomes of a turn whose host cannot read the sandbox image."""
    _result, control = _run_child(monkeypatch, control_plane, job)
    return _outcome(control, control.finish, job)


#: For each reason, whether the attempts 1 to 6 of a turn go back to the queue (``q``) or fail
#: (``f``). Attempts whose sandbox manager was away are not counted.
_BY_ATTEMPT = {
    "control_plane_unavailable": "qqffff",
    "sandbox_manager_timeout": "qqffff",
    "sandbox_stopped": "qqffff",
    "sandbox_out_of_processes": "qqqqff",
    "sandbox_busy": "qqqqqq",
    "sandbox_disk_full": "qqqqqq",
    "sandbox_restore_failed": "qqqqqq",
    "sandbox_checkpoint_invalid": "qqqqqq",
    "source_stopped": "qqqqqq",
    "a_reason_of_another_release": "qqqqqq",
}
_ATTEMPTS = [
    pytest.param(reason, number, goes_back == "q", id=f"{reason}-{number}")
    for reason, by_attempt in _BY_ATTEMPT.items()
    for number, goes_back in enumerate(by_attempt, start=1)
]


@_CONTROL_PLANES
@pytest.mark.parametrize("unserved", [0, 2])
@pytest.mark.parametrize("reserved", [True, False])
@pytest.mark.parametrize(("reason", "number", "goes_back"), _ATTEMPTS)
def test_how_often_a_turn_is_tried_again(
    monkeypatch: pytest.MonkeyPatch,
    control_plane: _ControlPlane,
    reason: str,
    number: int,
    goes_back: bool,
    reserved: bool,
    unserved: int,
) -> None:
    job = _tried(number + unserved, unserved=unserved, unserved_s=1000.0)

    outcome = _attempt(monkeypatch, control_plane, HandBack(reason, _WHY), job, reserved=reserved)

    assert outcome == (("queued", _USUAL_WAIT_S) if goes_back else ("failed", _WHY))


_AWAY = SandboxManagerError(503, "sandbox manager is unavailable")
_AWAY.__cause__ = httpx.ConnectError("connection refused")


#: By how often a turn went back before, and for how long: the seconds until it is tried again,
#: or ``None`` if it fails.
_AWAY_SO_FAR = [
    (0, 0.0, 30),
    (1, 30.0, 60),
    (2, 95.0, 120),
    (3, 220.0, 240),
    (4, 899.9, 240),
    (300, 899.9, 240),
    (1, 900.0, None),
    (5, 4000.0, None),
]


@_CONTROL_PLANES
@pytest.mark.parametrize(("before", "since_s", "wait_s"), _AWAY_SO_FAR)
@pytest.mark.parametrize(
    ("run", "fails_with"),
    [
        pytest.param(
            lambda monkeypatch, plane, job: _attempt(monkeypatch, plane, _AWAY, job),
            run_failure.SERVER_AWAY,
            id="attempt",
        ),
        pytest.param(_child, "attempt dispatch failed (SandboxError)", id="before-the-attempt"),
    ],
)
def test_how_long_a_turn_waits_for_its_sandbox_manager(
    monkeypatch: pytest.MonkeyPatch,
    control_plane: _ControlPlane,
    run: Callable[..., tuple[str, Any]],
    fails_with: str,
    before: int,
    since_s: float,
    wait_s: float | None,
) -> None:
    """The number of the attempt does not matter."""
    job = _tried(before + 7, unserved=before, unserved_s=since_s)

    outcome = run(monkeypatch, control_plane, job)

    assert outcome == (("failed", fails_with) if wait_s is None else ("queued", wait_s))


def test_the_rules_kept_for_an_earlier_control_plane_are_the_same() -> None:
    reasons = [*_BY_ATTEMPT, "sandbox_manager_unavailable", "launch_failed"]
    for reason, number, unserved, unserved_s in product(
        reasons, range(1, 9), range(5), (0.0, 899.9, 900.0)
    ):
        job = _tried(number + unserved, unserved=unserved, unserved_s=unserved_s)
        tries = tries_of(job)
        assert earlier_retry_rules.goes_back(reason, job) is not fails_instead(reason, tries)
        asked = earlier_retry_rules.wait_s(reason, job)
        assert (asked or _USUAL_WAIT_S) == wait_before_retry(reason, tries)


# ── the request ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("goes_back", [True, False])
def test_the_control_plane_decides_for_a_runner(goes_back: bool) -> None:
    """Whatever the rules of the release before say: this would be the last attempt by them."""
    seen: list[tuple[str, WorkerStartFailedRequest]] = []

    def endpoint(request: httpx.Request) -> httpx.Response:
        asked = WorkerStartFailedRequest.model_validate_json(request.content)
        seen.append((request.url.path, asked))
        answer = WorkerStartFailedResponse(goes_back=goes_back)
        return httpx.Response(200, json=answer.model_dump())

    control = client_of(endpoint)
    decided = ask_next_try(control, _tried(3), "sandbox_stopped", heart=lease_heart())

    assert decided == NextTry("sandbox_stopped", goes_back)
    path = f"/v1/agent/worker/jobs/{_JOB.job_id}/start-failed"
    assert seen == [(path, WorkerStartFailedRequest(reason="sandbox_stopped"))]


def test_a_control_plane_of_the_release_before_leaves_the_decision_to_the_host() -> None:
    """It is asked once, and hears of the wait what a runner of its own release says."""
    seen: list[tuple[str, bytes]] = []

    def endpoint(request: httpx.Request) -> httpx.Response:
        path = request.url.path.rsplit("/", 1)[1]
        seen.append((path, request.content))
        if path == "start-failed":
            return httpx.Response(404, json={"detail": "Not Found"})
        return httpx.Response(200, json={"ok": True})

    control, heart = client_of(endpoint), lease_heart()
    job = _tried(4, unserved=2, unserved_s=100.0)
    for reason in ("sandbox_manager_unavailable", "sandbox_stopped"):
        next_try = ask_next_try(control, job, reason, heart=heart)
        assert next_try.goes_back
        assert release_to_queue(control, job, next_try, heart=heart)

    assert seen == [
        ("start-failed", b'{"reason":"sandbox_manager_unavailable"}'),
        ("release", b'{"reason":"sandbox_manager_unavailable","retry_after_seconds":120.0}'),
        ("start-failed", b'{"reason":"sandbox_stopped"}'),
        ("release", b'{"reason":"sandbox_stopped"}'),
    ]


def test_a_control_plane_that_restarts_is_asked_again(monkeypatch: pytest.MonkeyPatch) -> None:
    _virtual_clock(monkeypatch)
    control = Mock()
    away = httpx.ConnectError("connection refused")
    control.start_failed.side_effect = [away, away, False]

    decided = ask_next_try(control, _tried(1), "sandbox_stopped", heart=lease_heart())

    assert decided == NextTry("sandbox_stopped", goes_back=False)


@pytest.mark.parametrize(
    "unanswered",
    [httpx.ConnectError("connection refused"), KeyError("goes_back")],
)
def test_without_a_decision_the_turn_goes_on_as_before(
    monkeypatch: pytest.MonkeyPatch, unanswered: Exception
) -> None:
    _virtual_clock(monkeypatch)
    control = Mock()
    control.start_failed.side_effect = unanswered

    for number, goes_back in ((2, True), (3, False)):
        decided = ask_next_try(control, _tried(number), "sandbox_stopped", heart=lease_heart())
        assert decided == NextTry("sandbox_stopped", goes_back)


@pytest.mark.parametrize("ends_in", ["sandbox", "reservation", "child"])
@pytest.mark.parametrize("attempt_no", [1, 3])
@pytest.mark.parametrize("answered", [True, False], ids=["refused", "unanswered"])
def test_an_attempt_that_lost_its_lease_neither_releases_nor_fails_the_turn(
    monkeypatch: pytest.MonkeyPatch, ends_in: str, attempt_no: int, answered: bool
) -> None:
    """It hears so from the answer, or from its heartbeat while the question is repeated."""
    _virtual_clock(monkeypatch)
    heart, job = lease_heart(), _tried(attempt_no)

    def asked(_reason: str) -> bool:
        if answered:
            raise LeaseLost("lease_lost")
        heart.lease_lost = True
        raise httpx.ConnectError("connection refused")

    def lost(control: Mock, _job: ClaimedJob) -> None:
        control.start_failed.side_effect = asked

    if ends_in == "child":
        result, control = _run_child(monkeypatch, lost, job, heart=heart)
        finish = control.finish
    else:
        error, reserved = HandBack("control_plane_unavailable", _WHY), ends_in == "sandbox"
        result, control, finish = _run_attempt(
            monkeypatch, lost, error, job, reserved=reserved, heart=heart
        )

    assert result == 3
    control.start_failed.assert_called_once()
    control.release_turn.assert_not_called()
    finish.assert_not_called()


def test_a_stop_ends_the_wait_for_the_decision(monkeypatch: pytest.MonkeyPatch) -> None:
    """What follows ends the turn as cancelled."""
    _virtual_clock(monkeypatch)
    heart, control = lease_heart(), Mock()

    def stopped(_reason: str) -> bool:
        heart.cancel_requested = True
        raise httpx.ConnectError("connection refused")

    control.start_failed.side_effect = stopped

    assert ask_next_try(control, _tried(1), "sandbox_stopped", heart=heart).goes_back
    control.start_failed.assert_called_once()
