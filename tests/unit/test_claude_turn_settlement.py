"""A resident Claude turn ends when Claude has answered everything it owes."""

from __future__ import annotations

import json
import queue
import threading
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.model_urls import connection_url
from tests.support.native_answers import answer_question
from tests.support.runner_fakes import settlements
from tests.support.sandbox_manager_stand_ins import SharedSupervisor, manager_app
from tests.unit.test_agent_runner import _run_shared_boundary_case

from cloud_agent_host.cli_connection import EMPTY_RUNTIME_MCP_CONFIG
from cloud_agent_host.drivers import (
    TURN_COMPLETED,
    USER_MESSAGE_EVENT,
    HarnessTurn,
    InputOutcome,
    LaunchContext,
    StaleActivationWrite,
    TurnInput,
    TurnResult,
)
from cloud_agent_host.observe.guest_observer import GuestObservation
from cloud_agent_host.observe.turn_recorder import SharedTurnTelemetry
from cloud_agent_host.runtimes import ClaudeCodeRuntime
from cloud_agent_host.runtimes.claude import background as claude_background
from cloud_agent_host.runtimes.claude.background import notified_tasks
from cloud_agent_host.runtimes.claude.session import ClaudeCodeLiveSession
from cloud_agent_host.runtimes.live import driver_for
from cloud_agent_host.sandbox_manager_client import SandboxManagerClient
from cloud_agent_host.turn import shared_live_attempt, turn_stream

if TYPE_CHECKING:
    from collections.abc import Callable

#: Long enough for a loaded CI worker, far shorter than "never".
_SETTLE_S = 10.0
#: How long a turn that must keep waiting is watched not to end.
_STILL_WAITING_S = 0.3

#: Captured before any test replaces it, so the end-to-end case can put the
#: real relay back under the runner harness that stubs it.
_REAL_STREAM_SHARED_TURN = turn_stream._stream_shared_agent_turn


class _ResidentProcess:
    """A resident CLI: stdout stays open and silent after its last line."""

    def __init__(self) -> None:
        self.sent: list[str] = []
        self._stdout: queue.Queue[str | None] = queue.Queue()
        self._exit: int | None = None

    def emit(self, *records: dict[str, Any]) -> None:
        for record in records:
            self._stdout.put(json.dumps(record))

    def write_line(self, text: str) -> None:
        self.sent.append(text)

    def lines(self):
        while (line := self._stdout.get()) is not None:
            yield line

    def close_stdin(self) -> None:
        self._end(0)

    def kill(self) -> None:
        self._end(-9)

    abandon = kill

    def _end(self, code: int) -> None:
        if self._exit is None:
            self._exit = code
            self._stdout.put(None)

    def poll(self) -> int | None:
        return self._exit

    def wait(self) -> int:
        return self._exit or 0

    def stderr_text(self) -> str:
        return ""

    def meter_records(self) -> list[Any]:
        """No request meter runs beside this stand-in."""
        return []


@pytest.fixture
def resident(tmp_path):
    """A live Claude session on one resident process, closed after the test."""
    process = _ResidentProcess()
    spawned: list[list[str]] = []

    def spawn_live(argv, _env):
        spawned.append(argv)
        return process

    session = driver_for(ClaudeCodeRuntime()).launch_live(
        LaunchContext(
            workdir="/w",
            model_base_url=connection_url("claude-code"),
            credential="agr",
            mcp_config=EMPTY_RUNTIME_MCP_CONFIG,
            state_dir=str(tmp_path),
            spawn_live=spawn_live,
        )
    )
    assert isinstance(session, ClaudeCodeLiveSession)
    yield SimpleNamespace(process=process, session=session, spawned=spawned)
    # Ends a turn the test left waiting: its stream reaches EOF.
    session.close()


class _Background:
    """``work`` on a thread of its own, so a test can fail where it would hang."""

    def __init__(self, work: Callable[[], Any]) -> None:
        self._done: list[Any] = []
        self._error: list[BaseException] = []
        self._thread = threading.Thread(target=self._run, args=(work,), daemon=True)
        self._thread.start()

    def _run(self, work: Callable[[], Any]) -> None:
        try:
            self._done.append(work())
        except BaseException as exc:  # re-raised on the test's thread
            self._error.append(exc)

    def still_running(self) -> bool:
        self._thread.join(_STILL_WAITING_S)
        return self._thread.is_alive()

    def result(self, what: str = "the turn did not settle") -> Any:
        self._thread.join(_SETTLE_S)
        if self._thread.is_alive():
            pytest.fail(f"{what} within {_SETTLE_S:.0f}s although Claude is idle after its result")
        if self._error:
            raise self._error[0]
        return self._done[0]


def _settled(turn) -> TurnResult:
    """``turn.wait()``, failing instead of hanging when the turn never ends."""
    return _Background(turn.wait).result()


# The wire records, shaped as Claude Code writes them in headless stream-json.
_INIT = {"type": "system", "subtype": "init"}
_RESULT = {"type": "result", "subtype": "success"}
_NOTIFIED = {"type": "result", "subtype": "success", "origin": {"kind": "task-notification"}}
_INTERRUPTED = {"type": "control_response", "response": {"subtype": "success"}}


def _say(text: str) -> dict[str, Any]:
    return {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}


def _call(tool_use_id: str, command: str) -> dict[str, Any]:
    return {
        "type": "assistant",
        "message": {
            "content": [
                {
                    "type": "tool_use",
                    "id": tool_use_id,
                    "name": "Bash",
                    "input": {"command": command},
                }
            ]
        },
    }


