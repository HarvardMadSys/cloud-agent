"""A Codex chat whose context is full: the turn that finds it so has Codex shorten the thread.

The stand-in answers as Codex 0.174.0 does. After a request the model refused as too long, that
release counts nothing for it and does not compact, so without the platform's request each later
message of the chat is refused too.
"""

from __future__ import annotations

import json
import subprocess
import sys
from typing import TYPE_CHECKING, Any

import pytest
from tests.unit.test_live_sessions import _LiveProcess, _protocol_context

from cloud_agent_host.drivers import TurnInput
from cloud_agent_host.runtimes.codex.adapter import CodexRuntime
from cloud_agent_host.runtimes.codex.app_server import (
    HISTORY_SCRIPT,
    NO_ROOM_TEXT,
    OWN_SHORTENING_FAILED_TEXT,
    SHORTENED_TEXT,
    SHORTENING_FAILED_TEXT,
    SHORTENING_STOPPED_TEXT,
)
from cloud_agent_host.runtimes.live import driver_for
from cloud_agent_shared.shared_protocol import INPUT_TURN_ENDED

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

_THREAD = "thread-a"
_FULL = {
    "message": (
        "Codex ran out of room in the model's context window. Start a new thread or clear "
        "earlier history before retrying."
    ),
    "codexErrorInfo": "contextWindowExceeded",
}
_BROKEN = {"message": "stream disconnected", "codexErrorInfo": "other"}


class _Codex(_LiveProcess):
    """An app-server on a model that refuses every message until the thread is shortened."""

    def __init__(self, *, error: dict[str, Any] | None = None) -> None:
        super().__init__()
        self.error: dict[str, Any] | None = error or _FULL
        self.compaction_error: dict[str, Any] | None = None
        self.refuses_compaction = False
        #: Whether the model takes a message once the thread is shortened.
        self.helped = True
        #: Whether the model answers a turn before it refuses a later request of it.
        self.answers_first = False
        #: Whether Codex shortens the thread by itself in a message's turn: "begun" or "done".
        self.by_itself: str | None = None
        #: Called as each line leaves, with what the platform would do then.
        self.on_line: Callable[[dict[str, Any]], None] = lambda _line: None
        self.turns: list[dict[str, Any]] = []
        self.interrupted: list[str] = []
        self.history: Path | None = None

    def lines(self):
        while self.feed:
            line = self.feed.pop(0)
            self.on_line(json.loads(line))
            yield line

    def _put(self, method: str, **params: Any) -> None:
        self.feed.append(json.dumps({"method": method, "params": {"threadId": _THREAD, **params}}))

    def _end(self, native: dict[str, Any], error: dict[str, Any] | None) -> None:
        native.update(status="failed" if error else "completed", error=error)
        if error:
            self._put("error", turnId=native["id"], willRetry=False, error=error)
        self._put("turn/completed", turn=native)

    def write_line(self, text: str) -> None:
        super().write_line(text)
        request = json.loads(text)
        method, params = request.get("method"), request.get("params") or {}
        answer = getattr(self, "_" + str(method).replace("/", "_"), None)
        if answer is None:
            if "id" in request:
                self._answer(request, {"userAgent": "codex"})
            return
        answer(request, params)

    def _answer(self, request: dict[str, Any], result: dict[str, Any]) -> None:
        self.feed.append(json.dumps({"id": request["id"], "result": result}))

    def _new_turn(self, *items: str) -> dict[str, Any]:
        native = {"id": f"turn-{len(self.turns)}", "items": [{"type": kind} for kind in items]}
        self.turns.append(native)
        return native

    def _thread_start(self, request, _params) -> None:
        self._answer(request, {"thread": {"id": _THREAD}})

    def _thread_resume(self, request, _params) -> None:
        self._answer(request, {"thread": {"id": _THREAD, "path": str(self.history)}})

    def _thread_read(self, request, _params) -> None:
        self._answer(request, {"thread": {"id": _THREAD, "turns": self.turns}})

    def _thread_fork(self, request, _params) -> None:
        self._answer(request, {"thread": {"id": "thread-child"}})

    def _turn_start(self, request, _params) -> None:
        native = self._new_turn("userMessage")
        self._answer(request, {"turn": {"id": native["id"]}})
        self._put("turn/started", turn={"id": native["id"]})
        for state in ("started", "completed")[: {"begun": 1, "done": 2}.get(self.by_itself, 0)]:
            self._put(f"item/{state}", turnId=native["id"], item={"type": "contextCompaction"})
        if self.by_itself:
            # Codex takes the message into the thread even when the shortening failed.
            self._put("item/started", turnId=native["id"], item={"type": "userMessage"})
        if self.error is None or self.answers_first:
            self._put("item/completed", turnId=native["id"], item={"type": "agentMessage"})
        self._end(native, self.error)

    def _command_exec(self, request, params) -> None:
        ran = subprocess.run([sys.executable, *params["command"][1:]], capture_output=True)
        self._answer(request, {"exitCode": ran.returncode, "stdout": ran.stdout.decode()})

    def _thread_compact_start(self, request, _params) -> None:
        if self.refuses_compaction:
            self.feed.append(json.dumps({"id": request["id"], "error": {"message": "no thread"}}))
            return
        self._answer(request, {})
        native = self._new_turn("contextCompaction")
        self._put("turn/started", turn={"id": native["id"]})
        self._put("item/completed", turnId=native["id"], item={"type": "contextCompaction"})
        self._end(native, self.compaction_error)
        if self.compaction_error is None and self.helped:
            self.error = None

    def _turn_interrupt(self, request, params) -> None:
        self.interrupted.append(params["turnId"])
        self._answer(request, {})
        if len(self.turns) > 1 and params["turnId"] == self.turns[-1]["id"]:
            # The turn that shortens the thread ends here instead of where it would have.
            self.turns[-1].update(status="interrupted", error=None)
            self.feed = []
            self._put("turn/completed", turn=self.turns[-1])

    def methods(self) -> list[str]:
        return [json.loads(line).get("method") for line in self.sent][3:]


