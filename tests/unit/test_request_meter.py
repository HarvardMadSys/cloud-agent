"""A member's meter records, taken out of its CLI's stderr and reported once per turn."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from cloud_agent_host.cli_events import request_meter
from cloud_agent_host.cli_events.request_meter import MAX_PENDING_PREFIXES, MeterRecords, TurnMeter
from cloud_agent_host.drivers import HarnessTurn
from cloud_agent_host.loopback.loopback_service import PrefixMeter
from cloud_agent_host.loopback.model_request_log import RequestLog
from cloud_agent_shared.request_prefix import RECORD_MARKER, measure, record_line

_BODY = {"system": "be brief", "tools": [{"name": "Read"}], "messages": []}


def _whole(**changes) -> str:
    record = measure("anthropic_messages", {**_BODY, **changes}, mode="passthrough")
    return record_line(record).decode()


def test_records_leave_the_diagnostic_text_and_are_read_across_chunks():
    records = MeterRecords()
    line = _whole()
    stream = "warning: one\n" + line + "error: two\n"
    pieces = [stream[i : i + 7] for i in range(0, len(stream), 7)]
    text = "".join(records.feed(piece) for piece in pieces)
    assert text == "warning: one\nerror: two\n"
    (record,) = records.take()
    assert record.value["system"]["chars"] == len("be brief")
    assert records.take() == []


def test_a_repeat_is_the_record_it_repeats_and_an_unknown_one_is_dropped():
    records = MeterRecords()

    def emit(line: bytes) -> bool:
        records.feed(line.decode())
        return True

    meter = PrefixMeter(mode="passthrough")
    meter.report("anthropic_messages", _BODY, emit)
    meter.report("anthropic_messages", _BODY, emit)
    first, again = records.take()
    assert first.value == again.value
    other = PrefixMeter(mode="passthrough")
    changed = {**_BODY, "system": "x"}
    other.report("anthropic_messages", changed, lambda _line: True)
    other.report("anthropic_messages", changed, emit)
    assert records.take() == []


def test_text_that_only_looks_like_a_record_stays_diagnostic():
    records = MeterRecords()
    assert records.feed("\x1emodel-request-prefix {broken\n") == ""
    assert records.take() == []
    assert (
        records.feed("mid-line " + RECORD_MARKER + "{}\n") == "mid-line " + RECORD_MARKER + "{}\n"
    )
    assert records.feed("\x1eother\n") == "\x1eother\n"
    assert records.take() == []


def test_waiting_records_are_bounded():
    records = MeterRecords()
    for index in range(MAX_PENDING_PREFIXES + 5):
        records.feed(_whole(system=str(index)))
    assert len(records.take()) == MAX_PENDING_PREFIXES
    assert records.take() == []


def test_a_turn_reports_each_prefix_once():
    records = MeterRecords()
    records.feed(_whole() + _whole() + _whole(system="sub-agent"))
    turn = TurnMeter()
    events = turn.events(records.take())
    assert [event.payload["phase"] for event in events] == ["request_prefix"] * 2
    assert events[0].event_type == "lifecycle"
    records.feed(_whole())
    assert turn.events(records.take()) == []
    # The next turn reports what its own requests sent, though the CLI sent it before.
    records.feed(_whole())
    assert len(TurnMeter().events(records.take())) == 1


def test_the_reported_event_type_is_the_runtimes_lifecycle():
    from cloud_agent_host.cli_events.normalized_event import LIFECYCLE

    assert request_meter.LIFECYCLE == LIFECYCLE


def _ended(count: int = 1) -> str:
    lines: list[bytes] = []
    log = RequestLog(mode="passthrough", emit=lambda line: lines.append(line) or True)
    for _ in range(count):
        request = log.begin("responses", request_bytes=10)
        request.answered(200, {}.get)
        request.end("completed")
    return b"".join(lines).decode()


def test_every_request_is_an_event_at_the_time_its_record_arrived(monkeypatch):
    monkeypatch.setattr(request_meter.time, "monotonic", lambda: 42.0)
    records = MeterRecords()
    assert records.feed("warning\n" + _whole() + _ended(2) + "error\n") == "warning\nerror\n"
    monkeypatch.setattr(request_meter.time, "monotonic", lambda: 50.0)
    events = TurnMeter().events(records.take())
    assert [event.event_type for event in events] == ["lifecycle", "model_request", "model_request"]
    assert [event.payload["seq"] for event in events[1:]] == [1, 2]
    assert {event.mono for event in events} == {42.0}


def test_a_turn_says_that_it_holds_no_more_requests(monkeypatch):
    monkeypatch.setattr(request_meter, "MAX_TURN_REQUESTS", 2)
    records = MeterRecords()
    records.feed(_ended(5))
    events = TurnMeter().events(records.take())
    assert [event.event_type for event in events] == ["model_request", "model_request", "lifecycle"]
    assert events[-1].payload == {"phase": "model_requests_cut", "kept": 2}


def test_a_turn_that_breaks_off_still_reports_its_last_requests():
    records = MeterRecords()
    turn = HarnessTurn(
        SimpleNamespace(runtime=SimpleNamespace()), SimpleNamespace(meter_records=records.take)
    )

    def broken():
        records.feed(_ended())
        raise RuntimeError("the sandbox died")
        yield

    turn.raw_lines, turn.opening_events, turn.flush_events = broken, list, list
    events = []
    with pytest.raises(RuntimeError, match="the sandbox died"):
        events.extend(turn.lines())
    assert [event.event_type for event in events] == ["model_request"]


def test_requests_wait_for_the_turn_however_many_prefixes_came():
    """A CLI that prints nothing for long leaves its records waiting."""
    records = MeterRecords()
    for _ in range(MAX_PENDING_PREFIXES + 5):
        records.feed(_whole())
    records.feed(_ended(request_meter.MAX_TURN_REQUESTS + 5))
    events = TurnMeter().events(records.take())
    kinds = [event.event_type for event in events]
    assert kinds.count("model_request") == request_meter.MAX_TURN_REQUESTS
    assert events[-1].payload["phase"] == "model_requests_cut"
