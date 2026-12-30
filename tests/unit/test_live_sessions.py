"""The resident claude-code session (HOT, design §7): many turns, one process."""

from __future__ import annotations

import json
import queue
import threading
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from tests.support.bridge_clock import pass_bridge_close_at_once
from tests.support.model_urls import connection_url
from tests.support.pi_process import PiProcess, pi_answer

from cloud_agent_host.cli_connection import EMPTY_RUNTIME_MCP_CONFIG, SubscriptionBaseUrl
from cloud_agent_host.driver_errors import ForkPointTooFar, ForkPointUnknown, NativeSessionGone
from cloud_agent_host.drivers import (
    TURN_COMPLETED,
    TURN_FAILED,
    TURN_STARTED,
    DriverError,
    LaunchContext,
    TurnInput,
)
from cloud_agent_host.normalized_event import ERROR
from cloud_agent_host.runtimes import (
    ClaudeCodeRuntime,
    CodexRuntime,
    GrokRuntime,
    KiloRuntime,
    OpencodeRuntime,
    PiRuntime,
    registered_runtimes,
)
from cloud_agent_host.runtimes.acp.session import AcpSession
from cloud_agent_host.runtimes.claude.session import ClaudeCodeLiveSession
from cloud_agent_host.runtimes.codex.session import CodexAppServerSession
from cloud_agent_host.runtimes.http_bridge.session import HttpAgentLiveSession
from cloud_agent_host.runtimes.live import driver_for, get_driver
from cloud_agent_host.runtimes.pi.session import PiRpcSession
from cloud_agent_host.shortened_record import LISTS_CUT, SHORTENED
from cloud_agent_shared.event_payloads import SESSION_TITLE
from cloud_agent_shared.interrupted_runs import NumberedTurns

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "agent_runtime_streams"

#: The floor events a driver adds around every turn, which the runner does not store.
FLOOR_EVENT_TYPES = frozenset({TURN_STARTED, TURN_COMPLETED, TURN_FAILED})
_ANSWER = {
    "type": "assistant",
    "message": {"content": [{"type": "text", "text": "done"}], "usage": {}},
}
_RESULT = {"type": "result", "subtype": "success"}


class _LiveProcess:
    """A resident process: scripted stdout per turn, recorded stdin."""

    def __init__(self) -> None:
        self.sent: list[str] = []
        self.feed: list[str] = []
        self.killed = False
        self.stdin_closed = False
        self._exit = 0

    def write_line(self, text: str) -> None:
        self.sent.append(text)

    def close_stdin(self) -> None:
        self.stdin_closed = True

    def lines(self):
        while self.feed:
            yield self.feed.pop(0)

    def kill(self) -> None:
        self.killed = True

    def poll(self) -> int | None:
        return None

    def wait(self) -> int:
        return self._exit

    def stderr_text(self) -> str:
        return ""

    def meter_records(self) -> list[object]:
        """No request meter runs beside this stand-in."""
        return []


class _AnsweringProcess(_LiveProcess):
    """A resident process that stays silent until a prompt, then writes that turn's script."""

    def __init__(self, *turns: list[str]) -> None:
        super().__init__()
        self._turns = list(turns)
        self._stdout: queue.Queue[str | None] = queue.Queue()

    def write_line(self, text: str) -> None:
        super().write_line(text)
        for line in self._turns.pop(0):
            self._stdout.put(line)

    def lines(self):
        while (line := self._stdout.get()) is not None:
            yield line

    def close_stdin(self) -> None:
        super().close_stdin()
        self._stdout.put(None)


def _nothing_unread(session) -> bool:
    try:
        session.next_line(0.05)
    except queue.Empty:
        return True
    return False


def _live(
    process: _LiveProcess, state_dir, runtime_id: str = "claude-code"
) -> tuple[LaunchContext, list[tuple[list[str], dict[str, str]]]]:
    spawned: list[tuple[list[str], dict[str, str]]] = []

    def spawn_live(argv, env):
        spawned.append((argv, env))
        return process

    context = LaunchContext(
        workdir="/w",
        model_base_url=connection_url(runtime_id),
        credential="agr",
        mcp_config=EMPTY_RUNTIME_MCP_CONFIG,
        state_dir=str(state_dir),
        spawn_live=spawn_live,
    )
    return context, spawned


def _turn_lines(*events: dict) -> list[str]:
    return [json.dumps(event) for event in events]


@pytest.mark.parametrize("model", ["claude-sonnet-private-deployment"])
def test_live_spawn_binds_subagents_after_the_empty_model_template(tmp_path, model):
    process = _LiveProcess()
    context, spawned = _live(process, tmp_path)
    session = driver_for(ClaudeCodeRuntime()).launch_live(context)
    assert spawned == []

    session.ensure_started(model=model, reasoning_effort=None)

    ((argv, env),) = spawned
    assert argv[argv.index("--model") + 1] == model
    assert env["CLAUDE_CODE_SUBAGENT_MODEL"] == model
    session.close()


@pytest.mark.parametrize("consume_events", [True])
@pytest.mark.parametrize("main_answer", [False, True])
def test_claude_child_reply_stays_in_the_stream_without_becoming_the_final_answer(
    tmp_path, consume_events, main_answer
):
    """Delegated findings remain inspectable and never substitute for the main reply."""
    process = _LiveProcess()
    session = driver_for(ClaudeCodeRuntime()).launch_live(_live(process, tmp_path)[0])
    child = {
        "type": "assistant",
        "parent_tool_use_id": "delegate-call",
        "message": {
            "id": "child-message",
            "content": [{"type": "text", "text": "Child findings"}],
        },
    }
    process.feed = _turn_lines(child, *([_ANSWER] if main_answer else []), _RESULT)
    turn = session.start_turn(TurnInput(prompt="Inspect it", model="m"))
    if consume_events:
        events = list(turn.iter_events())
        child_event = next(
            event for event in events if event.payload.get("parent_tool_use_id") == "delegate-call"
        )
        assert child_event.event_type == "message"
        assert child_event.payload["text"] == "Child findings"
        assert events[-1].event_type == TURN_COMPLETED
        assert "Child findings" not in events[-1].payload["final_output"]
    result = turn.wait()
    assert result.status == "completed"
    assert result.native_turn_settled is True
    assert result.final_output == (
        "done" if main_answer else "(the agent finished without a closing message)"
    )


def test_claude_turn_reports_the_name_its_owner_gave_the_session(tmp_path):
    """A turn whose prompt is ``/rename <name>`` reports the name among its events."""
    process = _LiveProcess()
    session = driver_for(ClaudeCodeRuntime()).launch_live(_live(process, tmp_path)[0])
    process.feed = (_FIXTURES / "claude_rename_turn.jsonl").read_text().splitlines()

    turn = session.start_turn(TurnInput(prompt="/rename Rattle language examples", model="m"))
    events = list(turn.iter_events())

    named = [event.payload for event in events if event.payload.get("phase") == SESSION_TITLE]
    assert named == [{"phase": SESSION_TITLE, "title": "Rattle language examples"}]
    assert events[-1].event_type == TURN_COMPLETED
    assert turn.wait().final_output == "Session renamed to: Rattle language examples"


# Background work as the pinned 2.1.220 reports it on stdout.
_INIT = {"type": "system", "subtype": "init"}
_NOTIFIED = {"type": "result", "subtype": "success", "origin": {"kind": "task-notification"}}


def _say(text: str) -> dict:
    return {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}


def _running(*tasks: tuple[str, str]) -> dict:
    return {
        "type": "system",
        "subtype": "background_tasks_changed",
        "tasks": [{"task_id": task_id, "task_type": kind} for task_id, kind in tasks],
    }


def _finished(task_id: str, status: str = "completed") -> dict:
    return {"type": "system", "subtype": "task_notification", "task_id": task_id, "status": status}


def _read(prompt: str) -> dict:
    """The CLI echoing a stdin message at the moment it reads it."""
    return {
        "type": "user",
        "isReplay": True,
        "message": {"role": "user", "content": [{"type": "text", "text": prompt}]},
    }


@pytest.mark.parametrize("finished_before_the_answer", [False])
def test_claude_turn_ends_once_its_background_agent_is_answered(
    tmp_path, finished_before_the_answer
):
    """As the one-shot CLI holds its result, the turn waits for its background agent."""
    process = _LiveProcess()
    session = driver_for(ClaudeCodeRuntime()).launch_live(_live(process, tmp_path)[0])
    finished = [_running(), _finished("agent-1")]
    process.feed = _turn_lines(
        _running(("agent-1", "local_agent")),
        *(finished if finished_before_the_answer else []),
        _say("launched"),
        _RESULT,
        *([] if finished_before_the_answer else finished),
        _INIT,
        _say("the agent found it"),
        _NOTIFIED,
    )
    first = session.start_turn(TurnInput(prompt="look into it", model="m"))

    result = first.wait()
    assert result.status == "completed"
    assert result.final_output == "launched\n\nthe agent found it"
    assert process.feed == []

    process.feed = _turn_lines(_say("next answer"), _RESULT)
    assert session.start_turn(TurnInput(prompt="next", model="m")).wait().final_output == (
        "next answer"
    )


