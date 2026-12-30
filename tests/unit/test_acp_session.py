"""Grok Build's live session: ACP v1 over one resident process, scripted line by line."""

from __future__ import annotations

import json
import threading
import time
from typing import TYPE_CHECKING, Any

import pytest

from cloud_agent_host.cli_connection import SubscriptionBaseUrl
from cloud_agent_host.cli_events.harness_event import LINE, HarnessEvent
from cloud_agent_host.cli_events.normalized_event import (
    ERROR,
    LIFECYCLE,
    MESSAGE,
    RAW,
    TEXT_LIMITS,
    THINKING,
    TOOL_RESULT,
    TOOL_USE,
    cut_once_masked,
)
from cloud_agent_host.driver_errors import NativeSessionGone
from cloud_agent_host.drivers import (
    TURN_COMPLETED,
    TURN_FAILED,
    TURN_STARTED,
    DriverError,
    LaunchContext,
    TurnInput,
)
from cloud_agent_host.runtimes.acp.session import CANCEL_READ, CLIENT_CAPABILITIES, AcpSession
from cloud_agent_host.runtimes.live import get_driver
from cloud_agent_host.subscription_sign_in import SubscriptionSignInRequired
from cloud_agent_shared.event_payloads import SESSION_TITLE
from cloud_agent_shared.runtime_catalog import runtime_forks
from cloud_agent_shared.secret_redaction import SecretRedactor
from cloud_agent_shared.subscription_models import MODELS_LISTED
from cloud_agent_shared.subscriptions import SIGN_IN_REQUIRED

if TYPE_CHECKING:
    from collections.abc import Callable

_HOME = "/home/agent-member-1/.grok-members/home"
_RULES = "Work in /workspace. Never push to main."
_MODEL = "grok-4.6"


class _Unasked(str):
    """A line the agent writes without waiting for the owner's next prompt."""


def _unasked(line: dict[str, Any]) -> _Unasked:
    return _Unasked(json.dumps(line))


class _AcpProcess:
    """Grok Build's stdio: its scripted lines out, every message it is sent kept.

    What follows the handshake or the answer to a prompt waits for the next prompt, unless it is
    ``_unasked``.
    """

    def __init__(self, *feed: dict[str, Any] | _Unasked) -> None:
        self.feed = [line if isinstance(line, str) else json.dumps(line) for line in feed]
        self.sent: list[dict[str, Any]] = []
        self.killed = threading.Event()

    def write_line(self, text: str) -> None:
        message = json.loads(text)
        self.sent.append(message)
        if message.get("method") == CANCEL_READ:
            self.answer_unknown(message)

    def answer_unknown(self, request: dict[str, Any]) -> None:
        """As the agents do at once: no such method."""
        error = {"code": -32601, "message": "Method not found"}
        self.feed.insert(0, _unasked(_answer(request["id"], error=error)))

    def lines(self):
        answered = 0
        while self.feed:
            if not answered and not any(map(self._answers_handshake, self.feed)):
                answered = 1
            while not isinstance(self.feed[0], _Unasked) and self._prompts() < answered:
                if self.killed.wait(0.002):
                    return
            line = self.feed.pop(0)
            value = self._value(line)
            if "method" not in value and str(value.get("id")).startswith("prompt-"):
                answered = self._prompts() + 1
            yield line

    @staticmethod
    def _value(line: str) -> dict[str, Any]:
        """A line's message; one nested too deep to read is no answer."""
        try:
            return json.loads(line)
        except RecursionError:
            return {"method": None}

    @classmethod
    def _answers_handshake(cls, line: str) -> bool:
        value = cls._value(line)
        return "method" not in value and not str(value.get("id")).startswith("prompt-")

    def _prompts(self) -> int:
        return self.methods().count("session/prompt")

    def wait_until(self, done: Callable[[], object]) -> None:
        """Wait for what the session does by itself between two turns."""
        deadline = time.monotonic() + 5
        while not done():
            assert time.monotonic() < deadline
            time.sleep(0.002)

    def close_stdin(self) -> None:
        pass

    def kill(self) -> None:
        self.killed.set()

    def abandon(self) -> None:
        self.kill()

    def poll(self) -> int | None:
        return None

    def wait(self) -> int:
        return 0

    def stderr_text(self) -> str:
        return ""

    def meter_records(self) -> list[Any]:
        return []

    def methods(self) -> list[str]:
        """What it was asked, without the question whether it has read a cancel."""
        methods = [message["method"] for message in self.sent if "method" in message]
        return [method for method in methods if method != CANCEL_READ]

    def answers(self) -> dict[Any, dict[str, Any]]:
        """What the session answered the agent's own requests, by their ids."""
        return {message["id"]: message for message in self.sent if "method" not in message}


