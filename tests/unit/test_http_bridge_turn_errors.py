"""What OpenCode and Kilo do after a model error, and how their turn ends then.

The event orders are those of the pinned servers (OpenCode 1.18.9, Kilo 7.4.17).
"""

from __future__ import annotations

import copy
import itertools
import json
import runpy
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.unit.test_live_sessions import _turn_lines
from tests.unit.test_runtime_context_events import _bridge_turn, _event

from cloud_agent_host.runtimes import KiloRuntime, OpencodeRuntime
from cloud_agent_host.runtimes.http_bridge import parts

BRIDGE = runpy.run_path(
    str(Path(__file__).resolve().parents[2] / "deploy/sandbox/http-agent-live-bridge")
)
#: Without the data directory that a real bridge is given, it summarizes nothing in pieces.
BRIDGE["Bridge"].command.__globals__["PIECE_FILE"] = None
TOO_LONG = "This model's maximum context length is 128000 tokens."
OVERFLOW = {"name": "ContextOverflowError", "data": {"message": TOO_LONG}}


class Server:
    """The bridge with a turn admitted, fed the events its server would send."""

    def __init__(self, runtime: str = "opencode") -> None:
        bridge = object.__new__(BRIDGE["Bridge"])
        bridge.runtime = runtime
        bridge.session_id = "session-a"
        bridge.model = "model-a"
        bridge._events_connected = threading.Event()
        bridge._events_connected.set()
        bridge._turn_lock = threading.Lock()
        bridge._turn_id = None
        bridge._questions = set()
        bridge._start_context_read = lambda *_args: None
        bridge.request = self._request
        self.emitted: list[dict[str, Any]] = []
        self.requested: list[str] = []
        #: The session's stored messages, what the last prompt asked, whether a turn
        #: runs, and how often the bridge asked that.
        self.history: list[dict[str, Any]] = []
        self.asked: dict[str, Any] = {}
        self.running = False
        self.probes = 0
        bridge.emit = self.emitted.append
        self.bridge = bridge
        self.start("turn-a")

    def _request(self, method: str, path: str, payload: Any = None, *, timeout: float = 30) -> Any:
        _, _, _, *names = path.split("/")
        if names == ["unrevert"]:
            self.probes += 1
            if self.running:
                raise BRIDGE["BridgeError"](f"POST {path} returned 400: busy")
            return None
        if method == "GET":
            history = copy.deepcopy(self.history)
            for message in history:
                message["info"].setdefault("time", {"created": time.time() * 1000})
            return history
        self.requested.append(" ".join([method, *names]))
        if method == "DELETE":
            self.history = [m for m in self.history if m["info"]["id"] != names[1]]
        elif method == "PATCH":
            [message] = [m for m in self.history if m["info"]["id"] == names[1]]
            parts = {**{part["id"]: part for part in message["parts"]}, names[3]: payload}
            message["parts"] = [parts[part_id] for part_id in sorted(parts)]
        elif names == ["message"]:
            assert payload["noReply"] is True
            [message] = [m for m in self.history if m["info"]["id"] == payload["messageID"]]
            for part in payload["parts"]:
                last = max((p.get("id", "") for p in message["parts"]), default="")
                message["parts"].append({"id": f"{last}-1", **part})
        elif names == ["prompt_async"]:
            self.asked = payload
        return None

    def start(self, turn_id: str) -> None:
        self.bridge.command({"id": turn_id, "type": "turn", "prompt": "hello"})
        self.status("busy")

    def event(self, kind: str, session: str = "session-a", **properties: Any) -> None:
        payload = {"type": kind, "properties": {"sessionID": session, **properties}}
        self.bridge._event_payload(json.dumps(payload))

    def status(self, kind: str, session: str = "session-a", **fields: Any) -> None:
        self.event("session.status", session, status={"type": kind, **fields})

    def message(self, message_id: str, **info: Any) -> None:
        self.event(
            "message.updated",
            info={"id": message_id, "sessionID": "session-a", "role": "assistant", **info},
        )

    def overflow(self) -> None:
        """An ordinary request that does not fit."""
        self.message("m-ordinary", mode="build")
        self.event("session.error", error=OVERFLOW)
        self.message("m-ordinary", mode="build")

    def begin_compaction(self) -> None:
        part = {"messageID": "m-compact", "type": "compaction", "auto": True, "overflow": True}
        self.event("message.part.updated", part={**part, "sessionID": "session-a"})
        self.message("m-summary", summary=True, mode="compaction")

    def compact(self) -> None:
        self.begin_compaction()
        self.message("m-summary", summary=True, mode="compaction", finish="stop")
        self.event("session.compacted")

    def answer(self, finish: str = "stop") -> None:
        self.message("m-answer", mode="build")
        self.message("m-answer", mode="build", finish=finish)

    def aborted(self) -> None:
        """What the server sends once the bridge's abort took effect."""
        error = {"name": "MessageAbortedError", "data": {"message": "Aborted"}}
        self.event("session.error", error=error)
        self.status("idle")

    @property
    def errors(self) -> list[str]:
        """The provider's errors this turn reported, in order."""
        return [
            line["event"]["properties"]["error"]["data"]["message"]
            for line in self.emitted
            if line["bridge"] == "event" and line["event"]["type"] == "session.error"
        ]

    @property
    def outcome(self) -> str | None:
        settled = [line["status"] for line in self.emitted if line["bridge"] == "settled"]
        return settled[-1] if settled else None

    @property
    def diagnostics(self) -> list[dict[str, Any]]:
        return [line for line in self.emitted if line["bridge"] == "diagnostic"]


