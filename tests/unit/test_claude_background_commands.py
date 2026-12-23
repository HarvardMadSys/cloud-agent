"""What becomes of Claude's background commands when a turn ends, and until the next one."""

from __future__ import annotations

import json
import queue
import time
from typing import Any

import pytest
from tests.unit.test_claude_turn_settlement import (
    _INIT,
    _RESULT,
    _Background,
    _call,
    _ends,
    _read,
    _running,
    _say,
    _settled,
    _started_in_background,
    _task_ended,
    _tool_result,
    _turn,
    resident,  # noqa: F401  (a fixture)
)

from cloud_agent_host.drivers import CommandsLeft
from cloud_agent_host.runtimes.claude import session as claude_session

_WAIT_S = 10.0
_SHELL = "local_bash"
_CANCELLED = {"type": "result", "subtype": "error_during_execution", "is_error": True}
#: How a turn that Claude opened by itself ends once it is interrupted.
_OWN_TURN_STOPPED = (
    {"type": "control_response", "response": {"subtype": "success"}},
    {**_CANCELLED, "origin": {"kind": "task-notification"}},
)


def _requests(process, subtype: str) -> list[dict[str, Any]]:
    """The control requests of one kind that the CLI was sent."""
    sent = [json.loads(line) for line in process.sent]
    requests = [record["request"] for record in sent if record["type"] == "control_request"]
    return [request for request in requests if request["subtype"] == subtype]


def _stopped_tasks(process) -> list[str]:
    return [request["task_id"] for request in _requests(process, "stop_task")]


def _answers_stop_task(process, *still_running: str) -> None:
    """Answer ``stop_task`` as 2.1.337 does: the end, the new list, then the reply.

    Called before the first turn, which binds the process's input.
    """
    take = process.write_line

    def write_line(text: str) -> None:
        take(text)
        record = json.loads(text)
        request = record.get("request") or {}
        if request.get("subtype") != "stop_task":
            return
        process.emit(
            {**_task_ended(request["task_id"], "toolu"), "status": "stopped"},
            _running(*((task, _SHELL) for task in still_running)),
            {
                "type": "control_response",
                "response": {"subtype": "success", "request_id": record["request_id"]},
            },
        )

    process.write_line = write_line


def _leave_running(resident, *tasks: str) -> None:  # noqa: F811
    """Run one turn that starts ``tasks`` in the background and ends with them running."""
    resident.process.emit(
        _INIT,
        _read("serve"),
        *(
            record
            for task in tasks
            for record in _started_in_background(f"toolu_{task}", task, f"serve {task}")
        ),
        _running(*((task, _SHELL) for task in tasks)),
        _say("server up"),
        _RESULT,
    )
    turn = _turn(resident, "serve")
    assert _settled(turn).final_output == "server up"
    assert turn.commands_left() is CommandsLeft.ALL


def _monitor_started(task_id: str, *, by_a_subagent: bool = False) -> list[dict[str, Any]]:
    """A ``Monitor`` call as 2.1.337 records it: a subagent's result does not say what started."""
    text = f"Monitor started (task {task_id}, timeout 300000ms)."
    call = {"type": "tool_use", "id": "toolu_monitor", "name": "Monitor", "input": {}}
    task = {"task_id": task_id, "task_type": _SHELL, "tool_use_id": "toolu_monitor"}
    records = [
        {"type": "assistant", "message": {"content": [call]}},
        {"type": "system", "subtype": "task_started", **task},
        _tool_result("toolu_monitor", text),
    ]
    if by_a_subagent:
        for record in (records[0], records[2]):
            record["parent_tool_use_id"] = "toolu_agent"
    else:
        records[2]["tool_use_result"] = {"taskId": task_id, "timeoutMs": 300000}
    return records


def _until(met, what: str) -> None:
    deadline = time.monotonic() + _WAIT_S
    while not met():
        assert time.monotonic() < deadline, what
        time.sleep(0.005)


def test_a_turn_leaves_the_command_it_started_in_the_background(resident):  # noqa: F811
    _leave_running(resident, "bash-1")

    assert _stopped_tasks(resident.process) == []


def test_a_turn_without_a_background_command_leaves_nothing(resident):  # noqa: F811
    resident.process.emit(_INIT, _read("hi"), _say("hello"), _RESULT)
    turn = _turn(resident, "hi")

    assert _settled(turn).final_output == "hello"
    assert turn.commands_left() is CommandsLeft.NONE
    assert resident.session._idle_reader is None


