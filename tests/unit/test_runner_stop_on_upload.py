"""An owner's Stop, read off the answers to the uploads of a turn's log."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import Mock

import httpx
import pytest
from tests.support.record_plane import WAIT_S, RecordPlane, client_of, part

from cloud_agent_host.service import attempt_lease
from cloud_agent_host.turn import turn_stream

if TYPE_CHECKING:
    from cloud_agent_host.control_plane_client import ControlPlane


class _Stoppable:
    """How a control plane answers whose owner may press Stop, and the renewals it answered."""

    def __init__(self, *, body: bytes | None = None, stopped: bool = False) -> None:
        #: What an upload is answered with, in place of whether the turn is stopped.
        self.body = body
        self.stopped = stopped
        self.beats: list[bool] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/heartbeat"):
            self.beats.append(self.stopped)
            body = {"ok": True, "state": "running", "cancel_requested": self.stopped}
            return httpx.Response(200, json=body)
        if self.body is not None:
            return httpx.Response(201, content=self.body)
        return httpx.Response(201, json={"cancel_requested": self.stopped})


def _heart(control: ControlPlane) -> attempt_lease.Heartbeater:
    """The turn's heartbeat, at its real interval; a test starts it only if it says so."""
    return attempt_lease.Heartbeater(control, ttl=120, interval=attempt_lease.HEARTBEAT_INTERVAL_S)


def _upload(control: ControlPlane) -> None:
    """Tell of one event and wait until the control plane has stored it."""
    control.append_event(part(1))
    control.flush()


class _OneRenewal:
    """The heartbeat's sleep between renewals, ending its loop after the first."""

    def __init__(self) -> None:
        self.waits = 0

    def wait(self, _delay: float) -> bool:
        self.waits += 1
        return self.waits > 1


def _beat_once(heart: attempt_lease.Heartbeater) -> None:
    """Send exactly one renewal through the heartbeat's own loop."""
    heart._stop = _OneRenewal()
    heart._run()


def test_an_upload_answering_a_stop_surfaces_it_and_it_stays_seen():
    """The answer brings the Stop without a heartbeat, and nothing undoes it."""
    owner = _Stoppable()
    plane = RecordPlane(owner)
    control = client_of(plane)
    heart = _heart(control)
    try:
        _upload(control)
        assert (control.cancel_requested, heart.cancel_requested) == (False, False)
        owner.stopped = True
        _upload(control)
        assert (control.cancel_requested, heart.cancel_requested) == (True, True)
        assert "heartbeat" not in plane.endpoints()
        owner.stopped = False
        _upload(control)
        _beat_once(heart)
    finally:
        control.close()

    assert owner.beats == [False]
    assert control.cancel_requested is True
    assert heart.cancel_requested is True


@pytest.mark.parametrize(
    "body",
    [b"{}", b"stored", b"", b'["cancel_requested"]', b'{"cancel_requested": "true"}'],
    ids=["without-the-field", "not-json", "empty", "not-an-object", "not-true"],
)
def test_an_answer_that_does_not_say_stop_leaves_the_stop_to_the_heartbeat(body):
    """The upload is still stored, and the heartbeat still carries the Stop."""
    owner = _Stoppable(body=body, stopped=True)
    plane = RecordPlane(owner)
    control = client_of(plane)
    heart = _heart(control)
    try:
        _upload(control)
        assert (control.cancel_requested, heart.cancel_requested) == (False, False)
        _beat_once(heart)
    finally:
        control.close()

    assert plane.numbers() == [1]
    assert control.cancel_requested is False
    assert heart.cancel_requested is True
    assert owner.beats == [True]


def test_the_turn_is_interrupted_on_an_uploads_answer_before_its_next_heartbeat():
    """The relay loop stops the CLI on the answer, while the heartbeat waits out its interval."""
    owner = _Stoppable()
    plane = RecordPlane(owner)
    control = client_of(plane)
    heart = _heart(control)
    interrupted = threading.Event()

    class Stream:
        closed = False

        def frames(self):
            # Bounded, so a turn nobody interrupts ends as completed instead of hanging.
            for index in range(2000):
                if interrupted.is_set():
                    yield {"kind": "result", "status": "cancelled", "exit_code": 130}
                    return
                if index == 10:
                    owner.stopped = True
                yield {"kind": "event", "event_type": "message", "payload": {"text": f"{index}"}}
                time.sleep(0.005)
            yield {"kind": "result", "status": "completed", "exit_code": 0}

        def close(self):
            self.closed = True

    supervisor = Mock()
    supervisor.start_shared_turn.return_value = stream = Stream()
    supervisor.interrupt_shared.side_effect = lambda *_args, **_kwargs: interrupted.set()
    job = SimpleNamespace(
        job_id="ajob_stop",
        thread_id="athr_stop",
        task_prompt="work",
        prompt_lead=(0, 0),
        model="m",
        reasoning_effort=None,
    )
    heart.start()
    try:
        # The first renewal goes out at once and finds no Stop; the next is 30 s away.
        deadline = time.monotonic() + WAIT_S
        while not owner.beats and time.monotonic() < deadline:
            time.sleep(0.01)
        assert owner.beats == [False]
        started = time.monotonic()
        code, _tail, _errors, result, _reported = turn_stream._stream_shared_agent_turn(
            supervisor=supervisor,
            job=job,
            control=control,
            heart=heart,
            lease_token="lease",
            timeout_s=600,
        )
        elapsed = time.monotonic() - started
    finally:
        heart.stop()
        control.close()

    assert code == 130
    assert result == {"kind": "result", "status": "cancelled", "exit_code": 130}
    supervisor.interrupt_shared.assert_called_once_with("athr_stop", token="lease")
    assert "cancelled_by_owner" in [span.name for span in plane.spans()]
    assert owner.beats == [False], "no renewal brought the Stop"
    assert elapsed < attempt_lease.HEARTBEAT_INTERVAL_S
    assert stream.closed