def test_claude_turn_does_not_wait_for_a_background_shell_or_take_its_answer_as_the_next(
    tmp_path,
):
    """A shell may never end, so the turn does not wait for it."""
    process = _AnsweringProcess(
        _turn_lines(_running(("shell-1", "local_bash")), _say("server up"), _RESULT),
        # The server exits as the next prompt is sent.
        _turn_lines(
            _running(),
            _finished("shell-1"),
            _INIT,
            _say("the server exited"),
            _NOTIFIED,
            _read("is it up?"),
            _INIT,
            _say("no, it exited"),
            _RESULT,
        ),
    )
    session = driver_for(ClaudeCodeRuntime()).launch_live(_live(process, tmp_path)[0])
    assert session.start_turn(TurnInput(prompt="serve", model="m")).wait().final_output == (
        "server up"
    )
    second = session.start_turn(TurnInput(prompt="is it up?", model="m"))

    assert second.wait().final_output == "the server exited\n\nno, it exited"
    assert _nothing_unread(session)


def test_claude_turn_ends_with_a_notification_turn_that_took_its_prompt(tmp_path):
    """Read while Claude answers a notification, the prompt is answered in that turn."""
    process = _AnsweringProcess(
        _turn_lines(_running(("shell-1", "local_bash")), _RESULT),
        _turn_lines(
            _running(),
            _finished("shell-1"),
            _INIT,
            _read("is it up?"),
            _say("it exited just now"),
            _NOTIFIED,
        ),
    )
    session = driver_for(ClaudeCodeRuntime()).launch_live(_live(process, tmp_path)[0])
    session.start_turn(TurnInput(prompt="serve", model="m")).wait()
    second = session.start_turn(TurnInput(prompt="is it up?", model="m"))

    assert second.wait().final_output == "it exited just now"
    assert _nothing_unread(session)


@pytest.mark.parametrize("stopped", [True, False])
def test_claude_cancel_while_waiting_stops_the_background_agents(tmp_path, stopped):
    """The interrupt stops background agents and opens no turn; its reply ends this one."""
    process = _LiveProcess()
    session = driver_for(ClaudeCodeRuntime()).launch_live(_live(process, tmp_path)[0])
    killed = [_running(), _finished("agent-1", "stopped")] if stopped else []
    process.feed = _turn_lines(
        _running(("agent-1", "local_agent")),
        _say("launched"),
        _RESULT,
        *killed,
        {"type": "control_response", "response": {"subtype": "success"}},
    )
    turn = session.start_turn(TurnInput(prompt="look into it", model="m"))
    for event in turn.iter_events():
        if event.payload.get("phase") == "result":
            turn.interrupt()

    assert turn.wait().status == "cancelled"
    assert json.loads(process.sent[-1])["request"]["subtype"] == "interrupt"
    assert process.feed == []
    assert session.retire_after_turn is not stopped


def test_claude_message_sent_while_waiting_goes_as_the_next_turn(tmp_path):
    process = _LiveProcess()
    session = driver_for(ClaudeCodeRuntime()).launch_live(_live(process, tmp_path)[0])
    process.feed = _turn_lines(
        _running(("agent-1", "local_agent")),
        _RESULT,
        _running(),
        _finished("agent-1"),
        _INIT,
        _NOTIFIED,
    )
    turn = session.start_turn(TurnInput(prompt="look into it", model="m"))
    outcomes = []
    for event in turn.iter_events():
        if event.payload.get("phase") == "result" and not outcomes:
            outcomes.append(turn.inject("and the tests too", message_id="m-1"))

    assert [outcome.accepted for outcome in outcomes] == [False]
    assert turn.wait().status == "completed"
    assert all("and the tests too" not in line for line in process.sent)


def test_a_model_switch_mid_session_is_a_restart_not_a_lie(tmp_path):
    process = _LiveProcess()
    session = driver_for(ClaudeCodeRuntime()).launch_live(_live(process, tmp_path)[0])
    process.feed = _turn_lines(_RESULT)
    session.start_turn(TurnInput(prompt="p", model="a")).wait()

    with pytest.raises(DriverError, match="restart"):
        session.start_turn(TurnInput(prompt="p", model="b"))


@pytest.mark.parametrize("consume_events", [True])
@pytest.mark.parametrize(
    "failure_fields",
    [
        {"is_error": True},
        {"is_error": False, "terminal_reason": "api_error", "api_error_status": 503},
    ],
)
def test_claude_error_result_fails_the_turn_without_poisoning_next_turn(
    tmp_path, consume_events, failure_fields
):
    process = _LiveProcess()
    context, spawned = _live(process, tmp_path)
    session = driver_for(ClaudeCodeRuntime()).launch_live(context)
    process.feed = _turn_lines(
        _ANSWER,
        {"type": "result", "subtype": "success", "result": "API Error: 503", **failure_fields},
    )
    failed = session.start_turn(TurnInput(prompt="hi", model="deepseek-v4-flash"))
    if consume_events:
        kinds = [event.event_type for event in failed.iter_events()]
        assert "error" in kinds
        assert kinds[-1] == TURN_FAILED
        assert TURN_COMPLETED not in kinds
    assert failed.wait().status == "failed"
    assert failed.wait().exit_code != 0
    assert failed.wait().native_turn_settled is True
    assert failed.wait().final_output == ""

    process.feed = _turn_lines(_ANSWER, _RESULT)
    retried = session.start_turn(TurnInput(prompt="hi", model="deepseek-v4-flash"))
    assert retried.wait().status == "completed"
    assert len(spawned) == 1 and not process.killed


def test_process_alive_tracks_spawn_death_and_close(tmp_path, monkeypatch):
    """What the platform labels ``hot`` hangs off ``process_alive``: unspawned and
    closed sessions are not alive, and a process that died idle stops counting.
    Close ends the residency."""
    process = _LiveProcess()
    session = driver_for(ClaudeCodeRuntime()).launch_live(_live(process, tmp_path)[0])
    assert session.process_alive() is False  # lazy spawn: nothing yet

    process.feed = _turn_lines(_RESULT)
    session.start_turn(TurnInput(prompt="p", model="m")).wait()
    assert session.process_alive() is True

    process.poll = lambda: 1  # died while idle
    assert session.process_alive() is False

    process.poll = lambda: None
    clock = iter([0.0, 3.0])
    monkeypatch.setattr(
        "cloud_agent_host.runtimes.claude.session.time.monotonic", lambda: next(clock)
    )
    session.close()

    assert process.stdin_closed and process.killed
    assert session.process_alive() is False
    with pytest.raises(DriverError, match="closed"):
        session.start_turn(TurnInput(prompt="again", model="m"))


def test_settled_claude_close_allows_pending_native_history_to_flush(tmp_path, monkeypatch):
    process = _LiveProcess()
    session = driver_for(ClaudeCodeRuntime()).launch_live(_live(process, tmp_path)[0])
    process.feed = _turn_lines(_ANSWER, _RESULT)
    session.start_turn(TurnInput(prompt="p", model="m")).wait()
    flushed = False

    def flush(_):
        nonlocal flushed
        assert process.stdin_closed
        assert not process.killed
        flushed = True

    monkeypatch.setattr(process, "poll", lambda: 0 if flushed else None)
    monkeypatch.setattr("cloud_agent_host.runtimes.claude.session.time.sleep", flush)
    session.close()
    session.close()

    assert flushed
    assert not process.killed


@pytest.mark.parametrize("consume_events", [True])
@pytest.mark.parametrize("settled", [False, True])
def test_api_retry_rotates_only_after_native_result(tmp_path, monkeypatch, consume_events, settled):
    process = _LiveProcess()
    session = driver_for(ClaudeCodeRuntime()).launch_live(_live(process, tmp_path)[0])
    retry = {"type": "system", "subtype": "api_retry", "attempt": 1}
    # Pre-observe a notification: later notices still require rotation
    # independently of their normalized progress rows.
    session.runtime.parse_event(json.dumps(retry))
    process.feed = _turn_lines(retry, _ANSWER, *([_RESULT] if settled else []))
    monkeypatch.setattr(process, "poll", lambda: 0 if process.stdin_closed else None)
    turn = session.start_turn(TurnInput(prompt="hi", model="deepseek-v4-flash"))
    if consume_events:
        list(turn.iter_events())
        assert not session.closed
    result = turn.wait()
    assert result.native_turn_settled is settled
    assert session.retire_after_turn is settled
    assert not session.closed
    assert not process.stdin_closed
    assert not process.killed
    assert result.status == ("completed" if settled else "failed")
    if settled:
        with pytest.raises(DriverError, match="native session restart"):
            session.start_turn(TurnInput(prompt="next", model="deepseek-v4-flash"))


