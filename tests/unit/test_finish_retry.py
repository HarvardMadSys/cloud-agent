"""A turn's end is sent again while the control plane refuses it and the lease holds.

The control plane refuses for a while when it is recreated, or when the host's sandbox manager
restarted and is not ready. A turn that gave up on its finish showed as running until its lease
ran out.
"""

from __future__ import annotations

import signal
import time
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock

import httpx
import pytest
from tests.support.runner_fakes import lease_heart
from tests.unit.test_agent_runner import (
    _JOB,
    _LEASE_TTL_S,
    _run_shared_boundary_case,
    _status_error,
    _virtual_clock,
)

from cloud_agent_host.claimed_job import LeaseLost
from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.service import attempt_lease, runner_stop
from cloud_agent_host.service.attempt_lease import HEARTBEAT_INTERVAL_S, Heartbeater, send_finish
from cloud_agent_host.turn import run_failure, shared_live_attempt
from cloud_agent_host.turn.group_reservation import GroupRefused
from cloud_agent_host.turn.startup_requests import ask_control_plane
from cloud_agent_shared.contract.manager_members import (
    ABANDON,
    SETTLE,
    SharedAbandonRequest,
    SharedSettleRequest,
)

if TYPE_CHECKING:
    from collections.abc import Callable

STREAM_BROKE = SandboxManagerError(502, "peer closed connection")


def _end(
    monkeypatch: pytest.MonkeyPatch,
    answer: Callable[..., None],
    *,
    heart: Any,
    broken: bool = True,
    on_flush: Callable[[], None] | None = None,
) -> tuple[int, Any, list[tuple[str, str]]]:
    """Run a turn whose stream broke, or that succeeded; its control plane and finishes sent."""

    def configure(control: Any, _supervisor: Any, finish: Any) -> None:
        if broken:
            monkeypatch.setattr(
                shared_live_attempt, "_stream_shared_agent_turn", Mock(side_effect=STREAM_BROKE)
            )
        control.flush.side_effect = on_flush
        finish.side_effect = answer

    result, control, _supervisor, finish = _run_shared_boundary_case(
        monkeypatch,
        0,
        {"kind": "result", "status": "completed"},
        "claude-code",
        configure=configure,
        heart=heart,
    )
    return result, control, [call.args[:2] for call in finish.call_args_list]


def _errors(control: Any) -> list[str]:
    events = [call.args[0] for call in control.append_event.call_args_list]
    return [event.payload["text"] for event in events if event.event_type == "error"]


@pytest.mark.parametrize(("broken", "state"), [(True, "failed"), (False, "succeeded")])
@pytest.mark.parametrize("refusal", [_status_error(503), httpx.ConnectError("refused")])
def test_a_finish_refused_for_half_a_minute_ends_the_turn_once_it_is_taken(
    monkeypatch, broken, state, refusal
):
    clock = _virtual_clock(monkeypatch)
    landed: list[float] = []

    def answer(*_args: Any, **_kwargs: Any) -> None:
        if clock.now < 30:
            raise refusal
        landed.append(clock.now)

    _result, _control, sent = _end(monkeypatch, answer, heart=lease_heart(), broken=broken)

    assert len(landed) == 1 and landed[0] < 40
    assert {sent_state for sent_state, _detail in sent} == {state}


def test_a_failed_turn_whose_finish_landed_unheard_ends_once(monkeypatch):
    _virtual_clock(monkeypatch)
    answers = [httpx.ReadTimeout("answer lost"), LeaseLost("finished")]

    result, control, sent = _end(monkeypatch, Mock(side_effect=answers), heart=lease_heart())

    assert result == 2
    assert len(sent) == 2 and sent[0] == sent[1]
    assert len(_errors(control)) == 1


def test_a_turn_that_fails_after_a_stop_is_cancelled(monkeypatch):
    heart = lease_heart()

    def stopped_then_broken(**_kwargs: Any) -> None:
        heart.cancel_requested = True
        raise STREAM_BROKE

    def configure(_control: Any, _supervisor: Any, _finish: Any) -> None:
        monkeypatch.setattr(shared_live_attempt, "_stream_shared_agent_turn", stopped_then_broken)

    _result, control, _supervisor, finish = _run_shared_boundary_case(
        monkeypatch, 0, None, "claude-code", configure=configure, heart=heart
    )

    finish.assert_called_once_with("cancelled", "cancelled by owner", base_sha="a" * 40)
    assert _errors(control) == []


def test_a_stop_heard_with_the_last_event_cancels_the_turn(monkeypatch):
    heart = lease_heart()

    def stopped() -> None:
        heart.cancel_requested = True

    _result, _control, sent = _end(
        monkeypatch, lambda *_a, **_k: None, heart=heart, on_flush=stopped
    )

    assert sent == [("cancelled", "cancelled by owner")]


