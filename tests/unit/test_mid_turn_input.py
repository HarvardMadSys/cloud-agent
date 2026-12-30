"""Giving the owner's message to a running turn ("send now"), on the host side."""

from __future__ import annotations

import contextlib
import json
import queue
import threading
import time
from concurrent.futures import Future
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient
from tests.support.archive_policy import hooked_supervisor
from tests.support.model_urls import connection_url
from tests.support.pi_process import PiProcess
from tests.support.process_backend import ProcessBackend
from tests.support.supervisor_stand_ins import StandInTransport, StandInTransportFactory
from tests.unit.test_shared_session_supervisor import _launch, _Manager, _members, _spec

from cloud_agent_host import drivers
from cloud_agent_host.cli_connection import EMPTY_RUNTIME_MCP_CONFIG
from cloud_agent_host.cli_events.normalized_event import RAW
from cloud_agent_host.drivers import (
    LINE,
    TURN_COMPLETED,
    InputOutcome,
    LaunchContext,
    PendingInput,
    TurnInput,
)
from cloud_agent_host.runtimes import (
    ClaudeCodeRuntime,
    CodexRuntime,
    KiloRuntime,
    OpencodeRuntime,
    PiRuntime,
)
from cloud_agent_host.runtimes.claude import session as claude_session
from cloud_agent_host.runtimes.codex import session as codex_session
from cloud_agent_host.runtimes.live import driver_for
from cloud_agent_host.sandbox_manager import create_app
from cloud_agent_host.supervisor.member_sessions import HELD_INPUT_TTL_S, MemberSessions
from cloud_agent_host.supervisor.shared_session_supervisor import SharedChatSessionSupervisor
from cloud_agent_shared.shared_protocol import (
    INPUT_PROCESS_GONE,
    INPUT_REFUSED,
    INPUT_TURN_ENDED,
    INPUT_UNSUPPORTED,
    USER_MESSAGE_EVENT,
)


class _LiveProcess:
    """A resident process: stdout fed by the test, stdin recorded."""

    def __init__(self) -> None:
        self.sent: list[str] = []
        self.feed: list[str] = []
        self.broken = False

    def write_line(self, text: str) -> None:
        if self.broken:
            raise BrokenPipeError("stdin closed")
        self.sent.append(text)

    def close_stdin(self) -> None:
        pass

    def lines(self):
        while self.feed:
            yield self.feed.pop(0)

    def kill(self) -> None:
        pass

    def poll(self) -> int | None:
        return None

    def wait(self) -> int:
        return 0

    def stderr_text(self) -> str:
        return ""


class _StreamingProcess(_LiveProcess):
    """A process whose stdout stays open between turns, as a real one does."""

    def __init__(self) -> None:
        super().__init__()
        self._stdout: queue.Queue[str] = queue.Queue()

    def emit(self, *records: dict) -> None:
        for line in _lines(*records):
            self._stdout.put(line)

    def lines(self):
        while True:
            yield self._stdout.get()


def _context(process: _LiveProcess, tmp_path, runtime_id: str) -> LaunchContext:
    return LaunchContext(
        workdir="/w",
        model_base_url=connection_url(runtime_id),
        credential="agr",
        mcp_config=EMPTY_RUNTIME_MCP_CONFIG,
        state_dir=str(tmp_path),
        spawn_live=lambda _argv, _env: process,
    )


def _lines(*records: dict) -> list[str]:
    return [json.dumps(record) for record in records]


def _assistant(*blocks: dict) -> dict:
    return {"type": "assistant", "message": {"content": list(blocks), "usage": {}}}


def _text(text: str) -> dict:
    return {"type": "text", "text": text}


def _tool_use(tool_id: str) -> dict:
    return {"type": "tool_use", "id": tool_id, "name": "Bash", "input": {"command": "sleep 5"}}


def _tool_result(tool_id: str) -> dict:
    return {
        "type": "user",
        "message": {"content": [{"type": "tool_result", "tool_use_id": tool_id, "content": "ok"}]},
    }


def _echo(*texts: str) -> dict:
    """What the CLI prints when it reads user messages (``--replay-user-messages``)."""
    return {
        "type": "user",
        "isReplay": True,
        "message": {"role": "user", "content": [_text(text) for text in texts]},
    }


_INIT = {"type": "system", "subtype": "init", "session_id": "s-1"}
_RESULT = {"type": "result", "subtype": "success", "result": "done"}


def _claude_turn(tmp_path, process: _LiveProcess | None = None):
    process = process or _LiveProcess()
    session = driver_for(ClaudeCodeRuntime()).launch_live(
        _context(process, tmp_path, "claude-code")
    )
    turn = session.start_turn(TurnInput(prompt="fix it", model="m"))
    events = turn.iter_events()
    next(events)  # turn started
    return process, session, turn, events