def test_a_stopped_turn_ends_the_command_it_started_and_records_that(resident):  # noqa: F811
    """What an earlier turn left keeps running: Stop is for the run it stops."""
    process = resident.process
    _answers_stop_task(process, "bash-1")
    _leave_running(resident, "bash-1")

    turn = _turn(resident, "test it")
    process.emit(
        _INIT,
        _read("test it"),
        *_started_in_background("toolu_tests", "bash-2", "npm test"),
        _running(("bash-1", _SHELL), ("bash-2", _SHELL)),
    )
    turn.interrupt()
    process.emit(_CANCELLED)
    events = _Background(lambda: list(turn.iter_events())).result()

    assert turn.wait().status == "cancelled"
    assert _stopped_tasks(process) == ["bash-2"]
    assert [(end["task_id"], end["status"]) for end in _ends(events)] == [("bash-2", "stopped")]
    assert turn.commands_left() is CommandsLeft.EARLIER


def test_a_stop_that_arrives_after_the_result_leaves_no_command_of_the_turn(resident):  # noqa: F811
    """The run is recorded as stopped, so its commands end too, by the reaper."""
    resident.process.emit(
        _INIT,
        _read("serve"),
        *_started_in_background("toolu_serve", "bash-1", "serve"),
        _running(("bash-1", _SHELL)),
        _RESULT,
    )
    turn = _turn(resident, "serve")
    list(turn.raw_lines())

    turn.interrupt()

    assert turn.wait().status == "cancelled"
    assert turn.commands_left() is CommandsLeft.EARLIER


def test_a_monitor_ends_with_its_turn_and_a_command_does_not(resident):  # noqa: F811
    process = resident.process
    _answers_stop_task(process, "bash-1")
    process.emit(
        _INIT,
        _read("watch it"),
        *_started_in_background("toolu_serve", "bash-1", "serve"),
        *_monitor_started("bash-2"),
        _running(("bash-1", _SHELL), ("bash-2", _SHELL)),
        _say("watching"),
        _RESULT,
    )
    turn = _turn(resident, "watch it")
    events = _Background(lambda: list(turn.iter_events())).result()

    assert turn.wait().final_output == "watching"
    assert _stopped_tasks(process) == ["bash-2"]
    assert [end["task_id"] for end in _ends(events)] == ["bash-2"]
    assert turn.commands_left() is CommandsLeft.ALL


def test_a_subagents_monitor_ends_with_the_turn_too(resident):  # noqa: F811
    process = resident.process
    _answers_stop_task(process)
    process.emit(
        _INIT,
        _read("watch it"),
        _running(("bash-2", _SHELL)),
        *_monitor_started("bash-2", by_a_subagent=True),
        _RESULT,
    )
    turn = _turn(resident, "watch it")
    _Background(lambda: list(turn.iter_events())).result()

    assert _stopped_tasks(process) == ["bash-2"]
    assert turn.commands_left() is CommandsLeft.NONE


def _own_turn_beside_a_stop(process, *, before_the_reply: bool) -> None:
    """Have Claude open a turn of its own, for a Monitor's event, as it is asked to stop that.

    It ends the turn when it is interrupted, as 2.1.337 does. Called before the first turn, which
    binds the process's input.
    """
    take = process.write_line

    def write_line(text: str) -> None:
        take(text)
        record = json.loads(text)
        subtype = (record.get("request") or {}).get("subtype")
        if subtype == "stop_task":
            reply = [
                {**_task_ended("monitor-1", "toolu"), "status": "stopped"},
                _running(("bash-1", _SHELL)),
                {
                    "type": "control_response",
                    "response": {"subtype": "success", "request_id": record["request_id"]},
                },
            ]
            own = [_INIT, _say("The log says it is ready.")]
            process.emit(*([*own, *reply] if before_the_reply else [*reply[:1], *own, *reply[1:]]))
        elif subtype == "interrupt":
            process.emit(
                {
                    "type": "control_response",
                    "response": {"subtype": "success", "request_id": record["request_id"]},
                },
                {**_CANCELLED, "origin": {"kind": "task-notification"}},
            )

    process.write_line = write_line