def test_launch_live_without_the_live_spawn_refuses(tmp_path):
    context, _ = _live(_LiveProcess(), tmp_path)
    object.__setattr__(context, "spawn_live", None)
    with pytest.raises(DriverError, match="live-input spawn"):
        driver_for(ClaudeCodeRuntime()).launch_live(context)


def test_launch_resident_live_needs_the_state_mount(tmp_path):
    context, _ = _live(_LiveProcess(), tmp_path)
    object.__setattr__(context, "state_dir", None)
    with pytest.raises(DriverError, match="native session state"):
        driver_for(ClaudeCodeRuntime()).launch_resident_live(context, session_id="s")


#: The session class each registered CLI's driver opens. Written out rather than
#: read from the driver table, so that the table is checked against it.
_LIVE_SESSION_TYPES = {
    "claude-code": ClaudeCodeLiveSession,
    "codex": CodexAppServerSession,
    "pi": PiRpcSession,
    "opencode": HttpAgentLiveSession,
    "kilo": HttpAgentLiveSession,
    "grok": AcpSession,
    "muse": AcpSession,
    "antigravity": AcpSession,
}


def test_launch_resident_live_opens_each_runtimes_session_on_the_id_it_resumes(tmp_path):
    """Every CLI resumes through its own session class; a fresh launch resumes nothing."""
    context, _spawned = _live(_LiveProcess(), tmp_path)
    opened = {}
    for runtime_id in registered_runtimes():
        driver = get_driver(runtime_id)
        resumed = driver.launch_resident_live(context, session_id="native-prev")
        fresh = driver.launch_live(context)
        opened[runtime_id] = [
            (type(session), session._resume_session_id) for session in (resumed, fresh)
        ]
    assert opened == {
        runtime_id: [(session_type, "native-prev"), (session_type, None)]
        for runtime_id, session_type in _LIVE_SESSION_TYPES.items()
    }


@pytest.mark.parametrize("kind", ["init", "result"])
def test_claude_rejects_a_different_root_session_before_accepting_its_output(tmp_path, kind):
    process = _LiveProcess()
    context, _ = _live(process, tmp_path)
    session = driver_for(ClaudeCodeRuntime()).launch_resident_live(
        context, session_id="retained-session"
    )
    record = (
        {"type": "system", "subtype": "init"}
        if kind == "init"
        else dict(_ANSWER if kind == "assistant" else _RESULT)
    )
    process.feed = _turn_lines(dict(record, session_id="unexpected-new-session"))
    turn = session.start_turn(TurnInput(prompt="Continue our task", model="deepseek-v4-flash"))
    with pytest.raises(NativeSessionGone, match="no longer has this chat's session"):
        list(turn.iter_events())
    assert session.runtime.session_id != "unexpected-new-session"


def test_claude_does_not_treat_a_child_agent_session_as_a_root_reset(tmp_path):
    process = _LiveProcess()
    context, _ = _live(process, tmp_path)
    session = driver_for(ClaudeCodeRuntime()).launch_resident_live(context, session_id="root")
    process.feed = _turn_lines(
        {"type": "system", "subtype": "init", "session_id": "root"},
        {
            "type": "system",
            "subtype": "init",
            "session_id": "child",
            "parent_tool_use_id": "tool-child",
        },
        dict(_ANSWER, session_id="child", parent_tool_use_id="tool-child"),
        dict(_RESULT, session_id="root"),
    )
    assert (
        session.start_turn(TurnInput(prompt="p", model="deepseek-v4-flash")).wait().status
        == "completed"
    )
    assert session.runtime.session_id == "root"


def test_an_effort_switch_mid_session_is_a_restart_not_a_lie(tmp_path):
    """Silently serving the old depth would be indistinguishable from success."""
    process = _LiveProcess()
    session = driver_for(ClaudeCodeRuntime()).launch_live(_live(process, tmp_path)[0])
    process.feed = _turn_lines(_RESULT)
    session.start_turn(TurnInput(prompt="p", model="m", reasoning_effort="low")).wait()

    with pytest.raises(DriverError, match="restart"):
        session.start_turn(TurnInput(prompt="p", model="m", reasoning_effort="high"))


def _protocol_context(process: _LiveProcess, tmp_path):
    """The same live seam without assumptions about a particular CLI."""
    return _live(process, tmp_path, "codex")


def _process_of(runtime_id: str) -> _LiveProcess | PiProcess:
    return PiProcess("session-a") if runtime_id == "pi" else _LiveProcess()


def _json_runtime_turn(runtime_id: str, process: _LiveProcess, tmp_path):
    context, _ = _protocol_context(process, tmp_path)
    if runtime_id == "grok":
        context = replace(
            context,
            model_base_url=SubscriptionBaseUrl("https://grok.test"),
            member_config_dir="/member-home",
        )
    runtime = {
        "codex": CodexRuntime(),
        "grok": GrokRuntime(),
        "opencode": OpencodeRuntime(),
        "pi": PiRuntime(),
    }[runtime_id]
    session = driver_for(runtime).launch_live(context)
    if runtime_id == "codex":
        process.feed = _turn_lines(
            {"id": "initialize-1", "result": {"userAgent": "codex"}},
            {"id": "thread-2", "result": {"thread": {"id": "thread-a"}}},
            {"id": "turn-3", "result": {"turn": {"id": "turn-a"}}},
        )
    elif runtime_id == "grok":
        process.feed = _turn_lines(
            {"id": "initialize-1", "result": {"protocolVersion": 1}},
            {"id": "session-new-2", "result": {"sessionId": "session-a"}},
        )
    elif runtime_id == "opencode":
        process.feed = _turn_lines({"bridge": "ready", "session_id": "session-a"})
    turn = session.start_turn(TurnInput(prompt="first", model="m"))
    if isinstance(process, PiProcess):
        process.say(pi_answer("prompt", turn.protocol_turn_id))
    return session, turn


def _json_settlement(runtime_id: str) -> dict:
    if runtime_id == "codex":
        return {
            "method": "turn/completed",
            "params": {"turn": {"id": "turn-a", "status": "completed"}},
        }
    if runtime_id == "grok":
        return {"id": "prompt-3", "result": {"stopReason": "end_turn"}}
    if runtime_id == "opencode":
        return {"bridge": "settled", "turn_id": "turn-1", "status": "completed"}
    return {"type": "agent_end", "willRetry": False}


@pytest.mark.parametrize("runtime_id", ["codex", "opencode", "pi"])
def test_json_runtime_cancel_between_settlement_and_wait_is_idempotent(
    tmp_path, monkeypatch, runtime_id
):
    pass_bridge_close_at_once(monkeypatch)
    process = _process_of(runtime_id)
    session, turn = _json_runtime_turn(runtime_id, process, tmp_path)
    process.feed = _turn_lines(_json_settlement(runtime_id))
    stream = iter(turn.iter_events())
    next(stream)  # turn_started
    event = next(stream)  # the native settling record, before finish_event calls wait()
    while runtime_id == "pi" and event.payload.get("phase") != "result":
        event = next(stream)  # pi takes the prompt, ends its run and is asked whether it is idle.

    turn.interrupt()
    turn.interrupt()
    remaining = list(stream)

    interrupts = [
        row
        for row in map(json.loads, process.sent)
        if row.get("type") in {"interrupt", "abort"} or row.get("method") == "turn/interrupt"
    ]
    assert len(interrupts) == 1
    assert remaining
    assert not process.killed
    session.close()


@pytest.mark.parametrize("runtime_id", ["codex", "grok", "opencode", "pi"])
def test_json_runtime_late_cancel_cannot_interrupt_a_successor(tmp_path, monkeypatch, runtime_id):
    pass_bridge_close_at_once(monkeypatch)
    process = _process_of(runtime_id)
    session, first = _json_runtime_turn(runtime_id, process, tmp_path)
    process.feed = _turn_lines(_json_settlement(runtime_id))
    list(first.iter_events())

    if runtime_id == "codex":
        process.feed = _turn_lines({"id": "turn-4", "result": {"turn": {"id": "turn-b"}}})
    second = session.start_turn(TurnInput(prompt="successor", model="m"))
    writes_before_stale_cancel = len(process.sent)

    first.interrupt()

    assert len(process.sent) == writes_before_stale_cancel
    assert session.process_alive()
    second.interrupt()
    session.close()


