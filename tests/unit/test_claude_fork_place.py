"""Where a Fork finds its turn in Claude's history, which may hold more or fewer prompts."""

from __future__ import annotations

import json
import sys
from types import SimpleNamespace
from typing import Any

import pytest
from tests.unit.test_native_fork_helpers import _claude_script

from cloud_agent_host.runtimes.claude import member as claude_member
from cloud_agent_shared.fork_prompt import fork_prompt


def _user(text: str) -> dict[str, Any]:
    return {
        "type": "user",
        "message": {"role": "user", "content": [{"type": "text", "text": text}]},
    }


def _answered(text: str) -> list[dict[str, Any]]:
    content = [{"type": "text", "text": "ok"}]
    return [
        _user(text),
        {"type": "assistant", "message": {"role": "assistant", "content": content}},
    ]


def _printed(text: str) -> dict[str, Any]:
    return {"type": "system", "subtype": "local_command", "content": text}


def _refused(command: str) -> list[dict[str, Any]]:
    """A command that Claude runs only in a terminal."""
    printed = "<local-command-stdout>not available</local-command-stdout>"
    return [_printed(command), _printed(printed)]


def _run(name: str, args: str) -> list[dict[str, Any]]:
    """A command that Claude runs by asking the model."""
    tags = f"<command-message>{name}</command-message>\n<command-name>/{name}</command-name>"
    content = f"{tags}\n<command-args>{args}</command-args>"
    return [{**_user(""), "message": {"role": "user", "content": content}}, *_answered("")[1:]]


def _history(*turns: list[dict[str, Any]]) -> list[dict[str, Any]]:
    entries = [dict(entry) for turn in turns for entry in turn]
    for number, entry in enumerate(entries):
        entry["uuid"] = f"entry-{number}"
        entry["parentUuid"] = f"entry-{number - 1}" if number else None
    return entries


def _places(monkeypatch, entries: list[dict[str, Any]], sent: list[str]) -> list[int | None]:
    """Where each of the turns ``sent`` is found, as the control plane asks for them."""
    script = _claude_script(monkeypatch)
    found = []
    for number, text in enumerate(sent, start=1):
        alike = [at for at, other in enumerate(sent, start=1) if other.endswith(text)]
        asked = fork_prompt(text, alike.index(number) + 1, len(alike))
        assert asked is not None
        place = script["place_in_history"](entries, number, len(sent), script["Prompt"](*asked))
        found.append(place)
    return found


def test_a_command_claude_does_not_run_is_a_turn_of_the_history(monkeypatch):
    sent = ["build it", "/status", "test it", "/status", "commit"]
    entries = _history(
        _answered(sent[0]),
        _refused(sent[1]),
        _answered(sent[2]),
        _refused(sent[3]),
        _answered(sent[4]),
    )

    assert _places(monkeypatch, entries, sent) == [1, 2, 3, 4, 5]
    anchor = _claude_script(monkeypatch)["assistant_anchor"]
    assert [anchor(entries, place) for place in (1, 3, 5)] == ["entry-1", "entry-5", "entry-9"]
    with pytest.raises(ValueError, match="no settled assistant boundary"):
        anchor(entries, 2)


def test_a_turn_is_found_by_its_prompt_where_others_left_no_record(monkeypatch):
    """The numbers after such a turn are one too high, and no Fork may be refused or moved."""
    entries = _history(_answered("build it"), _answered("test it"), _answered("commit"))
    assert _places(monkeypatch, entries, ["build it", "/gone", "test it", "commit"]) == [
        1,
        None,
        2,
        3,
    ]


def test_a_history_that_holds_a_message_twice_is_unclear_only_there(monkeypatch):
    """As in a chat whose late message was sent before these had an id."""
    entries = _history(*map(_answered, ["build it", "test it", "test it", "commit"]))
    assert _places(monkeypatch, entries, ["build it", "test it", "commit"]) == [1, None, 4]


def test_equal_prompts_are_told_apart_by_their_order(monkeypatch):
    sent = ["go on", "/gone", "go on", "please go on", "go on"]
    entries = _history(*(_answered(text) for text in sent if text != "/gone"))
    assert _places(monkeypatch, entries, sent) == [1, None, 2, 3, 4]


def test_a_prompt_is_found_behind_what_the_platform_put_before_it(monkeypatch):
    sent = [
        "build it",
        "/gone",
        "/init with  tests",
        " /clear",
        "x" * 30_000 + " caf\u00e9\r\n\U0001f600",
    ]
    entries = _history(
        _answered(f"The user attached these files\n- a.txt\n\n{sent[0]}"),
        _run("init", "with  tests"),
        *map(_answered, sent[3:]),
    )
    assert _places(monkeypatch, entries, sent) == [1, None, 2, 3, 4]


@pytest.mark.parametrize(
    ("held", "place"),
    [
        (["one", "alias", "two"], 2),
        (["one", "two"], None),
        (["/cost now", "alias", "/cost now"], None),
    ],
    ids=["as many prompts", "another number", "the text is elsewhere"],
)
def test_the_number_tells_only_where_the_text_does_not_speak_against_it(monkeypatch, held, place):
    """Claude writes the name of a command, not the other name it was sent by."""
    sent = ["one", "/cost now", "two"]
    entries = _history(*map(_answered, held))
    assert _places(monkeypatch, entries, sent)[1] == place


@pytest.mark.parametrize(("turn", "code"), [(1, None), (2, claude_member._FORK_POINT_UNKNOWN)])
def test_the_host_hands_the_prompt_to_the_helper(monkeypatch, capsys, turn, code):
    """The arguments that the host gives are the ones the helper reads."""
    sent = ["build it", "/gone", "commit"]
    asked: list[str] = []

    def run(_spec, argv, **_kwargs):
        asked.extend(argv)
        return SimpleNamespace(
            returncode=0, stdout=b'{"source_session_id":"source","session_id":"child"}', stderr=b""
        )

    manager = SimpleNamespace(exec_capture=run, backend=SimpleNamespace(gid=1))
    launch = SimpleNamespace(slot_id=0, thread_id="athr_1")
    prompt = fork_prompt(sent[turn - 1], 1, 1)
    claude_member.fork_session(manager, None, "source", launch, turn, 3, prompt)  # type: ignore[arg-type]

    script = _claude_script(monkeypatch)
    names = script["main"].__globals__
    entries = _history(_answered("build it"), _answered("commit"))
    made: list[str] = []

    def fork(_session, *, directory, up_to_message_id):
        made.append(up_to_message_id)
        return SimpleNamespace(session_id="child")

    monkeypatch.setitem(names, "_session_entries", lambda *_args, **_kwargs: entries)
    monkeypatch.setitem(names, "fork_session", fork)
    monkeypatch.setattr(sys, "argv", asked)
    if code is None:
        script["main"]()
        assert made == ["entry-1"]
        assert json.loads(capsys.readouterr().out)["session_id"] == "child"
        return
    with pytest.raises(SystemExit) as ended:
        script["main"]()
    assert ended.value.code == code
    assert not made
