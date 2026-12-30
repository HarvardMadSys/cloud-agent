"""Real pinned CLI regression for the production driver's persistence boundary.

Set CLOUD_AGENT_TEST_CLAUDE_BINARY to an installed pinned Claude executable.
The model endpoint is a local protocol fixture; no real inference is performed.
"""

from __future__ import annotations

import json
import os
import runpy
import shutil
import subprocess
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest
from tests.external.test_credential_rotation import _pinned_cli_version
from tests.support.claude_cli import FakeAnthropicGateway
from tests.support.model_urls import connection_url
from tests.support.process_backend import ProcessBackend

import cloud_agent_host.drivers as drivers
import cloud_agent_host.runtimes.claude.session as claude_session
from cloud_agent_host.cli_events.normalized_event import ERROR
from cloud_agent_host.container.sandbox import SandboxSpec
from cloud_agent_host.runtimes import ClaudeCodeRuntime
from cloud_agent_host.runtimes.live import driver_for
from cloud_agent_shared.fork_prompt import fork_prompt

pytestmark = pytest.mark.external
MODEL = "deepseek-v4-flash"


@pytest.fixture
def native_driver(tmp_path, monkeypatch):
    binary = os.environ.get("CLOUD_AGENT_TEST_CLAUDE_BINARY")
    if not binary:
        pytest.skip("set CLOUD_AGENT_TEST_CLAUDE_BINARY to the pinned native executable")
    version = subprocess.check_output([binary, "--version"], text=True).split()[0]
    assert version == _pinned_cli_version()
    workdir = tmp_path / "workspace"
    workdir.mkdir()
    config = tmp_path / "claude"
    config.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(claude_session, "CLAUDE_STATE_CONFIG_DIR", str(config))
    gateway = FakeAnthropicGateway()
    backend = ProcessBackend(acknowledged_unsafe=True)

    def spawn(argv, env, tools=""):
        # Only the process-placement seam is local. Launch flags, stdin,
        # event parsing, settlement, close and resume are production code.
        return backend.spawn(
            SandboxSpec(
                argv=[binary, *argv[1:], "--tools", tools],
                workdir=str(workdir),
                env={"PATH": os.environ["PATH"], "HOME": str(home), **env},
                live_input=True,
            )
        )

    context = drivers.LaunchContext(
        workdir=str(workdir),
        model_base_url=connection_url("claude-code", f"http://127.0.0.1:{gateway.port}"),
        credential="local-context-test",
        state_dir=str(tmp_path),
        spawn_live=spawn,
    )
    sessions = []

    def open_session(session_id=None, *, extra_env=None, tools=""):
        driver = driver_for(ClaudeCodeRuntime())
        launch_context = replace(
            context,
            spawn_live=lambda argv, env: spawn(argv, {**env, **(extra_env or {})}, tools),
        )
        session = (
            driver.launch_resident_live(launch_context, session_id=session_id)
            if session_id
            else driver.launch_live(launch_context)
        )
        sessions.append(session)
        return session

    yield gateway, open_session, config
    for session in sessions:
        session.close()
    gateway.close()


def _turn(session, prompt):
    turn = session.start_turn(drivers.TurnInput(prompt=prompt, model=MODEL))
    events = list(turn.iter_events())
    return turn.wait(), events


def _assert_history(request, expected):
    assert request["model"] == MODEL
    # Match exact text, role, order and occurrence count. Membership checks
    # alone accept a reordered transcript or one copy of two repeated turns.
    actual = []
    for message in request["messages"]:
        content = message["content"]
        if isinstance(content, str):
            actual.append((message["role"], content))
        else:
            actual.extend(
                (message["role"], block["text"])
                for block in content
                if isinstance(block, dict) and block.get("type") == "text"
            )
    remaining = iter(actual)
    for role, text in expected:
        assert any(item == (role, text) for item in remaining), (
            f"native history lost, reordered or changed {role} message: {text!r}"
        )


def _retry_records(events):
    records = [json.loads(event.raw_line) for event in events if event.raw_line]
    return [
        record
        for record in records
        if record.get("type") == "system" and record.get("subtype") == "api_retry"
    ]


