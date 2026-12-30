"""Scripted turns of every live runtime, and well-formed lines of each to mutate.

:func:`opened_turn` starts one turn on a runtime's real session over a process
that prints what the test feeds it. ``well_formed_lines`` gives one line, or a
few, for each kind a runtime's session or parser reads, in an order a turn could send
them. :func:`mutations` replaces every field of a line, at every depth, with a
value of every JSON type.
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest import mock

from tests.support.model_urls import connection_url
from tests.support.pi_process import pi_answer

from cloud_agent_host.cli_connection import SubscriptionBaseUrl
from cloud_agent_host.drivers import LaunchContext, TurnInput
from cloud_agent_host.runtimes.live import get_driver
from cloud_agent_host.runtimes.pi import session as pi_session

if TYPE_CHECKING:
    from collections.abc import Iterator

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "agent_runtime_streams"
SESSION_ID = "native-existing"
#: The answer :func:`closing_lines` gives before it ends the turn.
ANSWER = "The answer after it."
_ACP_MODEL = "grok-4.6"


class ScriptedProcess:
    """A resident process: the lines a test feeds it out, and every line it is sent kept."""

    def __init__(self) -> None:
        self.feed: list[str] = []
        self.sent: list[str] = []

    def write_line(self, text: str) -> None:
        self.sent.append(text)

    def lines(self) -> Iterator[str]:
        while self.feed:
            yield self.feed.pop(0)

    def close_stdin(self) -> None:
        pass

    def kill(self) -> None:
        pass

    def poll(self) -> int | None:
        return None

    def wait(self) -> int:
        return 0

    def stderr_text(self) -> str:
        return ""

    def meter_records(self) -> list[Any]:
        return []


class _ScriptedPi(ScriptedProcess):
    """A pi that says it is idle, after the lines it was already fed."""

    def write_line(self, text: str) -> None:
        super().write_line(text)
        command = json.loads(text)
        if command["type"] == "get_state":
            state = {"sessionId": SESSION_ID, "isStreaming": False, "isCompacting": False}
            self.feed.append(json.dumps(pi_answer("get_state", command["id"], **state)))


class _InlinePump:
    """pi's output read on the caller's thread, where an empty feed is its end."""

    def __init__(self, _process: Any, lines: Iterator[str], *, name: str, log_ids: Any) -> None:
        del name, log_ids
        self._lines = lines

    def get(self, timeout: float | None) -> str | None:
        del timeout
        return next(self._lines, None)

    def close(self, *, drain: bool = False) -> None:
        del drain


def _fixture(name: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in (_FIXTURES / name).read_text().splitlines()]


# -- Codex -------------------------------------------------------------------


def _codex(method: str, **params: Any) -> dict[str, Any]:
    return {"method": method, "params": {"threadId": SESSION_ID, **params}}


def _codex_item(method: str, **item: Any) -> dict[str, Any]:
    return _codex(f"item/{method}", turnId="turn-a", item=item)


_CODEX_QUESTION = {
    "id": "approach",
    "header": "Approach",
    "question": "Which approach?",
    "options": [{"label": "A", "description": "First"}],
}
_CODEX_LINES = [
    _codex_item("started", type="commandExecution", id="c1", command="ls"),
    _codex("item/commandExecution/outputDelta", itemId="c1", delta="a.py\n"),
    _codex("item/commandExecution/outputDelta", itemId="c1", delta="b.py\n"),
    _codex_item(
        "completed", type="commandExecution", id="c1", aggregatedOutput="a.py\n", exitCode=1
    ),
    _codex_item("updated", type="mcpToolCall", id="m1", tool="t", server="s", arguments={"n": 1}),
    _codex_item(
        "completed", type="mcpToolCall", id="m1", error={"message": "no"}, result={"content": []}
    ),
    _codex("item/reasoning/summaryTextDelta", itemId="r1", delta="Think"),
    _codex("item/reasoning/textDelta", itemId="r1", delta="ing"),
    _codex_item("completed", type="reasoning", id="r1", summary=["First.", "Second."]),
    _codex_item(
        "completed",
        type="collabAgentToolCall",
        tool="spawnAgent",
        id="spawn-1",
        receiverThreadIds=["child-1"],
    ),
    {"method": "thread/started", "params": {"thread": {"id": "child-1"}}},
    _codex("item/agentMessage/delta", itemId="a1", delta="Do"),
    _codex_item("completed", type="agentMessage", id="a1", text="Done."),
    _codex(
        "thread/tokenUsage/updated",
        turnId="turn-a",
        tokenUsage={
            "last": {
                "inputTokens": 3,
                "outputTokens": 2,
                "cachedInputTokens": 1,
                "cacheWriteInputTokens": 0,
                "reasoningOutputTokens": 1,
            },
            "total": {"totalTokens": 5},
        },
    ),
    _codex("turn/diff/updated", diff="--- a\n+++ b\n"),
    _codex("error", willRetry=True, error={"message": "again, url: http://x"}),
    _codex("error", willRetry=False, error={"message": "refused, url: http://x"}),
    {
        "id": 41,
        **_codex("item/tool/requestUserInput", turnId="turn-a", questions=[_CODEX_QUESTION]),
    },
    _codex("serverRequest/resolved", requestId=41),
    {"id": "late-1", "result": {"ok": True}},
    {"id": "steer-9", "result": {"turnId": "turn-a"}},
    {"id": "late-2", "error": {"code": -1, "message": "no"}},
]
_CODEX_END = _codex("turn/completed", turn={"id": "turn-a", "status": "completed"})


# -- OpenCode and Kilo -------------------------------------------------------


def _bridge_event(event_type: str, **properties: Any) -> dict[str, Any]:
    event = {"type": event_type, "properties": properties}
    return {"bridge": "event", "turn_id": "turn-1", "event": event}


def _bridge_part(**part: Any) -> dict[str, Any]:
    return _bridge_event("message.part.updated", part=part)


def _bridge_delta(part_id: str, delta: str) -> dict[str, Any]:
    return _bridge_event("message.part.delta", partID=part_id, field="text", delta=delta)


_BRIDGE_LINES = [
    _bridge_event("message.updated", info={"id": "u1", "role": "user"}),
    _bridge_part(type="text", id="p0", messageID="u1", text="A summary.", synthetic=True),
    _bridge_event("message.updated", info={"id": "m1", "role": "assistant"}),
    _bridge_part(type="reasoning", id="p1", messageID="m1", text=""),
    _bridge_delta("p1", "Think"),
    _bridge_delta("p1", "ing"),
    _bridge_part(type="reasoning", id="p1", messageID="m1", text="Thinking", time={"end": 2}),
    _bridge_part(type="tool", id="p2", callID="c1", tool="bash", state={"status": "pending"}),
    _bridge_part(
        type="tool",
        id="p2",
        callID="c1",
        tool="bash",
        state={"status": "running", "input": {"command": "ls"}},
    ),
    _bridge_part(
        type="tool",
        id="p2",
        callID="c1",
        tool="bash",
        state={"status": "completed", "input": {"command": "ls"}, "output": "a.py"},
    ),
    _bridge_part(
        type="tool",
        id="p2",
        callID="c1",
        tool="bash",
        state={"status": "completed", "output": "a.py", "time": {"compacted": 3}},
    ),
    _bridge_part(
        type="tool", id="p3", callID="c2", tool="task", state={"status": "error", "error": "no"}
    ),
    _bridge_part(type="text", id="p4", messageID="m1", text=""),
    _bridge_delta("p4", "Done"),
    _bridge_part(type="text", id="p4", messageID="m1", text="Done.", time={"end": 4}),
    _bridge_event(
        "question.asked",
        id="que-1",
        sessionID=SESSION_ID,
        questions=[
            {
                "header": "Approach",
                "question": "Which approach?",
                "options": [{"label": "A", "description": "First"}],
            }
        ],
    ),
    _bridge_event("question.replied", requestID="que-1"),
    _bridge_event("session.error", error={"name": "E", "data": {"message": "refused"}}),
    {
        "bridge": "context",
        "turn_id": "turn-1",
        "context": {
            "entries": [
                {
                    "category": "instructions",
                    "label": "AGENTS.md",
                    "ascii": 4,
                    "cjk": 0,
                    "other": 0,
                    "chars": 4,
                    "preview": "Read",
                    "ref": {"path": "AGENTS.md"},
                    "pruned": True,
                }
            ],
            "excluded": {"messages": 1},
            "messages": 2,
            "provider": "p",
        },
    },
    {"bridge": "context", "turn_id": "turn-1", "status": "failed", "detail": "no"},
    {"bridge": "question_answered", "id": "question-2"},
    {"bridge": "command_error", "id": "question-2", "detail": "no"},
    _bridge_event(
        "session.status",
        status={"type": "retry", "attempt": 1, "message": "Overloaded", "next": 1},
    ),
    _bridge_event("session.compacted"),
]
_BRIDGE_END = {"bridge": "settled", "turn_id": "turn-1", "status": "completed"}


# -- pi ----------------------------------------------------------------------


def _pi_update(**update: Any) -> dict[str, Any]:
    return {"type": "message_update", "assistantMessageEvent": update}


#: pi takes the prompt, without which no turn has begun.
_PI_ACCEPTS = pi_answer("prompt", "prompt-2")
_PI_END = {
    "type": "agent_end",
    "willRetry": False,
    "messages": [{"role": "assistant", "stopReason": "stop", "errorMessage": None}],
}
_PI_LINES = [
    {"type": "session", "version": 3, "id": SESSION_ID},
    _PI_ACCEPTS,
    {"type": "message_start", "message": {"role": "assistant"}},
    _pi_update(type="thinking_delta", contentIndex=0, delta="Th"),
    _pi_update(type="thinking_end", contentIndex=0, content="Thinking"),
    _pi_update(type="text_delta", contentIndex=1, delta="Do"),
    _pi_update(type="text_end", contentIndex=1, content="Done."),
    _pi_update(
        type="toolcall_end",
        contentIndex=2,
        toolCall={"id": "c1", "name": "session__a__t", "arguments": {"command": "ls"}},
    ),
    {
        "type": "message_end",
        "message": {
            "role": "assistant",
            "responseId": "resp-1",
            "model": "m",
            "usage": {
                "input": 3,
                "output": 2,
                "cacheRead": 1,
                "cacheWrite": 0,
                "totalTokens": 5,
            },
        },
    },
    {"type": "tool_execution_end", "toolCallId": "c1", "isError": False},
    {
        "type": "message_end",
        "message": {
            "role": "toolResult",
            "toolCallId": "c1",
            "toolName": "bash",
            "isError": True,
            "content": [{"type": "text", "text": "a.py"}],
        },
    },
    {
        "type": "message_end",
        "message": {
            "role": "custom",
            "customType": "note",
            "content": [{"type": "text", "text": "A note."}],
        },
    },
    {"type": "message_end", "message": {"role": "user", "content": "go"}},
    {"type": "compaction_start", "reason": "threshold"},
    {
        "type": "compaction_end",
        "reason": "threshold",
        "aborted": False,
        "willRetry": False,
        "errorMessage": "late",
        "result": {"tokensBefore": 9, "summary": "So far."},
    },
    {"type": "auto_retry_start", "attempt": 1, "maxAttempts": 3, "delayMs": 5, "errorMessage": "e"},
    {**_PI_END, "willRetry": True},
    {"type": "something_new"},
]


# -- the agents over ACP -----------------------------------------------------


def _acp_update(kind: str, /, **update: Any) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "method": "session/update",
        "params": {"sessionId": SESSION_ID, "update": {"sessionUpdate": kind, **update}},
    }


def _acp_answer(request_id: str, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


_ACP_LINES = [
    _acp_update("agent_thought_chunk", content={"type": "text", "text": "Thinking"}),
    _acp_update("agent_message_chunk", messageId="m1", content={"type": "text", "text": "On it."}),
    _acp_update(
        "tool_call",
        toolCallId="t1",
        title="Run",
        kind="execute",
        status="pending",
        rawInput={"command": "ls"},
    ),
    {
        "jsonrpc": "2.0",
        "id": "perm-1",
        "method": "session/request_permission",
        "params": {
            "sessionId": SESSION_ID,
            "options": [
                {"optionId": "a", "kind": "allow_always"},
                {"optionId": "o", "kind": "allow_once"},
            ],
        },
    },
    {"jsonrpc": "2.0", "id": "fs-1", "method": "fs/read_text_file", "params": {"path": "a"}},
    _acp_update(
        "tool_call_update",
        toolCallId="t1",
        status="completed",
        content=[
            {"type": "content", "content": {"type": "text", "text": "a.py"}},
            {"type": "diff", "path": "a.py"},
        ],
        rawOutput={"code": 0},
    ),
    _acp_update("plan", entries=[{"content": "Fix it", "status": "completed"}]),
    _acp_update("session_info_update", title="A name"),
    _acp_update("usage_update", used=3),
]
_ACP_END = _acp_answer("prompt-3", {"stopReason": "end_turn"})


# -- Claude Code -------------------------------------------------------------


def _claude(kind: str, **fields: Any) -> dict[str, Any]:
    return {"type": kind, "session_id": SESSION_ID, "parent_tool_use_id": None, **fields}


def _claude_said(*blocks: dict[str, Any], **fields: Any) -> dict[str, Any]:
    message = {"id": "msg_1", "content": list(blocks), "usage": {"input_tokens": 3}}
    return _claude("assistant", message=message, **fields)


def _claude_stream(**event: Any) -> dict[str, Any]:
    return _claude("stream_event", event=event)


_CLAUDE_INIT = _claude(
    "system",
    subtype="init",
    model="m",
    claude_code_version="2",
    tools=["Bash"],
    mcp_servers=[{"name": "session", "status": "connected"}],
    permissionMode="bypassPermissions",
)
_CLAUDE_END = _claude(
    "result",
    subtype="success",
    is_error=False,
    terminal_reason="completed",
    result="Done.",
    errors=["none"],
    usage={"input_tokens": 3, "output_tokens": 2},
    modelUsage={"m": {"contextWindow": 200000}},
    num_turns=1,
    total_cost_usd=0.1,
)
_CLAUDE_LINES = [
    _CLAUDE_INIT,
    _claude("user", isReplay=True, message={"content": [{"type": "text", "text": "go"}]}),
    _claude_stream(type="message_start", message={"id": "msg_1"}),
    _claude_stream(type="content_block_start", index=0, content_block={"type": "text"}),
    _claude_stream(type="content_block_delta", index=0, delta={"type": "text_delta", "text": "Do"}),
    _claude_said({"type": "text", "text": "Done."}),
    _claude_stream(type="message_delta", usage={"output_tokens": 7}),
    _claude_said({"type": "thinking", "thinking": "Thinking"}),
    _claude_said({"type": "tool_use", "id": "c1", "name": "Bash", "input": {"command": "ls"}}),
    _claude(
        "user",
        message={
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "c1",
                    "is_error": True,
                    "content": [{"type": "text", "text": "a.py"}],
                }
            ]
        },
        tool_use_result={"stdout": "a.py"},
    ),
    _claude("rate_limit_event", rate_limit_info={"status": "allowed"}),
    _claude("system", subtype="api_retry", attempt=1, max_retries=3, retry_delay_ms=5),
    _claude("system", subtype="session_title_changed", title="A name"),
    _claude(
        "system",
        subtype="compact_boundary",
        compact_metadata={
            "trigger": "auto",
            "pre_tokens": 9,
            "post_tokens": 3,
            "preserved_segment": {"anchor_uuid": "anchor-1"},
        },
    ),
    _claude(
        "user",
        uuid="anchor-1",
        isSynthetic=True,
        message={"content": [{"type": "text", "text": "So far."}]},
    ),
    _claude("user", isMeta=True, message={"content": "A skill's body."}),
    _claude(
        "system",
        subtype="background_tasks_changed",
        tasks=[{"task_id": "b1", "task_type": "local_bash"}],
    ),
    _claude("system", subtype="task_notification", task_id="b1", status="completed"),
    _claude(
        "user",
        isReplay=True,
        origin={"kind": "task-notification"},
        message={"content": "<task-notification>\n<task-id>b1</task-id>"},
    ),
    _claude("something_new"),
    _claude("tool_progress", tool_use_id="c1"),
    *_fixture("claude_question_control_contract.jsonl")[:1],
    {"type": "control_cancel_request", "request_id": "question-native-1"},
    *_fixture("claude_plan_control_contract.jsonl")[:1],
    {
        "type": "control_request",
        "request_id": "perm-1",
        "request": {"subtype": "can_use_tool", "tool_name": "Bash", "decision_reason": "rm"},
    },
    {"type": "control_response", "response": {"request_id": "list-models", "response": {}}},
]


@dataclass(frozen=True)
class _Script:
    """What a runtime's process prints: before a turn, during one, and to end it."""

    driver: str
    opening: list[dict[str, Any]]
    lines: list[dict[str, Any]]
    end: dict[str, Any]
    #: ``ANSWER``, said after everything else.
    answer: list[dict[str, Any]]
    model: str = "m"
    model_base_url: str = ""


