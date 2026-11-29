"""An owner's Stop, read off the answers to a turn's event uploads.

The control plane answers each event upload with whether the job has been asked
to stop. While a turn's output flows its events are uploaded every few hundred
milliseconds, and its lease is renewed every 30 seconds, so the answer brings a
Stop long before the heartbeat does. These pin how the runner reads it: an
answer that says so stops the turn with no heartbeat; an answer that does not
say so, from a control plane before the field or with a body that is not JSON,
is no Stop and leaves the heartbeat to decide, as before; and a Stop once seen
stays seen. The last one measures how much sooner the Stop is seen.
"""

from __future__ import annotations

import json
import random
import statistics
import threading
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock

import httpx
import pytest

from cloud_agent_host.control_plane_client import ControlPlane
from cloud_agent_host.runtimes import NormalizedEvent
from cloud_agent_host.service import attempt_lease
from cloud_agent_host.turn import turn_stream

if TYPE_CHECKING:
    from collections.abc import Callable

_WAIT_S = 5.0


class _Plane:
    """A control plane on a mock wire, answering as the job's Stop stands.

    ``stopped`` says whether the owner has pressed Stop (by default, whether
    :meth:`stop` was called). A plane that ``answers_stop`` says so in its
    upload answers, as this release does; one that does not answers as a
    control plane from before the field. ``body`` replaces an upload's JSON
    answer with these bytes. Heartbeats always answer the flag.
    """

    def __init__(
        self,
        *,
        stopped: Callable[[], bool] | None = None,
        answers_stop: bool = True,
        body: bytes | None = None,
    ) -> None:
        self._owner = threading.Event()
        self.stopped = stopped or self._owner.is_set
        self.answers_stop = answers_stop
        self.body = body
        #: False for a control plane from before the batch route.
        self.batches = True
        self.requests: list[str] = []
        self.events: list[tuple[str, Any]] = []
        self.beats: list[bool] = []

    def stop(self) -> None:
        """The owner presses Stop."""
        self._owner.set()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        endpoint = request.url.path.rsplit("/", 1)[-1]
        self.requests.append(endpoint)
        if endpoint == "heartbeat":
            self.beats.append(self.stopped())
            body = {"ok": True, "state": "running", "cancel_requested": self.beats[-1]}
            return httpx.Response(200, json=body)
        if endpoint == "events:batch" and not self.batches:
            return httpx.Response(404, json={"detail": "Not Found"})
        if endpoint not in {"events", "events:batch"}:
            return httpx.Response(200, json={})
        sent = json.loads(request.content)
        events = sent["events"] if endpoint == "events:batch" else [sent]
        self.events.extend((event["event_type"], event["payload"]) for event in events)
        if self.body is not None:
            return httpx.Response(201, content=self.body)
        answer: dict[str, Any] = (
            {"event_ids": list(range(len(events)))}
            if endpoint == "events:batch"
            else {"event_id": 1}
        )
        if self.answers_stop:
            answer["cancel_requested"] = self.stopped()
        return httpx.Response(201, json=answer)


def _control(plane: _Plane) -> ControlPlane:
    """A real worker client whose only wire is ``plane``."""
    control = ControlPlane("https://control.test", "test-token")
    control.close()
    control._client = httpx.Client(timeout=30, transport=httpx.MockTransport(plane))
    control.job_id = "ajob_stop"
    return control


def _heart(control: ControlPlane) -> attempt_lease.Heartbeater:
    """The turn's heartbeat, at its real interval; a test starts it only if it says so."""
    return attempt_lease.Heartbeater(control, ttl=120, interval=attempt_lease.HEARTBEAT_INTERVAL_S)


def _upload(control: ControlPlane, text: str = "more output") -> None:
    """Report one event and wait until the control plane has stored it."""
    control.append_event(NormalizedEvent("message", {"text": text}))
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


def test_an_upload_answering_a_stop_surfaces_it_without_a_heartbeat():
    plane = _Plane()
    control = _control(plane)
    heart = _heart(control)
    try:
        _upload(control, "working")
        assert (control.cancel_requested, heart.cancel_requested) == (False, False)
        plane.stop()
        _upload(control, "still working")
    finally:
        control.close()

    assert control.cancel_requested is True
    assert heart.cancel_requested is True
    assert "heartbeat" not in plane.requests


@pytest.mark.parametrize(
    "answering",
    [
        pytest.param({"answers_stop": False}, id="control-plane-from-before-the-field"),
        pytest.param({"body": b"stored"}, id="not-json"),
        pytest.param({"body": b""}, id="empty"),
        pytest.param({"body": b'["cancel_requested"]'}, id="not-an-object"),
        pytest.param({"body": b'{"cancel_requested": "true"}'}, id="not-true"),
    ],
)
def test_an_answer_that_does_not_say_stop_leaves_the_stop_to_the_heartbeat(answering):
    """The upload is still stored, and the heartbeat still carries the Stop, as before."""
    plane = _Plane(**answering)
    plane.stop()
    control = _control(plane)
    heart = _heart(control)
    try:
        _upload(control)
        assert (control.cancel_requested, heart.cancel_requested) == (False, False)
        _beat_once(heart)
    finally:
        control.close()

    assert plane.events == [("message", {"text": "more output"})]
    assert control.cancel_requested is False
    assert heart.cancel_requested is True
    assert plane.beats == [True]


