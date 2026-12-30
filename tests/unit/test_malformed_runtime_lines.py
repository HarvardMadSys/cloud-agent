"""What a turn does with a line whose fields hold values of the wrong type."""

from __future__ import annotations

import json
import logging
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.runtime_lines import (
    ANSWER,
    REMOVED,
    REPORTS,
    RUNTIME_IDS,
    SESSION_ID,
    closing_lines,
    mutations,
    opened_turn,
    well_formed_lines,
)

from cloud_agent_host import drivers
from cloud_agent_host.cli_events.normalized_event import RAW
from cloud_agent_host.manager_api import turns
from cloud_agent_shared.event_payloads import parsed_cli_line

if TYPE_CHECKING:
    from collections.abc import Iterator

_OWNER = SimpleNamespace(
    take_reported_checkpoint=lambda *_args: None,
    complete_turn=lambda *_args: None,
    abort_turn=lambda *_args: None,
)

#: The fields that say what kind of line one is. Without them nobody can know
#: that it only reported, so the turn fails.
_KIND_FIELDS = {
    ("bridge",),
    ("event",),
    ("event", "type"),
    ("event", "properties"),
    ("event", "properties", "part"),
    ("event", "properties", "part", "type"),
    ("method",),
    ("params",),
    ("params", "item"),
    ("params", "item", "type"),
    ("params", "update"),
    ("params", "update", "sessionUpdate"),
    ("type",),
    ("assistantMessageEvent",),
    ("assistantMessageEvent", "type"),
    # And whose they are, or whether they count here at all: what a background
    # task's end or a subagent's work means to the turn hangs on these.
    ("turn_id",),
    ("subtype",),
    ("params", "sessionId"),
    ("parent_tool_use_id",),
    ("task_id",),
    ("status",),
}


#: Fields that may hold a type other than the one the well-formed line shows.
_ALSO_RIGHT = {
    ("params", "update", "content"): list,  # An ACP content block, or a list of them.
    ("message", "content"): list,  # A Claude user's message: text, or blocks.
    ("parent_tool_use_id",): str,  # A subagent's line, where null is the conversation's.
    # Null for "no", as a missing one is: a CLI may write it on every such line.
    ("willRetry",): type(None),
    ("isReplay",): type(None),
}


def _outcome(runtime_id: str, state_dir: str, lines: list[Any]) -> tuple[str, str]:
    """How a turn whose process prints ``lines`` and then nothing ends, and its answer.

    A line that is text is one already encoded.
    """
    process, turn = opened_turn(runtime_id, state_dir)
    process.feed += [line if isinstance(line, str) else json.dumps(line) for line in lines]
    frames = turns._TurnStream(
        _OWNER,  # type: ignore[arg-type]
        "athr_1",
        "lease",
        turn,
    ).frames()
    *_, last = [json.loads(frame) for frame in frames if frame]
    if last["kind"] == "error" and "could not be read" in last["detail"]:
        return "unreadable", ""
    if last["kind"] == "error" and "different native session" in last["detail"]:
        return "another session", ""
    if not turn._saw_result:
        return "waiting", ""
    assert last["kind"] == "result", last["detail"]
    return last["status"], turn.wait().final_output


class _InlinePump:
    """An ``OutputPump`` that reads its values on the caller's thread, one per ``get``.

    The pump's thread hands each event over in turn, which costs the thousands of
    mutated turns far more than reading their lines. Its own tests cover it, every other
    test here uses it, and each unmutated turn must end the same way with either.
    """

    def __init__(self, values: Iterator[Any], *, name: str) -> None:
        del name
        self._values = values

    def get(self, timeout: float | None) -> Any:
        del timeout
        return next(self._values, None)

    def close(self) -> None:
        pass


def _wrong(line: dict[str, Any], path: tuple[Any, ...], value: Any) -> bool:
    """Whether ``value`` is of another JSON type than what ``line`` holds at ``path``."""
    held: Any = line
    for key in path:
        held = held[key]
    numbers = (int, float)
    return (
        value is not REMOVED
        and type(value) is not _ALSO_RIGHT.get(path)
        and type(value) is not type(held)
        and not (type(value) in numbers and type(held) in numbers)
    )


