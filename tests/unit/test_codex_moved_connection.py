"""A Codex chat that goes on with another model connection."""

from __future__ import annotations

import json
import sqlite3
import subprocess
from contextlib import closing
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import pytest
from tests.unit.test_codex_full_context import _Codex, _run, _session, _texts
from tests.unit.test_live_sessions import _protocol_context
from tests.unit.test_shared_session_supervisor import (
    _launch,
    _LocalMemberShell,
    _private_state_root,
    _spec,
)

from cloud_agent_host.member_setup.member_homes import member_state_dir
from cloud_agent_host.resident_transport import ResidentLaunch, ResidentTransportFactory
from cloud_agent_host.runtimes.codex.adapter import CodexRuntime
from cloud_agent_host.runtimes.codex.moved_connection import REFUSED_TEXT
from cloud_agent_host.runtimes.live import driver_for

if TYPE_CHECKING:
    from pathlib import Path

_FIRST, _SECOND = "oconn_first@1", "oconn_second@1"
_THREAD = "thread-a"
_SECRET = "gAAAA-secret"


def _item(kind: str, **fields: Any) -> dict[str, Any]:
    return {"type": "response_item", "payload": {"type": kind, **fields}}


def _said(role: str, text: str) -> list[dict[str, Any]]:
    """One message as Codex keeps it: for the model, and for its own screen."""
    part = "input_text" if role == "user" else "output_text"
    event = "user_message" if role == "user" else "agent_message"
    return [
        _item("message", role=role, content=[{"type": part, "text": text}]),
        {"type": "event_msg", "payload": {"type": event, "message": text}},
    ]


_REASONING = _item("reasoning", summary=[], encrypted_content=_SECRET)
_CALL = _item("function_call", name="exec_command", arguments='{"cmd":"ls"}', call_id="call-1")
_OUTPUT = _item("function_call_output", call_id="call-1", output="a long listing")
_COUNT = {
    "type": "event_msg",
    "payload": {"type": "token_count", "info": {"total_token_usage": {"total_tokens": 7}}},
}
_KEPT_MESSAGE = _said("user", "build it")[0]["payload"]
_COMPACTED = {
    "type": "compacted",
    "payload": {
        "message": "",
        "replacement_history": [
            _KEPT_MESSAGE,
            {"type": "compaction", "encrypted_content": _SECRET},
        ],
    },
}
_WORK = [
    *_said("user", "build it"),
    _REASONING,
    _CALL,
    _OUTPUT,
    *_said("assistant", "built"),
    _COUNT,
]


class _Home:
    """A member's Codex home, prepared by the real scripts for one launch after another."""

    def __init__(self, tmp_path: Path) -> None:
        _private_state_root(tmp_path)
        self.manager = _LocalMemberShell(tmp_path)
        self.factory = ResidentTransportFactory(self.manager)  # type: ignore[arg-type]
        self.path = self.manager.local(member_state_dir(self.launch(_FIRST)))
        self.prepare(_FIRST, None)
        self.history = self.path / "sessions/2026/12/28" / f"rollout-{_THREAD}.jsonl"
        self.history.parent.mkdir(parents=True)

    def launch(self, source: str, thread_id: str | None = _THREAD) -> ResidentLaunch:
        launch = _launch("athr_source", native_session_id=thread_id, slot=0)
        return replace(launch, runtime_id="codex", inference_source=source)

    def prepare(self, source: str, thread_id: str | None = _THREAD) -> None:
        launch = self.launch(source, thread_id)
        self.factory._prepare_member_state(_spec(), launch, member_state_dir(launch))

    def write(self, *records: dict[str, Any]) -> bytes:
        lines = [json.dumps(record, separators=(",", ":")) + "\n" for record in records]
        self.history.write_text("".join(lines))
        self.history.chmod(0o600)
        return self.history.read_bytes()

    def records(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in self.history.read_text().splitlines()]


@pytest.fixture
def home(tmp_path: Path) -> _Home:
    return _Home(tmp_path)


def test_a_chat_that_moves_leaves_its_encrypted_reasoning_behind(home: _Home):
    home.write(*_WORK)
    subagent = home.history.with_name("rollout-thread-child.jsonl")
    subagent.write_bytes(home.history.read_bytes())

    home.prepare(_SECOND)

    assert home.records() == [record for record in _WORK if record is not _REASONING]
    assert subagent.read_bytes() == home.history.read_bytes()
    assert home.history.stat().st_mode & 0o777 == 0o600
    assert sorted(path.name for path in home.history.parent.iterdir()) == [
        f"rollout-{_THREAD}.jsonl",
        "rollout-thread-child.jsonl",
    ]


