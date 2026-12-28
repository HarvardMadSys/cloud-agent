"""A turn's end is sent again while the control plane refuses it and the lease holds.

The control plane refuses for a while when it is recreated, or when the host's sandbox manager
restarted and is not ready. A turn that gave up on its finish showed as running until its lease
ran out.
"""

from __future__ import annotations

import signal
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock

import httpx
import pytest
from tests.unit.test_agent_runner import (
    _LEASE_TTL_S,
    _run_shared_boundary_case,
    _status_error,
    _virtual_clock,
)

from cloud_agent_host.claimed_job import LeaseLost
from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.service import runner_stop
from cloud_agent_host.turn import shared_live_attempt

if TYPE_CHECKING:
    from collections.abc import Callable

STREAM_BROKE = SandboxManagerError(502, "peer closed connection")


def _heart(**changes: Any) -> SimpleNamespace:
    return SimpleNamespace(
        **{"cancel_requested": False, "lease_lost": False, "ttl": _LEASE_TTL_S, **changes}
    )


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

    _result, _control, sent = _end(monkeypatch, answer, heart=_heart(), broken=broken)

    assert len(landed) == 1 and landed[0] < 40
    assert {sent_state for sent_state, _detail in sent} == {state}


def test_a_failed_turn_whose_finish_landed_unheard_ends_once(monkeypatch):
    _virtual_clock(monkeypatch)
    answers = [httpx.ReadTimeout("answer lost"), LeaseLost("finished")]

    result, control, sent = _end(monkeypatch, Mock(side_effect=answers), heart=_heart())

    assert result == 2
    assert len(sent) == 2 and sent[0] == sent[1]
    assert len(_errors(control)) == 1


def test_a_turn_that_fails_after_a_stop_is_cancelled(monkeypatch):
    heart = _heart()

    def stopped_then_broken(**_kwargs: Any) -> None:
        heart.cancel_requested = True
        raise STREAM_BROKE

    def configure(_control: Any, _supervisor: Any, _finish: Any) -> None:
        monkeypatch.setattr(shared_live_attempt, "_stream_shared_agent_turn", stopped_then_broken)

    _result, control, _supervisor, finish = _run_shared_boundary_case(
        monkeypatch, 0, None, "claude-code", configure=configure, heart=heart
    )

    finish.assert_called_once_with("cancelled", "cancelled by owner")
    assert _errors(control) == []


def test_a_stop_heard_with_the_last_event_cancels_the_turn(monkeypatch):
    heart = _heart()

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
    heart = _heart()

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

    _end(monkeypatch, Mock(side_effect=_status_error(503)), heart=_heart(), broken=broken)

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
        _end(monkeypatch, answer, heart=_heart())
    finally:
        signal.signal(signal.SIGTERM, before)
        runner_stop.STOPPING.clear()

    assert landed == ["failed"]