def _read(process: _LiveProcess, events, *records: dict) -> list:
    """Let the turn's stream read ``records``, as the sandbox manager's thread would."""
    process.feed.extend(_lines(*records))
    return [next(events) for _ in records]


def _written(process: _LiveProcess) -> list[str]:
    """The user messages written to the CLI after the prompt."""
    texts = []
    for line in process.sent[1:]:
        record = json.loads(line)
        if record.get("type") == "user":
            texts.append(record["message"]["content"][0]["text"])
    return texts


def test_claude_holds_a_message_until_the_model_calls_a_tool(tmp_path):
    process, _, turn, events = _claude_turn(tmp_path)

    # Thinking or answering, nothing would carry it yet: it is held, not written.
    assert turn.inject("also check the docs", message_id="apmsg_1") == InputOutcome(True)
    assert _written(process) == []

    # The model calls a tool: now it is written, and the CLI reads it while the
    # tool runs, ahead of the model's next step.
    _read(process, events, _assistant(_tool_use("toolu_1")))
    assert _written(process) == ["also check the docs"]

    # The CLI echoes it at the point it took it: that is the event.
    (taken,) = _read(process, events, _echo("also check the docs"))
    assert taken.event_type == USER_MESSAGE_EVENT
    assert taken.payload == {"text": "also check the docs", "pending_message_id": "apmsg_1"}


def test_claude_writes_at_once_while_a_tool_is_running(tmp_path):
    process, _, turn, events = _claude_turn(tmp_path)
    _read(process, events, _assistant(_tool_use("toolu_1")))

    assert turn.inject("also check the docs", message_id="apmsg_1") == InputOutcome(True)

    # With an id, by which a Stop can take it back.
    sent_as = json.loads(process.sent[-1])["uuid"]
    assert process.sent[-1] == ClaudeCodeRuntime().user_message_line(
        "also check the docs", message_id=sent_as
    )


@pytest.mark.parametrize("text", ["/clear", "/new", "/reset the counter"])
def test_claude_never_gets_a_command_that_drops_its_session(tmp_path, text):
    """Behind a space the CLI reads it as text, as the prompt and in a running turn."""
    process, _, turn, events = _claude_turn(tmp_path)
    _read(process, events, _assistant(_tool_use("toolu_1")))
    assert turn.inject(text, message_id="apmsg_1").accepted
    assert _written(process) == [f" {text}"]
    (taken,) = _read(process, events, _echo(f" {text}"))
    assert taken.payload == {"text": text, "pending_message_id": "apmsg_1"}


def test_claude_counts_every_parallel_tool_call_not_only_the_first(tmp_path):
    process, _, turn, events = _claude_turn(tmp_path)
    _read(process, events, _assistant(_tool_use("toolu_a"), _tool_use("toolu_b")))
    _read(process, events, _tool_result("toolu_a"))

    # toolu_b is still running; the reported event only named toolu_a.
    assert turn.inject("and the other file", message_id="apmsg_1") == InputOutcome(True)
    assert _written(process) == ["and the other file"]


def test_a_turn_that_answers_without_another_tool_call_never_writes_it(tmp_path):
    process, _, turn, events = _claude_turn(tmp_path)
    turn.inject("also check the docs", message_id="apmsg_1")

    _read(process, events, _assistant(_text("all done")), _RESULT)

    # It goes as the next turn instead, and the turn takes nothing more.
    assert _written(process) == []
    assert next(events).event_type == TURN_COMPLETED
    assert turn.inject("too late", message_id="apmsg_2") == InputOutcome(False, INPUT_TURN_ENDED)
    assert _written(process) == []


def test_one_echo_can_take_several_messages(tmp_path):
    process, _, turn, events = _claude_turn(tmp_path)
    _read(process, events, _assistant(_tool_use("toolu_1")))
    turn.inject("first", message_id="apmsg_1")
    turn.inject("second", message_id="apmsg_2")

    taken = turn.events_for_line(json.dumps(_echo("first", "second")))

    assert [(event.event_type, event.payload["pending_message_id"]) for event in taken] == [
        (USER_MESSAGE_EVENT, "apmsg_1"),
        (USER_MESSAGE_EVENT, "apmsg_2"),
    ]
    assert turn._written == []