def test_a_stop_once_answered_stays_seen():
    """Neither an answer without the field, as from an older replica, nor a false one undoes it."""
    stopped = [True]
    plane = _Plane(stopped=lambda: stopped[0])
    control = _control(plane)
    heart = _heart(control)
    try:
        _upload(control)
        assert control.cancel_requested is True
        plane.answers_stop = False
        _upload(control)
        plane.answers_stop = True
        stopped[0] = False
        _upload(control)
        _beat_once(heart)
    finally:
        control.close()

    assert plane.beats == [False]
    assert control.cancel_requested is True
    assert heart.cancel_requested is True


def test_the_single_uploads_of_a_control_plane_without_batches_answer_the_stop_too():
    """A rolling deploy can refuse the batch at one replica and answer each event at another."""
    plane = _Plane()
    plane.batches = False
    plane.stop()
    control = _control(plane)
    try:
        _upload(control)
    finally:
        control.close()

    assert plane.requests == ["events:batch", "events"]
    assert control.cancel_requested is True


def test_the_turn_is_interrupted_on_an_uploads_answer_before_its_next_heartbeat():
    """The relay loop stops the CLI on the answer, while the heartbeat waits out its interval."""
    plane = _Plane()
    control = _control(plane)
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
                    plane.stop()
                yield {"kind": "event", "event_type": "message", "payload": {"text": f"{index}"}}
                time.sleep(0.005)
            yield {"kind": "result", "status": "completed", "exit_code": 0}

        def close(self):
            self.closed = True

    supervisor = Mock()
    supervisor.start_shared_turn.return_value = stream = Stream()
    supervisor.interrupt_shared.side_effect = lambda *_args, **_kwargs: interrupted.set()
    job = SimpleNamespace(
        thread_id="athr_stop", task_prompt="work", model="m", reasoning_effort=None
    )
    heart.start()
    try:
        # The first renewal goes out at once and finds no Stop; the next is 30 s away.
        deadline = time.monotonic() + _WAIT_S
        while not plane.beats and time.monotonic() < deadline:
            time.sleep(0.01)
        assert plane.beats == [False]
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
    assert ("lifecycle", {"phase": "cancelled_by_owner"}) in plane.events
    assert plane.beats == [False], "no renewal brought the Stop"
    assert elapsed < attempt_lease.HEARTBEAT_INTERVAL_S
    assert stream.closed


#: How often the measured turn uploads while its output flows: one upload a
#: quarter of a second. The sender itself uploads again as soon as the last
#: answer is back, or 50 ms after an idle event, so this errs slow.
_UPLOAD_EVERY_MS = 250


def _ms_until_the_stop_is_seen(stop_at_ms: int, *, answers_stop: bool) -> tuple[int, int]:
    """Virtual time from the owner's Stop until ``heart.cancel_requested``, and the renewals sent.

    The real client, heartbeat loop and interval run against a fake clock:
    between renewals the turn reports one event every ``_UPLOAD_EVERY_MS``
    and each is stored before the clock moves on. Nothing else is simulated.
    """
    clock = SimpleNamespace(ms=0)
    seen: list[int] = []
    plane = _Plane(stopped=lambda: clock.ms >= stop_at_ms, answers_stop=answers_stop)
    control = _control(plane)
    heart = _heart(control)

    class OutputFlows:
        """The heartbeat's sleep between renewals, while the turn keeps uploading."""

        def wait(self, delay: float) -> bool:
            end = clock.ms + round(delay * 1000)
            while not heart.cancel_requested:
                if clock.ms + _UPLOAD_EVERY_MS > end:
                    clock.ms = end
                    return False
                clock.ms += _UPLOAD_EVERY_MS
                _upload(control)
            seen.append(clock.ms)
            return True

    heart._stop = OutputFlows()
    try:
        heart._run()
    finally:
        control.close()
    return seen[0] - stop_at_ms, len(plane.beats)


def test_a_stop_is_seen_within_one_upload_instead_of_at_the_next_renewal():
    """Measured: the delay from a Stop to the turn seeing it, heartbeat only against both."""
    interval_ms = round(attempt_lease.HEARTBEAT_INTERVAL_S * 1000)
    # One Stop at a random moment of each of 12 equal slices of the interval.
    rng, width = random.Random(7), interval_ms // 12
    stops = [index * width + rng.randrange(1, width) for index in range(12)]

    before = [_ms_until_the_stop_is_seen(at, answers_stop=False) for at in stops]
    after = [_ms_until_the_stop_is_seen(at, answers_stop=True) for at in stops]

    heartbeat_only = [delay for delay, _beats in before]
    with_uploads = [delay for delay, _beats in after]
    print(
        f"stop seen after (ms), {len(stops)} Stops at random moments of a 30 s interval: "
        f"heartbeat only mean={statistics.mean(heartbeat_only):.0f} "
        f"max={max(heartbeat_only)}; with upload answers "
        f"mean={statistics.mean(with_uploads):.0f} max={max(with_uploads)}"
    )
    # Before: the renewal after the Stop, so half an interval on average.
    assert all(beats == 2 for _delay, beats in before)
    assert interval_ms * 0.4 < statistics.mean(heartbeat_only) < interval_ms * 0.6
    # After: the next upload's answer, and no renewal past the first.
    assert max(with_uploads) < _UPLOAD_EVERY_MS
    assert all(beats == 1 for _delay, beats in after)
