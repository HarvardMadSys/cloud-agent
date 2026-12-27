"""What an agent over ACP reports in its own way: tool calls, session names and token usage.

The lines are cut from those of the pinned binaries: Grok Build 1.0.92, Muse Code 1.4.25 and
Antigravity 1.5.25.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from tests.support.context_cuts import profile_at_every_cut
from tests.unit.test_acp_session import (
    _MODEL,
    _AcpProcess,
    _answer,
    _opened,
    _session,
    _shown,
    _text,
    _update,
)

from cloud_agent.domain.thread_stats import reduce_attempts, rollup_normalized_input_tokens
from cloud_agent_host.drivers import DriverError, TurnInput
from cloud_agent_host.runtimes.events import MESSAGE, TOOL_RESULT, TOOL_USE, USAGE
from cloud_agent_shared.event_payloads import SESSION_TITLE

if TYPE_CHECKING:
    from cloud_agent_host.harness_event import HarnessEvent

_FILE = "/workspace/a.txt"


def _events(tmp_path, *lines: dict, agent: str = "grok") -> list[HarnessEvent]:
    session, _ = _session(_AcpProcess(*_opened(), *lines), tmp_path, agent=agent)
    turn = session.start_turn(TurnInput(prompt="Fix the login page", model=_MODEL))
    return _shown(list(turn.iter_events()))


def _rows(events: list[HarnessEvent]) -> list[dict[str, Any]]:
    return [event.payload for event in events if event.event_type in {TOOL_USE, TOOL_RESULT}]


def _done(**result: Any) -> dict:
    return _answer("prompt-3", {"stopReason": "end_turn", **result})


def _call(call_id: str, name: str, **raw_input: Any) -> dict:
    """Grok's call, which carries no kind."""
    return _update("tool_call", toolCallId=call_id, title=name, rawInput=raw_input)


def _more(call_id: str, **fields: Any) -> dict:
    return _update("tool_call_update", toolCallId=call_id, **fields)


def _printed(text: str) -> list[dict]:
    return [{"type": "content", "content": _text(text)}]


def _ran(call_id: str, text: str, prompt_text: str, code: int) -> dict:
    raw = {"type": "Bash", "output": [104, 105], "output_for_prompt": prompt_text}
    return _more(
        call_id, status="completed", content=_printed(text), rawOutput={**raw, "exit_code": code}
    )


def test_a_grok_call_is_shown_with_what_its_next_update_adds(tmp_path) -> None:
    rows = _rows(
        _events(
            tmp_path,
            _call("c1", "read_file", target_file=_FILE),
            _more(
                "c1",
                kind="read",
                title=f"Read `{_FILE}`",
                locations=[{"path": _FILE}],
                rawInput={"variant": "ReadFile", "target_file": _FILE},
            ),
            _more("c1", status="completed", content=_printed("one")),
            _done(),
        )
    )

    named = {"name": f"Read `{_FILE}`", "path": _FILE}
    assert rows == [
        {**named, "id": "c1", "input": {"target_file": _FILE}, "kind": "read"},
        {**named, "tool_use_id": "c1", "is_error": False, "content": "one"},
    ]


def test_a_grok_command_shows_its_exit_code_and_no_json(tmp_path) -> None:
    use, failed, _, silent = _rows(
        _events(
            tmp_path,
            _call("c1", "run_terminal_command", command="pytest", description="Run tests"),
            _more("c1", kind="execute", title="Execute `pytest`", locations=[]),
            _more("c1", status="in_progress", rawOutput={"type": "Bash", "exit_code": 0}),
            _ran("c1", "1 failed\n", "exit: 3\n1 failed\n", 3),
            _call("c2", "run_terminal_command", command="true"),
            _more("c2", kind="execute", title="Execute `true`"),
            _ran("c2", "", "exit: 0\n", 0),
            _done(),
        )
    )

    assert (use["kind"], use["input"]["command"]) == ("execute", "pytest")
    assert (failed["is_error"], failed["content"]) == (True, "exit: 3\n1 failed\n")
    assert (silent["is_error"], silent["content"]) == (False, "")


_BACKGROUND = {"command": "make", "status": "failed", "exit_code": 4, "output": "one\n"}
_RUNNING = {"command": "serve", "status": "running", "exit_code": None, "output": ""}
_UNKNOWN = {"command": "", "status": "not_found", "output": "Task t9 not found."}