def _claude_question(native_id: str) -> dict[str, Any]:
    return {
        "type": "control_request",
        "request_id": native_id,
        "request": {
            "subtype": "can_use_tool",
            "tool_name": "AskUserQuestion",
            "input": {
                "questions": [
                    {
                        "question": "Choose a route",
                        "header": "Route",
                        "options": [
                            {"label": "A", "description": "First"},
                            {"label": "B", "description": "Second"},
                        ],
                        "multiSelect": False,
                    }
                ]
            },
        },
    }


def _claude_permission(native_id: str) -> dict[str, Any]:
    return {
        "type": "control_request",
        "request_id": native_id,
        "request": {
            "subtype": "can_use_tool",
            "tool_name": "unavailable-permission",
            "input": {},
        },
    }


def test_nonsettling_notification_result_preserves_claude_activation_io(resident):
    """A notice result cannot close the prompt's live permission/question channel."""
    process = resident.process
    process.emit(
        _INIT,
        _running(("agent-1", "local_agent")),
        _claude_question("stale-question"),
    )
    turn = _turn(resident, "primary prompt")
    registered: queue.Queue[str] = queue.Queue()
    remember = turn.remember_question

    def remember_and_signal(native_id, questions, respond, **kwargs):
        remember(native_id, questions, respond, **kwargs)
        registered.put(native_id)

    turn.remember_question = remember_and_signal
    stream = _Background(lambda: list(turn.iter_events()))

    def registered_request() -> str:
        try:
            return registered.get(timeout=2)
        except queue.Empty:
            if stream._error:
                raise stream._error[0] from None
            pytest.fail("Claude did not register the next native question")

    assert registered_request() == "stale-question"
    old_pending = turn.pending_questions()
    assert len(old_pending) == 1
    stale_request_id = old_pending[0]["request_id"]

    # Claude reports a finished background-task notification before echoing
    # the primary prompt. The result is non-settling while agent-1 is active.
    process.emit(
        _notice("agent-1"),
        _NOTIFIED,
        _claude_permission("permission-after-notice"),
        _claude_question("question-after-notice"),
    )
    assert registered_request() == "question-after-notice"
    pending = turn.pending_questions()
    assert len(pending) == 2
    old_question = next(item for item in pending if item["request_id"] == stale_request_id)
    assert old_question["questions"]
    old_choice = old_question["questions"][0]["id"]
    assert answer_question(turn, stale_request_id, {old_choice: ["A"]}).accepted
    assert any(
        json.loads(line).get("type") == "control_response"
        and json.loads(line).get("response", {}).get("request_id") == "stale-question"
        for line in process.sent
    )
    pending = turn.pending_questions()
    assert len(pending) == 1
    assert pending[0]["request_id"] != stale_request_id

    assert turn.inject("release this held message", message_id="held-after-notice").accepted
    question_id = pending[0]["questions"][0]["id"]
    assert answer_question(turn, pending[0]["request_id"], {question_id: ["A"]}).accepted
    process.emit(
        _call("tool-after-notice", "run the held message"),
        _read("release this held message"),
        _tool_result("tool-after-notice", "done"),
        _finished("agent-1"),
        _running(),
        _read("primary prompt"),
        _say("continued after the notification"),
        _RESULT,
    )
    events = stream.result("Claude did not settle after its prompt and background task completed")

    sent = [json.loads(line) for line in process.sent]
    assert any(
        row.get("type") == "control_response"
        and row.get("response", {}).get("request_id") == "permission-after-notice"
        for row in sent
    )
    assert any(
        row.get("type") == "control_response"
        and row.get("response", {}).get("request_id") == "question-after-notice"
        for row in sent
    )
    assert (
        sum(
            row.get("type") == "user"
            and "release this held message" in str(row.get("message", {}).get("content", ""))
            for row in sent
        )
        == 1
    )
    assert any(
        event.event_type == USER_MESSAGE_EVENT
        and event.payload.get("text") == "release this held message"
        for event in events
    )
    assert turn.pending_questions() == []

    before_stale_write = len(process.sent)
    with pytest.raises(StaleActivationWrite):
        turn._session._write_line('{"type":"late-control"}', activation=turn)
    assert len(process.sent) == before_stale_write


