"""Native OpenCode/Kilo events retain message ownership across the bridge."""

import json
import os
import runpy
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from tests.unit.test_live_sessions import _LiveProcess, _protocol_context, _turn_lines

from cloud_agent_host.drivers import TurnInput
from cloud_agent_host.runtimes import TEXT_LIMITS, OpencodeRuntime, cut_once_masked
from cloud_agent_host.runtimes.live import driver_for
from cloud_agent_shared.sandbox_mcp import SANDBOX_TOOLS_LIMIT_S
from cloud_agent_shared.secret_redaction import SecretRedactor

KILO_TOOLS = {"suggest": False, "interactive_terminal": False, "plan_exit": False}


def test_bridge_preserves_nested_message_metadata_only_for_its_session():
    script = Path(__file__).resolve().parents[2] / "deploy/sandbox/http-agent-live-bridge"
    bridge_type = runpy.run_path(str(script))["Bridge"]
    bridge = object.__new__(bridge_type)
    bridge.session_id = "session-a"
    bridge._turn_id = "turn-a"
    bridge._turn_lock = threading.Lock()
    emitted = []
    bridge.emit = emitted.append
    for session_id in ("session-other", "session-a"):
        bridge._event_payload(
            json.dumps(
                {
                    "type": "message.updated",
                    "properties": {
                        "info": {"id": "answer", "sessionID": session_id, "role": "assistant"}
                    },
                }
            )
        )
    assert len(emitted) == 1
    assert emitted[0]["turn_id"] == "turn-a"
    assert emitted[0]["event"]["properties"]["info"]["role"] == "assistant"


def test_bridge_waits_for_the_initial_sse_subscription():
    """A turn cannot start in the gap before live-only events are subscribed."""
    script = Path(__file__).resolve().parents[2] / "deploy/sandbox/http-agent-live-bridge"
    bridge_type = runpy.run_path(str(script))["Bridge"]
    bridge = object.__new__(bridge_type)
    bridge.runtime = "opencode"
    bridge._events_connected = threading.Event()
    bridge._turn_lock = threading.Lock()
    bridge._turn_id = None
    bridge.emit = lambda _value: None

    entered = threading.Event()
    release = threading.Event()
    errors = []

    def events():
        entered.set()
        release.wait()
        bridge._event_payload(json.dumps({"type": "server.connected", "properties": {}}))

    bridge._events = events

    def start_events():
        try:
            bridge._start_event_stream()
        except Exception as exc:  # pragma: no cover - asserted below
            errors.append(exc)

    waiter = threading.Thread(target=start_events)
    waiter.start()
    assert entered.wait(1)
    assert waiter.is_alive()
    release.set()
    waiter.join(1)

    assert not waiter.is_alive()
    assert errors == []


def test_bridge_backs_off_repeated_clean_sse_eof(monkeypatch, capsys):
    """HTTP 200 plus immediate EOF cannot spin or flood bridge diagnostics."""
    script = Path(__file__).resolve().parents[2] / "deploy/sandbox/http-agent-live-bridge"
    namespace = runpy.run_path(str(script))
    bridge = object.__new__(namespace["Bridge"])
    bridge.runtime = "opencode"
    bridge.base_url = "http://127.0.0.1:1"
    bridge._stopping = threading.Event()
    bridge._headers = lambda **_kwargs: {}
    bridge._turn_lock = threading.Lock()
    bridge._turn_id = None
    bridge._events_connected = threading.Event()
    emitted = []
    losses = []
    delays = []
    bridge.emit = emitted.append

    connected = json.dumps({"type": "server.connected", "properties": {}}).encode()

    class ConnectedThenEof:
        def __enter__(self):
            return (b"data: " + connected + b"\n", b"\n")

        def __exit__(self, *_args):
            return False

    def lost(detail):
        losses.append(detail)
        bridge._events_connected.clear()
        if len(losses) == 6:
            bridge._stopping.set()

    bridge._event_stream_lost = lost
    bridge._open = lambda *_args, **_kwargs: ConnectedThenEof()
    monkeypatch.setattr(namespace["time"], "sleep", delays.append)

    bridge._events()

    assert losses == ["closed by server"] * 6
    assert delays == pytest.approx([0.05, 0.1, 0.15, 0.2, 0.25, 0.3])
    assert emitted == []
    diagnostics = capsys.readouterr().err
    assert "event stream reconnect 1: closed by server" in diagnostics
    assert "event stream reconnect 5: closed by server" in diagnostics


def test_bridge_resets_reconnect_backoff_after_sse_heartbeat(monkeypatch, capsys):
    """A live subscription earns a fresh retry budget after its heartbeat."""
    script = Path(__file__).resolve().parents[2] / "deploy/sandbox/http-agent-live-bridge"
    namespace = runpy.run_path(str(script))
    bridge = object.__new__(namespace["Bridge"])
    bridge.runtime = "opencode"
    bridge.base_url = "http://127.0.0.1:1"
    bridge._stopping = threading.Event()
    bridge._headers = lambda **_kwargs: {}
    bridge._turn_lock = threading.Lock()
    bridge._turn_id = None
    bridge._events_connected = threading.Event()
    emitted = []
    losses = []
    delays = []
    bridge.emit = emitted.append

    connected = json.dumps({"type": "server.connected", "properties": {}}).encode()
    responses = iter(
        [
            (b"data: " + connected + b"\n", b"\n"),
            (b"data: " + connected + b"\n", b"\n", b": heartbeat\n", b"\n"),
        ]
    )

    class Response:
        def __init__(self, lines):
            self.lines = lines

        def __enter__(self):
            return self.lines

        def __exit__(self, *_args):
            return False

    def lost(detail):
        losses.append(detail)
        bridge._events_connected.clear()
        if len(losses) == 2:
            bridge._stopping.set()

    bridge._event_stream_lost = lost
    bridge._open = lambda *_args, **_kwargs: Response(next(responses))
    monkeypatch.setattr(namespace["time"], "sleep", delays.append)

    bridge._events()

    assert losses == ["closed by server", "closed by server"]
    assert delays == pytest.approx([0.05, 0.05])
    assert emitted == []
    assert capsys.readouterr().err.count("event stream reconnect 1: closed by server") == 2


@pytest.mark.parametrize(
    ("runtime", "snapshot_policy"),
    [("opencode", {}), ("kilo", {"snapshotInitialization": "wait", "tools": KILO_TOOLS})],
)
def test_bridge_waits_for_fresh_sse_after_idle_disconnect(runtime, snapshot_policy):
    """A later turn cannot enter while the live-only stream reconnects.

    Kilo's prompt has it wait for a slow first snapshot, and offer no tool that waits.
    """
    bridge_type = runpy.run_path(str(BRIDGE_SCRIPT))["Bridge"]
    bridge = object.__new__(bridge_type)
    bridge.runtime = runtime
    bridge.session_id = "session-a"
    bridge.model = "model-a"
    bridge._events_connected = threading.Event()
    bridge._events_connected.set()
    bridge._turn_lock = threading.Lock()
    bridge._turn_id = None
    bridge._turn_saw_busy = False
    bridge._turn_failed = False
    bridge._questions = set()
    bridge._permission_sessions = {"session-a"}
    emitted = []
    requested = []
    bridge.emit = emitted.append
    bridge.request = lambda method, path, payload=None, **_kwargs: requested.append(
        (method, path, payload)
    )

    bridge._event_stream_lost("test disconnect")
    assert not bridge._events_connected.is_set()

    entered = threading.Event()
    errors = []

    def admit_turn():
        entered.set()
        try:
            bridge.command({"id": "turn-a", "type": "turn", "prompt": "hello"})
        except Exception as exc:  # pragma: no cover - asserted below
            errors.append(exc)

    waiter = threading.Thread(target=admit_turn, daemon=True)
    waiter.start()
    assert entered.wait(1)
    assert waiter.is_alive()

    bridge._event_payload(json.dumps({"type": "server.connected", "properties": {}}))
    waiter.join(1)

    assert not waiter.is_alive()
    assert errors == []
    assert requested == [
        (
            "POST",
            "/session/session-a/prompt_async",
            {
                "model": {"providerID": "freeinference", "modelID": "model-a"},
                "parts": [{"type": "text", "text": "hello"}],
                **snapshot_policy,
            },
        )
    ]
    assert emitted[-1] == {"bridge": "turn_accepted", "turn_id": "turn-a"}