@pytest.mark.parametrize("runtime_id", ["codex", "opencode"])
def test_a_refused_late_interrupt_is_no_error_of_the_next_turn(tmp_path, monkeypatch, runtime_id):
    pass_bridge_close_at_once(monkeypatch)
    process = _LiveProcess()
    session, first = _json_runtime_turn(runtime_id, process, tmp_path)
    process.feed = _turn_lines(_json_settlement(runtime_id))
    list(first.iter_events())
    first.interrupt()
    interrupt = json.loads(process.sent[-1])

    if runtime_id == "codex":
        process.feed = _turn_lines({"id": "turn-5", "result": {"turn": {"id": "turn-b"}}})
        refusal = {"id": interrupt["id"], "error": {"code": -32600, "message": "no active turn"}}
    else:
        refusal = {"bridge": "command_error", "id": interrupt["id"], "detail": "stale turn"}
    second = session.start_turn(TurnInput(prompt="successor", model="m"))
    (event,) = second.events_for_line(json.dumps(refusal))

    assert interrupt["id"].startswith("interrupt-")
    assert event.event_type != ERROR
    assert event.raw_line == json.dumps(refusal)


# pi's turn cannot end while the interrupt is written: see ``test_pi_turn_end``.
@pytest.mark.parametrize("runtime_id", ["codex", "opencode"])
def test_json_runtime_settlement_racing_an_admitted_interrupt_retires_safely(
    tmp_path, monkeypatch, runtime_id
):
    pass_bridge_close_at_once(monkeypatch)
    process = _process_of(runtime_id)
    interrupt_entered = threading.Event()
    release_interrupt = threading.Event()
    original_write = process.write_line

    def write_line(line: str) -> None:
        row = json.loads(line)
        if row.get("method") == "turn/interrupt" or row.get("type") in {"interrupt", "abort"}:
            interrupt_entered.set()
            assert release_interrupt.wait(timeout=60)
        original_write(line)

    process.write_line = write_line
    session, turn = _json_runtime_turn(runtime_id, process, tmp_path)
    process.feed = _turn_lines(_json_settlement(runtime_id))
    cancel_errors: list[BaseException] = []

    def cancel() -> None:
        try:
            turn.interrupt()
        except BaseException as exc:
            cancel_errors.append(exc)

    cancel_thread = threading.Thread(target=cancel)
    cancel_thread.start()
    try:
        assert interrupt_entered.wait(timeout=30)
        list(turn.iter_events())
        assert process.killed
        assert not session.process_alive()
    finally:
        release_interrupt.set()
        cancel_thread.join(timeout=30)
    assert not cancel_thread.is_alive()
    assert cancel_errors == []
    session.close()


def test_codex_app_server_two_turns_and_prompt_free_fork(tmp_path):
    process = _LiveProcess()
    context, spawned = _protocol_context(process, tmp_path)
    process.feed = _turn_lines(
        {"id": "initialize-1", "result": {"userAgent": "codex"}},
        {"id": "thread-2", "result": {"thread": {"id": "thread-a"}}},
    )
    session = driver_for(CodexRuntime()).launch_live(context)
    session.ensure_started(model="gpt", reasoning_effort="high")

    process.feed = _turn_lines(
        {"id": "turn-3", "result": {"turn": {"id": "turn-a"}}},
    )
    first = session.start_turn(TurnInput(prompt="one", model="gpt", reasoning_effort="high"))
    process.feed.extend(
        _turn_lines(
            {
                "method": "item/completed",
                "params": {"item": {"type": "agentMessage", "id": "i", "text": "first"}},
            },
            {
                "method": "turn/completed",
                "params": {"turn": {"id": "turn-a", "status": "completed"}},
            },
        )
    )
    assert first.wait().final_output == "first"

    process.feed = _turn_lines(
        {"id": "turn-4", "result": {"turn": {"id": "turn-b"}}},
    )
    second = session.start_turn(TurnInput(prompt="two", model="gpt", reasoning_effort="high"))
    process.feed.extend(
        _turn_lines(
            {
                "method": "item/completed",
                "params": {"item": {"type": "agentMessage", "id": "j", "text": "second"}},
            },
            {
                "method": "turn/completed",
                "params": {"turn": {"id": "turn-b", "status": "completed"}},
            },
        )
    )
    assert second.wait().final_output == "second"

    process.feed = _turn_lines(
        {
            "id": "fork-read-op-5",
            "result": {"thread": {"id": "thread-a", "turns": [{"id": "turn-a"}, {"id": "turn-b"}]}},
        },
        {"id": "fork-op-6", "result": {"thread": {"id": "thread-child"}}},
    )
    assert (
        session.fork_native(
            source_session_id="thread-a",
            operation_id="op",
            source_native_turn_no=1,
        )
        == "thread-child"
    )
    assert len(spawned) == 1
    argv, env = spawned[0]
    assert argv[-1] == "app-server"
    assert env["CODEX_HOME"] == "/agent-state"
    sent = [json.loads(line) for line in process.sent]
    assert [line.get("method") for line in sent if line.get("method") == "turn/start"] == [
        "turn/start",
        "turn/start",
    ]
    fork = next(line for line in sent if line.get("method") == "thread/fork")
    assert fork["params"]["threadId"] == "thread-a"
    assert fork["params"]["lastTurnId"] == "turn-a"
    assert fork["params"]["excludeTurns"] is True
    assert all("one" not in json.dumps(line) for line in sent if line is fork)


def test_codex_forks_a_chat_whose_turns_do_not_fit_on_one_line(tmp_path):
    """The answer that holds the turns passed the limit on a line, and lost the last ones."""
    process, turn = _codex_turn(tmp_path)
    process.feed.extend(
        _turn_lines(
            {
                "method": "turn/completed",
                "params": {"turn": {"id": "turn-a", "status": "completed"}},
            }
        )
    )
    turn.wait()
    cut = {SHORTENED: True, LISTS_CUT: True}

    def message(turn_id: str, **fields: object) -> dict[str, object]:
        return {"id": turn_id, "items": [{"type": "userMessage"}], **fields}

    full = {"codexErrorInfo": "contextWindowExceeded"}
    turns = [message("turn-a", error=full), {"id": "shortening", "items": []}, message("turn-b")]
    read = {"thread": {"id": "thread-a", "turns": [*turns, {"id": "turn-c", "items": []}]}}
    fork = turn._session.fork_native

    process.feed = _turn_lines(
        {"id": "fork-read-near-4", "result": read, **cut},
        {"id": "fork-near-5", "result": {"thread": {"id": "child"}}},
    )
    child = fork(source_session_id="thread-a", operation_id="near", source_native_turn_no=2)
    assert child == "child"
    assert json.loads(process.sent[-1])["params"]["lastTurnId"] == "turn-b"

    # The turn that shortened the thread is on another page than the one before it. The second
    # page is too large for a line as well.
    pages = [
        {"id": "fork-list-far-7", "result": {"data": turns[:1], "nextCursor": "more"}},
        {"id": "fork-list-far-8", "result": {"data": turns[1:2], "nextCursor": "lost"}, **cut},
        {"id": "fork-list-far-9", "result": {"data": turns[1:], "nextCursor": "last"}},
        {"id": "fork-list-far-10", "result": {"data": [message("turn-c")], "nextCursor": None}},
    ]
    process.feed = _turn_lines(
        {"id": "fork-read-far-6", "result": read, **cut},
        *pages,
        {"id": "fork-far-11", "result": {"thread": {"id": "child"}}},
    )
    fork(source_session_id="thread-a", operation_id="far", source_native_turn_no=3)
    *listed, forked = (json.loads(line)["params"] for line in process.sent[-5:])
    assert [(page.get("cursor"), page["limit"]) for page in listed] == [
        (None, 100),
        ("more", 100),
        ("more", 50),
        ("last", 50),
    ]
    assert {(page["itemsView"], page["sortDirection"]) for page in listed} == {("summary", "asc")}
    assert forked["lastTurnId"] == "turn-c"

    process.feed = _turn_lines(
        {"id": "fork-read-none-12", "result": read, **cut},
        *(
            {**page, "id": f"fork-list-none-{number}"}
            for number, page in enumerate(pages, start=13)
        ),
    )
    with pytest.raises(DriverError, match="4 of 3"):
        fork(source_session_id="thread-a", operation_id="none", source_native_turn_no=4)


def test_codex_gives_a_fork_up_whose_turn_is_not_found_in_time(tmp_path, monkeypatch):
    """The control plane stops waiting after 180 s, and the listing holds the chat until its end."""
    process, turn = _codex_turn(tmp_path)
    ended = {"turn": {"id": "turn-a", "status": "completed"}}
    process.feed.extend(_turn_lines({"method": "turn/completed", "params": ended}))
    turn.wait()
    clock = iter(range(0, 1000, 40))
    time = SimpleNamespace(monotonic=lambda: float(next(clock)))
    monkeypatch.setattr("cloud_agent_host.runtimes.codex.session.time", time)
    read = {"thread": {"id": "thread-a", "turns": []}}
    page = {"data": [{"id": "turn-a", "items": [{"type": "userMessage"}]}]}
    process.feed = _turn_lines(
        {"id": "fork-read-far-4", "result": read, SHORTENED: True, LISTS_CUT: True},
        *(
            {"id": f"fork-list-far-{number}", "result": {**page, "nextCursor": f"{number}"}}
            for number in range(5, 30)
        ),
    )
    with pytest.raises(ForkPointTooFar, match="too long to fork"):
        turn._session.fork_native(
            source_session_id="thread-a", operation_id="far", source_native_turn_no=99
        )
    assert sum("thread/turns/list" in line for line in process.sent) == 2


