"""A turn that starts while the control plane is away waits for it, or goes back to the queue."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from tests.support.owners import residency_connection
from tests.support.record_plane import client_of
from tests.support.runner_fakes import LAST_UNANSWERED_ATTEMPT
from tests.unit.test_agent_runner import (
    _JOB,
    _LEASE_TTL_S,
    _probe_then_replace,
    _run_shared_boundary_case,
    _status_error,
    _virtual_clock,
)

from cloud_agent_host.claimed_job import LeaseLost

if TYPE_CHECKING:
    from collections.abc import Callable

_DONE = {"kind": "result", "status": "completed"}
_RESIDENCY = {
    "credential": "residency-credential",
    "generation": 11,
    "model": _JOB.model,
    **residency_connection("claude-code"),
}

#: The requests a turn makes before its prompt, and the client call that makes each.
_BEFORE_ADMISSION = {
    "sandbox/reserve": "reserve_chat_sandbox",
    "sandbox/running": "mark_chat_sandbox_running",
    "terminals/suspend": "suspend_terminals",
    "attachments": "list_attachments",
    "attachments/5": "read_attachment",
    "terminals/resume": "resume_terminals",
    "sandbox/residency": "establish_shared_residency",
    "sandbox/process": "record_chat_process",
}
_REQUESTS = {
    **_BEFORE_ADMISSION,
    "sandbox/admit": "admit_chat_turn",
    "sandbox/settle": "settle_chat_sandbox",
}


class _Plane:
    """A control plane on a mock wire; ``away`` says which requests it leaves unanswered."""

    def __init__(self, away: Callable[[str], httpx.Response | None]) -> None:
        self.asked: list[str] = []
        self._away = away

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.split(f"/{_JOB.job_id}/")[1]
        self.asked.append(path)
        refused = self._away(path)
        if refused is not None:
            return refused
        body = json.loads(request.content or b"{}")
        answers: dict[str, dict[str, Any]] = {
            "sandbox/reserve": {
                **body,
                "thread_id": _JOB.thread_id,
                "generation": 1,
                "activation_generation": 3,
                "last_settled_job_id": "ajob_previous",
                "native_session_id": "native-existing",
                "resident_slot_id": 0,
            },
            "sandbox/running": {"residency_generation": 11},
            "sandbox/residency": _RESIDENCY,
            "attachments": {"attachments": [{"id": 5, "path": "a.txt", "size_bytes": 2}]},
            "attachments/5": {"path": "a.txt", "content_base64": "aGk="},
        }
        return httpx.Response(200, json=answers.get(path, {}))


def _heart() -> SimpleNamespace:
    return SimpleNamespace(cancel_requested=False, lease_lost=False, ttl=_LEASE_TTL_S)


@pytest.fixture
def start(monkeypatch, tmp_path):
    """Run one follow-up turn that makes the request ``path`` through the real client."""
    monkeypatch.setenv("AGENT_UPLOAD_RECEIPT_DIR", str(tmp_path))

    def run(path: str, plane: _Plane, *, heart=None, attempt_no=1, **changes) -> SimpleNamespace:
        real = client_of(plane)

        def configure(control, supervisor, _finish):
            if path == "sandbox/residency":
                _probe_then_replace(control, supervisor, residency=_RESIDENCY)
            for name in (*_REQUESTS.values(), "append_event", "flush", "abandon_chat_sandbox"):
                getattr(control, name).side_effect = getattr(real, name)
            control.release_turn.side_effect = real.release_turn

        attachments = {"thread_attachment_count": 1} if path.startswith("attachments") else {}
        try:
            result, control, supervisor, finish = _run_shared_boundary_case(
                monkeypatch,
                0,
                _DONE,
                "claude-code",
                configure=configure,
                heart=heart or _heart(),
                job_changes={"attempt_no": attempt_no, **attachments, **changes},
            )
        finally:
            real.close()
        return SimpleNamespace(
            result=result, control=control, supervisor=supervisor, finish=finish, asked=plane.asked
        )

    return run


def _unanswered(path: str) -> _Plane:
    """A control plane that answers everything but ``path``."""
    return _Plane(lambda asked: httpx.Response(503) if asked == path else None)


# ── a restart the turn waits out ───────────────────────────────────────────


@pytest.mark.parametrize("path", list(_REQUESTS))
def test_a_turn_survives_a_control_plane_restart_while_it_starts(monkeypatch, start, path):
    """Away for 30 s from the moment ``path`` is asked for: a refused connection, then a 502."""
    clock = _virtual_clock(monkeypatch)
    began: list[float] = []

    def away(asked: str) -> httpx.Response | None:
        if asked == path and not began:
            began.append(clock.now)
            raise httpx.ConnectError("connection refused")
        return httpx.Response(502) if began and clock.now < began[0] + 30 else None

    turn = start(path, _Plane(away))

    assert clock.now >= began[0] + 30
    assert turn.result == 0
    assert [call.args[:2] for call in turn.finish.call_args_list] == [
        ("succeeded", "agent completed (shared workspace)")
    ]
    turn.supervisor.abandon_shared.assert_not_called()
    assert "release" not in turn.asked


def test_a_refusal_no_repeat_can_change_is_not_repeated(monkeypatch, start):
    _virtual_clock(monkeypatch)
    plane = _Plane(lambda asked: httpx.Response(500) if asked == "sandbox/running" else None)

    turn = start("sandbox/running", plane)

    assert turn.asked.count("sandbox/running") == 1
    assert "release" not in turn.asked
    assert turn.finish.call_args.args[:2] == (
        "failed",
        "shared live chat failed unexpectedly: the control plane answered HTTP 500",
    )


# ── a request that is never answered ───────────────────────────────────────


@pytest.mark.parametrize("path", [*_BEFORE_ADMISSION, "sandbox/admit"])
def test_a_turn_whose_request_is_never_answered_goes_back_to_the_queue(monkeypatch, start, path):
    clock = _virtual_clock(monkeypatch)

    turn = start(path, _unanswered(path))

    assert turn.result == 0
    assert clock.now <= _LEASE_TTL_S
    turn.finish.assert_not_called()
    turn.control.release_turn.assert_called_once_with("control_plane_unavailable")
    assert turn.asked[-1] == "release"
    if path == "sandbox/reserve":
        # No activation is known here: the release takes back one whose answer was lost.
        turn.control.abandon_chat_sandbox.assert_not_called()
        return
    assert turn.control.abandon_chat_sandbox.call_args.kwargs["lost"] is False
    assert turn.supervisor.abandon_shared.call_args.kwargs["lost"] is False


@pytest.mark.parametrize("path", ["sandbox/reserve", "sandbox/process"])
def test_a_request_unanswered_in_every_attempt_fails_the_turn_in_the_end(monkeypatch, start, path):
    """A hand-back spends no attempt, so the turn would otherwise go round for ever."""
    _virtual_clock(monkeypatch)

    turn = start(path, _unanswered(path), attempt_no=LAST_UNANSWERED_ATTEMPT)

    assert turn.result == 2
    turn.control.release_turn.assert_not_called()
    turn.finish.assert_called_once()
    assert turn.finish.call_args.args[0] == "failed"
    assert turn.finish.call_args.args[1].endswith(": the control plane answered HTTP 503")


def test_a_control_plane_error_reaches_the_owner_without_its_address(monkeypatch):
    """httpx names the URL it called; the owner's failure detail must not."""
    _virtual_clock(monkeypatch)

    def configure(control, _supervisor, _finish):
        control.suspend_terminals.side_effect = _status_error(503)

    result, control, _supervisor, finish = _run_shared_boundary_case(
        monkeypatch,
        0,
        _DONE,
        "claude-code",
        configure=configure,
        job_changes={"attempt_no": LAST_UNANSWERED_ATTEMPT},
    )

    assert result == 2
    finish.assert_called_once()
    state, detail = finish.call_args.args[:2]
    assert state == "failed"
    assert detail == "shared live chat failed unexpectedly: the control plane answered HTTP 503"
    reported = [call.args[0].payload for call in control.append_event.call_args_list]
    assert {"text": detail} in reported
    assert "control.internal" not in str(finish.call_args_list) + str(reported)