@pytest.mark.parametrize("before_the_reply", [True, False])
def test_a_turn_claude_opens_as_a_monitor_is_stopped_is_not_the_finished_turns(
    resident,  # noqa: F811
    before_the_reply,
):
    """A Monitor's event can open a turn just as its own turn has ended."""
    process = resident.process
    _own_turn_beside_a_stop(process, before_the_reply=before_the_reply)
    process.emit(
        _INIT,
        _read("watch it"),
        *_started_in_background("toolu_serve", "bash-1", "serve"),
        *_monitor_started("monitor-1"),
        _running(("bash-1", _SHELL), ("monitor-1", _SHELL)),
        _say("watching"),
        _RESULT,
    )
    turn = _turn(resident, "watch it")
    events = _Background(lambda: list(turn.iter_events())).result()

    assert len(_requests(process, "interrupt")) == 1
    assert turn.wait().status == "completed"
    assert turn.wait().final_output == "watching"
    assert not [event for event in events if "ready" in json.dumps(event.payload)]
    assert [(end["task_id"], end["status"]) for end in _ends(events)] == [("monitor-1", "stopped")]
    assert turn.commands_left() is CommandsLeft.ALL
    assert resident.session.retire_after_turn is False

    turn = _turn(resident, "is it up?")
    process.emit(_INIT, _read("is it up?"), _say("Yes."), _RESULT)
    assert _settled(turn).final_output == "Yes."


def test_a_turn_claude_opens_after_the_last_monitor_was_stopped_is_stopped_too(resident):  # noqa: F811
    """No command is left, but an event from before the stop can still open one."""
    process = resident.process
    _answers_stop_task(process)
    process.emit(
        _INIT,
        _read("watch it"),
        *_monitor_started("bash-2"),
        _running(("bash-2", _SHELL)),
        _RESULT,
    )
    turn = _turn(resident, "watch it")
    _Background(lambda: list(turn.iter_events())).result()
    assert turn.wait().status == "completed"

    process.emit(_INIT, _say("The log says it is ready."))
    _until(lambda: _requests(process, "interrupt"), "Claude's own turn was not stopped")


def test_a_turn_of_claudes_own_that_a_stop_meets_and_that_does_not_end_costs_the_process(
    resident,  # noqa: F811
    monkeypatch,
):
    """Its late end must not settle the next turn, so the process closes with this one."""
    monkeypatch.setattr(claude_session, "CLAUDE_UNANSWERED_END_S", 0.05)
    process = resident.process
    process.emit(
        _INIT,
        _read("watch it"),
        *_monitor_started("bash-2"),
        _running(("bash-2", _SHELL)),
        _say("watching"),
        _RESULT,
        _INIT,
    )
    turn = _turn(resident, "watch it")
    _Background(lambda: list(turn.iter_events())).result()

    assert turn.wait().final_output == "watching"
    assert resident.session.retire_after_turn is True


def test_a_turn_ends_although_claude_does_not_answer_a_stop(resident, monkeypatch):  # noqa: F811
    monkeypatch.setattr(claude_session, "CLAUDE_STOP_TASKS_S", 0.05)
    process = resident.process
    turn = _turn(resident, "test it")
    process.emit(_INIT, _read("test it"), _running(("bash-1", _SHELL)))
    turn.interrupt()
    process.emit(_CANCELLED)
    _Background(lambda: list(turn.iter_events())).result()

    assert turn.wait().status == "cancelled"
    assert _stopped_tasks(process) == ["bash-1"]


def test_a_turn_claude_opens_between_turns_is_stopped_and_not_shown(resident):  # noqa: F811
    """Claude answers a command that ended with a turn that nobody asked for."""
    process = resident.process
    _leave_running(resident, "bash-1")

    process.emit(_task_ended("bash-1", "toolu_bash-1"), _running(), _INIT)
    _until(lambda: _requests(process, "interrupt"), "Claude's own turn was not stopped")
    process.emit(*_OWN_TURN_STOPPED)

    turn = _turn(resident, "is it up?")
    process.emit(_INIT, _read("is it up?"), _say("No, it exited."), _RESULT)
    events = _Background(lambda: list(turn.iter_events())).result()

    assert turn.wait().status == "completed"
    assert turn.wait().final_output == "No, it exited."
    assert [end["task_id"] for end in _ends(events)] == ["bash-1"]
    assert len(_requests(process, "interrupt")) == 1


