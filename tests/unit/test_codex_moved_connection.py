"""A Codex chat that goes on with another model connection."""

from __future__ import annotations

import base64
import json
import os
import sqlite3
import subprocess
from contextlib import closing
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.archive_policy import hooked_supervisor
from tests.support.supervisor_stand_ins import StandInManager
from tests.unit.test_codex_full_context import _FULL, _Codex, _run, _session, _texts
from tests.unit.test_live_sessions import _protocol_context
from tests.unit.test_shared_session_supervisor import (
    _launch,
    _LocalMemberShell,
    _members,
    _private_state_root,
    _spec,
)

from cloud_agent_host.container.chat_sandbox_models import MEMBER_UID_BASE
from cloud_agent_host.container.member_preparation import (
    REQUEST_ENV,
    RUNNER,
    MemberPreparation,
    MemberStep,
)
from cloud_agent_host.launch import inference
from cloud_agent_host.member_setup.member_homes import member_state_dir
from cloud_agent_host.resident.resident_transport import ResidentTransportFactory
from cloud_agent_host.runtimes.codex import moved_connection
from cloud_agent_host.runtimes.codex.adapter import CodexRuntime
from cloud_agent_host.runtimes.codex.member import CodexMember
from cloud_agent_host.runtimes.codex.moved_connection import (
    CLEAN_HISTORY_SCRIPT,
    REFUSED_TEXT,
    refused_argv,
)
from cloud_agent_host.runtimes.live import driver_for

if TYPE_CHECKING:
    from pathlib import Path

    from cloud_agent_host.launch.facets import ResidentLaunch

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
        self.prepare_launch(self.launch(source, thread_id))

    def prepare_launch(self, launch: ResidentLaunch) -> None:
        self.factory._prepare_member_state(_spec(), launch, member_state_dir(launch))
        steps = MemberPreparation(
            self.manager, _spec(), user_uid=MEMBER_UID_BASE + launch.slot_id, user_gid=os.getgid()
        )  # type: ignore[arg-type]
        CodexMember().prepare_history(self.manager, launch, member_state_dir(launch), steps)  # type: ignore[arg-type]
        steps.run()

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


def _stuck_file(home: _Home) -> Path:
    """Another history file, larger than the thread's, whose cleaned copy cannot be written."""
    stuck = home.history.with_name("rollout-0.jsonl")
    stuck.write_bytes(home.history.read_bytes() * 2)
    stuck.with_name(stuck.name + ".cleaning").mkdir()
    return stuck


def test_a_new_try_at_one_file_leaves_what_the_connection_wrote_since(home: _Home):
    home.write(*_WORK, _COMPACTED)
    stuck = _stuck_file(home)
    home.prepare(_SECOND)
    assert _SECRET not in home.history.read_text()
    replaced = home.history.with_name(home.history.name + ".summary-replaced")
    replaced.unlink()

    # The second connection shortens the chat, and then its process ends.
    before = home.write(*home.records(), *_WORK, _COMPACTED)
    home.prepare(_SECOND)
    assert home.history.read_bytes() == before and not replaced.exists()

    # It did try the other file again.
    stuck.with_name(stuck.name + ".cleaning").rmdir()
    home.prepare(_SECOND)
    assert _SECRET not in stuck.read_text()
    assert home.history.read_bytes() == before and not replaced.exists()
    assert not list(home.path.glob(".cloud-agent-uncleaned*"))


def test_a_late_cleaning_keeps_the_newer_part_of_the_same_file(home: _Home):
    home.write(*_WORK, _COMPACTED)
    obstacle = home.history.with_name(home.history.name + ".cleaning")
    obstacle.mkdir()
    home.prepare(_SECOND)
    home.write(*home.records(), *_WORK, _COMPACTED)
    obstacle.rmdir()

    home.prepare(_SECOND)

    records = home.records()
    assert records[-1] == _COMPACTED and records[-len(_WORK) - 1 : -1] == _WORK
    assert _SECRET not in json.dumps(records[: -len(_WORK) - 1])
    assert not home.history.with_name(home.history.name + ".summary-replaced").exists()


@pytest.mark.parametrize("refused", [True, False])
def test_a_refusal_or_another_move_cleans_every_file_again(home: _Home, refused):
    home.write(*_WORK)
    _stuck_file(home)
    home.prepare(_SECOND)
    home.write(*home.records(), *_WORK)
    if refused:
        subprocess.run(refused_argv(str(home.path)), check=True)
    home.prepare(_SECOND if refused else _FIRST)
    assert _SECRET not in home.history.read_text()