def test_an_echo_takes_no_message_whose_text_another_contains(tmp_path):
    """Claude folds the question into this turn, and runs the command as its own afterwards."""
    process, _, turn, events = _claude_turn(tmp_path)
    _read(process, events, _assistant(_tool_use("toolu_1")))
    turn.inject("/cost", message_id="apmsg_1")
    turn.inject("why is /cost so high", message_id="apmsg_2")

    taken = turn.events_for_line(json.dumps(_echo("why is /cost so high")))

    assert [event.payload["pending_message_id"] for event in taken] == ["apmsg_2"]
    assert [pending.message_id for pending in turn._written] == ["apmsg_1"]


def test_the_prompts_echo_is_not_an_event(tmp_path):
    process, _, _turn, events = _claude_turn(tmp_path)

    (echo,) = _read(process, events, _echo("fix it"))

    assert echo.event_type == LINE


def test_claude_replays_a_taken_message_receipt_without_writing_it_again(tmp_path):
    process, _, turn, events = _claude_turn(tmp_path)
    _read(process, events, _assistant(_tool_use("toolu_1")))
    assert turn.inject("again", message_id="apmsg_1") == InputOutcome(True)
    (taken,) = _read(process, events, _echo("again"))

    replayed = turn.inject("again", message_id="apmsg_1")

    assert taken.event_type == USER_MESSAGE_EVENT
    assert replayed == InputOutcome(True)
    assert _written(process) == ["again"]


def test_claude_reports_a_process_it_cannot_write_to(tmp_path):
    process, _, turn, events = _claude_turn(tmp_path)
    _read(process, events, _assistant(_tool_use("toolu_1")))
    process.broken = True

    assert turn.inject("hello?", message_id="apmsg_1") == InputOutcome(False, INPUT_PROCESS_GONE)
    assert turn._written == []


def test_a_held_message_the_process_cannot_take_is_not_reported_taken(tmp_path):
    process, _, turn, events = _claude_turn(tmp_path)
    turn.inject("hello?", message_id="apmsg_1")
    process.broken = True

    _read(process, events, _assistant(_tool_use("toolu_1")))

    assert turn._written == []


def test_a_message_the_cli_read_too_late_is_stopped_and_the_next_turn_starts_clean(tmp_path):
    process = _StreamingProcess()
    _, session, turn, events = _claude_turn(tmp_path, process)
    process.emit(_assistant(_tool_use("toolu_1")))
    next(events)
    turn.inject("also check the docs", message_id="apmsg_1")
    # The tool ended before the CLI read the message, and the model answered:
    # no echo came, so the CLI will answer it as a turn of its own.
    process.emit(_tool_result("toolu_1"), _assistant(_text("all done")), _RESULT)
    process.emit(
        _INIT,
        _echo("also check the docs"),
        _assistant(_text("an answer nobody asked this turn for")),
        {"type": "control_response", "response": {"subtype": "success"}},
        {"type": "result", "subtype": "error_during_execution", "is_error": True},
    )

    rest = list(events)

    # This turn ends on its own answer; the extra one is interrupted and
    # discarded, and the message is not reported as taken.
    assert [event.event_type for event in rest][-1] == TURN_COMPLETED
    assert USER_MESSAGE_EVENT not in [event.event_type for event in rest]
    assert turn.wait().final_output == "all done"
    interrupts = [
        json.loads(line)
        for line in process.sent
        if json.loads(line).get("type") == "control_request"
    ]
    assert [request["request"]["subtype"] for request in interrupts] == ["interrupt"]

    # The next turn reads its own lines, not the discarded turn's.
    assert session.retire_after_turn is False
    process.emit(_assistant(_text("second answer")), _RESULT)
    second = session.start_turn(TurnInput(prompt="and then", model="m"))
    assert second.wait().final_output == "second answer"


def test_when_no_turn_of_its_own_follows_the_next_turn_is_not_kept_waiting(tmp_path, monkeypatch):
    monkeypatch.setattr(claude_session, "CLAUDE_UNANSWERED_START_S", 0.05)
    process = _StreamingProcess()
    _, session, turn, events = _claude_turn(tmp_path, process)
    process.emit(_assistant(_tool_use("toolu_1")))
    next(events)
    turn.inject("also check the docs", message_id="apmsg_1")
    process.emit(_tool_result("toolu_1"), _assistant(_text("all done")), _RESULT)

    started = time.monotonic()
    rest = list(events)

    assert rest[-1].event_type == TURN_COMPLETED
    assert time.monotonic() - started < 5
    # One may still come, and would be read as the next turn's: that turn gets a new process.
    assert session.retire_after_turn is True
    with pytest.raises(drivers.DriverError, match="native session restart"):
        session.start_turn(TurnInput(prompt="and then", model="m"))