class _ObservedLock:
    """Real mutex with an event for proving a writer reached admission wait."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.contended = threading.Event()

    def acquire(self, timeout: float = -1) -> bool:
        if self._lock.locked():
            self.contended.set()
        if timeout < 0:
            return self._lock.acquire()
        return self._lock.acquire(timeout=timeout)

    def release(self) -> None:
        self._lock.release()


def test_canceled_question_waiting_for_native_writer_admission_is_not_delivered(resident):
    """Withdrawal before the writer lock is admission must fence the claim."""
    process = resident.process
    process.emit(_INIT, _running(), _claude_question("canceled-question"))
    turn = _turn(resident, "answer the question")
    registered: queue.Queue[str] = queue.Queue()
    original_remember = turn.remember_question

    def remember_and_signal(native_id, questions, respond, **kwargs):
        original_remember(native_id, questions, respond, **kwargs)
        if native_id in turn._question_keys:
            registered.put(native_id)

    turn.remember_question = remember_and_signal
    _Background(lambda: list(turn.iter_events()))
    assert registered.get(timeout=_SETTLE_S) == "canceled-question"
    old_request_id = turn.pending_questions()[0]["request_id"]

    writer = turn._session._input_writer
    assert writer is not None
    observed = _ObservedLock()
    writer._write_lock = observed
    assert observed.acquire()
    canceled = threading.Event()
    original_forget = turn.forget_question

    def forget_and_signal(native_id, **kwargs):
        original_forget(native_id, **kwargs)
        if native_id == "canceled-question":
            canceled.set()

    turn.forget_question = forget_and_signal
    outcomes: queue.Queue[InputOutcome] = queue.Queue()
    answer = threading.Thread(
        target=lambda: outcomes.put(answer_question(turn, old_request_id, {"0": ["A"]})),
        daemon=True,
    )
    start = len(process.sent)
    answer.start()
    assert observed.contended.wait(_SETTLE_S), "answer never waited for writer admission"

    # A replacement request gets a distinct native identity. The old claimed
    # response must not acquire authority over that replacement.
    process.emit(
        {"type": "control_cancel_request", "request_id": "canceled-question"},
        _claude_question("replacement-request-id"),
    )
    assert canceled.wait(_SETTLE_S), "native cancellation was not processed"
    assert registered.get(timeout=_SETTLE_S) == "replacement-request-id"
    replacement = turn.pending_questions()[0]
    assert replacement["request_id"] != old_request_id

    observed.release()
    answer.join(_SETTLE_S)
    assert not answer.is_alive(), "queued answer did not finish within its deadline"
    outcome = outcomes.get(timeout=1)
    assert not outcome.accepted
    assert len(process.sent) == start

    question_id = replacement["questions"][0]["id"]
    assert answer_question(turn, replacement["request_id"], {question_id: ["B"]}).accepted
    sent = [json.loads(line) for line in process.sent[start:]]
    assert [
        row["response"]["request_id"] for row in sent if row.get("type") == "control_response"
    ] == ["replacement-request-id"]


def test_nonsettling_result_preserves_queued_question_answer_authority(resident):
    process = resident.process
    process.emit(
        _INIT,
        _running(("agent-1", "local_agent")),
        _claude_question("question-through-notice"),
    )
    turn = _turn(resident, "answer the question")
    registered: queue.Queue[str] = queue.Queue()
    original_remember = turn.remember_question

    def remember_and_signal(native_id, questions, respond, **kwargs):
        original_remember(native_id, questions, respond, **kwargs)
        if native_id in turn._question_keys:
            registered.put(native_id)

    turn.remember_question = remember_and_signal
    _Background(lambda: list(turn.iter_events()))
    assert registered.get(timeout=_SETTLE_S) == "question-through-notice"
    request_id = turn.pending_questions()[0]["request_id"]
    writer = turn._session._input_writer
    assert writer is not None
    observed = _ObservedLock()
    writer._write_lock = observed
    assert observed.acquire()
    outcomes: queue.Queue[InputOutcome] = queue.Queue()
    answer = threading.Thread(
        target=lambda: outcomes.put(answer_question(turn, request_id, {"0": ["A"]})),
        daemon=True,
    )
    answer.start()
    assert observed.contended.wait(_SETTLE_S), "answer never waited for writer admission"

    process.emit(
        _notice("agent-1"),
        _NOTIFIED,
        _claude_question("question-after-notice"),
    )
    assert registered.get(timeout=_SETTLE_S) == "question-after-notice"
    assert "question-through-notice" in turn._question_records
    observed.release()
    answer.join(_SETTLE_S)
    assert not answer.is_alive(), "queued answer did not finish within its deadline"
    assert outcomes.get(timeout=1).accepted
    responses = [
        json.loads(line)["response"]["request_id"]
        for line in process.sent
        if json.loads(line).get("type") == "control_response"
    ]
    assert responses.count("question-through-notice") == 1


def test_terminal_result_fences_question_waiting_for_native_admission(resident):
    process = resident.process
    process.emit(_INIT, _claude_question("terminal-question"))
    turn = _turn(resident, "answer the question")
    registered = threading.Event()
    original_remember = turn.remember_question

    def remember_and_signal(native_id, questions, respond, **kwargs):
        original_remember(native_id, questions, respond, **kwargs)
        if native_id in turn._question_keys:
            registered.set()

    turn.remember_question = remember_and_signal
    _Background(lambda: list(turn.iter_events()))
    assert registered.wait(_SETTLE_S), "native question was not registered"
    request_id = turn.pending_questions()[0]["request_id"]
    writer = turn._session._input_writer
    assert writer is not None
    observed = _ObservedLock()
    writer._write_lock = observed
    assert observed.acquire()
    cleared = threading.Event()
    original_clear = turn._clear_questions

    def clear_and_signal(*args, **kwargs):
        original_clear(*args, **kwargs)
        cleared.set()

    turn._clear_questions = clear_and_signal
    outcomes: queue.Queue[InputOutcome] = queue.Queue()
    answer = threading.Thread(
        target=lambda: outcomes.put(answer_question(turn, request_id, {"0": ["A"]})),
        daemon=True,
    )
    start = len(process.sent)
    answer.start()
    assert observed.contended.wait(_SETTLE_S), "answer never waited for writer admission"
    process.emit(_read("answer the question"), _RESULT)
    assert cleared.wait(_SETTLE_S), "terminal result did not clear question authority"
    observed.release()
    answer.join(_SETTLE_S)
    assert not answer.is_alive(), "terminal queued answer did not finish within its deadline"
    assert not outcomes.get(timeout=1).accepted
    assert not any(
        json.loads(line).get("type") == "control_response" for line in process.sent[start:]
    )


def test_cancel_after_question_transport_admission_does_not_restore_answer(resident):
    process = resident.process
    process.emit(_INIT, _claude_question("admitted-question"))
    turn = _turn(resident, "answer the question")
    registered = threading.Event()
    original_remember = turn.remember_question

    def remember_and_signal(native_id, questions, respond, **kwargs):
        original_remember(native_id, questions, respond, **kwargs)
        if native_id in turn._question_keys:
            registered.set()

    turn.remember_question = remember_and_signal
    _Background(lambda: list(turn.iter_events()))
    assert registered.wait(_SETTLE_S), "native question was not registered"
    request_id = turn.pending_questions()[0]["request_id"]
    writer = turn._session._input_writer
    assert writer is not None
    entered_write = threading.Event()
    release_write = threading.Event()
    actual_write = writer._write_line

    def blocked_write(line):
        entered_write.set()
        if not release_write.wait(_SETTLE_S):
            raise TimeoutError("test did not release admitted native write")
        actual_write(line)

    writer._write_line = blocked_write
    canceled = threading.Event()
    original_forget = turn.forget_question

    def forget_and_signal(native_id, **kwargs):
        original_forget(native_id, **kwargs)
        if native_id == "admitted-question":
            canceled.set()

    turn.forget_question = forget_and_signal
    outcomes: queue.Queue[InputOutcome] = queue.Queue()
    answer = threading.Thread(
        target=lambda: outcomes.put(answer_question(turn, request_id, {"0": ["A"]})),
        daemon=True,
    )
    answer.start()
    assert entered_write.wait(_SETTLE_S), "answer did not reach the admitted write"
    process.emit({"type": "control_cancel_request", "request_id": "admitted-question"})
    assert canceled.wait(_SETTLE_S), "native cancellation was not processed"
    release_write.set()
    answer.join(_SETTLE_S)
    assert not answer.is_alive(), "admitted answer did not finish within its deadline"
    assert outcomes.get(timeout=1).accepted
    assert not turn.pending_questions()
    responses = [
        json.loads(line)["response"]["request_id"]
        for line in process.sent
        if json.loads(line).get("type") == "control_response"
    ]
    assert responses.count("admitted-question") == 1


def _tool_result(tool_use_id: str, text: str) -> dict[str, Any]:
    return {
        "type": "user",
        "message": {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": tool_use_id, "content": text}],
        },
    }


def _running(*tasks: tuple[str, str]) -> dict[str, Any]:
    return {
        "type": "system",
        "subtype": "background_tasks_changed",
        "tasks": [{"task_id": task_id, "task_type": kind} for task_id, kind in tasks],
    }


def _backgrounded(task_id: str) -> dict[str, Any]:
    """A foreground command moved to the background after its tool timeout."""
    return {
        "type": "system",
        "subtype": "task_updated",
        "task_id": task_id,
        "patch": {"is_backgrounded": True},
    }


def _finished(task_id: str, status: str = "completed") -> dict[str, Any]:
    return {"type": "system", "subtype": "task_notification", "task_id": task_id, "status": status}


def _notice(task_id: str, *, origin: bool = True) -> dict[str, Any]:
    """Claude reading a finished task's notification into the conversation."""
    summary = f'Background command "npm test" ({task_id}) completed (exit code 0)'
    record: dict[str, Any] = {
        "type": "user",
        "isReplay": True,
        "parent_tool_use_id": None,
        "message": {
            "role": "user",
            "content": (
                f"<task-notification>\n<task-id>{task_id}</task-id>\n"
                "<tool-use-id>toolu_tests</tool-use-id>\n"
                f"<output-file>/tmp/claude/tasks/{task_id}.output</output-file>\n"
                f"<status>completed</status>\n<summary>{summary}</summary>\n"
                "</task-notification>"
            ),
        },
    }
    if origin:
        record["origin"] = {"kind": "task-notification"}
    return record


