"""What becomes of a turn that could not start, by its reason and by what came before."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock

import httpx
import pytest
from tests.support.runner_fakes import lease_heart
from tests.unit.test_agent_runner import _JOB, _run_shared_boundary_case

from cloud_agent_host.container.sandbox import ContainerBackend, SandboxError
from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.turn import run_failure, shared_live_attempt, turn_child
from cloud_agent_host.turn.startup_requests import HandBack

if TYPE_CHECKING:
    from collections.abc import Callable

_WHY = "why the turn could not start"
#: How long no host claims a turn that a runner hands back without a word about it, in seconds.
_USUAL_WAIT_S = 30


@dataclass(frozen=True)
class _Tries:
    """What a claim says of the turn's earlier attempts."""

    attempt_no: int = 1
    unserved_attempts: int = 0
    unserved_s: float = 0.0

    @property
    def job(self) -> dict[str, Any]:
        return {
            "attempt_no": self.attempt_no,
            "unserved_attempts": self.unserved_attempts,
            "unserved_s": self.unserved_s,
        }


def _outcome(control: Mock, finish: Mock) -> tuple[str, Any]:
    """``("queued", seconds)`` until the next claim, or the state and the detail it ends in."""
    if control.release_turn.called:
        finish.assert_not_called()
        [(_reason, wait)] = [(*c.args, c.kwargs) for c in control.release_turn.call_args_list]
        return "queued", wait.get("retry_after_s", _USUAL_WAIT_S)
    return finish.call_args.args[:2]


def _attempt(
    monkeypatch: pytest.MonkeyPatch, error: Exception, tries: _Tries, *, reserved: bool = True
) -> tuple[str, Any]:
    """Run an attempt that ``error`` ends before its prompt, once it has its sandbox or before."""

    def configure(control: Any, supervisor: Any, _finish: Any) -> None:
        supervisor.ready.return_value = False
        if reserved:
            monkeypatch.setattr(
                shared_live_attempt, "_resident_base_ready", Mock(side_effect=error)
            )
        else:
            control.reserve_chat_sandbox.side_effect = error

    _result, control, _supervisor, finish = _run_shared_boundary_case(
        monkeypatch, 0, None, "claude-code", configure=configure, job_changes=tries.job
    )
    return _outcome(control, finish)


def _child(monkeypatch: pytest.MonkeyPatch, tries: _Tries) -> tuple[str, Any]:
    """Run a turn whose host cannot read the sandbox image, before the attempt begins."""
    backend = ContainerBackend(image="img")
    monkeypatch.setattr(backend, "version_stamp", Mock(side_effect=SandboxError("no Docker")))
    control = Mock(cancel_requested=False, admission_asked=False)
    monkeypatch.setattr(turn_child, "ControlPlane", Mock(return_value=control))
    heart = lease_heart(start=Mock(), stop=Mock())
    monkeypatch.setattr(turn_child, "Heartbeater", Mock(return_value=heart))
    manager = Mock(**{"ready.return_value": False})
    monkeypatch.setattr(turn_child, "sandbox_manager_from_env", Mock(return_value=manager))
    turn_child.run_turn(
        replace(_JOB, **tries.job),
        base_url="http://control",
        worker_id="runner-1",
        backend=backend,
        host="host-a",
    )
    return _outcome(control, control.finish)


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


@pytest.mark.parametrize("unserved", [0, 2])
@pytest.mark.parametrize("reserved", [True, False])
@pytest.mark.parametrize(("reason", "number", "goes_back"), _ATTEMPTS)
def test_how_often_a_turn_is_tried_again(
    monkeypatch: pytest.MonkeyPatch,
    reason: str,
    number: int,
    goes_back: bool,
    reserved: bool,
    unserved: int,
) -> None:
    tries = _Tries(number + unserved, unserved_attempts=unserved, unserved_s=1000.0)

    outcome = _attempt(monkeypatch, HandBack(reason, _WHY), tries, reserved=reserved)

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


@pytest.mark.parametrize(("before", "since_s", "wait_s"), _AWAY_SO_FAR)
@pytest.mark.parametrize(
    ("run", "fails_with"),
    [
        pytest.param(
            lambda monkeypatch, tries: _attempt(monkeypatch, _AWAY, tries),
            run_failure.SERVER_AWAY,
            id="attempt",
        ),
        pytest.param(_child, "attempt dispatch failed (SandboxError)", id="before-the-attempt"),
    ],
)
def test_how_long_a_turn_waits_for_its_sandbox_manager(
    monkeypatch: pytest.MonkeyPatch,
    run: Callable[[pytest.MonkeyPatch, _Tries], tuple[str, Any]],
    fails_with: str,
    before: int,
    since_s: float,
    wait_s: float | None,
) -> None:
    """The number of the attempt does not matter."""
    tries = _Tries(before + 7, unserved_attempts=before, unserved_s=since_s)

    outcome = run(monkeypatch, tries)

    assert outcome == (("failed", fails_with) if wait_s is None else ("queued", wait_s))