def _late_messages(process: _StreamingProcess, turn, events, *texts: str) -> None:
    """The turn takes ``texts`` during a tool, and its model answers without having read them."""
    process.emit(_assistant(_tool_use("toolu_1")))
    next(events)
    for number, text in enumerate(texts):
        assert turn.inject(text, message_id=f"apmsg_{number}") == InputOutcome(True)
    process.emit(_tool_result("toolu_1"), _assistant(_text("all done")), _RESULT)


def test_a_stop_with_a_message_not_read_yet_keeps_the_process(tmp_path):
    """The pinned 2.1.337 keeps the message through an interrupt and opens its turn at once."""
    acknowledged = {"type": "control_response", "response": {"subtype": "success"}}
    stopped = {"type": "result", "subtype": "error_during_execution", "is_error": True}
    process = _StreamingProcess()
    _, session, turn, events = _claude_turn(tmp_path, process)
    process.emit(_assistant(_tool_use("toolu_1")))
    next(events)
    turn.inject("also check the docs", message_id="apmsg_1")
    turn.interrupt()
    process.emit(acknowledged, _tool_result("toolu_1"), stopped)
    process.emit(_INIT, acknowledged, _echo("also check the docs"), stopped)

    list(events)

    assert turn.wait().status == "cancelled"
    # So a background command Claude started outlives the Stop.
    assert session.retire_after_turn is False


def test_a_turn_of_its_own_that_does_not_end_is_left_to_the_old_process(tmp_path, monkeypatch):
    monkeypatch.setattr(claude_session, "CLAUDE_UNANSWERED_END_S", 0.05)
    process = _StreamingProcess()
    _, session, turn, events = _claude_turn(tmp_path, process)
    _late_messages(process, turn, events, "also check the docs")
    process.emit(_INIT, _echo("also check the docs"))

    assert list(events)[-1].event_type == TURN_COMPLETED

    assert turn.wait().final_output == "all done"
    assert session.retire_after_turn is True


_TASK_LISTED = {
    "type": "system",
    "subtype": "background_tasks_changed",
    "tasks": [{"task_id": "bash-1", "task_type": "local_bash"}],
}
_NOTICE = _echo("<task-notification>\n<task-id>bash-1</task-id>\n</task-notification>")
_BY_NOTICE = {"origin": {"kind": "task-notification"}}


@pytest.mark.parametrize(
    ("texts", "echoes", "origin", "another_follows"),
    [
        (["check it", "and test it"], [_echo("check it\n", "and test it")], {}, False),
        # A slash command is run as a turn of its own, which need not echo it.
        (["/cost"], [], {}, False),
        (["/cost", "and test it"], [], {}, True),
        (["/cost", "and test it"], [_echo("and test it")], {}, True),
        (["/cost", "why is /cost so high"], [_echo("why is /cost so high")], {}, True),
        # A background task ended too, and Claude took its notice first. A turn that fails
        # before it echoes the notice, and one of a CLI that does not mark its result.
        (["check it"], [], _BY_NOTICE, True),
        (["check it"], [_NOTICE], {}, True),
        (["check it"], [_NOTICE, _echo("check it")], _BY_NOTICE, False),
    ],
)
def test_a_process_with_another_turn_to_run_for_late_messages_is_retired(
    tmp_path, texts, echoes, origin, another_follows
):
    """Only the first such turn is read: a second one's end would end the owner's next turn."""
    process = _StreamingProcess()
    _, session, turn, events = _claude_turn(tmp_path, process)
    process.emit(_TASK_LISTED)
    next(events)
    _late_messages(process, turn, events, *texts)
    process.emit(
        _INIT,
        *echoes,
        {"type": "control_response", "response": {"subtype": "success"}},
        {"type": "result", "subtype": "error_during_execution", "is_error": True, **origin},
    )

    assert list(events)[-1].event_type == TURN_COMPLETED

    assert session.retire_after_turn is another_follows


def _codex_turn(tmp_path):
    process = _LiveProcess()
    process.feed = _lines(
        {"id": "initialize-1", "result": {"userAgent": "codex"}},
        {"id": "thread-2", "result": {"thread": {"id": "thread-a"}}},
    )
    session = driver_for(CodexRuntime()).launch_live(_context(process, tmp_path, "codex"))
    session.ensure_started(model="gpt", reasoning_effort=None)
    process.feed = _lines({"id": "turn-3", "result": {"turn": {"id": "turn-a"}}})
    turn = session.start_turn(TurnInput(prompt="run it", model="gpt"))
    return process, turn


def _steer_in_background(turn, text: str, message_id: str = "apmsg_1"):
    outcome: list[InputOutcome] = []
    worker = threading.Thread(
        target=lambda: outcome.append(turn.inject(text, message_id=message_id))
    )
    worker.start()
    return worker, outcome