def test_a_turn_claude_opens_between_turns_leaves_the_other_commands_running(resident, monkeypatch):  # noqa: F811
    """The process that runs them stays, and takes the next prompt."""
    process = resident.process
    abandoned: list[bool] = []
    monkeypatch.setattr(process, "abandon", lambda: abandoned.append(True), raising=False)
    _leave_running(resident, "bash-1", "bash-2")

    process.emit(
        _task_ended("bash-1", "toolu_bash-1"),
        _running(("bash-2", _SHELL)),
        _INIT,
        *_OWN_TURN_STOPPED,
    )
    _until(lambda: _requests(process, "interrupt"), "Claude's own turn was not stopped")
    turn = _turn(resident, "is it up?")
    process.emit(_INIT, _read("is it up?"), _say("Yes."), _RESULT)

    assert _settled(turn).final_output == "Yes."
    assert turn.commands_left() is CommandsLeft.ALL
    assert resident.session.process_alive()
    assert resident.session.retire_after_turn is False
    assert abandoned == []
    assert _stopped_tasks(process) == []


def test_a_command_that_ends_while_claudes_own_turn_is_stopped_is_recorded(resident):  # noqa: F811
    """Two commands often end together, and the second's end arrives in the turn for the first."""
    process = resident.process
    _leave_running(resident, "bash-1", "bash-2")

    process.emit(
        _task_ended("bash-1", "toolu_bash-1"),
        _running(("bash-2", _SHELL)),
        _INIT,
        _task_ended("bash-2", "toolu_bash-2"),
        _running(),
        *_OWN_TURN_STOPPED,
    )
    _until(lambda: _requests(process, "interrupt"), "Claude's own turn was not stopped")
    turn = _turn(resident, "are they up?")
    process.emit(_INIT, _read("are they up?"), _say("No."), _RESULT)
    events = _Background(lambda: list(turn.iter_events())).result()

    assert turn.wait().final_output == "No."
    assert [end["task_id"] for end in _ends(events)] == ["bash-1", "bash-2"]


def test_a_turn_of_claudes_own_that_does_not_end_costs_the_process(resident, monkeypatch):  # noqa: F811
    """The supervisor reuses any live process, and a turn it cannot start loses the chat.

    So a process that is stuck has to be gone before the next turn looks for one.
    """
    monkeypatch.setattr(claude_session, "CLAUDE_UNANSWERED_END_S", 0.05)
    process = resident.process
    monkeypatch.setattr(process, "abandon", process.kill, raising=False)
    _leave_running(resident, "bash-1")

    process.emit(_task_ended("bash-1", "toolu_bash-1"), _running(), _INIT)

    _until(lambda: not resident.session.process_alive(), "a stuck process was kept")


def test_a_prompt_that_waits_for_claudes_own_turn_is_sent_when_that_does_not_end(
    resident,  # noqa: F811
    monkeypatch,
):
    """The owner waits a moment, not the whole time a turn may take to end.

    The process was chosen for this turn by then: the late end is told apart in its stream.
    """
    monkeypatch.setattr(claude_session, "CLAUDE_HANDOVER_S", 0.05)
    process = resident.process
    monkeypatch.setattr(process, "abandon", process.kill, raising=False)
    _leave_running(resident, "bash-1")
    process.emit(_task_ended("bash-1", "toolu_bash-1"), _running(), _INIT)
    _until(lambda: _requests(process, "interrupt"), "Claude's own turn was not stopped")

    turn = _turn(resident, "is it up?")
    process.emit(*_OWN_TURN_STOPPED, _INIT, _read("is it up?"), _say("No, it exited."), _RESULT)
    events = _Background(lambda: list(turn.iter_events())).result()

    assert turn.wait().status == "completed"
    assert turn.wait().final_output == "No, it exited."
    assert [end["task_id"] for end in _ends(events)] == ["bash-1"]


def test_a_process_reserved_for_a_turn_is_not_given_up(resident, monkeypatch):  # noqa: F811
    """The supervisor picks the process before it sends the prompt, and that takes a while."""
    monkeypatch.setattr(claude_session, "CLAUDE_UNANSWERED_END_S", 0.05)
    process = resident.process
    monkeypatch.setattr(process, "abandon", process.kill, raising=False)
    _leave_running(resident, "bash-1")
    assert resident.session.reserve() is True

    process.emit(_task_ended("bash-1", "toolu_bash-1"), _running(), _INIT)
    _until(lambda: _requests(process, "interrupt"), "Claude's own turn was not stopped")
    time.sleep(0.3)  # Well past the time that turn is given.
    assert resident.session.process_alive()

    turn = _turn(resident, "is it up?")
    process.emit(*_OWN_TURN_STOPPED, _INIT, _read("is it up?"), _say("No, it exited."), _RESULT)
    events = _Background(lambda: list(turn.iter_events())).result()

    assert turn.wait().status == "completed"
    assert turn.wait().final_output == "No, it exited."
    assert [end["task_id"] for end in _ends(events)] == ["bash-1"]