def test_a_turn_whose_log_is_never_stored_goes_back_to_the_queue(monkeypatch, start):
    """The next attempt reports its start again; this one's reports are gone."""
    clock = _virtual_clock(monkeypatch)
    plane = _Plane(
        lambda asked: httpx.Response(503) if asked == "records" and clock.now < 70 else None
    )

    turn = start("terminals/suspend", plane)

    assert turn.result == 0
    assert "terminals/suspend" not in turn.asked
    turn.control.release_turn.assert_called_once_with("control_plane_unavailable")
    turn.finish.assert_not_called()


def test_terminals_held_for_the_turn_are_let_go_before_it_goes_back(monkeypatch, start):
    """Once the claim is released, nothing resumes them until the turn's next attempt."""
    _virtual_clock(monkeypatch)

    turn = start("attachments", _unanswered("attachments"))

    ending = [path for path in turn.asked if path not in {"attachments", "records"}]
    assert ending[-3:] == ["terminals/resume", "sandbox/abandon", "release"]


def test_an_admission_that_may_have_landed_ends_the_turn(monkeypatch, start):
    """The control plane refuses the release of an admitted turn, and nobody runs it again."""
    _virtual_clock(monkeypatch)
    refusals = {
        "sandbox/admit": httpx.Response(504),
        "sandbox/abandon": httpx.Response(409),
        "release": httpx.Response(409),
    }

    turn = start("sandbox/admit", _Plane(refusals.get))

    assert turn.result == 2
    turn.finish.assert_called_once()
    assert turn.finish.call_args.args[0] == "failed"