def _cases(runtime_id: str) -> list[Any]:
    count = len(well_formed_lines(runtime_id)) + len(closing_lines(runtime_id))
    return [pytest.param(runtime_id, at, id=f"{runtime_id}-{at}") for at in range(count)]


@pytest.mark.parametrize(
    ("runtime_id", "at"),
    # Kilo's session and lines are OpenCode's.
    [case for runtime_id in RUNTIME_IDS if runtime_id != "kilo" for case in _cases(runtime_id)],
)
def test_a_wrong_type_in_any_field_ends_the_turn_as_before_or_fails_it(
    tmp_path, caplog, monkeypatch, runtime_id, at
):
    lines = [*well_formed_lines(runtime_id), *closing_lines(runtime_id)]
    whole = _outcome(runtime_id, str(tmp_path), lines)
    assert whole[0] == "completed"
    assert whole[1].endswith(ANSWER)
    monkeypatch.setattr(turns, "OutputPump", _InlinePump)
    assert _outcome(runtime_id, str(tmp_path), lines) == whole
    allowed = {whole}
    reports = at in REPORTS[runtime_id]
    encoded = [json.dumps(line) for line in lines]

    silent = []
    with caplog.at_level(logging.WARNING):
        for path, values in mutations(lines[at]):
            for value, line in values:
                outcome = _outcome(
                    runtime_id, str(tmp_path), [*encoded[:at], line, *encoded[at + 1 :]]
                )
                if not _wrong(lines[at], path, value) or outcome in allowed:
                    continue
                failed = outcome[0] in ("failed", "unreadable")
                if not failed or (reports and path not in _KIND_FIELDS):
                    silent.append((path, value, outcome))
    assert silent == []
    # The parsers read each such line themselves: none was left to the guard.
    assert caplog.records == []


def _asks(runtime_id: str, state_dir: str, line: dict[str, Any]) -> bool | None:
    """Whether ``line`` reached the owner as a question or was answered; ``None`` if it failed."""
    process, turn = opened_turn(runtime_id, state_dir)
    process.feed.append(json.dumps(line))
    sent = len(process.sent)
    try:
        for read in turn.raw_lines():
            turn.events_for_line(read)
    except Exception as exc:
        if "could not be read" in str(exc):
            return None
    answered = [line for line in process.sent[sent:] if '"get_state"' not in line]
    return bool(turn.pending_questions()) or bool(answered)


# Kilo's session and lines are OpenCode's.
@pytest.mark.parametrize("runtime_id", [name for name in RUNTIME_IDS if name != "kilo"])
def test_a_cli_that_asks_with_a_wrong_type_is_answered_or_its_turn_fails(tmp_path, runtime_id):
    """The CLI waits for the answer, so a request nobody saw would hold the turn for ever."""
    asking = [
        line for line in well_formed_lines(runtime_id) if _asks(runtime_id, str(tmp_path), line)
    ]
    assert asking or runtime_id == "pi"

    ignored = [
        (path, value)
        for line in asking
        for path, values in mutations(line)
        for value, mutated in values
        if _wrong(line, path, value) and _asks(runtime_id, str(tmp_path), mutated) is False
    ]
    assert ignored == []


def _claude(kind: str, **fields: Any) -> dict[str, Any]:
    return {"type": kind, "session_id": SESSION_ID, "parent_tool_use_id": None, **fields}


_AGENT = {"task_id": "a1", "task_type": "local_agent"}