def test_a_process_that_was_given_up_is_not_promised_to_a_turn(resident, monkeypatch):  # noqa: F811
    """It is still running when it is given up, and the kill takes a while."""
    monkeypatch.setattr(claude_session, "CLAUDE_UNANSWERED_END_S", 0.05)
    process = resident.process
    abandoned: list[bool] = []
    monkeypatch.setattr(process, "abandon", lambda: abandoned.append(True), raising=False)
    _leave_running(resident, "bash-1")

    process.emit(_task_ended("bash-1", "toolu_bash-1"), _running(), _INIT)
    _until(lambda: abandoned, "a stuck process was kept")

    assert process.poll() is None
    assert resident.session.reserve() is False
    assert resident.session.process_alive() is False


def test_the_next_prompt_is_never_interrupted_in_place_of_claudes_own_turn(resident):  # noqa: F811
    """Once the next turn has started, a turn that opens is that turn's."""
    process = resident.process
    _leave_running(resident, "bash-1")

    turn = _turn(resident, "is it up?")
    process.emit(_INIT, _read("is it up?"), _say("Yes."), _RESULT)

    assert _settled(turn).final_output == "Yes."
    assert _requests(process, "interrupt") == []


def test_a_process_that_exits_between_turns_ends_the_next_turn(resident):  # noqa: F811
    process = resident.process
    _leave_running(resident, "bash-1")
    process.kill()
    reader = resident.session._idle_reader
    assert reader is not None
    reader.join(_WAIT_S)

    assert not reader.is_alive()
    assert resident.session.process_alive() is False


def test_output_that_cannot_be_read_between_turns_ends_the_process(resident, monkeypatch):  # noqa: F811
    """The next turn then gets a new process, not half of this one's output."""
    abandoned: list[bool] = []
    monkeypatch.setattr(resident.process, "abandon", lambda: abandoned.append(True), raising=False)

    def unreadable(_timeout):
        if abandoned:
            raise queue.Empty
        raise RuntimeError("sandbox output record exceeds the byte limit")

    resident.process.emit(_INIT, _running(("bash-1", _SHELL)), _say("up"), _RESULT)
    turn = _turn(resident, "serve")
    list(turn.raw_lines())
    monkeypatch.setattr(resident.session, "next_line", unreadable)
    turn.wait()

    _until(lambda: abandoned, "the process was kept")


def test_a_process_a_late_message_retires_is_not_minded_between_turns(resident, monkeypatch):  # noqa: F811
    """It closes with this turn too, when the turn Claude owes a late message never came."""
    monkeypatch.setattr(claude_session, "CLAUDE_UNANSWERED_START_S", 0.05)
    process = resident.process
    turn = _turn(resident, "serve")
    process.emit(
        _INIT, _read("serve"), _running(("bash-1", _SHELL)), _call("toolu_build", "npm run build")
    )
    events = _Background(lambda: list(turn.iter_events()))
    _until(lambda: turn._open_tool_uses, "the call was not seen")
    assert turn.inject("and test it", message_id="late").accepted
    process.emit(_tool_result("toolu_build", "built"), _RESULT)
    events.result()

    assert resident.session.retire_after_turn is True
    assert _stopped_tasks(process) == []
    assert resident.session._idle_reader is None


@pytest.mark.parametrize("stopped", [False, True])
def test_a_process_about_to_close_is_not_asked_to_stop_its_tasks(resident, stopped):  # noqa: F811
    """After a retried request the CLI closes with the turn, and ends its commands itself."""
    process = resident.process
    turn = _turn(resident, "serve")
    process.emit(
        _INIT,
        _read("serve"),
        {"type": "system", "subtype": "api_retry", "attempt": 1, "max_retries": 15},
        _running(("bash-1", _SHELL)),
    )
    if stopped:
        turn.interrupt()
    process.emit(_RESULT)
    _Background(lambda: list(turn.iter_events())).result()

    assert resident.session.retire_after_turn is True
    assert _stopped_tasks(process) == []
    assert resident.session._idle_reader is None