def _session(
    process: _AcpProcess,
    tmp_path,
    *,
    resume: str | None = None,
    rules: str = _RULES,
    secrets: dict[str, str] | None = None,
    agent: str = "grok",
    kept: bool = False,
) -> tuple[AcpSession, list[tuple[list[str], dict[str, str]]]]:
    spawned: list[tuple[list[str], dict[str, str]]] = []

    def spawn_live(argv, env):
        spawned.append((argv, env))
        return process

    context = LaunchContext(
        workdir="/workspace",
        model_base_url=SubscriptionBaseUrl("https://cli-chat-proxy.grok.com"),
        credential="",
        state_dir=str(tmp_path),
        spawn_live=spawn_live,
        member_config_dir=_HOME,
        member_login_dir=_HOME,
        platform_instructions=rules,
        secrets=secrets or {},
        keeps_sign_in=kept,
    )
    driver = get_driver(agent)
    session = (
        driver.launch_resident_live(context, session_id=resume)
        if resume
        else driver.launch_live(context)
    )
    assert isinstance(session, AcpSession)
    return session, spawned


def _answer(request_id: str, result: Any = None, *, error: dict | None = None) -> dict:
    if error is not None:
        return {"jsonrpc": "2.0", "id": request_id, "error": error}
    return {"jsonrpc": "2.0", "id": request_id, "result": {} if result is None else result}


def _initialized(**capabilities: Any) -> dict:
    return _answer("initialize-1", {"protocolVersion": 1, "agentCapabilities": capabilities})


def _model_option(current: str) -> dict:
    return {
        "id": "model",
        "name": "Model",
        "category": "model",
        "type": "select",
        "currentValue": current,
        "options": [{"value": "grok-4.6", "name": "Grok 4.6"}],
    }


def _opened(session_id: str = "sess-1") -> tuple[dict, dict]:
    """A fresh session's handshake, already on the turn's model."""
    return (
        _initialized(loadSession=True, sessionCapabilities={"resume": {}}),
        _answer(
            "session-new-2", {"sessionId": session_id, "configOptions": [_model_option(_MODEL)]}
        ),
    )


def _update(update: str, session_id: str = "sess-1", /, **fields: Any) -> dict:
    """A ``session/update``; positional, as an update's own fields include ``kind``."""
    return {
        "jsonrpc": "2.0",
        "method": "session/update",
        "params": {"sessionId": session_id, "update": {"sessionUpdate": update, **fields}},
    }


def _text(text: str) -> dict:
    return {"type": "text", "text": text}


def _shown(events: list[HarnessEvent]) -> list[HarnessEvent]:
    """The events the conversation shows: no unmapped lines, previews or listed models."""
    return [
        event
        for event in events
        if event.event_type not in {LINE, RAW} and event.payload.get("phase") != MODELS_LISTED
    ]