class Clock:
    """The bridge's clocks and timers, moved by hand."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.timers: list[Any] = []

    def Timer(self, seconds: float, call: Any, args: tuple[Any, ...] = ()) -> Any:
        timer = SimpleNamespace(due=self.now + seconds, call=lambda: call(*args))
        timer.start = lambda: self.timers.append(timer)
        timer.cancel = lambda: timer in self.timers and self.timers.remove(timer)
        return timer

    def advance(self, seconds: float) -> None:
        self.now += seconds
        for timer in [timer for timer in self.timers if timer.due <= self.now]:
            self.timers.remove(timer)
            timer.call()


@pytest.fixture
def clock(monkeypatch) -> Clock:
    clock = Clock()
    names = BRIDGE["Bridge"].command.__globals__
    times = {"monotonic": lambda: clock.now, "time": lambda: 1.8e9 + clock.now, "sleep": None}
    monkeypatch.setitem(names, "time", SimpleNamespace(**times))
    threads = {"Thread": threading.Thread, "Event": threading.Event, "Timer": clock.Timer}
    monkeypatch.setitem(names, "threading", SimpleNamespace(**threads))
    return clock


def _retry(server: Server, clock: Clock, wait_s: float, attempt: int = 1, **where: Any) -> None:
    """A request failed and is repeated in ``wait_s``, as the servers report it."""
    next_ms = round((1.8e9 + clock.now + wait_s) * 1000)
    server.status("retry", attempt=attempt, message="Overloaded", next=next_ms, **where)


def _retries(server: Server) -> list[dict[str, Any]]:
    statuses = [
        line["event"]["properties"]["status"]
        for line in server.emitted
        if line["bridge"] == "event" and line["event"]["type"] == "session.status"
    ]
    return [status for status in statuses if status["type"] in {"retry", "offline"}]


def _failed(server: Server) -> str:
    """The reason of the turn the bridge gave up on, once the server has stopped trying."""
    assert server.requested[-1] == "POST abort"
    server.aborted()
    assert server.outcome == "failed"
    [diagnostic] = server.diagnostics
    assert diagnostic["cause"] == "model"
    return diagnostic["detail"]


def test_a_turn_fails_at_once_when_the_next_try_is_more_than_two_minutes_away(clock):
    server = Server()
    _retry(server, clock, 119)
    assert server.diagnostics == []
    server.status("busy")
    _retry(server, clock, 3600, attempt=2)

    assert _failed(server) == "Overloaded"
    # Nobody waits for the try that will not come.
    assert [status["attempt"] for status in _retries(server)] == [1]


def test_a_turn_fails_after_five_minutes_of_provider_errors(clock):
    server = Server()
    for attempt in range(1, 10):
        _retry(server, clock, 30, attempt)
        clock.advance(30)
        server.status("busy")
    _retry(server, clock, 31, attempt=10)
    clock.advance(29)
    assert server.diagnostics == []
    clock.advance(1)

    assert _failed(server) == "Overloaded"
    assert clock.timers == [] or all(timer.due > clock.now for timer in clock.timers)


def test_a_request_under_way_at_the_limit_may_still_succeed(clock):
    server = Server()
    _retry(server, clock, 2)
    server.status("busy")
    clock.advance(300)
    assert server.diagnostics == []

    server.answer()
    server.status("idle")
    assert (server.outcome, server.diagnostics) == ("completed", [])


def test_a_request_that_fails_past_the_limit_ends_the_turn(clock):
    server = Server()
    _retry(server, clock, 2)
    server.status("busy")
    clock.advance(301)
    _retry(server, clock, 2, attempt=2)

    assert _failed(server) == "Overloaded"


@pytest.mark.parametrize(
    ("kind", "properties"),
    [
        ("message.part.delta", {"field": "text", "delta": "Look"}),
        ("message.part.updated", {"part": {"type": "tool", "state": {"status": "pending"}}}),
        ("message.part.updated", {"part": {"type": "step-finish", "reason": "stop"}}),
    ],
)
def test_progress_of_the_model_starts_the_five_minutes_again(clock, kind, properties):
    server = Server()
    _retry(server, clock, 2)
    clock.advance(290)
    server.status("busy")
    server.event(kind, **properties)
    _retry(server, clock, 30)
    clock.advance(290)
    assert server.diagnostics == []
    clock.advance(10)

    assert _failed(server) == "Overloaded"


@pytest.mark.parametrize(
    "part", [{"type": "step-start"}, {"type": "text", "text": ""}, {"type": "reasoning"}]
)
def test_a_request_that_only_began_is_no_progress(clock, part):
    server = Server()
    _retry(server, clock, 2)
    clock.advance(290)
    server.status("busy")
    server.event("message.part.updated", part=part)
    _retry(server, clock, 30)
    clock.advance(10)

    assert _failed(server) == "Overloaded"


def test_a_provider_that_fails_during_a_summary_in_pieces_ends_the_turn(clock):
    """The server is asked to stop, and its idle ends the piece and not yet the turn."""
    server = Server()
    errors = server.bridge._errors
    errors.piece_ended = threading.Event()
    _retry(server, clock, 30)
    clock.advance(300)

    assert errors.aborted
    assert [line["detail"] for line in server.diagnostics] == ["Overloaded"]
    server.aborted()
    assert errors.piece_ended.is_set()
    assert server.outcome is None

    errors.piece_ended = None
    with server.bridge._turn_lock:
        server.bridge._end_pieces_locked("turn-a", None)
    assert server.outcome == "failed"
    assert server.errors == []


def test_kilos_wait_for_a_connection_counts_as_a_provider_failure(clock):
    """Kilo reports no time for it, and says attempt 0 when it finds a network."""
    server = Server()
    for _ in range(20):
        server.status("offline", requestID="que_1", message="Cannot connect")
        clock.advance(13)
        _retry(server, clock, 0, attempt=0)
        server.status("busy")
    server.status("offline", requestID="que_1", message="Cannot connect")
    clock.advance(39)
    assert server.diagnostics == []
    clock.advance(1)

    assert _failed(server) == "Cannot connect"


def test_a_subagents_provider_errors_are_shown_and_end_the_turn(clock):
    server = Server()
    task = {"type": "tool", "tool": "task", "state": {"metadata": {"sessionId": "session-b"}}}
    server.event("message.part.updated", part=task)
    _retry(server, clock, 2, session="session-b")
    _retry(server, clock, 2, session="session-of-someone-else")
    assert len(_retries(server)) == 1
    clock.advance(300)

    assert _failed(server) == "Overloaded"


def test_the_next_turn_does_not_inherit_the_provider_errors(clock):
    server = Server()
    _retry(server, clock, 3600)
    _failed(server)
    server.start("turn-b")
    clock.advance(301)
    _retry(server, clock, 2)

    assert len(server.diagnostics) == 1
    server.answer()
    server.status("idle")
    assert server.outcome == "completed"
    assert clock.timers == []


def test_giving_up_on_the_provider_leaves_background_commands_running(clock):
    server = Server()
    stopped: list[Any] = []
    server.bridge._turn_processes = lambda: frozenset({(1, 1)})
    server.bridge._stop_processes = stopped.append
    _retry(server, clock, 3600)

    assert (_failed(server), stopped) == ("Overloaded", [])


def test_a_turn_compacted_for_a_full_context_and_answered_completes():
    server = Server()
    server.overflow()
    server.compact()
    server.answer()
    server.status("idle")

    assert (server.outcome, server.errors) == ("completed", [])


def test_an_overflow_that_no_compaction_follows_fails_the_turn():
    """OpenCode gives up when the compaction's own request does not fit either."""
    server = Server()
    server.overflow()
    server.begin_compaction()
    server.event("session.error", error=OVERFLOW)
    server.message("m-summary", summary=True, finish="error", error=OVERFLOW)
    assert server.errors == []
    server.status("idle")

    assert (server.outcome, server.errors) == ("failed", [TOO_LONG])
    assert server.emitted[-1]["bridge"] == "settled"


def test_an_error_after_the_compaction_fails_the_turn():
    server = Server()
    server.overflow()
    server.compact()
    server.event("session.error", error={"name": "APIError", "data": {"message": "no credit"}})
    server.status("idle")

    assert (server.outcome, server.errors) == ("failed", ["no credit"])