def test_codex_starts_a_thread_with_the_owners_model_and_no_sandbox_of_its_own(tmp_path):
    process = _LiveProcess()
    context, _spawned = _protocol_context(process, tmp_path)
    process.feed = _turn_lines(
        {"id": "initialize-1", "result": {"userAgent": "codex"}},
        {"id": "thread-2", "result": {"thread": {"id": "thread-a"}}},
    )
    session = driver_for(CodexRuntime()).launch_live(context)
    session.ensure_started(model="glm-5.1", reasoning_effort=None)

    sent = [json.loads(line) for line in process.sent]
    start = next(line for line in sent if line.get("method") == "thread/start")
    assert start["params"]["sandbox"] == "danger-full-access"
    assert start["params"]["model"] == "glm-5.1"
    assert start["params"]["modelProvider"] == "hybridinference"
    # The rollout history the fork, clone and path rewrites read; 0.174.0
    # would otherwise make a new thread paginated.
    assert start["params"]["historyMode"] == "legacy"


@pytest.mark.parametrize(
    ("length", "config", "resumed"),
    [
        (65_536, {"model_context_window": 65_536}, "thread-a"),
        (16_000, {"model_context_window": 16_000}, None),
        # Codex uses that much of a model it does not know at most, and more of some it knows.
        (272_000, None, None),
        # Codex's own instructions would nearly fill it.
        (8_192, None, None),
        (None, None, None),
    ],
)
def test_codex_is_told_a_window_smaller_than_the_one_it_assumes(tmp_path, length, config, resumed):
    process = _LiveProcess()
    context, _spawned = _protocol_context(process, tmp_path)
    context = replace(context, model_context_length=length)
    process.feed = _turn_lines(
        {"id": "initialize-1", "result": {"userAgent": "codex"}},
        {"id": "thread-2", "result": {"thread": {"id": "thread-a"}}},
    )
    driver = driver_for(CodexRuntime())
    session = (
        driver.launch_resident_live(context, session_id=resumed)
        if resumed
        else driver.launch_live(context)
    )
    session.ensure_started(model="glm-5.1", reasoning_effort=None)

    opened = json.loads(process.sent[-1])
    assert opened["method"] == ("thread/resume" if resumed else "thread/start")
    assert opened["params"].get("config") == config


def test_codex_resumes_its_thread_by_id_and_runs_the_next_turn_on_it(tmp_path):
    """A resumed session asks the app-server for its thread by id, then runs turns on it."""
    process = _LiveProcess()
    context, _spawned = _protocol_context(process, tmp_path)
    process.feed = _turn_lines(
        {"id": "initialize-1", "result": {"userAgent": "codex"}},
        {"id": "thread-2", "result": {"thread": {"id": "thread-prev"}}},
    )
    session = driver_for(CodexRuntime()).launch_resident_live(context, session_id="thread-prev")
    session.ensure_started(model="gpt", reasoning_effort=None)
    process.feed = _turn_lines({"id": "turn-3", "result": {"turn": {"id": "turn-a"}}})
    session.start_turn(TurnInput(prompt="go on", model="gpt"))

    sent = [json.loads(line) for line in process.sent]
    assert [line.get("method") for line in sent] == [
        "initialize",
        "initialized",
        "thread/resume",
        "turn/start",
    ]
    assert sent[2]["params"]["threadId"] == "thread-prev"
    assert sent[3]["params"]["threadId"] == "thread-prev"


def test_codex_refuses_a_resume_answered_with_another_thread(tmp_path):
    """A different thread has none of this conversation; it is refused, not adopted."""
    process = _LiveProcess()
    context, _spawned = _protocol_context(process, tmp_path)
    process.feed = _turn_lines(
        {"id": "initialize-1", "result": {"userAgent": "codex"}},
        {"id": "thread-2", "result": {"thread": {"id": "thread-other"}}},
    )
    session = driver_for(CodexRuntime()).launch_resident_live(context, session_id="thread-prev")

    with pytest.raises(NativeSessionGone, match="no longer has this chat's session"):
        session.ensure_started(model="gpt", reasoning_effort=None)
    assert session.runtime.session_id is None


#: How Codex 0.174.0 begins every refusal of a file it found.
_UNREADABLE = (
    "failed to read thread: thread-store internal error: failed to read session metadata /a/x.jsonl"
)


def test_codex_gives_a_chat_up_only_when_its_thread_is_gone(tmp_path):
    messages = {
        "failed to resolve rollout path `/agent-state/x.jsonl`: file does not exist": True,
        "no rollout found for thread id thread-prev": True,
        f"{_UNREADABLE}: rollout at /a/x.jsonl is empty": True,
        f"{_UNREADABLE}: rollout at /a/x.jsonl does not start with session metadata": True,
        f"{_UNREADABLE}: stream did not contain valid UTF-8": True,
        f"{_UNREADABLE}: Permission denied (os error 13)": False,
        "failed to read rollout: permission denied": False,
    }
    given_up = {}
    for message in messages:
        process = _LiveProcess()
        context, _spawned = _protocol_context(process, tmp_path)
        process.feed = _turn_lines(
            {"id": "initialize-1", "result": {"userAgent": "codex"}},
            {"id": "thread-2", "error": {"code": -32600, "message": message}},
        )
        session = driver_for(CodexRuntime()).launch_resident_live(context, session_id="thread-prev")
        with pytest.raises(DriverError) as refused:
            session.ensure_started(model="gpt", reasoning_effort=None)
        given_up[message] = isinstance(refused.value, NativeSessionGone)
    assert given_up == messages


@pytest.mark.parametrize("runtime", [OpencodeRuntime, KiloRuntime])
@pytest.mark.parametrize(
    ("missing", "gone"),
    [
        ("GET /session/ses_prev returned 404", True),
        ("GET /session/ses_prev returned 500", False),
        ("GET /config returned 404", False),
    ],
)
def test_an_http_agent_gives_a_chat_up_only_when_its_session_is_gone(
    tmp_path, runtime, missing, gone
):
    process = _LiveProcess()
    context, _spawned = _protocol_context(process, tmp_path)
    process.feed = _turn_lines({"bridge": "fatal", "detail": f"{missing}: Not found"})
    session = driver_for(runtime()).launch_resident_live(context, session_id="ses_prev")

    with pytest.raises(DriverError) as refused:
        session.ensure_started(model="gpt", reasoning_effort=None)
    assert isinstance(refused.value, NativeSessionGone) is gone


@pytest.mark.parametrize(
    ("said", "gone"),
    [("No session found matching 'prev'", True), ("cannot read models.json", False)],
)
def test_pi_gives_a_chat_up_only_when_its_session_is_gone(tmp_path, monkeypatch, said, gone):
    process = _LiveProcess()
    context, _spawned = _protocol_context(process, tmp_path)
    session = driver_for(PiRuntime()).launch_resident_live(context, session_id="prev")
    monkeypatch.setattr(
        session,
        "_command",
        Mock(side_effect=DriverError(f"resident process exited unexpectedly (1): {said}")),
    )

    with pytest.raises(DriverError) as refused:
        session.ensure_started(model="m", reasoning_effort=None)
    assert isinstance(refused.value, NativeSessionGone) is gone


def test_claude_that_finds_no_conversation_gives_the_chat_up(tmp_path):
    process = _LiveProcess()
    context, _ = _live(process, tmp_path)
    session = driver_for(ClaudeCodeRuntime()).launch_resident_live(context, session_id="prev")
    process.feed = _turn_lines(
        {
            "type": "result",
            "subtype": "error_during_execution",
            "is_error": True,
            "session_id": "prev",
            "errors": ["No conversation found with session ID: prev"],
        }
    )
    turn = session.start_turn(TurnInput(prompt="Go on", model="deepseek-v4-flash"))
    with pytest.raises(NativeSessionGone, match="Start a new task"):
        list(turn.lines())


def test_codex_mutable_tool_updates_emit_one_tool_use(tmp_path):
    process, turn = _codex_turn(tmp_path)
    tool_item = {
        "type": "commandExecution",
        "id": "tool-a",
        "command": "pytest",
    }
    process.feed = _turn_lines(
        {"method": "item/started", "params": {"item": tool_item}},
        {"method": "item/updated", "params": {"item": tool_item}},
        {
            "method": "item/completed",
            "params": {"item": {**tool_item, "exitCode": 0, "aggregatedOutput": "ok"}},
        },
        {
            "method": "turn/completed",
            "params": {"turn": {"id": "turn-a", "status": "completed"}},
        },
    )

    kinds = [event.event_type for event in turn.iter_events()]

    assert kinds.count("tool_use") == 1
    assert kinds.count("tool_result") == 1