def _read(text: str) -> dict[str, Any]:
    """The CLI echoing a stdin message at the moment it reads it."""
    return {
        "type": "user",
        "isReplay": True,
        "message": {"role": "user", "content": [{"type": "text", "text": text}]},
    }


def _shell_backgrounded_by_its_timeout(task_id: str = "bash-1") -> list[dict[str, Any]]:
    """``npm test`` outlives its tool timeout and keeps running in the background."""
    return [
        _call("toolu_tests", "npm test"),
        _running((task_id, "local_bash")),
        _backgrounded(task_id),
        _tool_result(
            "toolu_tests", f"Command is still running in the background with ID: {task_id}"
        ),
    ]


def _absorbed(task_id: str, *, origin: bool, read_first: bool) -> list[dict[str, Any]]:
    """The task ends during a tool call; Claude reads its notice before its next step."""
    finished = [_finished(task_id), _running()]
    notice = [_notice(task_id, origin=origin)]
    return [
        _call("toolu_poll", f"tail -n 20 /tmp/claude/tasks/{task_id}.output"),
        *(notice if read_first else finished),
        _tool_result("toolu_poll", "Tests: 214 passed"),
        *(finished if read_first else notice),
    ]


def _turn(resident, prompt: str):
    return resident.session.start_turn(TurnInput(prompt=prompt, model="m"))


