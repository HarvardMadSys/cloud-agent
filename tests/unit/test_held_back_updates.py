"""An update held back by the limit on stored updates is stored while the CLI is silent.

A CLI that has printed its last piece may write nothing more for minutes: its command works on,
or its model is thinking. These turns read a process that stays open and says no more.
"""

from __future__ import annotations

import json
import queue
import threading
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.pi_process import PiProcess
from tests.unit.test_live_sessions import (
    _json_runtime_turn,
    _json_settlement,
    _live,
    _LiveProcess,
    _turn_lines,
)
from tests.unit.test_runtime_context_events import _bridge_turn, _event

from cloud_agent_host.cli_events.reply_preview import ReplyPreview
from cloud_agent_host.drivers import TurnInput
from cloud_agent_host.manager_api.turns import _TurnStream
from cloud_agent_host.runtimes import ClaudeCodeRuntime, KiloRuntime, OpencodeRuntime
from cloud_agent_host.runtimes.live import driver_for

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

FIRST, LAST = "Building", "Building done, 412 tests started"
BRIDGES = pytest.mark.parametrize("runtime", [OpencodeRuntime, KiloRuntime])


class _OpenProcess(_LiveProcess):
    """A resident process whose output stays open after what a test has it write."""

    def __init__(self) -> None:
        super().__init__()
        self._stdout: queue.Queue[str | None] = queue.Queue()

    def say(self, *records: dict[str, Any]) -> None:
        for line in _turn_lines(*records):
            self._stdout.put(line)

    def lines(self) -> Iterator[str]:
        yield from super().lines()
        while (line := self._stdout.get()) is not None:
            yield line

    def exit(self) -> None:
        self._stdout.put(None)


class _Frames:
    """What the sandbox manager streams of a turn, read as the turn's runner does."""

    def __init__(self, turn: Any, process: Any) -> None:
        boundary = SimpleNamespace(
            take_reported_checkpoint=lambda *_: None,
            complete_turn=lambda *_: None,
            abort_turn=lambda *_: None,
        )
        self._process = process
        self._frames = _TurnStream(boundary, "thread", "lease", turn).frames()  # type: ignore[arg-type]
        self.rows: list[dict[str, Any]] = []
        self.ended = False

    def read(self, until: Callable[[], bool] = lambda: False, *, within: float = 5) -> bool:
        """Read frames until ``until`` holds or the turn ends; whether it held in time."""
        deadline = time.monotonic() + within
        while not self.ended and not until() and time.monotonic() < deadline:
            frame = next(self._frames, None)
            if frame is None:
                self.ended = True
            elif frame:
                self.rows.append(json.loads(frame))
        return until()

    def shows(self, text: str) -> bool:
        """Whether an event holds ``text``, which the result quotes as the CLI's last output."""
        return any(text in json.dumps(row.get("payload")) for row in self.rows)

    @property
    def kinds(self) -> list[str]:
        return [row.get("event_type", row["kind"]) for row in self.rows]

    def close(self) -> None:
        self._process.exit()
        self._frames.close()


def _command(turn_id: str, printed: str, *, call: str = "a", **state: Any) -> dict[str, Any]:
    state = {"status": "running", "metadata": {"output": printed}, "input": {}, **state}
    part = {"type": "tool", "tool": "bash", "callID": call, "state": state, "id": f"p-{call}"}
    return _event(turn_id, "message.part.updated", {"part": part})