def test_a_new_chat_opens_its_session_with_the_platforms_rules(tmp_path) -> None:
    process = _AcpProcess(
        *_opened(),
        _update("agent_thought_chunk", content=_text("Reading the ")),
        _update("agent_thought_chunk", content=_text("tests first.")),
        _update("agent_message_chunk", messageId="m1", content=_text("All ")),
        _update("agent_message_chunk", messageId="m1", content=_text("green.")),
        _answer("prompt-3", {"stopReason": "end_turn"}),
    )
    session, spawned = _session(process, tmp_path)

    turn = session.start_turn(TurnInput(prompt="run the tests", model=_MODEL))
    events = list(turn.iter_events())

    ((argv, env),) = spawned
    assert argv[:2] == ["grok", "agent"] and env["GROK_HOME"] == _HOME
    initialize, new, prompt = process.sent
    assert initialize["method"] == "initialize"
    assert initialize["params"]["protocolVersion"] == 1
    # The client offers the agent nothing: it works in its own sandbox.
    assert initialize["params"]["clientCapabilities"] == CLIENT_CAPABILITIES
    assert new["method"] == "session/new"
    # The model is the launch's: nothing to change, so nothing is sent.
    assert new["params"] == {"cwd": "/workspace", "mcpServers": [], "_meta": {"rules": _RULES}}
    assert prompt == {
        "jsonrpc": "2.0",
        "id": "prompt-3",
        "method": "session/prompt",
        "params": {"sessionId": "sess-1", "prompt": [{"type": "text", "text": "run the tests"}]},
    }
    assert session.runtime.session_id == "sess-1"

    shown = _shown(events)
    assert [event.event_type for event in shown] == [
        TURN_STARTED,
        THINKING,
        MESSAGE,
        TURN_COMPLETED,
    ]
    assert shown[1].payload == {"text": "Reading the tests first."}
    assert shown[2].payload == {"text": "All green.", "preview_id": "m1"}
    # Every event the session reports carries the line it came from.
    assert all(event.raw_line for event in shown[1:3])
    # Ahead of the turn's lines, the models the owner's sign-in offers, as
    # the session's model option lists them.
    assert events[1].payload == {
        "phase": MODELS_LISTED,
        "runtime": "grok",
        "models": ["grok-4.6"],
    }
    previews = [event.payload for event in events if event.event_type == RAW]
    assert previews[0] == {"protocol": "reply-preview", "preview_id": "m1", "delta": "All "}
    assert "All green.".startswith("".join(piece["delta"] for piece in previews))
    assert turn.wait().final_output == "All green."


def test_a_chat_without_instructions_sends_no_rules(tmp_path) -> None:
    process = _AcpProcess(*_opened(), _answer("prompt-3", {"stopReason": "end_turn"}))
    session, _ = _session(process, tmp_path, rules="")

    session.start_turn(TurnInput(prompt="hi", model=_MODEL)).wait()

    assert process.sent[1]["params"] == {"cwd": "/workspace", "mcpServers": []}


def test_a_later_process_resumes_its_session_on_the_turns_model(tmp_path) -> None:
    process = _AcpProcess(
        _initialized(loadSession=True, sessionCapabilities={"resume": {}}),
        _answer("session-resume-2", {"configOptions": [_model_option("grok-4.5")]}),
        _answer("session-set_config_option-3", {"configOptions": [_model_option(_MODEL)]}),
        _update("agent_message_chunk", "sess-prev", messageId="m1", content=_text("Done.")),
        _answer("prompt-4", {"stopReason": "end_turn"}),
    )
    session, _ = _session(process, tmp_path, resume="sess-prev")

    result = session.start_turn(TurnInput(prompt="go on", model=_MODEL)).wait()

    assert result.status == "completed" and result.final_output == "Done."
    _initialize, resume, select, prompt = process.sent
    assert resume["method"] == "session/resume"
    # The rules are the session's own since it was created: nothing to resend.
    assert resume["params"] == {"cwd": "/workspace", "mcpServers": [], "sessionId": "sess-prev"}
    assert select["method"] == "session/set_config_option"
    assert select["params"] == {"sessionId": "sess-prev", "configId": "model", "value": _MODEL}
    assert prompt["params"]["sessionId"] == "sess-prev"
    assert session.runtime.session_id == "sess-prev"


def test_grok_build_started_on_its_model_is_not_moved_by_the_models_it_lists(
    tmp_path,
) -> None:
    """Only an agent whose argv cannot name the model selects it from ``models``."""
    process = _AcpProcess(
        _initialized(loadSession=True, sessionCapabilities={"resume": {}}),
        _answer("session-new-2", {"sessionId": "sess-1", "models": {"currentModelId": "grok"}}),
        _answer("prompt-3", {"stopReason": "end_turn"}),
    )
    session, spawned = _session(process, tmp_path)

    session.start_turn(TurnInput(prompt="hi", model=_MODEL)).wait()

    ((argv, _env),) = spawned
    assert argv[argv.index("--model") + 1] == _MODEL
    assert [m["method"] for m in process.sent] == ["initialize", "session/new", "session/prompt"]


_NO_DIRECTORY = {"detail": "No such file or directory (os error 2)", "code": "FS_NOT_FOUND"}
_NO_ACCESS = {"detail": "Permission denied (os error 13)", "code": "FS_PERMISSION_DENIED"}