def _prompts(process: _ResidentProcess) -> list[str]:
    return [
        json.loads(line)["message"]["content"][0]["text"]
        for line in process.sent
        if json.loads(line).get("type") == "user"
    ]


@pytest.mark.parametrize("origin", [True], ids=["2.1.300-origin"])
@pytest.mark.parametrize(
    "read_first", [False, True], ids=["notified-then-read", "read-then-notified"]
)
def test_a_background_shell_notice_read_inside_the_turn_settles_at_its_result(
    resident, monkeypatch, origin, read_first
):
    """The hang on a host: Agent Finished was shown, the attempt never ended."""
    parsed: list[str] = []
    matched: list[str] = []
    real_parse, real_notified = claude_background.parsed_cli_line, claude_background.notified_tasks

    def parse(line):
        parsed.append(line)
        return real_parse(line)

    def notified(record, text, known):
        matched.append(text)
        return real_notified(record, text, known)

    monkeypatch.setattr(claude_background, "parsed_cli_line", parse)
    monkeypatch.setattr(claude_background, "notified_tasks", notified)
    process = resident.process
    feed = [
        _INIT,
        _read("run the tests"),
        *_shell_backgrounded_by_its_timeout(),
        *_absorbed("bash-1", origin=origin, read_first=read_first),
        _say("All 214 tests pass."),
        _RESULT,
    ]
    process.emit(*feed)
    turn = _turn(resident, "run the tests")
    events = _Background(lambda: list(turn.iter_events())).result(
        "the turn's event stream did not reach its boundary"
    )

    assert events[-1].event_type == TURN_COMPLETED
    assert events[-1].payload["final_output"] == "All 214 tests pass."
    assert len(parsed) == len(feed)
    assert len(matched) == 2  # the prompt's echo and the notice's
    result = _settled(turn)
    assert result.status == "completed"
    assert result.native_turn_settled is True
    assert result.exit_code == 0
    # Nothing was interrupted and the process keeps its residency.
    assert resident.session.retire_after_turn is False
    assert resident.session.process_alive()

    process.emit(_INIT, _read("now lint it"), _say("lint is clean"), _RESULT)
    follow_up = _settled(_turn(resident, "now lint it"))

    assert follow_up.status == "completed"
    assert follow_up.final_output == "lint is clean"
    assert len(resident.spawned) == 1
    assert _prompts(process) == ["run the tests", "now lint it"]


def test_a_running_background_agent_still_holds_the_result(resident):
    """Reading one task's notice does not end the wait for an agent still running."""
    process = resident.process
    process.emit(
        _INIT,
        _running(("agent-1", "local_agent"), ("bash-1", "local_bash")),
        _call("toolu_poll", "tail -n 20 /tmp/claude/tasks/bash-1.output"),
        _running(("agent-1", "local_agent")),
        _finished("bash-1"),
        _tool_result("toolu_poll", "done"),
        _notice("bash-1"),
        _say("tests pass; the agent is still reviewing"),
        _RESULT,
    )
    waiting = _Background(_turn(resident, "test it and review it").wait)
    assert waiting.still_running(), "the turn ended while its background agent was running"

    process.emit(
        _running(), _finished("agent-1"), _INIT, _say("the review found nothing"), _NOTIFIED
    )
    result = waiting.result()

    assert result.final_output == (
        "tests pass; the agent is still reviewing\n\nthe review found nothing"
    )


def test_a_result_the_turn_goes_on_after_says_so(resident):
    """Its first result is not the end while an agent runs, so no reader may take it for one."""
    process = resident.process
    process.emit(
        _INIT,
        _running(("agent-1", "local_agent")),
        _say("started"),
        _RESULT,
        _running(),
        _finished("agent-1"),
        _INIT,
        _say("the review found nothing"),
        _NOTIFIED,
    )
    turn = _turn(resident, "review it")
    events = _Background(lambda: list(turn.iter_events())).result()

    results = [event.payload for event in events if event.payload.get("phase") == "result"]
    assert [payload.get("settles_turn") for payload in results] == [False, None]


def test_a_notice_left_unread_at_the_result_still_waits_for_its_own_turn(resident):
    """A task that ends during the model's last request is answered after the result."""
    process = resident.process
    process.emit(
        _INIT,
        _running(("bash-1", "local_bash"), ("bash-2", "local_bash")),
        *_absorbed("bash-1", origin=True, read_first=False),
        _finished("bash-2"),
        _running(),
        _say("bash-2 is still running"),
        _RESULT,
    )
    waiting = _Background(_turn(resident, "run both").wait)
    assert waiting.still_running(), "the turn ended before Claude answered bash-2"

    process.emit(_INIT, _notice("bash-2"), _say("bash-2 finished too"), _NOTIFIED)
    result = waiting.result()

    assert result.status == "completed"
    assert result.final_output == "bash-2 is still running\n\nbash-2 finished too"

    process.emit(_INIT, _read("next"), _say("next answer"), _RESULT)
    assert _settled(_turn(resident, "next")).final_output == "next answer"


@pytest.mark.parametrize(
    ("status", "reason"), [("failed", "unfinished_at_resume"), ("stopped", "worker_restart")]
)
def test_a_task_a_resumed_process_closed_opens_no_turn(resident, status, reason):
    """Claude Code starts no turn for a task its resumed process closed."""
    process = resident.process
    closed = {**_finished("agent-1", status), "reason": reason}
    if reason == "unfinished_at_resume":
        closed["task_type"] = "local_agent"
    process.emit(
        _INIT,
        _running(("agent-1", "local_agent")),
        _running(),
        closed,
        _say("picked up where it stopped"),
        _RESULT,
    )

    result = _settled(_turn(resident, "go on"))

    assert result.status == "completed"
    assert result.final_output == "picked up where it stopped"


