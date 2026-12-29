"""Where a Fork finds its turn in Claude's history, which may hold more or fewer prompts."""

from __future__ import annotations

import itertools
import json
import sys
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from tests.unit.test_native_fork_helpers import _claude_script

from cloud_agent_host.manager_api import shared_sessions
from cloud_agent_host.manager_api.models import (
    SharedForkPrompt,
    SharedForkRequest,
    SharedResidentLaunchConfig,
)
from cloud_agent_host.resident_transport import ResidentTransportFactory
from cloud_agent_host.runtimes.claude import member as claude_member
from cloud_agent_host.runtimes.claude.late_messages import SENT_INTO_TURN
from cloud_agent_host.supervisor.workspace_copy import CopyRequest
from cloud_agent_shared.fork_prompt import WHITESPACE, fork_prompt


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


@pytest.fixture
def script(monkeypatch) -> dict[str, Any]:
    return _claude_script(monkeypatch)


def _place(
    script: dict[str, Any],
    entries: list[dict[str, Any]],
    sent: list[str],
    turn: int,
    cut_short: Any = (),
) -> int | None:
    """Where turn ``turn`` of those ``sent`` is found, as the control plane asks for it."""
    text = sent[turn - 1]
    alike = [at for at, other in enumerate(sent, start=1) if other.endswith(text)]
    interrupted = [at for at in alike if at in cut_short]
    before = sum(at <= turn for at in interrupted)
    asked = fork_prompt(text, alike.index(turn) + 1, len(alike), before, len(interrupted) - before)
    assert asked is not None
    return script["place_of_prompt"](entries, script["Prompt"](*asked))


def _places(
    script: dict[str, Any], entries: list[dict[str, Any]], sent: list[str]
) -> list[int | None]:
    return [_place(script, entries, sent, turn) for turn in range(1, len(sent) + 1)]


def test_a_command_claude_does_not_run_is_a_turn_of_the_history(script):
    sent = ["build it", "/status", "test it", "/status", "commit"]
    entries = _history(
        _answered(sent[0]),
        _refused(sent[1]),
        _answered(sent[2]),
        _refused(sent[3]),
        _answered(sent[4]),
    )

    assert _places(script, entries, sent) == [1, 2, 3, 4, 5]
    anchor = script["assistant_anchor"]
    assert [anchor(entries, place) for place in (1, 3, 5)] == ["entry-1", "entry-5", "entry-9"]
    with pytest.raises(ValueError, match="no settled assistant boundary"):
        anchor(entries, 2)


def test_a_turn_is_found_by_its_prompt_where_others_left_no_record(script):
    """The numbers after such a turn are one too high, and no Fork may be refused or moved."""
    entries = _history(_answered("build it"), _answered("test it"), _answered("commit"))
    assert _places(script, entries, ["build it", "/gone", "test it", "commit"]) == [
        1,
        None,
        2,
        3,
    ]


def test_a_history_that_holds_a_message_twice_is_unclear_only_there(script):
    """As in a chat whose late message was sent before these had an id."""
    entries = _history(*map(_answered, ["build it", "test it", "test it", "commit"]))
    assert _places(script, entries, ["build it", "test it", "commit"]) == [1, None, 4]


@pytest.mark.parametrize("space", ["\n", "  ", "\t", "\u00a0\n ", "\u2028"])
def test_the_space_after_a_commands_name_does_not_matter(script, space):
    """Claude writes the name and the arguments, not what was between them."""
    sent = [f"/init{space}focus  on\ntests", "build it", "/init focus on tests"]
    entries = _history(
        _run("init", "focus  on\ntests"), _answered("build it"), _run("init", "focus on tests")
    )
    assert _places(script, entries, sent) == [1, 2, 3]
    # A command that Claude does not know is kept as it was sent, and so is one behind notes.
    for before in ("", "Notes.\n\n"):
        entries = _history(*(_answered(before + text) for text in sent))
        assert _places(script, entries, sent) == [1, 2, 3]
    for other in ("/initfocus on tests", "/init focus\non tests"):
        assert _places(script, _history(_answered(other)), sent[2:]) == [None]


