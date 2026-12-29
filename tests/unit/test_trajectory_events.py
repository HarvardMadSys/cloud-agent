"""Stored events as records: whole turns of every runtime, and what no turn of them shows."""

from __future__ import annotations

import json
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from cloud_agent.domain.execution import ReportedEvent
from cloud_agent_shared.trajectory.events.bridge_lines import bridge_event
from cloud_agent_shared.trajectory.events.codex_notifications import codex_event
from cloud_agent_shared.trajectory.events.reader import EventReader, named_ids
from cloud_agent_shared.trajectory.records import Note, Open, read_record, write_record
from cloud_agent_shared.trajectory.spans import contents, fold

TURNS = sorted((Path(__file__).parents[1] / "fixtures" / "trajectory_events").glob("*.json"))
NOON = datetime(2026, 12, 29, 12, tzinfo=UTC)


def _events(turn: dict[str, Any]) -> list[ReportedEvent]:
    return [
        ReportedEvent(
            event["event_type"],
            event["payload"],
            number,
            datetime.fromisoformat(event["at"]) if event["at"] else None,
        )
        for number, event in enumerate(turn["events"], start=1)
    ]


def _records(runtime: str, events: list[ReportedEvent]) -> list[tuple[int, Any]]:
    reader = EventReader(runtime)
    for event in events:
        reader.read(event)
    return list(enumerate(reader.records, start=1))


def spans_of(turn: dict[str, Any]) -> list[dict[str, Any]]:
    """The spans of a turn, each with what it says beside a span's defaults."""
    log = _records(turn["runtime"], _events(turn))
    told = contents(log)
    spans = []
    for span in fold(log).values():
        shown = {
            "no": span.no,
            "kind": span.kind,
            "name": span.name,
            "parent": span.parent or None,
            "agent": span.agent,
            "state": span.state,
            "started_at": span.started_at and span.started_at.isoformat(),
            "duration_ms": span.duration_ms,
            "facts": dict(span.facts) or None,
            "output": told[span.no].output,
        }
        spans.append({name: value for name, value in shown.items() if value is not None})
    return spans


@pytest.mark.parametrize("path", TURNS, ids=lambda path: path.stem)
def test_a_turn_reads_as_its_spans(path: Path) -> None:
    turn = json.loads(path.read_text())
    assert spans_of(turn) == turn["spans"]