def test_native_503_retries_back_off_within_the_same_request(native_driver):
    gateway, open_session, _ = native_driver
    gateway.response_statuses.extend([503, 503, 200])
    gateway.reply_text = "The original native request recovered."
    session = open_session()
    prompt = "Answer this request once."

    result, events = _turn(session, prompt)

    assert result.status == "completed"
    assert result.native_turn_settled
    assert result.final_output == gateway.reply_text
    assert len(gateway.requests) == 3
    retries = _retry_records(events)
    assert [retry["attempt"] for retry in retries] == [1, 2]
    assert [retry["max_retries"] for retry in retries] == [15, 15]
    assert [retry["error_status"] for retry in retries] == [503, 503]
    # The pinned CLI doubles its 500 ms base and adds at most 25% jitter.
    assert 500 <= retries[0]["retry_delay_ms"] <= 625
    assert 1000 <= retries[1]["retry_delay_ms"] <= 1250
    assert all(request["model"] == MODEL for request in gateway.requests)
    original_messages = gateway.requests[0]["messages"]
    assert all(request["messages"] == original_messages for request in gateway.requests)
    assert (
        sum(
            block.get("text") == prompt
            for message in original_messages
            if message["role"] == "user"
            for block in message["content"]
            if isinstance(block, dict)
        )
        == 1
    )
    assert {retry["session_id"] for retry in retries} == {session.runtime.session_id}


def test_native_503_retry_exhaustion_respects_the_request_cap(native_driver):
    gateway, open_session, _ = native_driver
    gateway.response_status = 503
    # Exercise the real exhaustion path without waiting through 15 backoffs.
    session = open_session(extra_env={"CLAUDE_CODE_MAX_RETRIES": "1"})

    result, events = _turn(session, "Bounded retry exhaustion probe.")

    assert result.status == "failed"
    assert result.native_turn_settled
    assert len(gateway.requests) == 2
    retries = _retry_records(events)
    assert len(retries) == 1
    assert retries[0]["attempt"] == retries[0]["max_retries"] == 1
    assert retries[0]["error_status"] == 503
    assert any(event.event_type == ERROR for event in events)


def test_native_403_fails_without_retrying(native_driver):
    gateway, open_session, _ = native_driver
    gateway.response_statuses.extend([403, 200])
    session = open_session()

    result, events = _turn(session, "Nonretryable failure probe.")

    assert result.status == "failed"
    assert result.native_turn_settled
    assert len(gateway.requests) == 1
    assert not _retry_records(events)
    assert any(event.event_type == ERROR for event in events)


@pytest.mark.parametrize("retry_turn", [0, 1])
def test_successful_internal_api_retry_preserves_native_parent_chain(native_driver, retry_turn):
    gateway, open_session, _ = native_driver
    session = open_session()
    session_id = None
    expected = []
    retirement_requested = False
    for index, prompt in enumerate(["hi", "我刚才让你做什么了", "请原样引用第一条消息。"]):
        if index == retry_turn:
            gateway.response_statuses.extend([500, 200])
        gateway.reply_text = f"Independent reply {index}, which must survive native resume."
        result, _ = _turn(session, prompt)
        assert result.status == "completed"
        assert result.native_turn_settled
        session_id = session_id or session.runtime.session_id
        assert session.runtime.session_id == session_id
        _assert_history(gateway.requests[-1], expected)
        expected.extend([("user", prompt), ("assistant", result.final_output)])
        if index == retry_turn:
            retirement_requested = session.retire_after_turn
        # Mirror sandbox manager settlement: save the locator, then EOF the flagged
        # process and follow the normal native restoration path.
        if session.retire_after_turn:
            session.close()
            session = open_session(session_id)
    session.close()
    session = open_session(session_id)
    restored, _ = _turn(session, "Check the whole conversation after another restart.")
    assert restored.status == "completed"
    assert session.runtime.session_id == session_id
    _assert_history(gateway.requests[-1], expected)
    assert retirement_requested, "a recovered API retry must flush before accepting another user"


