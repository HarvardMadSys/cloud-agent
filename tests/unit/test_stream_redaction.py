"""A secret split across the pieces of a stream is masked, whatever the shape of a piece."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.record_plane import RecordPlane, client_of
from tests.unit.test_live_sessions import (
    FLOOR_EVENT_TYPES,
    _LiveProcess,
    _protocol_context,
    _turn_lines,
)
from tests.unit.test_live_stream_deltas import (
    OUTPUT,
    REASONING,
    SUMMARY,
    _codex_turn,
    _delta,
    _turn_completed,
)

from cloud_agent_host.cli_events.harness_event import LINE
from cloud_agent_host.cli_events.normalized_event import NormalizedEvent
from cloud_agent_host.drivers import DeltaBatcher, TurnInput
from cloud_agent_host.runtimes import KiloRuntime, OpencodeRuntime
from cloud_agent_host.runtimes.live import driver_for
from cloud_agent_host.turn.turn_stream import _relayed_payload
from cloud_agent_shared.event_payloads import MAX_EVENT_PAYLOAD_BYTES
from cloud_agent_shared.trajectory.records import End, Grow

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from cloud_agent_host.drivers import HarnessEvent

SECRET = "tok-" + "Q7x9" * 4
MASK = "[secret:TOKEN]"


def _every_row() -> Callable[[], float]:
    """A clock on which each delta is due at once, so none is merged with the next."""
    now = 0.0

    def clock() -> float:
        nonlocal now
        now += 1.0
        return now

    return clock


def _logged(
    runtime: str,
    events: list[HarnessEvent],
    secrets: dict[str, str] | None = None,
    *,
    finish: bool = True,
) -> RecordPlane:
    """The control plane once it has a turn's log, as the runner relays its events."""
    plane = RecordPlane()
    secrets = {"TOKEN": SECRET} if secrets is None else secrets
    control = client_of(plane, secrets=secrets, runtime=runtime)
    try:
        for event in events:
            if event.event_type != LINE and event.event_type not in FLOOR_EVENT_TYPES:
                payload = _relayed_payload(control, event.payload)
                control.append_event(NormalizedEvent(event.event_type, payload))
        if finish:
            control.finish("succeeded")
        else:
            control.flush()
    finally:
        control.close()
    return plane


def _codex(tmp_path: Path, *lines: dict[str, Any], clock: Any = None) -> list[HarnessEvent]:
    process, turn = _codex_turn(tmp_path, clock or _every_row())
    process.feed = _turn_lines(*lines, _turn_completed())
    return list(turn.iter_events())


def _command(stage: str, item_id: str = "c", **told: Any) -> dict[str, Any]:
    item = {"type": "commandExecution", "id": item_id, "command": "ls", **told}
    return {"method": f"item/{stage}", "params": {"threadId": "thread-a", "item": item}}


@pytest.mark.parametrize("method", [OUTPUT, REASONING, SUMMARY])
def test_a_secret_split_anywhere_in_a_codex_stream_is_masked(tmp_path, method):
    for cut in range(1, len(SECRET)):
        events = _codex(
            tmp_path,
            *([_command("started")] if method == OUTPUT else []),
            _delta(method, "c", "before " + SECRET[:cut]),
            _delta(method, "c", SECRET[cut:] + " after"),
        )
        assert "".join(_logged("codex", events).pieces()) == f"before {MASK} after", cut


def _http_turn(tmp_path: Path, runtime: Any) -> tuple[_LiveProcess, Any, str]:
    process = _LiveProcess()
    context, _ = _protocol_context(process, tmp_path)
    process.feed = _turn_lines({"bridge": "ready", "session_id": "session-a"})
    session = driver_for(runtime()).launch_live(context)
    session.ensure_started(model="m", reasoning_effort=None)
    turn = session.start_turn(TurnInput(prompt="look", model="m"))
    turn.deltas = DeltaBatcher(turn.ids_held, clock=_every_row())
    return process, turn, json.loads(process.sent[-1])["id"]


