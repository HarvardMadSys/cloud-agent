"""What the guard over one unreadable CLI line skips, and what it must not."""

from __future__ import annotations

import gc
import inspect
import json
import logging
import sys
from typing import Any

import pytest
from tests.support.runtime_lines import (
    ANSWER,
    REPORTS,
    RUNTIME_IDS,
    closing_lines,
    opened_turn,
    well_formed_lines,
)

from cloud_agent_host.cli_events.normalized_event import MESSAGE, RAW
from cloud_agent_host.driver_errors import DriverError, StaleActivationWrite


class _Fault:
    """Fails the reading of one line at its ``at``-th Python call, or only counts the calls."""

    def __init__(self, line: str, at: int | None, error: Exception | None = None) -> None:
        self.line, self.at = line, at
        self.error = error or TypeError(f"a value nobody thought of in {line}")
        self.calls = 0

    def around(self, parse):
        def faulty(line, *args):
            if line != self.line:
                return parse(line, *args)

            def on_call(frame, event, _arg):
                # Python also enters a generator to close it as it is dropped, and
                # ignores an error raised there, so generators are left alone.
                if event == "call" and not frame.f_code.co_flags & inspect.CO_GENERATOR:
                    self.calls += 1
                    if self.calls - 1 == self.at:
                        sys.setprofile(None)
                        raise self.error

            # A collection calls the finalizers of whatever other tests left behind.
            collects = gc.isenabled()
            gc.disable()
            sys.setprofile(on_call)
            try:
                return parse(line, *args)
            finally:
                sys.setprofile(None)
                if collects:
                    gc.enable()

        return faulty


def _run(runtime_id: str, state_dir: str, lines: list[str], fault: _Fault):
    """The turn's events and result with ``fault`` in the parser the guard covers."""
    process, turn = opened_turn(runtime_id, state_dir)
    process.feed += lines
    session = turn._session
    if runtime_id == "claude-code":
        session.runtime.parse_event = fault.around(session.runtime.parse_event)
    else:
        session.events_for_protocol_line = fault.around(session.events_for_protocol_line)
    events = [event for line in turn.raw_lines() for event in turn.events_for_line(line)]
    return events, turn.wait()


def _messages(events) -> list[str]:
    return [event.payload["text"] for event in events if event.event_type == MESSAGE]


def _cases() -> list[Any]:
    return [
        pytest.param(runtime_id, at, id=f"{runtime_id}-{at}")
        for runtime_id in RUNTIME_IDS
        # OpenCode's lines go through the parser it shares with Kilo.
        if runtime_id != "opencode"
        for at in range(len(well_formed_lines(runtime_id)))
    ]


@pytest.mark.parametrize(("runtime_id", "at"), _cases())
def test_a_line_the_parser_fails_on_is_kept_raw_only_if_it_only_reports(
    tmp_path, caplog, runtime_id, at
):
    lines = [json.dumps(x) for x in [*well_formed_lines(runtime_id), *closing_lines(runtime_id)]]
    # The first reading in a process makes more calls: it fills the type-check caches.
    _run(runtime_id, str(tmp_path), lines, _Fault(lines[at], None))
    whole = _Fault(lines[at], None)
    expected_events, expected = _run(runtime_id, str(tmp_path), lines, whole)
    if not whole.calls:
        assert at not in REPORTS[runtime_id]
        return  # Read before the parser the guard covers.

    for call in range(whole.calls):
        caplog.clear()
        fault = _Fault(lines[at], call)
        if at not in REPORTS[runtime_id]:
            with pytest.raises(TypeError):
                _run(runtime_id, str(tmp_path), lines, fault)
            assert caplog.records == []
            continue
        with caplog.at_level(logging.WARNING):
            events, result = _run(runtime_id, str(tmp_path), lines, fault)
        assert _messages(events) == _messages(expected_events)
        assert result == expected
        assert result.final_output.endswith(ANSWER)
        (raw,) = [event for event in events if event.payload.get("reason") == "unreadable line"]
        assert (raw.event_type, raw.payload["text"], raw.raw_line) == (RAW, lines[at], lines[at])
        (record,) = caplog.records
        assert (record.event, record.runtime, record.error_type) == (
            "agent_line_unreadable",
            runtime_id,
            "TypeError",
        )
        # The error quotes the line; the log does not.
        assert record.exc_info is None
        assert "nobody thought of" not in str(record.__dict__)


@pytest.mark.parametrize("runtime_id", RUNTIME_IDS)
def test_the_line_that_ends_a_turn_is_never_skipped(tmp_path, runtime_id):
    lines = [json.dumps(line) for line in closing_lines(runtime_id)]
    whole = _Fault(lines[-1], None)
    _run(runtime_id, str(tmp_path), lines, whole)
    assert whole.calls

    for call in range(whole.calls):
        with pytest.raises(TypeError):
            _run(runtime_id, str(tmp_path), lines, _Fault(lines[-1], call))


@pytest.mark.parametrize(
    "error",
    [DriverError("gone"), StaleActivationWrite("stale"), BrokenPipeError("gone"), MemoryError()],
    ids=lambda error: type(error).__name__,
)
def test_only_errors_of_shape_are_caught(tmp_path, error):
    lines = [json.dumps(x) for x in [*well_formed_lines("codex"), *closing_lines("codex")]]
    line = lines[min(REPORTS["codex"])]

    with pytest.raises(type(error)):
        _run("codex", str(tmp_path), lines, _Fault(line, 0, error))


@pytest.mark.parametrize("error", [KeyboardInterrupt, SystemExit])
def test_an_interrupt_is_never_caught(tmp_path, error):
    lines = [json.dumps(x) for x in [*well_formed_lines("codex"), *closing_lines("codex")]]

    with pytest.raises(error):
        _run("codex", str(tmp_path), lines, _Fault(lines[0], 0, error()))