def _bridge_script(driver: str) -> _Script:
    return _Script(
        driver,
        [{"bridge": "ready", "session_id": SESSION_ID}],
        _BRIDGE_LINES,
        _BRIDGE_END,
        [
            _bridge_event("message.updated", info={"id": "last", "role": "assistant"}),
            _bridge_part(type="text", id="last-part", messageID="last", text=ANSWER),
        ],
    )


_SCRIPTS = {
    "codex": _Script(
        "codex",
        [
            {"id": "initialize-1", "result": {}},
            {"id": "thread-2", "result": {"thread": {"id": SESSION_ID}}},
            {"id": "turn-3", "result": {"turn": {"id": "turn-a"}}},
        ],
        _CODEX_LINES,
        _CODEX_END,
        [_codex_item("completed", type="agentMessage", id="last", text=ANSWER)],
    ),
    "opencode": _bridge_script("opencode"),
    "kilo": _bridge_script("kilo"),
    "pi": _Script(
        "pi",
        [],
        _PI_LINES,
        _PI_END,
        [
            _PI_ACCEPTS,
            _pi_update(type="text_end", contentIndex=9, content=ANSWER),
            {"type": "message_end", "message": {"role": "assistant"}},
        ],
    ),
    "grok": _Script(
        "grok",
        [
            _acp_answer("initialize-1", {"protocolVersion": 1}),
            _acp_answer("session-new-2", {"sessionId": SESSION_ID}),
        ],
        _ACP_LINES,
        _ACP_END,
        [
            # Ends the block being gathered, so the answer is one of its own.
            _acp_update("tool_call", toolCallId="last", title="Look"),
            _acp_update("agent_message_chunk", content={"type": "text", "text": ANSWER}),
        ],
        model=_ACP_MODEL,
        model_base_url=SubscriptionBaseUrl("https://cli-chat-proxy.grok.com"),
    ),
    "claude-code": _Script(
        "claude-code",
        [],
        _CLAUDE_LINES,
        _CLAUDE_END,
        [
            # No agent is left running, and every notification has been read.
            _claude("system", subtype="background_tasks_changed", tasks=[]),
            _CLAUDE_INIT,
            _claude("user", isReplay=True, message={"content": "go"}),
            _claude_said({"type": "text", "text": ANSWER}),
        ],
    ),
}
RUNTIME_IDS = tuple(_SCRIPTS)