def test_codex_subagent_thread_events_belong_to_the_call_that_spawned_it(tmp_path):
    """The pinned 0.145.0 app-server sends a subagent thread's notifications too."""
    process = _LiveProcess()
    context, _spawned = _protocol_context(process, tmp_path)
    process.feed = _turn_lines(
        {"id": "initialize-1", "result": {"userAgent": "codex"}},
        {"id": "thread-2", "result": {"thread": {"id": "thread-a"}}},
    )
    session = driver_for(CodexRuntime()).launch_live(context)
    session.ensure_started(model="gpt", reasoning_effort=None)
    process.feed = _turn_lines({"id": "turn-3", "result": {"turn": {"id": "turn-a"}}})
    turn = session.start_turn(TurnInput(prompt="delegate", model="gpt"))

    def on(thread, method, item=None, **params):
        return {
            "method": method,
            "params": {"threadId": thread, **({"item": item} if item else {}), **params},
        }

    spawn = {"type": "collabAgentToolCall", "id": "call-spawn", "tool": "spawnAgent"}
    command = {"type": "commandExecution", "id": "child-cmd", "command": "ls"}
    process.feed = _turn_lines(
        on("thread-a", "item/started", {**spawn, "receiverThreadIds": []}),
        on("child-t", "thread/status/changed", status={"type": "active"}),
        on("thread-a", "item/completed", {**spawn, "receiverThreadIds": ["child-t"]}),
        on("child-t", "item/agentMessage/delta", itemId="child-msg", delta="CHILD-"),
        on(
            "child-t",
            "item/completed",
            {"type": "agentMessage", "id": "child-msg", "text": "CHILD"},
        ),
        on("child-t", "item/completed", {"type": "reasoning", "id": "child-r", "summary": ["hm"]}),
        on("child-t", "item/started", command),
        on("child-t", "item/completed", {**command, "exitCode": 0, "aggregatedOutput": "a"}),
        on("child-t", "error", error={"message": "the child's request failed"}),
        on("child-t", "turn/completed", turn={"id": "turn-child", "status": "completed"}),
        on("thread-a", "item/completed", {"type": "agentMessage", "id": "main", "text": "DONE"}),
        on("thread-a", "turn/completed", turn={"id": "turn-a", "status": "completed"}),
    )
    events = [event for event in turn.iter_events() if event.event_type not in FLOOR_EVENT_TYPES]
    owner = {"agent_thread_id": "child-t", "parent_tool_use_id": "call-spawn"}

    def owned(event):
        return {key: event.payload[key] for key in owner if key in event.payload}

    assert turn.wait().final_output == "DONE"
    messages = [event for event in events if event.event_type == "message"]
    assert [(event.payload["text"], owned(event)) for event in messages] == [
        ("CHILD", owner),
        ("DONE", {}),
    ]
    assert "preview_id" not in messages[0].payload
    assert not any(event.payload.get("protocol") == "reply-preview" for event in events)
    for kind in ("thinking", "tool_use", "tool_result"):
        assert [owned(event) for event in events if event.event_type == kind] == [owner]
    assert [event.event_type for event in events].count("error") == 0
    results = [event for event in events if event.payload.get("phase") == "result"]
    assert [owned(event) for event in results] == [owner, {}]
    # Before the spawn named the thread, only the thread itself is known.
    early = next(
        event
        for event in events
        if event.event_type == "raw"
        and event.payload["notification"]["method"] == "thread/status/changed"
    )
    assert owned(early) == {"agent_thread_id": "child-t"}


def test_pi_rpc_two_turns_and_native_abort(tmp_path):
    process = PiProcess()
    context, spawned = _protocol_context(process, tmp_path)
    session = driver_for(PiRuntime()).launch_live(context)
    session.ensure_started(model="m", reasoning_effort=None)

    turn = session.start_turn(TurnInput(prompt="hello", model="m"))
    prompt_id = process.sent_of("prompt")[-1]["id"]
    process.feed = _turn_lines(
        {"id": prompt_id, "type": "response", "command": "prompt", "success": True},
        {
            "type": "message_update",
            "assistantMessageEvent": {"type": "text_end", "content": "pi says hi"},
        },
        {"type": "agent_end", "messages": []},
    )
    assert turn.wait().final_output == "pi says hi"

    process.feed = _turn_lines()
    interrupted = session.start_turn(TurnInput(prompt="long", model="m"))
    prompt_id = process.sent_of("prompt")[-1]["id"]
    process.feed = _turn_lines(
        {"id": prompt_id, "type": "response", "command": "prompt", "success": True},
        {"type": "agent_start"},
    )
    interrupted.interrupt()
    assert len(process.sent_of("abort")) == 1
    process.feed = _turn_lines({"type": "agent_end", "messages": []})
    assert interrupted.wait().status == "cancelled"
    assert not process.killed
    argv, _env = spawned[0]
    assert argv[argv.index("--mode") + 1] == "rpc"
    assert "-p" not in argv


def test_pi_rpc_turn_starts_with_an_init_naming_its_session(tmp_path):
    """RPC mode prints no ``session`` line: pi's taking the prompt is the turn's start.

    It names the native session and reports no harness, since pi sends none.
    """
    process = PiProcess()
    context, _spawned = _protocol_context(process, tmp_path)
    session = driver_for(PiRuntime()).launch_live(context)
    turn = session.start_turn(TurnInput(prompt="hello", model="m"))
    prompt_id = process.sent_of("prompt")[-1]["id"]
    process.feed = _turn_lines(
        {"id": prompt_id, "type": "response", "command": "prompt", "success": True},
        {"type": "agent_end", "messages": []},
    )
    events = list(turn.iter_events())

    inits = [event for event in events if event.payload.get("phase") == "init"]
    assert [(event.event_type, event.payload) for event in inits] == [
        ("lifecycle", {"phase": "init", "session_id": "pi-a"})
    ]
    assert not [event for event in events if event.event_type == "raw"]


def _codex_turn(tmp_path):
    process = _LiveProcess()
    context, _spawned = _protocol_context(process, tmp_path)
    process.feed = _turn_lines(
        {"id": "initialize-1", "result": {"userAgent": "codex"}},
        {"id": "thread-2", "result": {"thread": {"id": "thread-a"}}},
    )
    session = driver_for(CodexRuntime()).launch_live(context)
    session.ensure_started(model="gpt", reasoning_effort=None)
    process.feed = _turn_lines({"id": "turn-3", "result": {"turn": {"id": "turn-a"}}})
    return process, session.start_turn(TurnInput(prompt="read", model="gpt"))


def test_codex_asks_for_no_history_when_it_resumes(tmp_path):
    """The answer holds the chat's messages on one line, which has a limit."""
    process = _LiveProcess()
    context, _spawned = _protocol_context(process, tmp_path)
    process.feed = _turn_lines(
        {"id": "initialize-1", "result": {"userAgent": "codex"}},
        {"id": "thread-2", "result": {"thread": {"id": "thread-a", "turns": []}}},
    )
    session = driver_for(CodexRuntime()).launch_resident_live(context, session_id="thread-a")
    session.ensure_started(model="gpt", reasoning_effort=None)
    [resume] = [
        sent for line in process.sent if (sent := json.loads(line)).get("method") == "thread/resume"
    ]
    assert resume["params"]["excludeTurns"] is True


def test_codex_reports_the_error_that_fails_its_turn(tmp_path):
    """Staging's 2026-09-27 turn: five retried 403s, then the final one."""
    process, turn = _codex_turn(tmp_path)
    refused = (
        "unexpected status 403 Forbidden: This account has no active API key, so its "
        "spending limit cannot be applied."
    )
    retried = {
        "message": "Reconnecting... 1/5",
        "codexErrorInfo": {"responseStreamDisconnected": {"httpStatusCode": 403}},
        "additionalDetails": f"{refused}, url: http://agent-gateway:8080/v1/responses",
    }
    final = {
        "message": f"{refused}, url: http://agent-gateway:8080/v1/responses, request id: r-1",
        "codexErrorInfo": "other",
        "additionalDetails": None,
    }
    process.feed = _turn_lines(
        {"method": "configWarning", "params": {"summary": "Codex's Linux sandbox uses bubblewrap"}},
        {"method": "error", "params": {"error": retried, "willRetry": True, "turnId": "turn-a"}},
        {"method": "error", "params": {"error": final, "willRetry": False, "turnId": "turn-a"}},
        {
            "method": "turn/completed",
            "params": {"turn": {"id": "turn-a", "status": "failed", "error": final}},
        },
    )
    events = list(turn.iter_events())

    errors = [event.payload for event in events if event.event_type == "error"]
    # A retried error is not the turn's; the gateway relay address is dropped
    # from the text and kept, with the rest, in the error Codex sent.
    assert errors == [{"text": refused, "error": final}]
    assert turn.wait().status == "failed"