def test_a_command_is_found_under_its_other_name(script):
    entries = _history(_run("doctor", ""), _answered("build it"))
    assert _places(script, entries, ["/checkup", "build it"]) == [1, 2]
    # Both names have the same record, so neither is certain.
    entries = _history(_run("doctor", ""), _run("doctor", ""))
    assert _places(script, entries, ["/checkup", "/doctor"]) == [None, None]


def test_the_database_trims_what_python_does():
    assert set(WHITESPACE) == {
        chr(code) for code in range(sys.maxunicode + 1) if chr(code).isspace()
    }


@pytest.mark.parametrize("numbers", [(2, 1, 0, 0), (0, 1, 0, 0), (3, 2, 0, 0), (1, 3, 1, 0)])
def test_numbers_that_do_not_fit_are_a_refusal(script, numbers):
    entries = _history(_answered("go on"), _answered("build it"))
    prompt = script["Prompt"](5, fork_prompt("go on", 1, 1).sha256, *numbers)
    assert script["place_of_prompt"](entries, prompt) is None


class _Counted(str):
    """A text that counts the characters copied out of it."""

    def __getitem__(self, key: Any) -> str:
        part = super().__getitem__(key)
        self.copied = getattr(self, "copied", 0) + len(part)
        return part


@pytest.mark.parametrize(
    "text",
    ["/a" + " a" * 5000, "/log" + "  line\n12:00" * 2000, "/" + " /b  /" * 2000],
    ids=["single spaces", "a pasted log", "slashes"],
)
@pytest.mark.parametrize("asked", ["the same", "a shorter one", "another"])
def test_a_long_prompt_is_copied_a_few_times_only(script, text, asked):
    """Not once for each space in it: the host gives the helper a minute for the whole chat."""
    sought = {"the same": text, "a shorter one": f"/a {text[-3000:]}", "another": "/b" * 4000}
    prompt = script["Prompt"](*fork_prompt(sought[asked], 1, 1))
    assert prompt.is_in(_user(text)) == (asked == "the same")
    counted = _Counted(text)
    list(prompt._ends(counted))
    assert counted.copied <= 5 * len(text)


def test_unicode_line_separators_do_not_break_a_record(script, monkeypatch, tmp_path):
    texts = ["build it", "one\u2028two\u2029three\x85four", "commit"]
    entries = _history(*map(_answered, texts))
    lines = [json.dumps(entry, ensure_ascii=False) for entry in entries]
    path = tmp_path / "source.jsonl"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    monkeypatch.setitem(
        script["main"].__globals__, "_resolve_session_file_path", lambda *_args: path
    )

    assert script["_session_entries"]("source", "/workspace") == entries
    assert _places(script, entries, texts) == [1, 2, 3]
    # ``fork_session`` looks its reader up in its own module.
    parse = sys.modules["claude_agent_sdk._internal.session_mutations"]._parse_fork_transcript  # type: ignore[attr-defined]
    assert parse(path.read_bytes(), "source") == (entries, [])


def test_equal_prompts_are_told_apart_by_their_order(script):
    sent = ["go on", "/gone", "go on", "please go on", "go on"]
    entries = _history(*(_answered(text) for text in sent if text != "/gone"))
    assert _places(script, entries, sent) == [1, None, 2, 3, 4]


def test_a_prompt_is_found_behind_what_the_platform_put_before_it(script):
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
    assert _places(script, entries, sent) == [1, None, 2, 3, 4]


#: What Claude writes of a message it read too late: the copy, and the Stop of its answer.
_INTERRUPT = "[Request interrupted by user]"