@pytest.mark.parametrize("original", ["hi", "Remember harbor-lantern-9631."])
def test_driver_flushes_last_reply_before_immediate_resume_and_failed_turn_retry(
    native_driver, original
):
    gateway, open_session, _ = native_driver
    session = open_session()
    gateway.reply_text = "First reply, preserved independently."
    first, _ = _turn(session, original)
    assert first.status == "completed"
    session_id = session.runtime.session_id
    assert session_id
    gateway.reply_text = "Second reply with a newline.\nThis must survive immediate close."
    follow_up = "我刚才让你做什么了"
    second, _ = _turn(session, follow_up)
    assert second.status == "completed"
    expected = [
        ("user", original),
        ("assistant", first.final_output),
        ("user", follow_up),
        ("assistant", second.final_output),
    ]
    _assert_history(gateway.requests[-1], expected[:2])
    # No artificial sleep: a completed turn must be safe to close immediately.
    session.close()
    session = open_session(session_id)
    gateway.reply_text = "Third reply after resume."
    restored, _ = _turn(session, "请原样引用第一条消息。")
    assert restored.status == "completed"
    assert session.runtime.session_id == session_id
    _assert_history(gateway.requests[-1], expected)

    # 400, not 401: the pinned CLI answers an auth failure with about three
    # minutes of silent retries, and settling is all this line needs.
    gateway.response_status = 400
    failed, events = _turn(session, "Retry continuity probe.")
    assert any(event.event_type == ERROR for event in events)
    assert failed.status == "failed"
    assert failed.native_turn_settled is True
    session.close()
    gateway.response_status = 200
    session = open_session(session_id)
    retried, _ = _turn(session, "Retry continuity probe.")
    assert retried.status == "completed"
    assert session.runtime.session_id == session_id
    _assert_history(gateway.requests[-1], expected)


@pytest.mark.parametrize("settled", [0, 1], ids=["first-run", "later-run"])
def test_a_copy_of_the_files_goes_on_after_a_run_that_was_killed(native_driver, settled):
    """A checkpoint of the stopped container carries the chat to another server."""
    gateway, open_session, config = native_driver
    session = open_session()
    prompts = [f"Prompt {index}, which has to survive the move." for index in range(settled + 1)]
    gateway.reply_text = "A settled reply."
    for prompt in prompts[:settled]:
        assert _turn(session, prompt)[0].status == "completed"
    # The CLI waits between retries of a refused request when its container is stopped.
    gateway.response_status = 503
    turn = session.start_turn(drivers.TurnInput(prompt=prompts[-1], model=MODEL))
    events = turn.iter_events()
    seen = []
    while not _retry_records(seen):
        seen.append(next(events))
    # What the runner reports of a first run, whose chat has no session recorded yet.
    saved = turn.saved_session_id
    assert saved
    # It writes the prompt a moment later. A run cut short before that loses it on any server.
    deadline = time.monotonic() + 10
    while not any(prompts[-1] in path.read_text() for path in config.rglob(f"{saved}.jsonl")):
        assert time.monotonic() < deadline, "the CLI never saved the prompt"
        time.sleep(0.05)
    session._process._process.kill()
    list(events)
    session.close()

    checkpoint = config.parent / "checkpoint"
    shutil.copytree(config, checkpoint)
    shutil.rmtree(config)
    shutil.copytree(checkpoint, config)
    gateway.response_status = 200
    moved = open_session(saved)
    result, _ = _turn(moved, "Go on.")

    assert result.status == "completed"
    assert moved.runtime.session_id == saved
    replies = [("assistant", gateway.reply_text)] * settled
    before = [item for pair in zip(prompts[:settled], replies, strict=True) for item in pair]
    expected = [("user", item) if isinstance(item, str) else item for item in before]
    _assert_history(gateway.requests[-1], [*expected, ("user", prompts[-1]), ("user", "Go on.")])