def test_codex_reports_what_an_mcp_call_returned_as_readable_text(tmp_path):
    """An MCP call's item carries its result as an object, and its error as one."""
    process, turn = _codex_turn(tmp_path)
    returned = {
        "content": [{"type": "text", "text": "Issue #7: the build fails"}],
        "structuredContent": None,
    }

    def call(call_id: str, status: str, **outcome: object) -> dict:
        item = {
            "type": "mcpToolCall",
            "id": call_id,
            "server": "session",
            "tool": "github__get_issue",
            "status": status,
            "arguments": {"number": 7},
            **outcome,
        }
        return {"method": "item/completed", "params": {"item": item}}

    process.feed = _turn_lines(
        call("mcp-1", "completed", result=returned, error=None),
        call("mcp-2", "failed", result=None, error={"message": "issue 8 does not exist"}),
        {"method": "turn/completed", "params": {"turn": {"id": "turn-a", "status": "completed"}}},
    )
    results = [event.payload for event in turn.iter_events() if event.event_type == "tool_result"]

    assert [result["tool_use_id"] for result in results] == ["mcp-1", "mcp-2"]
    assert json.loads(results[0]["content"]) == returned
    assert results[0]["is_error"] is False
    assert results[1]["content"] == "issue 8 does not exist"
    assert results[1]["is_error"] is True


def test_a_codex_json_rpc_error_reads_as_its_message(tmp_path):
    process, turn = _codex_turn(tmp_path)
    error = {"code": -32600, "message": "turn is not active"}
    process.feed = _turn_lines(
        {"id": "late-1", "error": error},
        {"method": "turn/completed", "params": {"turn": {"id": "turn-a", "status": "failed"}}},
    )
    events = list(turn.iter_events())

    assert [e.payload for e in events if e.event_type == "error"] == [
        {"text": "turn is not active", "error": error}
    ]


def test_pi_reports_a_prompt_it_refused_before_running(tmp_path):
    process = PiProcess()
    context, _spawned = _protocol_context(process, tmp_path)
    session = driver_for(PiRuntime()).launch_live(context)
    session.ensure_started(model="m", reasoning_effort=None)
    turn = session.start_turn(TurnInput(prompt="hello", model="m"))
    prompt_id = process.sent_of("prompt")[-1]["id"]
    # pi 0.73.1 answers a prompt this way only when it fails before preflight.
    process.feed = _turn_lines(
        {
            "id": prompt_id,
            "type": "response",
            "command": "prompt",
            "success": False,
            "error": "No API key found for freeinference",
        }
    )
    events = list(turn.iter_events())

    assert [e.payload for e in events if e.event_type == "error"] == [
        {"text": "No API key found for freeinference"}
    ]
    assert turn.wait().status == "failed"


def _pi_turn(tmp_path):
    process = PiProcess()
    context, _spawned = _protocol_context(process, tmp_path)
    session = driver_for(PiRuntime()).launch_live(context)
    session.ensure_started(model="m", reasoning_effort=None)
    turn = session.start_turn(TurnInput(prompt="hello", model="m"))
    prompt_id = process.sent_of("prompt")[-1]["id"]
    return process, turn, prompt_id


def test_pi_rpc_turn_outlasts_a_run_pi_retries(tmp_path):
    """pi 1.2.0 on two 500s: the turn is the run that answered, not the first."""
    process, turn, prompt_id = _pi_turn(tmp_path)
    failed = {"role": "assistant", "stopReason": "error", "errorMessage": "500: transient"}
    process.feed = _turn_lines(
        {"id": prompt_id, "type": "response", "command": "prompt", "success": True},
        {"type": "agent_end", "messages": [failed], "willRetry": True},
        {
            "type": "auto_retry_start",
            "attempt": 1,
            "maxAttempts": 3,
            "delayMs": 2000,
            "errorMessage": "500: transient",
        },
        {"type": "agent_start"},
        {
            "type": "message_update",
            "assistantMessageEvent": {"type": "text_end", "contentIndex": 0, "content": "after"},
        },
        {
            "type": "message_end",
            "message": {"role": "assistant", "responseId": "chatcmpl-3", "usage": {"input": 1}},
        },
        {"type": "auto_retry_end", "attempt": 1, "success": True},
        {
            "type": "agent_end",
            "messages": [{"role": "assistant", "stopReason": "stop"}],
            "willRetry": False,
        },
    )
    events = list(turn.iter_events())

    assert not [event for event in events if event.event_type == "error"]
    [message] = [event for event in events if event.event_type == "message"]
    # Held for the response id its message_end names, then released there.
    assert message.payload["usage_id"] == "chatcmpl-3"
    result = turn.wait()
    assert (result.status, result.final_output) == ("completed", "after")


def test_pi_rpc_turn_fails_with_the_run_pi_stops_retrying(tmp_path):
    process, turn, prompt_id = _pi_turn(tmp_path)
    failed = {"role": "assistant", "stopReason": "error", "errorMessage": "500: always"}
    process.feed = _turn_lines(
        {"id": prompt_id, "type": "response", "command": "prompt", "success": True},
        {"type": "agent_end", "messages": [failed], "willRetry": True},
        {"type": "agent_end", "messages": [failed], "willRetry": False},
    )
    events = list(turn.iter_events())

    assert [event.payload for event in events if event.event_type == "error"] == [
        {"text": "500: always"}
    ]
    assert turn.wait().status == "failed"


def test_pi_records_the_server_an_mcp_call_went_to(tmp_path):
    """pi's bridge registers a relay tool as ``session__<alias>__<tool>``."""
    process, turn, prompt_id = _pi_turn(tmp_path)
    arguments = {"description": "Review", "prompt": "Review this change."}

    def call(call_id: str, name: str, arguments: dict) -> dict:
        return {
            "type": "message_update",
            "message": {"role": "assistant", "content": []},
            "assistantMessageEvent": {
                "type": "toolcall_end",
                "contentIndex": 0,
                "toolCall": {
                    "type": "toolCall",
                    "id": call_id,
                    "name": name,
                    "arguments": arguments,
                },
            },
        }

    process.feed = _turn_lines(
        {"id": prompt_id, "type": "response", "command": "prompt", "success": True},
        call("mcp-1", "session__review__task", arguments),
        call("bash-1", "bash", {"command": "ls"}),
        {"type": "agent_end", "messages": []},
    )
    calls = [event.payload for event in turn.iter_events() if event.event_type == "tool_use"]

    assert calls == [
        {
            "name": "session__review__task",
            "id": "mcp-1",
            "input": arguments,
            "mcp_server": "session",
        },
        {"name": "bash", "id": "bash-1", "input": {"command": "ls"}},
    ]


@pytest.mark.parametrize("runtime", [OpencodeRuntime])
def test_http_runtimes_record_the_server_an_mcp_call_went_to(tmp_path, runtime):
    """OpenCode and Kilo name a relay tool ``session_<alias>__<tool>``."""
    process = _LiveProcess()
    context, _spawned = _protocol_context(process, tmp_path)
    process.feed = _turn_lines({"bridge": "ready", "session_id": "ses-a"})
    session = driver_for(runtime()).launch_live(context)
    session.ensure_started(model="m", reasoning_effort=None)
    turn = session.start_turn(TurnInput(prompt="hello", model="m"))
    turn_id = json.loads(process.sent[-1])["id"]
    arguments = {"description": "Review", "prompt": "Review this change."}

    def tool(call_id: str, name: str) -> dict:
        part = {
            "id": f"part-{call_id}",
            "callID": call_id,
            "type": "tool",
            "tool": name,
            "state": {"status": "running", "input": arguments},
        }
        return {
            "bridge": "event",
            "turn_id": turn_id,
            "event": {"type": "message.part.updated", "properties": {"part": part}},
        }

    process.feed = _turn_lines(
        tool("mcp-1", "session_review__task"),
        tool("task-1", "task"),
        {"bridge": "settled", "turn_id": turn_id, "status": "completed"},
    )
    calls = [event.payload for event in turn.iter_events() if event.event_type == "tool_use"]

    assert calls == [
        {
            "name": "session_review__task",
            "id": "mcp-1",
            "input": arguments,
            "mcp_server": "session",
        },
        {"name": "task", "id": "task-1", "input": arguments},
    ]