def test_bridge_disconnect_during_prompt_admission_aborts_after_acceptance():
    """Loss waits for admission ownership, then terminates that exact turn."""
    script = Path(__file__).resolve().parents[2] / "deploy/sandbox/http-agent-live-bridge"
    bridge_type = runpy.run_path(str(script))["Bridge"]
    bridge = object.__new__(bridge_type)
    bridge.runtime = "opencode"
    bridge.session_id, bridge.model = "session-a", "model-a"

    cleared = threading.Event()

    class ConnectionEvent(threading.Event):
        def clear(self):
            super().clear()
            cleared.set()

    bridge._events_connected = ConnectionEvent()
    bridge._events_connected.set()
    bridge._turn_lock = threading.Lock()
    bridge._turn_id = None
    bridge._turn_saw_busy = bridge._turn_failed = False
    bridge._stopping, bridge._port_reservation = threading.Event(), socket.socket()
    bridge._questions, bridge._permission_sessions = set(), {"session-a"}
    emitted = []
    requested = []
    prompt_entered = threading.Event()
    release_prompt = threading.Event()
    errors = []
    bridge.emit = emitted.append

    def request(method, path, payload=None, **kwargs):
        requested.append((method, path, payload, kwargs))
        if path.endswith("/prompt_async"):
            prompt_entered.set()
            assert release_prompt.wait(1)
        return True

    bridge.request = request

    def admit_turn():
        try:
            bridge.command({"id": "turn-a", "type": "turn", "prompt": "hello"})
        except Exception as exc:  # pragma: no cover - asserted below
            errors.append(exc)

    admission = threading.Thread(target=admit_turn, daemon=True)
    admission.start()
    assert prompt_entered.wait(1)

    loss = threading.Thread(
        target=bridge._event_stream_lost,
        args=("test disconnect",),
        daemon=True,
    )
    loss.start()
    assert cleared.wait(1)
    assert loss.is_alive()

    release_prompt.set()
    admission.join(1)
    loss.join(1)

    assert not admission.is_alive()
    assert not loss.is_alive()
    assert errors == []
    assert [item["bridge"] for item in emitted] == [
        "turn_accepted",
        "diagnostic",
        "settled",
    ]
    assert emitted[1] == {
        "bridge": "diagnostic",
        "turn_id": "turn-a",
        "detail": "event stream lost: test disconnect",
    }
    assert [item[1] for item in requested] == [
        "/session/session-a/prompt_async",
        "/session/session-a/abort",
    ]
    assert requested[-1] == ("POST", "/session/session-a/abort", None, {"timeout": 5})
    # The server is ended, so that the accepted prompt cannot run on.
    settled = {"bridge": "settled", "turn_id": "turn-a", "status": "failed", "retire": True}
    assert emitted[-1] == settled and bridge._stopping.is_set()
    assert not bridge._events_connected.is_set()
    assert bridge._turn_id is None


def test_bridge_abort_drains_old_events_before_replacement_admission():
    """Queued abort cleanup remains owned by the failed turn through native idle."""
    script = Path(__file__).resolve().parents[2] / "deploy/sandbox/http-agent-live-bridge"
    bridge_type = runpy.run_path(str(script))["Bridge"]
    bridge = object.__new__(bridge_type)
    bridge.runtime = "kilo"
    bridge.session_id = "session-a"
    bridge.model = "model-b"
    bridge._events_connected = threading.Event()
    bridge._events_connected.set()
    bridge._turn_lock = threading.Lock()
    bridge._turn_id = "turn-a"
    bridge._turn_saw_busy = True
    bridge._server_answered = True  # It ran a tool.
    bridge._turn_failed = False
    bridge._questions = set()
    bridge._permission_sessions = {"session-a"}
    emitted = []
    requested = []
    errors = []
    abort_entered = threading.Event()
    release_abort = threading.Event()
    replacement_started = threading.Event()
    replacement_done = threading.Event()
    bridge.emit = emitted.append

    def request(method, path, payload=None, **kwargs):
        requested.append((method, path, payload, kwargs))
        if path.endswith("/abort"):
            abort_entered.set()
            assert release_abort.wait(1)
        return True

    bridge.request = request
    failure = threading.Thread(
        target=bridge._fail_active_turn,
        args=("turn-a", "test permission failure"),
        kwargs={"settle_without_idle": False},
        daemon=True,
    )
    failure.start()
    assert abort_entered.wait(1)

    def admit_replacement():
        replacement_started.set()
        try:
            bridge.command({"id": "turn-b-early", "type": "turn", "prompt": "too soon"})
        except Exception as exc:  # pragma: no cover - asserted below
            errors.append(exc)
        finally:
            replacement_done.set()

    replacement = threading.Thread(target=admit_replacement, daemon=True)
    replacement.start()
    assert replacement_started.wait(1)
    assert not replacement_done.wait(0.05)

    release_abort.set()
    failure.join(1)
    replacement.join(1)

    assert not failure.is_alive()
    assert not replacement.is_alive()
    assert len(errors) == 1
    assert "already active" in str(errors[0])
    assert bridge._turn_id == "turn-a"

    bridge._event_payload(
        json.dumps(
            {
                "type": "message.part.updated",
                "properties": {
                    "part": {
                        "id": "old-tool",
                        "sessionID": "session-a",
                        "type": "tool",
                        "tool": "bash",
                        "state": {"status": "error"},
                    }
                },
            }
        )
    )
    bridge._event_payload(
        json.dumps(
            {
                "type": "session.status",
                "properties": {
                    "sessionID": "session-a",
                    "status": {"type": "idle"},
                },
            }
        )
    )

    assert emitted[1]["bridge"] == "event"
    assert emitted[1]["turn_id"] == "turn-a"
    assert emitted[2] == {
        "bridge": "settled",
        "turn_id": "turn-a",
        "status": "failed",
    }

    bridge.command({"id": "turn-b", "type": "turn", "prompt": "next"})

    assert [item["bridge"] for item in emitted] == [
        "diagnostic",
        "event",
        "settled",
        "turn_accepted",
    ]
    assert [item[1] for item in requested] == [
        "/session/session-a/abort",
        "/session/session-a/prompt_async",
    ]
    assert bridge._turn_id == "turn-b"


@pytest.mark.parametrize("runtime", ["opencode", "kilo"])
def test_bridge_auto_approves_only_each_http_harness_active_task_child_permissions(runtime):
    """Both server-mode harnesses must cover the child a Task call starts."""
    script = Path(__file__).resolve().parents[2] / "deploy/sandbox/http-agent-live-bridge"
    bridge_type = runpy.run_path(str(script))["Bridge"]
    bridge = object.__new__(bridge_type)
    bridge.runtime = runtime
    bridge.session_id = "session-a"
    bridge._turn_id = "turn-a"
    bridge._turn_lock = threading.Lock()
    bridge._turn_saw_busy = True
    bridge._turn_failed = False
    bridge._questions = set()
    bridge._permission_sessions = {"session-a"}
    emitted = []
    requested = []
    bridge.emit = emitted.append
    bridge.request = lambda method, path, payload=None, **_kwargs: requested.append(
        (method, path, payload)
    )

    bridge._event_payload(
        json.dumps(
            {
                "type": "message.part.updated",
                "properties": {
                    "part": {
                        "id": "task-part",
                        "sessionID": "session-a",
                        "type": "tool",
                        "tool": "task",
                        "state": {
                            "status": "running",
                            "input": {"subagent_type": "general"},
                            "metadata": {"sessionId": "session-child"},
                        },
                    }
                },
            }
        )
    )
    for request_id, session_id in (
        ("permission-child", "session-child"),
        ("permission-unrelated", "session-unrelated"),
    ):
        bridge._event_payload(
            json.dumps(
                {
                    "type": "permission.asked",
                    "properties": {
                        "id": request_id,
                        "sessionID": session_id,
                        "permission": "bash",
                        "patterns": ["pytest"],
                    },
                }
            )
        )

    assert requested == [
        (
            "POST",
            "/session/session-child/permissions/permission-child",
            {"response": "once"},
        )
    ]
    assert [item["event"]["type"] for item in emitted] == ["message.part.updated"]


def test_bridge_abort_settlement_timeout_fails_closed_and_ignores_stale_turn():
    """Missing native idle is fatal, while an old turn's watchdog is harmless."""
    script = Path(__file__).resolve().parents[2] / "deploy/sandbox/http-agent-live-bridge"
    bridge_type = runpy.run_path(str(script))["Bridge"]
    bridge = object.__new__(bridge_type)
    bridge.session_id = "session-a"
    bridge._events_connected = threading.Event()
    bridge._events_connected.set()
    bridge._turn_lock = threading.Lock()
    bridge._turn_id = "turn-a"
    bridge._turn_saw_busy = True
    bridge._turn_failed = True
    bridge._questions = {"question-a"}
    bridge._permission_sessions = {"session-a", "session-child"}
    emitted = []
    bridge.emit = emitted.append

    bridge._abort_settlement_timeout("turn-a", "permission reply failed")

    assert not bridge._events_connected.is_set()
    assert bridge._turn_id is None
    assert bridge._turn_saw_busy is False
    assert bridge._turn_failed is False
    assert bridge._questions == set()
    assert bridge._permission_sessions == {"session-a"}
    assert emitted == [
        {
            "bridge": "fatal",
            "detail": ("permission reply failed; native idle did not follow abort"),
        }
    ]

    bridge._events_connected.set()
    bridge._turn_id = "turn-b"
    bridge._turn_saw_busy = True
    bridge._turn_failed = False
    bridge._questions = set()
    bridge._permission_sessions = {"session-a"}
    bridge._abort_settlement_timeout("turn-a", "stale watchdog")

    assert bridge._events_connected.is_set()
    assert bridge._turn_id == "turn-b"
    assert emitted[-1]["detail"] == ("permission reply failed; native idle did not follow abort")