@pytest.mark.parametrize(
    ("agent", "error", "gone"),
    [
        ("grok", {"code": -32603, "message": "Path not found.", "data": _NO_DIRECTORY}, True),
        ("grok", {"code": -32603, "message": "Permission denied.", "data": _NO_ACCESS}, False),
        ("muse", {"code": -32020, "message": "session sess-prev not found"}, True),
        ("muse", {"code": -32603, "message": "internal error: acquire writer lease"}, False),
    ],
    ids=["grok-gone", "grok-unreadable", "muse-gone", "muse-lock"],
)
def test_a_refused_resume_says_whether_the_session_is_gone(tmp_path, agent, error, gone) -> None:
    process = _AcpProcess(
        _initialized(loadSession=True, sessionCapabilities={"resume": {}}),
        _answer("session-resume-2", error=error),
        _answer("session-load-3", error=error),
    )
    session, _ = _session(process, tmp_path, resume="sess-prev", agent=agent)

    with pytest.raises(DriverError) as refused:
        session.ensure_started(model=_MODEL, reasoning_effort=None)

    assert isinstance(refused.value, NativeSessionGone) is gone


@pytest.mark.parametrize("code", [-32021, -32022, -32024])
def test_muse_without_its_session_is_replaced_and_keeps_the_chat(tmp_path, code) -> None:
    """Every later prompt would fail in this process; a new one resumes the session."""
    refusal = _answer("prompt-3", error={"code": code, "message": "session is not loaded"})
    session, _ = _session(_AcpProcess(*_opened(), refusal), tmp_path, agent="muse")

    result = session.start_turn(TurnInput(prompt="hi", model=_MODEL)).wait()

    assert (result.status, result.native_turn_settled) == ("failed", True)
    assert session.retire_after_turn


def test_a_session_picked_up_by_load_drops_the_history_it_replays(tmp_path) -> None:
    process = _AcpProcess(
        _initialized(loadSession=True),
        _update("user_message_chunk", "sess-prev", content=_text("an earlier question")),
        _update("agent_message_chunk", "sess-prev", messageId="old", content=_text("earlier")),
        {"jsonrpc": "2.0", "id": "session-load-2", "result": None},
        _update("agent_message_chunk", "sess-prev", messageId="m2", content=_text("New answer.")),
        _answer("prompt-3", {"stopReason": "end_turn"}),
    )
    session, _ = _session(process, tmp_path, resume="sess-prev")

    turn = session.start_turn(TurnInput(prompt="go on", model=_MODEL))
    messages = [
        event.payload["text"] for event in turn.iter_events() if event.event_type == MESSAGE
    ]

    assert process.methods() == ["initialize", "session/load", "session/prompt"]
    assert messages == ["New answer."]


def test_a_refusal_names_the_page_it_quotes_by_its_title(tmp_path) -> None:
    page = "<!DOCTYPE html><html><head><title>520: unknown error</title></head></html>"
    error = {"code": -32603, "message": f"API error (status 520): {page}"}
    process = _AcpProcess(_initialized(), _answer("session-new-2", error=error))
    session, _ = _session(process, tmp_path, agent="grok")

    with pytest.raises(DriverError) as refused:
        session.ensure_started(model=_MODEL, reasoning_effort=None)

    assert str(refused.value).endswith("API error (status 520): 520: unknown error")


def test_an_agent_that_cannot_pick_its_session_up_is_refused(tmp_path) -> None:
    session, _ = _session(_AcpProcess(_initialized()), tmp_path, resume="sess-prev")

    with pytest.raises(DriverError, match="cannot resume"):
        session.start_turn(TurnInput(prompt="go on", model=_MODEL))


def test_another_protocol_version_is_refused(tmp_path) -> None:
    session, _ = _session(_AcpProcess(_answer("initialize-1", {"protocolVersion": 2})), tmp_path)

    with pytest.raises(DriverError, match="ACP version 1"):
        session.start_turn(TurnInput(prompt="hi", model=_MODEL))


def test_no_sign_in_ends_the_turn_with_the_way_to_sign_in(tmp_path) -> None:
    """Grok Build has no status command: its own session says nobody signed in."""
    process = _AcpProcess(
        _initialized(),
        _answer("session-new-2", error={"code": -32000, "message": "Authentication required"}),
    )
    session, _ = _session(process, tmp_path)

    with pytest.raises(SubscriptionSignInRequired) as refused:
        session.start_turn(TurnInput(prompt="hi", model=_MODEL))

    assert "Sign in to Grok" in str(refused.value)
    assert str(refused.value).endswith(f"({SIGN_IN_REQUIRED})")