def test_pi_rpc_forks_before_the_next_native_prompt(tmp_path):
    process = PiProcess()
    context, _spawned = _protocol_context(process, tmp_path)
    session = driver_for(PiRuntime()).launch_live(context)
    session.ensure_started(model="m", reasoning_effort=None)
    process.state["sessionId"] = "pi-child"
    process.feed = _turn_lines(
        {
            "id": "fork-list-op-2",
            "type": "response",
            "command": "get_fork_messages",
            "success": True,
            "data": {
                "messages": [
                    {"entryId": "user-one", "text": "one"},
                    {"entryId": "user-two", "text": "two"},
                ]
            },
        },
        {
            "id": "fork-op-3",
            "type": "response",
            "command": "fork",
            "success": True,
            "data": {"text": "two", "cancelled": False},
        },
    )

    assert (
        session.fork_native(
            source_session_id="pi-a",
            operation_id="op",
            source_native_turn_no=1,
        )
        == "pi-child"
    )
    sent = [json.loads(line) for line in process.sent]
    assert sent[-2] == {"id": "fork-op-3", "type": "fork", "entryId": "user-two"}


def test_the_bridge_tells_that_it_has_the_chat_summarized(tmp_path):
    process = _LiveProcess()
    context, _spawned = _protocol_context(process, tmp_path)
    process.feed = _turn_lines({"bridge": "ready", "session_id": "ses-a"})
    session = driver_for(OpencodeRuntime()).launch_live(context)
    session.ensure_started(model="m", reasoning_effort=None)
    turn = session.start_turn(TurnInput(prompt="hello", model="m", reasoning_effort=None))
    turn_id = json.loads(process.sent[-1])["id"]
    process.feed = _turn_lines(
        {"bridge": "summarizing", "turn_id": "an earlier turn"},
        {"bridge": "summarizing", "turn_id": turn_id},
        {"bridge": "settled", "turn_id": turn_id, "status": "completed"},
    )

    phases = [event.payload for event in turn.iter_events()]
    told = [payload for payload in phases if payload.get("phase") == "compaction_start"]
    assert told == [{"phase": "compaction_start", "compaction": {"trigger": "overflow"}}]


@pytest.mark.parametrize(
    ("runtime", "runtime_name"),
    [(OpencodeRuntime, "opencode")],
)
def test_http_server_bridge_two_turns_and_native_fork(tmp_path, runtime, runtime_name):
    process = _LiveProcess()
    context, spawned = _protocol_context(process, tmp_path)
    process.feed = _turn_lines({"bridge": "ready", "runtime": runtime_name, "session_id": "ses-a"})
    session = driver_for(runtime()).launch_live(context)
    assert isinstance(session, HttpAgentLiveSession)
    session.ensure_started(model="m", reasoning_effort="high")

    turn = session.start_turn(TurnInput(prompt="hello", model="m", reasoning_effort="high"))
    turn_id = json.loads(process.sent[-1])["id"]
    process.feed = _turn_lines(
        {
            "bridge": "event",
            "turn_id": turn_id,
            "event": {
                "type": "message.updated",
                "properties": {
                    "info": {"id": "assistant-1", "sessionID": "ses-a", "role": "assistant"}
                },
            },
        },
        {
            "bridge": "event",
            "turn_id": turn_id,
            "event": {
                "type": "message.part.updated",
                "properties": {
                    "part": {
                        "id": "part-1",
                        "messageID": "assistant-1",
                        "sessionID": "ses-a",
                        "type": "text",
                        "text": "server answer",
                    }
                },
            },
        },
        {"bridge": "settled", "turn_id": turn_id, "status": "completed"},
    )
    assert turn.wait().final_output == "server answer"

    process.feed = _turn_lines(
        {
            "bridge": "fork_result",
            "id": "fork-op-2",
            "source_session_id": "ses-a",
            "session_id": "ses-child",
        }
    )
    assert (
        session.fork_native(
            source_session_id="ses-a",
            operation_id="op",
            source_native_turn_no=1,
            numbered=NumberedTurns(2, 0, 1),
        )
        == "ses-child"
    )
    assert len(spawned) == 1
    argv, env = spawned[0]
    assert argv == ["http-agent-live-bridge", runtime_name]
    assert env["AGENT_LIVE_WORKDIR"] == "/w"
    sent = json.loads(process.sent[-1])
    assert (sent["source_native_turn_no"], sent["latest_native_turn_no"]) == (1, 2)
    assert (sent["interrupted_to"], sent["interrupted_after"]) == (0, 1)

    process.feed = _turn_lines(
        {
            "bridge": "command_error",
            "id": "fork-again-3",
            "detail": "native history holds 1 prompts for 2 turns",
            "fork_point_unknown": True,
        }
    )
    with pytest.raises(ForkPointUnknown, match="does not match the chat"):
        session.fork_native(
            source_session_id="ses-a", operation_id="again", source_native_turn_no=1
        )


def test_codex_previews_its_answer_in_batches_under_the_item_id(tmp_path):
    process, turn = _codex_turn(tmp_path)
    words = ["Hel", "lo ", "the", "re."]
    process.feed = _turn_lines(
        *(
            {"method": "item/agentMessage/delta", "params": {"itemId": "m", "delta": word}}
            for word in words
        ),
        {
            "method": "item/completed",
            "params": {"item": {"type": "agentMessage", "id": "m", "text": "Hello there."}},
        },
        {"method": "turn/completed", "params": {"turn": {"id": "turn-a", "status": "completed"}}},
    )
    events = list(turn.iter_events())
    pieces = [event.payload for event in events if event.payload.get("protocol") == "reply-preview"]
    # The first piece goes out at once; later ones are gathered, so a burst of
    # deltas is fewer stored rows, and whatever was shown is the answer's start.
    assert pieces[0] == {"protocol": "reply-preview", "preview_id": "m", "delta": "Hel"}
    assert len(pieces) < len(words)
    assert "Hello there.".startswith("".join(piece["delta"] for piece in pieces))
    answer = next(event for event in events if event.event_type == "message")
    assert answer.payload["preview_id"] == "m"


def test_codex_trajectory_keeps_native_identity_and_structured_streams(tmp_path):
    process, turn = _codex_turn(tmp_path)
    delta = {"method": "item/agentMessage/delta", "params": {"itemId": "m", "delta": "x" * 5000}}
    process.feed = _turn_lines(
        {
            "method": "item/started",
            "params": {"item": {"type": "agentMessage", "id": "m", "text": ""}},
        },
        delta,
        {
            "method": "item/completed",
            "params": {"item": {"type": "agentMessage", "id": "m", "text": "Done"}},
        },
        {
            "method": "item/started",
            "params": {"item": {"type": "commandExecution", "id": "c", "command": "ls"}},
        },
        {"method": "turn/completed", "params": {"turn": {"id": "turn-a", "status": "completed"}}},
    )
    events = list(turn.iter_events())
    messages = [event for event in events if event.event_type == "message"]
    assert len(messages) == 1
    assert messages[0].payload == {"text": "Done", "native_item_id": "m", "preview_id": "m"}
    fragments = [event for event in events if event.event_type == "raw"]
    assert len(fragments) == 2
    assert fragments[0].payload["protocol"] == "codex-app-server"
    # The answer's delta is a preview piece of the item the message names,
    # whole rather than a stored notification clipped at 4000 characters.
    assert fragments[1].payload == {
        "protocol": "reply-preview",
        "preview_id": "m",
        "delta": delta["params"]["delta"],
    }
    call = next(event for event in events if event.event_type == "tool_use")
    assert "usage_id" not in call.payload
    assert call.payload["id"] == "c"
    assert turn.wait().final_output == "Done"


@pytest.mark.parametrize("effort", [None, "high"])
def test_a_translated_claude_spawn_binds_its_helper_to_the_turns_level(tmp_path, effort):
    """The template is built at Auto; the spawn tells the helper the turn's level, or nothing."""
    from cloud_agent_host.cli_connection import MessagesViaChatUrl

    process = _LiveProcess()
    context, spawned = _live(process, tmp_path)
    context = replace(context, model_base_url=MessagesViaChatUrl("https://chat.example/v1"))
    session = driver_for(ClaudeCodeRuntime()).launch_live(context)
    process.feed = _turn_lines(_ANSWER, _RESULT)
    session.start_turn(TurnInput(prompt="p", model="m", reasoning_effort=effort)).wait()

    ((argv, env),) = spawned
    assert env["AGENT_COMPAT_CLIENT"] == "anthropic_messages"
    if effort is None:
        assert "AGENT_COMPAT_REASONING_EFFORT" not in env
        assert "--effort" not in argv
    else:
        assert env["AGENT_COMPAT_REASONING_EFFORT"] == "high"
        assert argv[argv.index("--effort") + 1] == "high"


def test_a_direct_claude_spawn_carries_no_helper_level(tmp_path):
    process = _LiveProcess()
    context, spawned = _live(process, tmp_path)
    session = driver_for(ClaudeCodeRuntime()).launch_live(context)
    process.feed = _turn_lines(_ANSWER, _RESULT)
    session.start_turn(TurnInput(prompt="p", model="m", reasoning_effort="max")).wait()
    ((argv, env),) = spawned
    assert argv[argv.index("--effort") + 1] == "max"
    assert not any(name.startswith("AGENT_COMPAT_") for name in env)