@pytest.mark.parametrize("source_native_turn_no", [1, 2])
def test_closed_native_source_forks_at_the_selected_settled_reply(
    native_driver, monkeypatch, source_native_turn_no
):
    sdk = pytest.importorskip("claude_agent_sdk")
    gateway, open_session, config = native_driver
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    workdir = str(config.parent / "workspace")
    helper = runpy.run_path(
        str(Path(__file__).resolve().parents[2] / "deploy/sandbox/claude-session-fork"),
        run_name="test_claude_session_fork",
    )
    source = open_session()
    expected = []
    for index in range(2):
        prompt = f"Source prompt {index}, preserved in the native review fork."
        gateway.reply_text = f"Source reply {index}, preserved independently."
        result, _ = _turn(source, prompt)
        assert result.status == "completed"
        assert result.native_turn_settled
        expected.extend([("user", prompt), ("assistant", result.final_output)])
    source_id = source.runtime.session_id
    assert source_id

    # A result event can precede the CLI's JSONL write. Review must EOF and
    # reap the settled source before the native helper reads its boundary.
    source.close()
    anchor = helper["assistant_anchor"](
        helper["_session_entries"](source_id, directory=workdir),
        source_native_turn_no,
    )
    fork = sdk.fork_session(source_id, directory=workdir, up_to_message_id=anchor)
    assert fork.session_id != source_id

    def assert_source_history(request, selected):
        _assert_history(request, selected)
        source_texts = {text for _, text in expected}
        actual = [
            (message["role"], block["text"])
            for message in request["messages"]
            for block in message["content"]
            if isinstance(block, dict)
            and block.get("type") == "text"
            and block.get("text") in source_texts
        ]
        assert actual == selected

    child = open_session(fork.session_id)
    child_result, _ = _turn(child, "Continue the selected review fork.")
    assert child_result.status == "completed"
    assert child.runtime.session_id == fork.session_id
    assert_source_history(gateway.requests[-1], expected[: 2 * source_native_turn_no])
    child.close()

    source = open_session(source_id)
    source_result, _ = _turn(source, "Continue the complete source conversation.")
    assert source_result.status == "completed"
    assert source.runtime.session_id == source_id
    assert_source_history(gateway.requests[-1], expected)


def test_a_message_read_after_the_answer_does_not_move_a_fork(native_driver, monkeypatch):
    """Claude keeps the id that a message was sent with, by which the helper knows it."""
    pytest.importorskip("claude_agent_sdk")
    _gateway, open_session, config = native_driver
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    workdir = str(config.parent / "workspace")
    helper = runpy.run_path(
        str(Path(__file__).resolve().parents[2] / "deploy/sandbox/claude-session-fork"),
        run_name="test_claude_session_fork",
    )
    source = open_session()
    turn = source.start_turn(drivers.TurnInput(prompt="Build it.", model=MODEL))
    # As if a tool ran, whose end the host has not read. Claude has no tool and answers at once.
    turn._open_tool_uses.add("toolu_ended")
    events = turn.iter_events()
    next(event for event in events if "init" in json.dumps(event.payload, default=str))
    assert turn.inject("Also test it.", message_id="apmsg_late").accepted
    taken = [event for event in events if event.event_type == "user_message"]
    assert taken == [], "Claude read the message in time"
    # The host keeps a process whose own turn it could stop, and so knows the message again.
    kept = not source.retire_after_turn
    if not kept:
        source_id = source.runtime.session_id
        source.close()
        source = open_session(source_id)
    _turn(source, "Also test it.")
    _turn(source, "Commit.")
    source_id = source.runtime.session_id
    source.close()

    entries = helper["_session_entries"](source_id, directory=workdir)
    assert sum(map(helper["_is_late_message"], entries)) == 1
    prompts = [
        entry["message"]["content"][0]["text"]
        for entry in entries
        if helper["_is_platform_user"](entry)
    ]
    assert prompts == ["Build it.", "Also test it.", "Commit."]

    def linked(history):
        """The message read too late, and the prompt it was sent again as if that has its mark."""
        ends = [
            helper["_marked"](entry, helper[mark])
            for entry in history
            for mark in ("SENT_INTO_TURN", "SENT_AGAIN")
        ]
        return [end for end in ends if end is not None]

    assert len(linked(entries)) == 1 + kept
    fork = helper["fork_session"](
        source_id, directory=workdir, up_to_message_id=helper["assistant_anchor"](entries, 3)
    )
    helper["keep_late_messages"](fork.session_id, directory=workdir)
    child = helper["_session_entries"](fork.session_id, directory=workdir)
    assert len(linked(child)) == 1 + kept
    assert len(set(linked(child))) == len(set(linked(entries))) == 1
    assert set(linked(child)) != set(linked(entries))