# ── a Stop or a lost lease while the turn waits ────────────────────────────


@pytest.mark.parametrize("attempt_no", [1, LAST_UNANSWERED_ATTEMPT])
@pytest.mark.parametrize("path", list(_BEFORE_ADMISSION))
def test_a_stop_while_a_request_is_repeated_ends_the_turn_at_once(
    monkeypatch, start, path, attempt_no
):
    """The Stop is heard 9 s in, during the pause that began at 7 s and would end at 15 s."""
    clock = _virtual_clock(monkeypatch)
    ended: list[float] = []

    class _Stopped:
        lease_lost = False
        ttl = _LEASE_TTL_S

        @property
        def cancel_requested(self) -> bool:
            return clock.now >= 9

    def away(asked: str) -> httpx.Response | None:
        if asked in {"sandbox/abandon", "release"}:
            ended.append(clock.now)
        return httpx.Response(503) if asked == path else None

    turn = start(path, _Plane(away), heart=_Stopped(), attempt_no=attempt_no)

    assert turn.result == 0
    assert ended[0] < 9.2
    if path == "sandbox/reserve":
        # Released, a stopped turn ends as cancelled, and so does a reservation made unheard.
        turn.control.release_turn.assert_called_once()
        turn.finish.assert_not_called()
        return
    turn.finish.assert_called_once()
    assert turn.finish.call_args.args[:2] == ("cancelled", "cancelled by owner")
    assert turn.control.abandon_chat_sandbox.call_args.kwargs["lost"] is False
    turn.control.release_turn.assert_not_called()


@pytest.mark.parametrize("path", ["sandbox/reserve", "sandbox/running"])
def test_a_lease_lost_while_a_request_is_repeated_leaves_the_turn_to_its_successor(
    monkeypatch, start, path
):
    clock = _virtual_clock(monkeypatch)

    class _Lost:
        cancel_requested = False
        ttl = _LEASE_TTL_S

        @property
        def lease_lost(self) -> bool:
            return clock.now >= 9

    turn = start(path, _unanswered(path), heart=_Lost())

    assert turn.result == 3
    assert clock.now < 9.2
    turn.finish.assert_not_called()
    turn.control.release_turn.assert_not_called()


# ── the requests that end a turn that did not start ────────────────────────