def _session(codex: _Codex, tmp_path):
    context, _spawned = _protocol_context(codex, tmp_path)
    return driver_for(CodexRuntime()).launch_live(context)


def _run(session, prompt: str = "go", model: str = "gpt"):
    turn = session.start_turn(TurnInput(prompt=prompt, model=model))
    return turn, list(turn.iter_events())


def _texts(events) -> list[str]:
    return [event.payload["text"] for event in events if event.event_type == "error"]


def test_a_turn_that_finds_the_context_full_makes_room_for_the_next_one(tmp_path):
    codex = _Codex()
    session = _session(codex, tmp_path)
    turn, events = _run(session)

    result = turn.wait()
    assert (result.status, result.native_turn_settled) == ("failed", True)
    assert codex.methods() == ["turn/start", "thread/compact/start"]
    assert _texts(events) == [SHORTENED_TEXT]
    # One end is stored, the failed turn's. That the thread was shortened is stored as well.
    ends = [event.payload for event in events if event.event_type == "lifecycle"]
    assert [end["status"] for end in ends] == ["failed"]
    items = [
        event.payload.get("notification", {}).get("params", {}).get("item") for event in events
    ]
    assert {"type": "contextCompaction"} in items

    turn, events = _run(session, "again")
    assert turn.wait().status == "completed"
    assert codex.methods()[2:] == ["turn/start"] and _texts(events) == []


def test_any_other_failure_leaves_the_thread_as_it_is(tmp_path):
    codex = _Codex(error=_BROKEN)
    turn, events = _run(_session(codex, tmp_path))

    assert turn.wait().status == "failed"
    assert codex.methods() == ["turn/start"] and _texts(events) == ["stream disconnected"]


@pytest.mark.parametrize("error", [_FULL, _BROKEN])
def test_a_thread_codex_cannot_shorten_still_ends_its_turn(tmp_path, error):
    codex = _Codex()
    codex.compaction_error = error
    session = _session(codex, tmp_path)
    turn, events = _run(session)

    result = turn.wait()
    assert (result.status, result.native_turn_settled) == ("failed", True)
    # Nothing promises that the message would now be answered.
    why = NO_ROOM_TEXT if error is _FULL else SHORTENING_FAILED_TEXT + error["message"]
    assert _texts(events) == [why]
    # A failure that says nothing of the thread's length is worth another try.
    _run(session, "again")
    assert codex.methods().count("thread/compact/start") == (1 if error is _FULL else 2)