#: The lines of each runtime that only report, by their place in its lines;
#: every other one must fail its turn when it cannot be read.
REPORTS: dict[str, set[int]] = {
    # Not: the question, its resolution, the answers and errors, the thread's
    # start, and the whole message. Deltas are merged before the guard.
    "codex": {0, 3, 4, 5, 8, 9, 11, 13, 14},
    # The updates of the reasoning and tool parts, the context reports, a repeated
    # model request and a compaction.
    "opencode": {3, 6, 7, 8, 9, 10, 11, 18, 19, 22, 23},
    "kilo": {3, 6, 7, 8, 9, 10, 11, 18, 19, 22, 23},
    # Not: the session, the answer to the prompt, and the answer's own blocks.
    "pi": {3, 4, 5, 7, 10, 11, 13, 14, 15},
    # The tool call and its update, the plan and the session's name.
    "grok": {2, 5, 6, 7},
    # Not: the init line, the assistant's messages, the kinds nobody knows, and
    # the control requests. Replays are read before the guard.
    "claude-code": {2, 3, 4, 6, 9, 10, 11, 12, 13, 14, 15, 16, 17},
}


def well_formed_lines(runtime_id: str) -> list[dict[str, Any]]:
    """One line or more of each kind ``runtime_id``'s process prints in a turn, not its end."""
    return copy.deepcopy(_SCRIPTS[runtime_id].lines)