def test_a_fork_finds_its_turn_beside_commands_claude_does_not_run(native_driver, monkeypatch):
    """Claude writes the prompt of such a command, but not as a user's message."""
    pytest.importorskip("claude_agent_sdk")
    _gateway, open_session, config = native_driver
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    helper = runpy.run_path(
        str(Path(__file__).resolve().parents[2] / "deploy/sandbox/claude-session-fork"),
        run_name="test_claude_session_fork",
    )
    source = open_session()
    sent = ["Build it.", "/status", "Test it.", "/help", "/status", "Commit.", "/status"]
    for prompt in sent:
        _turn(source, prompt)
    source_id = source.runtime.session_id
    source.close()

    entries = helper["_session_entries"](source_id, directory=str(config.parent / "workspace"))
    held = [entry for entry in entries if helper["_is_platform_user"](entry)]
    assert [helper["_prompt_texts"](entry) for entry in held] == [[prompt] for prompt in sent]
    ends = {}
    for number, prompt in enumerate(sent, start=1):
        if not prompt.startswith("/"):
            asked = helper["Prompt"](*fork_prompt(prompt, 1, 1))
            place = helper["place_of_prompt"](entries, asked)
            assert place == number
            ends[number] = helper["assistant_anchor"](entries, place)
    order = [entry["uuid"] for entry in entries]
    assert order.index(ends[1]) < order.index(held[1]["uuid"]) < order.index(held[2]["uuid"])
    assert order.index(ends[3]) < order.index(held[3]["uuid"]) < order.index(ends[6])


def _fork_helper(monkeypatch, config):
    pytest.importorskip("claude_agent_sdk")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    return runpy.run_path(
        str(Path(__file__).resolve().parents[2] / "deploy/sandbox/claude-session-fork"),
        run_name="test_claude_session_fork",
    )


def _when_queued(session, count, then):
    """Call ``then`` once the CLI says that it holds ``count`` messages sent into the turn."""
    next_line, queued = session.next_line, []

    def watched(timeout):
        line = next_line(timeout)
        record = json.loads(line) if line else {}
        if record.get("state") == "queued" and record["command_uuid"] in session.sent_messages:
            queued.append(line)
            if len(queued) == count:
                then()
        return line

    session.next_line = watched


def _place(helper, entries, prompt, nth=1, of=1):
    return helper["place_of_prompt"](entries, helper["Prompt"](*fork_prompt(prompt, nth, of)))


def test_a_message_read_in_time_leaves_no_prompt_in_the_history(native_driver, monkeypatch):
    gateway, open_session, config = native_driver
    helper = _fork_helper(monkeypatch, config)
    workspace = config.parent / "workspace"
    source = open_session(tools="Bash")
    gateway.commands.append("until [ -e go ]; do sleep 0.05; done; echo built")
    turn = source.start_turn(drivers.TurnInput(prompt="Build it.", model=MODEL))
    events = turn.iter_events()
    next(event for event in events if event.event_type == "tool_use")
    _when_queued(source, 1, (workspace / "go").touch)
    assert turn.inject("Also test it.", message_id="apmsg_in_time").accepted
    assert [event.event_type for event in events].count("user_message") == 1
    assert turn.wait().status == "completed"
    _turn(source, "Commit.")
    source_id = source.runtime.session_id
    source.close()

    entries = helper["_session_entries"](source_id, directory=str(workspace))
    assert "Also test it." in json.dumps(entries), "the history does not hold the message"
    assert not any(map(helper["_is_late_message"], entries))
    held = [entry for entry in entries if helper["_is_platform_user"](entry)]
    assert [helper["_prompt_texts"](entry) for entry in held] == [["Build it."], ["Commit."]]