def test_a_chat_that_stays_sends_what_it_always_sent(home: _Home):
    before = home.write(*_WORK, _COMPACTED)
    home.prepare(_FIRST)
    assert home.history.read_bytes() == before

    # What it thinks on the second connection is that connection's to read.
    home.prepare(_SECOND)
    before = home.write(*home.records(), *_WORK)
    home.prepare(_SECOND)
    assert home.history.read_bytes() == before
    home.prepare(_FIRST)
    assert _SECRET not in home.history.read_text()


def test_a_new_key_counts_as_another_connection(home: _Home):
    """It can belong to another organization, and nothing else says so."""
    home.write(*_WORK)
    home.prepare("oconn_first@2")
    assert _SECRET not in home.history.read_text()


def test_a_home_from_before_connections_were_named_is_taken_to_have_stayed(home: _Home):
    before = home.write(*_WORK)
    next(home.path.glob(".cloud-agent-model-connection")).unlink()
    home.prepare(_FIRST)
    assert home.history.read_bytes() == before
    home.prepare(_SECOND)
    assert _SECRET not in home.history.read_text()


def test_an_encrypted_summary_gives_way_to_the_messages_it_stood_for(home: _Home):
    home.write(*_WORK, _COMPACTED, *_said("user", "and test it"))

    home.prepare(_SECOND)

    text = home.history.read_text()
    assert _SECRET not in text
    compacted = next(record for record in home.records() if record["type"] == "compacted")
    kept, summary = compacted["payload"]["replacement_history"]
    assert kept == _KEPT_MESSAGE
    assert (summary["type"], summary["role"]) == ("message", "user")
    said = summary["content"][0]["text"]
    # Codex knows its own summaries by this beginning, and folds them into the next one.
    assert said.startswith("Another language model started to solve this problem and produced")
    assert said.endswith('User: build it\n\nTool: exec_command {"cmd":"ls"}\n\nAssistant: built')
    assert "a long listing" not in said


def test_a_long_chat_keeps_its_latest_messages_in_place_of_the_summary(home: _Home):
    turns = [record for turn in range(40) for record in _said("user", f"turn {turn} " + "x" * 9000)]
    home.write(*turns, _COMPACTED)
    home.prepare(_SECOND)
    said = home.records()[-1]["payload"]["replacement_history"][-1]["content"][0]["text"]
    assert len(said) < 62_000
    assert "[Older messages were left out.]" in said
    assert "turn 39 " in said and "turn 3 " not in said


def test_every_other_encrypted_part_is_left_out_too(home: _Home):
    secret = {"type": "encrypted_content", "encrypted_content": _SECRET}
    mail = {"author": "/root", "recipient": "/root/child", "content": "", "trigger_turn": True}
    home.write(
        _item("message", role="assistant", content=[], encrypted_content=_SECRET),
        _item("function_call", name="f", arguments="{}", encrypted_function_args=_SECRET),
        _item("function_call_output", call_id="c", output=[secret]),
        _item("agent_message", content=[{"type": "input_text", "text": "task"}, secret]),
        {"type": "inter_agent_communication", "payload": {**mail, "encrypted_content": _SECRET}},
        _item("compaction", encrypted_content=_SECRET),
    )
    home.prepare(_SECOND)
    message, call, output, agent, sent, summary = (record["payload"] for record in home.records())
    assert message == {"type": "message", "role": "assistant", "content": []}
    assert call == {"type": "function_call", "name": "f", "arguments": "{}"}
    left_out = output["output"][0]
    assert left_out["type"] == "input_text" and "left out" in left_out["text"]
    assert agent["content"] == [{"type": "input_text", "text": "task"}, left_out]
    assert (summary["type"], summary["role"]) == ("message", "user")
    assert sent == {**mail, "content": left_out["text"]}


def test_a_line_that_cannot_be_read_stays_as_it_is(home: _Home):
    home.write(_REASONING)
    broken = b'{"type":"response_item","payload":{"encrypted_content":"cut\n' + b"[" * 5000 + b"\n"
    home.history.write_bytes(home.history.read_bytes() + broken)
    home.prepare(_SECOND)
    assert home.history.read_bytes() == broken