def test_another_refusal_names_its_message_and_nothing_it_carries(tmp_path) -> None:
    error = {"code": -32603, "message": "Internal error", "data": {"token": "xai-secret"}}
    process = _AcpProcess(_initialized(), _answer("session-new-2", error=error))
    session, _ = _session(process, tmp_path)

    with pytest.raises(DriverError) as refused:
        session.start_turn(TurnInput(prompt="hi", model=_MODEL))

    assert not isinstance(refused.value, SubscriptionSignInRequired)
    assert str(refused.value) == "Grok Build refused session/new: Internal error"


#: How the pinned binaries answer a prompt whose model request the vendor refused.
VENDOR_ERRORS = {
    "grok-forbidden": (
        "grok",
        {
            "code": -32603,
            "message": "Internal error",
            "data": {
                "message": "API error (status 403 Forbidden): x: Your plan lacks grok-4.6",
                "http_status": 403,
            },
        },
    ),
    "grok-bad-request": (
        "grok",
        {"code": -32602, "message": "Invalid params", "data": "the request is too long"},
    ),
    "muse-forbidden": (
        "muse",
        {
            "code": -32603,
            "message": "API error 403: usage limit reached (x)",
            "data": {"error": {"kind": "modelError", "message": "API error 403"}},
        },
    ),
    "muse-signed-out": (
        "muse",
        {"code": -32000, "message": "log in to Muse before sending a prompt"},
    ),
    "antigravity-internal": ("antigravity", {"code": -32603, "message": "internal error"}),
}

#: How they answer one whose session is gone.
_LOST_SESSIONS = [
    (
        "grok",
        {
            "code": -32602,
            "message": "Invalid params",
            "data": "unknown session id: session sess-1 is not loaded in this process; "
            "call session/load or session/resume first",
        },
    ),
    (
        "grok",
        {"code": -32603, "message": "Internal error", "data": "session failed to respond"},
    ),
    (
        "muse",
        {
            "code": -32020,
            "message": "session sess-1 not found",
            "data": {"kind": "sessionNotFound", "retryable": False, "sessionId": "sess-1"},
        },
    ),
    (
        "muse",
        {
            "code": -32603,
            "message": "Resuming the session needs the session log, which was deleted",
            "data": {"kind": "internal", "reason": "session_log_lost"},
        },
    ),
    ("antigravity", {"code": -32002, "message": "Session not found: sess-1"}),
]


@pytest.mark.parametrize(("agent", "error"), VENDOR_ERRORS.values(), ids=VENDOR_ERRORS)
def test_a_refused_model_request_fails_the_turn_and_keeps_the_session(
    tmp_path, agent, error
) -> None:
    process = _AcpProcess(
        *_opened(),
        _answer("prompt-3", error=error),
        _update("agent_message_chunk", content=_text("Hello.")),
        _answer("prompt-4", {"stopReason": "end_turn"}),
    )
    session, _ = _session(process, tmp_path, agent=agent)

    failed = session.start_turn(TurnInput(prompt="hi", model=_MODEL)).wait()

    assert (failed.status, failed.native_turn_settled) == ("failed", True)
    again = session.start_turn(TurnInput(prompt="try again", model=_MODEL)).wait()
    assert (again.status, again.final_output) == ("completed", "Hello.")


@pytest.mark.parametrize(("agent", "error"), _LOST_SESSIONS)
def test_an_error_that_says_the_session_is_gone_does_not_settle_the_turn(
    tmp_path, agent, error
) -> None:
    process = _AcpProcess(*_opened(), _answer("prompt-3", error=error))
    session, _ = _session(process, tmp_path, agent=agent)

    result = session.start_turn(TurnInput(prompt="hi", model=_MODEL)).wait()

    assert (result.status, result.native_turn_settled) == ("failed", False)


@pytest.mark.parametrize("kept", [False, True])
def test_a_sign_in_that_ends_mid_chat_fails_the_turn_with_the_way_back(tmp_path, kept) -> None:
    process = _AcpProcess(
        *_opened(),
        _answer("prompt-3", error={"code": -32000, "message": "Authentication required"}),
    )
    session, _ = _session(process, tmp_path, kept=kept)

    events = list(session.start_turn(TurnInput(prompt="hi", model=_MODEL)).iter_events())

    (error,) = [event.payload["text"] for event in events if event.event_type == ERROR]
    assert "Sign in to Grok" in error and error.endswith(f"({SIGN_IN_REQUIRED})")
    assert ("Your other chats then start signed in too." in error) is kept
    assert events[-1].event_type == TURN_FAILED