def _sent_steer(process: _LiveProcess) -> dict:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        for line in process.sent:
            request = json.loads(line)
            if request.get("method") == "turn/steer":
                return request
        time.sleep(0.01)
    raise AssertionError("no turn/steer was written")


def _steer_item(message_id: str | None, text: str, method: str = "item/started") -> str:
    """The item that puts a message in the model's history, as Codex 0.174.0 sends it."""
    item = {
        "type": "userMessage",
        "id": f"item-{message_id}",
        "clientId": message_id,
        "content": [{"type": "text", "text": text}],
    }
    return json.dumps(
        {"method": method, "params": {"threadId": "thread-a", "turnId": "turn-a", "item": item}}
    )


def test_codex_steers_the_turn_it_saw_running_once_for_every_duplicate(tmp_path):
    process, turn = _codex_turn(tmp_path)

    first, first_outcome = _steer_in_background(turn, "also run the linter")
    steer = _sent_steer(process)
    assert steer["params"] == {
        "threadId": "thread-a",
        "expectedTurnId": "turn-a",
        "clientUserMessageId": "apmsg_1",
        "input": [{"type": "text", "text": "also run the linter"}],
    }
    second, second_outcome = _steer_in_background(turn, "also run the linter")
    (answer,) = turn.events_for_line(
        json.dumps({"id": steer["id"], "result": {"turnId": "turn-a"}})
    )
    first.join(5)
    second.join(5)
    # A replay after the receipt settled gets it without a second native steer.
    replayed = turn.inject("also run the linter", message_id="apmsg_1")

    # Accepted, the message still waits for the running command to end.
    assert answer.event_type == LINE
    assert first_outcome == second_outcome == [InputOutcome(True)]
    assert replayed == InputOutcome(True)
    assert sum(json.loads(line).get("method") == "turn/steer" for line in process.sent) == 1


def test_codex_reports_a_steer_taken_at_the_item_that_gives_it_to_the_model(tmp_path):
    process, turn = _codex_turn(tmp_path)
    turn.inject_before_stream("also run the linter", message_id="apmsg_1")
    steer = _sent_steer(process)
    process.feed = [
        # The prompt's own item names no message.
        _steer_item(None, "run it"),
        json.dumps({"id": steer["id"], "result": {"turnId": "turn-a"}}),
        _steer_item("apmsg_1", "also run the linter"),
        _steer_item("apmsg_1", "also run the linter", "item/completed"),
        *_lines(
            {
                "method": "turn/completed",
                "params": {"turn": {"id": "turn-a", "status": "completed"}},
            }
        ),
    ]
    events = [event for event in turn.iter_events() if event.event_type != LINE][1:]
    assert [(event.event_type, event.payload.get("pending_message_id")) for event in events] == [
        (RAW, None),
        (USER_MESSAGE_EVENT, "apmsg_1"),
        ("lifecycle", None),
        (TURN_COMPLETED, None),
    ]
    assert events[1].payload["text"] == "also run the linter"


@pytest.mark.parametrize("ending", ["interrupted", "failed", None])
def test_a_steer_codex_dropped_is_not_reported_taken(tmp_path, ending):
    """Stopped before the running command ended, or the CLI died: no item came."""
    process, turn = _codex_turn(tmp_path)
    assert turn.inject_before_stream("also run the linter", message_id="apmsg_1").accepted
    completed = {"id": "turn-a", "status": ending}
    process.feed = _lines(
        {"id": _sent_steer(process)["id"], "result": {"turnId": "turn-a"}},
        *([{"method": "turn/completed", "params": {"turn": completed}}] if ending else []),
    )
    events = []
    with contextlib.nullcontext() if ending else pytest.raises(drivers.DriverError):
        events.extend(turn.iter_events())
    assert USER_MESSAGE_EVENT not in [event.event_type for event in events]


def test_a_steer_codex_dropped_can_be_sent_into_a_later_turn(tmp_path):
    process, turn = _codex_turn(tmp_path)
    turn.inject_before_stream("also run the linter", message_id="apmsg_1")
    process.feed = _lines(
        {"method": "turn/completed", "params": {"turn": {"id": "turn-a", "status": "interrupted"}}}
    )
    turn.wait()

    process.feed = _lines({"id": "turn-5", "result": {"turn": {"id": "turn-b"}}})
    later = turn._session.start_turn(TurnInput(prompt="go on", model="gpt"))
    assert later.inject_before_stream("also run the linter", message_id="apmsg_1").accepted
    (taken,) = later.events_for_line(_steer_item("apmsg_1", "also run the linter"))
    assert taken.event_type == USER_MESSAGE_EVENT