def test_a_fork_keeps_a_history_with_unicode_line_separators(native_driver, monkeypatch):
    """Claude writes them as they are, and the SDK takes them for the end of a record."""
    sdk = pytest.importorskip("claude_agent_sdk")
    gateway, open_session, config = native_driver
    helper = _fork_helper(monkeypatch, config)
    workdir = str(config.parent / "workspace")
    source = open_session(tools="Bash")
    _turn(source, "Build it.")
    prompt = "Read this:\u2028one\u2029two\x85three"
    gateway.commands.append("printf 'from a file \\342\\200\\250 more'")
    _turn(source, prompt)
    _turn(source, "Commit.")
    source_id = source.runtime.session_id
    source.close()

    entries = helper["_session_entries"](source_id, directory=workdir)
    assert _place(helper, entries, "Commit.") == 3
    fork = helper["fork_session"](
        source_id, directory=workdir, up_to_message_id=helper["assistant_anchor"](entries, 3)
    )
    child = helper["_session_entries"](fork.session_id, directory=workdir)
    held = [entry for entry in child if helper["_is_platform_user"](entry)]
    assert [helper["_prompt_texts"](entry) for entry in held] == [
        ["Build it."],
        [prompt],
        ["Commit."],
    ]
    assert "from a file \\u2028 more" in json.dumps(child)
    assert sdk.fork_session is helper["fork_session"]


def test_a_command_is_found_with_any_space_before_its_arguments(native_driver, monkeypatch):
    _gateway, open_session, config = native_driver
    helper = _fork_helper(monkeypatch, config)
    sent = [
        "/init\nfocus on tests",
        "/init    two  spaces",
        "/init\u00a0\n a\n b",
        "/unknown\nfoo",
        "/checkup",
        "Build it.",
    ]
    source = open_session()
    for prompt in sent:
        _turn(source, prompt)
    source_id = source.runtime.session_id
    source.close()

    entries = helper["_session_entries"](source_id, directory=str(config.parent / "workspace"))
    assert [_place(helper, entries, prompt) for prompt in sent] == [1, 2, 3, 4, 5, 6]
    ends = [helper["assistant_anchor"](entries, place) for place in range(1, 7)]
    assert len(set(ends)) == 6


@pytest.mark.parametrize("late", [["continue", "and test it"], ["one", "two", "three"]])
def test_late_messages_in_one_record_end_the_turn_before(native_driver, monkeypatch, late):
    """Claude reads all that wait at once, and keeps only the last one's id."""
    gateway, open_session, config = native_driver
    helper = _fork_helper(monkeypatch, config)
    source = open_session()
    # Claude answers the prompt once it has every message, and has no answer to them at the Stop.
    all_queued = threading.Event()
    gateway.holds.extend([all_queued, threading.Event()])
    _when_queued(source, len(late), all_queued.set)
    turn = source.start_turn(drivers.TurnInput(prompt="Build it.", model=MODEL))
    # As if a tool ran, whose end the host has not read.
    turn._open_tool_uses.add("toolu_ended")
    events = turn.iter_events()
    next(event for event in events if "init" in json.dumps(event.payload, default=str))
    for text in late:
        assert turn.inject(text, message_id=f"apmsg_{text}").accepted
    assert not [event for event in events if event.event_type == "user_message"]
    assert not source.retire_after_turn
    # A Stop that comes before Claude's request leaves its hold.
    gateway.holds.clear()
    for text in late:
        _turn(source, text)
    source_id = source.runtime.session_id
    source.close()

    entries = helper["_session_entries"](source_id, directory=str(config.parent / "workspace"))
    [record] = filter(helper["_is_late_message"], entries)
    assert helper["_prompt_texts"](record) == late
    own = helper["assistant_anchor"](entries, 1)
    assert own == next(entry["uuid"] for entry in entries if entry["type"] == "assistant")
    # The link holds without the record of the Stop, which is not there if the answer ends first.
    unstopped = [entry for entry in entries if not helper["_is_interrupted"]([entry])]
    assert len(unstopped) < len(entries)
    at = unstopped.index(record) + 1
    answer = {"content": [], "stop_reason": "end_turn"}
    unstopped.insert(at, {"type": "assistant", "uuid": "finished", "message": answer})
    assert helper["assistant_anchor"](unstopped, 1) == own