def test_tools_are_reported_once_and_their_permission_is_given_once(tmp_path) -> None:
    permission = {
        "jsonrpc": "2.0",
        "id": 7,
        "method": "session/request_permission",
        "params": {
            "sessionId": "sess-1",
            "toolCall": {"toolCallId": "t1"},
            "options": [
                {"optionId": "no", "name": "Reject", "kind": "reject_once"},
                {"optionId": "always", "name": "Always allow", "kind": "allow_always"},
                {"optionId": "once", "name": "Allow", "kind": "allow_once"},
            ],
        },
    }
    read_file = {
        "jsonrpc": "2.0",
        "id": 8,
        "method": "fs/read_text_file",
        "params": {"sessionId": "sess-1", "path": "/etc/shadow"},
    }
    finished = _update(
        "tool_call_update",
        toolCallId="t1",
        status="completed",
        content=[{"type": "content", "content": _text("3 passed")}],
    )
    plan = _update(
        "plan",
        entries=[
            {"content": "Run the tests", "status": "completed", "priority": "high"},
            {"content": "Fix the failure", "status": "in_progress", "priority": "high"},
            {"content": "Commit", "status": "pending", "priority": "low"},
        ],
    )
    process = _AcpProcess(
        *_opened(),
        _update("agent_message_chunk", messageId="m1", content=_text("Running them.")),
        _update(
            "tool_call",
            toolCallId="t1",
            title="Run pytest",
            kind="execute",
            status="pending",
            rawInput={"command": "pytest -q"},
        ),
        permission,
        read_file,
        _update("tool_call_update", toolCallId="t1", status="in_progress"),
        finished,
        finished,
        plan,
        _update("agent_message_chunk", messageId="m2", content=_text("All 3 pass.")),
        _answer("prompt-3", {"stopReason": "end_turn"}),
    )
    session, _ = _session(process, tmp_path)

    turn = session.start_turn(TurnInput(prompt="test it", model=_MODEL))
    shown = _shown(list(turn.iter_events()))

    assert [event.event_type for event in shown] == [
        TURN_STARTED,
        MESSAGE,
        TOOL_USE,
        TOOL_RESULT,
        THINKING,
        MESSAGE,
        TURN_COMPLETED,
    ]
    use, result, planned = shown[2].payload, shown[3].payload, shown[4].payload
    assert use == {
        "name": "Run pytest",
        "id": "t1",
        "input": {"command": "pytest -q"},
        "kind": "execute",
    }
    assert result["tool_use_id"] == "t1" and result["name"] == "Run pytest"
    assert result["is_error"] is False and "3 passed" in str(result["content"])
    assert planned["text"] == "Plan:\n- [x] Run the tests\n- [~] Fix the failure\n- [ ] Commit"
    answers = process.answers()
    # Allowed once: nothing is remembered past this call.
    assert answers[7]["result"] == {"outcome": {"outcome": "selected", "optionId": "once"}}
    # The client offers no file system: the agent reads its own files.
    assert answers[8]["error"]["code"] == -32601
    assert turn.wait().final_output == "Running them.\n\nAll 3 pass."


def test_a_permission_with_nothing_to_allow_is_cancelled(tmp_path) -> None:
    permission = {
        "jsonrpc": "2.0",
        "id": "p1",
        "method": "session/request_permission",
        "params": {"sessionId": "sess-1", "options": [{"optionId": "no", "kind": "reject_once"}]},
    }
    process = _AcpProcess(*_opened(), permission, _answer("prompt-3", {"stopReason": "end_turn"}))
    session, _ = _session(process, tmp_path)

    session.start_turn(TurnInput(prompt="hi", model=_MODEL)).wait()

    assert process.answers()["p1"]["result"] == {"outcome": {"outcome": "cancelled"}}