def test_codex_replays_an_uncertain_native_failure_to_concurrent_duplicates(tmp_path, monkeypatch):
    _process, turn = _codex_turn(tmp_path)
    entered = threading.Event()
    release = threading.Event()
    waiter_started = threading.Event()
    native_calls = 0

    def lose_native_response(_turn, _pending):
        nonlocal native_calls
        native_calls += 1
        entered.set()
        assert release.wait(5)
        raise drivers.DriverError("native response lost")

    original_wait = Future.result

    def mark_waiting(receipt, timeout=None):
        waiter_started.set()
        return original_wait(receipt, timeout)

    monkeypatch.setattr(turn._session, "inject_input", lose_native_response)
    monkeypatch.setattr(Future, "result", mark_waiting)
    errors: list[BaseException] = []

    def inject() -> None:
        try:
            turn.inject("also run the linter", message_id="apmsg_1")
        except BaseException as exc:
            errors.append(exc)

    owner = threading.Thread(target=inject)
    duplicate = threading.Thread(target=inject)
    owner.start()
    assert entered.wait(5)
    duplicate.start()
    assert waiter_started.wait(5)
    release.set()
    owner.join(5)
    duplicate.join(5)

    assert not owner.is_alive()
    assert not duplicate.is_alive()
    assert native_calls == 1
    assert len(errors) == 2
    assert all(isinstance(error, drivers.DriverError) for error in errors)
    assert [str(error) for error in errors] == ["native response lost"] * 2
    assert "apmsg_1" not in turn._input_receipts


@pytest.mark.parametrize(
    ("message", "reason"),
    [
        ("no active turn to steer", INPUT_TURN_ENDED),
        ("activeTurnNotSteerable", INPUT_REFUSED),
    ],
)
def test_codex_refusals_say_why(tmp_path, message, reason):
    process, turn = _codex_turn(tmp_path)

    worker, outcome = _steer_in_background(turn, "also run the linter")
    steer = _sent_steer(process)
    (answer,) = turn.events_for_line(
        json.dumps({"id": steer["id"], "error": {"code": -32600, "message": message}})
    )
    worker.join(5)

    assert outcome == [InputOutcome(False, reason)]
    assert answer.event_type == LINE


def test_a_slow_steer_is_not_a_refusal_and_is_still_reported_taken(tmp_path, monkeypatch):
    monkeypatch.setattr(codex_session, "STEER_REPLY_TIMEOUT_S", 0.05)
    process, turn = _codex_turn(tmp_path)

    assert turn.inject("anyone there?", message_id="apmsg_1") == InputOutcome(True)

    steer = _sent_steer(process)
    (late,) = turn.events_for_line(json.dumps({"id": steer["id"], "result": {}}))
    assert late.event_type == LINE
    (taken,) = turn.events_for_line(_steer_item("apmsg_1", "anyone there?"))
    assert taken.event_type == USER_MESSAGE_EVENT


def test_a_late_refusal_is_no_error_of_the_turn(tmp_path, monkeypatch):
    monkeypatch.setattr(codex_session, "STEER_REPLY_TIMEOUT_S", 0.05)
    process, turn = _codex_turn(tmp_path)
    turn.inject("anyone there?", message_id="apmsg_1")

    steer = _sent_steer(process)
    (late,) = turn.events_for_line(
        json.dumps({"id": steer["id"], "error": {"code": -32600, "message": "no active turn"}})
    )

    assert late.event_type == LINE


def test_codex_refuses_a_message_for_a_turn_that_is_over(tmp_path):
    process, turn = _codex_turn(tmp_path)
    process.feed = _lines(
        {"method": "turn/completed", "params": {"turn": {"id": "turn-a", "status": "completed"}}}
    )
    turn.wait()

    assert turn.inject("too late", message_id="apmsg_1") == InputOutcome(False, INPUT_TURN_ENDED)
    assert not any(json.loads(line).get("method") == "turn/steer" for line in process.sent)


def test_a_driver_without_the_seam_declines(tmp_path):
    process = PiProcess()
    session = driver_for(PiRuntime()).launch_live(_context(process, tmp_path, "pi"))
    session.ensure_started(model="m", reasoning_effort=None)
    turn = session.start_turn(TurnInput(prompt="hello", model="m"))
    sent = len(process.sent)

    assert turn.inject("hi", message_id="apmsg_1") == InputOutcome(False, INPUT_UNSUPPORTED)
    assert len(process.sent) == sent


def test_only_the_drivers_that_wire_it_take_a_message_mid_turn():
    declared = {
        runtime.name: driver_for(runtime).mid_turn
        for runtime in (
            ClaudeCodeRuntime(),
            CodexRuntime(),
            PiRuntime(),
            OpencodeRuntime(),
            KiloRuntime(),
        )
    }

    assert declared == {
        "claude-code": True,
        "codex": True,
        "pi": False,
        "opencode": False,
        "kilo": False,
    }