def test_an_error_in_the_compaction_is_the_turns_last_error():
    """The relay takes the last one as the reason."""
    server = Server()
    server.overflow()
    server.begin_compaction()
    server.event("session.error", error={"name": "APIError", "data": {"message": "no credit"}})
    server.status("idle")

    assert (server.outcome, server.errors) == ("failed", [TOO_LONG, "no credit"])


def test_a_stop_during_the_compaction_does_not_report_the_overflow():
    server = Server()
    server.overflow()
    server.begin_compaction()
    server.aborted()

    assert (server.outcome, server.errors) == ("failed", ["Aborted"])


def _user(message_id: str, *texts: str) -> dict[str, Any]:
    parts = [
        {"id": f"{message_id}-{n}", "messageID": message_id, "type": "text", "text": text}
        for n, text in enumerate(texts)
    ]
    return {"info": {"id": message_id, "role": "user"}, "parts": parts}


def _asked_to_compact(message_id: str, **part: Any) -> dict[str, Any]:
    whole = {"id": "part-c", "type": "compaction", "auto": True, "tail_start_id": "m-0", **part}
    return {"info": {"id": message_id, "role": "user"}, "parts": [whole]}


def _reply(message_id: str, parent: str, finish: str | None = None, **info: Any) -> dict[str, Any]:
    fields = {"id": message_id, "role": "assistant", "parentID": parent, "finish": finish}
    return {"info": {**fields, **info}, "parts": []}


def _left_in_a_compaction(**compaction: Any) -> list[dict[str, Any]]:
    """What a server stores of a turn that ended while it compacted for the turn's prompt."""
    return [
        _user("m-1", "first"),
        _reply("m-2", "m-1", "stop"),
        _user("m-3", "the long one"),
        _reply("m-4", "m-3"),
        _asked_to_compact("m-5", **{"overflow": True, **compaction}),
        _reply("m-6", "m-5", summary=True, error={"name": "MessageAbortedError"}),
    ]


def _next_turn(server: Server, *history: dict[str, Any], running: bool = False) -> None:
    """Send ``again`` after a turn that saw a compaction and ended in ``history``.

    ``running`` says that the server has begun a run since.
    """
    server.begin_compaction()
    server.aborted()
    server.history = list(history)
    server.requested.clear()
    server.running = running
    server.bridge.command({"id": "turn-b", "type": "turn", "prompt": "again"})


def _texts(history: list[dict[str, Any]]) -> list[list[str]]:
    return [[part.get("text", "") for part in m["parts"]] for m in history if m["parts"]]


def test_the_next_prompt_joins_the_one_opencode_was_compacting_for():
    """OpenCode would answer the old prompt, or keep it in a history too long to compact."""
    server = Server()
    _next_turn(server, *_left_in_a_compaction())

    assert _texts(server.history) == [["first"], ["the long one", "again"], [""]]
    [request] = server.history[-1]["parts"]
    # What the failed compaction chose to keep would drop the rest of the history.
    assert request == {"id": "part-c", "type": "compaction", "auto": True, "overflow": True}
    assert (server.asked["messageID"], server.asked["parts"]) == ("m-5", [])


def test_a_resumed_session_may_have_been_killed_in_a_compaction(monkeypatch):
    server = Server()
    bridge = server.bridge
    names = BRIDGE["Bridge"].command.__globals__
    child = SimpleNamespace(poll=lambda: None)
    fake = SimpleNamespace(Popen=lambda *_args, **_kwargs: child, DEVNULL=0, PIPE=0)
    monkeypatch.setitem(names, "subprocess", fake)
    answers = {"/global/health": {"healthy": True}, "/session/session-a": {"id": "session-a"}}
    bridge.request = lambda _method, path, **_kwargs: answers[path]
    bridge.config = {"password_env": "P", "username_env": "U", "wrapper": "w"}
    bridge.password = bridge.username = bridge.process_mark = bridge.workdir = ""
    bridge.port = 0
    bridge._port_reservation = SimpleNamespace(close=lambda: None)
    for name in ("_relay_child_output", "_watch_child", "_start_event_stream"):
        setattr(bridge, name, lambda *_args: None)
    monkeypatch.delenv("AGENT_MCP_SERVERS", raising=False)
    bridge.start()

    bridge._turn_id = bridge.child = None
    bridge.request = server._request
    server.history = _left_in_a_compaction()
    bridge.command({"id": "turn-b", "type": "turn", "prompt": "again"})
    assert server.asked["messageID"] == "m-5"


def test_prompts_sent_since_then_are_joined_too():
    """As a chat holds them that got stuck; the server's copy of a prompt is not one more."""
    history = [
        *_left_in_a_compaction(),
        _user("m-7", "a short one"),
        _reply("m-8", "m-7", "stop", summary=True),
        _user("m-9", "the long one"),
        _reply("m-10", "m-9"),
        _asked_to_compact("m-11", overflow=True),
        _reply("m-12", "m-11", "error", summary=True, error=OVERFLOW),
    ]
    server = Server()
    _next_turn(server, *history)

    assert _texts(server.history) == [
        ["first"],
        ["the long one", "a short one", "again"],
        [""],
        [""],
    ]
    assert server.asked["messageID"] == "m-11"


def _stop(server: Server, *history: dict[str, Any]) -> None:
    """Stop the active turn, which leaves ``history``. All up to its last answer is older."""
    server.status("busy")
    server.begin_compaction()
    server.history = list(history)
    answered = [i for i, m in enumerate(history) if BRIDGE["_finished"](m["info"])]
    for message in history[: max(answered, default=-1) + 1]:
        message["info"].setdefault("time", {"created": 0})
    turn_id = server.bridge._turn_id
    server.bridge.command({"id": "stop", "type": "interrupt", "turn_id": turn_id})
    server.aborted()


def test_the_agent_is_told_that_a_joined_prompt_was_stopped():
    """Its sender does not want it done, although the server sends both prompts together."""
    note = BRIDGE["STOPPED_NOTE"]
    server = Server()
    _stop(server, *_left_in_a_compaction())
    server.bridge.command({"id": "turn-b", "type": "turn", "prompt": "again"})
    assert _texts(server.history)[1] == ["the long one", note, "again"]

    # That turn is stopped too.
    stopped = _reply("m-6", "m-5", summary=True, error={"name": "MessageAbortedError"})
    _stop(server, *server.history, stopped)
    server.bridge.command({"id": "turn-c", "type": "turn", "prompt": "more"})
    assert _texts(server.history)[1] == ["the long one", note, "again", note, "more"]


def test_a_stopped_prompt_keeps_its_note_when_it_joins_an_earlier_one():
    note = BRIDGE["STOPPED_NOTE"]
    marked = _user("m-7", "a short one", note)
    marked["parts"][1]["metadata"] = {BRIDGE["STOPPED"]: True}
    copy_of_first = _user("m-9", "the long one", note)
    copy_of_first["parts"][1]["metadata"] = {BRIDGE["STOPPED"]: True}
    first = _left_in_a_compaction()
    first[2]["parts"].append({**marked["parts"][1], "id": "note", "messageID": "m-3"})
    request = _asked_to_compact("m-11", overflow=True)
    server = Server()
    summary = _reply("m-8", "m-7", "stop", summary=True)
    _next_turn(server, *first, marked, summary, copy_of_first, request)

    assert _texts(server.history)[1] == ["the long one", note, "a short one", note, "again"]