def test_a_call_keeps_the_first_file_that_it_names(tmp_path) -> None:
    diff = {"type": "diff", "path": "/workspace/new.py", "newText": "b"}
    process = _AcpProcess(
        *_opened(),
        _update(
            "tool_call",
            toolCallId="t1",
            title="Read two files",
            kind="read",
            status="pending",
            locations=[{"line": 1}, {"path": "/workspace/a.py"}, {"path": "/workspace/b.py"}],
        ),
        _update("tool_call", toolCallId="t2", title="Write", kind="edit", status="pending"),
        _update("tool_call_update", toolCallId="t2", status="completed", content=[diff]),
        _update("tool_call", toolCallId="t3", title="Odd", locations=[{"path": "x" * 5000}, "a"]),
        _answer("prompt-3", {"stopReason": "end_turn"}),
    )
    session, _ = _session(process, tmp_path)

    shown = _shown(list(session.start_turn(TurnInput(prompt="go", model=_MODEL)).iter_events()))

    calls = [event for event in shown if event.event_type in (TOOL_USE, TOOL_RESULT)]
    assert [(event.event_type, event.payload.get("path")) for event in calls] == [
        (TOOL_USE, "/workspace/a.py"),
        (TOOL_USE, None),
        (TOOL_RESULT, "/workspace/new.py"),
        (TOOL_USE, None),
    ]


def test_a_failed_tool_and_a_changed_file_are_reported_as_such(tmp_path) -> None:
    process = _AcpProcess(
        *_opened(),
        _update(
            "tool_call",
            toolCallId="t1",
            title="Edit app.py",
            kind="edit",
            status="completed",
            content=[{"type": "diff", "path": "/workspace/app.py", "oldText": "a", "newText": "b"}],
        ),
        _update(
            "tool_call", toolCallId="t2", title="Run make", status="failed", rawOutput="exit 2"
        ),
        _answer("prompt-3", {"stopReason": "end_turn"}),
    )
    session, _ = _session(process, tmp_path)

    shown = _shown(list(session.start_turn(TurnInput(prompt="go", model=_MODEL)).iter_events()))

    results = [event.payload for event in shown if event.event_type == TOOL_RESULT]
    assert [result["is_error"] for result in results] == [False, True]
    assert "/workspace/app.py changed" in str(results[0]["content"])
    assert "exit 2" in str(results[1]["content"])


@pytest.mark.parametrize("reason", ["max_tokens", "refusal"])
def test_a_turn_that_stopped_short_fails_with_the_reason(tmp_path, reason) -> None:
    process = _AcpProcess(*_opened(), _answer("prompt-3", {"stopReason": reason}))
    session, _ = _session(process, tmp_path)

    events = list(session.start_turn(TurnInput(prompt="hi", model=_MODEL)).iter_events())

    (error,) = [event.payload["text"] for event in events if event.event_type == ERROR]
    assert error.startswith("Grok Build stopped:")
    assert events[-1].event_type == TURN_FAILED


def test_an_interrupt_cancels_the_prompt_and_the_turn_ends_cancelled(tmp_path) -> None:
    process = _AcpProcess(*_opened())
    session, _ = _session(process, tmp_path)
    turn = session.start_turn(TurnInput(prompt="a long job", model=_MODEL))

    turn.interrupt()
    process.feed.append(json.dumps(_answer("prompt-3", {"stopReason": "cancelled"})))

    assert process.sent[-1] == {
        "jsonrpc": "2.0",
        "method": "session/cancel",
        "params": {"sessionId": "sess-1"},
    }
    assert turn.wait().status == "cancelled"


def test_a_permission_asked_after_a_stop_is_answered_cancelled(tmp_path) -> None:
    """The agent waits for that answer before it can end the prompt."""
    process = _AcpProcess(*_opened())
    session, _ = _session(process, tmp_path)
    turn = session.start_turn(TurnInput(prompt="a long job", model=_MODEL))

    turn.interrupt()
    permission = {
        "jsonrpc": "2.0",
        "id": "p1",
        "method": "session/request_permission",
        "params": {"options": [{"kind": "allow_once", "optionId": "yes"}]},
    }
    process.feed += [
        json.dumps(permission),
        json.dumps(_answer("prompt-3", {"stopReason": "cancelled"})),
    ]

    assert turn.wait().status == "cancelled"
    assert process.answers()["p1"]["result"] == {"outcome": {"outcome": "cancelled"}}