class _Supervisor:
    """The sandbox manager's view of the supervisor: one method, recorded."""

    def __init__(self, outcome: InputOutcome) -> None:
        self.outcome = outcome
        self.calls: list[tuple[str, str, str, str]] = []

    def refuse_deleted(self, _deleted) -> None:
        """No sandbox is deleted here."""

    def inject_input(
        self, thread_id: str, *, owner: str, message_id: str, text: str
    ) -> InputOutcome:
        self.calls.append((thread_id, owner, message_id, text))
        return self.outcome

    def reconcile(self):
        return []


def _sandbox_manager(supervisor) -> AsyncClient:
    app = create_app(
        backend=ProcessBackend(acknowledged_unsafe=True),
        token="sandbox-manager-secret",
        shared_session_supervisor=supervisor,
    )
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://sandbox_manager")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "outcome",
    [InputOutcome(False, INPUT_TURN_ENDED)],
)
async def test_the_sandbox_manager_answers_whether_the_turn_has_it(outcome):
    supervisor = _Supervisor(outcome)
    async with _sandbox_manager(supervisor) as client:
        response = await client.post(
            "/shared-sandboxes/athr_1/input",
            headers={"X-Agent-Workspace-Token": "sandbox-manager-secret"},
            json={"owner": "attempt:7", "message_id": "apmsg_1", "text": "also this"},
        )

    assert response.status_code == 200
    assert response.json() == {"accepted": outcome.accepted, "reason": outcome.reason}
    assert supervisor.calls == [("athr_1", "attempt:7", "apmsg_1", "also this")]


@pytest.mark.asyncio
async def test_the_sandbox_manager_takes_input_only_from_the_control_plane():
    supervisor = _Supervisor(InputOutcome(True))
    async with _sandbox_manager(supervisor) as client:
        response = await client.post(
            "/shared-sandboxes/athr_1/input",
            headers={"X-Agent-Workspace-Token": "wrong"},
            json={"owner": "attempt:7", "message_id": "apmsg_1", "text": "also this"},
        )

    assert response.status_code == 401
    assert supervisor.calls == []


def _supervisor(members: dict, now: list[float]) -> MemberSessions:
    supervisor = MemberSessions.__new__(MemberSessions)
    supervisor._state = SimpleNamespace(
        lock=threading.RLock(),
        members={
            thread_id: SimpleNamespace(members={thread_id: member})
            for thread_id, member in members.items()
        },
        held_inputs={},
        clock=lambda: now[0],
    )
    return supervisor


def _recording_turn():
    turn = SimpleNamespace(received=[])
    turn.inject = lambda text, *, message_id: (
        turn.received.append((message_id, text)),
        InputOutcome(True),
    )[1]
    return turn


def test_supervisor_gives_the_message_only_to_the_activation_it_names():
    turn = _recording_turn()
    member = SimpleNamespace(lease_owner="attempt:1", current_turn=turn)
    supervisor = _supervisor({"athr_1": member}, [0.0])

    assert supervisor.inject_input(
        "athr_1", owner="attempt:1", message_id="apmsg_1", text="y"
    ) == InputOutcome(True)
    # Another attempt's message is kept for that attempt, not given to this one.
    assert supervisor.inject_input(
        "athr_1", owner="attempt:2", message_id="apmsg_2", text="x"
    ) == InputOutcome(True)

    assert turn.received == [("apmsg_1", "y")]
    assert supervisor._take_held_inputs("athr_1", "attempt:2") == [PendingInput("apmsg_2", "x")]


def test_a_turn_that_has_not_started_here_gets_its_message_when_it_starts():
    now = [100.0]
    member = SimpleNamespace(lease_owner=None, current_turn=None)
    supervisor = _supervisor({"athr_1": member}, now)

    # Before the member is leased, and for a thread this sandbox manager has not seen.
    supervisor.inject_input("athr_1", owner="attempt:3", message_id="apmsg_1", text="a")
    supervisor.inject_input("athr_1", owner="attempt:3", message_id="apmsg_1", text="a")
    supervisor.inject_input("athr_9", owner="attempt:4", message_id="apmsg_2", text="b")
    supervisor.inject_input("athr_1", owner="attempt:2", message_id="apmsg_3", text="stale")

    # The turn that starts takes its own, once; a stale attempt's is dropped.
    assert supervisor._take_held_inputs("athr_1", "attempt:3") == [PendingInput("apmsg_1", "a")]
    assert supervisor._take_held_inputs("athr_1", "attempt:2") == []
    # One that waits too long is left to the control plane.
    now[0] += HELD_INPUT_TTL_S + 1
    assert supervisor._take_held_inputs("athr_9", "attempt:4") == []


