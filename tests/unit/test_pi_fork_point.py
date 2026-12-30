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
from cloud_agent_host.runtimes import PI_MCP_BRIDGE
from cloud_agent_host.runtimes.live import get_driver
from cloud_agent_host.runtimes.pi import session as pi_session, turn as pi_turn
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


@pytest.mark.timeout(10)
@pytest.mark.parametrize(
    "session",
    [
        pytest.param(_entries(1, "answer", moves={1: 1}), id="its-own-parent"),
        pytest.param(_entries(1, "user", "answer", moves={1: 2}), id="a-longer-circle"),
    ],
)
def test_entries_that_lead_in_a_circle_are_refused(session):
    """The sandbox writes them, and the process that reads them serves every chat of the host."""
    assert end_of_turn(session, 1) is None


@pytest.fixture(autouse=True)
def _no_lost_numbers(monkeypatch):
    """Sessions of one name in every test share nothing."""
    monkeypatch.setattr(pi_session, "_LOST_NUMBERS", {})


def _command(name: str, source: str, path: str) -> dict[str, Any]:
    """A command as pi 0.73.1 and 1.2.0 list it."""
    return {"name": name, "source": source, "sourceInfo": {"path": path, "source": "cli"}}


_BRIDGE = _command(TURNS_COMMAND, "extension", PI_MCP_BRIDGE)
_REVIEW = _command("review", "extension", "/plugins/one/index.ts")
#: What a package can bring besides an extension.
_MESSAGES = [
    _command("skill:notes", "skill", "/plugins/one/skills/notes/SKILL.md"),
    _command("greet", "prompt", "/plugins/one/prompts/greet.md"),
]
_OLDER_CHAT = _entries("user", "answer", "user", "answer", "user", "answer")


class _Pi:
    """A session of a chat with plugins, and the process it writes to."""

    def __init__(
        self,
        tmp_path: Path,
        *,
        resumes: str | None = None,
        commands: tuple[dict[str, Any], ...] = (_REVIEW, _BRIDGE),
        plugins: bool = True,
    ) -> None:
        self.process = PiProcess()
        self.process.before_reading = self._read
        self.process.command = None
        self.entries = _entries(1, "user", "answer", 2, 3, "user", "answer")
        self.commands = [*commands, *_MESSAGES]
        #: What pi writes when it is to number a turn, given the request's id.
        self.numbered = lambda request_id: [pi_answer("prompt", request_id)]
        context, _spawned = _protocol_context(self.process, tmp_path)
        if plugins:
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
            self.process.say(pi_answer("get_commands", command["id"], commands=self.commands))
        elif command["type"] == "get_fork_messages":
            messages = [{"entryId": f"e{at}", "text": "said"} for at in (0, 2, 4)]
            self.process.say(pi_answer("get_fork_messages", command["id"], messages=messages))
        elif command["type"] in ("fork", "clone"):
            self.process.state["sessionId"] = "pi-child"
            self.process.say(pi_answer(command["type"], command["id"], cancelled=False))
        elif command["type"] == "prompt" and command["id"].startswith("number-"):
            self.process.say(*self.numbered(command["id"]))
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


def test_a_prompt_that_names_the_hosts_command_is_text_in_a_chat_without_plugins(tmp_path):
    pi = _Pi(tmp_path, plugins=False)

    pi.turn(f"/{TURNS_COMMAND} fork e2")

    assert pi.prompts == [f" /{TURNS_COMMAND} fork e2"]


@pytest.mark.parametrize(("turn_no", "entry"), [(1, "e2"), (2, "e3"), (3, "e6")])
def test_a_fork_ends_with_the_last_entry_of_its_turn(tmp_path, turn_no, entry):
    pi = _Pi(tmp_path, resumes="pi-a")

    assert pi.fork(turn_no) == "pi-child"

    assert pi.prompts == [f"/{TURNS_COMMAND} list", f"/{TURNS_COMMAND} fork {entry}"]


@pytest.mark.parametrize(
    ("turn_no", "command"),
    [
        (1, {"type": "fork", "entryId": "e2"}),
        (2, {"type": "fork", "entryId": "e4"}),
        (3, {"type": "clone"}),
    ],
)
def test_an_older_chat_whose_plugins_have_no_command_is_forked_by_its_messages(
    tmp_path, turn_no, command
):
    pi = _Pi(tmp_path, resumes="pi-a", commands=(_BRIDGE,))
    pi.entries = _OLDER_CHAT

    assert pi.fork(turn_no) == "pi-child"

    [sent] = [sent for sent in pi.process.commands if sent["type"] in ("fork", "clone")]
    assert {key: value for key, value in sent.items() if key != "id"} == command


def test_an_older_chat_whose_plugin_has_a_command_is_not_forked_and_goes_on(tmp_path):
    pi = _Pi(tmp_path, resumes="pi-a")
    pi.entries = _OLDER_CHAT

    with pytest.raises(DriverError, match=_REFUSED):
        pi.fork(2)

    assert not pi.process.sent_of("get_fork_messages")
    assert not [event for event in pi.turn("three") if event.event_type == "raw"]