@pytest.mark.parametrize("abort_fails", [False, True])
def test_bridge_permission_reply_failure_aborts_instead_of_waiting_forever(
    abort_fails, monkeypatch
):
    """A one-shot permission event cannot leave the native turn pending."""
    script = Path(__file__).resolve().parents[2] / "deploy/sandbox/http-agent-live-bridge"
    namespace = runpy.run_path(str(script))
    monkeypatch.setattr(namespace["time"], "sleep", lambda _seconds: None)  # retry backoff
    bridge_type = namespace["Bridge"]
    bridge_error = namespace["BridgeError"]
    bridge = object.__new__(bridge_type)
    bridge.runtime = "opencode"
    bridge.session_id = "session-a"
    bridge._events_connected = threading.Event()
    bridge._events_connected.set()
    bridge._turn_id = "turn-a"
    bridge._turn_lock = threading.Lock()
    bridge._turn_saw_busy = True
    bridge._turn_failed = False
    bridge._questions = set()
    bridge._permission_sessions = {"session-a"}
    emitted = []
    requested = []
    bridge.emit = emitted.append

    def request(method, path, payload=None, **kwargs):
        requested.append((method, path, payload, kwargs))
        if "/permissions/" in path or (abort_fails and path.endswith("/abort")):
            raise bridge_error("permission reply failed")
        return True

    bridge.request = request
    bridge._event_payload(
        json.dumps(
            {
                "type": "permission.asked",
                "properties": {
                    "id": "permission-root",
                    "sessionID": "session-a",
                    "permission": "bash",
                    "patterns": ["pytest"],
                },
            }
        )
    )

    permission_replies = [item for item in requested if "/permissions/" in item[1]]
    assert len(permission_replies) == 3
    assert requested[-1] == (
        "POST",
        "/session/session-a/abort",
        None,
        {"timeout": 5},
    )
    if abort_fails:
        assert bridge._turn_id is None
        assert not bridge._events_connected.is_set()
        assert emitted[-1]["bridge"] == "fatal"
        return

    assert bridge._turn_id == "turn-a"
    bridge._event_payload(
        json.dumps(
            {
                "type": "message.part.updated",
                "properties": {
                    "part": {
                        "id": "cancelled-tool",
                        "sessionID": "session-a",
                        "type": "tool",
                        "tool": "bash",
                        "state": {"status": "error"},
                    }
                },
            }
        )
    )
    bridge._event_payload(
        json.dumps(
            {
                "type": "session.status",
                "properties": {
                    "sessionID": "session-a",
                    "status": {"type": "idle"},
                },
            }
        )
    )

    assert bridge._turn_id is None
    assert emitted[-2]["turn_id"] == "turn-a"
    assert emitted[-1] == {
        "bridge": "settled",
        "turn_id": "turn-a",
        "status": "failed",
    }


@pytest.mark.parametrize("metadata_first", [True, False])
def test_reply_excludes_user_unknown_and_stale_turn_parts(tmp_path, metadata_first):
    process = _LiveProcess()
    context, _ = _protocol_context(process, tmp_path)
    process.feed = _turn_lines({"bridge": "ready", "session_id": "session-a"})
    session = driver_for(OpencodeRuntime()).launch_live(context)
    session.ensure_started(model="deepseek-v4-flash", reasoning_effort=None)

    for index in range(2):
        turn = session.start_turn(
            TurnInput(prompt=f"user question {index}", model="deepseek-v4-flash")
        )
        turn_id = json.loads(process.sent[-1])["id"]

        def event(kind, properties, owner=turn_id):
            return {
                "bridge": "event",
                "turn_id": owner,
                "event": {"type": kind, "properties": properties},
            }

        def message(message_id, role):
            return event("message.updated", {"info": {"id": message_id, "role": role}})

        def text(part_id, message_id, content, owner=turn_id):
            return event(
                "message.part.updated",
                {"part": {"id": part_id, "messageID": message_id, "type": "text", "text": content}},
                owner,
            )

        metadata = [message("user", "user"), message("answer", "assistant")]
        parts = [
            text("user-part", "user", f"user question {index}"),
            text("unknown-part", "unknown", "unattributed content"),
            text("answer-part", "answer", "partial"),
            text("answer-part", "answer", f"assistant answer {index}"),
            text("stale-part", "answer", "old turn content", "stale-turn"),
        ]
        process.feed = _turn_lines(
            *(metadata + parts if metadata_first else parts + metadata),
            {"bridge": "settled", "turn_id": "stale-turn", "status": "completed"},
            {"bridge": "settled", "turn_id": turn_id, "status": "completed"},
        )
        assert turn.wait().final_output == f"assistant answer {index}"


@pytest.mark.parametrize("runtime", [OpencodeRuntime])
def test_a_task_result_keeps_its_whole_answer_and_other_clipped_results_say_so(tmp_path, runtime):
    """A subagent's answer is its task result; a shortened tool result is marked."""
    process = _LiveProcess()
    context, _ = _protocol_context(process, tmp_path)
    process.feed = _turn_lines({"bridge": "ready", "session_id": "session-a"})
    session = driver_for(runtime()).launch_live(context)
    session.ensure_started(model="deepseek-v4-flash", reasoning_effort=None)
    turn = session.start_turn(TurnInput(prompt="delegate", model="deepseek-v4-flash"))
    turn_id = json.loads(process.sent[-1])["id"]
    # The pinned 1.18.9 (and Kilo) wrap a foreground task's answer this way.
    envelope = (
        '<task id="ses_child" state="completed">\n<task_result>\n'
        + "finding\n" * 1000
        + "</task_result>\n</task>"
    )

    def tool(call_id, name, output):
        return {
            "bridge": "event",
            "turn_id": turn_id,
            "event": {
                "type": "message.part.updated",
                "properties": {
                    "part": {
                        "id": f"part-{call_id}",
                        "callID": call_id,
                        "type": "tool",
                        "tool": name,
                        "state": {"status": "completed", "input": {}, "output": output},
                    }
                },
            },
        }

    process.feed = _turn_lines(
        tool("task-call", "task", envelope),
        tool("bash-call", "bash", "x" * 5000),
        {"bridge": "settled", "turn_id": turn_id, "status": "completed"},
    )
    results = {
        event.payload["tool_use_id"]: event.payload
        for event in turn.iter_events()
        if event.event_type == "tool_result"
    }

    assert results["task-call"]["content"] == envelope
    assert "truncated" not in results["task-call"]
    assert TEXT_LIMITS not in results["task-call"]
    # The runner cuts the rest once it is masked.
    assert results["bash-call"][TEXT_LIMITS] == {"content": 4000}
    shown = cut_once_masked(results["bash-call"], SecretRedactor({}))
    assert shown["content"] == "x" * 4000
    assert shown["truncated"] is True


def test_a_tool_call_is_reported_with_the_input_it_runs_with(tmp_path):
    """The pinned 1.18.9 (and Kilo) open a tool part before its input is known."""
    process = _LiveProcess()
    context, _ = _protocol_context(process, tmp_path)
    process.feed = _turn_lines({"bridge": "ready", "session_id": "session-a"})
    session = driver_for(OpencodeRuntime()).launch_live(context)
    session.ensure_started(model="deepseek-v4-flash", reasoning_effort=None)

    def tool(turn_id, call_id, status, **state):
        return {
            "bridge": "event",
            "turn_id": turn_id,
            "event": {
                "type": "message.part.updated",
                "properties": {
                    "part": {
                        "id": f"part-{call_id}",
                        "callID": call_id,
                        "type": "tool",
                        "tool": "bash",
                        "state": {"status": status, **state},
                    }
                },
            },
        }

    def tool_events(prompt, *lines):
        turn = session.start_turn(TurnInput(prompt=prompt, model="deepseek-v4-flash"))
        turn_id = json.loads(process.sent[-1])["id"]
        process.feed = _turn_lines(
            *(line(turn_id) for line in lines),
            {"bridge": "settled", "turn_id": turn_id, "status": "completed"},
        )
        return [
            (event.event_type, event.payload)
            for event in turn.iter_events()
            if event.event_type in {"tool_use", "tool_result"}
        ]

    command = {"command": "pwd"}
    assert tool_events(
        "where am I",
        lambda turn_id: tool(turn_id, "call-1", "pending", input={}, raw=""),
        lambda turn_id: tool(turn_id, "call-1", "running", input=command, time={"start": 1}),
        lambda turn_id: tool(
            turn_id, "call-1", "running", input=command, title="pwd", time={"start": 1}
        ),
        lambda turn_id: tool(
            turn_id, "call-1", "completed", input=command, output="/w", time={"start": 1, "end": 2}
        ),
    ) == [
        ("tool_use", {"name": "bash", "id": "call-1", "input": command}),
        ("tool_result", {"tool_use_id": "call-1", "is_error": False, "content": "/w"}),
    ]
    assert tool_events(
        "stop",
        lambda turn_id: tool(turn_id, "call-2", "pending", input={}, raw=""),
        lambda turn_id: tool(
            turn_id,
            "call-2",
            "error",
            input={},
            error="Tool execution aborted",
            time={"start": 3, "end": 3},
        ),
    ) == [
        ("tool_use", {"name": "bash", "id": "call-2", "input": {}}),
        (
            "tool_result",
            {"tool_use_id": "call-2", "is_error": True, "content": "Tool execution aborted"},
        ),
    ]