def test_a_cleaning_that_takes_too_long_goes_on_with_what_is_left(home: _Home, monkeypatch):
    # Enough for the file that is cleaned first, also on a machine that is busy.
    monkeypatch.setattr(moved_connection, "_CLEANING_TIMEOUT_S", 3)
    home.write(*_WORK)
    obstacle = _stuck_file(home).with_name("rollout-0.jsonl.cleaning")
    obstacle.rmdir()
    os.mkfifo(obstacle)  # Opening it waits for a reader.
    home.prepare(_SECOND)
    assert _SECRET not in home.history.read_text()
    before = home.write(*home.records(), *_WORK)
    home.prepare(_SECOND)
    assert home.history.read_bytes() == before


def test_a_home_that_cannot_name_the_files_left_is_cleaned_whole_again(home: _Home):
    home.write(*_WORK)
    blocked = home.path / ".cloud-agent-uncleaned-history.new"
    blocked.mkdir()
    home.prepare(_SECOND)
    assert (home.path / ".cloud-agent-model-connection").read_text() == _FIRST
    blocked.rmdir()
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
    home.prepare_launch(target)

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


# ── the whole path, from the supervisor to the CLI ────────────────────────

_CHILD = "thread-child"
_TURNS = 3


class _KeptCodex(_Codex):
    """An app-server that keeps its threads in the history files of a member's home."""

    def __init__(self, home: Path) -> None:
        super().__init__()
        self.error, self.home = None, home
        #: What the agent left running, which ends with the CLI.
        self.command: subprocess.Popen[bytes] | None = None

    def close_stdin(self) -> None:
        super().close_stdin()
        self.kill()

    def kill(self) -> None:
        super().kill()
        if self.command is not None:
            self.command.kill()
            self.command.wait()

    def _file(self, thread_id: str) -> Path:
        return self.home / "sessions/2026/12/28" / f"rollout-{thread_id}.jsonl"

    def _thread_resume(self, request, params) -> None:
        thread_id = params["threadId"]
        path = str(self._file(thread_id))
        self._answer(request, {"thread": {"id": thread_id, "path": path}})

    def _thread_read(self, request, params) -> None:
        message = {"items": [{"type": "userMessage"}], "status": "completed"}
        turns = [{"id": f"turn-{number}", **message} for number in range(_TURNS)]
        self._answer(request, {"thread": {"id": params["threadId"], "turns": turns}})

    def _thread_fork(self, request, params) -> None:
        self._file(_CHILD).write_bytes(self._file(params["threadId"]).read_bytes())
        self._answer(request, {"thread": {"id": _CHILD}})


class _Sandbox(_LocalMemberShell):
    """What a launch runs in a sandbox, on this host: the member's own steps and the CLI."""

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.backend.base_env = dict
        self.commands = self
        self.files.normalize_member_files = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
        #: The steps in order, and each CLI as it starts.
        self.did: list[str] = []
        self.reap = "true"

    def run_as(self, uid, gid, argv):
        home = str(self.local("/home/agent"))
        return super().run_as(
            uid,
            gid,
            [
                item.replace("/home/agent", home, 1) if item.startswith("/home/agent") else item
                for item in argv
            ],
        )

    def run(self, argv, kwargs) -> subprocess.CompletedProcess[bytes]:
        argv = self.run_as(kwargs.get("user_uid"), kwargs.get("user_gid"), argv)
        given = kwargs.get("input_bytes") or b""
        return subprocess.run(argv, input=given, capture_output=True, timeout=30, check=False)

    def exec_capture(self, _spec, argv, **kwargs):
        if argv != ["python3", "-I", "-c", RUNNER]:
            if argv[0] not in ("/bin/sh", "python3"):
                return subprocess.CompletedProcess(argv, 0, b"", b"")
            return self.run(argv, kwargs)
        reports = []
        for step in json.loads(kwargs["env"][REQUEST_ENV]):
            script = step["argv"][2]
            if "member home is not this member" in script:
                done = subprocess.CompletedProcess(argv, 0, b"", b"")
            else:
                self.did.append("clean" if CLEAN_HISTORY_SCRIPT in step["argv"] else script[:9])
                done = self.run(step["argv"], kwargs)
            stderr = base64.b64encode(done.stderr).decode()
            reports.append(json.dumps({"status": done.returncode, "stderr": stderr}))
            if done.returncode and not step["soft"]:
                break
        return subprocess.CompletedProcess(argv, 0, "\n".join(reports).encode(), b"")

    def reap_member_processes(self, _spec, *, batch, user_uid, user_gid, **_kwargs) -> None:
        step = MemberStep(("/bin/sh", "-c", f"{self.reap} # reap"), 10, lambda _stderr: OSError())
        batch.add(step, user_uid=user_uid, user_gid=user_gid)

    def spawn(self, _spec, _argv, *, env, **_kwargs):
        self.did.append("cli")
        self.cli = _KeptCodex(self.local(env["CODEX_HOME"]))
        return self.cli

    def __getattr__(self, name: str):
        if name.startswith(("ensure_", "await_", "normalize_", "write_", "reap_")):
            return lambda *_args, **_kwargs: None
        raise AttributeError(name)