@pytest.mark.parametrize(
    ("raw", "text"),
    [
        ({"type": "ListDir", "Content": {"content": "- a.txt"}}, "- a.txt"),
        (
            {"type": "Todo", "TodosUpdated": {"summary_for_prompt": "- [pending] c"}},
            "- [pending] c",
        ),
        ({"type": "ListDir", "NotFound": "/x does not exist."}, "/x does not exist."),
        ({"type": "TaskOutput", "Result": _BACKGROUND}, "failed, exit code 4\none"),
        (
            {"type": "TaskOutput", "MultiResult": {"results": [_BACKGROUND, _RUNNING]}},
            "make: failed, exit code 4\none\n\nserve: running",
        ),
        (
            {"type": "TaskOutput", "MultiResult": {"results": [_RUNNING, _UNKNOWN]}},
            "serve: running\n\nnot_found\nTask t9 not found.",
        ),
        ({"type": "TaskOutput", "Result": {"exit_code": 0, "output": "one"}}, "exit code 0\none"),
        ({"type": "TaskOutput", "TaskNotFound": "Task t9 not found."}, "Task t9 not found."),
        ({"type": "KillTask", "Result": {"message": "Terminated."}}, "Terminated."),
        ({"type": "Monitor", "taskId": "t1", "timeoutMs": 9}, "Monitor t1 started."),
        ({"type": "SchedulerCreate", "humanSchedule": "every hour"}, "Scheduled every hour."),
        ({"type": "SchedulerDelete", "success": True, "message": "Deleted."}, "Deleted."),
        (
            {"type": "SchedulerList", "tasks": [{"intervalHuman": "every hour", "prompt": "x"}]},
            "every hour: x",
        ),
        ({"type": "SchedulerList", "tasks": []}, "No scheduled tasks."),
        ({"type": "Workflow", "run_id": "w1", "message": "Started."}, "Started."),
        # A field that is missing leaves the text without it.
        ({"type": "Monitor", "timeoutMs": 9}, "Monitor started."),
        ({"type": "SchedulerCreate", "taskId": "s1"}, "Scheduled."),
        ({"type": "SchedulerList", "tasks": [{"prompt": "x"}]}, "x"),
        ({"type": "Workflow", "run_id": "w1"}, "Workflow started."),
        # A failure is no success without a field.
        ({"type": "Monitor", "SpawnFailed": "no shell"}, "no shell"),
        ({"type": "SchedulerList", "error": "no store", "tasks": []}, "no store"),
        # A shape this version does not have is shown as it came.
        ({"type": "SchedulerDelete", "id": "s1"}, '{"type": "SchedulerDelete", "id": "s1"}'),
        ({"type": "SchedulerList", "tasks": [{}]}, '{"type": "SchedulerList", "tasks": [{}]}'),
        ({"type": "Other", "n": 1}, '{"type": "Other", "n": 1}'),
    ],
)
def test_the_text_that_only_groks_raw_output_has_is_shown(tmp_path, raw, text) -> None:
    *_, result = _rows(
        _events(
            tmp_path,
            _call("c1", "list_dir"),
            _more("c1", kind="other", title="List"),
            _more("c1", status="completed", rawOutput=raw),
            _done(),
        )
    )

    assert result["content"] == text


@pytest.mark.parametrize(
    "after",
    [
        [_update("agent_message_chunk", content=_text("Done."))],
        [_more("c1", status="failed")],
        [_call("c2", "grep"), _more("c2", kind="search")],
        [],
    ],
    ids=["text", "its result", "another call", "the end"],
)
def test_a_call_that_gets_no_kind_is_shown_in_its_place(tmp_path, after) -> None:
    events = _events(tmp_path, _call("c1", "todo_write"), *after, _done())

    first = next(event for event in events if event.event_type in {TOOL_USE, MESSAGE})
    assert (first.payload["name"], first.payload["id"]) == ("todo_write", "c1")
    assert "kind" not in first.payload
    assert sum(event.payload.get("id") == "c1" for event in events) == 1


def test_a_call_held_for_its_kind_is_shown_when_the_agent_dies(tmp_path) -> None:
    session, _ = _session(_AcpProcess(*_opened(), _call("c1", "deploy", env="x")), tmp_path)
    turn = session.start_turn(TurnInput(prompt="go", model=_MODEL))
    events: list[HarnessEvent] = []

    with pytest.raises(DriverError):
        events.extend(turn.iter_events())
    assert [row["name"] for row in _rows(events)] == ["deploy"]


def test_a_grok_search_that_finds_nothing_has_not_failed(tmp_path) -> None:
    raw = {"type": "GrepSearch", "stdout": [], "exit_code": 1, "match_count": 0}
    found = _more("c1", status="completed", content=_printed("found 0 matches"), rawOutput=raw)
    result = _rows(_events(tmp_path, _call("c1", "grep", pattern="x"), found, _done()))[1]

    assert (result["is_error"], result["content"]) == (False, "found 0 matches")


