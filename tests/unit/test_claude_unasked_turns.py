"""A resident Claude turn never takes the answer to a prompt that is not the owner's.

Claude Code can run a prompt of its own between two turns. The records are cut down from what
2.1.337 wrote against a local fake model.
"""

from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.model_urls import connection_url
from tests.unit.test_claude_turn_settlement import (
    _INIT,
    _INTERRUPTED,
    _NOTIFIED,
    _RESULT,
    _Background,
    _call,
    _notice,
    _read,
    _running,
    _say,
    _settled,
    _task_ended,
    _tool_result,
    _turn,
    resident,  # noqa: F401  (a fixture)
)

from cloud_agent_host.runtimes import ClaudeCodeRuntime
from cloud_agent_host.runtimes.claude.session import CLAUDE_AGENT_CALLS_S

if TYPE_CHECKING:
    from cloud_agent_host.runtimes.claude.session import ClaudeCodeLiveTurn


def _said(prompt_id: str, state: str, **fields: Any) -> dict[str, Any]:
    """What the CLI writes of a prompt that came with an id."""
    return {"type": "command_lifecycle", "command_uuid": prompt_id, "state": state, **fields}


#: A prompt that fired between two turns, with its answer.
_FIRED = (
    _said("fire-1", "started", wakeup_source="schedule_wakeup"),
    _INIT,
    _say("The build is green."),
    _RESULT,
    _said("fire-1", "completed"),
)


def _first_turn(resident) -> None:  # noqa: F811
    turn = _turn(resident, "hello")
    resident.process.emit(_INIT, _read("hello"), _say("Hello."), _RESULT)
    assert _settled(turn).final_output == "Hello."


def _interrupts(process) -> int:
    records = [json.loads(line) for line in process.sent]
    return sum(record.get("request", {}).get("subtype") == "interrupt" for record in records)


def test_a_prompt_that_fired_between_turns_does_not_answer_the_next_message(resident):  # noqa: F811
    _first_turn(resident)
    resident.process.emit(*_FIRED)

    for prompt, answer in (("first?", "One."), ("second?", "Two.")):
        turn = _turn(resident, prompt)
        resident.process.emit(
            _said(turn.prompt_id, "queued"),
            _said(turn.prompt_id, "started"),
            _INIT,
            _read(prompt),
            _say(answer),
            _RESULT,
        )
        assert _settled(turn).final_output.endswith(answer)


def test_a_prompt_queued_behind_another_waits_for_its_own_result(resident):  # noqa: F811
    turn = _turn(resident, "first?")
    resident.process.emit(
        _said("fire-1", "started"), _said(turn.prompt_id, "queued"), _INIT, _say("Green."), _RESULT
    )
    reading = _Background(turn.wait)
    assert reading.still_running()

    resident.process.emit(_said(turn.prompt_id, "started"), _INIT, _say("One."), _RESULT)
    assert reading.result().final_output.endswith("One.")


def test_a_prompt_taken_into_a_running_turn_is_answered_by_its_result(resident):  # noqa: F811
    """Claude takes a queued prompt in between two steps of the turn it runs."""
    turn = _turn(resident, "first?")
    resident.process.emit(
        _said("fire-1", "started"),
        _said(turn.prompt_id, "queued"),
        _INIT,
        _read("first?"),
        _said(turn.prompt_id, "started"),
        _say("Green, and one."),
        _said(turn.prompt_id, "completed"),
        _RESULT,
    )
    assert _settled(turn).final_output == "Green, and one."


@pytest.mark.parametrize("stopped", [False, True], ids=["answered", "stopped"])
def test_a_prompt_taken_into_a_notice_turn_is_known_by_its_id(resident, stopped):  # noqa: F811
    """The CLI trims a prompt it takes in, and the result is that of the turn about the task."""
    turn = _turn(resident, "  first? \n")
    reading = _Background(turn.wait)
    resident.process.emit(
        _INIT,
        _notice("bash-1"),
        # Another prompt's replay that holds the same words.
        {**_read("  first? \n"), "uuid": "prompt-of-another"},
        _said(turn.prompt_id, "queued"),
        _NOTIFIED,
    )
    assert reading.still_running()

    resident.process.emit(
        _INIT, _notice("bash-2"), {**_read("first?"), "uuid": turn.prompt_id}, _say("One.")
    )
    if stopped:
        turn.interrupt()
        resident.process.emit(_INTERRUPTED)
    resident.process.emit(_NOTIFIED)
    assert reading.result().status == ("cancelled" if stopped else "completed")