def closing_lines(runtime_id: str) -> list[dict[str, Any]]:
    """The turn's answer, :data:`ANSWER`, and the line that ends it."""
    script = _SCRIPTS[runtime_id]
    return copy.deepcopy([*script.answer, script.end])


def opened_session(runtime_id: str, state_dir: str) -> tuple[ScriptedProcess, Any]:
    """The runtime's real live session, its process started and ready for one turn."""
    script = _SCRIPTS[runtime_id]
    process = _ScriptedPi() if runtime_id == "pi" else ScriptedProcess()
    process.feed = [json.dumps(line) for line in script.opening]
    context = LaunchContext(
        workdir="/w",
        model_base_url=script.model_base_url or connection_url(runtime_id),
        credential="" if runtime_id == "grok" else "agr",
        state_dir=state_dir,
        spawn_live=lambda _argv, _env: process,  # type: ignore[arg-type, return-value]
        member_config_dir="/home/agent/member",
    )
    session = get_driver(script.driver).launch_live(context)
    with mock.patch.object(pi_session, "pump_process", _InlinePump):
        session.ensure_started(model=script.model, reasoning_effort=None)
    return process, session


def opened_turn(runtime_id: str, state_dir: str) -> tuple[ScriptedProcess, Any]:
    """A turn running on the runtime's real session, and its process."""
    process, session = opened_session(runtime_id, state_dir)
    return process, session.start_turn(turn_input(runtime_id))