def _read(runtime: str, *events: tuple[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """The spans but the attempt's of events that came a second apart."""
    turn = {
        "runtime": runtime,
        "events": [
            {"event_type": name, "payload": payload, "at": str(NOON + timedelta(seconds=n))}
            for n, (name, payload) in enumerate(events)
        ],
    }
    return spans_of(turn)[1:]


def test_work_that_ends_before_its_call_returns_ends_the_call_with_its_text() -> None:
    launch = {"status": "async_launched", "agentId": "a"}
    [_, call] = _read(
        "claude-code",
        ("tool_use", {"name": "Agent", "id": "t", "input": {}}),
        ("lifecycle", {"phase": "background_task_ended", "tool_use_id": "t", "status": "failed"}),
        ("tool_result", {"tool_use_id": "t", "content": "Off.", "structured_output": launch}),
    )
    assert (call["state"], call["output"], call["duration_ms"]) == ("failed", "Off.", 2000)


def test_what_fails_after_the_owners_stop_was_stopped() -> None:
    spans = _read(
        "pi",
        ("raw", {"protocol": "reply-preview", "preview_id": "p", "delta": "Half"}),
        ("lifecycle", {"phase": "cancelled_by_owner"}),
        ("error", {"text": "aborted"}),
    )
    states = {span.get("name", span["kind"]): span["state"] for span in spans}
    assert states == {
        "answer": "stopped",
        "text": "stopped",
        "cancelled_by_owner": "done",
        "error": "stopped",
    }


def test_a_retry_while_a_subagent_works_leaves_the_answer_that_started_it() -> None:
    """The bridge does not say whose request is sent again."""
    [answer, *_] = _read(
        "opencode",
        ("tool_use", {"name": "task", "id": "t", "input": {}}),
        ("lifecycle", {"phase": "api_retry", "message": "overloaded"}),
    )
    assert answer["state"] == "open"


def test_a_subagent_without_a_known_call_is_not_the_main_agent() -> None:
    [agent, answer, text] = _read(
        "claude-code", ("message", {"text": "Hi.", "parent_tool_use_id": "earlier"})
    )
    assert (agent["name"], agent["facts"]) == ("agent", {"call_id": "earlier"})
    assert answer["agent"] == text["agent"] == agent["no"]


@pytest.mark.parametrize(
    "at", [None, datetime.min.replace(tzinfo=UTC), datetime.max.replace(tzinfo=UTC)]
)
def test_a_time_or_length_that_was_made_up_is_none_or_cut(at: datetime | None) -> None:
    reader = EventReader("claude-code")
    for when in (at, NOON):
        reader.read(ReportedEvent("message", {"text": "x", "block_ms": 10**15}, 1, when))
    [_, first, second] = [record for record in reader.records if record.kind != "note"]
    assert first.at is None and second.at == NOON - timedelta(days=7)


def _bridge(part: dict[str, Any]) -> str:
    event = {"type": "message.part.updated", "properties": {"part": part}}
    return json.dumps({"bridge": "event", "event": event})


def test_a_line_that_was_cut_to_size_still_says_what_a_command_printed() -> None:
    state = {"status": "running", "metadata": {"output": 'a "quoted" \\ line\n' * 50}}
    line = _bridge({"type": "tool", "callID": "c", "id": "p", "state": state})
    found = bridge_event({"text": line[:400]})
    assert found is not None
    name, payload = found
    assert name == "tool_output" and payload["tool_use_id"] == "c"
    assert len(payload["text"]) > 100 and state["metadata"]["output"].startswith(payload["text"])


@pytest.mark.parametrize(
    ("ends_with", "cut"),
    [('say \\"hi', True), ("say \\", True), ('hi\\"', True), ('hi\\""', None), ('"}, "inp', None)],
)
def test_a_line_cut_to_size_says_whether_the_cut_took_some_of_the_output(
    ends_with: str, cut: bool | None
) -> None:
    state = {"status": "running", "metadata": {"output": 'say "hi"'}, "input": {"command": "x"}}
    line = _bridge({"type": "tool", "callID": "c", "id": "p", "state": state})
    found = bridge_event({"text": line[: line.index(ends_with) + len(ends_with)]})
    assert found is not None
    assert found[1]["truncated"] is cut


_CALL = ("tool_use", {"name": "bash", "id": "c", "input": {"command": "make"}})


def _running(output: str) -> tuple[str, dict[str, Any]]:
    """The line that says what the call printed so far, cut if that is more than a few words."""
    state = {"status": "running", "metadata": {"output": output}}
    line = _bridge({"type": "tool", "callID": "c", "id": "p", "state": state})
    return "raw", {"text": line[:250]}


def _result(content: str, **said: Any) -> tuple[str, dict[str, Any]]:
    return "tool_result", {"tool_use_id": "c", "content": content, **said}


@pytest.mark.parametrize(
    ("result", "fact", "output"),
    [
        (_result("All of it."), False, "All of it."),
        (_result("Some", truncated=True), True, "Some"),
        # Without a result, what the call printed as it ran is all there is.
        (_result(""), True, None),
    ],
    ids=["whole", "cut", "empty"],
)
def test_the_result_of_a_call_says_whether_its_output_is_still_cut(
    result: tuple[str, dict[str, Any]], fact: bool, output: str | None
) -> None:
    running = _running("step\n" * 100)
    [_, call] = _read("opencode", _CALL, running)
    assert call["facts"]["output_truncated"] is True
    assert call["output"] and len(call["output"]) < 250

    [_, ended] = _read("opencode", _CALL, running, result)
    assert ended["facts"]["output_truncated"] is fact
    assert ended["output"] == (output or call["output"])


def test_output_that_was_never_cut_is_not_spoken_of() -> None:
    events = [_CALL, _running("step 1\n"), _running("step 1\nstep 2\n")]
    for ending in ([], [_result("Done.")]):
        [_, call] = _read("opencode", *events, *ending)
        assert "output_truncated" not in call["facts"]


def test_a_cut_output_is_noted_once_also_by_readers_that_go_on_from_the_spans() -> None:
    outputs = [_running("step\n" * lines) for lines in (1, 100, 101, 102)]
    events = [
        ReportedEvent(name, payload, number, NOON)
        for number, (name, payload) in enumerate([_CALL, *outputs, _result("Done.")])
    ]
    whole = _records("opencode", events)
    notes = [record for _, record in whole if isinstance(record, Note)]
    assert [note.facts for note in notes] == [{"output_truncated": True}]

    log: list[tuple[int, Any]] = []
    for event in events:
        spans = fold(log)
        reader = EventReader("opencode", spans.values(), last_no=max(spans))
        reader.read(event)
        log += enumerate(reader.take(), start=len(log) + 1)
    assert log == whole


@pytest.mark.parametrize(
    "text",
    [_bridge({"type": "text"}), _bridge({})[:-9], "[" * 9000 + '"message.part.updated"', "x"],
)
def test_other_lines_of_the_bridge_stay_as_they_came(text: str) -> None:
    assert bridge_event({"text": text}) is None


def test_a_line_of_the_bridge_tells_of_a_compaction() -> None:
    event = {"type": "session.compacted", "properties": {"sessionID": "s"}}
    [compaction] = _read("kilo", ("raw", {"text": json.dumps({"bridge": "event", "event": event})}))
    assert (compaction["kind"], compaction["name"]) == ("event", "compact_boundary")
    assert compaction["state"] == "done"


def test_a_request_of_codex_stays_as_it_came() -> None:
    notification = {"id": 1, "method": "item/started", "params": {"item": {"type": "webSearch"}}}
    assert codex_event({"protocol": "codex-app-server", "notification": notification}) is None


@pytest.mark.parametrize(
    ("runtime", "content", "more", "code"),
    [
        ("claude-code", "Exit code 3\nout", {}, 3),
        ("claude-code", "Exit code 127", {}, 127),
        ("claude-code", "Exit code 3\nout", {"exit_code": 4}, 4),
        ("claude-code", "Exit code 3\nout", {"is_error": False}, None),
        ("claude-code", "said: Exit code 3", {}, None),
        ("pi", 'out\\n\\nCommand exited with code 3"}]', {}, 3),
        ("pi", "out\n\nCommand exited with code 3", {}, 3),
        ("pi", "Command exited with code 3, it said", {}, None),
        ("opencode", "Exit code 3", {}, None),
    ],
)
def test_a_failed_command_has_the_exit_code_that_only_its_words_say(
    runtime: str, content: str, more: dict[str, Any], code: int | None
) -> None:
    result = {"tool_use_id": "c1", "is_error": True, "content": content} | more
    *_, call = _read(runtime, ("tool_use", {"name": "bash", "id": "c1"}), ("tool_result", result))
    assert call["facts"].get("exit_code") == code


@pytest.mark.parametrize("stages", [("started", "completed"), ("completed",)])
def test_a_patch_whose_files_the_host_cut_says_so(stages: tuple[str, ...]) -> None:
    item = {"type": "fileChange", "id": "patch", "changes": [{"path": "a.py"}]}
    notes = [
        {"method": f"item/{stage}", "params": {"item": item}, "lists_cut_by_host": True}
        for stage in stages
    ]
    [_answer, call] = _read(
        "codex",
        *(("raw", {"protocol": "codex-app-server", "notification": note}) for note in notes),
    )
    assert call["facts"]["output_truncated"] is True


def test_ids_that_cannot_be_stored_are_not_looked_for() -> None:
    events = [ReportedEvent("tool_result", {"tool_use_id": name}) for name in ("a\x00", "b", "")]
    assert named_ids(events) == ["b"]


_JUNK = [None, "", 0, -1, 10**30, True, [], {}, "\x00", "\ud800", 1.5, {"a": [1]}, "call_1"]


def _damaged(value: Any, chance: random.Random) -> Any:
    """``value`` with something else in one place of it."""
    if not isinstance(value, dict) or not value:
        return chance.choice(_JUNK)
    name = chance.choice(list(value))
    return {**value, name: _damaged(value[name], chance)}


def test_events_of_any_shape_have_records_that_read_back() -> None:
    """The sandbox can send anything."""
    chance = random.Random(1)
    turns = [json.loads(path.read_text()) for path in TURNS]
    for _ in range(1500):
        turn = chance.choice(turns)
        events = [
            ReportedEvent(event.event_type, _damaged(event.payload, chance) or {}, number, NOON)
            for number, event in enumerate(chance.choices(_events(turn), k=8))
        ]
        reader = EventReader(turn["runtime"])
        for event in events:
            before = len(reader.records)
            reader.read(event)
            assert len(reader.records) > before, "each event leaves a record"
        assert [read_record(write_record(record)) for record in reader.records] == reader.records


def _preview(block_id: str, text: str) -> tuple[str, dict[str, Any]]:
    return "raw", {"protocol": "reply-preview", "preview_id": block_id, "delta": text}


def _of(kind: str, spans: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [span for span in spans if span["kind"] == kind]


@pytest.mark.parametrize("shown", [True, False])
def test_an_answer_the_owner_stopped_is_stopped_where_only_its_text_says_so(shown: bool) -> None:
    """OpenCode tells the texts of a stopped turn, and nothing after them."""
    spans = _read(
        "opencode",
        _preview("early", "First."),
        ("tool_use", {"name": "bash", "id": "c", "input": {}}),
        ("tool_result", {"tool_use_id": "c", "content": "x"}),
        ("usage", {"input_tokens": 1, "output_tokens": 1}),
        *([_preview("late", "Half an ans")] if shown else []),
        ("lifecycle", {"phase": "cancelled_by_owner"}),
        ("message", {"text": "First.", "preview_id": "early"}),
        ("message", {"text": "Half an answ", "preview_id": "late"}),
    )
    assert [span["state"] for span in _of("answer", spans)] == ["done", "stopped"]
    texts = [(span["state"], span["output"]) for span in _of("text", spans)]
    assert texts == [("done", "First."), ("stopped", "Half an answ")]


def test_a_text_is_of_the_answer_its_name_begins_with() -> None:
    """Hosts from before each call's own usage told of an answer first by a piece of its text."""
    counts = {"usage": {"input_tokens": 10, "output_tokens": 1}}
    spans = _read(
        "claude-code",
        ("tool_use", {"name": "Bash", "id": "c", "input": {}, "usage_id": "m1", **counts}),
        ("tool_result", {"tool_use_id": "c", "content": "x"}),
        _preview("m2:0", "Do"),
        ("message", {"text": "Done.", "preview_id": "m2:0", "usage_id": "m2", **counts}),
    )
    first, second = _of("answer", spans)
    [text] = _of("text", spans)
    assert text["parent"] == second["no"]
    assert (second["facts"]["response_id"], second["started_at"]) == ("m2", text["started_at"])
    # One call says when its answer was over, and not when it began.
    assert first["state"] == "done" and "duration_ms" not in first


def test_a_step_without_counts_ends_its_answer() -> None:
    def step(reason: str) -> tuple[str, dict[str, Any]]:
        tokens = {"input": 0, "output": 0, "reasoning": 0, "cache": {"read": 0, "write": 0}}
        part = {"type": "step-finish", "id": "p", "reason": reason, "tokens": tokens, "cost": 0}
        return "raw", {"text": _bridge(part)}

    spans = _read(
        "kilo", _preview("a", "One."), step("tool-calls"), _preview("b", "T"), step("other")
    )
    ended = [(span["state"], span["duration_ms"]) for span in _of("answer", spans)]
    assert ended == [("done", 1000), ("failed", 1000)]


def test_a_request_that_failed_before_any_text_failed() -> None:
    none = {"input_tokens": 0, "output_tokens": 0}
    spans = _read(
        "pi",
        ("usage", {**none, "usage_id": "r1"}),
        ("lifecycle", {"phase": "api_retry", "message": "500"}),
        ("usage", {**none, "usage_id": "r2"}),
        ("error", {"text": "500"}),
    )
    assert [span["state"] for span in _of("answer", spans)] == ["failed", "failed"]


def test_an_answer_of_codex_is_as_long_as_it_was_written() -> None:
    """Its second call waited for the first to end, and was written before."""
    spans = _read(
        "codex",
        _preview("t", "On it."),
        ("tool_use", {"name": "shell", "id": "a", "input": {}}),
        *[("lifecycle", {"phase": "waiting"})] * 7,
        ("tool_result", {"tool_use_id": "a", "content": ""}),
        ("tool_use", {"name": "shell", "id": "b", "input": {}}),
        ("tool_result", {"tool_use_id": "b", "content": ""}),
        ("usage", {"input_tokens": 1, "output_tokens": 1}),
    )
    [answer] = _of("answer", spans)
    assert answer["duration_ms"] == 2000


def _collaboration(stage: str, call_id: str) -> tuple[str, dict[str, Any]]:
    status = "inProgress" if stage == "started" else "completed"
    item = {"type": "collabAgentToolCall", "id": call_id, "tool": "spawnAgent", "status": status}
    return _codex_item(stage, item)


def _codex_item(stage: str, item: dict[str, Any], **owner: str) -> tuple[str, dict[str, Any]]:
    told = {"method": f"item/{stage}", "params": {"item": item}}
    return "raw", {"protocol": "codex-app-server", "notification": told, **owner}


def _codex_call(stage: str, **said: Any) -> tuple[str, dict[str, Any]]:
    return _codex_item(stage, {"type": "dynamicToolCall", "id": "c", **said})


_STOP = ("lifecycle", {"phase": "cancelled_by_owner"})


@pytest.mark.parametrize(
    ("runtime", "events", "state", "error"),
    [
        (
            "claude-code",
            [_CALL, _result("Not run.", is_error=True, native_tool_status="cancelled")],
            "stopped",
            True,
        ),
        ("claude-code", [_CALL, _STOP, _result("Exit code 1", is_error=True)], "stopped", True),
        ("claude-code", [_CALL, _result("Exit code 1", is_error=True)], "failed", False),
        (
            "codex",
            [_codex_call("started"), _codex_call("completed", status="interrupted")],
            "stopped",
            False,
        ),
        # Told of only once it was over.
        ("codex", [_codex_call("completed", status="interrupted")], "stopped", False),
        ("codex", [_STOP, _codex_call("completed", status="failed")], "stopped", True),
        ("codex", [_codex_call("completed", status="failed")], "failed", False),
    ],
)
def test_a_stopped_call_says_whether_its_result_was_an_error(
    runtime: str, events: list[tuple[str, dict[str, Any]]], state: str, error: bool
) -> None:
    log = _records(
        runtime,
        [ReportedEvent(name, payload, n, NOON) for n, (name, payload) in enumerate(events)],
    )
    [call] = [span for span in fold(log).values() if span.kind == "tool"]
    assert call.state == state
    assert ("is_error" in contents(log)[call.no].data) is error


def test_a_codex_agent_goes_on_after_the_call_that_started_it() -> None:
    spans = _read(
        "codex",
        _collaboration("started", "s"),
        _codex_item(
            "started", {"type": "agentMessage", "id": "m", "text": ""}, agent_thread_id="t"
        ),
        _collaboration("completed", "s"),
        (
            "message",
            {
                "text": "Hi.",
                "native_item_id": "m",
                "agent_thread_id": "t",
                "parent_tool_use_id": "s",
            },
        ),
    )
    [call] = _of("tool", spans)
    [text] = _of("text", spans)
    [_, answer] = _of("answer", spans)
    assert (text["output"], text["parent"]) == ("Hi.", answer["no"])
    assert text["agent"] == answer["agent"] == call["no"]


def test_an_agent_told_of_before_its_call_is_one_agent() -> None:
    named = {"agent_thread_id": "t", "parent_tool_use_id": "s1"}
    spans = _read(
        "codex",
        _collaboration("started", "s1"),
        _collaboration("started", "s2"),
        ("tool_use", {"name": "shell", "id": "k", "input": {}, "agent_thread_id": "t"}),
        _collaboration("completed", "s1"),
        _collaboration("completed", "s2"),
        ("tool_result", {"tool_use_id": "k", "content": "x", **named}),
        ("message", {"text": "Hi.", **named}),
    )
    [agent] = [span for span in spans if span.get("name") == "agent"]
    assert {span["agent"] for span in spans if "agent" in span} == {agent["no"]}


def test_a_text_an_agent_is_writing_names_its_thread() -> None:
    """Of two agents that start at once, only the thread tells whose text it is."""
    piece = _codex_item(
        "started", {"type": "agentMessage", "id": "m", "text": ""}, agent_thread_id="t"
    )
    events = [_collaboration("started", "s1"), _collaboration("started", "s2"), piece]
    log = _records("codex", [ReportedEvent(*event, n, NOON) for n, event in enumerate(events, 1)])
    [text] = [record for _, record in log if isinstance(record, Open) and record.kind == "text"]
    assert text.data == {"agent_thread_id": "t"}


def test_a_call_returns_after_the_clock_was_set_back() -> None:
    call = {"name": "Bash", "id": "c", "input": {"command": "make"}}
    returned = {
        "tool_use_id": "c",
        "content": "Running in the background",
        "structured_output": {"backgroundTaskId": "b"},
    }
    ended = {"phase": "background_task_ended", "tool_use_id": "c", "status": "completed"}
    told = [("tool_use", call), ("tool_result", returned), ("lifecycle", ended)]
    turn = {
        "runtime": "claude-code",
        "events": [
            {"event_type": name, "payload": payload, "at": str(NOON - timedelta(seconds=n))}
            for n, (name, payload) in enumerate(told)
        ],
    }
    [tool] = _of("tool", spans_of(turn))
    assert (tool["state"], tool["facts"]["returned_ms"]) == ("done", 0)


_LAUNCHED = [
    ("tool_use", {"name": "Bash", "id": "c", "input": {"command": "make"}}),
    (
        "tool_result",
        {
            "tool_use_id": "c",
            "content": "Running in the background",
            "structured_output": {"backgroundTaskId": "b1"},
        },
    ),
]


def _in_seconds(*told: tuple[str, dict[str, Any]], runtime: str = "claude-code") -> dict[str, Any]:
    """A turn that was told so, one event each second."""
    return {
        "runtime": runtime,
        "events": [
            {"event_type": name, "payload": payload, "at": str(NOON + timedelta(seconds=n))}
            for n, (name, payload) in enumerate(told)
        ],
    }


@pytest.mark.parametrize(
    ("tool", "given", "answer", "state", "ms"),
    [
        ("TaskStop", {"task_id": "b1"}, {}, "stopped", 3000),
        ("KillShell", {"shell_id": "b1"}, {}, "stopped", 3000),
        # A read says that the work is over, not since when.
        ("TaskOutput", {"task_id": "b1"}, {"task": {"status": "completed"}}, "done", None),
        ("TaskOutput", {"task_id": "b1"}, {"task": {"status": "failed"}}, "failed", None),
        ("BashOutput", {"bash_id": "b1"}, {"status": "killed"}, "stopped", None),
        ("TaskOutput", {"task_id": "b1"}, {"task": {"status": "running"}}, "open", None),
        # The stop or the read failed, or was of other work.
        ("TaskStop", {"task_id": "b1"}, {"is_error": True}, "open", None),
        ("TaskOutput", {"task_id": "b1"}, {"is_error": True, "status": "completed"}, "open", None),
        ("TaskStop", {"task_id": "b2"}, {}, "open", None),
        ("Read", {"task_id": "b1"}, {"status": "completed"}, "open", None),
    ],
)
def test_work_in_the_background_ends_when_the_agent_stops_it_or_reads_that_it_is_over(
    tool: str, given: dict[str, Any], answer: dict[str, Any], state: str, ms: int | None
) -> None:
    is_error = answer.pop("is_error", False)
    asked = ("tool_use", {"name": tool, "id": "t", "input": given})
    told = {"tool_use_id": "t", "content": "ok", "is_error": is_error, "structured_output": answer}
    command, _ = _of("tool", spans_of(_in_seconds(*_LAUNCHED, asked, ("tool_result", told))))
    assert (command["state"], command.get("duration_ms")) == (state, ms)
    assert (command["facts"]["task_id"], command["facts"]["returned_ms"]) == ("b1", 1000)
    assert command["output"] == "Running in the background"


def test_an_end_that_is_told_twice_is_no_event_of_its_own() -> None:
    stop = [
        ("tool_use", {"name": "TaskStop", "id": "s", "input": {"task_id": "b1"}}),
        ("tool_result", {"tool_use_id": "s", "content": "Stopped"}),
    ]
    ended = {"phase": "background_task_ended", "tool_use_id": "c", "task_id": "b1"}
    end = ("lifecycle", {**ended, "status": "killed"})
    for told in ([*stop, end], [end, *stop]):
        spans = spans_of(_in_seconds(*_LAUNCHED, *told))
        assert [span["state"] for span in _of("tool", spans)] == ["stopped", "done"]
        assert not _of("event", spans)


def test_an_end_that_names_no_call_is_that_of_the_work_with_its_id() -> None:
    end = ("lifecycle", {"phase": "background_task_ended", "task_id": "b1", "status": "failed"})
    spans = spans_of(_in_seconds(*_LAUNCHED, end))
    [command] = _of("tool", spans)
    assert (command["state"], command["duration_ms"]) == ("failed", 2000)
    assert not _of("event", spans)


def test_an_end_that_is_told_in_a_later_turn_names_the_call_and_its_work() -> None:
    ended = {"phase": "background_task_ended", "tool_use_id": "c", "task_id": "b1"}
    [event] = _of("event", spans_of(_in_seconds(("lifecycle", {**ended, "status": "failed"}))))
    assert (event["name"], event["state"]) == ("background_task_ended", "failed")
    assert event["facts"] == {"call_id": "c", "task_id": "b1"}


@pytest.mark.parametrize(
    ("runtime", "content", "is_error", "code"),
    [
        ("claude-code", "Exit code 3\n" + "x" * 5_000, True, 3),
        ("claude-code", "Exit code 127", True, 127),
        ("claude-code", "Exit code 3\nout", False, None),
        ("claude-code", "said: Exit code 3", True, None),
        ("pi", '[{"type": "text", "text": "out\\n\\nCommand exited with code 3"}]', True, 3),
        ("pi", "x" * 5_000 + "\n\nCommand exited with code 3", True, 3),
        ("pi", "Command exited with code 3, it said", True, None),
        ("opencode", "Exit code 3\nout\nCommand exited with code 3", True, None),
    ],
)
def test_the_exit_code_that_a_failed_result_states_is_read(
    runtime: str, content: str, is_error: bool, code: int | None
) -> None:
    call = ("tool_use", {"name": "bash", "id": "c", "input": {"command": "make"}})
    result = ("tool_result", {"tool_use_id": "c", "content": content, "is_error": is_error})
    [command] = _of("tool", spans_of(_in_seconds(call, result, runtime=runtime)))
    assert command["facts"].get("exit_code") == code
    assert command["state"] == ("failed" if is_error else "done")


def test_the_attempts_own_count_says_which_answers_it_covers() -> None:
    """A result of Claude Code counts the answers since the one before it, and more may follow."""
    counts = {"input_tokens": 5, "output_tokens": 1}
    whole = {"phase": "result", "usage_scope": "attempt", "usage": {**counts, "input_tokens": 9}}
    turn = {
        "runtime": "claude-code",
        "events": [
            {"event_type": name, "payload": payload, "at": str(NOON)}
            for name, payload in (
                ("usage", {**counts, "usage_id": "m1"}),
                ("lifecycle", whole),
                ("usage", {**counts, "usage_id": "m2"}),
                ("lifecycle", whole),
                ("usage", {**counts, "usage_id": "m3"}),
            )
        ],
    }
    attempt, *spans = spans_of(turn)
    assert attempt["facts"] == {
        "input_tokens": 18,
        "output_tokens": 2,
        "prompt_tokens": 18,
        "counted_through": 3,
    }
    assert [span["no"] for span in _of("answer", spans)] == [1, 3, 5]
    # So nothing is counted twice, whichever spans are summed.
    assert not any("facts" in span for span in _of("event", spans))


def test_a_request_has_the_id_of_its_answer_and_is_not_the_answer() -> None:
    """It can be stored first, and the answer's tokens still go to the answer."""
    told = {"outcome": "completed", "duration_ms": 1500, "response_id": "m1", "model": "m"}
    request, answer = _read(
        "claude-code",
        ("model_request", told),
        ("usage", {"input_tokens": 5, "output_tokens": 2, "usage_id": "m1"}),
    )
    assert (request["kind"], request["name"], request["state"]) == ("request", "m", "done")
    assert request["started_at"] == (NOON - timedelta(milliseconds=1500)).isoformat()
    assert "input_tokens" not in request["facts"]
    assert (answer["kind"], answer["facts"]["input_tokens"]) == ("answer", 5)


@pytest.mark.parametrize(
    ("runtime", "usage", "prompt"),
    [
        ("claude-code", {"input_tokens": 5, "cache_read_tokens": 90, "cache_write_tokens": 3}, 98),
        # A provider without a cache says nothing of one.
        ("claude-code", {"input_tokens": 5, "output_tokens": 2}, 5),
        ("claude-code", {"cache_read_tokens": 90, "cache_write_tokens": 3}, None),
        # What pi says of an answer that was cut.
        ("pi", {"input_tokens": 0, "cache_read_tokens": 0, "cache_write_tokens": 0}, None),
        ("codex", {"input_tokens": 95, "cache_read_tokens": 90}, 95),
        ("muse", {"input_tokens": 95, "cache_read_tokens": 90}, None),
    ],
)
def test_all_the_input_is_told_only_where_the_counts_say_it(
    runtime: str, usage: dict[str, int], prompt: int | None
) -> None:
    [answer] = _read(runtime, ("usage", usage))
    assert answer["facts"].get("prompt_tokens") == prompt


@pytest.mark.parametrize("runtime", ["claude-code", "codex", "opencode"])
def test_a_line_is_read_as_its_own_runtime_writes_it(runtime: str) -> None:
    """What an agent prints can look like another one's line, and says nothing of its own work."""
    tokens = {"input": 10_000, "output": 700, "reasoning": 0, "cache": {"read": 0, "write": 0}}
    part = {"type": "step-finish", "id": "p", "reason": "stop", "tokens": tokens, "cost": 0}
    line = {"event": {"type": "message.part.updated", "properties": {"part": part}}}
    delta = {"itemId": "call_1", "delta": "printed"}
    note = {"method": "item/commandExecution/outputDelta", "params": delta}
    read = _read(
        runtime,
        ("tool_use", {"id": "call_1", "name": "shell"}),
        ("raw", {"text": json.dumps(line)}),
        ("raw", {"protocol": "codex-app-server", "text": note["method"], "notification": note}),
    )

    counted = [span for span in read if span.get("facts", {}).get("output_tokens")]
    assert bool(counted) == (runtime == "opencode")
    printed = [span["output"] for span in _of("tool", read) if "output" in span]
    assert printed == (["printed"] if runtime == "codex" else [])


def test_a_runtime_names_its_model_once_and_its_window_at_the_end() -> None:
    def attempt(*events: dict[str, Any]) -> dict[str, Any]:
        turn = {
            "runtime": "claude-code",
            "events": [
                {"event_type": "lifecycle", "payload": payload, "at": str(NOON)}
                for payload in events
            ],
        }
        facts: dict[str, Any] = spans_of(turn)[0].get("facts") or {}
        return facts

    init = {"phase": "init", "model": "opus"}
    small = {"haiku": 200_000}
    assert attempt(init, {"phase": "result", "context_windows": {**small, "opus": 1_000_000}}) == {
        "model": "opus",
        "context_window": 1_000_000,
    }
    assert attempt({"phase": "result", "context_windows": small}) == {"context_window": 200_000}
    # Of two models it is not known which the attempt ran on.
    assert attempt({"phase": "result", "context_windows": {**small, "opus": 1}}) == {}
    measured = {"phase": "context_snapshot", "snapshot": {"context_window": 128_000}}
    assert attempt(measured) == {"context_window": 128_000}
    assert attempt(measured, {"phase": "result", "context_windows": small}) == {
        "context_window": 200_000
    }


def test_a_skills_text_comes_from_its_call() -> None:
    said = {"phase": "context_injection", "text": "Read the page first.", "source": "claude"}
    skill = ("tool_use", {"name": "Skill", "id": "s", "input": {}, "block_ms": 40})
    done = ("tool_result", {"tool_use_id": "s", "content": "Launched."})
    spans = _read("claude-code", skill, done, ("lifecycle", said))
    [call] = _of("tool", spans)
    [text] = _of("event", spans)
    assert text["parent"] == call["no"]
    assert call["facts"]["written_ms"] == 40

    later = ("message", {"text": "I read it."})
    [text] = _of("event", _read("claude-code", skill, done, later, ("lifecycle", said)))
    assert "parent" not in text


def test_what_the_platform_added_to_the_prompt_is_told_by_its_size() -> None:
    skills = {"producer": "skills", "items": 1, "names": ["pdf"]}
    injected = [{**skills, "chars": 41, "ascii": 40, "cjk": 1}, {"producer": "plugins"}, "?", {}]
    [started, *added] = _read(
        "pi", ("lifecycle", {"phase": "started", "context_injections": injected})
    )
    assert started["name"] == "started"
    assert [(event["name"], event.get("facts")) for event in added] == [
        ("platform_skills", {"output_chars": 41, "output_estimate": 11}),
        ("platform_plugins", None),
    ]
