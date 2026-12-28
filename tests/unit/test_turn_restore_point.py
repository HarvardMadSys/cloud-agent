"""A turn asks for the saved state of its files before its prompt, and never fails for it."""

from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any

import pytest
from tests.unit.test_agent_runner import _LEASE_TTL_S, _run_shared_boundary_case

from cloud_agent.api import _job_views
from cloud_agent.schemas.workers import WorkerSandboxAdmissionRequest
from cloud_agent_host.control_plane_client import ControlPlane
from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.turn.restore_point import RestorePoint

_DONE = {"kind": "result", "status": "completed"}
_ANSWER = {"point": "0123456789abcdef", "reason": None}


@pytest.fixture
def run(monkeypatch: pytest.MonkeyPatch):
    """Run one follow-up turn whose sandbox manager answers the request with ``answer``."""

    def turn(
        answer: Any,
        *,
        points: int = 20,
        heart: Any = None,
        reserved: dict[str, Any] | None = None,
        **case: Any,
    ) -> SimpleNamespace:
        monkeypatch.setenv("AGENT_RESTORE_POINTS_PER_SANDBOX", str(points))

        def configure(control: Any, supervisor: Any, _finish: Any) -> None:
            supervisor.restore_point.side_effect = answer
            reserve = control.reserve_chat_sandbox.side_effect
            control.reserve_chat_sandbox.side_effect = lambda seed: {
                **reserve(seed),
                **(reserved or {}),
            }

        result, control, supervisor, _finish = _run_shared_boundary_case(
            monkeypatch, 0, _DONE, "claude-code", configure=configure, heart=heart, **case
        )
        return SimpleNamespace(result=result, control=control, supervisor=supervisor)

    return turn


def _admitted_with(turn: SimpleNamespace) -> RestorePoint | None:
    return turn.control.admit_chat_turn.call_args.kwargs["restore_point"]


def test_the_point_is_recorded_with_the_prompts_admission(run) -> None:
    turn = run([_ANSWER])
    turn.supervisor.restore_point.assert_called_once_with(
        "athr_1",
        token="lease",
        changed=False,
        most_points=20,
        asked_until=0,
        unanswered=False,
    )
    assert _admitted_with(turn) == RestorePoint("0123456789abcdef", None)


def test_the_last_restore_goes_with_it(run) -> None:
    restore = {"id": "r1", "before": "fedcba9876543210"}
    assert _admitted_with(run([{**_ANSWER, "restores": [restore]}])).restores == [restore]


def test_the_host_learns_which_restores_came_before_the_run(run) -> None:
    heard = {"since": 1, "until": 7}
    reserved = {"restores_asked_until": 7, "restores_unanswered": True}
    turn = run([{**_ANSWER, "heard": heard}], reserved=reserved)
    asked = turn.supervisor.restore_point.call_args.kwargs
    assert (asked["asked_until"], asked["unanswered"]) == (7, True)
    assert _admitted_with(turn).heard == heard


def test_the_control_plane_gets_what_it_knows_by_these_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[dict[str, Any]] = []
    control = ControlPlane("http://control", "credential")
    monkeypatch.setattr(control, "_post", lambda _path, body, **_: sent.append(body))
    control.admit_chat_turn(
        sandbox_generation=1,
        activation_generation=1,
        residency_generation=1,
        restore_point=RestorePoint(
            None, "other_run", [{"id": "r1", "before": None}], {"since": 1, "until": 7}
        ),
    )
    admission = WorkerSandboxAdmissionRequest.model_validate(sent[0])
    assert admission.files_point_reason == "other_run"
    assert [restore.id for restore in admission.files_restores] == ["r1"]
    assert admission.files_restores_heard.model_dump() == {"since": 1, "until": 7}


def test_nothing_is_asked_where_an_admin_has_points_off(run) -> None:
    turn = run([_ANSWER], points=0)
    turn.supervisor.restore_point.assert_not_called()
    assert _admitted_with(turn) is None
    assert turn.result == 0


@pytest.mark.parametrize("failure", [SandboxManagerError(503, "away"), RuntimeError("a bug")])
def test_a_request_that_fails_leaves_the_turn_without_a_point(run, failure: Exception) -> None:
    turn = run(failure)
    assert turn.result == 0
    assert _admitted_with(turn) == RestorePoint(None, "failed")


def test_a_stop_is_not_held_up_by_a_point_that_takes_long(run) -> None:
    heart = SimpleNamespace(cancel_requested=False, lease_lost=False, ttl=_LEASE_TTL_S)
    never = threading.Event()

    def slow(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        heart.cancel_requested = True
        never.wait(20)
        return _ANSWER

    try:
        turn = run(slow, heart=heart)
        turn.control.admit_chat_turn.assert_not_called()
    finally:
        never.set()


@pytest.mark.parametrize(
    ("point", "reason", "seen"),
    [
        (None, None, (None, None)),
        ("0123456789abcdef", None, (True, None)),
        (None, "other_run", (False, "other_run")),
        (None, "too_large", (False, "too_large")),
        # What an owner can do nothing about, or a newer host's code.
        (None, "busy", (False, "failed")),
        (None, "no_space", (False, "failed")),
    ],
)
def test_an_owner_reads_whether_the_files_were_saved_and_why_not(
    point: str | None, reason: str | None, seen: tuple[bool | None, str | None]
) -> None:
    job = {"files_point": point, "files_point_reason": reason}
    assert (_job_views._files_saved(job), _job_views._files_not_saved(job)) == seen


def test_a_host_without_a_thread_to_spare_still_runs_the_turn(
    run, monkeypatch: pytest.MonkeyPatch
) -> None:
    start = threading.Thread.start

    def refuse(thread: threading.Thread) -> None:
        if thread.name == "turn-restore-point":
            raise RuntimeError("can't start new thread")
        start(thread)

    monkeypatch.setattr(threading.Thread, "start", refuse)
    turn = run([_ANSWER])
    assert turn.result == 0
    assert _admitted_with(turn) == RestorePoint(None, "failed")