def test_the_answer_is_previewed_and_each_part_completes_in_its_place(tmp_path):
    """The pinned 1.18.9 shape: an empty part, a delta per token, the whole part."""
    process = _LiveProcess()
    context, _ = _protocol_context(process, tmp_path)
    process.feed = _turn_lines({"bridge": "ready", "session_id": "session-a"})
    session = driver_for(OpencodeRuntime()).launch_live(context)
    session.ensure_started(model="deepseek-v4-flash", reasoning_effort=None)
    turn = session.start_turn(TurnInput(prompt="look", model="deepseek-v4-flash"))
    turn_id = json.loads(process.sent[-1])["id"]

    def event(kind, properties):
        return {
            "bridge": "event",
            "turn_id": turn_id,
            "event": {"type": kind, "properties": properties},
        }

    def message(message_id, role):
        return event("message.updated", {"info": {"id": message_id, "role": role}})

    def part(part_id, message_id, kind, text, **extra):
        return event(
            "message.part.updated",
            {"part": {"id": part_id, "messageID": message_id, "type": kind, "text": text, **extra}},
        )

    def delta(part_id, message_id, text):
        return event(
            "message.part.delta",
            {"messageID": message_id, "partID": part_id, "field": "text", "delta": text},
        )

    def tool(status):
        return event(
            "message.part.updated",
            {
                "part": {
                    "id": "tool-part",
                    "callID": "call-1",
                    "type": "tool",
                    "tool": "bash",
                    "state": {"status": status, "input": {"command": "pwd"}, "output": "/w"},
                }
            },
        )

    process.feed = _turn_lines(
        message("user", "user"),
        part("user-part", "user", "text", "look"),
        message("answer", "assistant"),
        part("thought", "answer", "reasoning", "", time={"start": 1}),
        delta("thought", "answer", "hmm"),
        part("thought", "answer", "reasoning", "hmm", time={"start": 1, "end": 2}),
        part("first", "answer", "text", "", time={"start": 2}),
        delta("first", "answer", "Let me"),
        delta("first", "answer", " check."),
        part("first", "answer", "text", "Let me check.", time={"start": 2, "end": 3}),
        tool("running"),
        tool("completed"),
        # Metadata after its part: previewed once the owner is known.
        part("second", "late", "text", ""),
        delta("second", "late", "All"),
        message("late", "assistant"),
        delta("second", "late", " done."),
        part("second", "late", "text", "All done.", time={"start": 4, "end": 5}),
        {"bridge": "settled", "turn_id": turn_id, "status": "completed"},
    )
    events = list(turn.iter_events())

    previews = [
        (event.payload["preview_id"], event.payload["delta"])
        for event in events
        if event.payload.get("protocol") == "reply-preview"
    ]
    # Neither the user's text nor reasoning is previewed; a finished part is
    # shown whole; a late owner's part is previewed with everything it had.
    assert [preview_id for preview_id, _ in previews] == ["first", "first", "second"]
    assert "".join(text for preview_id, text in previews if preview_id == "first") == (
        "Let me check."
    )
    assert previews[-1] == ("second", "All done.")
    shown = [
        "preview" if event.payload.get("protocol") == "reply-preview" else event.event_type
        for event in events
        if event.event_type in {"thinking", "tool_use", "tool_result", "message"}
        or event.payload.get("protocol") == "reply-preview"
    ]
    assert shown == [
        "thinking",
        "preview",
        "preview",
        "tool_use",
        "tool_result",
        "preview",
        "message",
        "message",
    ]
    answer = [event.payload for event in events if event.event_type == "message"]
    assert answer == [
        {"text": "Let me check.", "preview_id": "first"},
        {"text": "All done.", "preview_id": "second"},
    ]
    assert turn.wait().final_output == "Let me check.\n\nAll done."


@pytest.mark.parametrize(
    ("error", "text"),
    [
        (
            {"name": "APIError", "data": {"message": "403 no active API key", "statusCode": 403}},
            "403 no active API key",
        ),
        ({"name": "MessageOutputLengthError", "data": {}}, "MessageOutputLengthError"),
    ],
)
def test_a_session_error_reads_the_way_the_clis_own_output_prints_it(tmp_path, error, text):
    process = _LiveProcess()
    context, _ = _protocol_context(process, tmp_path)
    process.feed = _turn_lines({"bridge": "ready", "session_id": "session-a"})
    session = driver_for(OpencodeRuntime()).launch_live(context)
    session.ensure_started(model="deepseek-v4-flash", reasoning_effort=None)
    turn = session.start_turn(TurnInput(prompt="look", model="deepseek-v4-flash"))
    turn_id = json.loads(process.sent[-1])["id"]
    process.feed = _turn_lines(
        {
            "bridge": "event",
            "turn_id": turn_id,
            "event": {"type": "session.error", "properties": {"error": error}},
        },
        {"bridge": "settled", "turn_id": turn_id, "status": "failed"},
    )
    events = list(turn.iter_events())

    assert [event.payload for event in events if event.event_type == "error"] == [{"text": text}]


@pytest.mark.parametrize("stopped", [True, False])
def test_a_stops_internal_request_error_is_not_the_agents_error(tmp_path, stopped):
    """A Stop whose abort timed out does not show the bridge's request error (#1689)."""
    process = _LiveProcess()
    context, _ = _protocol_context(process, tmp_path)
    process.feed = _turn_lines({"bridge": "ready", "session_id": "session-a"})
    session = driver_for(OpencodeRuntime()).launch_live(context)
    session.ensure_started(model="deepseek-v4-flash", reasoning_effort=None)
    turn = session.start_turn(TurnInput(prompt="sleep 90", model="deepseek-v4-flash"))
    if stopped:
        turn.interrupt()
        interrupt = json.loads(process.sent[-1])
        assert interrupt["type"] == "interrupt"
    timed_out = "POST /session/ses_a/abort failed: timed out"
    process.feed = _turn_lines(
        *(
            [{"bridge": "command_error", "id": interrupt["id"], "detail": timed_out}]
            if stopped
            else []
        ),
        {
            "bridge": "fatal",
            "detail": f"event stream lost: timed out; native abort failed: {timed_out}",
        },
    )
    events = list(turn.iter_events())

    errors = [event.payload["text"] for event in events if event.event_type == "error"]
    if stopped:
        assert errors == []
        assert sum(timed_out in (event.raw_line or "") for event in events) == 2
        assert turn.wait().status == "cancelled"
    else:
        # Not the agent's words: the runner and the web app say what this prefix means (#1910).
        lost = f"event stream lost: timed out; native abort failed: {timed_out}"
        assert errors == [f"agent server failed: {lost}"]


def _opencode_turn(tmp_path):
    """A started OpenCode turn, its process and its bridge id."""
    process = _LiveProcess()
    context, _ = _protocol_context(process, tmp_path)
    process.feed = _turn_lines({"bridge": "ready", "session_id": "session-a"})
    session = driver_for(OpencodeRuntime()).launch_live(context)
    session.ensure_started(model="deepseek-v4-flash", reasoning_effort=None)
    turn = session.start_turn(TurnInput(prompt="look", model="deepseek-v4-flash"))
    return turn, process, json.loads(process.sent[-1])["id"]


def _errors(events):
    return [event.payload["text"] for event in events if event.event_type == "error"]


def test_a_refused_prompt_is_the_agent_servers_failure(tmp_path):
    turn, process, turn_id = _opencode_turn(tmp_path)
    refused = "POST /session/ses_a/prompt_async failed: timed out"
    process.feed = _turn_lines({"bridge": "command_error", "id": turn_id, "detail": refused})

    assert _errors(turn.iter_events()) == [f"agent server failed: {refused}"]


@pytest.mark.parametrize("stopped", [True, False])
def test_a_turn_the_bridge_aborts_says_the_agents_server_failed(tmp_path, stopped):
    """The abort worked, so the turn settles: its reason must not be the end of the raw output."""
    turn, process, turn_id = _opencode_turn(tmp_path)
    if stopped:
        turn.interrupt()
    lost = "event stream lost: timed out"
    process.feed = _turn_lines(
        {"bridge": "diagnostic", "turn_id": turn_id, "detail": lost},
        {"bridge": "settled", "turn_id": turn_id, "status": "failed"},
    )

    events = list(turn.iter_events())
    assert _errors(events) == ([] if stopped else [f"agent server failed: {lost}"])
    if stopped:
        assert sum('"settled"' in (event.raw_line or "") for event in events) == 1


def test_a_diagnostic_of_no_turn_does_not_explain_a_failed_one(tmp_path):
    turn, process, turn_id = _opencode_turn(tmp_path)
    error = {"name": "APIError", "data": {"message": "429 rate limited"}}
    process.feed = _turn_lines(
        {"bridge": "diagnostic", "detail": "invalid SSE JSON"},
        {
            "bridge": "event",
            "turn_id": turn_id,
            "event": {"type": "session.error", "properties": {"error": error}},
        },
        {"bridge": "settled", "turn_id": turn_id, "status": "failed"},
    )

    assert _errors(turn.iter_events()) == ["429 rate limited"]


def _part(**part):
    return {"type": "message.part.updated", "properties": {"part": part}}


