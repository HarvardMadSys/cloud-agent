"""Every time of a turn is one clock's, and reaches the control plane as it was read."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError
from tests.support.turn_clock import MIDNIGHT

from cloud_agent.schemas.events import WorkerBatchEvent
from cloud_agent.schemas.resources import WorkerResourcesRequest
from cloud_agent_host.cli_events.harness_event import HarnessEvent
from cloud_agent_host.cli_events.normalized_event import NormalizedEvent
from cloud_agent_host.cli_events.stream_redaction import StreamRedactors
from cloud_agent_host.observe import turn_clock, turn_recorder
from cloud_agent_host.observe.turn_clock import TurnClock
from cloud_agent_host.observe.turn_recorder import TurnRecorder
from cloud_agent_host.turn.turn_stream import _event_as_read
from cloud_agent_host.turn_log import TurnLog
from cloud_agent_shared.secret_redaction import SecretRedactor
from cloud_agent_shared.trajectory.records import Open, read_record

_START = datetime(2026, 1, 1, tzinfo=UTC)


def test_a_wall_clock_set_during_the_turn_moves_no_time(monkeypatch):
    class _Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return _START

    monkeypatch.setattr(turn_clock, "datetime", _Clock)
    monkeypatch.setattr(turn_clock.time, "monotonic", lambda: 50.0)
    clock = TurnClock.start()
    monkeypatch.setattr(
        _Clock, "now", classmethod(lambda _cls, tz=None: _START - timedelta(days=1))
    )

    assert clock.utc(50.25) == "2026-01-01T00:00:00.250000+00:00"
    # A process the guest saw just before the stream opened.
    assert clock.utc(49.0) == "2025-12-31T23:59:59.000000+00:00"


@pytest.mark.parametrize("mono", [1e20, -1e12, -3601.0, float("inf"), float("nan")])
def test_a_reading_that_cannot_be_of_the_turn_is_not_known(mono):
    """The guest's clock is the sandbox's word, and must not fail the turn's report."""
    assert MIDNIGHT.utc(mono) is None


def test_nothing_recorded_is_still_to_come(monkeypatch):
    monkeypatch.setattr(turn_clock.time, "monotonic", lambda: 10.0)
    assert MIDNIGHT.utc(10.5) is not None
    assert MIDNIGHT.utc(12.0) is None


def test_an_event_and_the_call_it_opens_have_one_time():
    """The two tables of one turn can be joined on time without a tolerance."""
    recorder = TurnRecorder("athr_1", clock=MIDNIGHT)
    opened = recorder.observe(HarnessEvent("tool_use", {"id": "t", "name": "Bash"}, mono=1.5))
    recorder.observe(HarnessEvent("tool_result", {"tool_use_id": "t"}, mono=2.0))

    (call,) = recorder.report(None)["tool_calls"]

    assert (call["started_at"], call["duration_ms"]) == (opened, 500)
    WorkerResourcesRequest.model_validate(recorder.report(None))


def test_an_event_the_host_composes_is_stamped_now(monkeypatch):
    monkeypatch.setattr(turn_recorder.time, "monotonic", lambda: 3.0)
    assert TurnRecorder("athr_1", clock=MIDNIGHT).now() == "2026-01-01T00:00:03.000000+00:00"


def _logged(event: NormalizedEvent) -> datetime:
    """The time that the turn's log has of ``event``."""
    (row,) = StreamRedactors().rows(event, SecretRedactor({}), {})
    record = read_record(json.loads(TurnLog("claude-code").event(row)[0]))
    assert isinstance(record, Open)
    return record.at


def test_the_time_of_the_frame_is_the_time_logged():
    event = _event_as_read("message", {"text": "hi"}, {"occurred_at": MIDNIGHT.utc(1.25)})
    assert _logged(event) == _START + timedelta(seconds=1.25)


@pytest.mark.parametrize(
    "frame",
    [{}, {"occurred_at": None}, {"occurred_at": "soon"}, {"occurred_at": "2026-01-01T00:00:00"}],
)
def test_an_event_without_a_readable_time_has_the_runners(frame):
    event = _event_as_read("message", {"text": "hi"}, frame)
    assert event == NormalizedEvent("message", {"text": "hi"})
    before = datetime.now(UTC)
    assert before <= _logged(event) <= datetime.now(UTC)


@pytest.mark.parametrize("value", ["2026-01-01T00:00:00", "0001-01-01T00:00:00+14:00", "soon"])
def test_a_time_no_row_can_hold_is_refused(value):
    with pytest.raises(ValidationError):
        WorkerBatchEvent(event_type="message", event_seq=1, occurred_at=value)


def test_a_time_is_stored_in_utc_and_may_be_missing():
    event = WorkerBatchEvent(
        event_type="message", event_seq=1, occurred_at="2026-01-01T09:00:00+09:00"
    )
    assert event.occurred_at == _START
    assert event.occurred_at.tzinfo is UTC
    assert WorkerBatchEvent(event_type="message", event_seq=1).occurred_at is None


def test_text_held_back_by_masking_has_the_time_of_its_last_piece():
    streams = StreamRedactors()
    secrets = {"KEY": "abcdefghijkl"}
    pieces = [("see abcd", 1), ("efgh", 2)]
    rows = [
        row
        for piece, second in pieces
        for row in streams.rows(
            NormalizedEvent(
                "raw", {"preview_id": "p", "delta": piece}, _START + timedelta(seconds=second)
            ),
            SecretRedactor(secrets),
            secrets,
        )
    ]
    (tail,) = streams.drain()

    assert "".join(row.payload["delta"] for row in [*rows, tail]) == "see abcdefgh"
    assert tail.occurred_at == _START + timedelta(seconds=2)