def test_a_cleaning_that_fails_leaves_the_chat_and_is_tried_again(home: _Home):
    before = home.write(*_WORK)
    # The cleaned copy cannot be written here.
    obstacle = home.history.with_name(home.history.name + ".cleaning")
    obstacle.mkdir()
    home.prepare(_SECOND)
    assert home.history.read_bytes() == before

    obstacle.rmdir()
    home.prepare(_SECOND)
    assert _SECRET not in home.history.read_text()


def test_a_fork_to_another_connection_is_cleaned_and_its_source_is_not(home: _Home):
    before = home.write(*_WORK)
    with closing(sqlite3.connect(home.path / "state_5.sqlite")) as index:
        index.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, rollout_path TEXT NOT NULL)")
        index.execute("INSERT INTO threads VALUES (?, ?)", (_THREAD, str(home.history)))
        index.commit()
    target = replace(home.launch(_SECOND), thread_id="athr_child", slot_id=2)
    home.factory._clone_private_member_state(_spec(), home.launch(_FIRST), target)
    home.factory._prepare_member_state(_spec(), target, member_state_dir(target))

    child = home.manager.local(member_state_dir(target))
    assert _SECRET not in (child / home.history.relative_to(home.path)).read_text()
    assert home.history.read_bytes() == before


# ── the session ───────────────────────────────────────────────────────────

_REFUSED = {
    "message": json.dumps(
        {
            "error": {
                "message": "The encrypted content could not be verified.",
                "type": "invalid_request_error",
                "code": "invalid_encrypted_content",
            }
        }
    ),
    "codexErrorInfo": "other",
}


class _RefusingCodex(_Codex):
    """An app-server whose provider cannot read the history."""

    def __init__(self) -> None:
        super().__init__(error=_REFUSED)
        self.runs_commands = True

    def _command_exec(self, request, params) -> None:
        if params["command"][0] != "/bin/sh":
            super()._command_exec(request, params)
        elif self.runs_commands:
            ran = subprocess.run(params["command"], capture_output=True)
            self._answer(request, {"exitCode": ran.returncode, "stdout": ""})
        else:
            self._answer(request, {"exitCode": 1, "stdout": ""})


def test_a_refused_history_is_cleaned_for_the_next_message(home: _Home):
    """Another ChatGPT account signs in under the same connection, so no launch sees the move."""
    home.write(*_WORK)
    codex = _RefusingCodex()
    context, _spawned = _protocol_context(codex, home.path)
    context = replace(context, session_state_dir=str(home.path))
    session = driver_for(CodexRuntime()).launch_live(context)

    turn, events = _run(session)

    result = turn.wait()
    assert (result.status, result.native_turn_settled) == ("failed", True)
    assert _texts(events) == [REFUSED_TEXT]
    assert codex.methods() == ["turn/start", "command/exec"]
    # Codex holds the history in memory: only a new process reads the cleaned one.
    assert session.retire_after_turn
    home.prepare(_FIRST)
    assert _SECRET not in home.history.read_text()


def test_a_refusal_that_could_not_be_noted_promises_nothing(tmp_path: Path):
    codex = _RefusingCodex()
    codex.runs_commands = False
    turn, events = _run(_session(codex, tmp_path))
    assert turn.wait().status == "failed"
    assert len(_texts(events)) == 1 and _texts(events) != [REFUSED_TEXT]


def test_the_owner_is_told_once_that_the_summary_was_replaced(home: _Home):
    home.write(*_WORK, _COMPACTED)
    home.prepare(_SECOND)

    def phases() -> list[list[str]]:
        codex = _Codex()
        codex.error, codex.history = None, home.history
        context, _spawned = _protocol_context(codex, home.path)
        session = driver_for(CodexRuntime()).launch_resident_live(context, session_id=_THREAD)
        return [
            [
                event.payload["phase"]
                for event in _run(session)[1]
                if event.event_type == "lifecycle"
            ]
            for _turn in range(2)
        ]

    assert phases() == [["summary_replaced", "result"], ["result"]]
    assert phases() == [["result"], ["result"]]


def test_a_move_without_a_summary_says_nothing(home: _Home):
    home.write(*_WORK)
    home.prepare(_SECOND)
    assert [path.name for path in home.history.parent.iterdir()] == [home.history.name]