def test_claude_never_settles_on_a_task_list_nobody_could_read(tmp_path):
    said = _claude("assistant", message={"id": "m", "content": [{"type": "text", "text": ANSWER}]})
    end = _claude("result", subtype="success", is_error=False)

    def listed(tasks: Any) -> dict[str, Any]:
        return _claude("system", subtype="background_tasks_changed", tasks=tasks)

    unreadable = [7, {}, [1], [{"task_id": ["a1"]}], [{**_AGENT, "task_type": []}]]
    outcomes = []
    for before, tasks in [*(([_AGENT], tasks) for tasks in unreadable), ([], [1])]:
        lines = [listed(before), listed(tasks), said]
        ends = ([end], [listed([]), end], [listed([_AGENT]), end])
        outcomes.append([_outcome("claude-code", str(tmp_path), [*lines, *rest]) for rest in ends])

    # An agent may still be at work, and may not: neither a success nor a wait. The next list
    # Claude sends says which, and the turn goes on by it.
    expected = [("unreadable", ""), ("completed", ANSWER), ("waiting", "")]
    assert outcomes == [expected] * len(outcomes)


def test_claude_does_not_wait_for_a_notification_it_could_not_read(tmp_path):
    """The echo that says Claude read a finished task's notification lets the turn end."""
    task = {"task_id": "b1", "task_type": "local_bash"}
    echo = _claude(
        "user",
        isReplay=True,
        message={"content": "<task-notification>\n<task-id>b1</task-id>"},
    )
    lines = [
        _claude("system", subtype="background_tasks_changed", tasks=[task]),
        _claude("system", subtype="task_notification", task_id="b1", status="completed"),
        echo,
        _claude("assistant", message={"id": "m", "content": [{"type": "text", "text": ANSWER}]}),
        _claude("result", subtype="success", is_error=False),
    ]
    whole = _outcome("claude-code", str(tmp_path), lines)
    assert whole == ("completed", ANSWER)

    for path, values in mutations(echo):
        for value, line in values:
            if _wrong(echo, path, value):
                outcome = _outcome("claude-code", str(tmp_path), [*lines[:2], line, *lines[3:]])
                assert outcome == whole or outcome[0] == "unreadable", (path, value)


def test_a_block_of_claudes_answer_nobody_could_read_fails_the_turn(tmp_path):
    ends = []
    for content in ([1], ["Done."], [{"type": ["text"], "text": "Done."}]):
        said = _claude("assistant", message={"id": "m", "content": content})
        lines = [said, *closing_lines("claude-code")]
        ends.append(_outcome("claude-code", str(tmp_path), lines)[0])
    assert ends == ["failed"] * 3


@pytest.mark.parametrize("messages", [[1], [{"role": ["assistant"], "stopReason": "error"}]])
def test_a_pi_outcome_nobody_could_read_fails_the_turn(tmp_path, messages):
    lines = [*closing_lines("pi")[:-1], {"type": "agent_end", "messages": messages}]
    assert _outcome("pi", str(tmp_path), lines)[0] == "failed"


def test_a_failed_pi_prompt_with_an_unreadable_id_fails_the_turn(tmp_path):
    line = {"type": "response", "id": ["prompt-2"], "success": False, "error": "no"}
    assert _outcome("pi", str(tmp_path), [line])[0] == "unreadable"


def test_a_failed_bridge_command_with_an_unreadable_id_fails_the_turn(tmp_path):
    line = {"bridge": "command_error", "id": ["turn-1"], "detail": "no"}
    assert _outcome("opencode", str(tmp_path), [line])[0] == "unreadable"


def test_text_where_codex_lists_belong_is_not_split_into_characters(tmp_path):
    _, turn = opened_turn("codex", str(tmp_path))
    session = turn._session

    def completed(**item: Any) -> Any:
        params = {"threadId": SESSION_ID, "turnId": turn.protocol_turn_id, "item": item}
        return turn.events_for_line(json.dumps({"method": "item/completed", "params": params}))[0]

    event = completed(type="reasoning", id="r1", summary="First.")
    assert event.event_type == RAW
    assert "First." in event.payload["text"]

    completed(
        type="collabAgentToolCall", tool="spawnAgent", id="spawn-1", receiverThreadIds="child"
    )
    assert session._agent_calls == {}


