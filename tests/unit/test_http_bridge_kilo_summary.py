"""What Kilo is sent when the bridge has it summarize a chat that does not fit the window.

``Kilo`` does what the pinned server does with ``/summarize`` and with a new prompt. In a
compaction that repeats the prompt by itself, Kilo 7.4.17 replaced a long one by a summary.
"""

from __future__ import annotations

import copy
import itertools
from typing import Any

import pytest
from tests.unit.test_http_bridge_turn_errors import BRIDGE, Server
from tests.unit.test_http_bridge_unnamed_refusals import _WORDS, REFUSAL
from tests.unit.test_http_bridge_window import BRIDGE_NAMES, WORK, _by_hand

__all__ = ["_by_hand"]

_COUNT = BRIDGE["fork_payload"]


class Kilo(Server):
    """A Kilo session whose last answer used ``used`` tokens."""

    def __init__(self, used: int = 60_000, **info: Any) -> None:
        self.ids = (f"m-{number:02}" for number in itertools.count())
        #: How many requests to store a message fail.
        self.failures = 0
        super().__init__("kilo")
        self.history.clear()
        self.answer()
        self.status("idle")
        #: Whether a summary is refused, whether the owner stops the turn during one, and
        #: where that begins which stays behind it.
        self.refusing = False
        self.stops = False
        self.kept_from: str | None = None
        self.summaries = 0
        tokens = {"input": used - 30, "output": 10, "cache": {"read": 15, "write": 5}}
        self.add("user", [{"type": "text", "text": "earlier"}])
        self.add("assistant", [], finish="stop", tokens=tokens, **info)
        self.add("assistant", [], error={"name": "MessageAbortedError"})

    def add(self, role: str, parts: list[dict[str, Any]], **info: Any) -> dict[str, Any]:
        message_id = next(self.ids)
        owned = {"messageID": message_id, "sessionID": "session-a"}
        parts = [{**part, "id": f"p-{message_id}-{at}", **owned} for at, part in enumerate(parts)]
        message = {"info": {"id": message_id, "role": role, **info}, "parts": parts}
        self.history.append(message)
        return message

    def _request(self, method: str, path: str, payload: Any = None, *, timeout: float = 30) -> Any:
        if method == "POST" and path.endswith("/message"):
            if self.failures:
                self.failures -= 1
                raise BRIDGE["BridgeError"](f"POST {path} returned 500: an abort")
            return copy.deepcopy(self.add("user", payload["parts"]))
        if method == "POST" and path.endswith("/summarize"):
            assert "auto" not in payload
            return self._summarize()
        if method == "POST" and path.endswith("/prompt_async"):
            self.add("user", payload["parts"])
        return super()._request(method, path, payload, timeout=timeout)

    def _summarize(self) -> bool:
        self.summaries += 1
        part = {"type": "compaction", "auto": False}
        if self.kept_from is not None:
            part["tail_start_id"] = self.kept_from
        request = self.add("user", [part])
        self.status("busy")
        self.event("message.part.updated", part={**request["parts"][0], "sessionID": "session-a"})
        summary = self.add("assistant", [], summary=True, parentID=request["info"]["id"])["info"]
        self.message(summary["id"], summary=True)
        if self.stops:
            self.bridge._errors.stopped = True
            summary["error"] = {"name": "MessageAbortedError", "data": {"message": "Aborted"}}
            self.event("session.error", error=summary["error"])
        elif self.refusing:
            summary["error"] = REFUSAL
            self.event("session.error", error=REFUSAL)
        else:
            summary["finish"] = "stop"
            self.event("session.compacted")
        self.status("idle")
        return True

    def send(self, *steps: str) -> dict[str, Any]:
        """Send a prompt that is refused, after ``steps`` of the agent."""
        self.bridge.command({"id": "turn-b", "type": "turn", "prompt": "hello"})
        [prompt] = [m for m in self.history if _texts(m) == ["hello"]]
        self.status("busy")
        for step in steps:
            self.message(self.add("assistant", [], finish=step)["info"]["id"], finish=step)
        self.refuse()
        return prompt

    def refuse(self) -> None:
        self.message(self.add("assistant", [], error=REFUSAL)["info"]["id"])
        self.event("session.error", error=REFUSAL)
        self.status("idle")

    def work(self) -> None:
        self.asked = {}
        WORK.pop()()

    @property
    def carried(self) -> list[list[str]]:
        """The owner's and the server's words that the next request holds."""
        carried = BRIDGE["carried_messages"](self.history)
        return [_texts(m) for m in carried if m["info"]["role"] == "user" and _texts(m)]


