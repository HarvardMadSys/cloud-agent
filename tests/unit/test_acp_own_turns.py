"""Turns an agent over ACP starts by itself, and the owner's turns around them.

The lines are those of the pinned binaries: Grok Build 1.0.92 names the prompt each update belongs
to, and Muse Code and Antigravity do not.
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any

import pytest
from tests.unit.test_acp_session import (
    _MODEL,
    _AcpProcess,
    _answer,
    _opened,
    _session,
    _shown,
    _text,
    _unasked,
    _update,
)

from cloud_agent_host import bounded_output
from cloud_agent_host.cli_events.normalized_event import (
    ERROR,
    MESSAGE,
    TOOL_RESULT,
    TOOL_USE,
    cut_once_masked,
)
from cloud_agent_host.driver_errors import DriverError
from cloud_agent_host.drivers import TurnInput
from cloud_agent_host.runtimes.acp import own_turns, session as acp
from cloud_agent_shared.secret_redaction import SecretRedactor

_NAMED_BY = {MESSAGE: "text", ERROR: "text", TOOL_USE: "id", TOOL_RESULT: "tool_use_id"}
_OWN = "task-completed-t1"
_WAKE = "subagent-completed-a1"


@pytest.fixture(autouse=True)
def _short_waits(monkeypatch) -> None:
    monkeypatch.setattr(acp, "OWN_TURN_QUIET_S", 0.05)
    monkeypatch.setattr(acp, "LEFT_CALLS_END_S", 0.05)
    monkeypatch.setattr(acp, "CANCEL_TAKES_S", 0.05)
    monkeypatch.setattr(acp, "TAKES_RESULT_S", 0.05)


def _of(prompt: str, line: dict) -> dict:
    line["params"]["_meta"] = {"promptId": prompt}
    return line


def _says(text: str, prompt: str | None = None) -> dict:
    line = _update("agent_message_chunk", content=_text(text))
    return _of(prompt, line) if prompt else line


def _call(call_id: str, **fields: Any) -> dict:
    return _update("tool_call", toolCallId=call_id, title="ls", kind="execute", **fields)


def _call_ends(call_id: str) -> dict:
    return _update("tool_call_update", toolCallId=call_id, status="completed")


def _runs(prompt: str | None) -> dict:
    params: dict[str, Any] = {"sessionId": "sess-1", "entries": []}
    if prompt is not None:
        params["runningPromptId"] = prompt
    return {"jsonrpc": "2.0", "method": "_x.ai/queue/changed", "params": params}


def _notifies(update: str, **fields: Any) -> dict:
    return {
        "jsonrpc": "2.0",
        "method": "_x.ai/session_notification",
        "params": {"sessionId": "sess-1", "update": {"sessionUpdate": update, **fields}},
    }


def _spawned(agent: str) -> dict:
    return _notifies("subagent_spawned", subagent_id=agent)


def _finished(agent: str, *, wakes: bool) -> dict:
    return _notifies("subagent_finished", subagent_id=agent, will_wake=wakes)


def _done(request_id: str) -> dict:
    return _answer(request_id, {"stopReason": "end_turn"})


def _turn(session, prompt: str = "go") -> tuple[Any, list[tuple[str, str]]]:
    turn = session.start_turn(TurnInput(prompt=prompt, model=_MODEL))
    shown = [
        (event.event_type, event.payload.get(_NAMED_BY[event.event_type]))
        for event in _shown(list(turn.iter_events()))
        if event.event_type in _NAMED_BY
    ]
    return turn.wait(), shown


@pytest.mark.parametrize(
    ("work", "rows"),
    [
        ([_says("The server stopped.")], []),
        ([_call("own"), _call_ends("own")], [(TOOL_USE, "own"), (TOOL_RESULT, "own")]),
        (
            [
                _runs(_OWN),
                _of(_OWN, _call("own")),
                _notifies("turn_completed", prompt_id=_OWN, stop_reason="cancelled"),
            ],
            [(TOOL_USE, "own")],
        ),
        # A schedule of Grok's fires in a subagent.
        ([_spawned("a1"), _finished("a1", wakes=False)], []),
    ],
    ids=["an answer", "a tool call", "a prompt grok names", "a subagent"],
)
def test_a_turn_the_agent_starts_between_turns_is_stopped(tmp_path, work, rows) -> None:
    """The next turn shows the calls it made: they may have changed the workspace."""
    asks = {
        "jsonrpc": "2.0",
        "id": 7,
        "method": "session/request_permission",
        "params": {"options": [{"kind": "allow_once", "optionId": "yes"}]},
    }
    process = _AcpProcess(
        *_opened(),
        _says("Started."),
        _done("prompt-3"),
        *map(_unasked, work),
        _unasked(asks),
        _says("Second answer."),
        _done("prompt-4"),
    )
    session, _ = _session(process, tmp_path)
    _turn(session)
    process.wait_until(lambda: 7 in process.answers())

    result, shown = _turn(session)

    # The second comes with the message, for a turn that has printed nothing yet.
    cancels = ["session/cancel", "session/cancel"]
    assert process.methods()[2:] == ["session/prompt", *cancels, "session/prompt"]
    # Nobody could see what it asks for, so it is not allowed.
    assert process.answers()[7]["result"] == {"outcome": {"outcome": "cancelled"}}
    assert (result.status, shown) == ("completed", [*rows, (MESSAGE, "Second answer.")])


def _between(tmp_path, *lines: dict) -> list[dict[str, Any]]:
    """The rows a turn shows of the calls that the agent made before it."""
    process = _AcpProcess(*_opened(), _done("prompt-3"), *map(_unasked, lines), _done("prompt-4"))
    session, _ = _session(process, tmp_path)
    _turn(session)
    process.wait_until(lambda: len(process.feed) == 1)
    turn = session.start_turn(TurnInput(prompt="go on", model=_MODEL))
    events = [cut_once_masked(e.payload, SecretRedactor({})) for e in turn.iter_events()]
    return [row for row in events if "name" in row]


def _printed(call_id: str, chars: int) -> dict:
    content = [{"type": "content", "content": _text("x" * chars)}]
    return _update("tool_call_update", toolCallId=call_id, status="failed", content=content)


def test_a_long_output_between_turns_is_cut_and_the_next_call_shown(tmp_path) -> None:
    file = [{"path": "/workspace/a.txt"}]
    long, end, second, second_end = _between(
        tmp_path,
        _call("c1", locations=file),
        _printed("c1", 1_100_000),
        _call("c2", rawInput={"content": "y" * 100_000}, locations=file),
        _call_ends("c2"),
    )

    assert (long["id"], end["tool_use_id"], end["is_error"]) == ("c1", "c1", True)
    assert len(end["content"]) < 5000
    assert (second["id"], second["path"]) == ("c2", "/workspace/a.txt")
    assert second_end["tool_use_id"] == "c2"


def test_an_output_between_turns_counts_as_the_text_that_is_shown(tmp_path, monkeypatch) -> None:
    """Grok repeats a command's output as a list of bytes."""
    monkeypatch.setattr(own_turns, "OWN_CALLS_CHARS", 3_000)
    raw = {"type": "Bash", "output": [120] * 2_000, "output_for_prompt": "exit: 3\nx"}
    end = _update(
        "tool_call_update",
        toolCallId="c1",
        status="completed",
        rawOutput={**raw, "exit_code": 3},
    )

    rows = _between(tmp_path, _call("c1"), end, _call("c2"), _call_ends("c2"))

    assert [row.get("id") or row["tool_use_id"] for row in rows] == ["c1", "c1", "c2", "c2"]
    assert (rows[1]["is_error"], rows[1]["content"]) == (True, "exit: 3\nx")