def test_a_file_named_after_the_call_was_shown_comes_with_its_result(tmp_path) -> None:
    use, result = _rows(
        _events(
            tmp_path,
            _update("tool_call", toolCallId="c1", title="Edit", kind="edit"),
            _more("c1", locations=[{"path": "/workspace/old.txt"}]),
            _more("c1", locations=[{"path": _FILE}]),
            _more("c1", status="completed"),
            _done(),
        )
    )

    assert "path" not in use
    assert result["path"] == _FILE


def test_an_antigravity_command_that_failed_is_shown_as_failed(tmp_path) -> None:
    text = "Command exited with code 3.\n\nCommand output:\nhi\n"
    _, result = _rows(
        _events(
            tmp_path,
            _update("tool_call", toolCallId="c1", title="echo hi; exit 3", kind="execute"),
            _more(
                "c1",
                status="completed",
                content=_printed(text),
                rawOutput={"output": text, "exit_code": 3},
            ),
            _done(),
            agent="antigravity",
        )
    )

    assert (result["is_error"], result["content"]) == (True, text)


@pytest.mark.parametrize(("agent", "titles"), [("muse", []), ("grok", ["earthy-mizar"])])
def test_the_random_name_of_a_muse_session_is_no_title(tmp_path, agent, titles) -> None:
    line = _update("session_info_update", title="earthy-mizar")
    events = _events(tmp_path, line, _done(), agent=agent)

    named = [event.payload for event in events if event.payload.get("phase") == SESSION_TITLE]
    assert [payload["title"] for payload in named] == titles


_GROK_USAGE = {
    "inputTokens": 1000,
    "outputTokens": 50,
    "totalTokens": 1050,
    "cachedReadTokens": 100,
    "cacheCreationTokens": 0,
    "reasoningTokens": 5,
}
_ANTIGRAVITY_USAGE = {
    "inputTokens": 900,
    "outputTokens": 50,
    "cachedReadTokens": 100,
    "cachedWriteTokens": 0,
    "thoughtTokens": 5,
    "totalTokens": 1050,
}


def _prompt_ended(session_id: str = "sess-1", **fields: Any) -> dict:
    update = {"sessionUpdate": "turn_completed", "prompt_id": "p1", "usage": _GROK_USAGE, **fields}
    return {
        "jsonrpc": "2.0",
        "method": "_x.ai/session_notification",
        "params": {"sessionId": session_id, "update": update},
    }


@pytest.mark.parametrize(
    ("agent", "lines", "prompts"),
    [
        ("grok", [_prompt_ended(), _done(_meta={"usage": _GROK_USAGE})], 1),
        # A subagent's session of its own, and a prompt that Grok gives itself in the turn.
        ("grok", [_prompt_ended("sess-subagent"), _prompt_ended(), _prompt_ended(), _done()], 2),
        (
            "grok",
            [
                _prompt_ended(stop_reason="error"),
                _answer("prompt-3", error={"code": -32603, "message": "refused"}),
            ],
            1,
        ),
        ("antigravity", [_done(usage=_ANTIGRAVITY_USAGE)], 1),
        # Cancelled though nobody stopped it, which fails the turn.
        (
            "antigravity",
            [
                _update("agent_message_chunk", content=_text("I look")),
                _done(stopReason="cancelled", usage=_ANTIGRAVITY_USAGE),
            ],
            1,
        ),
        ("antigravity", [_done(usage={"inputTokens": 900})], 0),
        ("muse", [_done()], 0),
    ],
    ids=["grok", "grok's own prompt", "failed", "antigravity", "cut short", "incomplete", "muse"],
)
def test_the_tokens_of_each_prompt_are_counted_once(tmp_path, agent, lines, prompts) -> None:
    events = _events(tmp_path, *lines, agent=agent)

    stored = [
        {"id": seq, "attempt_id": 1, "seq": seq, "event_type": USAGE, "payload": event.payload}
        for seq, event in enumerate(events, start=1)
        if event.event_type == USAGE
    ]
    rollups = reduce_attempts(stored)
    whole_input = rollup_normalized_input_tokens(runtime=agent, rollups=rollups)
    assert whole_input == (1000 * prompts or None)
    assert [rollup.output_tokens for rollup in rollups] == ([50 * prompts] if prompts else [])
    # What a prompt spent over its calls is not the size of one request.
    if stored:
        assert not profile_at_every_cut(stored)["requests"]