@pytest.mark.parametrize(
    ("broken", "states"), [(True, ["failed", "cancelled"]), (False, ["succeeded", "succeeded"])]
)
def test_a_stop_during_the_retry_cancels_only_a_turn_that_did_not_settle(
    monkeypatch, broken, states
):
    _virtual_clock(monkeypatch)
    heart = lease_heart()

    def answer(*_args: Any, **_kwargs: Any) -> None:
        if not heart.cancel_requested:
            heart.cancel_requested = True
            raise _status_error(503)

    _result, _control, sent = _end(monkeypatch, answer, heart=heart, broken=broken)

    assert [state for state, _detail in sent] == states


@pytest.mark.parametrize("broken", [True, False])
def test_no_finish_is_sent_once_the_lease_is_gone(monkeypatch, broken):
    """The lease ran out, or another host holds the turn now."""
    clock = _virtual_clock(monkeypatch)
    tries: list[float] = []

    class Heart:
        cancel_requested = False
        ttl = _LEASE_TTL_S
        let_lease_end = Mock()

        @property
        def lease_lost(self) -> bool:
            return clock.now >= 20

    def answer(*_args: Any, **_kwargs: Any) -> None:
        tries.append(clock.now)
        raise _status_error(503)

    result, _control, _sent = _end(monkeypatch, answer, heart=Heart(), broken=broken)

    assert result == (2 if broken else 3)
    # The one try that was due when the lease ended finds that out.
    assert len([at for at in tries if at >= 20]) == 1


@pytest.mark.parametrize("broken", [True, False])
def test_a_finish_refused_for_good_frees_the_turns_place_after_one_lease(monkeypatch, broken):
    clock = _virtual_clock(monkeypatch)

    _end(monkeypatch, Mock(side_effect=_status_error(503)), heart=lease_heart(), broken=broken)

    assert 90 < clock.now <= _LEASE_TTL_S


def test_a_host_told_to_stop_during_the_retry_still_ends_the_turn(monkeypatch):
    _virtual_clock(monkeypatch)
    before = signal.getsignal(signal.SIGTERM)
    landed: list[str] = []

    def answer(state: str, *_args: Any, **_kwargs: Any) -> None:
        if not runner_stop.STOPPING.is_set():
            signal.raise_signal(signal.SIGTERM)
            raise _status_error(503)
        landed.append(state)

    runner_stop.drain_on_sigterm()
    try:
        _end(monkeypatch, answer, heart=lease_heart())
    finally:
        signal.signal(signal.SIGTERM, before)
        runner_stop.STOPPING.clear()

    assert landed == ["failed"]


@pytest.mark.parametrize("cause", [httpx.RemoteProtocolError("peer closed"), None])
def test_only_a_lost_connection_is_reported_as_a_silent_sandbox_service(monkeypatch, cause):
    """An answer the runner cannot use says nothing about the service."""

    def broken(**_kwargs: Any) -> None:
        raise SandboxManagerError(502, "the turn's stream ended") from cause

    def configure(_control: Any, _supervisor: Any, _finish: Any) -> None:
        monkeypatch.setattr(shared_live_attempt, "_stream_shared_agent_turn", broken)

    _result, control, _supervisor, finish = _run_shared_boundary_case(
        monkeypatch, 0, None, "claude-code", configure=configure
    )

    reason = run_failure.SANDBOX_SERVICE_SILENT if cause else run_failure.UNEXPECTED
    finish.assert_called_once_with("failed", reason, base_sha="a" * 40)
    assert _errors(control) == [reason]


@pytest.mark.parametrize(
    ("stopped", "end"), [(False, ("failed", "wrong host")), (True, ("cancelled", None))]
)
def test_a_turn_refused_before_its_sandbox_ends_with_its_own_reason(monkeypatch, stopped, end):
    """Giving up on it left the turn to its lease, and then to the queue and a second refusal."""
    clock = _virtual_clock(monkeypatch)
    monkeypatch.setattr(
        shared_live_attempt, "plan_group", Mock(side_effect=GroupRefused("wrong host"))
    )
    heart = lease_heart(cancel_requested=stopped)
    landed: list[tuple[str, str]] = []

    def finish(state: str, detail: str) -> None:
        if clock.now < 30:
            raise _status_error(503)
        landed.append((state, detail))

    result = shared_live_attempt._run_shared_live_attempt(
        runtime=Mock(),
        job=_JOB,
        control=Mock(),
        heart=heart,
        backend=Mock(),
        host="host-a",
        finish_attempt=finish,
    )

    assert result == 2
    assert [state for state, _detail in landed] == [end[0]]
    assert end[1] is None or landed[0][1] == end[1]