@pytest.mark.parametrize(
    ("event", "event_type"),
    [
        (None, "raw"),
        ("not an object", "raw"),
        ({}, "raw"),
        ({"type": "session.unknown", "properties": ["not an object"]}, "raw"),
        ({"type": "message.updated", "properties": {"info": {"role": "user"}}}, "raw"),
        (_part(id="p", type="step-start"), "raw"),
        # A text part without an id cannot be previewed or joined to the answer.
        (_part(type="text", text="lost"), "line"),
        (_part(id="p", type="reasoning", text="hm", time="not an object"), "raw"),
        (_part(id="p", type="reasoning", text="hm", time={"start": 1}), "raw"),
        (_part(id="p", type="tool", tool="bash", state="not an object"), "raw"),
        (_part(id="p", type="tool", tool="bash", state={"status": "unknown"}), "raw"),
        ({"type": "question.replied", "properties": {"requestID": 1}}, "raw"),
    ],
)
def test_an_incomplete_or_unknown_native_event_reports_nothing(tmp_path, event, event_type):
    process = _LiveProcess()
    context, _ = _protocol_context(process, tmp_path)
    process.feed = _turn_lines({"bridge": "ready", "session_id": "session-a"})
    session = driver_for(OpencodeRuntime()).launch_live(context)
    session.ensure_started(model="deepseek-v4-flash", reasoning_effort=None)
    turn = session.start_turn(TurnInput(prompt="look", model="deepseek-v4-flash"))
    sent = list(process.sent)
    line = json.dumps({"bridge": "event", "turn_id": turn.protocol_turn_id, "event": event})
    (reported,) = turn.events_for_line(line)

    assert (reported.event_type, reported.raw_line) == (event_type, line)
    assert process.sent == sent
    assert turn.text_parts == {}
    assert turn.message_roles == {}
    assert turn.reported_tools == set()


@pytest.mark.parametrize(
    "event",
    [
        {"type": "message.updated", "properties": {"info": "not an object"}},
        {"type": "message.part.updated", "properties": {"part": "not an object"}},
    ],
)
def test_an_unreadable_event_that_may_hold_the_answer_fails_the_turn(tmp_path, event):
    process = _LiveProcess()
    context, _ = _protocol_context(process, tmp_path)
    process.feed = _turn_lines({"bridge": "ready", "session_id": "session-a"})
    session = driver_for(OpencodeRuntime()).launch_live(context)
    session.ensure_started(model="deepseek-v4-flash", reasoning_effort=None)
    turn = session.start_turn(TurnInput(prompt="look", model="deepseek-v4-flash"))
    turn_id = turn.protocol_turn_id
    line = json.dumps({"bridge": "event", "turn_id": turn_id, "event": event})
    (reported,) = turn.events_for_line(line)

    assert (reported.event_type, reported.raw_line) == ("error", line)
    assert "could not be read" in reported.payload["text"]
    assert turn.text_parts == {}
    assert turn.message_roles == {}

    process.feed = _turn_lines({"bridge": "settled", "turn_id": turn_id, "status": "completed"})
    result = turn.wait()
    assert (result.status, result.native_turn_settled) == ("failed", True)


@pytest.mark.parametrize(
    ("line", "event_type"),
    [
        ("not json", "line"),
        ("[1]", "line"),
        ('{"bridge": "unknown"}', "raw"),
        ("{}", "raw"),
        ('{"bridge": "event", "turn_id": "stale-turn", "event": {"type": "session.error"}}', "raw"),
        ('{"bridge": "settled", "turn_id": "stale-turn", "status": "completed"}', "raw"),
    ],
)
def test_a_line_that_is_not_this_turns_event_reports_nothing(tmp_path, line, event_type):
    process = _LiveProcess()
    context, _ = _protocol_context(process, tmp_path)
    process.feed = _turn_lines({"bridge": "ready", "session_id": "session-a"})
    session = driver_for(OpencodeRuntime()).launch_live(context)
    session.ensure_started(model="deepseek-v4-flash", reasoning_effort=None)
    turn = session.start_turn(TurnInput(prompt="look", model="deepseek-v4-flash"))
    (reported,) = turn.events_for_line(line)

    assert (reported.event_type, reported.raw_line) == (event_type, line)


# -- Who receives the server password ----------------------------------------------
#
# Another member of the sandbox group is another UID on the same loopback. These
# tests run as one UID, so they mark the other member's sockets as another UID's
# in the bridge's socket-table seam (``_tcp_sockets``) and leave every other row
# as the kernel lists it.

BRIDGE_SCRIPT = Path(__file__).resolve().parents[2] / "deploy/sandbox/http-agent-live-bridge"
OTHER_UID = os.getuid() + 1

#: The wrapper and OpenCode's ``serve`` in one: it binds its ``--port`` late, as
#: the Bun binary behind the real wrapper does, and wants the bridge's password.
FAKE_SERVE = r"""
import base64, json, os, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

port = int(sys.argv[sys.argv.index("--port") + 1])
credential = os.environ["OPENCODE_SERVER_USERNAME"] + ":" + os.environ["OPENCODE_SERVER_PASSWORD"]
expected = "Basic " + base64.b64encode(credential.encode()).decode()
time.sleep(float(os.environ["FAKE_SERVE_BOOT_S"]))


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _json(self, code, value):
        body = json.dumps(value).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.headers.get("Authorization") != expected:
            return self._json(401, {})
        if self.path == "/global/health":
            return self._json(200, {"healthy": True})
        if self.path == "/event":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(b'data: {"type":"server.connected","properties":{}}\n\n')
            while True:
                self.wfile.flush()
                time.sleep(0.2)
                self.wfile.write(b": heartbeat\n\n")
        return self._json(404, {})

    def do_POST(self):
        if self.headers.get("Authorization") != expected:
            return self._json(401, {})
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        return self._json(200, {"id": "ses_fake"})


ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
"""

#: Socket tables as a little-endian kernel prints them. Port A1B2 is 41394.
TCP_TABLE = """\
  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode
   0: 0100007F:A1B2 00000000:0000 0A 00000000:00000000 00:00000000 00000000  1001        0 4242 1 0000000000000000 100 0 0 10 0
   1: 00000000:A1B2 00000000:0000 0A 00000000:00000000 00:00000000 00000000  1002        0 4343 1 0000000000000000 100 0 0 10 0
   2: 0100007F:A1B2 0100007F:C350 01 00000000:00000000 00:00000000 00000000  1001        0 0 1 0000000000000000 20 4 30 10 -1
   3: 0100007F:C350 0100007F:A1B2 01 00000000:00000000 00:00000000 00000000  1001        0 5151 1 0000000000000000 20 4 30 10 -1
   4: 0100007F:A1B2 0100007F:C352 06 00000000:00000000 03:00001770 00000000     0        0 0 3 0000000000000000
   5: 0100007F:1F90 00000000:0000 0A 00000000:00000000 00:00000000 00000000  1001        0 6262 1 0000000000000000 100 0 0 10 0
"""
TCP6_TABLE = """\
  sl  local_address                         remote_address                        st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode
   0: 00000000000000000000000000000000:A1B2 00000000000000000000000000000000:0000 0A 00000000:00000000 00:00000000 00000000  1003        0 7373 1 0000000000000000 100 0 0 10 0
   1: 00000000000000000000000001000000:A1B2 00000000000000000000000000000000:0000 0A 00000000:00000000 00:00000000 00000000  1004        0 7474 1 0000000000000000 100 0 0 10 0
   2: 0000000000000000FFFF00000100007F:A1B2 0000000000000000FFFF00000100007F:C351 01 00000000:00000000 00:00000000 00000000  1005        0 7575 1 0000000000000000 20 4 30 10 -1
   3: 0000000000000000FFFF000000000000:A1B2 00000000000000000000000000000000:0000 0A 00000000:00000000 00:00000000 00000000  1006        0 7676 1 0000000000000000 100 0 0 10 0
   4: B80D0120000000000000000001000000:A1B2 00000000000000000000000000000000:0000 0A 00000000:00000000 00:00000000 00000000  1007        0 7777 1 0000000000000000 100 0 0 10 0
"""


@pytest.fixture
def live_bridge(tmp_path, monkeypatch):
    """A bridge whose OpenCode wrapper is ``FAKE_SERVE``, and the script's namespace."""
    namespace = runpy.run_path(str(BRIDGE_SCRIPT))
    wrapper = tmp_path / namespace["_RUNTIMES"]["opencode"]["wrapper"]
    wrapper.write_text(f"#!{sys.executable}\n{FAKE_SERVE}")
    wrapper.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("OPENCODE_GATEWAY_MODEL", "model-a")
    monkeypatch.setenv("AGENT_LIVE_WORKDIR", str(tmp_path))
    monkeypatch.setenv("FAKE_SERVE_BOOT_S", "0.1")
    for name in ("AGENT_LIVE_SESSION_ID", "AGENT_MCP_SERVERS"):
        monkeypatch.delenv(name, raising=False)
    bridge = namespace["Bridge"]("opencode")
    bridge.emitted = []
    bridge.emit = bridge.emitted.append
    # A server that dies mid-test must fail the test, not exit its process.
    bridge._watch_child = lambda: None
    yield bridge, namespace
    bridge.stop()