class _Chats:
    """A chat on the second connection, on a host that can fork it."""

    def __init__(self, tmp_path: Path, sandbox: type[_Sandbox] = _Sandbox) -> None:
        _private_state_root(tmp_path)
        self.sandbox = sandbox(tmp_path)
        factory = ResidentTransportFactory(self.sandbox)  # type: ignore[arg-type]
        self.supervisor = hooked_supervisor(
            StandInManager(), transport_factory=factory, native_forker=factory.fork_native
        )
        source = replace(_members()[0], native_session_id=_THREAD)
        self.supervisor.register_manifest(self.spec, [source])

    spec = replace(_spec(), runtime_id="codex", runtime_version=None)

    def launch(self, source: str, thread_id: str, native: str | None, slot: int) -> ResidentLaunch:
        launch = _launch(thread_id, native_session_id=native, slot=slot)
        return replace(
            launch,
            runtime_id="codex",
            runtime_version=None,
            inference_protocol="responses",
            inference_client_protocol="",
            inference_local_token="",
            inference_source=source,
        )

    def home(self, launch: ResidentLaunch) -> Path:
        return self.sandbox.local(member_state_dir(launch))

    def open(self, launch: ResidentLaunch) -> str:
        """Open the chat's process for a turn, as the turn's start does."""
        group, member = self.supervisor.state.member(launch.thread_id)
        return self.supervisor._sessions.ensure_transport(group, member, launch)

    def fork(self, source: ResidentLaunch, child: ResidentLaunch, turn_no: int) -> str:
        made = self.supervisor.fork_native(
            source.thread_id,
            operation_id="fork",
            source_native_session_id=str(source.native_session_id),
            source_native_turn_no=turn_no,
            target_thread_id=child.thread_id,
            target_slot_id=child.slot_id,
            source_launch=source,
            target_launch=child,
        )
        return made.target_native_session_id


@pytest.fixture
def chats(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Chats:
    monkeypatch.setattr(inference, "install_compat_helper", lambda *_args: None)
    made = _Chats(tmp_path)
    home = made.home(made.launch(_SECOND, "athr_source", _THREAD, 0))
    history = home / "sessions/2026/12/28" / f"rollout-{_THREAD}.jsonl"
    history.parent.mkdir(parents=True)
    home.parent.chmod(0o3770)
    home.chmod(0o700)
    lines = [json.dumps(record) + "\n" for record in (*_WORK, _COMPACTED, *_WORK)]
    history.write_text("".join(lines))
    with closing(sqlite3.connect(home / "state_5.sqlite")) as index:
        index.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, rollout_path TEXT NOT NULL)")
        index.execute("INSERT INTO threads VALUES (?, ?)", (_THREAD, str(history)))
        index.commit()
    assert made.open(made.launch(_SECOND, "athr_source", _THREAD, 0)) == "resume"
    return made


@pytest.mark.parametrize("live", [True, False])
def test_a_fork_at_a_turn_of_an_earlier_connection_leaves_its_source_alone(chats, live):
    """The control plane gives both sides of a fork the connection of the turn forked from."""
    now = chats.launch(_SECOND, "athr_source", _THREAD, 0)
    then = chats.launch(_FIRST, "athr_source", _THREAD, 0)
    child = chats.launch(_FIRST, "athr_child", None, 2)
    [history] = (chats.home(now) / "sessions").rglob(f"*{_THREAD}.jsonl")
    before = history.read_bytes()
    if not live:
        chats.supervisor.state.member("athr_source")[1].transport.close()

    assert chats.fork(then, child, 2) == _CHILD

    assert history.read_bytes() == before
    copied = list((chats.home(child) / "sessions").rglob("*.jsonl"))
    assert len(copied) == 2
    assert not any(_SECRET in path.read_text() for path in copied)
    # The chat goes on where it was.
    chats.sandbox.did.clear()
    assert chats.open(now) == "resume"
    assert history.read_bytes() == before
    assert chats.open(now) == "reuse"


