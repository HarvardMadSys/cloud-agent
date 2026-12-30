"""The sender of a turn's log, against a control plane on a mock wire."""

from __future__ import annotations

import json
import threading
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from tests.support.record_plane import RECORDS, WAIT_S, Held, RecordPlane, client_of, part, preview

from cloud_agent_host import control_plane_client, ordered_sender
from cloud_agent_host.claimed_job import LeaseLost
from cloud_agent_host.cli_events.normalized_event import NormalizedEvent
from cloud_agent_host.cli_events.stream_redaction import Row
from cloud_agent_host.ordered_sender import Batch
from cloud_agent_host.runtimes import ClaudeCodeRuntime
from cloud_agent_host.turn_log import TurnLog
from cloud_agent_shared.secret_redaction import SecretRedactor
from cloud_agent_shared.shared_protocol import (
    RESIDENCY_GITHUB_CREDENTIAL_PREFIX,
    RESIDENCY_MCP_CREDENTIAL_PREFIX,
    RESIDENCY_MODEL_CREDENTIAL_PREFIX,
)
from cloud_agent_shared.trajectory.records import End, Open

if TYPE_CHECKING:
    from cloud_agent_host.control_plane_client import ControlPlane


def _virtual_clock(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Make the sender's retry waits advance a fake clock instead of real time."""
    clock = SimpleNamespace(now=0.0, sleeps=[])

    def sleep(seconds: float) -> None:
        clock.sleeps.append(seconds)
        clock.now += seconds

    monkeypatch.setattr(control_plane_client.time, "monotonic", lambda: clock.now)
    monkeypatch.setattr(control_plane_client.time, "sleep", sleep)
    return clock


def test_an_idle_sender_waits_briefly_for_the_records_that_follow(monkeypatch):
    """What is told together shares one upload; a drain cuts the wait short."""
    monkeypatch.setattr(ordered_sender, "_LINGER_S", WAIT_S)
    plane = RecordPlane()
    control = client_of(plane)
    try:
        for index in range(10):
            control.append_event(part(index))
        control.flush()
    finally:
        control.close()

    assert plane.endpoints() == [RECORDS]
    assert plane.numbers() == [1]
    assert plane.names() == [[f"part {index}" for index in range(10)]]


def test_records_reach_the_control_plane_without_a_drain(monkeypatch):
    monkeypatch.setattr(ordered_sender, "_LINGER_S", 0.01)
    stored = threading.Event()
    plane = RecordPlane(lambda _request: stored.set())
    control = client_of(plane)
    try:
        control.append_event(part(0))
        assert stored.wait(WAIT_S)
    finally:
        control.close()

    assert plane.names() == [["part 0"]]


# ── records that nothing waits for ─────────────────────────────────────


def test_a_quiet_record_goes_with_the_next_one_and_brings_no_upload_of_its_own():
    plane = RecordPlane()
    control = client_of(plane)
    try:
        for index in range(3):
            control.append_quietly(part(index))
        control.flush()  # a turn does this before its prompt: it neither sends nor waits
        assert plane.requests == []
        control.append_event(part(3))
        control.flush()
        control.append_quietly(part(4))
        control.flush()
    finally:
        control.close()

    assert plane.names() == [["part 0", "part 1", "part 2", "part 3"]]


def test_a_quiet_record_that_nothing_takes_along_goes_by_itself(monkeypatch):
    """So the stage in which a process dies is known, if it was in it for a while."""
    monkeypatch.setattr(ordered_sender, "_QUIET_S", 0.05)
    stored = threading.Event()
    plane = RecordPlane(lambda _request: stored.set())
    control = client_of(plane)
    try:
        control.append_quietly(part(0))
        assert stored.wait(WAIT_S)
        stored.clear()
        control.append_quietly(part(1))
        assert stored.wait(WAIT_S)
    finally:
        control.close()

    assert plane.names() == [["part 0"], ["part 1"]]


@pytest.mark.parametrize("ending", ["finish", "release_turn"])
def test_a_write_that_ends_the_attempt_delivers_the_quiet_records_first(ending):
    plane = RecordPlane()
    control = client_of(plane)
    try:
        control.append_quietly(part(0))
        if ending == "finish":
            control.finish("failed", "no sandbox")
        else:
            control.release_turn("host_restarting")
    finally:
        control.close()

    assert plane.endpoints()[0] == RECORDS
    assert len(plane.endpoints()) == 2
    assert plane.names() == [["part 0"]]


def test_a_quiet_record_leaves_a_failure_for_the_next_append():
    answers = iter([422])
    plane = RecordPlane(lambda _request: next(answers, None))
    control = client_of(plane)
    try:
        control.append_event(part(0))
        _given_up(control)
        control.append_quietly(part(1))
        with pytest.raises(httpx.HTTPStatusError):
            control.append_event(part(2))
        control.flush()
    finally:
        control.close()

    assert plane.names() == [["part 0"], ["part 1", "part 2"]]


def test_a_refused_upload_of_quiet_records_alone_fails_nothing(monkeypatch):
    monkeypatch.setattr(ordered_sender, "_QUIET_S", 0.01)
    answers = iter([422])
    refused = threading.Event()

    def answer(_request: httpx.Request) -> int | None:
        refused.set()
        return next(answers, None)

    plane = RecordPlane(answer)
    control = client_of(plane)
    try:
        control.append_quietly(part(0))
        assert refused.wait(WAIT_S)
        control.append_event(part(1))
        control.flush()
    finally:
        control.close()

    assert plane.names() == [["part 0"], ["part 1"]]


def test_a_lease_that_an_upload_of_quiet_records_finds_lost_is_lost(monkeypatch):
    monkeypatch.setattr(ordered_sender, "_QUIET_S", 0.01)
    plane = RecordPlane(lambda _request: 409)
    control = client_of(plane)
    try:
        control.append_quietly(part(0))
        _given_up(control)
        assert control.lease_lost is True
        control.append_quietly(part(1))
        with pytest.raises(LeaseLost):
            control.append_event(part(2))
    finally:
        control.close()

    assert plane.names() == [["part 0"]]


def test_a_full_queue_keeps_a_quiet_record_and_an_append_waits_for_its_room(monkeypatch):
    """Without the record of a stage's start, that of its end would say nothing."""
    monkeypatch.setattr(ordered_sender, "_QUEUE_MAX_RECORDS", 1)
    held = Held()
    plane = RecordPlane(held)
    control = client_of(plane)
    try:
        control.append_event(part(0))
        assert held.arrived.wait(WAIT_S)
        control.append_event(part(1))
        control.append_quietly(part(2))
        held.release.set()
        control.append_event(part(3))
        control.flush()
    finally:
        control.close()

    assert plane.names() == [["part 0"], ["part 1", "part 2"], ["part 3"]]


# ── how much one upload holds ─────────────────────────────────────────


def _held_back(*events: NormalizedEvent) -> RecordPlane:
    """Upload ``events`` queued behind one upload held on the wire, and return the wire."""
    held = Held()
    plane = RecordPlane(held)
    control = client_of(plane)
    try:
        control.append_event(part(0))
        assert held.arrived.wait(WAIT_S)
        for event in events:
            control.append_event(event)
        held.release.set()
        control.flush()
    finally:
        control.close()
    return plane


def test_an_upload_carries_at_most_its_number_of_records():
    """What is told during a slow upload shares the next ones, up to the cap."""
    plane = _held_back(*(part(index) for index in range(1, 2501)))

    assert [len(upload["records"]) for upload in plane.uploads()] == [1, 1000, 1000, 500]
    assert [span.name for span in plane.spans()] == [f"part {index}" for index in range(2501)]


def test_an_upload_carries_at_most_its_bytes_and_a_larger_record_goes_alone():
    large = "x" * (100 * 1024)
    plane = _held_back(
        *(NormalizedEvent("tool_result", {"content": large}) for _ in range(3)),
        NormalizedEvent("tool_result", {"content": large * 3}),
    )

    assert plane.numbers() == [1, 2, 3, 4]
    assert [len(upload["records"]) for upload in plane.uploads()] == [1, 2, 1, 1]


def test_an_append_raises_what_the_sender_gave_up_on_once(monkeypatch):
    """An append waiting for room learns of the refused upload, and its record is still sent."""
    monkeypatch.setattr(ordered_sender, "_QUEUE_MAX_RECORDS", 1)
    refused = threading.Event()
    held = Held(lambda _request: None if refused.is_set() else 422)
    plane = RecordPlane(held)
    control = client_of(plane)
    try:
        control.append_event(part(0))
        assert held.arrived.wait(WAIT_S)
        control.append_event(part(1))
        timer = threading.Timer(0.05, held.release.set)
        timer.start()
        with pytest.raises(httpx.HTTPStatusError) as raised:
            # The sender holds its fill, so this waits until the upload ahead is refused.
            control.append_event(part(2))
        timer.join()
        assert raised.value.response.status_code == 422
        refused.set()
        # The turn that sees the failure still reports it through the same sender.
        control.append_event(part(3))
        control.flush()
    finally:
        control.close()

    # Part 1 waited behind the refused upload, and was dropped with a number of its own; part 2 is
    # the append that raised the refusal.
    assert plane.names() == [["part 0"], ["part 2"], ["part 3"]]
    assert plane.numbers() == [1, 3, 4]


def _given_up(control: ControlPlane) -> None:
    """Wait until the sender has given up on an upload and holds why."""
    sender = control._sender
    with sender._state:
        assert sender._state.wait_for(lambda: sender._failure is not None, timeout=WAIT_S)


def test_the_error_a_turn_reports_after_an_upload_was_given_up_on_is_still_sent():
    """The append that learns of the failure still queues its record."""
    answers = iter([422])
    plane = RecordPlane(lambda _request: next(answers, None))
    control = client_of(plane)
    try:
        control.append_event(part(0))
        _given_up(control)
        with pytest.raises(httpx.HTTPStatusError) as raised:
            control.append_event(NormalizedEvent("error", {"text": "shared turn failed"}))
        assert raised.value.response.status_code == 422
        control.finish("failed", "shared turn failed")
    finally:
        control.close()

    assert plane.endpoints() == [RECORDS, RECORDS, "finish"]
    # The second number tells the control plane of the one that it never stored.
    assert plane.numbers() == [1, 2]
    assert plane.said("event") == ["shared turn failed"]


@pytest.mark.parametrize("bound", ["_QUEUE_MAX_RECORDS", "_QUEUE_MAX_BYTES"])
def test_an_append_waits_while_the_sender_holds_its_fill(monkeypatch, bound):
    """The queue is bounded by count and by bytes, so a stuck sender still pushes back."""
    size = len(TurnLog("").event(Row("lifecycle", {"phase": "part 1"}, None))[0])
    monkeypatch.setattr(ordered_sender, bound, 2 if bound.endswith("RECORDS") else 2 * size)
    held = Held()
    plane = RecordPlane(held)
    control = client_of(plane)
    try:
        control.append_event(part(0))
        assert held.arrived.wait(WAIT_S)
        control.append_event(part(1))
        control.append_event(part(2))
        waiting = threading.Thread(target=control.append_event, args=(part(3),))
        waiting.start()
        waiting.join(0.05)
        assert waiting.is_alive(), "the append went past a full queue"
        held.release.set()
        waiting.join(WAIT_S)
        assert not waiting.is_alive()
        control.flush()
    finally:
        control.close()

    assert plane.names() == [["part 0"], ["part 1", "part 2"], ["part 3"]]


def test_a_lost_lease_fails_every_later_append_and_the_finish():
    plane = RecordPlane(lambda request: 409 if request.url.path.endswith(RECORDS) else None)
    control = client_of(plane)
    try:
        control.append_event(part(0))
        with pytest.raises(LeaseLost):
            control.flush()
        assert control.lease_lost is True
        with pytest.raises(LeaseLost):
            control.append_event(part(1))
        with pytest.raises(LeaseLost):
            control.finish("failed", "the lease is gone")
    finally:
        control.close()

    assert plane.endpoints() == [RECORDS], "nothing more is sent once the lease is lost"


def test_a_given_up_upload_is_retried_whole_within_its_budget(monkeypatch):
    clock = _virtual_clock(monkeypatch)
    tries: list[float] = []

    def refuse(request: httpx.Request) -> None:
        tries.append(clock.now)
        raise httpx.ConnectError("refused", request=request)

    plane = RecordPlane(refuse)
    control = client_of(plane)
    try:
        control.append_event(part(0))
        control.append_event(part(1))
        with pytest.raises(httpx.ConnectError):
            control.flush()
    finally:
        control.close()

    assert len(tries) > 2
    assert all(upload == plane.uploads()[0] for upload in plane.uploads())
    assert plane.numbers()[0] == 1
    assert clock.now <= control_plane_client._UPLOAD_RETRY_BUDGET_S


@pytest.mark.parametrize("status", [429, 502, 520, 521, 522, 523, 524])
def test_an_upload_a_proxy_refused_is_sent_again(monkeypatch, status):
    _virtual_clock(monkeypatch)
    answers = [status, 201]
    plane = RecordPlane(lambda _request: answers.pop(0))
    control = client_of(plane)
    try:
        control.append_event(part(0))
        control.flush()
    finally:
        control.close()

    assert plane.numbers() == [1, 1]


def test_a_sender_that_stops_does_not_sit_out_a_long_rate_limit(monkeypatch):
    clock = _virtual_clock(monkeypatch)
    plane = RecordPlane(lambda _request: httpx.Response(429, headers={"Retry-After": "30"}))
    control = client_of(plane)
    try:
        with pytest.raises(httpx.HTTPStatusError):
            control._upload(Batch(1, [b"{}"], {}), lambda: clock.now >= 1)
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
def test_records_outlast_a_control_plane_that_is_away_for_less_than_the_lease(monkeypatch, away):
    clock = _virtual_clock(monkeypatch)
    outage = _Outage(clock, until=0.0)
    plane = RecordPlane(outage)
    control = client_of(plane)
    try:
        control.heartbeat(_LEASE_S)
        outage.until = away
        control.append_event(part(0))
        control.append_event(part(1))
        control.flush()
        assert control.lease_lost is False
    finally:
        control.close()

    assert away <= clock.now <= away + control_plane_client._RETRY_MAX_DELAY_S
    assert plane.names()[-1] == ["part 0", "part 1"]


@pytest.mark.parametrize("lease_s", [41.0, _LEASE_S, 900.0])
@pytest.mark.parametrize("began", [0.0, 0.5, 25.0])
def test_records_are_given_up_on_as_a_lost_lease_when_it_runs_out(monkeypatch, began, lease_s):
    """The turn has to stop with its lease, and not before: no try goes on past its end."""
    clock = _virtual_clock(monkeypatch)
    outage = _Outage(clock, until=0.0)
    control = client_of(RecordPlane(outage))
    try:
        control.heartbeat(lease_s)
        outage.until = float("inf")
        clock.now = began
        with pytest.raises(LeaseLost):
            control.append_event(part(0))
            control.flush()
        assert control.lease_lost is True
        assert clock.now == lease_s
        with pytest.raises(LeaseLost):
            control.append_event(part(1))
    finally:
        control.close()

    assert all(
        at + timeout <= lease_s + control_plane_client._UPLOAD_LAST_TRY_S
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
def test_records_refused_under_a_renewed_lease_end_the_turn_soon(monkeypatch, lease_s):
    """However long the lease is: a Stop and the turn's time limit wait for this too."""
    clock = _virtual_clock(monkeypatch)
    outage = _Outage(clock, until=0.0, renews=True)
    control = client_of(RecordPlane(outage))
    control.heartbeat(lease_s)
    _renew_every_30s(monkeypatch, clock, control, lease_s)
    budget = control_plane_client._UPLOAD_RETRY_BUDGET_S
    try:
        outage.until = float("inf")
        control.append_event(part(0))
        with pytest.raises(httpx.HTTPStatusError):
            control.flush()
        assert clock.now == 30.0 + budget

        # The upload after that is of the turn's own error.
        control.append_event(part(1))
        with pytest.raises(httpx.HTTPStatusError):
            control.flush()
        assert clock.now == 30.0 + 2 * budget
        assert control.lease_lost is False
    finally:
        control.close()


@pytest.mark.parametrize("lease_s", [41.0, _LEASE_S])
def test_records_refused_for_less_than_that_are_stored(monkeypatch, lease_s):
    clock = _virtual_clock(monkeypatch)
    outage = _Outage(clock, until=0.0, renews=True)
    plane = RecordPlane(outage)
    control = client_of(plane)
    control.heartbeat(lease_s)
    _renew_every_30s(monkeypatch, clock, control, lease_s)
    try:
        outage.until = 80.0
        control.append_event(part(0))
        control.flush()
        assert 80.0 <= clock.now < 90.0
        assert plane.names()[-1] == ["part 0"]
    finally:
        control.close()


def test_a_renewal_answered_as_the_outage_begins_does_not_shorten_it(monkeypatch):
    clock = _virtual_clock(monkeypatch)
    outage = _Outage(clock, until=0.0)
    plane = RecordPlane(outage)
    control = client_of(plane)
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
        control.append_event(part(0))
        control.flush()
        assert clock.now >= 100.0
        assert plane.names()[-1] == ["part 0"]
    finally:
        control.close()


def test_records_get_their_time_after_a_long_outage_too(monkeypatch):
    """The control plane is back and renews the lease, and takes records some seconds later."""
    clock = _virtual_clock(monkeypatch)
    outage = _Outage(clock, until=0.0, renews=True)
    plane = RecordPlane(outage)
    control = client_of(plane)
    control.heartbeat(_LEASE_S)
    sleep = control_plane_client.time.sleep

    def back_at_110(seconds: float) -> None:
        sleep(seconds)
        if clock.now >= 110.0 and control._lease[1] == 0.0:
            control.heartbeat(_LEASE_S)

    monkeypatch.setattr(control_plane_client.time, "sleep", back_at_110)
    try:
        outage.until = 150.0
        control.append_event(part(0))
        control.flush()
        assert clock.now >= 150.0
        assert plane.names()[-1] == ["part 0"]
    finally:
        control.close()


def test_finish_stores_the_turns_log_and_preview_tails_before_it_ends():
    """The error a failing turn reported precedes its end, and a held-back tail is not lost."""
    plane = RecordPlane()
    control = client_of(plane)
    control.add_secrets({"TOKEN": "supersecretvalue"})
    try:
        # "super" might begin the secret, so the preview redactor holds it back.
        control.append_event(preview("hello super"))
        control.append_event(NormalizedEvent("error", {"text": "the agent exited"}))
        control.finish("failed", "the agent exited")
    finally:
        control.close()

    assert plane.endpoints()[-1] == "finish"
    assert plane.pieces() == ["hello ", "super"]
    assert plane.said("event") == ["the agent exited"]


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
    plane = RecordPlane()
    control = client_of(plane)
    control.add_secrets(_RESIDENCY_SECRETS)
    try:
        for at, line in lines:
            clock.now = at
            if (event := runtime.parse_event(line)) is not None:
                control.append_event(event)
        control.finish("succeeded")
    finally:
        control.close()

    texts = [span for span in plane.spans() if span.kind == "text"]
    ends = [record for record in plane.records() if isinstance(record, End)]
    whole = {end.no: end.output for end in ends if end.output is not None}
    assert [whole[text.no] for text in texts] == ["I will read a file.", "I am done."]
    # The pieces showed what came before the held tail, and none is empty.
    assert plane.pieces() == ["I will read", " ", "I", " "]
    last = plane.records()[-1]
    assert isinstance(last, Open) and last.name == "result", "something follows the turn's result"


def test_a_piece_held_back_whole_is_sent_with_the_piece_after_it():
    """A piece that might begin a credential is not sent empty, and loses nothing."""
    plane = RecordPlane()
    control = client_of(plane)
    control.add_secrets(_RESIDENCY_SECRETS)
    try:
        for delta in ("am", " here", " am"):
            control.append_event(preview(delta))
        # A stream that was never completed, such as a stopped turn's answer,
        # still gets the tail its redactor held back when the attempt ends.
        control.finish("cancelled")
    finally:
        control.close()

    assert plane.pieces() == ["am here", " ", "am"]


def test_a_drain_that_was_given_up_on_still_ends_the_attempt(monkeypatch):
    """A log that cannot be stored must not strand the attempt as running."""
    clock = _virtual_clock(monkeypatch)

    def refuse_records(request: httpx.Request) -> None:
        if request.url.path.endswith(RECORDS):
            raise httpx.ConnectError("refused", request=request)

    plane = RecordPlane(refuse_records)
    control = client_of(plane)
    try:
        control.append_event(NormalizedEvent("error", {"text": "the agent exited"}))
        control.finish("failed", "the agent exited")
    finally:
        control.close()

    assert plane.endpoints()[-1] == "finish"
    assert plane.requests[-1][1]["uploads"] == 1
    assert plane.endpoints().count(RECORDS) > 2
    assert clock.now <= control_plane_client._UPLOAD_RETRY_BUDGET_S


def test_what_is_dropped_unsent_leaves_a_gap_in_the_numbers():
    """The control plane sees by it that something is missing, also at the end of the turn."""
    asked, go_on = threading.Event(), threading.Event()

    def refuse_the_first(_request: httpx.Request) -> int | None:
        if asked.is_set():
            return None
        asked.set()
        assert go_on.wait(WAIT_S)
        return 422

    plane = RecordPlane(refuse_the_first)
    control = client_of(plane)
    try:
        control.append_event(part(0))
        assert asked.wait(WAIT_S)
        control.append_event(part(1))
        go_on.set()
        _given_up(control)
        with pytest.raises(httpx.HTTPStatusError):
            control.append_event(part(2))
        control.finish("failed")
    finally:
        control.close()

    assert plane.numbers() == [1, 3]
    assert plane.names() == [["part 0"], ["part 2"]]
    assert plane.requests[-1][1]["uploads"] == 3


@pytest.mark.parametrize("refusals", [1, None], ids=["refused-once", "always-refused"])
def test_a_sender_that_could_not_start_never_leaves_the_finish_waiting(monkeypatch, refusals):
    """A sending thread that could not be started is not kept as the sender."""
    start = threading.Thread.start
    refused: list[threading.Thread] = []

    def refuse_the_sender(thread: threading.Thread) -> None:
        if thread.name == "agent-record-sender" and (refusals is None or len(refused) < refusals):
            refused.append(thread)
            raise RuntimeError("can't start new thread")
        start(thread)

    monkeypatch.setattr(threading.Thread, "start", refuse_the_sender)
    plane = RecordPlane()
    control = client_of(plane)
    try:
        with pytest.raises(RuntimeError, match="can't start new thread"):
            control.append_event(NormalizedEvent("error", {"text": "the agent exited"}))
        finishing = threading.Thread(
            target=control.finish, args=("failed", "the agent exited"), daemon=True
        )
        finishing.start()
        finishing.join(WAIT_S)
        assert not finishing.is_alive(), "the finish waited for a sender that never ran"
    finally:
        control.close()

    if refusals is None:
        assert len(refused) == 2, "the append and the drain each tried to start one"
        assert plane.endpoints() == ["finish"]
    else:
        assert plane.endpoints() == [RECORDS, "finish"]
        assert plane.said("event") == ["the agent exited"]


def test_an_event_is_redacted_when_it_is_reported_not_when_it_is_sent():
    held = Held()
    plane = RecordPlane(held)
    control = client_of(plane)
    control._secret_values = {"TOKEN": "supersecretvalue"}
    control._redactor = SecretRedactor(control._secret_values)
    try:
        control.append_event(part(0))
        assert held.arrived.wait(WAIT_S)
        payload = {"content": "TOKEN=supersecretvalue"}
        control.append_event(NormalizedEvent("tool_result", payload))
        # Neither a redactor swapped afterwards nor a changed payload reaches the upload.
        control._redactor = SecretRedactor({})
        payload["content"] = "changed after it was reported"
        held.release.set()
        control.flush()
    finally:
        control.close()

    assert plane.said("event") == ["TOKEN=[secret:TOKEN]"]


def test_writes_that_end_or_interleave_with_the_log_follow_what_was_told_before_them():
    """The terminal endpoints write to the log themselves, and a release ends the attempt."""
    plane = RecordPlane()
    control = client_of(plane)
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
        RECORDS,
        "terminals/suspend",
        RECORDS,
        "terminals/resume",
        RECORDS,
        "release",
    ]


def test_closing_stops_the_sender_and_drops_what_it_still_holds():
    held = Held()
    plane = RecordPlane(held)
    control = client_of(plane)
    control.append_event(part(0))
    assert held.arrived.wait(WAIT_S)
    control.append_event(part(1))
    sender = control._sender._thread
    assert sender is not None
    control.close()
    held.release.set()
    sender.join(WAIT_S)

    assert not sender.is_alive()
    assert plane.names() == [["part 0"]]


# ── what the control plane acts on ────────────────────────────────────


def test_news_go_with_the_records_told_before_them_and_the_later_of_two_counts():
    held = Held()
    plane = RecordPlane(held)
    control = client_of(plane)
    try:
        control.append_event(part(0), news={"waiting_for_sign_in": True})
        assert held.arrived.wait(WAIT_S)
        control.append_event(part(1), news={"waiting_for_sign_in": True, "session_title": "A"})
        control.append_event(part(2))
        control.append_event(part(3), news={"waiting_for_sign_in": False})
        held.release.set()
        control.flush()
        control.append_event(part(4))
        control.flush()
    finally:
        control.close()

    assert [upload["turn"] for upload in plane.uploads()] == [
        {"waiting_for_sign_in": True},
        {"waiting_for_sign_in": False, "session_title": "A"},
        {},
    ]


def test_news_wait_for_the_upload_that_the_records_before_them_go_in():
    """The control plane never acts on what the log does not say yet."""
    held = Held()
    plane = RecordPlane(held)
    control = client_of(plane)
    try:
        control.append_event(part(0))
        assert held.arrived.wait(WAIT_S)
        for index in range(1, 1001):
            control.append_event(part(index))
        control.append_event(part(1001), news={"prompt_delivered": True})
        held.release.set()
        control.flush()
    finally:
        control.close()

    assert [len(upload["records"]) for upload in plane.uploads()] == [1, 1000, 1]
    assert [upload["turn"] for upload in plane.uploads()] == [{}, {}, {"prompt_delivered": True}]


def test_news_are_masked_and_hold_only_what_can_be_stored():
    plane = RecordPlane()
    control = client_of(plane)
    control.add_secrets({"TOKEN": "supersecretvalue"})
    try:
        control.append_event(part(0), news={"session_title": "Use supersecretvalue \x00 \ud83d"})
        control.flush()
    finally:
        control.close()

    assert plane.news() == [{"session_title": "Use [secret:TOKEN] \ufffd \ufffd"}]
