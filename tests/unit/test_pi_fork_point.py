"""A Fork of a pi chat with plugins ends where the chosen turn ended.

A plugin's command can end a turn without a message in pi's session, so the turns are numbered
there. ``tests/external/test_pi_fork_turns.py`` runs the same with the real CLI.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from tests.support.pi_process import PiProcess, pi_answer
from tests.unit.test_live_sessions import _protocol_context

from cloud_agent_host.drivers import DriverError, HarnessSession, TurnInput
from cloud_agent_host.runtimes.live import get_driver
from cloud_agent_host.runtimes.pi.fork_point import TURNS_COMMAND, end_of_turn

_REFUSED = "pi native history does not contain the requested fork turn"


def _entries(*kinds: int | str, moves: dict[int, int] | None = None) -> dict[str, Any]:
    """A session as the bridge reports it: a turn's number, ``user``, ``answer`` or ``note``.

    Entries are named ``e0``, ``e1`` and so on, each after the one before it unless ``moves``
    names another.
    """
    listed = [
        {
            "id": f"e{at}",
            "parent": f"e{(moves or {}).get(at, at - 1)}" if at else None,
            "turn": kind if isinstance(kind, int) else None,
            "answer": kind == "answer",
        }
        for at, kind in enumerate(kinds)
    ]
    return {TURNS_COMMAND: listed, "id": "pi-a", "leaf": listed[-1]["id"] if listed else None}


_MESSAGE_COMMAND_MESSAGE = _entries(1, "user", "answer", 2, 3, "user", "answer")


@pytest.mark.parametrize(
    ("session", "turn_no", "end"),
    [
        pytest.param(_MESSAGE_COMMAND_MESSAGE, 1, "e2", id="message-before-command"),
        pytest.param(_MESSAGE_COMMAND_MESSAGE, 2, "e3", id="command"),
        pytest.param(_MESSAGE_COMMAND_MESSAGE, 3, "e6", id="message-after-command"),
        pytest.param(_entries(1, 2, "user", "answer", 3), 2, "e3", id="command-first"),
        pytest.param(_entries(1, "user", "answer", 2, "note", 3), 2, "e4", id="command-adds"),
        pytest.param(
            _entries(1, "user", "answer", 2, "user", "answer", "user", "answer", 3, "user"),
            2,
            "e7",
            id="command-with-two-messages",
        ),
        pytest.param(_MESSAGE_COMMAND_MESSAGE, 4, None, id="no-such-turn"),
        pytest.param(_entries("user", "answer"), 1, None, id="without-numbers"),
        pytest.param(_entries(), 1, None, id="empty"),
        pytest.param(_entries(1, 2, "user", "answer"), 1, None, id="nothing-to-save-yet"),
    ],
)
def test_a_turn_ends_before_the_next_ones_number(session, turn_no, end):
    assert end_of_turn(session, turn_no) == end


@pytest.mark.parametrize(("turn_no", "end"), [(1, "e2"), (2, "e5"), (3, None), (4, None)])
def test_turns_after_a_plugin_went_back_are_refused(turn_no, end):
    """The third turn moves pi back to the end of the first, and the fourth goes on there."""
    session = _entries(1, "user", "answer", 2, "user", "answer", 3, 4, "user", moves={7: 2})

    assert end_of_turn(session, turn_no) == end


@pytest.mark.parametrize(("turn_no", "end"), [(1, "e2"), (2, None), (3, None), (4, None)])
def test_turns_after_a_plugin_left_the_session_are_refused(turn_no, end):
    """The second turn moves pi to another session, where the third is; the fourth is back here."""
    session = _entries(1, "user", "answer", 2, 0, 4, "user", "answer")

    assert end_of_turn(session, turn_no) == end


class _Pi:
    """A session of a chat with plugins, and the process it writes to."""

    def __init__(self, tmp_path: Path, *, resumes: str | None = None, bridge: bool = True) -> None:
        self.process = PiProcess()
        self.process.before_reading = self._read
        self.entries = _entries(1, "user", "answer", 2, 3, "user", "answer")
        self._bridge = bridge
        context, _spawned = _protocol_context(self.process, tmp_path)
        env = {**context.base_env, "AGENT_PLUGIN_PATHS": '["/plugins/one"]'}
        context = replace(context, base_env=env)
        driver = get_driver("pi")
        self.session: HarnessSession[Any] = (
            driver.launch_live(context)
            if resumes is None
            else driver.launch_resident_live(context, session_id=resumes)
        )

    def _read(self, line: str) -> None:
        command = json.loads(line)
        if command["type"] == "get_commands":
            names = ["review", *([TURNS_COMMAND] if self._bridge else [])]
            commands = [{"name": name, "source": "extension"} for name in names]
            self.process.say(pi_answer("get_commands", command["id"], commands=commands))
        elif command["type"] == "prompt":
            words = command["message"].split(" ")
            if words == [f"/{TURNS_COMMAND}", "list"]:
                self.process.say(
                    {
                        "type": "extension_ui_request",
                        "id": "u",
                        "method": "notify",
                        "message": json.dumps(self.entries),
                    }
                )
            elif words[:2] == [f"/{TURNS_COMMAND}", "fork"]:
                self.process.state["sessionId"] = "pi-child"
            self.process.say(pi_answer("prompt", command["id"]))
            if not command["message"].startswith("/"):
                self.process.say(
                    {"type": "agent_start"},
                    {
                        "type": "message_update",
                        "assistantMessageEvent": {"type": "text_end", "content": "Done."},
                    },
                    {"type": "message_end", "message": {"role": "assistant"}},
                    {"type": "agent_end", "messages": []},
                )

    def turn(self, prompt: str) -> list[Any]:
        """Run one turn; returns its events."""
        turn = self.session.start_turn(TurnInput(prompt=prompt, model="m"))
        events = list(turn.iter_events())
        assert turn.wait().status == "completed"
        return events

    def fork(self, turn_no: int) -> str:
        """Fork at a turn, as the supervisor asks for it."""
        self.session.ensure_started(model="m", reasoning_effort=None)
        return self.session.fork_native(
            source_session_id="pi-a", operation_id="op", source_native_turn_no=turn_no
        )

    @property
    def prompts(self) -> list[str]:
        """Everything pi was given to run."""
        return [command["message"] for command in self.process.sent_of("prompt")]


def test_every_turn_of_a_chat_with_plugins_is_numbered_before_its_prompt(tmp_path):
    pi = _Pi(tmp_path)

    events = [*pi.turn("one"), *pi.turn("two")]

    assert pi.prompts == [f"/{TURNS_COMMAND} new", "one", f"/{TURNS_COMMAND} next", "two"]
    assert not [event for event in events if event.event_type == "raw"]


def test_a_resumed_session_goes_on_with_its_numbers(tmp_path):
    pi = _Pi(tmp_path, resumes="pi-a")

    pi.turn("three")

    assert pi.prompts == [f"/{TURNS_COMMAND} next", "three"]


def test_a_prompt_that_names_the_hosts_command_is_text(tmp_path):
    pi = _Pi(tmp_path)

    pi.turn(f"/{TURNS_COMMAND} new")

    assert pi.prompts == [f"/{TURNS_COMMAND} new", f" /{TURNS_COMMAND} new"]


@pytest.mark.parametrize(("turn_no", "entry"), [(1, "e2"), (2, "e3"), (3, "e6")])
def test_a_fork_ends_with_the_last_entry_of_its_turn(tmp_path, turn_no, entry):
    pi = _Pi(tmp_path, resumes="pi-a")

    assert pi.fork(turn_no) == "pi-child"

    assert pi.prompts == [f"/{TURNS_COMMAND} list", f"/{TURNS_COMMAND} fork {entry}"]


def test_a_chat_begun_without_numbers_is_not_forked_and_goes_on(tmp_path):
    pi = _Pi(tmp_path, resumes="pi-a")
    pi.entries = _entries("user", "answer", "user", "answer")

    with pytest.raises(DriverError, match=_REFUSED):
        pi.fork(2)

    assert pi.prompts == [f"/{TURNS_COMMAND} list"]
    assert not [event for event in pi.turn("three") if event.event_type == "raw"]


def test_a_session_that_a_plugin_moved_pi_to_is_not_forked(tmp_path):
    pi = _Pi(tmp_path, resumes="pi-a")
    pi.entries["id"] = "pi-b"

    with pytest.raises(DriverError, match=_REFUSED):
        pi.fork(1)


def test_a_pi_without_the_command_is_sent_none(tmp_path):
    """It would take the line for a message to the model."""
    pi = _Pi(tmp_path, bridge=False)
    pi.turn("one")

    with pytest.raises(DriverError, match=_REFUSED):
        pi.fork(1)

    assert pi.prompts == ["one"]


def test_the_bridge_offers_the_command_that_the_host_runs():
    source = (Path(__file__).resolve().parents[2] / "deploy/sandbox/pi-mcp-bridge.ts").read_text()

    assert f'const TURNS_COMMAND = "{TURNS_COMMAND}";' in source