def test_bridge_refuses_a_port_another_member_listens_on_first(live_bridge, monkeypatch):
    """A member that takes the server's port first gets no password."""
    bridge, namespace = live_bridge
    monkeypatch.setenv("FAKE_SERVE_BOOT_S", "1")
    competitor = socket.socket()
    with pytest.raises(OSError):  # held by the bridge until it spawns the server
        competitor.bind(("127.0.0.1", bridge.port))
    received = []
    done = threading.Event()

    def take_the_port_and_keep_any_request():
        while True:
            if done.is_set():
                return
            try:
                competitor.bind(("127.0.0.1", bridge.port))
                break
            except OSError:
                time.sleep(0.001)
        competitor.listen(8)
        competitor.settimeout(0.05)
        while not done.is_set():
            try:
                conn, _ = competitor.accept()
            except TimeoutError:
                continue
            with conn:
                conn.settimeout(2)
                head = b""
                while b"\r\n\r\n" not in head and (chunk := conn.recv(4096)):
                    head += chunk
                received.append(head)
                conn.sendall(b"HTTP/1.1 503 Busy\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")

    thread = threading.Thread(target=take_the_port_and_keep_any_request, daemon=True)
    thread.start()
    real = bridge._tcp_sockets
    # While the other member holds the port, every socket on it is that member's.
    bridge._tcp_sockets = lambda port: [
        row._replace(uid=OTHER_UID) if port == bridge.port else row for row in real(port)
    ]
    try:
        with pytest.raises(namespace["ForeignSocket"], match=f"uid {OTHER_UID} listens"):
            bridge.start()
    finally:
        done.set()
        thread.join(2)
        competitor.close()

    assert bridge.child is not None
    assert received == []
    assert bridge.emitted == []


def test_bridge_waits_for_its_own_slow_server_and_then_uses_it(live_bridge):
    """The checks pass the bridge's own server, however late it starts to listen."""
    bridge, namespace = live_bridge
    real = bridge._tcp_sockets
    tables = []

    def table(port):
        rows = real(port)
        tables.append(rows)
        return rows

    bridge._tcp_sockets = table
    bridge.start()

    assert bridge.emitted == [{"bridge": "ready", "runtime": "opencode", "session_id": "ses_fake"}]
    # It looked before the server listened, and did not connect until it had.
    assert not any(row.state == namespace["TCP_LISTEN"] for row in tables[0])
    assert any(row.state == namespace["TCP_LISTEN"] for row in tables[-1])


#: A server whose abort, like OpenCode's, returns only once the cancelled
#: tool's command has ended (#1689). The first prompt runs a shell command with
#: a child of its own (or ``FAKE_TURN_COMMAND``); a later prompt ends at once.
#: With ``FAKE_DETACHED_PIDFILE``, the abort also waits for the process whose
#: pid the command wrote there, as it waits for a detached command that still
#: holds the tool's output open.
STUCK_ABORT_SERVE = r"""
import base64, json, os, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

port = int(sys.argv[sys.argv.index("--port") + 1])
prefix = os.environ["FAKE_SERVE_PREFIX"]
credential = os.environ[prefix + "_SERVER_USERNAME"] + ":" + os.environ[prefix + "_SERVER_PASSWORD"]
expected = "Basic " + base64.b64encode(credential.encode()).decode()
published = []
changed = threading.Condition()
commands = []


def publish(status):
    with changed:
        published.append(
            {"type": "session.status", "properties": {"sessionID": "ses_fake", "status": {"type": status}}}
        )
        if status == "busy":
            info = {"id": "msg_fake", "sessionID": "ses_fake", "role": "assistant"}
            published.append({"type": "message.updated", "properties": {"sessionID": "ses_fake", "info": info}})
        changed.notify_all()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _json(self, code, value):
        body = json.dumps(value).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.headers.get("Authorization") != expected:
            return self._json(401, {})
        if self.path == "/global/health":
            return self._json(200, {"healthy": True})
        if self.path != "/event":
            return self._json(404, {})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(b'data: {"type":"server.connected","properties":{}}\n\n')
        self.wfile.flush()
        with changed:
            sent = len(published)
        while True:
            with changed:
                changed.wait_for(lambda: len(published) > sent, timeout=0.2)
                frames = published[sent:]
                sent += len(frames)
            for frame in frames:
                self.wfile.write(b"data: " + json.dumps(frame).encode() + b"\n\n")
            self.wfile.write(b": heartbeat\n\n")
            self.wfile.flush()

    def do_POST(self):
        if self.headers.get("Authorization") != expected:
            return self._json(401, {})
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.path.endswith("/prompt_async"):
            publish("busy")
            if not commands:
                argv = json.loads(os.environ.get("FAKE_TURN_COMMAND") or "null")
                commands.append(subprocess.Popen(argv or ["sh", "-c", "sleep 60; echo slept"]))
            else:
                publish("idle")
            return self._json(200, {})
        if self.path.endswith("/abort"):
            for command in commands:
                command.wait()
            pidfile = os.environ.get("FAKE_DETACHED_PIDFILE")
            if pidfile:
                pid = int(open(pidfile).read())
                while True:
                    try:
                        state = open(f"/proc/{pid}/stat").read().rsplit(") ", 1)[1].split()[0]
                    except OSError:
                        break
                    if state in {"Z", "X"}:
                        break
                    time.sleep(0.02)
            publish("idle")
            return self._json(200, True)
        return self._json(200, {"id": "ses_fake"})


ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
"""


def _live_descendants(root: int, *, everyone: bool = False) -> set[int]:
    """The pids below ``root`` that are not zombies, read from /proc; or, with
    ``everyone``, every live pid."""
    parents = {}
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            fields = Path(f"/proc/{name}/stat").read_bytes().rsplit(b") ", 1)[1].split()
        except (OSError, IndexError):
            continue
        if fields[0] not in {b"Z", b"X"}:
            parents[int(name)] = int(fields[1])
    if everyone:
        return set(parents)
    found, pending = set(), [root]
    while pending:
        parent = pending.pop()
        for pid, ppid in parents.items():
            if ppid == parent and pid not in found:
                found.add(pid)
                pending.append(pid)
    return found


class _StuckAbortBridge:
    """A bridge over ``STUCK_ABORT_SERVE``, and what it emitted."""

    def __init__(self, runtime, tmp_path, monkeypatch):
        namespace = runpy.run_path(str(BRIDGE_SCRIPT))
        profile = namespace["_RUNTIMES"][runtime]
        wrapper = tmp_path / profile["wrapper"]
        wrapper.write_text(f"#!{sys.executable}\n{STUCK_ABORT_SERVE}")
        wrapper.chmod(0o755)
        monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
        monkeypatch.setenv(f"{runtime.upper()}_GATEWAY_MODEL", "model-a")
        monkeypatch.setenv("FAKE_SERVE_PREFIX", runtime.upper())
        monkeypatch.setenv("AGENT_LIVE_WORKDIR", str(tmp_path))
        for name in ("AGENT_LIVE_SESSION_ID", "AGENT_MCP_SERVERS"):
            monkeypatch.delenv(name, raising=False)
        # run_path returns a copy of the script's globals: patch the ones its code reads.
        monkeypatch.setitem(namespace["Bridge"].__init__.__globals__, "ABORT_GRACE_S", 0.3)
        self.bridge = namespace["Bridge"](runtime)
        self.emitted = []
        self.bridge.emit = self.emitted.append
        self.bridge._watch_child = lambda: None

    def wait_for(self, predicate, timeout=10.0):
        deadline = time.monotonic() + timeout
        while not predicate():
            assert time.monotonic() < deadline, self.emitted
            time.sleep(0.02)

    def settled(self, turn_id):
        return [
            item
            for item in self.emitted
            if item.get("turn_id") == turn_id and item["bridge"] == "settled"
        ]

    def stop_promptly(self, turn_id):
        """Interrupt ``turn_id``, which must be accepted and settle while its command still runs.

        The commands sleep 60 s. The bridge looks through every process of this machine several
        times over, which on a busy one takes seconds.
        """
        interrupt = threading.Thread(
            target=self.bridge.command,
            args=({"id": "interrupt-1", "type": "interrupt", "turn_id": turn_id},),
            daemon=True,
        )
        started = time.monotonic()
        interrupt.start()
        interrupt.join(45)
        assert not interrupt.is_alive(), "the interrupt waited for the command to end"
        assert time.monotonic() - started < 40
        assert {"bridge": "interrupt_accepted", "id": "interrupt-1"} in self.emitted
        self.wait_for(lambda: self.settled(turn_id))
        assert self.settled(turn_id) == [
            {"bridge": "settled", "turn_id": turn_id, "status": "completed"}
        ]

    def runs_a_follow_up(self):
        self.bridge.command({"id": "turn-2", "type": "turn", "prompt": "and now?"})
        self.wait_for(lambda: self.settled("turn-2"))
        assert not [item for item in self.emitted if item["bridge"] in {"fatal", "command_error"}]


def _alive(pid: int) -> bool:
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(") ", 1)[1].split()[0]
    except (OSError, IndexError):
        return False
    return state not in {"Z", "X"}


@pytest.mark.parametrize("runtime", ["opencode", "kilo"])
@pytest.mark.parametrize(
    ("servers", "limit"),
    [(["session"], 35), (["session", "sandbox"], SANDBOX_TOOLS_LIMIT_S)],
)
def test_the_start_waits_for_the_sandbox_s_own_servers(
    runtime, servers, limit, tmp_path, monkeypatch
):
    """The turn failed after 35 s, while the sandbox's gateway still waited for a server."""
    live = _StuckAbortBridge(runtime, tmp_path, monkeypatch)
    monkeypatch.setenv("AGENT_MCP_SERVERS", json.dumps(dict.fromkeys(servers, "http://x/mcp")))
    request, limits = live.bridge.request, []

    def answered(method, path, *args, **kwargs):
        if path != "/mcp":
            return request(method, path, *args, **kwargs)
        limits.append(kwargs["timeout"])
        return {name: {"status": "connected"} for name in servers}

    live.bridge.request = answered
    try:
        live.bridge.start()
        assert limits == [limit]
    finally:
        live.bridge.stop()