def test_a_process_that_only_forked_serves_no_turn_on_a_history_it_cannot_read(chats):
    """The owner may go on with the connection of the turn forked from."""
    then = chats.launch(_FIRST, "athr_source", _THREAD, 0)
    chats.fork(then, chats.launch(_FIRST, "athr_child", None, 2), 2)

    assert chats.open(then) == "resume"

    [history] = (chats.home(then) / "sessions").rglob(f"*{_THREAD}.jsonl")
    assert _SECRET not in history.read_text()
    assert chats.open(then) == "reuse"


def test_a_fork_on_the_same_connection_leaves_a_process_that_serves_the_next_turn(chats):
    now = chats.launch(_SECOND, "athr_source", _THREAD, 0)
    chats.fork(now, chats.launch(_SECOND, "athr_child", None, 2), 2)
    assert chats.open(now) == "reuse"


def test_the_history_is_cleaned_after_an_earlier_process_has_ended(chats):
    chats.sandbox.did.clear()
    chats.open(chats.launch(_FIRST, "athr_source", _THREAD, 0))
    assert chats.sandbox.did[-3:] == ["true # re", "clean", "cli"]


def test_a_file_that_cannot_be_cleaned_does_not_keep_the_others(chats, capsys):
    then = chats.launch(_FIRST, "athr_source", _THREAD, 0)
    [history] = (chats.home(then) / "sessions").rglob(f"*{_THREAD}.jsonl")
    stuck = history.with_name("rollout-0.jsonl")
    stuck.write_bytes(history.read_bytes())
    obstacle = stuck.with_name(stuck.name + ".cleaning")
    obstacle.mkdir()

    chats.open(then)

    assert _SECRET not in history.read_text() and _SECRET in stuck.read_text()
    said = capsys.readouterr().err
    assert "codex history not cleaned" in said and "rollout-0.jsonl: IsADirectoryError" in said
    # The home names the file, so the next process tries it again.
    obstacle.rmdir()
    chats.supervisor.state.member("athr_source")[1].transport.close()
    assert chats.open(then) == "resume"
    assert _SECRET not in stuck.read_text()
    assert chats.open(then) == "reuse"


def test_a_file_that_can_never_be_cleaned_does_not_end_the_background_commands(chats):
    """A new process at every message would end them each time, and wait for the same failure."""
    then = chats.launch(_FIRST, "athr_source", _THREAD, 0)
    [history] = (chats.home(then) / "sessions").rglob(f"*{_THREAD}.jsonl")
    stuck = history.with_name("rollout-0.jsonl")
    stuck.write_bytes(history.read_bytes())
    stuck.with_name(stuck.name + ".cleaning").mkdir()
    member = chats.supervisor.state.member("athr_source")[1]
    how = []
    with subprocess.Popen(["sleep", "60"]) as command:
        try:
            for number in range(3):
                how.append(chats.open(then))
                if number == 0:
                    chats.sandbox.cli.command = command
                turn = member.transport.start_turn(
                    prompt="go", model=then.model, reasoning_effort=None
                )
                list(turn.iter_events())
                assert turn.wait().status == "completed"
            assert command.poll() is None
        finally:
            command.kill()
    assert how == ["resume", "reuse", "reuse"]
    assert chats.sandbox.did.count("clean") == 2, "once for each connection's process"


def test_a_chat_that_stays_starts_when_nothing_can_be_written(chats):
    now = chats.launch(_SECOND, "athr_source", _THREAD, 0)
    chats.supervisor.state.member("athr_source")[1].transport.close()
    named = chats.home(now) / ".cloud-agent-model-connection"
    before = named.stat()
    # A write would need this name.
    named.with_name(named.name + ".new").mkdir()
    assert chats.open(now) == "resume"
    assert named.stat() == before
    chats.open(chats.launch(_FIRST, "athr_source", _THREAD, 0))
    assert named.read_text() == _SECOND, "a name that cannot be written does not cost the launch"


def test_a_shortening_that_the_provider_refuses_has_the_history_cleaned(home: _Home):
    """The thread was full, and then the request that shortens it met the refusal."""
    codex = _RefusingCodex()
    codex.error, codex.compaction_error = _FULL, _REFUSED
    context, _spawned = _protocol_context(codex, home.path)
    context = replace(context, session_state_dir=str(home.path))
    session = driver_for(CodexRuntime()).launch_live(context)
    turn, events = _run(session)
    assert turn.wait().native_turn_settled
    assert _texts(events) == [REFUSED_TEXT]
    assert codex.methods() == ["turn/start", "thread/compact/start", "command/exec"]
    assert session.retire_after_turn
