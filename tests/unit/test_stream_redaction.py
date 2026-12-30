"""A secret split across a stream's stored rows is masked, whatever the row's shape."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest
from tests.unit.test_event_sender import _control, _Plane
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

from cloud_agent_host.drivers import DeltaBatcher, TurnInput
from cloud_agent_host.harness_event import LINE
from cloud_agent_host.normalized_event import NormalizedEvent
from cloud_agent_host.runtimes import KiloRuntime, OpencodeRuntime
from cloud_agent_host.runtimes.live import driver_for
from cloud_agent_host.turn.turn_stream import _relayed_payload
from cloud_agent_shared.event_payloads import MAX_EVENT_PAYLOAD_BYTES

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


def _stored(
    events: list[HarnessEvent], secrets: dict[str, str] | None = None, *, finish: bool = True
) -> list[dict[str, Any]]:
    """What the control plane stores of a turn's events, as the runner relays them."""
    plane = _Plane()
    control = _control(plane)
    control.add_secrets({"TOKEN": SECRET} if secrets is None else secrets)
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
    return plane.events()


def _codex(tmp_path: Path, *lines: dict[str, Any], clock: Any = None) -> list[HarnessEvent]:
    process, turn = _codex_turn(tmp_path, clock or _every_row())
    process.feed = _turn_lines(*lines, _turn_completed())
    return list(turn.iter_events())


def _codex_text(rows: list[dict[str, Any]], method: str) -> tuple[str, str]:
    """A stream rejoined from its structured field, and from the rows' ``text``."""
    notes = [row["payload"].get("notification") or {} for row in rows]
    texts = [
        json.loads(row["payload"]["text"])
        for row, note in zip(rows, notes, strict=True)
        if note.get("method") == method
    ]
    return (
        "".join(note["params"]["delta"] for note in notes if note.get("method") == method),
        "".join(value["params"]["delta"] for value in texts),
    )


@pytest.mark.parametrize("method", [OUTPUT, REASONING, SUMMARY])
def test_a_secret_split_anywhere_in_a_codex_stream_is_masked(tmp_path, method):
    for cut in range(1, len(SECRET)):
        events = _codex(
            tmp_path,
            _delta(method, "i", "before " + SECRET[:cut]),
            _delta(method, "i", SECRET[cut:] + " after"),
        )
        rows = _stored(events)
        masked = f"before {MASK} after"
        assert _codex_text(rows, method) == (masked, masked), cut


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


def _http_text(rows: list[dict[str, Any]]) -> str:
    """A reasoning stream rejoined from its rows, whose only copy is their ``text``."""
    values = [
        json.loads(row["payload"]["text"])["event"]["properties"]
        for row in rows
        if '"message.part.delta"' in str(row["payload"].get("text"))
    ]
    return "".join(value["delta"] for value in values)


@pytest.mark.parametrize("runtime", [OpencodeRuntime, KiloRuntime])
def test_a_secret_split_anywhere_in_an_http_reasoning_stream_is_masked(tmp_path, runtime):
    for cut in range(1, len(SECRET)):
        events = _http_events(
            tmp_path, runtime, ["before " + SECRET[:cut], SECRET[cut:] + " after"]
        )
        assert _http_text(_stored(events)) == f"before {MASK} after", cut


def test_a_tail_held_back_is_stored_before_the_item_that_ends_it(tmp_path):
    """The tail may never become a secret; it is the item's text, and comes ahead of its end."""
    held = SECRET[:5]
    rows = _stored(
        _codex(
            tmp_path,
            _delta(OUTPUT, "c", "one " + held),
            _delta(REASONING, "r", "two " + held),
            {
                "method": "item/completed",
                "params": {
                    "threadId": "thread-a",
                    "item": {"type": "commandExecution", "id": "c", "exitCode": 0},
                },
            },
            _delta(REASONING, "r", " more"),
        ),
        finish=False,
    )
    assert _codex_text(rows, OUTPUT)[0] == "one " + held
    assert _codex_text(rows, REASONING)[0] == f"two {held} more"
    kinds = [
        (row["payload"].get("notification") or {}).get("method") or row["event_type"]
        for row in rows
    ]
    assert kinds == [OUTPUT, REASONING, OUTPUT, "tool_result", REASONING, "lifecycle"]
    assert [row["event_seq"] for row in rows] == list(range(1, len(rows) + 1))


def test_an_http_tail_is_stored_before_the_reasoning_that_ends_it(tmp_path):
    held = SECRET[:5]
    events = _http_events(tmp_path, OpencodeRuntime, ["one ", held], ended=True)
    rows = _stored(events, finish=False)
    assert _http_text(rows) == "one " + held
    last = max(i for i, row in enumerate(rows) if '"message.part.delta"' in str(row["payload"]))
    assert rows[last + 1]["event_type"] == "thinking"


def test_the_attempts_end_stores_what_an_unfinished_stream_held(tmp_path):
    held = SECRET[:5]
    events = _codex(tmp_path, _delta(OUTPUT, "c", "one " + held))
    assert _codex_text(_stored(events, finish=False), OUTPUT)[0] == "one "
    assert _codex_text(_stored(events), OUTPUT)[0] == "one " + held


def test_a_new_part_of_a_stream_comes_after_the_whole_part_before_it(tmp_path):
    held = SECRET[:5]
    rows = _stored(
        _codex(
            tmp_path,
            _delta(SUMMARY, "r", "one " + held, summaryIndex=0),
            _delta(SUMMARY, "r", "two", summaryIndex=1),
        )
    )
    params = [
        row["payload"]["notification"]["params"]
        for row in rows
        if (row["payload"].get("notification") or {}).get("method") == SUMMARY
    ]
    assert [(p["summaryIndex"], p["delta"]) for p in params] == [(0, "one "), (0, held), (1, "two")]


@pytest.mark.parametrize("secrets", [{}, {"TOKEN": SECRET}])
def test_a_piece_too_long_for_one_row_loses_nothing(tmp_path, secrets):
    """Escapes grow the row's text; the payload bound cuts neither copy of the piece."""
    piece = "".join(f"\x1b[31m{index}\x1b[0m é\n" for index in range(40_000))
    assert len(json.dumps(piece)) > MAX_EVENT_PAYLOAD_BYTES
    rows = _stored(_codex(tmp_path, _delta(OUTPUT, "c", piece)), secrets)
    assert _codex_text(rows, OUTPUT) == (piece, piece)