def test_a_stopped_prompt_has_its_note_where_the_next_one_is_not_joined():
    """The server sends the stopped prompt and the next one as two messages, or as one."""
    note = BRIDGE["STOPPED_NOTE"]
    for server, history in (
        (Server("kilo"), _left_in_a_compaction()),
        (Server(), _left_in_a_compaction(overflow=False)),
        (Server(), _left_in_a_compaction()[:3]),
    ):
        _stop(server, *history)
        assert _texts(server.history)[1] == ["the long one", note]


def test_a_stop_adds_no_note_behind_an_answer():
    """The turn ended by itself just before the Stop, or the server summarized after it."""
    now = {"created": time.time() * 1000 + 60_000}
    answer = _reply("m-2", "m-1", "stop", time=now)
    request = _asked_to_compact("m-3")
    stopped = _reply("m-4", "m-3", summary=True, error={"name": "MessageAbortedError"})
    made = _reply("m-4", "m-3", "stop", summary=True, time=now)
    for runtime in ("opencode", "kilo"):
        for after in ([], [request, stopped], [request, made]):
            history = copy.deepcopy([_user("m-1", "first"), answer, *after])
            server = Server(runtime)
            _stop(server, *history)
            assert _texts(server.history) == _texts(history)


@pytest.mark.parametrize("synthetic", [True, False], ids=["go on", "repeated"])
def test_what_the_server_asks_again_after_an_answer_gets_the_note(synthetic):
    """The model sees that message behind the summary, and no answer to it."""
    again = _user("m-5", "do this")
    again["parts"][0]["synthetic"] = synthetic
    server = Server()
    now = {"created": time.time() * 1000}
    server.history = [
        _user("m-1", "do this"),
        _reply("m-2", "m-1", "stop"),
        _asked_to_compact("m-3", overflow=True),
        _reply("m-4", "m-3", "stop", summary=True, time=now),
        again,
        _reply("m-6", "m-5", "tool-calls"),
    ]
    server.status("busy")
    interrupt = {"id": "stop", "type": "interrupt", "turn_id": server.bridge._turn_id}
    server.bridge.command(interrupt)
    server.aborted()

    note = BRIDGE["STOPPED_NOTE"]
    texts = _texts(server.history)
    assert (texts[0], texts[-1]) == (["do this"], ["do this", note])
    history = [*server.history, _user("m-9", "next")]
    assert BRIDGE["fork_payload"](history, 1, 2) == {"messageID": "m-9"}


@pytest.mark.parametrize("runtime", ["opencode", "kilo"])
def test_a_stop_behind_a_summary_is_noted_after_the_request_to_go_on(runtime):
    """The summary hides the prompt, and the request would undo a note that comes before it."""
    words = {**_user("m-5", "", "first")["parts"][1], "synthetic": True}
    go_on = _user("m-5", BRIDGE["GO_ON_WORKING"]["text"])
    go_on["parts"] = [{**go_on["parts"][0], "synthetic": True}, words]
    history = [
        _user("m-1", "first"),
        *_tool_steps("m-1"),
        _asked_to_compact("m-3"),
        _reply("m-4", "m-3", "stop", summary=True),
        go_on,
        _reply("m-6", "m-5", "tool-calls"),
    ]
    server = Server(runtime)
    server.history = history
    server.status("busy")
    interrupt = {"id": "stop", "type": "interrupt", "turn_id": server.bridge._turn_id}
    server.bridge.command(interrupt)
    server.aborted()

    note = BRIDGE["STOPPED_NOTE"]
    texts = _texts(server.history)
    assert texts[0] == ["first"]
    assert texts[-1] == [BRIDGE["GO_ON_WORKING"]["text"], "first", note]
    # The request is no turn, with its note or without.
    history = [*server.history, _user("m-9", "next")]
    assert BRIDGE["fork_payload"](history, 1, 2) == {"messageID": "m-9"}


def test_joined_prompts_still_count_as_turns_for_a_fork():
    server = Server()
    _next_turn(server, *_left_in_a_compaction())
    joined = server.history[1]
    history = [
        *server.history,
        _reply("m-6", "m-5", "stop", summary=True),
        {**copy.deepcopy(joined), "info": {"id": "m-7", "role": "user"}},
        _reply("m-8", "m-7", "stop"),
        _user("m-9", "the fourth turn"),
    ]

    assert BRIDGE["fork_payload"](history, 3) == {"messageID": "m-9"}


def _too_long_a_prompt(text: str, lead: list[int] | None = None) -> list[dict[str, Any]]:
    """A chat whose only message did not fit, nor did its summary."""
    prompt = _user("m-3", text)
    if lead is not None:
        prompt["parts"][0]["metadata"] = {BRIDGE["LEAD"]: lead}
    request = _asked_to_compact("m-5", overflow=True)
    return [prompt, request, _reply("m-6", "m-5", "error", summary=True, error=OVERFLOW)]


def test_a_prompt_too_long_by_itself_keeps_the_owners_first_and_last_words():
    notes, files = "n" * 20_000, '- "/uploads/data.csv"\n\n'
    words = "Please sort this." + "x" * 900_000 + "By date, newest first."
    server = Server()
    _next_turn(server, *_too_long_a_prompt(notes + files + words, [len(notes), len(files)]))

    [[text]] = _texts(server.history)
    assert text.startswith(notes + files + "Please sort this.")
    assert text.endswith("By date, newest first.")
    assert "characters were left out here" in text
    assert len(text) < len(notes) + 9_000
    [part] = server.history[0]["parts"]
    assert part["metadata"] == {BRIDGE["LEAD"]: [len(notes), len(files)]}
    assert "its beginning and its end" in server.errors[-1]
    assert server.asked["parts"] == [{"type": "text", "text": "again"}]


def test_the_platforms_notes_are_cut_when_they_are_the_long_part():
    notes, files, words = "n" * 900_000, '- "/uploads/data.csv"\n\n', "Please sort this. " * 700
    server = Server()
    _next_turn(server, *_too_long_a_prompt(notes + files + words, [len(notes), len(files)]))

    [[text]] = _texts(server.history)
    assert text.endswith("n" + files + words)
    assert len(text) < len(files + words) + 9_000
    assert "a part of the notes" in server.errors[-1]


def test_a_long_prompt_without_a_known_border_keeps_both_ends():
    server = Server()
    _next_turn(server, *_too_long_a_prompt("first " + "x" * 900_000 + " last"))

    [[text]] = _texts(server.history)
    assert (text[:6], text[-5:]) == ("first ", " last")