def test_the_lease_ends_one_length_after_the_first_refusal(monkeypatch):
    """Renewed to the end, it would keep a turn refused for good running for a second length."""
    clock = _virtual_clock(monkeypatch)
    leases: list[float] = []
    control = Mock(cancel_requested=False)
    control.heartbeat.side_effect = lambda ttl: leases.append(clock.now + ttl) or {}
    heart = Heartbeater(control, ttl=_LEASE_TTL_S, interval=HEARTBEAT_INTERVAL_S)

    def refused() -> None:
        # As the heartbeat's own thread renews it meanwhile.
        while clock.now >= len(leases) * HEARTBEAT_INTERVAL_S:
            leases_before = len(leases)
            heart._stop = Mock(wait=Mock(side_effect=[False, True]))
            heart._run()
            if len(leases) == leases_before:
                break
        raise _status_error(503)

    clock.now = 10.0
    send_finish("ajob_1", refused, heart=heart)

    assert clock.now > 100
    assert len(leases) >= 4  # an answer still tells of a Stop
    assert max(leases) <= 10.0 + _LEASE_TTL_S


def test_the_turns_of_a_host_do_not_repeat_their_finish_together(monkeypatch):
    clock = _virtual_clock(monkeypatch)
    waits = set()
    for _turn in range(8):
        clock.sleeps.clear()
        send_finish("ajob_1", Mock(side_effect=[_status_error(503), None]), heart=lease_heart())
        waits.add(clock.sleeps[0])

    assert len(waits) > 1 and all(0.5 <= wait <= 1 for wait in waits)


def test_a_complete_answer_is_not_called_unfinished(monkeypatch):
    """Only the bookkeeping is open then, and sending the message again would repeat the work."""
    slow = SandboxManagerError(503, "sandbox manager did not answer in time", timed_out=True)
    slow.__cause__ = httpx.ReadTimeout("no answer")
    _virtual_clock(monkeypatch)

    def configure(_control: Any, supervisor: Any, _finish: Any) -> None:
        supervisor.send_step.side_effect = slow

    _result, _control, _supervisor, finish = _run_shared_boundary_case(
        monkeypatch, 0, None, "claude-code", configure=configure, heart=lease_heart()
    )

    finish.assert_called_once_with("failed", run_failure.UNEXPECTED, base_sha="a" * 40)


@pytest.mark.parametrize("busy_s", [90, 10_000])
def test_a_finished_answer_waits_for_a_busy_sandbox_manager(monkeypatch, busy_s):
    """Three tries lost the turn and its chat, although the agent had answered."""
    clock = _virtual_clock(monkeypatch)

    def configure(_control: Any, supervisor: Any, _finish: Any) -> None:
        settled = supervisor.send_step.return_value

        def settle(call: Any, *_args: Any, **_options: Any) -> Any:
            if call is not SETTLE or clock.now >= busy_s:
                return settled
            clock.now += 10
            raise SandboxManagerError(503, "did not answer in time", timed_out=True)

        supervisor.send_step.side_effect = settle

    _result, _control, _supervisor, finish = _run_shared_boundary_case(
        monkeypatch, 0, None, "claude-code", configure=configure, heart=lease_heart()
    )

    finish.assert_called_once()
    assert finish.call_args.args[0] == ("succeeded" if busy_s == 90 else "failed")
    assert clock.now < _LEASE_TTL_S + 30


_SETTLED = SharedSettleRequest(token="lease", job_id="ajob_1", context_status="live")


def _settle(supervisor: Any, *, heart: Any) -> Any:
    return attempt_lease._retry_lifecycle_receipt(
        "settle", "ajob_1", supervisor, SETTLE, "athr_1", _SETTLED, heart=heart
    )


@pytest.mark.parametrize("lost", [True, False])
def test_a_settlement_is_not_repeated_without_the_lease_or_the_session(monkeypatch, lost):
    _virtual_clock(monkeypatch)
    failure = SandboxManagerError(503, "sandbox manager is unavailable", timed_out=lost)
    supervisor = Mock(**{"send_step.side_effect": failure})

    with pytest.raises(LeaseLost if lost else SandboxManagerError):
        _settle(supervisor, heart=lease_heart(lease_lost=lost))

    assert supervisor.send_step.call_count == (1 if lost else 3)
    assert supervisor.send_step.call_args.args == (SETTLE, "athr_1", _SETTLED)