def test_a_shortening_that_codex_began_by_itself_is_named_when_it_fails(tmp_path):
    """The model never got the message, so the provider's reason alone would mislead."""
    codex = _Codex(error=_BROKEN)
    session = _session(codex, tmp_path)
    codex.by_itself = "begun"
    assert _texts(_run(session)[1]) == [OWN_SHORTENING_FAILED_TEXT + "stream disconnected"]
    # A failure after it, or in the next turn, is the model's own.
    for codex.by_itself in ("done", None):
        assert _texts(_run(session)[1]) == ["stream disconnected"]


def test_a_codex_that_refuses_to_shorten_the_thread_still_ends_its_turn(tmp_path):
    codex = _Codex()
    codex.refuses_compaction = True
    turn, events = _run(_session(codex, tmp_path))

    result = turn.wait()
    assert (result.status, result.native_turn_settled) == ("failed", True)
    assert _texts(events) == [SHORTENING_FAILED_TEXT + "no thread"]


def test_a_thread_that_is_full_again_at_once_is_not_shortened_for_the_same_message(tmp_path):
    """What Codex keeps of the owner's messages can be more than a small model takes."""
    codex = _Codex()
    codex.helped = False
    session = _session(codex, tmp_path)
    said = []
    for prompt in ("a long text", "a long text", "a short one"):
        turn, events = _run(session, prompt)
        result = turn.wait()
        assert (result.status, result.native_turn_settled) == ("failed", True)
        said += _texts(events)
    # The third turn shortens the long text that the second one left in the thread.
    assert said == [SHORTENED_TEXT, NO_ROOM_TEXT, SHORTENED_TEXT]
    assert codex.methods().count("thread/compact/start") == 2

    # Once a model has answered, a full thread has something new to shorten.
    codex.error = None
    assert _run(session)[0].wait().status == "completed"
    codex.error = _FULL
    assert _texts(_run(session)[1]) == [SHORTENED_TEXT]


def test_a_turn_that_fills_the_thread_after_an_answer_shortens_it(tmp_path):
    codex = _Codex()
    session = _session(codex, tmp_path)
    _run(session)
    codex.error, codex.answers_first = _FULL, True
    assert _texts(_run(session)[1]) == [SHORTENED_TEXT]


def _event(kind: str, **fields: Any) -> dict[str, Any]:
    return {"type": "event_msg", "payload": {"type": kind, **fields}}


#: As Codex 0.174.0 keeps them: a message's turn that found the thread full, the native turn that
#: shortened it, one that found it too long for that, and one that failed otherwise.
_FULL_END = _event("task_complete", error={"codex_error_info": "context_window_exceeded"})
_REFUSED = [
    _event("task_started"),
    {"type": "turn_context", "payload": {"model": "gpt"}},
    {
        "type": "response_item",
        "payload": {
            "type": "message",
            "role": "user",
            "content": [{"text": '"type":"compacted","type":"task_started"'}],
        },
    },
    _event("user_message"),
    _FULL_END,
]
_SHORTENED = [
    _event("task_started"),
    {"type": "response_item", "payload": {"type": "message", "role": "assistant"}},
    {"type": "compacted", "payload": {"replacement_history": []}},
    {"type": "turn_context", "payload": {"model": "gpt"}},
    _event("task_complete"),
]
_TOO_LONG = [_event("task_started"), _FULL_END]
_FAILED = [_event("task_started"), _event("task_complete", error={"codex_error_info": "other"})]
#: Codex shortens a thread by itself in the middle of a message's turn.
_BY_ITSELF = [_event("task_started"), _event("user_message"), *_SHORTENED[1:]]