def test_cancelling_a_turn_waiting_for_a_notification_turn_still_cancels(resident):
    process = resident.process
    process.emit(
        _INIT,
        _running(("bash-1", "local_bash")),
        _finished("bash-1"),
        _running(),
        _say("started"),
        _RESULT,
    )
    turn = _turn(resident, "serve")
    for event in turn.iter_events():
        if event.payload.get("phase") == "result":
            turn.interrupt()
            process.emit(_INTERRUPTED)

    result = _settled(turn)

    assert result.status == "cancelled"
    assert json.loads(process.sent[-1])["request"]["subtype"] == "interrupt"
    assert resident.session.retire_after_turn is False


def test_a_notice_read_between_turns_is_not_taken_for_the_next_prompt(resident):
    """``status`` appears in every notice; reading one is not reading the prompt."""
    process = resident.process
    process.emit(_INIT, _running(("bash-1", "local_bash")), _say("server up"), _RESULT)
    assert _settled(_turn(resident, "serve")).final_output == "server up"

    # The server exits as the prompt is sent, so Claude's own turn comes first.
    turn = _turn(resident, "status")
    process.emit(
        _running(),
        _finished("bash-1"),
        _INIT,
        _notice("bash-1"),
        _say("the server exited"),
        _NOTIFIED,
        _read("status"),
        _INIT,
        _say("it is down"),
        _RESULT,
    )
    result = _settled(turn)

    assert result.final_output == "the server exited\n\nit is down"

    process.emit(_INIT, _read("next"), _say("next answer"), _RESULT)
    assert _settled(_turn(resident, "next")).final_output == "next answer"


def _api_failure(*, notified: bool = False) -> list[dict[str, Any]]:
    """How the pinned 2.1.337 ends a turn whose model request failed."""
    text = "API Error: 529 Overloaded"
    failed = {
        **(_NOTIFIED if notified else _RESULT),
        "is_error": True,
        "terminal_reason": "api_error",
        "api_error_status": 529,
        "result": text,
    }
    return [{**_say(text), "error": "server_error"}, failed]


_UNREADABLE_ANSWER = {"type": "assistant", "message": {"content": "not a list of blocks"}}


@pytest.mark.parametrize(
    "ending",
    [_api_failure(notified=True), [_UNREADABLE_ANSWER, _NOTIFIED]],
    ids=["api-failure", "unreadable-answer"],
)
def test_a_failed_notice_turn_does_not_fail_the_prompt_answered_after_it(resident, ending):
    """What failed belongs to the turn Claude opened by itself between the owner's two."""
    process = resident.process
    process.emit(_INIT, _running(("bash-1", "local_bash")), _say("server up"), _RESULT)
    assert _settled(_turn(resident, "serve")).final_output == "server up"

    process.emit(
        _finished("bash-1"),
        _running(),
        _INIT,
        *ending,
        _INIT,
        _read("status"),
        _say("it is down"),
        _RESULT,
    )
    result = _settled(_turn(resident, "status"))

    assert (result.status, result.final_output) == ("completed", "it is down")
    assert resident.session.retire_after_turn is False


@pytest.mark.parametrize(
    "records",
    [
        pytest.param([_INIT, *_api_failure()], id="before-its-echo"),
        pytest.param([_INIT, _read("status"), *_api_failure()], id="alone"),
        pytest.param(
            [_INIT, _say("the server exited"), _NOTIFIED, _INIT, _read("status"), *_api_failure()],
            id="after-a-notice-turn",
        ),
        pytest.param(
            [_INIT, *_api_failure(notified=True), _INIT, _read("status"), *_api_failure()],
            id="after-a-failed-notice-turn",
        ),
        pytest.param(
            [_INIT, _read("status"), *_api_failure(notified=True)], id="read-in-a-notice-turn"
        ),
        pytest.param(
            [
                _INIT,
                _read("status"),
                _running(("agent-1", "local_agent")),
                *_api_failure(),
                _finished("agent-1"),
                _running(),
                _INIT,
                _say("the agent is done"),
                _NOTIFIED,
            ],
            id="before-its-agent-ends",
        ),
        pytest.param(
            [
                _INIT,
                _read("status"),
                _running(("agent-1", "local_agent")),
                _say("asking an agent"),
                _RESULT,
                _finished("agent-1"),
                _running(),
                _INIT,
                *_api_failure(notified=True),
            ],
            id="answering-its-agent",
        ),
    ],
)
def test_an_api_failure_of_the_prompts_own_turn_fails_it(resident, records):
    """Wherever the failed result stands among the records of a turn that had the prompt."""
    resident.process.emit(*records)

    result = _settled(_turn(resident, "status"))

    assert (result.status, result.final_output) == ("failed", "")
    assert result.native_turn_settled is True