def _texts(message: dict[str, Any]) -> list[str]:
    return [part["text"] for part in message["parts"] if part["type"] == "text"]


def test_a_refused_message_is_sent_again_as_it_was_written() -> None:
    server = Kilo()
    prompt = server.send()
    server.work()

    # It is behind the summary, once, and the refused answer is gone.
    assert prompt not in server.history
    assert server.carried == [["hello"]]
    assert not any(m["info"].get("error") == REFUSAL for m in server.history)
    # Of its settings too: Kilo must not ask the owner about snapshots.
    assert server.asked["snapshotInitialization"] == "wait"
    assert set(server.asked["tools"]) == set(BRIDGE["KILO_INTERFACE_TOOLS"])
    assert _COUNT(server.history, 2, 2) == {}
    [part] = [
        line["event"]["properties"]["part"]
        for line in server.emitted
        if line["bridge"] == "event" and line["event"]["type"] == "message.part.updated"
    ]
    # The owner is told that the server compacted for the refused request.
    assert part["overflow"] is True
    server.status("busy")
    server.answer()
    server.status("idle")
    assert server.outcome == "completed"
    assert not server.errors
    events = [line["event"]["type"] for line in server.emitted if line["bridge"] == "event"]
    assert events.count("session.compacted") == 1


def test_an_equal_message_of_the_owner_still_counts() -> None:
    server = Kilo()
    server.history[0]["parts"][0]["text"] = "hello"
    server.bridge.command({"id": "turn-b", "type": "turn", "prompt": "hello"})
    server.status("busy")
    server.refuse()
    server.work()

    assert _COUNT(server.history, 2, 2) == {}
    assert _COUNT(server.history, 1, 2) == {"messageID": server.history[-1]["info"]["id"]}


@pytest.mark.parametrize("kept", [False, True], ids=["summarized", "kept"])
def test_the_agent_goes_on_with_a_message_it_had_begun(kept: bool) -> None:
    server = Kilo()
    prompt = server.send("tool-calls")
    if kept:
        server.kept_from = prompt["info"]["id"]
    server.work()

    note = BRIDGE["GO_ON_WORKING"]["text"]
    assert server.carried == ([["hello"], [note]] if kept else [[note, "hello"]])
    # What the agent did stays in the chat, and the words behind the summary are no new turn.
    assert prompt in server.history
    assert any(message["info"].get("finish") == "tool-calls" for message in server.history)
    assert _COUNT(server.history, 2, 2) == {}


@pytest.mark.parametrize("failures", [0, 2])
def test_a_message_stopped_during_the_summary_stays_in_the_chat(failures: int) -> None:
    server = Kilo()
    server.send()
    server.stops, server.failures = True, failures
    server.work()

    assert server.asked == {}
    # The abort is an error of Kilo's; the host knows that the owner stopped the turn.
    assert server.outcome == "failed"
    assert _texts(server.history[-1]) == ["hello"]
    assert _COUNT(server.history, 2, 2) == {}


def test_a_message_stopped_while_it_is_taken_back_stays_in_the_chat() -> None:
    server = Kilo()
    server.send()
    server.bridge._errors.stopped = True
    server.work()

    assert (server.asked, server.summaries) == ({}, 0)
    assert _texts(server.history[-1]) == ["hello"]


def test_a_message_that_cannot_be_put_back_is_reported_lost(monkeypatch) -> None:
    monkeypatch.setitem(BRIDGE_NAMES, "ERROR_STORE_LIMIT_S", 0)
    server = Kilo()
    server.send()
    server.stops, server.failures = True, 9
    server.work()

    assert server.emitted[-1]["prompt_lost"] is True