@pytest.mark.parametrize("runtime", ["opencode", "kilo"])
def test_a_stop_ends_the_command_an_abort_waits_for_and_keeps_the_session(
    runtime, tmp_path, monkeypatch
):
    """Stop during a long shell command ends the turn promptly, and a follow-up runs."""
    live = _StuckAbortBridge(runtime, tmp_path, monkeypatch)
    bridge = live.bridge
    try:
        bridge.start()
        bridge.command({"id": "turn-1", "type": "turn", "prompt": "sleep 60"})
        # The shell and its sleep, both below the server.
        live.wait_for(lambda: len(_live_descendants(bridge.child.pid)) == 2)
        command = _live_descendants(bridge.child.pid)

        live.stop_promptly("turn-1")
        live.wait_for(lambda: not _live_descendants(bridge.child.pid), timeout=2)
        assert not command & _live_descendants(1, everyone=True)
        live.runs_a_follow_up()
    finally:
        bridge.stop()


#: Detaches ``sleep 60`` into a session of its own by a double fork, writes its
#: pid to ``argv[1]`` and exits, as a daemonizing command does.
DOUBLE_FORK = r"""
import os, sys
if os.fork():
    os.wait()
    sys.exit(0)
os.setsid()
pid = os.fork()
if pid:
    with open(sys.argv[1] + ".part", "w") as handle:
        handle.write(str(pid))
    os.rename(sys.argv[1] + ".part", sys.argv[1])
    os._exit(0)
devnull = os.open(os.devnull, os.O_RDWR)
for fd in (0, 1, 2):
    os.dup2(devnull, fd)
os.execvp("sleep", ["sleep", "60"])
"""


@pytest.mark.parametrize("detach", ["nohup", "double-fork"])
def test_a_stop_ends_a_command_that_left_the_servers_tree(detach, tmp_path, monkeypatch):
    """A command that detached from the server is still the stopped turn's to end."""
    pidfile = tmp_path / "detached.pid"
    argv = (
        ["sh", "-c", 'nohup sleep 60 >/dev/null 2>&1 & echo $! > "$0.part"; mv "$0.part" "$0"']
        if detach == "nohup"
        else [sys.executable, "-c", DOUBLE_FORK]
    )
    monkeypatch.setenv("FAKE_TURN_COMMAND", json.dumps([*argv, str(pidfile)]))
    monkeypatch.setenv("FAKE_DETACHED_PIDFILE", str(pidfile))
    live = _StuckAbortBridge("opencode", tmp_path, monkeypatch)
    bridge = live.bridge
    detached = None
    try:
        bridge.start()
        bridge.command({"id": "turn-1", "type": "turn", "prompt": "start a daemon"})
        live.wait_for(pidfile.exists)
        detached = int(pidfile.read_text())
        # The command has exited and its sleep is no longer below the server.
        live.wait_for(lambda: not _live_descendants(bridge.child.pid))
        assert _alive(detached)

        live.stop_promptly("turn-1")
        assert not _alive(detached)
        live.runs_a_follow_up()
    finally:
        bridge.stop()
        if detached is not None and _alive(detached):
            os.kill(detached, signal.SIGKILL)


#: Forks, on SIGTERM, a child that ignores SIGTERM, writes the child's pid to
#: ``argv[1]`` and exits: the child is orphaned and was never seen by a look
#: taken before the SIGTERM.
FORKS_ON_TERM = r"""
import os, signal, sys, time

def on_term(*_):
    pid = os.fork()
    if pid == 0:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        time.sleep(60)
        os._exit(0)
    with open(sys.argv[1] + ".part", "w") as handle:
        handle.write(str(pid))
    os.rename(sys.argv[1] + ".part", sys.argv[1])
    os._exit(0)

signal.signal(signal.SIGTERM, on_term)
open(sys.argv[2], "w").close()
while True:
    time.sleep(0.05)
"""


class _NoServer:
    """A server process that has no processes below it."""

    pid = -1

    @staticmethod
    def poll():
        return None


def test_a_stop_kills_what_a_stopped_process_forks_as_it_goes(tmp_path, monkeypatch):
    """The turn's processes are looked for again before SIGKILL, not fixed at the first look."""
    monkeypatch.setenv("OPENCODE_GATEWAY_MODEL", "model-a")
    namespace = runpy.run_path(str(BRIDGE_SCRIPT))
    bridge = namespace["Bridge"]("opencode")
    bridge.child = _NoServer()
    bridge._turn_baseline = frozenset(bridge._process_table(bridge.uid))
    pidfile, ready = tmp_path / "forked.pid", tmp_path / "ready"
    process = subprocess.Popen(
        [sys.executable, "-c", FORKS_ON_TERM, str(pidfile), str(ready)],
        env={**os.environ, namespace["PROCESS_MARK_ENV"]: bridge.process_mark},
    )
    forked = None
    try:
        deadline = time.monotonic() + 10
        while not ready.exists():
            assert time.monotonic() < deadline
            time.sleep(0.02)
        started = bridge._turn_processes()
        assert [entry.pid for entry in started] == [process.pid]

        bridge._stop_processes(started)
        process.wait(timeout=5)
        forked = int(pidfile.read_text())
        assert not _alive(forked)
    finally:
        bridge.child = None
        bridge.stop()
        process.kill()
        process.wait()
        if forked is not None and _alive(forked):
            os.kill(forked, signal.SIGKILL)


def test_a_failed_turns_abort_is_bounded_by_its_timeout(monkeypatch):
    """An abort that never returns holds the turn lock until its timeout and a second."""
    monkeypatch.setenv("OPENCODE_GATEWAY_MODEL", "model-a")
    namespace = runpy.run_path(str(BRIDGE_SCRIPT))
    monkeypatch.setitem(namespace["Bridge"].__init__.__globals__, "ABORT_GRACE_S", 0.5)
    bridge = namespace["Bridge"]("opencode")
    bridge.session_id = "ses_a"
    stopped = []
    never = threading.Event()
    bridge.request = lambda *_args, **_kwargs: never.wait()

    def stop_processes(_processes):
        stopped.append(time.monotonic())
        time.sleep(0.4)

    bridge._stop_processes = stop_processes
    bridge._turn_processes = set
    started = time.monotonic()
    try:
        with pytest.raises(namespace["BridgeError"], match="timed out"):
            bridge._abort_session(timeout=0.5)
        elapsed = time.monotonic() - started
        # The request's 0.5 s and its second, then the last stop's 0.4 s. A
        # wait counted from the first stop's end would add its 0.4 s.
        assert 1.8 <= elapsed < 2.5, elapsed
        assert len(stopped) == 2
    finally:
        never.set()
        bridge.stop()


def test_a_stop_leaves_running_what_the_turn_did_not_start(monkeypatch):
    """Only processes started after the turn was admitted, below the server or
    carrying its mark, are the stop's to end."""
    monkeypatch.setenv("OPENCODE_GATEWAY_MODEL", "model-a")
    namespace = runpy.run_path(str(BRIDGE_SCRIPT))
    identity = namespace["ProcessIdentity"]
    bridge = namespace["Bridge"]("opencode")
    server, earlier, earlier_daemon, shell, sleep, daemon, elsewhere = (
        identity(100, 1),
        identity(101, 2),
        identity(150, 3),
        identity(102, 4),
        identity(103, 5),
        identity(104, 6),
        identity(200, 7),
    )
    marked = {server.pid, earlier.pid, earlier_daemon.pid, daemon.pid}
    tables = [
        {server: 1, earlier: 100, earlier_daemon: 1},
        # The daemon left the tree; elsewhere is the host's own command.
        {
            server: 1,
            earlier: 100,
            earlier_daemon: 1,
            shell: 100,
            sleep: 102,
            daemon: 1,
            elsewhere: 1,
        },
    ]
    bridge._process_table = lambda _uid: tables[0]
    bridge._marked = marked.__contains__

    class Child:
        pid = 100

        @staticmethod
        def poll():
            return None

    bridge.child = Child()
    bridge._turn_baseline = frozenset(bridge._process_table(bridge.uid))
    try:
        tables.pop(0)
        assert bridge._turn_processes() == {shell, sleep, daemon}
    finally:
        bridge.child = None
        bridge.stop()


def test_the_mark_is_read_from_the_environment_a_process_started_with(tmp_path):
    """A process carries the mark only as a whole ``NAME=value`` entry of its environment."""
    namespace = runpy.run_path(str(BRIDGE_SCRIPT))
    name = namespace["PROCESS_MARK_ENV"]
    carries_mark = namespace["carries_mark"]
    entry = f"{name}=abc".encode()
    processes = [
        subprocess.Popen(["sleep", "30"], env={"PATH": os.environ["PATH"], name: value})
        for value in ("abc", "abcd")
    ]
    try:
        # ``Popen`` returns once the program is loaded, just before the kernel publishes its
        # environment: until then the file reads empty.
        deadline = time.monotonic() + 10
        while not all(Path(f"/proc/{process.pid}/environ").read_bytes() for process in processes):
            assert time.monotonic() < deadline, "no process published its environment"
            time.sleep(0.005)
        assert carries_mark(processes[0].pid, entry)
        assert not carries_mark(processes[1].pid, entry)
        assert not carries_mark(os.getpid(), entry)
        assert not carries_mark(2**22 + 1, entry)
    finally:
        for process in processes:
            process.kill()
            process.wait()