def test_null_means_none_where_that_hides_neither_an_answer_nor_an_end(tmp_path):
    fields = [
        ("codex", ("params", "threadId")),
        ("opencode", ("event", "properties", "part", "synthetic")),
        ("pi", ("willRetry",)),
        ("pi", ("messages",)),
        ("pi", ("messages", 0, "stopReason")),
        ("grok", ("result",)),
        ("grok", ("result", "stopReason")),
        ("claude-code", ("is_error",)),
        ("claude-code", ("terminal_reason",)),
    ]
    outcomes = {}
    for runtime_id, path in fields:
        lines = closing_lines(runtime_id)
        whole = _outcome(runtime_id, str(tmp_path), lines)
        for line in lines:
            held: Any = line
            for key in path[:-1]:
                held = held.get(key, {}) if isinstance(held, dict) else held[key]
            if path[-1] in held or path[-1] == "synthetic":
                held[path[-1]] = None
        outcomes[runtime_id, path] = (whole, _outcome(runtime_id, str(tmp_path), lines))

    assert outcomes == dict.fromkeys(fields, (("completed", ANSWER), ("completed", ANSWER)))


@pytest.mark.parametrize("runtime_id", ["codex", "grok"])
def test_an_error_answer_to_no_known_request_does_not_end_the_turn(tmp_path, runtime_id):
    """JSON-RPC 2.0 gives an error the id null when its sender cannot tell what it answers."""
    line = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
    lines = [line, *closing_lines(runtime_id)]
    assert _outcome(runtime_id, str(tmp_path), lines) == ("completed", ANSWER)
    # A result always answers a request that was understood, so this may be the turn's end.
    if runtime_id == "grok":
        answer = {"jsonrpc": "2.0", "id": None, "result": {"stopReason": "end_turn"}}
        assert _outcome(runtime_id, str(tmp_path), [answer])[0] == "unreadable"


def test_a_pi_answer_to_no_known_request_does_not_end_the_turn(tmp_path):
    outcomes = [
        _outcome(
            "pi",
            str(tmp_path),
            [{"type": "response", "command": "parse", **fields}, *closing_lines("pi")],
        )
        for fields in ({"id": None, "success": False}, {"success": None})
    ]
    assert outcomes == [("completed", ANSWER)] * 2


def test_claude_lists_no_agent_where_null_stands(tmp_path):
    said = {"id": "m", "content": [{"type": "text", "text": ANSWER}]}
    outcomes = []
    for tasks in (
        None,
        [{"task_id": None, "task_type": "local_agent"}],
        [{"task_id": "a1", "task_type": None}],
    ):
        lines = [
            _claude("system", subtype="background_tasks_changed", tasks=[_AGENT]),
            _claude("system", subtype="background_tasks_changed", tasks=tasks),
            _claude("assistant", message=said),
            _claude("result", subtype="success", is_error=False, origin={"kind": None}),
        ]
        outcomes.append(_outcome("claude-code", str(tmp_path), lines))
    assert outcomes == [("completed", ANSWER)] * 3


@pytest.mark.parametrize("runtime_id", sorted({*RUNTIME_IDS} - {"claude-code", "kilo"}))
def test_a_line_is_parsed_once_for_all_that_read_it(tmp_path, monkeypatch, runtime_id):
    """By the session: Pi's adapter, which takes the line itself, parses it once more."""
    process, turn = opened_turn(runtime_id, str(tmp_path))
    parsed: list[str] = []
    monkeypatch.setattr(
        drivers, "parsed_cli_line", lambda line: parsed.append(line) or parsed_cli_line(line)
    )
    lines = [json.dumps(x) for x in [*well_formed_lines(runtime_id), *closing_lines(runtime_id)]]
    process.feed += lines
    for line in turn.raw_lines():
        turn.events_for_line(line)
    if runtime_id == "pi":
        # Its answers to the questions whether it is idle; the last one ends the turn.
        assert '"command": "get_state"' in parsed[-1]
        parsed = [line for line in parsed if '"command": "get_state"' not in line]
    assert parsed == lines