def test_a_notice_is_not_taken_for_an_owner_message_written_into_the_turn(resident):
    """An owner message counts as taken only when its own echo arrives."""
    process = resident.process
    turn = _turn(resident, "run the tests")
    events = turn.iter_events()
    next(events)  # turn started
    process.emit(_INIT, *_shell_backgrounded_by_its_timeout(), _call("toolu_poll", "sleep 5"))
    for _ in range(6):
        next(events)
    assert turn.inject("completed", message_id="apmsg_1") == InputOutcome(True)

    process.emit(_finished("bash-1"), _running(), _tool_result("toolu_poll", ""), _notice("bash-1"))
    taken = [next(events) for _ in range(4)]
    assert all(event.event_type != USER_MESSAGE_EVENT for event in taken)

    process.emit(_read("completed"), _say("noted; tests pass"), _RESULT)
    rest = list(events)
    assert [event.payload for event in rest if event.event_type == USER_MESSAGE_EVENT] == [
        {"text": "completed", "pending_message_id": "apmsg_1"}
    ]
    assert rest[-1].event_type == TURN_COMPLETED
    assert _settled(turn).final_output == "noted; tests pass"


def test_a_notice_read_in_one_turn_and_reported_in_the_next_is_not_owed_again(resident):
    """Read before its ``task_notification``, the read still counts a turn later."""
    process = resident.process
    process.emit(
        _INIT,
        *_shell_backgrounded_by_its_timeout(),
        _call("toolu_poll", "sleep 5"),
        _notice("bash-1"),
        _tool_result("toolu_poll", ""),
        _say("All 214 tests pass."),
        _RESULT,
    )
    assert _settled(_turn(resident, "run the tests")).final_output == "All 214 tests pass."

    turn = _turn(resident, "now lint it")
    process.emit(
        _INIT, _read("now lint it"), _finished("bash-1"), _running(), _say("lint is clean"), _RESULT
    )
    follow_up = _settled(turn)

    assert follow_up.status == "completed"
    assert follow_up.final_output == "lint is clean"


def test_a_subagents_read_does_not_answer_the_main_conversations_notice(resident):
    """A read echoed from a subagent's sidechain is not Claude reading the notice."""
    process = resident.process
    sidechain = {**_notice("bash-1"), "parent_tool_use_id": "toolu_agent"}
    process.emit(
        _INIT,
        _running(("bash-1", "local_bash")),
        _call("toolu_poll", "sleep 1"),
        _finished("bash-1"),
        _running(),
        sidechain,
        _tool_result("toolu_poll", ""),
        _say("still working"),
        _RESULT,
    )
    waiting = _Background(_turn(resident, "serve").wait)
    assert waiting.still_running(), "a subagent's read ended the main turn's wait"

    process.emit(_INIT, _notice("bash-1"), _say("the server exited"), _NOTIFIED)

    assert waiting.result().final_output == "still working\n\nthe server exited"


@pytest.mark.parametrize(
    ("record", "expected"),
    [
        (_notice("bash-1"), frozenset({"bash-1"})),
        (_notice("bash-1", origin=False), frozenset({"bash-1"})),
        # Text placed ahead of the tag does not hide it.
        (
            _read("<system-reminder>x</system-reminder>" + _notice("b-2")["message"]["content"]),
            {"b-2"},
        ),
        # Marked by Claude, in a shape naming no task: read, matched to none.
        ({**_read("a scheduled trigger fired"), "origin": {"kind": "task-notification"}}, set()),
        # Unmarked, a quoted notice naming no task of this session is the owner's.
        (_read("why did this fail? " + _notice("bash-9")["message"]["content"]), None),
    ],
)
def test_which_replayed_messages_are_task_notifications(record, expected):
    text = record["message"]["content"]
    text = text if isinstance(text, str) else text[0]["text"]

    assert notified_tasks(record, text, {"bash-1", "b-2"}) == expected


@pytest.mark.parametrize(
    "read_first", [False, True], ids=["notified-then-read", "read-then-notified"]
)
def test_a_notice_naming_no_task_still_lets_the_turn_end(resident, read_first):
    """Unable to match it, the driver still ends the turn rather than wait for ever."""
    finished = [_finished("bash-1"), _running()]
    notice = [
        {**_read("[a notification in a newer shape]"), "origin": {"kind": "task-notification"}}
    ]
    resident.process.emit(
        _INIT,
        *_shell_backgrounded_by_its_timeout(),
        _call("toolu_poll", "sleep 5"),
        *(notice if read_first else finished),
        _tool_result("toolu_poll", ""),
        *(finished if read_first else notice),
        _say("the tests passed"),
        _RESULT,
    )

    assert _settled(_turn(resident, "run the tests")).final_output == "the tests passed"


def _started_in_background(tool_use_id: str, task_id: str, command: str) -> list[dict[str, Any]]:
    """``Bash`` with ``run_in_background``, as the pinned 2.1.337 answers it."""
    output = f"/tmp/claude-11001/-workspace/s1/tasks/{task_id}.output"
    return [
        {
            "type": "assistant",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "id": tool_use_id,
                        "name": "Bash",
                        "input": {"command": command, "run_in_background": True},
                    }
                ]
            },
        },
        {
            **_tool_result(
                tool_use_id,
                f"Command running in background with ID: {task_id}. Output is being written "
                f"to: {output} You will be notified when it completes.",
            ),
            "tool_use_result": {
                "stdout": "",
                "stderr": "",
                "interrupted": False,
                "isImage": False,
                "noOutputExpected": False,
                "backgroundTaskId": task_id,
                "backgroundOutputPath": output,
            },
        },
    ]


def _task_ended(task_id: str, tool_use_id: str) -> dict[str, Any]:
    """The ``task_notification`` Claude Code writes as a background command ends."""
    return {
        **_finished(task_id),
        "tool_use_id": tool_use_id,
        "output_file": f"/tmp/claude-11001/-workspace/s1/tasks/{task_id}.output",
        "summary": f'Background command "{task_id}" completed (exit code 0)',
    }