@pytest.mark.parametrize(
    ("records", "model", "shortens"),
    [
        ([*_REFUSED, *_SHORTENED], "gpt", False),
        ([*_REFUSED, *_TOO_LONG], "gpt", False),
        # The owner chose a larger model, which may shorten it further.
        ([*_REFUSED, *_SHORTENED], "large", True),
        ([*_REFUSED, *_TOO_LONG], "large", True),
        ([*_REFUSED, *_SHORTENED, *_REFUSED], "gpt", True),
        ([*_REFUSED, *_FAILED], "gpt", True),
        ([*_REFUSED, *_BY_ITSELF], "gpt", True),
    ],
)
def test_a_new_process_knows_whether_the_thread_was_just_shortened(
    tmp_path, records, model, shortens
):
    codex = _Codex()
    codex.history = tmp_path / "rollout.jsonl"
    codex.history.write_text(
        "".join(json.dumps(record, separators=(",", ":")) + "\n" for record in records)
    )
    context, _spawned = _protocol_context(codex, tmp_path)
    session = driver_for(CodexRuntime()).launch_resident_live(context, session_id=_THREAD)

    _turn, events = _run(session, model=model)
    assert _texts(events) == [SHORTENED_TEXT if shortens else NO_ROOM_TEXT]
    assert ("thread/compact/start" in codex.methods()) == shortens


def test_a_history_without_a_shortening_is_read_as_such(tmp_path):
    history = tmp_path / "rollout.jsonl"
    history.write_text('{"type":"event_msg","payload":{"type":"task_started"}}\n')
    argv = [sys.executable, "-I", "-c", HISTORY_SCRIPT, str(history)]
    ran = subprocess.run(argv, capture_output=True, text=True, check=True)
    assert json.loads(ran.stdout) == {"total": None, "shortened_on": None}


@pytest.mark.parametrize(
    ("at", "stopped"),
    [
        # Before the end of the full turn is read, nothing is shortened.
        (("error", "turn-0"), ["turn-0"]),
        # Before Codex names the turn that shortens the thread, and after.
        (("turn/started", "turn-1"), ["turn-0", "turn-1"]),
        (("item/completed", "turn-1"), ["turn-1"]),
    ],
)
def test_a_stop_reaches_codex_while_it_shortens_the_thread(tmp_path, at, stopped):
    codex = _Codex()
    session = _session(codex, tmp_path)
    turn = session.start_turn(TurnInput(prompt="go", model="gpt"))

    def stop(line: dict[str, Any]) -> None:
        params = line.get("params") or {}
        native = params.get("turnId") or (params.get("turn") or {}).get("id")
        if (line.get("method"), native) == at:
            turn.interrupt()

    codex.on_line = stop
    events = list(turn.iter_events())

    result = turn.wait()
    # Codex ended it, so the chat goes on; the time limit interrupts a turn in the same way.
    assert (result.status, result.native_turn_settled) == ("cancelled", True)
    before = stopped == ["turn-0"]
    assert _texts(events) == [_FULL["message"] if before else SHORTENING_STOPPED_TEXT]
    assert codex.interrupted == stopped
    assert ("thread/compact/start" in codex.methods()) == (stopped != ["turn-0"])


def test_a_message_sent_while_the_thread_is_shortened_waits_for_the_next_turn(tmp_path):
    codex = _Codex()
    session = _session(codex, tmp_path)
    turn = session.start_turn(TurnInput(prompt="go", model="gpt"))
    outcomes = []

    def send(line: dict[str, Any]) -> None:
        if line.get("method") == "item/completed":
            outcomes.append(turn.inject("and this", message_id="m-1"))

    codex.on_line = send
    list(turn.iter_events())

    assert [(outcome.accepted, outcome.reason) for outcome in outcomes] == [
        (False, INPUT_TURN_ENDED)
    ]
    assert "turn/steer" not in codex.methods()


@pytest.mark.parametrize("stopped", [False, True])
def test_a_fork_counts_the_messages_and_not_what_shortened_the_thread(tmp_path, stopped):
    codex = _Codex()
    session = _session(codex, tmp_path)
    for prompt in ("one", "two", "three"):
        _run(session, prompt)[0].wait()
    if stopped:
        # As Codex keeps one that was stopped.
        codex.turns[1].update(items=[], status="interrupted")

    session.fork_native(source_session_id=_THREAD, operation_id="op", source_native_turn_no=2)

    fork = next(sent for sent in map(json.loads, codex.sent) if sent.get("method") == "thread/fork")
    assert [turn["id"] for turn in codex.turns] == ["turn-0", "turn-1", "turn-2", "turn-3"]
    assert fork["params"]["lastTurnId"] == "turn-2"