@pytest.fixture
def bridge(tmp_path: Path, runtime: Any, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """A turn of OpenCode or Kilo whose command printed twice within the limit's interval."""
    process = _OpenProcess()
    monkeypatch.setattr("tests.unit.test_runtime_context_events._LiveProcess", lambda: process)
    _, turn, turn_id = _bridge_turn(tmp_path, runtime)
    process.say(*(_command(turn_id, printed) for printed in ("", "", FIRST, LAST)))
    frames = _Frames(turn, process)
    yield SimpleNamespace(
        process=process,
        turn=turn,
        frames=frames,
        command=lambda printed, **state: _command(turn_id, printed, **state),
        settled={"bridge": "settled", "turn_id": turn_id, "status": "completed"},
    )
    frames.close()


@BRIDGES
def test_what_a_command_printed_last_is_stored_while_it_works_on(bridge):
    assert bridge.frames.read(lambda: bridge.frames.shows(LAST))
    count = len(bridge.frames.rows)

    # Once: the command stays silent.
    bridge.frames.read(within=0.8)
    assert len(bridge.frames.rows) == count

    bridge.process.say(bridge.command("", status="completed", output=LAST), bridge.settled)
    bridge.frames.read()
    assert bridge.frames.kinds == [
        "tool_use",
        "raw",
        "raw",
        "raw",
        "tool_result",
        "lifecycle",
        "result",
    ]


@BRIDGES
def test_nothing_held_back_follows_the_commands_result(bridge):
    bridge.process.say(bridge.command("", status="completed", output="finished"))

    bridge.frames.read(within=0.8)
    bridge.process.say(bridge.settled)
    bridge.frames.read()

    assert not bridge.frames.shows(LAST)
    assert bridge.frames.kinds[-3:] == ["tool_result", "lifecycle", "result"]


@BRIDGES
def test_nothing_held_back_follows_the_turns_last_event(bridge):
    # The command never got its result.
    bridge.process.say(bridge.settled)

    bridge.frames.read()

    assert bridge.frames.rows[-1]["kind"] == "result"
    assert not bridge.frames.shows(LAST)
    assert bridge.turn.overdue_events(lambda: True) == []


@BRIDGES
def test_nothing_held_back_is_stored_for_a_stopped_turn(bridge):
    assert bridge.frames.read(lambda: bridge.frames.shows(FIRST))
    bridge.turn.interrupt()

    # The CLI has not answered the Stop yet, and another call still prints.
    bridge.frames.read(within=0.4)
    bridge.process.say(bridge.command("other", call="b"))
    bridge.frames.read(within=0.4)

    assert not bridge.frames.shows(LAST)


@BRIDGES
def test_an_event_still_to_be_read_goes_before_what_was_held_back(bridge):
    assert bridge.frames.read(lambda: bridge.frames.shows(FIRST))
    time.sleep(ReplyPreview.INTERVAL_S)

    assert bridge.turn.overdue_events(lambda: False) == []
    assert len(bridge.turn.overdue_events(lambda: True)) == 1


@BRIDGES
def test_another_commands_output_does_not_keep_the_held_update_waiting(bridge):
    """The CLI is never silent for long enough to be found so."""
    stop = threading.Event()

    def print_on() -> None:
        count = 0
        while not stop.wait(0.02):
            count += 1
            bridge.process.say(bridge.command("." * count, call="b"))

    other = threading.Thread(target=print_on, daemon=True)
    other.start()
    try:
        assert bridge.frames.read(lambda: bridge.frames.shows(LAST), within=2)
    finally:
        stop.set()
        other.join()


def _codex(method: str) -> list[dict[str, Any]]:
    params = {"threadId": "thread-a", "turnId": "turn-a", "itemId": "i"}
    return [
        {"method": method, "params": {**params, "delta": piece}} for piece in ("one ", FIRST, LAST)
    ]


def _grok() -> list[dict[str, Any]]:
    def chunk(text: str) -> dict[str, Any]:
        update = {
            "sessionUpdate": "agent_message_chunk",
            "content": {"type": "text", "text": text},
        }
        return {
            "method": "session/update",
            "params": {"sessionId": "session-a", "update": update},
        }

    return [chunk(piece) for piece in ("one ", FIRST, LAST)]


def _pi() -> list[dict[str, Any]]:
    def update(text: str) -> dict[str, Any]:
        delta = {"type": "text_delta", "contentIndex": 0, "delta": text}
        return {"type": "message_update", "assistantMessageEvent": delta}

    return [update(piece) for piece in ("one ", FIRST, LAST)]


@pytest.mark.parametrize(
    ("runtime_id", "written"),
    [
        pytest.param("codex", _codex("item/commandExecution/outputDelta"), id="codex-command"),
        pytest.param("codex", _codex("item/reasoning/summaryTextDelta"), id="codex-reasoning"),
        pytest.param("codex", _codex("item/agentMessage/delta"), id="codex-answer"),
        pytest.param("grok", _grok(), id="grok-answer"),
        pytest.param("pi", _pi(), id="pi-answer"),
    ],
)
def test_the_last_piece_is_stored_while_the_cli_is_silent(tmp_path, runtime_id, written):
    process: Any = PiProcess("session-a") if runtime_id == "pi" else _OpenProcess()
    _session, turn = _json_runtime_turn(runtime_id, process, tmp_path)
    process.say(*written)
    frames = _Frames(turn, process)
    try:
        assert frames.read(lambda: frames.shows(LAST))
        process.say(_json_settlement(runtime_id))
        frames.read()
        assert frames.rows[-1]["kind"] == "result"
    finally:
        frames.close()


def test_claudes_last_piece_is_stored_while_it_is_silent(tmp_path):
    process = _OpenProcess()
    context, _ = _live(process, tmp_path)
    turn = (
        driver_for(ClaudeCodeRuntime())
        .launch_live(context)
        .start_turn(TurnInput(prompt="go", model="m"))
    )

    def stream(event: dict[str, Any]) -> dict[str, Any]:
        return {"type": "stream_event", "event": event}

    process.say(
        stream({"type": "message_start", "message": {"id": "m1"}}),
        stream({"type": "content_block_start", "index": 0, "content_block": {"type": "text"}}),
        *(
            stream(
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "text_delta", "text": piece},
                }
            )
            for piece in ("one ", FIRST, LAST)
        ),
    )
    frames = _Frames(turn, process)
    try:
        assert frames.read(lambda: frames.shows(LAST))
    finally:
        frames.close()