def test_a_message_whose_turn_never_starts_is_forgotten_without_another_of_its_chat():
    now = [0.0]
    supervisor = _supervisor({}, now)
    supervisor.inject_input("athr_1", owner="attempt:1", message_id="apmsg_1", text="a")
    supervisor.inject_input("athr_2", owner="attempt:2", message_id="apmsg_2", text="b")
    now[0] += HELD_INPUT_TTL_S - 1
    supervisor.inject_input("athr_2", owner="attempt:2", message_id="apmsg_3", text="c")
    now[0] += 1

    supervisor.drop_expired_inputs()

    assert list(supervisor._state.held_inputs) == ["athr_2"]
    assert supervisor._take_held_inputs("athr_2", "attempt:2") == [PendingInput("apmsg_3", "c")]


def test_the_background_pass_forgets_expired_messages():
    waits = iter([False, True])
    done: list[str] = []
    supervisor = SharedChatSessionSupervisor.__new__(SharedChatSessionSupervisor)
    supervisor._stop = SimpleNamespace(wait=lambda _seconds: next(waits))
    supervisor._sweep_interval_s = 0
    supervisor._loops = SimpleNamespace(run=lambda _name: contextlib.nullcontext())
    supervisor.guard_network = lambda: SimpleNamespace(unproven=None)
    supervisor.close_lost_turns = lambda: done.append("lost turns")
    supervisor._sessions = SimpleNamespace(drop_expired_inputs=lambda: done.append("messages"))

    supervisor._guard_loop()

    assert sorted(done) == ["lost turns", "messages"]


def test_a_message_held_for_an_attempt_that_ended_is_held_for_the_next_one_too():
    supervisor = _supervisor({}, [0.0])
    for owner in ("attempt:1", "attempt:2", "attempt:1"):
        supervisor.inject_input("athr_1", owner=owner, message_id="apmsg_1", text="a")

    assert supervisor._take_held_inputs("athr_1", "attempt:2") == [PendingInput("apmsg_1", "a")]


def test_messages_held_for_a_codex_turn_start_it_without_waiting_for_their_answers(
    tmp_path, monkeypatch
):
    """Only the stream reads an answer, and the stream starts after ``start_turn`` returns."""
    process, turn = _codex_turn(tmp_path)

    class CodexTransport(StandInTransport):
        def start_turn(self, **_kwargs):
            return turn

    class Factory(StandInTransportFactory):
        def open(self, spec, launch, *, deadline=None, **options):
            return CodexTransport(launch)

    waits: list[float] = []
    monkeypatch.setattr(
        drivers._ProtocolReply, "wait", lambda _reply, timeout: waits.append(timeout)
    )
    supervisor = hooked_supervisor(_Manager(), transport_factory=Factory())
    lease = supervisor.acquire(
        _spec(),
        thread_id="athr_source",
        owner="attempt:1",
        activation_generation=1,
        has_settled_context=True,
        manifest=_members(),
    )
    supervisor.ensure_resident(
        "athr_source",
        lease.token,
        _launch("athr_source", native_session_id="native-source", slot=0),
    )

    def hand_over(message_id: str, text: str) -> InputOutcome:
        return supervisor.inject_input(
            "athr_source", owner="attempt:1", message_id=message_id, text=text
        )

    def steers() -> list[tuple[str, str]]:
        sent = [json.loads(line) for line in process.sent]
        return [
            (request["params"]["clientUserMessageId"], request["params"]["input"][0]["text"])
            for request in sent
            if request.get("method") == "turn/steer"
        ]

    assert hand_over("apmsg_1", "first") == hand_over("apmsg_2", "second") == InputOutcome(True)
    supervisor.start_turn(
        "athr_source", lease.token, prompt="run it", model="gpt", reasoning_effort=None
    )

    assert waits == []
    assert steers() == [("apmsg_1", "first"), ("apmsg_2", "second")]
    # A replay of a held message is answered by its receipt, not steered again.
    assert hand_over("apmsg_1", "first") == InputOutcome(True)
    # The stream reports each one taken where the model gets it.
    taken = [turn.events_for_line(_steer_item(*steer))[0] for steer in steers()]
    assert [(event.event_type, event.payload["pending_message_id"]) for event in taken] == [
        (USER_MESSAGE_EVENT, "apmsg_1"),
        (USER_MESSAGE_EVENT, "apmsg_2"),
    ]
    # A message sent into the running turn still waits, so an early refusal is heard.
    hand_over("apmsg_3", "third")
    assert waits == [codex_session.STEER_REPLY_TIMEOUT_S]
