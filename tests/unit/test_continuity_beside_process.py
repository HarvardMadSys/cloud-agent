"""A turn's continuity report goes beside its process record, not after it."""

from __future__ import annotations

import threading
import time

import httpx
import pytest
from tests.support.process_state import forget_profiling
from tests.support.record_plane import WAIT_S, RecordPlane, client_of
from tests.unit.test_agent_runner import _run_shared_boundary_case
from tests.unit.test_runner_host_settings import _run_new_chat

from cloud_agent_host.claimed_job import LeaseLost


@pytest.fixture(autouse=True)
def _reset_profiling_cache():
    """Keep the profiler's process-wide cache from leaking between tests."""
    forget_profiling()
    yield
    forget_profiling()


_PROCESS = {
    "sandbox_generation": 1,
    "activation_generation": 3,
    "residency_generation": 11,
    "process_generation": 2,
}


def _answering(*, process: int | None = None, continuity: int | None = None, delay_s: float = 0):
    """Answer the process record and the continuity report with the given statuses."""
    landed = threading.Event()

    def answer(request: httpx.Request) -> int | None:
        if request.url.path.endswith("/continuity"):
            time.sleep(delay_s)
            landed.set()
            return continuity
        return process

    return answer, landed


@pytest.mark.parametrize(
    ("continuity", "said"),
    [
        (("hot", "live"), {"mode": "hot", "context_status": "live"}),
        ((None, "new"), {"mode": None, "context_status": "new"}),
    ],
)
def test_the_report_and_the_record_are_in_flight_at_once(continuity, said):
    """Each waits on the wire for the other, which only one sent at a time never would."""
    both = threading.Barrier(2, timeout=WAIT_S)

    def answer(_request: httpx.Request) -> None:
        both.wait()

    plane = RecordPlane(answer)
    control = client_of(plane)
    try:
        control.record_chat_process(**_PROCESS, continuity=continuity)
    finally:
        control.close()

    assert sorted(plane.requests, key=lambda request: request[0]) == [
        ("continuity", said),
        ("sandbox/process", _PROCESS),
    ]


@pytest.mark.parametrize("process", [None, 500])
def test_the_report_has_landed_before_the_record_returns(process):
    """Whatever the turn sends next, an abandon that marks its context lost included."""
    answer, landed = _answering(process=process, delay_s=0.05)
    control = client_of(RecordPlane(answer))
    try:
        if process is None:
            control.record_chat_process(**_PROCESS, continuity=("hot", "live"))
        else:
            with pytest.raises(httpx.HTTPStatusError):
                control.record_chat_process(**_PROCESS, continuity=("hot", "live"))
        assert landed.is_set()
    finally:
        control.close()


def test_a_lease_the_report_found_lost_reaches_the_turn():
    answer, _landed = _answering(continuity=409)
    control = client_of(RecordPlane(answer))
    try:
        with pytest.raises(LeaseLost):
            control.record_chat_process(**_PROCESS, continuity=("warm_native", "restored"))
    finally:
        control.close()


def test_the_record_s_own_failure_comes_first():
    answer, _landed = _answering(process=500, continuity=409)
    control = client_of(RecordPlane(answer))
    try:
        with pytest.raises(httpx.HTTPStatusError):
            control.record_chat_process(**_PROCESS, continuity=("hot", "live"))
    finally:
        control.close()


@pytest.mark.parametrize("failure", [503, httpx.ConnectError("control plane restarting")])
def test_any_other_report_failure_leaves_the_turn_alone(failure):
    def answer(request: httpx.Request) -> int | None:
        if not request.url.path.endswith("/continuity"):
            return None
        if isinstance(failure, Exception):
            raise failure
        return failure

    control = client_of(RecordPlane(answer))
    try:
        control.record_chat_process(**_PROCESS, continuity=(None, "new"))
    finally:
        control.close()


@pytest.mark.parametrize(
    ("resident_context", "continuity"),
    [("restored", ("warm_native", "restored"))],
)
def test_a_follow_up_reports_its_rung_with_its_process_record(
    monkeypatch, resident_context, continuity
):
    def configure(_control, supervisor, _finish):
        start = supervisor.ensure_shared_resident.side_effect

        def resident(*args, **kwargs):
            return {**start(*args, **kwargs), "context_status": resident_context}

        supervisor.ensure_shared_resident.side_effect = resident

    result, control, _supervisor, _finish = _run_shared_boundary_case(
        monkeypatch, 0, None, "claude-code", configure=configure
    )

    assert result == 0
    assert control.record_chat_process.call_args.kwargs["continuity"] == continuity
    control.report_continuity.assert_not_called()


def test_a_new_chat_reports_its_context_without_a_rung(monkeypatch):
    run = _run_new_chat(monkeypatch, None)

    assert run.result == 0
    assert run.control.record_chat_process.call_args.kwargs["continuity"] == (None, "new")
    run.control.report_continuity.assert_not_called()
