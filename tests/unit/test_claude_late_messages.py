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
    _INTERRUPTED,
    _RESULT,
    _call,
    _read,
    _turn,
    resident,  # noqa: F401  (a fixture)
)
from tests.unit.test_native_fork_helpers import _claude_script

from cloud_agent_host.runtimes.claude.late_messages import (
    SENT_AGAIN,
    SENT_INTO_TURN,
    id_sent_again,
)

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
    script = _claude_script(monkeypatch)
    assert (script["SENT_INTO_TURN"], script["SENT_AGAIN"]) == (SENT_INTO_TURN, SENT_AGAIN)


def test_a_later_turn_does_not_forget_what_still_waits(resident):  # noqa: F811
    def uuids() -> list[str]:
        sent = [json.loads(line) for line in resident.process.sent]
        return [line["uuid"] for line in sent if line["type"] == "user"]

    for prompt, late in (("build it", ["continue", "push"]), ("continue", ["wait"])):
        turn = _turn(resident, prompt)
        resident.process.emit(_INIT, _read(prompt), _call(f"toolu_{prompt}", "make"))
        events = turn.iter_events()
        next(event for event in events if event.event_type == "tool_use")
        for text in late:
            assert turn.inject(text, message_id=f"apmsg_{text}").accepted
        merged = _read("\n".join(late))
        resident.process.emit(_RESULT, _INIT, merged, _RESULT, _INTERRUPTED)
        list(events)
    _, _, push, _, wait = uuids()
    for prompt in ("push", "wait"):
        turn = _turn(resident, prompt)
        resident.process.emit(_INIT, _read(prompt), _RESULT)
        list(turn.iter_events())
    ends = [uid.removeprefix(SENT_INTO_TURN) for uid in (push, wait)]
    assert uuids()[-2:] == [SENT_AGAIN + end for end in ends]


def test_a_message_that_is_sent_again_is_linked_to_the_one_read_too_late(resident):  # noqa: F811
    def uuids() -> list[str]:
        sent = [json.loads(line) for line in resident.process.sent]
        return [line["uuid"] for line in sent if line["type"] == "user"]

    turn = _turn(resident, "build it")
    resident.process.emit(_INIT, _read("build it"), _call("toolu_1", "make"))
    events = turn.iter_events()
    next(event for event in events if event.event_type == "tool_use")
    for text in ("continue", "and test it"):
        assert turn.inject(text, message_id=f"apmsg_{text}").accepted
    first, second = uuids()[1:]
    resident.process.emit(_RESULT, _INIT, _read("continue\nand test it"), _RESULT, _INTERRUPTED)
    list(events)

    # The owner's own prompt ends with none of them, and the last one was sent again before.
    for prompt in ("Notes.\n\ncontinue", "commit", "and test it ", "continue"):
        turn = _turn(resident, prompt)
        resident.process.emit(_INIT, _read(prompt), _RESULT)
        list(turn.iter_events())
    again, own, also, repeated = uuids()[3:]
    assert again == SENT_AGAIN + first.removeprefix(SENT_INTO_TURN)
    assert also == SENT_AGAIN + second.removeprefix(SENT_INTO_TURN)
    assert str(uuid.UUID(again)) == again
    assert not own.startswith(SENT_AGAIN)
    assert not repeated.startswith(SENT_AGAIN)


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


def _finished(text: str = "Tested in the turn.") -> dict[str, Any]:
    record = _record("assistant", "assistant-late", text)
    record["message"]["stop_reason"] = "end_turn"
    return record


@pytest.mark.parametrize("forks", [0, 1, 2])
def test_a_prompt_marked_as_sent_again_ends_the_turn_at_its_message(monkeypatch, tmp_path, forks):
    """Claude may have ended its answer to the message before the host's Stop came."""
    history = [
        *_HISTORY[:3],
        _finished(),
        _record("user", f"{SENT_AGAIN}{_LATE.removeprefix(SENT_INTO_TURN)}", "Notes. also test it"),
        *_HISTORY[6:],
    ]
    for _ in range(forks):
        written = _forked(monkeypatch, tmp_path, history, 3).splitlines()
        history = [json.loads(line) for line in written]
    anchor = _claude_script(monkeypatch)["assistant_anchor"]
    assert [anchor(history, turn) for turn in (1, 2, 3)] == [
        history[at]["uuid"] for at in (1, 5, 7)
    ]


@pytest.mark.parametrize("texts", [["also test it", "push"], ["also test it", "wait", "push"]])
def test_late_messages_in_one_record_are_known_by_the_first_one(monkeypatch, texts):
    """Claude keeps the id of the last one only, and the first one is sent again first."""
    late = _record("user", _LATE, "")
    late["message"]["content"] = [{"type": "text", "text": text} for text in texts]
    again = _record("user", f"{SENT_AGAIN}4bbb-8bbb-bbbbbbbbbbbb", "Notes.\n\nalso test it")
    anchor = _claude_script(monkeypatch)["assistant_anchor"]
    assert anchor([*_HISTORY[:2], late, _finished(), again], 1) == "assistant-1"

    other = _record("user", again["uuid"], "commit")
    assert anchor([*_HISTORY[:2], late, _finished(), other], 1) == "assistant-late"


def test_a_prompt_takes_the_id_of_the_unread_message_that_it_is():
    unread = {f"{SENT_INTO_TURN}{end}": text for end, text in enumerate(["tinue", "continue", "x"])}
    unread[f"{SENT_INTO_TURN}3"] = "continue"
    assert id_sent_again(unread, "Notes.\n\ncontinue ") == f"{SENT_AGAIN}1"
    assert id_sent_again(unread, "continue") == f"{SENT_AGAIN}3"
    assert id_sent_again(unread, "tinue") == f"{SENT_AGAIN}0"
    assert id_sent_again(unread, "tinue") is None
    assert list(unread.values()) == ["x"]


def test_an_owner_who_repeats_a_word_does_not_shorten_the_turn_before(monkeypatch):
    """The first one was read and answered in the turn, which a background agent held open."""
    history = [*_HISTORY[:3], _finished(), _record("user", "user-2", "also test it")]
    assert _claude_script(monkeypatch)["assistant_anchor"](history, 1) == "assistant-late"

    # The prompt is another message, sent again, whose text is the same by chance.
    history[-1]["uuid"] = f"{SENT_AGAIN}4bbb-8bbb-bbbbbbbbbbbb"
    assert _claude_script(monkeypatch)["assistant_anchor"](history, 1) == "assistant-late"


@pytest.mark.parametrize("before", ["", "Notes of the platform.\n\n"])
def test_a_message_sent_again_in_a_new_process_is_known_by_its_unfinished_answer(
    monkeypatch, before
):
    """The new process has no memory of the message, so its prompt has no mark."""
    anchor = _claude_script(monkeypatch)["assistant_anchor"]
    history = [*_HISTORY[:4], _record("user", "sent-again", f"{before}also test it")]
    assert anchor(history, 1) == "assistant-1"

    another = [*_HISTORY[:4], _record("user", "another", "please also test it")]
    assert anchor(another, 1) == "assistant-late"