def _tool_steps(parent: str) -> list[dict[str, Any]]:
    return [_reply(f"{parent}-step-{n}", parent, "tool-calls") for n in range(2)]


def _stopped_in(request: str) -> dict[str, Any]:
    return _reply("m-s", request, summary=True, error={"name": "MessageAbortedError"})


def _compacted_twice() -> list[dict[str, Any]]:
    """The first compaction finished, then tool work filled the window again."""
    long = "a prompt that fits " * 1000
    return [
        _user("m-1", "first"),
        _reply("m-2", "m-1", "stop"),
        _user("m-3", long),
        _reply("m-4", "m-3"),
        _asked_to_compact("m-5", overflow=True, tail_start_id="m-1"),
        _reply("m-6", "m-5", "stop", summary=True),
        _user("m-7", long),
        *_tool_steps("m-7"),
        _asked_to_compact("m-9", overflow=True),
        _stopped_in("m-9"),
    ]


def test_a_prompt_that_fits_is_kept_whole_after_a_finished_compaction():
    server = Server()
    history = _compacted_twice()
    long = _texts(history)[1]
    _next_turn(server, *history)

    assert _texts(server.history) == [["first"], long, [""], [*long, "again"], [""]]
    assert server.asked["messageID"] == "m-9"
    assert "does not fit" not in str(server.errors)


def _repeated_behind_a_summary(prompt: str, original: str) -> list[dict[str, Any]]:
    """The server compacted for ``original``, wrote ``prompt`` again, and failed on it."""
    return [
        _asked_to_compact(f"{original}-c", overflow=True),
        _reply(f"{original}-s", f"{original}-c", "stop", summary=True),
        _user(f"{original}-r", prompt),
        _reply(f"{original}-e", f"{original}-r", None, error={"name": "APIError"}),
    ]


def _sends(prompt: str, *ends: str) -> list[dict[str, Any]]:
    """The owner's first message, and then ``prompt`` once for each way that its turn ended."""
    history = [_user("m-0", "first"), _reply("m-0a", "m-0", "stop")]
    for n, end in enumerate(ends, 1):
        history.append(_user(f"m-{n}", prompt))
        if end == "answered":
            history.append(_reply(f"m-{n}a", f"m-{n}", "stop"))
        elif end == "failed after a step":
            history.append(_reply(f"m-{n}a", f"m-{n}", "tool-calls"))
            history.append(_reply(f"m-{n}b", f"m-{n}", error={"name": "APIError"}))
        elif end == "failed":
            history.append(_reply(f"m-{n}a", f"m-{n}", error={"name": "APIError"}))
        elif end == "compacted":
            history += _repeated_behind_a_summary(prompt, f"m-{n}")
        else:
            history += [_asked_to_compact(f"m-{n}-c", overflow=True), _stopped_in(f"m-{n}-c")]
    return history


def _forks_of_a_text_sent_again(ends: tuple[str, ...]) -> tuple[Any, ...]:
    """Whether the next prompt changed the history, what it sent, and where each turn is forked."""
    server = Server()
    sent = _sends("the same prompt", *ends)
    _next_turn(server, *sent)
    history = [*sent, _user("m-x", "again"), _reply("m-xa", "m-x", "stop")]
    forks = [BRIDGE["fork_payload"](history, n) for n in range(1, len(ends) + 3)]
    try:
        forks.append(BRIDGE["fork_payload"](history, len(ends) + 3))
    except BRIDGE["BridgeError"]:
        forks.append("refused")
    return server.history == sent, server.asked["parts"], forks


def test_a_text_sent_again_stays_a_turn_of_its_own():
    """The owner may send the same text again, and only the server's repetition is no turn."""
    chats = [
        ("compacted",),
        ("failed", "compacted"),
        ("failed after a step", "compacted"),
        ("answered", "compacted"),
        ("failed", "failed", "compacted"),
        ("answered", "failed", "compacted"),
        ("compacted", "compacted"),
        ("failed", "compacted", "compacted"),
    ]
    expected = {}
    for ends in chats:
        next_prompts = [*(f"m-{n}" for n in range(1, len(ends) + 1)), "m-x"]
        forks = [*({"messageID": each} for each in next_prompts), {}, "refused"]
        expected[ends] = (True, [{"type": "text", "text": "again"}], forks)

    assert {ends: _forks_of_a_text_sent_again(ends) for ends in chats} == expected


def test_a_text_sent_again_is_counted_when_the_next_prompt_joins_it():
    """All prompts since the last answer or summary become one message, and still count."""
    chats = [
        ("failed", "stopped"),
        ("failed", "failed", "stopped"),
        ("answered", "failed", "stopped"),
        ("compacted", "stopped"),
    ]
    forks = {}
    for ends in chats:
        server = Server()
        _next_turn(server, *_sends("the same prompt", *ends))
        history = [*server.history, _reply("m-s", server.asked["messageID"], "stop", summary=True)]
        joined = next(m for m in history if m["parts"] and m["parts"][-1].get("text") == "again")
        copy = {**joined, "info": {**joined["info"], "id": "m-r"}}
        history += [copy, _reply("m-ra", "m-r", "stop"), _user("m-y", "last")]
        # The first message, the same text once for each end, "again" and "last".
        turns = len(ends) + 3
        forks[ends] = [BRIDGE["fork_payload"](history, n) for n in (turns, turns - 1, 1)]

    assert forks == {ends: [{}, {"messageID": "m-y"}, {"messageID": "m-1"}] for ends in chats}


def test_a_prompt_that_joined_the_servers_copy_counts_once_for_a_fork():
    server = Server()
    _next_turn(server, *_compacted_twice())
    history = [*server.history, _reply("m-x", "m-9", "stop", summary=True), _user("m-y", "4th")]

    # The turns are: first, the long one, again.
    assert BRIDGE["fork_payload"](history, 3) == {"messageID": "m-y"}


def test_the_first_prompt_and_its_tool_steps_are_kept_whole():
    """Nothing comes before the prompt, so the server compacts it with the steps it led to."""
    long = "a prompt that fits " * 1000
    server = Server()
    kept = [_user("m-1", long), *_tool_steps("m-1")]
    _next_turn(server, *kept, _asked_to_compact("m-5", overflow=True), _stopped_in("m-5"))

    assert server.history == kept
    assert server.asked["parts"] == [{"type": "text", "text": "again"}]
    assert "does not fit" not in str(server.errors)


def test_the_agents_steps_are_left_out_before_the_prompt_is():
    long = "a prompt that fits " * 1000
    server = Server()
    failed = _reply("m-6", "m-5", "error", summary=True, error=OVERFLOW)
    request = _asked_to_compact("m-5", overflow=True)
    _next_turn(server, _user("m-1", long), *_tool_steps("m-1"), request, failed)

    assert server.history == [_user("m-1", long)]
    assert "no longer sees it" in server.errors[-1]