def test_bridge_sends_nothing_on_a_connection_another_uid_completed(monkeypatch):
    """A member that bound the port without listening cannot read a request."""
    monkeypatch.setenv("OPENCODE_GATEWAY_MODEL", "model-a")
    namespace = runpy.run_path(str(BRIDGE_SCRIPT))
    bridge = namespace["Bridge"]("opencode")
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    bridge.base_url = f"http://127.0.0.1:{port}"
    real = bridge._tcp_sockets
    listen = namespace["TCP_LISTEN"]
    bridge._tcp_sockets = lambda p: [
        row if row.state == listen else row._replace(uid=OTHER_UID, inode=row.inode or 1)
        for row in real(p)
    ]
    received = []

    def read_until_closed():
        conn, _ = server.accept()
        with conn:
            conn.settimeout(5)
            data = b""
            while chunk := conn.recv(4096):
                data += chunk
            received.append(data)

    thread = threading.Thread(target=read_until_closed, daemon=True)
    thread.start()
    try:
        with pytest.raises(namespace["ForeignSocket"], match=f"uid {OTHER_UID} holds the far end"):
            bridge.request("GET", "/global/health", timeout=2)
        thread.join(5)
    finally:
        server.close()
        bridge.stop()

    assert received == [b""]


def test_bridge_waits_for_an_unaccepted_connection_to_become_its_servers(monkeypatch):
    """Older kernels list a connection not yet accepted as uid 0 with no inode."""
    monkeypatch.setenv("OPENCODE_GATEWAY_MODEL", "model-a")
    namespace = runpy.run_path(str(BRIDGE_SCRIPT))
    bridge = namespace["Bridge"]("opencode")
    bridge.uid = 1000
    tcp_socket = namespace["TcpSocket"]
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        with socket.create_connection(server.getsockname()) as client:
            ends = (client.getpeername(), client.getsockname())
            unaccepted = tcp_socket(*ends, state=0x01, uid=0, inode=0)
            accepted = tcp_socket(*ends, state=0x01, uid=1000, inode=4242)
            tables = iter([[], [unaccepted], [unaccepted], [accepted]])
            bridge._tcp_sockets = lambda _port: next(tables)
            try:
                bridge._verify_peer(client, 5)
                assert next(tables, None) is None

                bridge._tcp_sockets = lambda _port: [unaccepted]
                with pytest.raises(namespace["BridgeError"], match="did not accept") as refused:
                    bridge._verify_peer(client, 0.05)
                assert not isinstance(refused.value, namespace["ForeignSocket"])
            finally:
                bridge.stop()


def test_only_this_uid_may_listen_where_the_bridge_connects():
    namespace = runpy.run_path(str(BRIDGE_SCRIPT))
    tcp_socket, owns_listener = namespace["TcpSocket"], namespace["owns_listener"]
    me, other, port = 1000, 1001, 41394

    def listener(address, uid, at=port):
        return tcp_socket((address, at), ("0.0.0.0", 0), 0x0A, uid, 7)

    assert owns_listener([], port, me) is False
    assert owns_listener([listener("127.0.0.1", me)], port, me) is True
    # Each address a connection to 127.0.0.1 can reach, as parsed (a v4-mapped
    # IPv6 address as IPv4), and ::1, which is held to the same rule.
    for address in ("127.0.0.1", "0.0.0.0", "::", "::1"):
        with pytest.raises(namespace["ForeignSocket"], match=f"uid {other} listens"):
            owns_listener([listener("127.0.0.1", me), listener(address, other)], port, me)
        with pytest.raises(namespace["ForeignSocket"]):
            owns_listener([listener(address, other)], port, me)
    # Another address, another port, or a connection rather than a listener.
    unreachable = [
        listener("172.17.0.2", other),
        listener("127.0.0.1", other, at=port + 1),
        tcp_socket(("127.0.0.1", port), ("127.0.0.1", 50000), 0x01, other, 9),
    ]
    assert owns_listener(unreachable, port, me) is False
    assert owns_listener([listener("127.0.0.1", me), *unreachable], port, me) is True


def test_the_far_end_of_a_bridge_connection_must_be_this_uids():
    namespace = runpy.run_path(str(BRIDGE_SCRIPT))
    tcp_socket, owns_peer = namespace["TcpSocket"], namespace["owns_peer"]
    me, other = 1000, 1001
    server, client = ("127.0.0.1", 41394), ("127.0.0.1", 50000)

    def end(uid, inode, *, state=0x01, remote=client):
        return tcp_socket(server, remote, state, uid, inode)

    assert owns_peer([], server, client, me) is False  # not listed yet
    assert owns_peer([end(me, 0)], server, client, me) is True  # not accepted, newer kernels
    assert owns_peer([end(me, 0, state=0x03)], server, client, me) is True  # SYN_RECV
    assert owns_peer([end(me, 9)], server, client, me) is True  # accepted
    assert owns_peer([end(0, 0)], server, client, me) is False  # not accepted, older kernels
    # TIME_WAIT never receives data, and another connection is not this one.
    assert owns_peer([end(0, 0, state=0x06), end(me, 9)], server, client, me) is True
    assert owns_peer([end(other, 9, remote=("127.0.0.1", 50002))], server, client, me) is False
    for uid, inode in ((other, 9), (other, 0), (0, 9)):
        with pytest.raises(namespace["ForeignSocket"], match=f"uid {uid} holds the far end"):
            owns_peer([end(uid, inode)], server, client, me)


@pytest.mark.skipif(sys.byteorder != "little", reason="the tables are a little-endian kernel's")
def test_socket_tables_parse_into_addresses_ports_states_and_owners():
    namespace = runpy.run_path(str(BRIDGE_SCRIPT))
    parse, tcp_socket = namespace["parse_tcp_sockets"], namespace["TcpSocket"]

    assert parse(TCP_TABLE, 0xA1B2) == [
        tcp_socket(("127.0.0.1", 41394), ("0.0.0.0", 0), 0x0A, 1001, 4242),
        tcp_socket(("0.0.0.0", 41394), ("0.0.0.0", 0), 0x0A, 1002, 4343),
        tcp_socket(("127.0.0.1", 41394), ("127.0.0.1", 50000), 0x01, 1001, 0),
        tcp_socket(("127.0.0.1", 41394), ("127.0.0.1", 50002), 0x06, 0, 0),
    ]
    assert parse(TCP6_TABLE, 0xA1B2) == [
        tcp_socket(("::", 41394), ("::", 0), 0x0A, 1003, 7373),
        tcp_socket(("::1", 41394), ("::", 0), 0x0A, 1004, 7474),
        tcp_socket(("127.0.0.1", 41394), ("127.0.0.1", 50001), 0x01, 1005, 7575),
        tcp_socket(("0.0.0.0", 41394), ("::", 0), 0x0A, 1006, 7676),
        tcp_socket(("2001:db8::1", 41394), ("::", 0), 0x0A, 1007, 7777),
    ]
    assert parse(TCP_TABLE, 0xC350) == [
        tcp_socket(("127.0.0.1", 50000), ("127.0.0.1", 41394), 0x01, 1001, 5151)
    ]
    assert parse(TCP_TABLE.splitlines()[0], 0xA1B2) == []


def test_socket_tables_without_ipv6_are_read_and_unreadable_ones_refused(tmp_path, monkeypatch):
    namespace = runpy.run_path(str(BRIDGE_SCRIPT))
    tcp_sockets = namespace["tcp_sockets"]
    table = tmp_path / "tcp"
    table.write_text(TCP_TABLE)
    missing = tmp_path / "missing"

    # A kernel without IPv6 has no tcp6, and so no IPv6 socket.
    monkeypatch.setitem(tcp_sockets.__globals__, "PROC_NET_TCP", (str(table), f"{missing}6"))
    assert len(tcp_sockets(0xA1B2)) == 4
    # The IPv4 table cannot be missing, and a row the bridge cannot read fails closed.
    monkeypatch.setitem(tcp_sockets.__globals__, "PROC_NET_TCP", (str(missing), f"{missing}6"))
    with pytest.raises(namespace["BridgeError"], match="cannot read"):
        tcp_sockets(0xA1B2)
    table.write_text(TCP_TABLE + "   6: 0100007F:A1B2 00000000:0000 0A\n")
    monkeypatch.setitem(tcp_sockets.__globals__, "PROC_NET_TCP", (str(table), f"{missing}6"))
    with pytest.raises(namespace["BridgeError"], match="unexpected socket table row"):
        tcp_sockets(0xA1B2)


def test_the_socket_table_lists_this_processs_listener_and_connection():
    """Against the running kernel, whatever its byte order."""
    namespace = runpy.run_path(str(BRIDGE_SCRIPT))
    tcp_socket = namespace["TcpSocket"]
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]
        with socket.create_connection(("127.0.0.1", port)) as client:
            rows = namespace["tcp_sockets"](port)

            listening = [row for row in rows if row.state == namespace["TCP_LISTEN"]]
            inode = os.fstat(server.fileno()).st_ino
            assert listening == [
                tcp_socket(("127.0.0.1", port), ("0.0.0.0", 0), 0x0A, os.getuid(), inode)
            ]
            assert namespace["owns_listener"](rows, port, os.getuid()) is True
            far_end = [row for row in rows if row.remote == client.getsockname()]
            assert [row.local for row in far_end] == [("127.0.0.1", port)]