def test_a_chat_is_released_when_the_control_plane_comes_back(monkeypatch, start):
    """Without the abandon or the turn's end, the expired lease costs the chat its context."""
    clock = _virtual_clock(monkeypatch)

    def away(asked: str) -> httpx.Response | None:
        if asked == "sandbox/running":
            return httpx.Response(500)
        return httpx.Response(502) if asked == "sandbox/abandon" and clock.now < 30 else None

    turn = start("sandbox/running", _Plane(away))

    assert clock.now >= 30
    assert turn.asked.count("sandbox/abandon") > 3
    turn.finish.assert_called_once()


@pytest.mark.parametrize("path", ["sandbox/reserve", "sandbox/process"])
def test_a_turn_goes_back_when_the_control_plane_answers_again(monkeypatch, start, path):
    """A reservation nobody releases costs the chat its context, though nothing ran."""
    clock = _virtual_clock(monkeypatch)
    back_at = _LEASE_TTL_S + 30
    plane = _Plane(lambda asked: httpx.Response(503) if clock.now < back_at else None)
    if path != "sandbox/reserve":
        plane = _Plane(
            lambda asked: (
                httpx.Response(503)
                if asked == path or (asked == "release" and clock.now < back_at)
                else None
            )
        )

    turn = start(path, plane)

    assert turn.result == 0
    assert clock.now >= back_at
    assert turn.asked.count("release") > 1
    assert turn.asked[-1] == "release"
    turn.finish.assert_not_called()


def test_a_release_that_landed_unheard_ends_the_attempt(monkeypatch, start):
    """Its repeat is refused: the turn is queued already, and not this attempt's to end."""
    _virtual_clock(monkeypatch)
    answers = [httpx.Response(502), httpx.Response(409)]

    def away(asked: str) -> httpx.Response | None:
        if asked == "sandbox/reserve":
            return httpx.Response(503)
        return answers.pop(0) if asked == "release" else None

    turn = start("sandbox/reserve", _Plane(away))

    assert answers == []
    assert turn.result == 2
    turn.finish.assert_not_called()


def test_a_turn_goes_back_though_the_answer_to_its_abandon_was_lost(monkeypatch, start):
    """The repeat of an abandon that landed is refused, and the claim is still to release."""
    _virtual_clock(monkeypatch)
    answers = [httpx.Response(502), httpx.Response(409)]

    def away(asked: str) -> httpx.Response | None:
        if asked == "sandbox/process":
            return httpx.Response(503)
        return answers.pop(0) if asked == "sandbox/abandon" else None

    turn = start("sandbox/process", _Plane(away))

    assert answers == []
    assert turn.result == 0
    assert turn.asked[-1] == "release"
    turn.finish.assert_not_called()


@pytest.mark.parametrize("failure", [_status_error(503), httpx.ReadTimeout("answer lost")])
def test_a_failed_turn_keeps_its_reason_when_its_first_finish_is_lost(monkeypatch, failure):
    _virtual_clock(monkeypatch)
    failures = [failure]

    def configure(_control, _supervisor, finish):
        def answer(*_args, **_kwargs):
            if failures:
                raise failures.pop()

        finish.side_effect = answer

    result, control, _supervisor, finish = _run_shared_boundary_case(
        monkeypatch, 124, None, "claude-code", configure=configure
    )

    assert result == 1
    assert [call.args[:2] for call in finish.call_args_list] == [
        ("failed", "shared Agent CLI turn exceeded its execution timeout")
    ] * 2
    assert all(call.args[0].event_type != "error" for call in control.append_event.call_args_list)


def test_a_failed_turn_whose_first_finish_landed_reports_nothing_more(monkeypatch):
    _virtual_clock(monkeypatch)

    def configure(_control, _supervisor, finish):
        finish.side_effect = [httpx.ReadTimeout("answer lost"), LeaseLost("finished")]

    result, _control, _supervisor, finish = _run_shared_boundary_case(
        monkeypatch, 124, None, "claude-code", configure=configure
    )

    assert result == 3
    assert finish.call_count == 2