def _http_events(
    tmp_path: Path, runtime: Any, pieces: list[str], *, ended: bool = False
) -> list[HarnessEvent]:
    process, turn, turn_id = _http_turn(tmp_path, runtime)

    def event(number: int, kind: str, properties: dict[str, Any]) -> dict[str, Any]:
        # An id of its own on every event, as the servers' event bus may give one.
        body = {"id": f"evt_{number}", "type": kind, "properties": properties}
        return {"bridge": "event", "turn_id": turn_id, "event": body}

    def part(number: int, text: str, **time: int) -> dict[str, Any]:
        held = {"id": "t", "messageID": "a", "type": "reasoning", "text": text, "time": time}
        return event(number, "message.part.updated", {"part": held})

    process.feed = _turn_lines(
        part(0, "", start=1),
        *(
            event(
                number,
                "message.part.delta",
                {"messageID": "a", "partID": "t", "field": "text", "delta": piece},
            )
            for number, piece in enumerate(pieces, start=1)
        ),
        *([part(99, "".join(pieces), start=1, end=2)] if ended else []),
        {"bridge": "settled", "turn_id": turn_id, "status": "completed"},
    )
    return list(turn.iter_events())


def _http_text(plane: RecordPlane) -> str:
    """A reasoning stream rejoined from the lines of the log that hold its pieces."""
    values = [
        json.loads(line)["event"]["properties"]
        for line in plane.said("event")
        if '"message.part.delta"' in line
    ]
    return "".join(value["delta"] for value in values)


@pytest.mark.parametrize("runtime", [OpencodeRuntime, KiloRuntime])
def test_a_secret_split_anywhere_in_an_http_reasoning_stream_is_masked(tmp_path, runtime):
    for cut in range(1, len(SECRET)):
        events = _http_events(
            tmp_path, runtime, ["before " + SECRET[:cut], SECRET[cut:] + " after"]
        )
        assert _http_text(_logged(runtime.name, events)) == f"before {MASK} after", cut


def test_a_tail_held_back_is_logged_before_the_item_that_ends_it(tmp_path):
    """The tail may never become a secret; it is the item's text, and comes ahead of its end."""
    held = SECRET[:5]
    plane = _logged(
        "codex",
        _codex(
            tmp_path,
            _command("started"),
            _delta(OUTPUT, "c", "one " + held),
            _delta(REASONING, "r", "two " + held),
            _command("completed", exitCode=0),
            _delta(REASONING, "r", " more"),
        ),
        finish=False,
    )
    call, thought = (span.no for span in plane.spans() if span.kind in {"tool", "thinking"})
    told = [
        (record.no, record.text if isinstance(record, Grow) else "over")
        for record in plane.records()
        if record.no in {call, thought} and isinstance(record, Grow | End)
    ]
    assert told == [
        (call, "one "),
        (thought, "two "),
        (call, held),
        (call, "over"),
        (thought, held + " more"),
        (thought, "over"),
    ]


def test_an_http_tail_is_logged_before_the_reasoning_that_ends_it(tmp_path):
    held = SECRET[:5]
    events = _http_events(tmp_path, OpencodeRuntime, ["one ", held], ended=True)
    plane = _logged("opencode", events, finish=False)
    assert _http_text(plane) == "one " + held
    pieces = [span.no for span in plane.spans() if span.kind == "event" and span.name == "raw"]
    (reasoning,) = [span.no for span in plane.spans() if span.kind == "thinking"]
    assert max(pieces) < reasoning


def test_the_attempts_end_logs_what_an_unfinished_stream_held(tmp_path):
    held = SECRET[:5]
    events = _codex(tmp_path, _command("started"), _delta(OUTPUT, "c", "one " + held))
    assert _logged("codex", events, finish=False).pieces() == ["one "]
    assert _logged("codex", events).pieces() == ["one ", held]


def test_a_new_part_of_a_stream_comes_after_the_whole_part_before_it(tmp_path):
    held = SECRET[:5]
    events = _codex(
        tmp_path,
        _delta(SUMMARY, "r", "one " + held, summaryIndex=0),
        _delta(SUMMARY, "r", "two", summaryIndex=1),
    )
    assert _logged("codex", events).pieces() == ["one ", held, "two"]


@pytest.mark.parametrize("secrets", [{}, {"TOKEN": SECRET}])
def test_a_piece_too_long_for_one_event_loses_nothing(tmp_path, secrets):
    """Escapes grow the event's text, and the payload bound cuts nothing of the piece."""
    piece = "".join(f"\x1b[31m{index}\x1b[0m é\n" for index in range(40_000))
    assert len(json.dumps(piece)) > MAX_EVENT_PAYLOAD_BYTES
    events = _codex(tmp_path, _command("started"), _delta(OUTPUT, "c", piece))
    assert "".join(_logged("codex", events, secrets).pieces()) == piece
