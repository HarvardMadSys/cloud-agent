"""The runner's ordered event sender, against a control plane on a mock wire."""

from __future__ import annotations

import json
import threading
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from tests.support.event_uploads import event_json

from cloud_agent_host import control_plane_client, event_sender
from cloud_agent_host.claimed_job import LeaseLost
from cloud_agent_host.control_plane_client import ControlPlane
from cloud_agent_host.normalized_event import NormalizedEvent
from cloud_agent_host.reply_preview import REPLY_PREVIEW
from cloud_agent_host.runtimes import ClaudeCodeRuntime
from cloud_agent_shared.secret_redaction import SecretRedactor
from cloud_agent_shared.shared_protocol import (
    RESIDENCY_GITHUB_CREDENTIAL_PREFIX,
    RESIDENCY_MCP_CREDENTIAL_PREFIX,
    RESIDENCY_MODEL_CREDENTIAL_PREFIX,
)

_WAIT_S = 5.0


class _Plane:
    """A control plane that records every request, answering with ``answer``."""

    def __init__(self, answer: Any = None) -> None:
        self.answer = answer or (lambda _request: None)
        self.requests: list[tuple[str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        endpoint = request.url.path.removeprefix("/v1/agent/worker/jobs/ajob_1/")
        self.requests.append((endpoint, json.loads(request.content) if request.content else None))
        answer = self.answer(request)
        return (
            answer if isinstance(answer, httpx.Response) else httpx.Response(answer or 201, json={})
        )

    def endpoints(self) -> list[str]:
        return [endpoint for endpoint, _body in self.requests]

    def uploads(self) -> list[list[int]]:
        """The numbers each event upload carried, in the order they were sent."""
        return [
            [event["event_seq"] for event in body["events"]]
            for endpoint, body in self.requests
            if endpoint == "events:batch"
        ]

    def events(self) -> list[dict[str, Any]]:
        """Every event an upload the control plane stored carried, in order."""
        return [
            event
            for endpoint, body in self.requests
            if endpoint == "events:batch"
            for event in body["events"]
        ]


class _Held:
    """Hold the first upload on the wire until the test lets it go."""

    def __init__(self, then: Any = None) -> None:
        self.arrived = threading.Event()
        self.release = threading.Event()
        self.then = then or (lambda _request: None)

    def __call__(self, request: httpx.Request) -> Any:
        if not self.arrived.is_set():
            self.arrived.set()
            assert self.release.wait(_WAIT_S), "the test never released the first upload"
        return self.then(request)


def _control(plane: _Plane) -> ControlPlane:
    """A real worker client whose only wire is ``plane``."""
    control = ControlPlane("https://control.test", "test-token")
    control.close()
    control._client = httpx.Client(timeout=30, transport=httpx.MockTransport(plane))
    control.job_id = "ajob_1"
    return control


def _event(index: int, event_type: str = "message") -> NormalizedEvent:
    return NormalizedEvent(event_type, {"text": f"part {index}"})


def _virtual_clock(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Make the sender's retry waits advance a fake clock instead of real time."""
    clock = SimpleNamespace(now=0.0, sleeps=[])

    def sleep(seconds: float) -> None:
        clock.sleeps.append(seconds)
        clock.now += seconds

    monkeypatch.setattr(control_plane_client.time, "monotonic", lambda: clock.now)
    monkeypatch.setattr(control_plane_client.time, "sleep", sleep)
    return clock


def test_an_idle_sender_waits_briefly_for_the_events_that_follow(monkeypatch):
    """Events reported together share one upload; a drain cuts the wait short."""
    monkeypatch.setattr(event_sender, "_EVENT_BATCH_LINGER_S", _WAIT_S)
    plane = _Plane()
    control = _control(plane)
    try:
        for index in range(10):
            control.append_event(_event(index))
        control.flush()
    finally:
        control.close()

    assert plane.endpoints() == ["events:batch"]
    assert plane.uploads() == [list(range(1, 11))]
    assert [event["payload"]["text"] for event in plane.events()] == [
        f"part {index}" for index in range(10)
    ]


def test_events_reach_the_control_plane_without_a_drain(monkeypatch):
    monkeypatch.setattr(event_sender, "_EVENT_BATCH_LINGER_S", 0.01)
    stored = threading.Event()
    plane = _Plane(lambda _request: stored.set())
    control = _control(plane)
    try:
        control.append_event(_event(0))
        assert stored.wait(_WAIT_S)
    finally:
        control.close()

    assert plane.uploads() == [[1]]


# ── events that nothing waits for ─────────────────────────────────────


def test_a_quiet_event_goes_with_the_next_event_and_brings_no_upload_of_its_own():
    plane = _Plane()
    control = _control(plane)
    try:
        for index in range(3):
            control.append_quietly(_event(index, "stage"))
        control.flush()  # a turn does this before its prompt: it neither sends nor waits
        assert plane.requests == []
        control.append_event(_event(3))
        control.flush()
        control.append_quietly(_event(4, "stage"))
        control.flush()
    finally:
        control.close()

    assert plane.uploads() == [[1, 2, 3, 4]]
    assert [event["event_type"] for event in plane.events()] == ["stage"] * 3 + ["message"]


def test_a_quiet_event_that_nothing_takes_along_goes_by_itself(monkeypatch):
    """So the stage in which a process dies is known, if it was in it for a while."""
    monkeypatch.setattr(event_sender, "_EVENT_QUIET_S", 0.05)
    stored = threading.Event()
    plane = _Plane(lambda _request: stored.set())
    control = _control(plane)
    try:
        control.append_quietly(_event(0, "stage"))
        assert stored.wait(_WAIT_S)
        stored.clear()
        control.append_quietly(_event(1, "stage"))
        assert stored.wait(_WAIT_S)
    finally:
        control.close()

    assert plane.uploads() == [[1], [2]]


@pytest.mark.parametrize("ending", ["finish", "release_turn"])
def test_a_write_that_ends_the_attempt_delivers_the_quiet_events_first(ending):
    plane = _Plane()
    control = _control(plane)
    try:
        control.append_quietly(_event(0, "stage"))
        if ending == "finish":
            control.finish("failed", "no sandbox")
        else:
            control.release_turn("host_restarting")
    finally:
        control.close()

    assert plane.endpoints()[0] == "events:batch"
    assert len(plane.endpoints()) == 2
    assert plane.uploads() == [[1]]


def test_a_quiet_event_leaves_a_failure_for_the_next_append():
    answers = iter([422])
    plane = _Plane(lambda _request: next(answers, None))
    control = _control(plane)
    try:
        control.append_event(_event(0))
        _given_up(control)
        control.append_quietly(_event(1, "stage"))
        with pytest.raises(httpx.HTTPStatusError):
            control.append_event(_event(2))
        control.flush()
    finally:
        control.close()

    assert plane.uploads() == [[1], [2, 3]]


def test_a_refused_upload_of_quiet_events_alone_fails_nothing(monkeypatch):
    monkeypatch.setattr(event_sender, "_EVENT_QUIET_S", 0.01)
    answers = iter([422])
    refused = threading.Event()

    def answer(_request: httpx.Request) -> int | None:
        refused.set()
        return next(answers, None)

    plane = _Plane(answer)
    control = _control(plane)
    try:
        control.append_quietly(_event(0, "stage"))
        assert refused.wait(_WAIT_S)
        control.append_event(_event(1))
        control.flush()
    finally:
        control.close()

    assert plane.uploads() == [[1], [2]]


def test_a_lease_that_an_upload_of_quiet_events_finds_lost_is_lost(monkeypatch):
    monkeypatch.setattr(event_sender, "_EVENT_QUIET_S", 0.01)
    plane = _Plane(lambda _request: 409)
    control = _control(plane)
    try:
        control.append_quietly(_event(0, "stage"))
        _given_up(control)
        assert control.lease_lost is True
        control.append_quietly(_event(1, "stage"))
        with pytest.raises(LeaseLost):
            control.append_event(_event(2))
    finally:
        control.close()

    assert plane.uploads() == [[1]]


def test_a_quiet_event_without_room_is_dropped_and_takes_no_number(monkeypatch):
    monkeypatch.setattr(event_sender, "_EVENT_QUEUE_MAX_EVENTS", 1)
    held = _Held()
    plane = _Plane(held)
    control = _control(plane)
    try:
        control.append_event(_event(0))
        assert held.arrived.wait(_WAIT_S)
        control.append_event(_event(1))
        control.append_quietly(_event(2, "stage"))
        held.release.set()
        control.flush()
        control.append_event(_event(3))
        control.flush()
    finally:
        control.close()

    assert [event["event_seq"] for event in plane.events()] == [1, 2, 3]
    assert [event["event_type"] for event in plane.events()] == ["message"] * 3


def test_an_append_waits_for_room_that_quiet_events_take(monkeypatch):
    monkeypatch.setattr(event_sender, "_EVENT_QUEUE_MAX_EVENTS", 1)
    plane = _Plane()
    control = _control(plane)
    try:
        control.append_quietly(_event(0, "stage"))
        control.append_event(_event(1))
        control.flush()
    finally:
        control.close()

    assert [event["event_seq"] for event in plane.events()] == [1, 2]


# ── how much one upload holds ─────────────────────────────────────────


def _held_back(*events: NormalizedEvent) -> _Plane:
    """Upload ``events`` queued behind one upload held on the wire, and return the wire."""
    held = _Held()
    plane = _Plane(held)
    control = _control(plane)
    try:
        control.append_event(_event(0))
        assert held.arrived.wait(_WAIT_S)
        for event in events:
            control.append_event(event)
        held.release.set()
        control.flush()
    finally:
        control.close()
    return plane


def test_an_upload_carries_at_most_its_number_of_events():
    """Events reported during a slow upload share the next ones, up to the cap."""
    plane = _held_back(*(_event(index) for index in range(1, 251)))

    assert [len(upload) for upload in plane.uploads()] == [1, 100, 100, 50]
    assert [event["event_seq"] for event in plane.events()] == list(range(1, 252))


def test_an_upload_carries_at_most_its_bytes_and_a_larger_event_goes_alone():
    large = "x" * (100 * 1024)
    plane = _held_back(
        *(NormalizedEvent("tool_result", {"content": large}) for _ in range(3)),
        NormalizedEvent("tool_result", {"content": large * 3}),
    )

    assert plane.uploads() == [[1], [2, 3], [4], [5]]
    for _endpoint, body in plane.requests[1:3]:
        encoded = [
            json.dumps(event, ensure_ascii=False, separators=(",", ":")) for event in body["events"]
        ]
        assert sum(len(item.encode()) for item in encoded) <= 256 * 1024


def test_an_append_raises_what_the_sender_gave_up_on_once(monkeypatch):
    """An append waiting for room learns of the refused upload, and its event is still sent."""
    monkeypatch.setattr(event_sender, "_EVENT_QUEUE_MAX_EVENTS", 1)
    refused = threading.Event()
    held = _Held(lambda _request: None if refused.is_set() else 422)
    plane = _Plane(held)
    control = _control(plane)
    try:
        control.append_event(_event(0))
        assert held.arrived.wait(_WAIT_S)
        control.append_event(_event(1))
        timer = threading.Timer(0.05, held.release.set)
        timer.start()
        with pytest.raises(httpx.HTTPStatusError) as raised:
            # The sender holds its fill, so this waits until the upload ahead is refused.
            control.append_event(_event(2))
        timer.join()
        assert raised.value.response.status_code == 422
        refused.set()
        # The turn that sees the failure still reports it through the same sender.
        control.append_event(NormalizedEvent("error", {"text": "events could not be recorded"}))
        control.flush()
    finally:
        control.close()

    # 2 waited behind the refused upload; 3 is the append that raised the refusal.
    assert plane.uploads() == [[1], [3], [4]]
    assert plane.events()[-1]["event_type"] == "error"


def _given_up(control: ControlPlane) -> None:
    """Wait until the sender has given up on an upload and holds why."""
    sender = control._events
    with sender._state:
        assert sender._state.wait_for(lambda: sender._failure is not None, timeout=_WAIT_S)


def test_the_error_a_turn_reports_after_an_upload_was_given_up_on_is_still_sent():
    """The append that learns of the failure still queues its event."""
    answers = iter([422])
    plane = _Plane(lambda _request: next(answers, None))
    control = _control(plane)
    try:
        control.append_event(_event(0))
        _given_up(control)
        with pytest.raises(httpx.HTTPStatusError) as raised:
            control.append_event(NormalizedEvent("error", {"text": "shared turn failed"}))
        assert raised.value.response.status_code == 422
        control.finish("failed", "shared turn failed")
    finally:
        control.close()

    assert plane.endpoints() == ["events:batch", "events:batch", "finish"]
    assert plane.uploads() == [[1], [2]]
    sent = plane.events()[-1]
    sent.pop("occurred_at")
    assert sent == {
        "event_type": "error",
        "payload": {"text": "shared turn failed"},
        "event_seq": 2,
    }


@pytest.mark.parametrize("bound", ["_EVENT_QUEUE_MAX_EVENTS", "_EVENT_QUEUE_MAX_BYTES"])
def test_an_append_waits_while_the_sender_holds_its_fill(monkeypatch, bound):
    """The queue is bounded by count and by bytes, so a stuck sender still pushes back."""
    size = len(event_json("message", {"text": "part 1"}, 1))
    monkeypatch.setattr(event_sender, bound, 2 if bound.endswith("EVENTS") else 2 * size)
    held = _Held()
    plane = _Plane(held)
    control = _control(plane)
    try:
        control.append_event(_event(0))
        assert held.arrived.wait(_WAIT_S)
        control.append_event(_event(1))
        control.append_event(_event(2))
        waiting = threading.Thread(target=control.append_event, args=(_event(3),))
        waiting.start()
        waiting.join(0.05)
        assert waiting.is_alive(), "the append went past a full queue"
        held.release.set()
        waiting.join(_WAIT_S)
        assert not waiting.is_alive()
        control.flush()
    finally:
        control.close()

    assert [event["event_seq"] for event in plane.events()] == [1, 2, 3, 4]


def test_a_lost_lease_fails_every_later_append_and_the_finish():
    plane = _Plane(lambda request: 409 if request.url.path.endswith(":batch") else None)
    control = _control(plane)
    try:
        control.append_event(_event(0))
        with pytest.raises(LeaseLost):
            control.flush()
        assert control.lease_lost is True
        with pytest.raises(LeaseLost):
            control.append_event(_event(1))
        with pytest.raises(LeaseLost):
            control.finish("failed", "the lease is gone")
    finally:
        control.close()

    assert plane.endpoints() == ["events:batch"], "nothing more is sent once the lease is lost"


def test_a_given_up_upload_is_retried_whole_within_its_budget(monkeypatch):
    clock = _virtual_clock(monkeypatch)
    tries: list[float] = []

    def refuse(request: httpx.Request) -> None:
        tries.append(clock.now)
        raise httpx.ConnectError("refused", request=request)

    plane = _Plane(refuse)
    control = _control(plane)
    try:
        control.append_event(_event(0))
        control.append_event(_event(1))
        with pytest.raises(httpx.ConnectError):
            control.flush()
    finally:
        control.close()

    assert len(tries) > 2
    assert all(upload == plane.uploads()[0] for upload in plane.uploads())
    assert clock.now <= control_plane_client._EVENT_RETRY_BUDGET_S


@pytest.mark.parametrize("status", [429, 502, 520, 521, 522, 523, 524])
def test_an_upload_a_proxy_refused_is_sent_again(monkeypatch, status):
    _virtual_clock(monkeypatch)
    answers = [status, 201]
    plane = _Plane(lambda _request: answers.pop(0))
    control = _control(plane)
    try:
        control.append_event(_event(0))
        control.flush()
    finally:
        control.close()

    assert plane.uploads() == [[1], [1]]


def test_a_sender_that_stops_does_not_sit_out_a_long_rate_limit(monkeypatch):
    clock = _virtual_clock(monkeypatch)
    plane = _Plane(lambda _request: httpx.Response(429, headers={"Retry-After": "30"}))
    control = _control(plane)
    try:
        with pytest.raises(httpx.HTTPStatusError):
            control._upload([event_json("message", {"text": "a"}, 1)], lambda: clock.now >= 1)
    finally:
        control.close()

    assert clock.now < 2


_LEASE_S = 120.0


class _Outage:
    """A control plane that is away for a while, on the test's clock, and notes each try."""

    def __init__(self, clock: SimpleNamespace, *, until: float, renews: bool = False) -> None:
        self.clock = clock
        self.until = until
        self.renews = renews
        self.tries: list[tuple[float, float]] = []

    def __call__(self, request: httpx.Request) -> int | None:
        renewal = request.url.path.endswith("heartbeat")
        if not renewal:
            self.tries.append((self.clock.now, request.extensions["timeout"]["read"]))
        if self.clock.now >= self.until or (renewal and self.renews):
            return None
        if self.renews:
            return 503
        raise httpx.ConnectError("refused", request=request)


@pytest.mark.parametrize("away", [30.0, 75.0, 110.0])
def test_events_outlast_a_control_plane_that_is_away_for_less_than_the_lease(monkeypatch, away):
    clock = _virtual_clock(monkeypatch)
    outage = _Outage(clock, until=0.0)
    plane = _Plane(outage)
    control = _control(plane)
    try:
        control.heartbeat(_LEASE_S)
        outage.until = away
        control.append_event(_event(0))
        control.append_event(_event(1))
        control.flush()
        assert control.lease_lost is False
    finally:
        control.close()

    assert away <= clock.now <= away + control_plane_client._RETRY_MAX_DELAY_S
    assert plane.uploads()[-1] == [1, 2]


@pytest.mark.parametrize("lease_s", [41.0, _LEASE_S, 900.0])
@pytest.mark.parametrize("began", [0.0, 0.5, 25.0])
def test_events_are_given_up_on_as_a_lost_lease_when_it_runs_out(monkeypatch, began, lease_s):
    """The turn has to stop with its lease, and not before: no try goes on past its end."""
    clock = _virtual_clock(monkeypatch)
    outage = _Outage(clock, until=0.0)
    control = _control(_Plane(outage))
    try:
        control.heartbeat(lease_s)
        outage.until = float("inf")
        clock.now = began
        with pytest.raises(LeaseLost):
            control.append_event(_event(0))
            control.flush()
        assert control.lease_lost is True
        assert clock.now == lease_s
        with pytest.raises(LeaseLost):
            control.append_event(_event(1))
    finally:
        control.close()

    assert all(
        at + timeout <= lease_s + control_plane_client._EVENT_LAST_TRY_S
        for at, timeout in outage.tries
    )


def _renew_every_30s(monkeypatch, clock: SimpleNamespace, control: ControlPlane, lease_s: float):
    """Renew the lease at 30, 60, 90 ... seconds, as the turn's heartbeat does."""
    sleep = control_plane_client.time.sleep
    due = [30.0]

    def renewing(seconds: float) -> None:
        end = clock.now + seconds
        while due[0] <= end:
            sleep(due[0] - clock.now)
            control.heartbeat(lease_s)
            due[0] += 30.0
        sleep(end - clock.now)

    monkeypatch.setattr(control_plane_client.time, "sleep", renewing)


@pytest.mark.parametrize("lease_s", [41.0, _LEASE_S, 900.0])
def test_events_refused_under_a_renewed_lease_end_the_turn_soon(monkeypatch, lease_s):
    """However long the lease is: a Stop and the turn's time limit wait for this too."""
    clock = _virtual_clock(monkeypatch)
    outage = _Outage(clock, until=0.0, renews=True)
    control = _control(_Plane(outage))
    control.heartbeat(lease_s)
    _renew_every_30s(monkeypatch, clock, control, lease_s)
    budget = control_plane_client._EVENT_RETRY_BUDGET_S
    try:
        outage.until = float("inf")
        control.append_event(_event(0))
        with pytest.raises(httpx.HTTPStatusError):
            control.flush()
        assert clock.now == 30.0 + budget

        # The upload after that is of the turn's own error.
        control.append_event(_event(1, "error"))
        with pytest.raises(httpx.HTTPStatusError):
            control.flush()
        assert clock.now == 30.0 + 2 * budget
        assert control.lease_lost is False
    finally:
        control.close()


@pytest.mark.parametrize("lease_s", [41.0, _LEASE_S])
def test_events_refused_for_less_than_that_are_stored(monkeypatch, lease_s):
    clock = _virtual_clock(monkeypatch)
    outage = _Outage(clock, until=0.0, renews=True)
    plane = _Plane(outage)
    control = _control(plane)
    control.heartbeat(lease_s)
    _renew_every_30s(monkeypatch, clock, control, lease_s)
    try:
        outage.until = 80.0
        control.append_event(_event(0))
        control.flush()
        assert 80.0 <= clock.now < 90.0
        assert plane.uploads()[-1] == [1]
    finally:
        control.close()


def test_a_renewal_answered_as_the_outage_begins_does_not_shorten_it(monkeypatch):
    clock = _virtual_clock(monkeypatch)
    outage = _Outage(clock, until=0.0)
    plane = _Plane(outage)
    control = _control(plane)
    control.heartbeat(_LEASE_S)
    sleep = control_plane_client.time.sleep

    def answered_once(seconds: float) -> None:
        sleep(seconds)
        if clock.now == 1.0:
            outage.renews = True
            control.heartbeat(_LEASE_S)
            outage.renews = False

    monkeypatch.setattr(control_plane_client.time, "sleep", answered_once)
    try:
        outage.until = 100.0
        control.append_event(_event(0))
        control.flush()
        assert clock.now >= 100.0
        assert plane.uploads()[-1] == [1]
    finally:
        control.close()


def test_events_get_their_time_after_a_long_outage_too(monkeypatch):
    """The control plane is back and renews the lease, and takes events some seconds later."""
    clock = _virtual_clock(monkeypatch)
    outage = _Outage(clock, until=0.0, renews=True)
    plane = _Plane(outage)
    control = _control(plane)
    control.heartbeat(_LEASE_S)
    sleep = control_plane_client.time.sleep

    def back_at_110(seconds: float) -> None:
        sleep(seconds)
        if clock.now >= 110.0 and control._lease[1] == 0.0:
            control.heartbeat(_LEASE_S)

    monkeypatch.setattr(control_plane_client.time, "sleep", back_at_110)
    try:
        outage.until = 150.0
        control.append_event(_event(0))
        control.flush()
        assert clock.now >= 150.0
        assert plane.uploads()[-1] == [1]
    finally:
        control.close()


def test_finish_stores_the_turns_events_and_preview_tails_before_it_ends():
    """The error a failing turn reported precedes its end, and a held-back tail is not lost."""
    plane = _Plane()
    control = _control(plane)
    control.add_secrets({"TOKEN": "supersecretvalue"})
    try:
        # "super" might begin the secret, so the preview redactor holds it back.
        control.append_event(
            NormalizedEvent("message_delta", {"preview_id": "p1", "delta": "hello super"})
        )
        control.append_event(NormalizedEvent("error", {"text": "the agent exited"}))
        control.finish("failed", "the agent exited")
    finally:
        control.close()

    assert plane.endpoints()[-1] == "finish"
    assert [(event["event_type"], event["payload"]) for event in plane.events()] == [
        ("message_delta", {"preview_id": "p1", "delta": "hello "}),
        ("error", {"text": "the agent exited"}),
        ("message_delta", {"preview_id": "p1", "delta": "super"}),
    ]
    assert [event["event_seq"] for event in plane.events()] == [1, 2, 3]


#: The residency's placeholder credentials, built so a secret scanner never
#: sees a literal. Each begins with "a", two with "am".
_RESIDENCY_SECRETS = {
    name: prefix + "-".join([name, "0123456789" * 2])
    for name, prefix in (
        ("model_credential", RESIDENCY_MODEL_CREDENTIAL_PREFIX),
        ("github_credential", RESIDENCY_GITHUB_CREDENTIAL_PREFIX),
        ("mcp_credential", RESIDENCY_MCP_CREDENTIAL_PREFIX),
    )
}


def _claude(kind: str, **fields: Any) -> str:
    return json.dumps({"type": kind, **fields, "session_id": "s", "parent_tool_use_id": None})


def _streamed_answer(message_id: str, tokens: list[tuple[float, str]]) -> list[tuple[float, str]]:
    """One answer as Claude Code streams it: ``(time, line)`` for each line."""
    first, last = tokens[0][0], tokens[-1][0]
    stream = [
        (first, {"type": "message_start", "message": {"id": message_id, "content": []}}),
        (first, {"type": "content_block_start", "index": 0, "content_block": {"type": "text"}}),
        *(
            (
                at,
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "text_delta", "text": token},
                },
            )
            for at, token in tokens
        ),
    ]
    complete = {
        "id": message_id,
        "content": [{"type": "text", "text": "".join(t for _, t in tokens)}],
    }
    return [
        *((at, _claude("stream_event", event=event)) for at, event in stream),
        (last, _claude("assistant", message=complete)),
    ]


def test_a_finished_answer_sends_nothing_after_the_turns_result():
    """The tail a completed preview's redactor holds back is not sent at the attempt's end."""
    read = {"type": "tool_use", "id": "toolu_1", "name": "Read", "input": {"file_path": "a"}}
    output = {"type": "tool_result", "tool_use_id": "toolu_1", "content": "print(1)"}
    lines = [
        *_streamed_answer("msg_1", [(0.0, "I will read"), (1.0, " a"), (1.05, " file.")]),
        (2.0, _claude("assistant", message={"id": "msg_1", "content": [read]})),
        (2.5, _claude("user", message={"content": [output]})),
        *_streamed_answer("msg_2", [(3.0, "I"), (4.0, " am"), (4.05, " done.")]),
        (4.1, _claude("result", subtype="success", is_error=False, result="I am done.")),
    ]
    clock = SimpleNamespace(now=0.0)
    runtime = ClaudeCodeRuntime(clock=lambda: clock.now)
    plane = _Plane()
    control = _control(plane)
    control.add_secrets(_RESIDENCY_SECRETS)
    try:
        for at, line in lines:
            clock.now = at
            if (event := runtime.parse_event(line)) is not None:
                control.append_event(event)
        control.finish("succeeded")
    finally:
        control.close()

    stored = [(event["event_type"], event["payload"]) for event in plane.events()]
    assert stored[-1][0] == "lifecycle"
    assert stored[-1][1]["phase"] == "result", "nothing is stored after the turn's result"
    completed: dict[str, str] = {}
    shown: dict[str, str] = {}
    for event_type, payload in stored:
        if payload.get("protocol") == REPLY_PREVIEW:
            assert payload["preview_id"] not in completed, "a piece follows its complete answer"
            assert payload["delta"], "an empty piece is sent"
            shown[payload["preview_id"]] = shown.get(payload["preview_id"], "") + payload["delta"]
        elif event_type == "message":
            completed[payload["preview_id"]] = payload["text"]
    assert completed == {"msg_1:0": "I will read a file.", "msg_2:0": "I am done."}
    # The preview showed what came before the held tail.
    assert shown == {"msg_1:0": "I will read ", "msg_2:0": "I "}


def test_a_piece_held_back_whole_is_sent_with_the_piece_after_it():
    """A piece that might begin a credential is not sent empty, and loses nothing."""
    plane = _Plane()
    control = _control(plane)
    control.add_secrets(_RESIDENCY_SECRETS)
    try:
        for delta in ("am", " here", " am"):
            control.append_event(
                NormalizedEvent(
                    "raw", {"protocol": REPLY_PREVIEW, "preview_id": "p", "delta": delta}
                )
            )
        # A stream that was never completed, such as a stopped turn's answer,
        # still gets the tail its redactor held back when the attempt ends.
        control.finish("cancelled")
    finally:
        control.close()

    assert [event["payload"]["delta"] for event in plane.events()] == ["am here", " ", "am"]
    assert [event["event_seq"] for event in plane.events()] == [1, 2, 3]


def test_a_drain_that_was_given_up_on_still_ends_the_attempt(monkeypatch):
    """An event that cannot be recorded must not strand the attempt as running."""
    clock = _virtual_clock(monkeypatch)

    def refuse_events(request: httpx.Request) -> None:
        if request.url.path.endswith(":batch"):
            raise httpx.ConnectError("refused", request=request)

    plane = _Plane(refuse_events)
    control = _control(plane)
    try:
        control.append_event(NormalizedEvent("error", {"text": "the agent exited"}))
        control.finish("failed", "the agent exited")
    finally:
        control.close()

    assert plane.endpoints()[-1] == "finish"
    assert plane.endpoints().count("events:batch") > 2
    assert clock.now <= control_plane_client._EVENT_RETRY_BUDGET_S


@pytest.mark.parametrize("refusals", [1, None], ids=["refused-once", "always-refused"])
def test_a_sender_that_could_not_start_never_leaves_the_finish_waiting(monkeypatch, refusals):
    """A sending thread that could not be started is not kept as the sender."""
    start = threading.Thread.start
    refused: list[threading.Thread] = []

    def refuse_the_sender(thread: threading.Thread) -> None:
        if thread.name == "agent-event-sender" and (refusals is None or len(refused) < refusals):
            refused.append(thread)
            raise RuntimeError("can't start new thread")
        start(thread)

    monkeypatch.setattr(threading.Thread, "start", refuse_the_sender)
    plane = _Plane()
    control = _control(plane)
    try:
        with pytest.raises(RuntimeError, match="can't start new thread"):
            control.append_event(NormalizedEvent("error", {"text": "the agent exited"}))
        finishing = threading.Thread(
            target=control.finish, args=("failed", "the agent exited"), daemon=True
        )
        finishing.start()
        finishing.join(_WAIT_S)
        assert not finishing.is_alive(), "the finish waited for a sender that never ran"
    finally:
        control.close()

    if refusals is None:
        assert len(refused) == 2, "the append and the drain each tried to start one"
        assert plane.endpoints() == ["finish"]
    else:
        assert plane.endpoints() == ["events:batch", "finish"]
        assert [(event["event_type"], event["event_seq"]) for event in plane.events()] == [
            ("error", 1)
        ]


def test_an_event_is_redacted_when_it_is_reported_not_when_it_is_sent():
    held = _Held()
    plane = _Plane(held)
    control = _control(plane)
    control._secret_values = {"TOKEN": "supersecretvalue"}
    control._redactor = SecretRedactor(control._secret_values)
    try:
        control.append_event(_event(0))
        assert held.arrived.wait(_WAIT_S)
        payload = {"content": "TOKEN=supersecretvalue"}
        control.append_event(NormalizedEvent("tool_result", payload))
        # Neither a redactor swapped afterwards nor a changed payload reaches the upload.
        control._redactor = SecretRedactor({})
        payload["content"] = "changed after it was reported"
        held.release.set()
        control.flush()
    finally:
        control.close()

    assert plane.events()[1]["payload"] == {"content": "TOKEN=[secret:TOKEN]"}


def test_writes_that_end_or_interleave_with_the_log_follow_the_events_before_them():
    """The terminal endpoints write events of their own, and a release ends the attempt."""
    plane = _Plane()
    control = _control(plane)
    try:
        control.append_event(NormalizedEvent("lifecycle", {"phase": "started"}))
        control.suspend_terminals("workspace_preparing")
        control.append_event(NormalizedEvent("lifecycle", {"phase": "checked_out"}))
        control.resume_terminals()
        control.append_event(NormalizedEvent("lifecycle", {"phase": "setup"}))
        control.release_turn("sandbox_busy")
    finally:
        control.close()

    assert plane.endpoints() == [
        "events:batch",
        "terminals/suspend",
        "events:batch",
        "terminals/resume",
        "events:batch",
        "release",
    ]


def test_closing_stops_the_sender_and_drops_what_it_still_holds():
    held = _Held()
    plane = _Plane(held)
    control = _control(plane)
    control.append_event(_event(0))
    assert held.arrived.wait(_WAIT_S)
    control.append_event(_event(1))
    sender = control._events._thread
    assert sender is not None
    control.close()
    held.release.set()
    sender.join(_WAIT_S)

    assert not sender.is_alive()
    assert plane.uploads() == [[1]]