@pytest.mark.parametrize(
    "entries",
    [
        pytest.param(_entries(1, "user", "answer", 0, "user", "answer"), id="numbered"),
        pytest.param(_entries("user", "answer", 0, "user", "answer"), id="only-a-lost-number"),
    ],
)
def test_a_chat_with_numbers_is_never_forked_by_its_messages(tmp_path, entries):
    pi = _Pi(tmp_path, resumes="pi-a", commands=(_BRIDGE,))
    pi.entries = entries

    with pytest.raises(DriverError, match=_REFUSED):
        pi.fork(2)

    assert not pi.process.sent_of("get_fork_messages")


def test_a_session_that_a_plugin_moved_pi_to_is_not_forked(tmp_path):
    pi = _Pi(tmp_path, resumes="pi-a")
    pi.entries["id"] = "pi-b"

    with pytest.raises(DriverError, match=_REFUSED):
        pi.fork(1)


@pytest.mark.parametrize(
    "commands",
    [
        pytest.param((_REVIEW,), id="none"),
        pytest.param(
            (_command(TURNS_COMMAND, "extension", "/plugins/one/index.ts"),), id="a-plugins-own"
        ),
    ],
)
def test_a_pi_without_the_bridges_command_is_sent_none(tmp_path, commands):
    """It would take the line for a message to the model."""
    pi = _Pi(tmp_path, commands=commands)
    pi.turn("one")

    with pytest.raises(DriverError, match=_REFUSED):
        pi.fork(1)

    assert pi.prompts == ["one"]


_THREW = {
    "type": "extension_error",
    "extensionPath": f"command:{TURNS_COMMAND}",
    "event": "command",
    "error": "ENOSPC",
}


@pytest.mark.parametrize(
    ("resumes", "number", "lost"), [(None, "new", "lost new"), ("pi-a", "next", "lost")]
)
@pytest.mark.parametrize(
    "numbered",
    [
        pytest.param(lambda request_id: [_THREW, pi_answer("prompt", request_id)], id="throws"),
        pytest.param(
            lambda request_id: [{**pi_answer("prompt", request_id), "success": False}],
            id="is-refused",
        ),
        pytest.param(lambda _request_id: [], id="gives-no-answer"),
    ],
)
def test_a_turn_whose_number_fails_goes_on_and_the_session_notes_it(
    tmp_path, numbered, resumes, number, lost
):
    pi = _Pi(tmp_path, resumes=resumes)
    pi.numbered = numbered

    pi.turn("one")
    pi.turn("two")

    number, lost = f"/{TURNS_COMMAND} {number}", f"/{TURNS_COMMAND} {lost}"
    assert pi.prompts == [number, "one", lost, lost, "two"]
    # The next process of the same session, had pi not noted it either.
    resumed = _Pi(tmp_path, resumes="pi-a")
    with pytest.raises(DriverError, match=_REFUSED):
        resumed.fork(1)


def test_a_chat_whose_first_number_was_lost_is_never_forked_by_its_messages(tmp_path):
    pi = _Pi(tmp_path, commands=(_BRIDGE,))
    pi.numbered = lambda request_id: [_THREW, pi_answer("prompt", request_id)]
    pi.entries = _OLDER_CHAT
    pi.turn("one")

    with pytest.raises(DriverError, match=_REFUSED):
        pi.fork(1)

    assert not pi.process.sent_of("get_fork_messages")


@pytest.mark.parametrize("listed", [[_REVIEW], None, ["review"]])
def test_a_turn_that_ran_without_the_command_costs_a_numbered_chat_its_forks(tmp_path, listed):
    without = _Pi(tmp_path, resumes="pi-a")
    without.commands = listed
    without.turn("four")
    assert without.prompts == ["four"]

    pi = _Pi(tmp_path, resumes="pi-a")
    with pytest.raises(DriverError, match=_REFUSED):
        pi.fork(3)
    pi.turn("five")

    assert pi.prompts[1:] == [f"/{TURNS_COMMAND} lost", "five"]


def test_a_number_that_a_stopped_pi_never_read_is_lost(tmp_path, monkeypatch):
    monkeypatch.setattr(pi_turn, "PI_STOP_S", 0.05)
    pi = _Pi(tmp_path, resumes="pi-a")
    pi.session.ensure_started(model="m", reasoning_effort=None)
    pi.process.before_reading = lambda _line: None
    pi.process.mute = True

    turn = pi.session.start_turn(TurnInput(prompt="three", model="m"))
    turn.interrupt()
    for _event in turn.iter_events():
        pass

    assert turn.wait().native_turn_settled
    with pytest.raises(DriverError, match=_REFUSED):
        _Pi(tmp_path, resumes="pi-a").fork(1)


def test_the_bridge_offers_the_command_that_the_host_runs():
    source = (Path(__file__).resolve().parents[2] / "deploy/sandbox/pi-mcp-bridge.ts").read_text()

    assert f'const TURNS_COMMAND = "{TURNS_COMMAND}";' in source