def test_a_prompt_that_joined_the_servers_request_to_go_on_counts_as_one_turn():
    go_on = _user("m-4", "Continue if you have next steps")
    go_on["parts"][0]["synthetic"] = True
    server = Server()
    _next_turn(
        server,
        _user("m-0", "first"),
        *_tool_steps("m-0"),
        _asked_to_compact("m-2", overflow=True, tail_start_id="m-0"),
        _reply("m-3", "m-2", "stop", summary=True),
        go_on,
        *_tool_steps("m-4"),
        _asked_to_compact("m-9", overflow=True),
        _stopped_in("m-9"),
    )

    assert _texts(server.history)[-2] == ["Continue if you have next steps", "again"]
    assert BRIDGE["fork_payload"]([*server.history, _user("m-y", "3rd")], 2) == {"messageID": "m-y"}


def test_a_joined_prompt_is_not_sent_again_when_the_rest_of_the_repair_fails(capsys):
    server = Server()
    request = server.bridge.request

    def refuse(method: str, path: str, *args: Any, **kwargs: Any) -> Any:
        if method in {"DELETE", "PATCH"}:
            raise BRIDGE["BridgeError"](f"{method} {path} returned 500")
        return request(method, path, *args, **kwargs)

    server.bridge.request = refuse
    _next_turn(server, *_left_in_a_compaction())

    assert _texts(server.history)[1] == ["the long one", "again"]
    assert (server.asked["messageID"], server.asked["parts"]) == ("m-5", [])
    assert "unfinished compaction" in capsys.readouterr().err


_STEP = {"type": "step-start"}
_EMPTY = {"type": "text", "text": ""}
_THOUGHT = {"type": "reasoning", "text": "hmm"}


def _cut(*parts: dict[str, Any], **info: Any) -> dict[str, Any]:
    return {**_reply("m-4", "m-3", **info), "parts": list(parts)}


def test_an_answer_cut_off_by_a_kill_before_it_had_a_text_is_removed():
    """The server sent it as an empty answer, and some providers then refuse every request."""
    history = [_user("m-1", "first"), _reply("m-2", "m-1", "stop"), _user("m-3", "second")]
    cut = {
        "nothing": (_STEP, _EMPTY),
        "a thought": (_STEP, _THOUGHT),
        "a thought and nothing": (_STEP, _THOUGHT, _EMPTY),
    }
    found = {}
    for runtime, (name, held) in itertools.product(("opencode", "kilo"), cut.items()):
        server = Server(runtime)
        _next_turn(server, *history, _cut(*held))
        found[runtime, name] = (server.history, server.asked["parts"])

    assert found == dict.fromkeys(found, (history, [{"type": "text", "text": "again"}]))


def test_other_answers_are_kept_after_a_kill():
    answers = {
        "text": _cut(_STEP, {"type": "text", "text": "half of it"}),
        "call": _cut(_STEP, _EMPTY, {"type": "tool", "state": {"status": "running"}}),
        "finished": _cut(_STEP, _THOUGHT, finish="stop"),
        "stopped": _cut(_STEP, _THOUGHT, error={"name": "MessageAbortedError"}),
    }
    before = [_user("m-1", "first"), _reply("m-2", "m-1", "stop"), _user("m-3", "second")]
    removed = []
    for runtime, (name, answer) in itertools.product(("opencode", "kilo"), answers.items()):
        server = Server(runtime)
        _next_turn(server, *before, answer)
        if server.history != [*before, answer]:
            removed.append((runtime, name))

    assert removed == []


def _refuses_to_remove(server: Server, message_id: str) -> None:
    request = server.bridge.request

    def refuse(method: str, path: str, *args: Any, **kwargs: Any) -> Any:
        if method == "DELETE" and path.endswith(f"/{message_id}"):
            raise BRIDGE["BridgeError"](f"{method} {path} returned 500")
        return request(method, path, *args, **kwargs)

    server.bridge.request = refuse


@pytest.mark.parametrize("running", [True, False], ids=["a run goes on", "removal fails"])
def test_an_empty_answer_that_had_to_stay_is_removed_before_the_next_prompt(running, monkeypatch):
    """A run that goes on may still be writing it."""
    monkeypatch.setitem(BRIDGE["Bridge"].command.__globals__, "REST_TIMEOUT_S", 0)
    history = [_user("m-1", "first"), _reply("m-2", "m-1", "stop"), _user("m-3", "second")]
    server = Server()
    answering = server.bridge.request
    if not running:
        _refuses_to_remove(server, "m-4")
    _next_turn(server, *history, _cut(_STEP, _THOUGHT), running=running)
    assert server.history == [*history, _cut(_STEP, _THOUGHT)]
    assert server.asked["parts"][0]["text"] == "again"
    assert server.bridge._compaction_open

    server.running, server.bridge.request = False, answering
    server.status("busy")
    server.aborted()
    server.bridge.command({"id": "turn-c", "type": "turn", "prompt": "once more"})
    assert server.history == history
    assert not server.bridge._compaction_open


def test_an_empty_answer_that_cannot_be_removed_does_not_hold_up_the_repair():
    server = Server()
    _refuses_to_remove(server, "m-4")
    history = _left_in_a_compaction()
    history[3]["parts"] = [_STEP, _EMPTY]
    _next_turn(server, *history)

    assert _texts(server.history)[1] == ["the long one", "again"]
    assert server.asked["messageID"] == "m-5"
    assert server.bridge._compaction_open


def test_a_message_with_only_kilos_snapshot_notice_is_removed():
    """Left by a kill, it makes Kilo refuse every later request."""
    notice = _reply("m-2", "m-1")
    mark = {"kilocode.lifecycle": "transient"}
    notice["parts"] = [{"type": "text", "text": "Initializing snapshot…", "metadata": mark}]
    working = _reply("m-4", "m-3")
    working["parts"] = [*notice["parts"], {"type": "text", "text": "words"}]
    history = [_user("m-1", "first"), notice, _user("m-3", "second"), working]
    server = Server("kilo")
    _next_turn(server, *history)

    assert server.history == [history[0], *history[2:]]
    assert server.asked["parts"] == [{"type": "text", "text": "again"}]


def test_the_prompt_carries_where_the_owners_words_begin(tmp_path):
    server = Server()
    server.bridge._turn_id = None
    process, _, _ = _bridge_turn(tmp_path, OpencodeRuntime, prompt_lead=(3, 2))
    server.bridge.command(json.loads(process.sent[-1]))

    assert server.asked["parts"][0]["metadata"] == {BRIDGE["LEAD"]: [3, 2]}


@pytest.mark.parametrize(
    ("runtime", "compaction"), [("kilo", {}), ("opencode", {"overflow": False})]
)
def test_only_the_request_is_removed_where_the_conversation_can_be_compacted_whole(
    runtime, compaction
):
    server = Server(runtime)
    _next_turn(server, *_left_in_a_compaction(**compaction))

    assert _texts(server.history) == [["first"], ["the long one"]]
    assert server.asked["parts"] == [{"type": "text", "text": "again"}]