def test_a_call_that_may_not_be_repeated_is_not_sent_at_all():
    supervisor, request = Mock(), SharedAbandonRequest(token="lease")

    with pytest.raises(ValueError, match="abandon may not be repeated"):
        attempt_lease._retry_lifecycle_receipt(
            "abandon", "ajob_1", supervisor, ABANDON, "athr_1", request, heart=lease_heart()
        )

    assert supervisor.mock_calls == []


@pytest.mark.parametrize("status", [409, 503])
def test_receipt_retry_is_bounded_and_does_not_retry_rejected_fences(monkeypatch, status):
    sleep = Mock()
    monkeypatch.setattr(time, "sleep", sleep)
    error = SandboxManagerError(status, "rejected")
    supervisor = Mock(**{"send_step.side_effect": error})
    with pytest.raises(SandboxManagerError):
        _settle(supervisor, heart=Mock(lease_lost=0))
    assert supervisor.send_step.call_count == (3 if status == 503 else 1)
    assert sleep.call_count == (2 if status == 503 else 0)


def test_control_lease_rejection_never_retries_settlement():
    supervisor = Mock(**{"send_step.side_effect": LeaseLost("superseded")})
    with pytest.raises(LeaseLost):
        _settle(supervisor, heart=Mock(lease_lost=0))
    supervisor.send_step.assert_called_once()


def _proxy_answer(status: int, **headers: str) -> httpx.HTTPStatusError:
    """What a proxy in front of the control plane answers in its place."""
    error = _status_error(status)
    page = "<!DOCTYPE html><title>Error</title>"
    error.response = httpx.Response(
        status, text=page, headers=headers, request=error.response.request
    )
    return error


@pytest.mark.parametrize("status", [429, 520, 521, 522, 523, 524])
def test_a_finish_a_proxy_refused_is_sent_again(monkeypatch, status):
    _virtual_clock(monkeypatch)
    finish = Mock(side_effect=[_proxy_answer(status), None])

    send_finish("ajob_1", finish, heart=lease_heart())

    assert finish.call_count == 2


@pytest.mark.parametrize(
    ("asked", "waits_at_least", "waits_at_most"), [("10", 10, 11), ("3600", 30, 31), ("soon", 1, 2)]
)
def test_a_rate_limit_is_waited_out_within_a_bound(
    monkeypatch, asked, waits_at_least, waits_at_most
):
    clock = _virtual_clock(monkeypatch)
    answers = [_proxy_answer(429, **{"Retry-After": asked}), 200]

    def settle() -> int:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    assert attempt_lease._retry_control_receipt("settle", "ajob_1", settle, heart=lease_heart())
    assert waits_at_least <= clock.now <= waits_at_most


@pytest.mark.parametrize("asked", [2, 10])
def test_a_finish_waits_no_less_than_a_rate_limit_asks(monkeypatch, asked):
    """The turns of a host still spread their finishes, on top of what was asked."""
    clock = _virtual_clock(monkeypatch)
    waits = set()
    for _turn in range(8):
        clock.now = 0.0
        refused = _proxy_answer(429, **{"Retry-After": str(asked)})
        send_finish("ajob_1", Mock(side_effect=[refused, None]), heart=lease_heart())
        waits.add(clock.now)

    assert len(waits) > 1 and all(asked < wait <= asked + 1 for wait in waits)


def test_a_rate_limit_past_the_end_gets_a_last_try_before_it(monkeypatch):
    clock = _virtual_clock(monkeypatch)
    tries: list[float] = []

    def refused() -> None:
        tries.append(clock.now)
        raise _proxy_answer(429, **{"Retry-After": "25"})

    with pytest.raises(httpx.HTTPStatusError):
        attempt_lease._retry_control_receipt("settle", "ajob_1", refused, heart=lease_heart())

    end = tries[0] + _LEASE_TTL_S
    assert end - 6 < tries[-1] < end
    assert tries[-1] - tries[-2] <= 25


@pytest.mark.parametrize("status", [429, 520])
def test_a_refusal_of_the_sandbox_manager_is_no_proxys(monkeypatch, status):
    """No proxy stands in front of it, so there these are answers like any other."""
    _virtual_clock(monkeypatch)
    supervisor = Mock(**{"send_step.side_effect": SandboxManagerError(status, "refused")})

    with pytest.raises(SandboxManagerError):
        _settle(supervisor, heart=lease_heart())

    supervisor.send_step.assert_called_once()


def test_a_startup_request_a_proxy_refused_is_sent_again(monkeypatch):
    _virtual_clock(monkeypatch)
    reserve = Mock(side_effect=[_proxy_answer(520), "reserved"])

    answer = ask_control_plane("reserve", _JOB, reserve, heart=lease_heart(), failure="no answer")

    assert answer == "reserved"