def _ends(events) -> list[dict[str, Any]]:
    return [
        event.payload
        for event in events
        if event.event_type == "lifecycle" and event.payload.get("phase") == "background_task_ended"
    ]


def test_a_background_commands_end_is_stored_in_the_turn_that_reads_it(resident):
    """The one record that a background command ended, wherever Claude reports it."""
    process = resident.process
    process.emit(
        _INIT,
        _read("test it and start the loop"),
        *_started_in_background("toolu_tests", "bash-1", "npm test"),
        _running(("bash-1", "local_bash")),
        *_started_in_background("toolu_loop", "bash-2", "while true; do date; sleep 5; done"),
        _running(("bash-1", "local_bash"), ("bash-2", "local_bash")),
        _task_ended("bash-1", "toolu_tests"),
        _running(("bash-2", "local_bash")),
        _notice("bash-1"),
        _say("The tests pass; the loop is still running."),
        _RESULT,
    )
    first = _turn(resident, "test it and start the loop")
    events = _Background(lambda: list(first.iter_events())).result()

    assert _ends(events) == [
        {
            "phase": "background_task_ended",
            "task_id": "bash-1",
            "status": "completed",
            "tool_use_id": "toolu_tests",
        }
    ]
    assert _settled(first).final_output == "The tests pass; the loop is still running."

    # The loop ends as the prompt is sent, so Claude's own turn comes first.
    second = _turn(resident, "is it done?")
    process.emit(
        _running(),
        _task_ended("bash-2", "toolu_loop"),
        _INIT,
        _notice("bash-2"),
        _say("The loop ended."),
        _NOTIFIED,
        _read("is it done?"),
        _INIT,
        _say("Yes."),
        _RESULT,
    )
    events = _Background(lambda: list(second.iter_events())).result()

    assert [end["task_id"] for end in _ends(events)] == ["bash-2"]
    assert _settled(second).final_output == "The loop ended.\n\nYes."


class _ResidentSupervisor(SharedSupervisor):
    """The sandbox manager's supervisor, reduced to one member's resident session."""

    def __init__(self, session: ClaudeCodeLiveSession) -> None:
        super().__init__()
        self.threads.add("athr_1")
        self.session = session
        self.turn: HarnessTurn | None = None
        self.completed: list[HarnessTurn] = []
        self.aborted: list[HarnessTurn] = []

    def start_turn(self, _thread_id, _token, *, prompt, prompt_lead, model, reasoning_effort):
        live = self.session.start_turn(TurnInput(prompt, model, reasoning_effort, prompt_lead))
        self.turn = live
        return self.turn

    def complete_turn(self, _thread_id, _token, turn):
        self.completed.append(turn)
        return SharedTurnTelemetry(observation=GuestObservation.unavailable("not a Kata guest"))

    def abort_turn(self, _thread_id, _token, turn):
        self.aborted.append(turn)

    def interrupt(self, _thread_id, _token):
        assert self.turn is not None
        self.turn.interrupt()


def test_a_completed_resident_turn_finishes_the_platform_attempt(resident, monkeypatch):
    """From Claude's final result to the attempt's terminal ``succeeded``."""
    from starlette.testclient import TestClient

    process = resident.process
    process.emit(
        _INIT,
        _read("do it"),
        *_shell_backgrounded_by_its_timeout(),
        *_absorbed("bash-1", origin=True, read_first=False),
        _say("All 214 tests pass."),
        _RESULT,
    )
    owner = _ResidentSupervisor(resident.session)
    client = SandboxManagerClient("http://sandbox-manager", "sandbox-manager-secret")
    client._client.close()
    client._client = TestClient(
        manager_app(owner),
        base_url="http://sandbox-manager",
        headers={"X-Agent-Workspace-Token": "sandbox-manager-secret"},
    )
    relayed: list[tuple] = []

    def wire(control, supervisor, _finish):
        def relay(**kwargs):
            outcome = _REAL_STREAM_SHARED_TURN(**kwargs)
            relayed.append(outcome)
            return outcome

        monkeypatch.setattr(shared_live_attempt, "_stream_shared_agent_turn", relay)
        supervisor.start_shared_turn.side_effect = client.start_shared_turn
        supervisor.interrupt_shared.side_effect = client.interrupt_shared
        control.lease_lost = False

    exit_code, _control, supervisor, finish = _Background(
        lambda: _run_shared_boundary_case(monkeypatch, 0, None, "claude-code", configure=wire)
    ).result("the platform attempt did not finish")

    ((code, _tail, tool_errors, frame, reported),) = relayed
    assert (code, tool_errors, reported) == (0, [], None)
    assert frame["kind"] == "result"
    assert frame["status"] == "completed"
    assert frame["native_turn_settled"] is True
    assert owner.turn is not None
    assert owner.turn.wait().final_output == "All 214 tests pass."
    assert owner.completed == [owner.turn] and owner.aborted == []
    assert exit_code == 0
    assert len(settlements(supervisor)) == 1
    supervisor.abandon_shared.assert_not_called()
    supervisor.interrupt_shared.assert_not_called()
    finish.assert_called_once()
    assert finish.call_args.args[0] == "succeeded"
    assert resident.session.process_alive()
    assert _prompts(process) == ["do it"]