@pytest.mark.parametrize(
    "after",
    [
        [_reply("m-6", "m-5", "stop", summary=True)],
        [
            _reply("m-6", "m-5", summary=True, error={}),
            _user("m-7", "x"),
            _reply("m-8", "", "stop"),
        ],
    ],
    ids=["finished", "answered since"],
)
def test_a_history_that_does_not_end_in_a_compaction_is_left_alone(after):
    history = [*_left_in_a_compaction()[:-1], *after]
    server = Server()
    _next_turn(server, *history)

    assert server.history == history
    assert server.requested == ["POST prompt_async"]


def test_the_prompt_is_sent_when_the_history_cannot_be_mended(capsys):
    server = Server()
    request = server.bridge.request

    def refuse(method: str, path: str, *args: Any, **kwargs: Any) -> Any:
        if method == "DELETE" or path.endswith("/message"):
            raise BRIDGE["BridgeError"](f"{method} {path} returned 500")
        return request(method, path, *args, **kwargs)

    server.bridge.request = refuse
    _next_turn(server, *_left_in_a_compaction())

    assert server.asked["parts"] == [{"type": "text", "text": "again"}]
    assert "unfinished compaction" in capsys.readouterr().err


def test_an_idle_status_of_a_failed_summary_piece_does_not_end_the_turn():
    """Kilo reports idle for each failed piece while the turn, or the next one, goes on."""
    server = Server("kilo")
    server.begin_compaction()
    refused = {"name": "APIError", "data": {"message": "no credit"}}
    server.running = True
    for _ in range(3):
        server.event("session.error", error=refused)
        server.status("idle")
    assert (server.outcome, server.errors) == (None, ["no credit"])
    server.running = False
    server.status("idle")
    assert server.outcome == "failed"

    server.start("turn-b")
    server.running = True
    server.status("idle")
    assert server.bridge._turn_id == "turn-b"
    server.answer()
    server.running = False
    server.status("idle")
    assert server.outcome == "completed"


def test_a_turn_without_compaction_errors_ends_at_its_idle_status():
    server = Server()
    server.answer()
    server.status("idle")

    assert (server.outcome, server.probes) == ("completed", 0)


def test_a_turn_that_ends_on_the_summary_is_not_completed():
    server = Server()
    server.compact()
    server.status("idle")

    assert server.outcome == "failed"
    assert "without an answer" in server.diagnostics[0]["detail"]


def test_a_turn_ends_at_the_third_overflow_without_an_answer():
    server = Server()
    server.overflow()
    server.compact()
    server.overflow()
    server.compact()
    assert "POST abort" not in server.requested
    server.overflow()
    assert server.requested[-1] == "POST abort"
    server.begin_compaction()
    server.aborted()

    assert (server.outcome, server.errors) == ("failed", [])
    [diagnostic] = server.diagnostics
    assert diagnostic["cause"] == "model"
    assert "context window is too small" in diagnostic["detail"]
    assert TOO_LONG in diagnostic["detail"]

    server.start("turn-b")
    server.answer()
    server.status("idle")
    assert server.outcome == "completed"


def test_finished_answers_between_overflows_keep_the_turn_going():
    server = Server()
    for _ in range(5):
        server.overflow()
        server.compact()
        server.answer("tool-calls")
    server.answer()
    server.status("idle")

    assert (server.outcome, server.diagnostics) == ("completed", [])


def test_overflows_of_the_compaction_itself_do_not_end_the_turn():
    """Kilo summarizes in smaller and smaller pieces, each a request of its own."""
    server = Server()
    server.overflow()
    server.begin_compaction()
    for piece in range(4):
        server.message(f"m-piece-{piece}", summary=True, mode="compaction")
        server.event("session.error", error=OVERFLOW)
    server.compact()
    server.answer()
    server.status("idle")

    assert (server.outcome, server.errors, server.diagnostics) == ("completed", [], [])


def _part(turn_id: str, message_id: str, text: str, kind: str = "text") -> dict[str, Any]:
    part = {"id": f"p-{message_id}-{kind}", "messageID": message_id, "type": kind, "text": text}
    return _event(turn_id, "message.part.updated", {"part": {**part, "time": {"end": 2}}})


def _message(turn_id: str, message_id: str, **info: Any) -> dict[str, Any]:
    fields = {"id": message_id, "role": "assistant", **info}
    return _event(turn_id, "message.updated", {"info": fields})


def _of(events: list[Any], kind: str) -> list[dict[str, Any]]:
    return [event.payload for event in events if event.event_type == kind]


def test_a_compaction_is_reported_and_its_summary_is_not_the_agents_words(tmp_path):
    process, turn, turn_id = _bridge_turn(tmp_path, KiloRuntime)
    compaction = {"id": "p-c", "messageID": "u-2", "type": "compaction", "auto": True}
    process.feed = _turn_lines(
        _event(turn_id, "message.part.updated", {"part": {**compaction, "overflow": True}}),
        _message(turn_id, "m-summary", summary=True, mode="compaction"),
        # Kilo's piece of a long chat, removed once the whole summary is written.
        _message(turn_id, "m-piece", summary=True, mode="compaction"),
        _part(turn_id, "m-piece", "notes on a piece"),
        _event(turn_id, "message.removed", {"messageID": "m-piece"}),
        _part(turn_id, "m-summary", "what to note down", "reasoning"),
        _part(turn_id, "m-summary", "## Goal: the CLI's notes to itself"),
        _event(turn_id, "session.compacted", {}),
        _message(turn_id, "m-answer", mode="build"),
        _part(turn_id, "m-answer", "the answer"),
        {"bridge": "settled", "turn_id": turn_id, "status": "completed"},
    )
    events = list(turn.iter_events())

    assert [message["text"] for message in _of(events, "message")] == ["the answer"]
    assert _of(events, "thinking") == []
    previews = [p for p in _of(events, "raw") if p.get("protocol") == "reply-preview"]
    assert {preview["preview_id"] for preview in previews} == {"p-m-answer-text"}
    summary = "## Goal: the CLI's notes to itself"
    assert [p for p in _of(events, "lifecycle") if p["phase"] == "compact_boundary"] == [
        {
            "phase": "compact_boundary",
            "compaction": {"trigger": "overflow"},
            "completed": True,
            "summary_text": summary,
            "summary_chars": len(summary),
        }
    ]
    assert turn.wait().final_output == "the answer"


def test_the_summary_of_a_compaction_that_failed_is_not_the_agents_words(tmp_path):
    process, turn, turn_id = _bridge_turn(tmp_path, OpencodeRuntime)
    process.feed = _turn_lines(
        _message(turn_id, "m-summary", summary=True, mode="compaction"),
        _part(turn_id, "m-summary", "half of the CLI's notes"),
        _event(turn_id, "session.error", {"error": {"data": {"message": "no credit"}}}),
        {"bridge": "settled", "turn_id": turn_id, "status": "failed"},
    )
    events = list(turn.iter_events())

    assert _of(events, "message") == []
    assert [error["text"] for error in _of(events, "error")] == ["no credit"]