@pytest.mark.parametrize("marked", [True, False])
@pytest.mark.parametrize("answered", [True, False])
def test_every_turn_is_found_or_refused_in_a_history_with_all_faults(script, marked, answered):
    """Chats of equal and other prompts, with interrupted runs whose prompts may be missing.

    Commands without a user record and copies of late messages are in between. A Fork at a turn
    that was answered ends at that turn's own answer, or is refused.
    """
    kinds = ("asked", "again", "status", "cut short", "cut short unsaved", "late")
    found = refused = 0
    for chat in itertools.product(kinds, repeat=5):
        sent: list[str] = []
        turns: list[list[dict[str, Any]]] = []
        own: dict[int, dict[str, Any]] = {}
        cut_short = set()
        for at, kind in enumerate(chat, start=1):
            text = {"status": "/status", "asked": f"task {at}"}.get(kind, "go on")
            sent.append(text)
            if kind == "status":
                turns.append(_refused(text))
                continue
            if kind.startswith("cut short"):
                cut_short.add(at)
                turns.append([] if kind.endswith("unsaved") else [_user(text)])
                continue
            if kind == "late":
                copy = [{**_user(text), "forkedFrom": {"messageUuid": f"{SENT_INTO_TURN}1"}}]
                if not marked:
                    del copy[0]["forkedFrom"]
                turns.append([*copy, *_answered("")[1:] * answered, _user(_INTERRUPT)])
            answer = _answered(text)
            own[at] = answer[1]
            answer[1]["turn"] = at
            turns.append(answer)
        entries = _history(*turns)
        for at in own:
            place = _place(script, entries, sent, at, cut_short)
            if place is None:
                refused += 1
                continue
            end = script["assistant_anchor"](entries, place)
            [reached] = [entry for entry in entries if entry["uuid"] == end]
            assert reached.get("turn") == at, (chat, at)
            found += 1
    # A copy without a mark leaves more in doubt. All of these have the same text.
    assert found > (3 * refused if marked else refused / 2)


def test_the_last_equal_prompt_does_not_stand_in_for_a_missing_one(script):
    """No run was interrupted, so nothing explains why the history holds one of the two."""
    sent = ["go on", "build it", "go on", "push"]
    entries = _history(*map(_answered, ["go on", "build it", "push"]))
    assert [_place(script, entries, sent, turn) for turn in (1, 3, 4)] == [None, None, 3]

    newest = _history(*map(_answered, ["build it", "go on"]))
    assert _place(script, newest, sent[:3], 3) == 2


def test_a_missing_prompt_is_not_hidden_by_a_late_copy_or_a_command(script):
    """The count is right in each of these histories, or off by one for another reason."""
    sent = ["build it", "test it", "commit", "push"]
    missing = _history(*map(_answered, ["build it", "commit", "commit", "push"]))
    assert [_place(script, missing, sent, turn, {2}) for turn in (1, 3, 4)] == [1, None, 4]

    sent = ["build it", "/status", "test it", "commit", "push"]
    unrecorded = _history(*map(_answered, ["build it", "commit", "push"]))
    assert [_place(script, unrecorded, sent, turn, {3}) for turn in (1, 4, 5)] == [1, 2, 3]


async def test_the_prompt_reaches_the_helper_from_the_request(monkeypatch):
    prompt = fork_prompt("build it", 2, 3, 1, 0)
    assert prompt is not None
    asked: dict[str, Any] = {}
    supervisor = SimpleNamespace(
        register_manifest=lambda *_args, **_kwargs: None,
        fork_native=lambda _source, **kwargs: asked.update(kwargs) or CopyRequest("asbx", 1),
    )

    async def supervisor_call(call, *_translated, **_kwargs):
        return call(supervisor)

    context: Any = SimpleNamespace(
        supervisor_call=supervisor_call, preparation_pool=None, terminals=None
    )
    launch = {"thread_id": "athr_1", "slot_id": 0, "runtime_id": "claude-code"}
    body = SharedForkRequest.model_construct(**dict.fromkeys(SharedForkRequest.model_fields))
    body.members, body.source_native_turn_no = [], 2
    body.source_launch = body.target_launch = SharedResidentLaunchConfig.model_construct(**launch)
    body.prompt = SharedForkPrompt(**prompt._asdict())
    monkeypatch.setattr(shared_sessions, "shared_spec", lambda _body: None)
    monkeypatch.setattr(shared_sessions, "resident_launch", lambda *_args: None)
    await shared_sessions.SharedSessionRoutes(context).fork_shared_chat_session("athr_1", body)
    assert asked["prompt"] == prompt

    told: list[Any] = []
    monkeypatch.setattr(
        claude_member, "fork_session", lambda *args: told.append(args[-3:]) or "child"
    )
    source: Any = SimpleNamespace(
        launch=SimpleNamespace(runtime_id="claude-code"), close=lambda: None
    )
    ResidentTransportFactory(Mock())._make_fork_child(
        Mock(), source, "op", "source", 2, None, asked["prompt"], None
    )
    assert told == [(2, None, prompt)]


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
    claude_member.fork_session(manager, None, "source", launch, turn, None, prompt)  # type: ignore[arg-type]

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
