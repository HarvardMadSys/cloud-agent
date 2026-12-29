"""A message that Claude reads after its answer leaves a prompt in its history that no Fork counts.

Claude opens a turn of its own for such a message. The host stops it, and the platform sends the
message as its next turn, so the history holds it twice.
"""

from __future__ import annotations

import json
import sys
import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from tests.unit.test_claude_turn_settlement import (
    _INIT,
    _call,
    _read,
    _turn,
    resident,  # noqa: F401  (a fixture)
)
from tests.unit.test_native_fork_helpers import _claude_script

from cloud_agent_host.runtimes.claude.session import SENT_INTO_TURN

if TYPE_CHECKING:
    from pathlib import Path

_LATE = f"{SENT_INTO_TURN}4aaa-8aaa-aaaaaaaaaaaa"
_INTERRUPT = "[Request interrupted by user]"


def _record(kind: str, uid: str, text: str, **fields: Any) -> dict[str, Any]:
    content = [{"type": "text", "text": text}]
    return {"type": kind, "uuid": uid, "message": {"role": kind, "content": content}, **fields}


#: Three turns. ``also test it`` was sent into the first, read late, and is the second.
_HISTORY = [
    _record("user", "user-1", "build it"),
    _record("assistant", "assistant-1", "Built."),
    _record("user", _LATE, "also test it"),
    _record("assistant", "assistant-late", "I w"),
    _record("user", "stopped", _INTERRUPT, interruptedByCancel=True),
    _record("user", "user-2", "also test it"),
    _record("assistant", "assistant-2", "Tested."),
    _record("user", "user-3", "commit"),
    _record("assistant", "assistant-3", "Committed."),
]


def test_a_message_sent_into_a_turn_has_an_id_that_a_fork_knows(resident, monkeypatch):  # noqa: F811
    turn = _turn(resident, "build it")
    resident.process.emit(_INIT, _read("build it"), _call("toolu_1", "make"))
    next(event for event in turn.iter_events() if event.event_type == "tool_use")
    for number in range(2):
        assert turn.inject("also test it", message_id=f"apmsg_{number}").accepted

    prompt, *sent = [json.loads(line)["uuid"] for line in resident.process.sent[-3:]]
    assert not prompt.startswith(SENT_INTO_TURN)
    assert sent[0] != sent[1]
    for sent_as in sent:
        assert sent_as.startswith(SENT_INTO_TURN)
        assert str(uuid.UUID(sent_as)) == sent_as
        assert uuid.UUID(sent_as).version == 4
    assert _claude_script(monkeypatch)["SENT_INTO_TURN"] == SENT_INTO_TURN


@pytest.mark.parametrize("copied", [False, True])
def test_a_fork_does_not_count_a_late_message(monkeypatch, copied):
    """In a chat that was forked, the record has another id and names the one it had."""
    history = _HISTORY
    if copied:
        history = [
            {**entry, "uuid": f"copy-{number}", "forkedFrom": {"messageUuid": entry["uuid"]}}
            for number, entry in enumerate(_HISTORY)
        ]
    anchor = _claude_script(monkeypatch)["assistant_anchor"]

    # The first turn ends at its own answer, without the message and what Claude began to answer.
    ends = [anchor(history, turn) for turn in (1, 2, 3)]
    assert ends == [history[position]["uuid"] for position in (1, 6, 8)]
    with pytest.raises(ValueError, match=r"4 of 3"):
        anchor(history, 4)


def _forked(monkeypatch, tmp_path: Path, entries: list[dict[str, Any]], turn: int) -> str:
    """Run the helper, whose SDK gives each record a new id; the written child."""
    script = _claude_script(monkeypatch)
    child = tmp_path / "child.jsonl"

    def fork(_session: str, *, directory: str, up_to_message_id: str) -> SimpleNamespace:
        assert directory == "/workspace"
        lines, parent = [], None
        for number, entry in enumerate(entries):
            uid = f"copy-{number}"
            copied = {
                **entry,
                "uuid": uid,
                "parentUuid": parent,
                "forkedFrom": {"messageUuid": entry["uuid"]},
            }
            lines.append(json.dumps(copied))
            parent = uid
            if entry["uuid"] == up_to_message_id:
                break
        child.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return SimpleNamespace(session_id="child")

    names = script["main"].__globals__
    monkeypatch.setitem(names, "_session_entries", lambda *_args, **_kwargs: entries)
    monkeypatch.setitem(names, "_resolve_session_file_path", lambda *_args: child)
    monkeypatch.setitem(names, "fork_session", fork)
    monkeypatch.setattr(sys, "argv", ["claude-session-fork", "source", str(turn)])
    script["main"]()
    return child.read_text(encoding="utf-8")


def test_a_fork_of_a_fork_does_not_count_it_either(monkeypatch, tmp_path):
    child = [json.loads(line) for line in _forked(monkeypatch, tmp_path, _HISTORY, 3).splitlines()]

    assert child[2]["uuid"].startswith(SENT_INTO_TURN)
    assert [entry["parentUuid"] for entry in child[1:]] == [entry["uuid"] for entry in child[:-1]]
    grandchild = _forked(monkeypatch, tmp_path, child, 3).splitlines()
    assert json.loads(grandchild[2])["uuid"].startswith(SENT_INTO_TURN)
    assert len(grandchild) == len(_HISTORY)
    assert not list(tmp_path.glob("tmp*")), "a file is left behind"


def test_a_fork_that_cannot_mark_them_again_is_made_all_the_same(monkeypatch, tmp_path, capsys):
    def no_space(*_args, **_kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("os.replace", no_space)
    child = _forked(monkeypatch, tmp_path, _HISTORY, 3).splitlines()

    assert len(child) == len(_HISTORY)
    assert json.loads(capsys.readouterr().out)["session_id"] == "child"
    assert [path.name for path in tmp_path.iterdir()] == ["child.jsonl"]


def test_a_late_message_answered_within_the_turn_does_not_end_it(monkeypatch):
    """Claude goes on to it while a background agent holds the turn open, and nobody stops it."""
    history = [
        *_HISTORY[:4],
        _record("assistant", "assistant-agent", "The agent is done."),
        # It was read, so the platform did not send it again.
        *_HISTORY[7:],
    ]
    assert _claude_script(monkeypatch)["assistant_anchor"](history, 1) == "assistant-agent"


@pytest.mark.parametrize("before", ["", "Notes of the platform.\n\n"])
def test_a_late_message_that_was_sent_again_ends_the_turn_without_a_stop(monkeypatch, before):
    """Claude may have ended its answer to it before the host's Stop came."""
    anchor = _claude_script(monkeypatch)["assistant_anchor"]
    history = [*_HISTORY[:4], _record("user", "sent-again", f"{before}also test it")]
    assert anchor(history, 1) == "assistant-1"

    another = [*_HISTORY[:4], _record("user", "another", "please also test it")]
    assert anchor(another, 1) == "assistant-late"