@pytest.mark.parametrize("reports", [True, False], ids=["reports", "never-reports"])
def test_a_prompt_that_is_never_replayed_still_settles(resident, reports):  # noqa: F811
    """A slash command need not be echoed, and a CLI need not report on prompts at all."""
    for command in ("/usage", "/context"):
        turn = _turn(resident, command)
        told = [_said(turn.prompt_id, state) for state in ("queued", "started")] if reports else []
        resident.process.emit(*told, _INIT, _say(f"{command} ran."), _RESULT)
        assert _settled(turn).final_output == f"{command} ran."


@pytest.mark.parametrize("state", ["cancelled", "discarded", "refused"])
def test_a_prompt_the_cli_gave_up_does_not_wait_for_ever(resident, state):  # noqa: F811
    turn = _turn(resident, "first?")
    resident.process.emit(
        _said(turn.prompt_id, "queued"), _said(turn.prompt_id, state), _INIT, _RESULT
    )
    assert _settled(turn).status == "completed"


def test_a_stop_reaches_a_prompt_that_waits_behind_another_turn(resident):  # noqa: F811
    """The interrupt ends the turn that runs, after which the CLI starts on the prompt."""
    process = resident.process
    turn = _turn(resident, "first?")
    process.emit(_said("fire-1", "started"), _said(turn.prompt_id, "queued"), _INIT)
    reading = _Background(turn.wait)
    assert reading.still_running()

    turn.interrupt()
    receipt = {"subtype": "success", "response": {"still_queued": [turn.prompt_id]}}
    process.emit(
        {"type": "control_response", "response": receipt},
        {**_RESULT, "subtype": "error_during_execution", "is_error": True},
    )
    assert reading.still_running()
    assert _interrupts(process) == 1

    process.emit(
        _said(turn.prompt_id, "started"),
        {"type": "control_response", "response": {"subtype": "success", "response": {}}},
        {**_RESULT, "subtype": "error_during_execution", "is_error": True},
    )
    assert reading.result().status == "cancelled"
    assert _interrupts(process) == 2


def test_a_stop_of_a_running_prompt_interrupts_once(resident):  # noqa: F811
    process = resident.process
    turn = _turn(resident, "first?")
    process.emit(_said(turn.prompt_id, "queued"), _said(turn.prompt_id, "started"), _INIT)
    reading = _Background(turn.wait)
    assert reading.still_running()

    turn.interrupt()
    receipt = {"subtype": "success", "response": {"still_queued": []}}
    process.emit(
        {"type": "control_response", "response": receipt},
        {**_RESULT, "subtype": "error_during_execution", "is_error": True},
    )
    assert reading.result().status == "cancelled"
    assert _interrupts(process) == 1


def test_what_the_cli_says_of_a_prompt_is_not_recorded(resident):  # noqa: F811
    runtime = ClaudeCodeRuntime()
    for state in ("queued", "started", "completed"):
        assert runtime.parse_event(json.dumps(_said("prompt-1", state))) is None


def _start_workflow(resident) -> tuple[ClaudeCodeLiveTurn, _Background]:  # noqa: F811
    turn = _turn(resident, "review it")
    resident.process.emit(
        _INIT,
        _read("review it"),
        _running(("wf-1", "local_workflow")),
        _say("The workflow runs."),
        _RESULT,
    )
    return turn, _Background(turn.wait)


def test_a_turn_waits_for_the_workflow_it_started(resident):  # noqa: F811
    _, reading = _start_workflow(resident)
    assert reading.still_running()
    resident.process.emit(
        _running(),
        _task_ended("wf-1", "toolu_wf"),
        _INIT,
        _notice("wf-1"),
        _say("Three findings."),
        _NOTIFIED,
    )
    assert reading.result().final_output == "The workflow runs.\n\nThree findings."


def test_a_stop_ends_a_waiting_workflow(resident):  # noqa: F811
    turn, reading = _start_workflow(resident)
    assert reading.still_running()
    turn.interrupt()
    resident.process.emit(
        {**_task_ended("wf-1", "toolu_wf"), "status": "stopped"}, _running(), _INTERRUPTED
    )
    assert reading.result().status == "cancelled"
    assert not resident.session.retire_after_turn


def _agent_says(block: dict[str, Any]) -> dict[str, Any]:
    """A record of a background agent's own conversation."""
    kind = "user" if block["type"] == "tool_result" else "assistant"
    return {"type": kind, "parent_tool_use_id": "toolu_agent", "message": {"content": [block]}}


def _agent_call(tool_use_id: str) -> dict[str, Any]:
    return _agent_says(
        {"type": "tool_use", "id": tool_use_id, "name": "Bash", "input": {"command": "make"}}
    )


def _agent_result(tool_use_id: str) -> dict[str, Any]:
    refused = "The user doesn't want to proceed with this tool use."
    return _agent_says(
        {"type": "tool_result", "tool_use_id": tool_use_id, "is_error": True, "content": refused}
    )


