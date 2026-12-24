"""What a turn stores of a running command's output, which OpenCode and Kilo resend whole.

An update has the fields and their order of OpenCode 1.18.9: the output ahead of the command.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from tests.unit.test_live_sessions import _turn_lines
from tests.unit.test_runtime_context_events import _bridge_turn, _event

from cloud_agent_host.runtimes import KiloRuntime, OpencodeRuntime
from cloud_agent_host.runtimes.events import RAW, RAW_TEXT_CHARS, TOOL_RESULT
from cloud_agent_host.runtimes.http_bridge import parts

if TYPE_CHECKING:
    from pathlib import Path

    from cloud_agent_host.harness_event import HarnessEvent

BOTH = pytest.mark.parametrize("runtime", [OpencodeRuntime, KiloRuntime])


class Commands:
    """A turn whose commands print one piece every ``pace`` seconds."""

    def __init__(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        *,
        pace: float,
        runtime: Any = OpencodeRuntime,
    ) -> None:
        self._process, self.turn, self._turn_id = _bridge_turn(tmp_path, runtime)
        self._pace = pace
        self._now = 0.0
        monkeypatch.setattr(parts, "time", SimpleNamespace(monotonic=lambda: self._now))

    def running(self, printed: str, *, call: str = "a", command: str = "make") -> dict[str, Any]:
        output = {"metadata": {"output": printed}}
        return self._part(call, {**output, "status": "running", "input": {"command": command}})

    def completed(self, printed: str, *, call: str = "a") -> dict[str, Any]:
        return self._part(call, {"status": "completed", "input": {}, "output": printed})

    def _part(self, call: str, state: dict[str, Any]) -> dict[str, Any]:
        part = {"type": "tool", "tool": "bash", "callID": call, "state": state, "id": f"p-{call}"}
        return _event(self._turn_id, "message.part.updated", {"part": part})

    def stored(self, *updates: dict[str, Any]) -> list[HarnessEvent]:
        """The rows of ``updates``, without a first one's, which is the call itself."""
        settled = {"bridge": "settled", "turn_id": self._turn_id, "status": "completed"}
        self._process.feed = _turn_lines(*updates, settled)
        rows = []
        for line in self.turn.raw_lines():
            self._now += self._pace
            events = self.turn.events_for_line(line)
            rows += [event for event in events if event.event_type in (RAW, TOOL_RESULT)]
        return rows


def _shows(row: HarnessEvent, printed: str) -> bool:
    """Whether a stored row holds all that its command had printed."""
    return json.dumps(printed) in row.payload["text"][:RAW_TEXT_CHARS]


@BOTH
def test_a_running_commands_output_takes_at_most_five_rows_a_second(tmp_path, monkeypatch, runtime):
    commands = Commands(tmp_path, monkeypatch, pace=0.01, runtime=runtime)
    printed = ["." * count for count in range(200)]

    *running, result = commands.stored(
        *map(commands.running, printed), commands.completed(printed[-1])
    )

    # Two seconds of dots.
    assert 9 <= len(running) <= 11
    assert _shows(running[0], printed[1])
    assert (result.event_type, result.payload["content"]) == (TOOL_RESULT, printed[-1])


def test_a_commands_first_output_does_not_wait(tmp_path, monkeypatch):
    commands = Commands(tmp_path, monkeypatch, pace=0.1)
    printed = ["", "", "Installing\n", "Installing\n1 of 9\n"]

    rows = commands.stored(*map(commands.running, printed))

    # The servers send an empty output as the command starts.
    assert [_shows(row, "Installing\n") for row in rows] == [False, True]


@BOTH
def test_output_that_no_longer_fits_a_row_is_stored_once(tmp_path, monkeypatch, runtime):
    commands = Commands(tmp_path, monkeypatch, pace=1, runtime=runtime)
    printed = ["one line of a verbose build\n" * count for count in range(200)]

    rows = commands.stored(*map(commands.running, printed))

    shown = [_shows(row, output) for row, output in zip(rows, printed[1:], strict=False)]
    assert len(rows) > 100
    assert shown == [True] * (len(rows) - 1) + [False]


def test_a_long_command_leaves_its_output_in_the_rows(tmp_path, monkeypatch):
    commands = Commands(tmp_path, monkeypatch, pace=1)
    printed = [f"step {count}\n" for count in range(6)]
    script = "echo " + "x" * 2 * RAW_TEXT_CHARS

    rows = commands.stored(*(commands.running(output, command=script) for output in printed))

    assert [_shows(row, output) for row, output in zip(rows, printed[1:], strict=True)] == [
        True
    ] * 5


def test_commands_that_run_at_once_have_a_limit_each(tmp_path, monkeypatch):
    commands = Commands(tmp_path, monkeypatch, pace=0.01)
    printed = ["." * count for count in range(100)]

    rows = commands.stored(
        *(commands.running(output, call=call) for output in printed for call in ("a", "b")),
        *(commands.completed(printed[-1], call=call) for call in ("a", "b")),
    )

    for call in ("a", "b"):
        # Two seconds of dots, and the result.
        assert 10 <= sum(f'"callID": "{call}"' in str(row.raw_line) for row in rows) <= 12
    assert commands.turn.running_output._due == {}