def test_calls_past_the_limit_between_turns_are_counted(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(own_turns, "OWN_CALLS_CHARS", 700)
    rows = _between(
        tmp_path, _call("c1"), _printed("c1", 600), _call("c2"), _call_ends("c2"), _call("c3")
    )

    assert [row.get("id") or row["tool_use_id"] for row in rows] == [
        "c1",
        "c1",
        "calls-left-out",
        "calls-left-out",
    ]
    assert rows[1]["is_error"]
    assert rows[1]["content"] == "[The output was left out.]"
    assert rows[2]["name"] == "2 more tool calls were left out"


def test_what_later_updates_name_between_turns_counts_too(tmp_path, monkeypatch) -> None:
    """A call that goes on can be named anew in every update."""
    monkeypatch.setattr(own_turns, "OWN_CALLS_CHARS", 1_500)
    calls = [_call(f"c{number}") for number in range(3)]
    named = [
        _update("tool_call_update", toolCallId=f"c{number}", title=f"{number}" * 1_500)
        for number in range(3)
    ]

    rows = _between(tmp_path, *calls, *named, _call("late"))

    rows = [row for row in rows if "id" in row]
    assert [row["id"] for row in rows] == [*(f"c{n}" for n in range(3)), "calls-left-out"]
    # The first is under the limit and passes it; the others keep the name they began with.
    assert ["0" * 100 in str(rows[0]), "1" * 100 in str(rows[1])] == [True, False]


def test_an_agent_that_names_too_many_subagents_between_turns_is_given_up(
    tmp_path, monkeypatch
) -> None:
    """Nobody reads what it does from then on, so its process ends and takes no other turn."""
    monkeypatch.setattr(bounded_output, "MAX_HELD_OUTPUT_BYTES", 1024 * 1024)
    spawned = [_unasked(_spawned(f"{number}-{'x' * 10_000}")) for number in range(120)]
    process = _AcpProcess(*_opened(), _done("prompt-3"), *spawned, _done("prompt-4"))
    session, _ = _session(process, tmp_path)
    _turn(session)
    process.wait_until(process.killed.is_set)

    assert not session.reserve()
    # A turn that had the process already fails with the reason.
    with pytest.raises(DriverError, match="subagents passed the 1 MiB limit"):
        _turn(session)


def test_a_line_that_fails_as_the_watch_begins_fails_the_next_turn() -> None:
    """It came before the turn ended, so the thread that ends the turn hands it over."""

    def fail(line: str) -> None:
        raise DriverError(f"cannot take {line}")

    output = own_turns.SharedOutput(iter(["a line"]), fail)
    deadline = time.monotonic() + 5
    while output._pump.queue.empty():
        assert time.monotonic() < deadline
        time.sleep(0.002)

    output.watch(True)

    with pytest.raises(DriverError, match="cannot take a line"):
        output.get(0)


_NOT_ASKED = {"stopReason": "cancelled"}


def test_a_message_cancelled_with_the_turn_before_it_is_sent_again(tmp_path) -> None:
    """An agent that stood still reads the cancel and the message after it together."""
    process = _AcpProcess(
        *_opened(), _answer("prompt-3", _NOT_ASKED), _says("The answer."), _done("prompt-4")
    )

    result, shown = _turn(_session(process, tmp_path)[0])

    assert (result.status, shown) == ("completed", [(MESSAGE, "The answer.")])
    first, again = [sent["params"] for sent in process.sent if sent["method"] == "session/prompt"]
    assert first == again


@pytest.mark.parametrize(
    ("lines", "prompts", "reason"),
    [
        (
            [_answer("prompt-3", _NOT_ASKED), _answer("prompt-4", _NOT_ASKED)],
            2,
            "it was cancelled before it began. Send the message again.",
        ),
        (
            [_call("t1"), _answer("prompt-3", _NOT_ASKED)],
            1,
            "it was cancelled before it finished.",
        ),
    ],
    ids=["again", "after a call"],
)
def test_a_cancelled_message_that_nobody_stopped_fails(tmp_path, lines, prompts, reason) -> None:
    process = _AcpProcess(*_opened(), *lines)

    result, shown = _turn(_session(process, tmp_path)[0])

    assert (result.status, result.native_turn_settled) == ("failed", True)
    assert shown[-1] == (ERROR, f"Grok Build could not run the turn: {reason}")
    assert process.methods().count("session/prompt") == prompts


def test_what_says_nothing_of_the_message_does_not_keep_it_from_being_sent_again(tmp_path) -> None:
    """A new process lists its commands and names the session; an earlier call can end late."""
    process = _AcpProcess(
        *_opened(),
        _call("t1"),
        _done("prompt-3"),
        _call_ends("t1"),
        _update("available_commands_update", availableCommands=[]),
        _update("session_info_update", title="Fix the login page"),
        _update("usage_update", used=1, size=2),
        _answer("prompt-4", _NOT_ASKED),
        _says("The answer."),
        _done("prompt-5"),
    )
    session, _ = _session(process, tmp_path)
    _turn(session)

    result, shown = _turn(session)

    assert (result.status, shown) == ("completed", [(MESSAGE, "The answer.")])


@pytest.mark.parametrize(
    "line",
    [
        _says("I am"),
        _update("agent_thought_chunk", content=_text("Hm.")),
        _call("t1"),
        _update("tool_call", "sess-subagent", toolCallId="t1", title="ls"),
        _update("tool_call_update", toolCallId="t1", status="in_progress"),
    ],
    ids=["text", "thought", "call", "a subagent's call", "a call's update"],
)
def test_a_message_the_agent_began_is_not_sent_again(tmp_path, line) -> None:
    process = _AcpProcess(*_opened(), line, _answer("prompt-3", _NOT_ASKED))

    assert _turn(_session(process, tmp_path)[0])[0].status == "failed"

    assert process.methods().count("session/prompt") == 1


def test_only_the_message_after_a_turn_of_the_agents_own_is_preceded_by_a_cancel(tmp_path) -> None:
    process = _AcpProcess(
        *_opened(), _done("prompt-3"), _unasked(_says("Own.")), _done("prompt-4"), _done("prompt-5")
    )
    session, _ = _session(process, tmp_path)
    _turn(session)
    process.wait_until(lambda: "session/cancel" in process.methods())

    _turn(session)
    _turn(session)

    methods = ["session/prompt", "session/cancel", "session/cancel", "session/prompt"]
    assert process.methods()[2:] == [*methods, "session/prompt"]


class _TalksAfterACancel(_AcpProcess):
    """An agent whose own turn still says something after the cancel before the message."""

    def write_line(self, text: str) -> None:
        super().write_line(text)
        method = json.loads(text).get("method")
        if method == "session/cancel":
            self.cancelled_at = time.monotonic()
            if self.methods().count(method) == 2:
                self.feed.insert(0, _unasked(_says("More.")))
        elif method == "session/prompt" and self.methods().count(method) == 2:
            self.waited = time.monotonic() - self.cancelled_at


def test_a_message_waits_for_the_last_cancel(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(acp, "STOP_AGAIN_S", 0)
    monkeypatch.setattr(acp, "CANCEL_TAKES_S", 0.1)
    process = _TalksAfterACancel(
        *_opened(), _done("prompt-3"), _unasked(_says("Own.")), _done("prompt-4")
    )
    session, _ = _session(process, tmp_path)
    _turn(session)
    process.wait_until(lambda: "session/cancel" in process.methods())

    assert _turn(session)[1] == []

    assert process.methods().count("session/cancel") == 3
    assert process.waited >= 0.1


class _StandsStill(_AcpProcess):
    """An agent that reads nothing for a while after a cancel, as in a sandbox under load."""

    prompted_unread = False

    def __init__(self, *feed: Any) -> None:
        super().__init__(*feed)
        self.unread: list[dict[str, Any]] | None = None

    def write_line(self, text: str) -> None:
        method = json.loads(text).get("method")
        if method == "session/cancel" and self.unread is None:
            self.unread = []
            threading.Timer(0.3, self._read_on).start()
        elif method == "session/prompt" and self.unread is not None:
            self.prompted_unread = True
        super().write_line(text)

    def answer_unknown(self, request: dict[str, Any]) -> None:
        if self.unread is None:
            super().answer_unknown(request)
        else:
            self.unread.append(request)

    def _read_on(self) -> None:
        requests, self.unread = self.unread, None
        for request in requests or []:
            super().answer_unknown(request)


def test_a_message_waits_until_the_agent_has_read_the_cancel(tmp_path) -> None:
    process = _StandsStill(
        *_opened(),
        _done("prompt-3"),
        _unasked(_says("Own.")),
        _says("Second answer."),
        _done("prompt-4"),
    )
    session, _ = _session(process, tmp_path)
    _turn(session)
    process.wait_until(lambda: "session/cancel" in process.methods())

    assert _turn(session)[1] == [(MESSAGE, "Second answer.")]

    assert not process.prompted_unread


class _SilentOwnTurn(_AcpProcess):
    """Muse Code or Antigravity whose vendor is slow as the agent answers a command's end.

    The agent's own turn begins a little after it reports the end. A cancel ends that turn if it
    has begun, and the prompt too if that follows at once.
    """

    own_turn_at = cancelled_at = float("-inf")

    def write_line(self, text: str) -> None:
        method = json.loads(text).get("method")
        if method == "session/cancel":
            self.cancelled_at = time.monotonic()
        elif method == "session/prompt" and self._prompts() == 1:
            if self.cancelled_at < self.own_turn_at:
                self.feed.insert(0, json.dumps(_says("The server stopped. ")))
            elif time.monotonic() - self.cancelled_at < 0.02:
                self.feed[:] = [json.dumps(_done("prompt-4"))]
        super().write_line(text)

    def lines(self):
        for line in super().lines():
            if "tool_call_update" in line:
                self.own_turn_at = time.monotonic() + 0.02
            yield line


@pytest.mark.parametrize("agent", ["muse", "antigravity"])
def test_a_message_is_not_answered_by_a_turn_that_has_printed_nothing_yet(tmp_path, agent) -> None:
    process = _SilentOwnTurn(
        *_opened(),
        _call("t1"),
        _done("prompt-3"),
        _unasked(_call_ends("t1")),
        _says("Second answer."),
        _done("prompt-4"),
    )
    session, _ = _session(process, tmp_path, agent=agent)
    _turn(session)
    process.wait_until(lambda: process.own_turn_at > 0)

    assert _turn(session)[1] == [(MESSAGE, "Second answer.")]


def test_a_name_the_agent_gives_its_session_between_turns_comes_with_the_next(tmp_path) -> None:
    process = _AcpProcess(
        *_opened(),
        _done("prompt-3"),
        _unasked(_update("session_info_update", title="An early name")),
        _unasked(_update("session_info_update", title="Fix the login page")),
        _unasked(_update("session_info_update", updatedAt="2026-12-27T04:00:00Z")),
        _says("Second answer."),
        _done("prompt-4"),
        _done("prompt-5"),
    )
    session, _ = _session(process, tmp_path)
    _turn(session)

    names = []
    for _ in range(2):
        turn = session.start_turn(TurnInput(prompt="go", model=_MODEL))
        names.append([event.payload.get("title") for event in _shown(list(turn.iter_events()))])

    assert [name for name in names[0] if name] == ["Fix the login page"]
    assert not any(names[1])


def test_a_quiet_agent_is_not_stopped_between_turns(tmp_path) -> None:
    process = _AcpProcess(
        *_opened(),
        _done("prompt-3"),
        _unasked(_update("session_info_update", title="a name")),
        _unasked(_runs(None)),
        _says("Second answer."),
        _done("prompt-4"),
    )
    session, _ = _session(process, tmp_path)
    _turn(session)

    _, shown = _turn(session)

    assert "session/cancel" not in process.methods()
    assert shown == [(MESSAGE, "Second answer.")]


def test_groks_own_turn_ahead_of_the_owners_prompt_is_not_its_answer(tmp_path) -> None:
    process = _AcpProcess(
        *_opened(),
        _runs(_OWN),
        _of(_OWN, _says("The server stopped.")),
        _of(_OWN, _call("own")),
        _runs("prompt-of-the-owner"),
        # The update of a call names no prompt.
        _call_ends("own"),
        _of("prompt-of-the-owner", _says("The answer.")),
        _done("prompt-3"),
    )

    result, shown = _turn(_session(process, tmp_path)[0])

    # What it ran is shown: that may have changed the workspace.
    assert shown == [(TOOL_USE, "own"), (TOOL_RESULT, "own"), (MESSAGE, "The answer.")]
    assert result.final_output == "The answer."


def test_a_stop_during_groks_own_turn_also_ends_the_owners_prompt(tmp_path) -> None:
    process = _AcpProcess(
        *_opened(),
        _runs(_OWN),
        _of(_OWN, _says("The server stopped.")),
        _runs("prompt-of-the-owner"),
        _runs("prompt-of-the-owner"),
        _answer("prompt-3", {"stopReason": "cancelled"}),
    )
    session, _ = _session(process, tmp_path)

    turn = session.start_turn(TurnInput(prompt="go", model=_MODEL))
    turn.interrupt()
    list(turn.iter_events())

    assert turn.wait().status == "cancelled"
    # The first ended the turn of Grok's own, and the second the owner's.
    assert process.methods()[3:] == ["session/cancel", "session/cancel"]


def test_a_stop_answered_with_an_error_is_a_stopped_turn(tmp_path) -> None:
    error = {"code": -32603, "message": "Internal error"}
    process = _AcpProcess(*_opened(), _answer("prompt-3", error=error))
    session, _ = _session(process, tmp_path)

    turn = session.start_turn(TurnInput(prompt="go", model=_MODEL))
    turn.interrupt()
    list(turn.iter_events())

    result = turn.wait()
    assert (result.status, result.native_turn_settled) == ("cancelled", True)


def test_the_end_of_an_earlier_turns_call_is_not_shown_in_the_next(tmp_path) -> None:
    process = _AcpProcess(
        *_opened(),
        _call("t1"),
        _done("prompt-3"),
        _call_ends("t1"),
        _says("Second answer."),
        # An id the agent uses again is the new turn's.
        _call("t1"),
        _call_ends("t1"),
        _done("prompt-4"),
    )
    session, _ = _session(process, tmp_path)
    _turn(session)

    _, shown = _turn(session)

    assert shown == [(MESSAGE, "Second answer."), (TOOL_USE, "t1"), (TOOL_RESULT, "t1")]


def test_a_run_goes_on_until_groks_subagents_have_ended(tmp_path) -> None:
    process = _AcpProcess(
        *_opened(),
        _spawned("a1"),
        _spawned("a2"),
        _of("p", _says("Two agents work.")),
        _done("prompt-3"),
        # One turn of Grok's own takes both results, and says so of the first only.
        *map(
            _unasked,
            [
                _finished("a1", wakes=True),
                _finished("a2", wakes=True),
                _runs(_WAKE),
                _of(_WAKE, _says("Both found it.")),
                _notifies("turn_completed", prompt_id=_WAKE, stop_reason="end_turn"),
            ],
        ),
        _says("Second answer."),
        _done("prompt-4"),
    )
    session, _ = _session(process, tmp_path)

    result, shown = _turn(session)

    assert shown == [(MESSAGE, "Two agents work."), (MESSAGE, "Both found it.")]
    assert result.status == "completed"
    assert "session/cancel" not in process.methods()
    assert _turn(session)[1] == [(MESSAGE, "Second answer.")]


def test_a_run_goes_on_until_groks_workflow_has_ended(tmp_path) -> None:
    def _workflow(revision: int, status: str) -> dict:
        return _notifies("workflow_updated", run_id="wf_1", revision=revision, status=status)

    wake = "workflow-completed-wf_1-5"
    process = _AcpProcess(
        *_opened(),
        _workflow(1, "active"),
        _spawned("a1"),
        _done("prompt-3"),
        *map(
            _unasked,
            [
                _finished("a1", wakes=False),
                _workflow(4, "active"),
                _workflow(5, "complete"),
                _runs(wake),
                _of(wake, _says("The workflow is done.")),
                _notifies("turn_completed", prompt_id=wake, stop_reason="end_turn"),
            ],
        ),
    )

    _, shown = _turn(_session(process, tmp_path)[0])

    assert shown == [(MESSAGE, "The workflow is done.")]
    assert "session/cancel" not in process.methods()


def test_a_subagent_that_ended_with_the_prompt_holds_nothing_up(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(acp, "TAKES_RESULT_S", 60)
    process = _AcpProcess(
        *_opened(), _spawned("a1"), _finished("a1", wakes=False), _says("Done."), _done("prompt-3")
    )

    result, _ = _turn(_session(process, tmp_path)[0])

    assert result.final_output == "Done."


def test_a_run_fails_when_the_turn_that_takes_a_result_does(tmp_path) -> None:
    error = {"code": -32603, "message": "no credits left"}
    process = _AcpProcess(
        *_opened(),
        _spawned("a1"),
        _done("prompt-3"),
        *map(
            _unasked,
            [
                _finished("a1", wakes=True),
                _runs(_WAKE),
                _notifies("turn_completed", prompt_id=_WAKE, stop_reason="error", error=error),
            ],
        ),
    )

    result, shown = _turn(_session(process, tmp_path)[0])

    assert (result.status, result.native_turn_settled) == ("failed", True)
    assert shown == [(ERROR, "Grok Build could not run the turn: no credits left")]


@pytest.mark.parametrize("stopped", [False, True], ids=["failed", "stopped"])
def test_the_subagents_of_a_turn_that_did_not_finish_end_with_it(tmp_path, stopped) -> None:
    answer = (
        _answer("prompt-3", {"stopReason": "cancelled"})
        if stopped
        else _answer("prompt-3", error={"code": -32603, "message": "refused"})
    )
    process = _AcpProcess(
        *_opened(),
        _spawned("a1"),
        # Nothing more is heard of the subagent.
        answer,
        _says("Second answer."),
        _done("prompt-4"),
    )
    session, _ = _session(process, tmp_path)
    turn = session.start_turn(TurnInput(prompt="go", model=_MODEL))
    if stopped:
        turn.interrupt()
    list(turn.iter_events())

    assert turn.wait().status == ("cancelled" if stopped else "failed")
    # The last cancel comes after the turn, for the subagent.
    assert process.methods()[3:] == ["session/cancel"] * (2 if stopped else 1)
    assert _turn(session)[1] == [(MESSAGE, "Second answer.")]