def test_a_tools_structured_output_is_shown_as_json(tmp_path) -> None:
    output = {"ok": True, "missing": None, "out": "é"}
    process = _AcpProcess(
        *_opened(),
        _update("tool_call", toolCallId="t1", title="Run", status="completed", rawOutput=output),
        _answer("prompt-3", {"stopReason": "end_turn"}),
    )
    session, _ = _session(process, tmp_path)

    events = session.start_turn(TurnInput(prompt="go", model=_MODEL)).iter_events()

    (result,) = [event.payload for event in events if event.event_type == TOOL_RESULT]
    assert result["content"] == '{"ok": true, "missing": null, "out": "é"}'


def test_updates_for_another_session_are_not_this_chats(tmp_path) -> None:
    process = _AcpProcess(
        *_opened(),
        _update("agent_message_chunk", "sess-other", messageId="x", content=_text("not ours")),
        _update("agent_message_chunk", messageId="m1", content=_text("ours")),
        _answer("prompt-3", {"stopReason": "end_turn"}),
    )
    session, _ = _session(process, tmp_path)

    turn = session.start_turn(TurnInput(prompt="hi", model=_MODEL))
    messages = [
        event.payload["text"] for event in turn.iter_events() if event.event_type == MESSAGE
    ]

    assert messages == ["ours"]


def test_the_name_an_agent_gives_its_session_is_reported_for_the_conversations_title(
    tmp_path,
) -> None:
    """ACP's ``session_info_update`` carries it; Grok Build names its sessions itself."""
    process = _AcpProcess(
        *_opened(),
        _update("session_info_update", title=None, updatedAt="2026-12-20T04:00:00Z"),
        _update("session_info_update", title="   "),
        _update("session_info_update", "sess-other", title="Not this chat"),
        _update("agent_message_chunk", messageId="m1", content=_text("Done.")),
        _update(
            "session_info_update",
            title="Rattle language examples",
            updatedAt="2026-12-20T04:00:01Z",
        ),
        _update("session_info_update", title="x" * 500),
        _answer("prompt-3", {"stopReason": "end_turn"}),
    )
    session, _ = _session(process, tmp_path)

    turn = session.start_turn(TurnInput(prompt="write me rattle examples", model=_MODEL))
    events = _shown(list(turn.iter_events()))

    titles = [event for event in events if event.payload.get("phase") == SESSION_TITLE]
    # The runner cuts a long one once it is masked.
    assert [cut_once_masked(event.payload, SecretRedactor({})) for event in titles] == [
        {"phase": SESSION_TITLE, "title": "Rattle language examples"},
        {"phase": SESSION_TITLE, "title": "x" * 200},
    ]
    assert all(event.event_type == LIFECYCLE and event.raw_line for event in titles)
    assert [event.payload.get("text") for event in events if event.event_type == MESSAGE] == [
        "Done."
    ]
    assert turn.wait().final_output == "Done."


def test_reasoning_is_kept_to_what_the_platform_stores(tmp_path) -> None:
    process = _AcpProcess(
        *_opened(),
        _update("agent_thought_chunk", content=_text("a" * 3000)),
        _update("agent_thought_chunk", content=_text("b" * 3000)),
        _answer("prompt-3", {"stopReason": "end_turn"}),
    )
    session, _ = _session(process, tmp_path)

    turn = session.start_turn(TurnInput(prompt="think", model=_MODEL))
    (thought,) = [event.payload for event in turn.iter_events() if event.event_type == THINKING]

    # The runner cuts it once it is masked.
    assert thought[TEXT_LIMITS] == {"text": 4000}
    assert cut_once_masked(thought, SecretRedactor({}))["text"] == "a" * 3000 + "b" * 1000


def test_grok_build_is_handed_no_credential_of_any_kind(tmp_path) -> None:
    process = _AcpProcess(*_opened(), _answer("prompt-3", {"stopReason": "end_turn"}))
    session, spawned = _session(process, tmp_path)

    session.start_turn(TurnInput(prompt="hi", model=_MODEL)).wait()

    ((_argv, env),) = spawned
    assert set(env) == {
        "GROK_HOME",
        "GROK_DISABLE_API_KEY_AUTH",
        "GROK_DISABLE_AUTOUPDATER",
        "GROK_ASK_USER_QUESTION",
    }


def test_a_grok_build_chat_cannot_be_forked(tmp_path) -> None:
    assert not runtime_forks("grok") and runtime_forks("codex")
    session, _ = _session(_AcpProcess(), tmp_path)

    with pytest.raises(DriverError, match="cannot be forked"):
        session.fork_native(source_session_id="sess-1", operation_id="op", source_native_turn_no=1)