def test_a_turn_the_bridge_ends_for_the_model_does_not_blame_the_agents_server(tmp_path):
    process, turn, turn_id = _bridge_turn(tmp_path, OpencodeRuntime)
    reason = "The model's context window is too small for this chat."
    process.feed = _turn_lines(
        {"bridge": "diagnostic", "turn_id": turn_id, "detail": reason, "cause": "model"},
        {"bridge": "settled", "turn_id": turn_id, "status": "failed"},
    )

    assert [error["text"] for error in _of(list(turn.iter_events()), "error")] == [reason]


def test_a_repeated_model_request_is_shown_with_reason_number_and_wait(tmp_path, monkeypatch):
    monkeypatch.setattr(parts, "time", SimpleNamespace(time=lambda: 1_800_000_000.0))
    process, turn, turn_id = _bridge_turn(tmp_path, KiloRuntime)
    statuses = [
        {"type": "retry", "attempt": 2, "message": "Overloaded", "next": 1_800_000_004_000},
        {"type": "retry", "attempt": 3, "message": "Overloaded", "next": 1_799_999_999_000},
        {"type": "offline", "requestID": "que_1", "message": "Cannot connect"},
        {"type": "retry", "attempt": 0, "message": "Reconnected", "next": 1_800_000_000_000},
        {"type": "busy"},
    ]
    process.feed = _turn_lines(
        *(_event(turn_id, "session.status", {"status": status}) for status in statuses),
        {"bridge": "settled", "turn_id": turn_id, "status": "completed"},
    )
    lifecycle = _of(list(turn.iter_events()), "lifecycle")

    assert [row for row in lifecycle if row["phase"] == "api_retry"] == [
        {"phase": "api_retry", "attempt": 2, "retry_delay_ms": 4000, "message": "Overloaded"},
        {"phase": "api_retry", "attempt": 3, "retry_delay_ms": 0, "message": "Overloaded"},
        {"phase": "api_retry", "message": "Cannot connect"},
    ]


def _step(turn_id: str, message_id: str, reason: str, output: int = 10) -> dict[str, Any]:
    tokens = {"input": output, "output": output, "reasoning": 0}
    part = {"id": f"p-{message_id}-step", "messageID": message_id, "type": "step-finish"}
    part.update(reason=reason, tokens=tokens)
    return _event(turn_id, "message.part.updated", {"part": part})


OUTPUT_LIMIT = "stopped: the answer reached the model's output limit."
BROKE_OFF = "stopped: the model provider's response ended before the answer was complete."


@pytest.mark.parametrize(
    ("runtime", "reason", "output", "told"),
    [
        (OpencodeRuntime, "length", 10, f"OpenCode {OUTPUT_LIMIT}"),
        (KiloRuntime, "length", 10, f"Kilo {OUTPUT_LIMIT}"),
        # A stream that broke off has no finish reason and no token counts.
        (OpencodeRuntime, "unknown", 0, f"OpenCode {BROKE_OFF}"),
        (KiloRuntime, "other", 0, f"Kilo {BROKE_OFF}"),
    ],
)
def test_an_answer_that_was_cut_off_fails_the_turn_with_the_reason(
    tmp_path, runtime, reason, output, told
):
    process, turn, turn_id = _bridge_turn(tmp_path, runtime)
    process.feed = _turn_lines(
        _message(turn_id, "m-1"),
        _part(turn_id, "m-1", "half an ans"),
        _step(turn_id, "m-1", reason, output),
        {"bridge": "settled", "turn_id": turn_id, "status": "completed"},
    )
    events = list(turn.iter_events())

    assert [message["text"] for message in _of(events, "message")] == ["half an ans"]
    assert [error["text"] for error in _of(events, "error")] == [told]
    assert turn.wait().status == "failed"


def test_kilos_own_notice_of_the_output_limit_is_not_the_agents_words(tmp_path):
    process, turn, turn_id = _bridge_turn(tmp_path, KiloRuntime)
    notice = {"id": "p-n", "messageID": "m-1", "type": "text", "text": "hit its output limit"}
    process.feed = _turn_lines(
        _message(turn_id, "m-1"),
        _part(turn_id, "m-1", "half an ans"),
        _step(turn_id, "m-1", "length"),
        _event(turn_id, "message.part.updated", {"part": {**notice, "ignored": True}}),
        {"bridge": "settled", "turn_id": turn_id, "status": "completed"},
    )
    events = list(turn.iter_events())

    assert [message["text"] for message in _of(events, "message")] == ["half an ans"]
    assert [error["text"] for error in _of(events, "error")] == [f"Kilo {OUTPUT_LIMIT}"]


@pytest.mark.parametrize("last", ["stop", "unknown", "other"])
def test_only_the_last_answer_of_a_turn_can_be_cut_off(tmp_path, last):
    """The CLIs go on by themselves after a cut tool call. A finish reason they do not
    know is ``unknown`` or ``other`` too, but the response then has token counts."""
    process, turn, turn_id = _bridge_turn(tmp_path, OpencodeRuntime)
    process.feed = _turn_lines(
        _message(turn_id, "m-1"),
        _step(turn_id, "m-1", "length"),
        _message(turn_id, "m-2"),
        _part(turn_id, "m-2", "the answer"),
        _step(turn_id, "m-2", last),
        _message(turn_id, "m-summary", summary=True, mode="compaction"),
        _step(turn_id, "m-summary", "length"),
        {"bridge": "settled", "turn_id": turn_id, "status": "completed"},
    )

    assert _of(list(turn.iter_events()), "error") == []
    assert turn.wait().status == "completed"


@pytest.mark.parametrize(
    "tokens", [{"reasoning": 5}, {"cache": {"read": 5, "write": 0}}, {"cache": {"write": 5}}]
)
def test_any_token_count_shows_that_the_response_came_to_its_end(tmp_path, tokens):
    process, turn, turn_id = _bridge_turn(tmp_path, KiloRuntime)
    step = _step(turn_id, "m-1", "other", 0)
    step["event"]["properties"]["part"]["tokens"].update(tokens)
    process.feed = _turn_lines(
        _message(turn_id, "m-1"),
        _part(turn_id, "m-1", "the answer"),
        step,
        {"bridge": "settled", "turn_id": turn_id, "status": "completed"},
    )

    assert _of(list(turn.iter_events()), "error") == []
    assert turn.wait().status == "completed"


def test_a_stopped_turn_is_not_reported_as_cut_off(tmp_path):
    process, turn, turn_id = _bridge_turn(tmp_path, OpencodeRuntime)
    process.feed = _turn_lines(
        _message(turn_id, "m-1"),
        _step(turn_id, "m-1", "unknown", 0),
        _event(turn_id, "session.error", {"error": {"data": {"message": "Aborted"}}}),
        {"bridge": "settled", "turn_id": turn_id, "status": "failed"},
    )

    assert [error["text"] for error in _of(list(turn.iter_events()), "error")] == ["Aborted"]