def test_a_message_that_a_hung_server_does_not_hold_is_reported_lost(monkeypatch) -> None:
    server = Kilo()
    server.send()
    monkeypatch.setattr(server.bridge, "stop", lambda: None, raising=False)
    monkeypatch.setattr(server.bridge, "_stop_processes", lambda _found: None)
    monkeypatch.setattr(server.bridge, "_turn_processes", list)
    monkeypatch.setattr(server.bridge, "_prompt_is_missing", lambda: True)
    server.bridge._errors.taken_back = True
    server.bridge._give_up_locked("turn-b")

    assert server.emitted[-1]["prompt_lost"] is True


def _too_small(server: Kilo) -> str:
    assert server.outcome == "failed"
    assert not server.errors
    [diagnostic] = server.diagnostics
    assert diagnostic["detail"].startswith("The model's context window is too small for this chat")
    assert diagnostic["detail"].endswith(_WORDS)
    return diagnostic["detail"]


def test_a_message_that_does_not_fit_alone_is_summarized_for_once() -> None:
    server = Kilo()
    server.send()
    server.work()
    server.status("busy")
    server.refuse()

    assert not WORK
    assert server.summaries == 1
    assert "after the conversation was compacted" in _too_small(server)
    assert _COUNT(server.history, 2, 2) == {}


def test_a_first_message_that_does_not_fit_is_not_summarized() -> None:
    server = Kilo()
    server.history.clear()
    prompt = server.send()
    server.work()

    assert (server.asked, server.summaries) == ({}, 0)
    assert server.history == [prompt]
    _too_small(server)


def test_a_message_stays_in_the_chat_when_the_summary_is_refused() -> None:
    server = Kilo()
    server.refusing = True
    server.send()
    server.work()

    assert server.asked == {}
    assert _texts(server.history[-1]) == ["hello"]
    _too_small(server)
    # Nothing of the summary is left for the next message.
    server.bridge.command({"id": "turn-c", "type": "turn", "prompt": "next"})
    assert [_texts(message) for message in server.history if message["info"]["role"] == "user"] == [
        ["earlier"],
        ["hello"],
        ["next"],
    ]


@pytest.mark.parametrize(
    ("listed", "used", "info", "kept"),
    [
        ("65536", 65_536, {}, True),
        ("65536", 65_535, {}, False),
        ("65536", 90_000, {"summary": True}, False),
        # Kilo is told no size, or none so small, and then waits for a refusal.
        ("", 90_000, {}, False),
        ("many", 90_000, {}, False),
        ("24000", 90_000, {}, False),
    ],
)
def test_a_message_to_a_model_with_a_smaller_window_is_kept(
    monkeypatch, listed, used, info, kept
) -> None:
    """Kilo compacts before it sends one, and the model got only a summary of the message."""
    monkeypatch.setenv("KILO_GATEWAY_CONTEXT_WINDOW", listed)
    server = Kilo(used, **info)
    reads: list[str] = []
    server.bridge._start_context_read = lambda _turn_id, prompt, _since: reads.append(prompt)
    server.start("turn-b")

    assert {"bridge": "turn_accepted", "turn_id": "turn-b"} in server.emitted
    assert len(WORK) == kept
    if kept:
        assert (_texts(server.history[-1]), reads) == ([], [])
        server.work()
    assert server.summaries == kept
    # What the model is sent is read once the message is behind the summary.
    assert reads == ["hello"]
    assert [part["text"] for part in server.asked["parts"]] == ["hello"]
    assert server.asked["snapshotInitialization"] == "wait"
    assert "messageID" not in server.asked
    assert server.carried[-1] == ["hello"]
    assert _COUNT(server.history, 2, 2) == {}


def test_a_message_is_sent_once_when_the_summary_cannot_be_asked_for(monkeypatch) -> None:
    monkeypatch.setenv("KILO_GATEWAY_CONTEXT_WINDOW", "65536")
    server = Kilo(90_000)

    def fails() -> None:
        raise BRIDGE["BridgeError"]("the server is busy")

    server._summarize = fails
    server.start("turn-b")
    server.work()

    assert [part["text"] for part in server.asked["parts"]] == ["hello"]
    assert _COUNT(server.history, 2, 2) == {}