def turn_input(runtime_id: str) -> TurnInput:
    """The prompt every scripted turn is given."""
    return TurnInput(prompt="go", model=_SCRIPTS[runtime_id].model)


#: A value of every JSON type, plain and awkward: ``1e999`` and ``NaN`` are read
#: as numbers that are no integer, and a lone surrogate as text that is no UTF-8.
VALUES: tuple[Any, ...] = (
    None,
    True,
    False,
    0,
    -1,
    7,
    10**400,
    1.5,
    float("inf"),
    float("nan"),
    "",
    "x",
    "\ud800",
    [],
    [1],
    ["x"],
    [{"type": "x"}],
    {},
    {"x": 1},
    {"type": ["x"]},
)


#: Stands for a field taken out, among the values :func:`mutations` gives.
REMOVED = object()


def _paths(value: Any, path: tuple[Any, ...] = ()) -> Iterator[tuple[Any, ...]]:
    items: Any = ()
    if isinstance(value, dict):
        items = value.items()
    elif isinstance(value, list):
        items = enumerate(value)
    for key, item in items:
        yield (*path, key)
        yield from _paths(item, (*path, key))


def mutations(
    line: dict[str, Any],
) -> Iterator[tuple[tuple[Any, ...], list[tuple[Any, dict[str, Any]]]]]:
    """For each field of ``line``, each of ``VALUES`` and ``REMOVED``, with the line it makes."""
    for path in _paths(line):
        mutated = []
        for value in (*VALUES, REMOVED):
            changed = copy.deepcopy(line)
            holder = changed
            for key in path[:-1]:
                holder = holder[key]
            if value is REMOVED:
                del holder[path[-1]]
            else:
                holder[path[-1]] = copy.deepcopy(value)
            mutated.append((value, changed))
        yield path, mutated


__all__ = [
    "ANSWER",
    "REMOVED",
    "REPORTS",
    "RUNTIME_IDS",
    "SESSION_ID",
    "VALUES",
    "ScriptedProcess",
    "closing_lines",
    "mutations",
    "opened_session",
    "opened_turn",
    "turn_input",
    "well_formed_lines",
]
