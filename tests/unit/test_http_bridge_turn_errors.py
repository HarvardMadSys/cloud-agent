"""What OpenCode and Kilo do after a model error, and how their turn ends then.

The event orders are those of the pinned servers (OpenCode 1.18.9, Kilo 7.4.17).
"""

from __future__ import annotations

import json
import runpy
import threading
from pathlib import Path
from typing import Any

import pytest
from tests.unit.test_live_sessions import _turn_lines
from tests.unit.test_runtime_context_events import _bridge_turn, _event

from cloud_agent_host.runtimes import KiloRuntime, OpencodeRuntime

BRIDGE = runpy.run_path(
    str(Path(__file__).resolve().parents[2] / "deploy/sandbox/http-agent-live-bridge")
)
BOTH = pytest.mark.parametrize("runtime", [OpencodeRuntime, KiloRuntime])
TOO_LONG = "This model's maximum context length is 128000 tokens."
OVERFLOW = {"name": "ContextOverflowError", "data": {"message": TOO_LONG}}


class Server:
    """The bridge with a turn admitted, fed the events its server would send."""

    def __init__(self) -> None:
        bridge = object.__new__(BRIDGE["Bridge"])
        bridge.runtime = "opencode"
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
        #: How many removals the server refuses as busy.
        self.refusals = 0
        bridge.emit = self.emitted.append
        self.bridge = bridge
        self.start("turn-a")

    def _request(self, method: str, path: str, *_args: Any, **_kwargs: Any) -> None:
        name = path.rsplit("/", 1)[1]
        if method == "DELETE" and self.refusals:
            self.refusals -= 1
            raise BRIDGE["BridgeError"](f"DELETE {path} returned 400: busy")
        self.requested.append(name if method == "POST" else f"{method} {name}")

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


def test_a_compaction_the_turn_ended_in_is_removed():
    """The server would finish it in the next turn, and then answer this turn's prompt again."""
    server = Server()
    server.refusals = 2
    server.overflow()
    server.begin_compaction()
    server.message("m-piece", summary=True, mode="compaction")
    server.event("message.removed", messageID="m-piece")
    server.aborted()

    assert server.outcome == "failed"
    assert server.requested[1:] == ["DELETE m-summary", "DELETE m-compact"]


def test_a_turn_ends_when_the_unfinished_compaction_cannot_be_removed(monkeypatch, capsys):
    monkeypatch.setitem(BRIDGE["Bridge"].command.__globals__, "REMOVE_TIMEOUT_S", 0.0)
    server = Server()
    server.refusals = 100
    server.begin_compaction()
    server.aborted()

    assert server.outcome == "failed"
    assert "returned 400: busy" in capsys.readouterr().err


def test_a_finished_compaction_is_kept():
    server = Server()
    server.overflow()
    server.compact()
    server.aborted()

    assert server.requested == ["prompt_async"]


def test_a_turn_ends_at_the_third_overflow_without_an_answer():
    server = Server()
    server.overflow()
    server.compact()
    server.overflow()
    server.compact()
    assert "abort" not in server.requested
    server.overflow()
    assert server.requested[-1] == "abort"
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


@BOTH
def test_a_compaction_is_reported_and_its_summary_is_not_the_agents_words(tmp_path, runtime):
    process, turn, turn_id = _bridge_turn(tmp_path, runtime)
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