def _stopped_beside_agents(resident, *after: dict[str, Any]) -> tuple[list[Any], float]:  # noqa: F811
    """The events of a turn stopped while its agents work, and how long the Stop took."""
    turn = _turn(resident, "check it")
    resident.process.emit(
        _INIT,
        _read("check it"),
        _running(("agent-1", "local_agent")),
        _agent_call("toolu_early"),
        _say("An agent checks it."),
        _RESULT,
        _agent_call("toolu_late"),
    )
    seen: list[Any] = []
    reading = _Background(lambda: seen.extend(turn.iter_events()))
    assert reading.still_running()
    stopped = time.monotonic()
    turn.interrupt()
    ended = {**_task_ended("agent-1", "toolu_agent"), "status": "stopped"}
    resident.process.emit(ended, _running(), _INTERRUPTED, *after)
    reading.result()
    return seen, time.monotonic() - stopped


def test_a_stopped_agents_calls_end_in_the_stopped_turn(resident):  # noqa: F811
    """Claude answers the Stop first, then writes how the agents' calls ended."""
    seen, _took = _stopped_beside_agents(
        resident, _agent_result("toolu_early"), _agent_result("toolu_late")
    )

    ended = [event.payload["tool_use_id"] for event in seen if event.event_type == "tool_result"]
    assert ended == ["toolu_early", "toolu_late"]
    assert seen[-1].payload["status"] == "cancelled"


def test_a_stop_waits_no_longer_than_a_second_for_an_agents_call(resident):  # noqa: F811
    seen, took = _stopped_beside_agents(resident, _agent_result("toolu_early"))

    assert seen[-1].payload["status"] == "cancelled"
    assert CLAUDE_AGENT_CALLS_S == 1.0
    assert took < CLAUDE_AGENT_CALLS_S + 0.5


def test_a_stop_does_not_wait_for_the_calls_of_an_agent_that_has_its_result(resident):  # noqa: F811
    """Claude writes no result for the call that a foreground agent had open."""
    turn = _turn(resident, "check it")
    resident.process.emit(
        _INIT, _read("check it"), _call("toolu_agent", "check"), _agent_call("toolu_inner")
    )
    reading = _Background(turn.wait)
    assert reading.still_running()
    stopped = time.monotonic()
    turn.interrupt()
    refused = _tool_result("toolu_agent", "rejected")
    resident.process.emit(_INTERRUPTED, refused, {**_RESULT, "is_error": True})

    assert reading.result().status == "cancelled"
    assert time.monotonic() - stopped < CLAUDE_AGENT_CALLS_S / 2


def test_an_agents_late_launch_result_does_not_end_its_calls(resident):  # noqa: F811
    """A slow hook of the member's holds the launch result back until the agent has called."""
    turn = _turn(resident, "check it")
    resident.process.emit(
        _INIT,
        _read("check it"),
        _call("toolu_agent", "check"),
        _running(("agent-1", "local_agent")),
        _agent_call("toolu_inner"),
        _tool_result("toolu_agent", "Async agent launched successfully."),
    )
    seen: list[Any] = []
    reading = _Background(lambda: seen.extend(turn.iter_events()))
    assert reading.still_running()
    turn.interrupt()
    ended = {**_task_ended("agent-1", "toolu_agent"), "status": "stopped"}
    stopped = {**_RESULT, "is_error": True}
    resident.process.emit(ended, _running(), _INTERRUPTED, stopped, _agent_result("toolu_inner"))
    reading.result()

    results = [event.payload["tool_use_id"] for event in seen if event.event_type == "tool_result"]
    assert results == ["toolu_agent", "toolu_inner"]


def test_a_turn_of_claudes_own_is_not_read_into_the_stopped_one(resident):  # noqa: F811
    """It would add its answer to the stopped turn; the next turn stops it instead."""
    seen, took = _stopped_beside_agents(resident, _INIT, _say("Nobody asked."))

    assert not any("Nobody asked." in str(event.payload) for event in seen)
    assert json.loads(resident.session.next_line(1)) == _INIT
    assert took < CLAUDE_AGENT_CALLS_S


def test_the_cli_is_launched_without_a_scheduler():
    """Its tools are refused, and it reads no schedule that the repository brings."""
    argv, env = ClaudeCodeRuntime().prepare_live(
        workdir="/w", model="m", model_base_url=connection_url("claude-code"), credential="k"
    )
    refused = argv[argv.index("--disallowedTools") + 1].split(",")
    assert set(refused) == {"CronCreate", "CronDelete", "CronList", "ScheduleWakeup"}
    assert env["CLAUDE_CODE_DISABLE_CRON"] == "1"
