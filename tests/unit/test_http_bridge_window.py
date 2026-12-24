"""A chat goes on however long its prompts are, for the model's window.

``OpenCode`` is a small model of what the pinned server does with a conversation that
does not fit: ``session/compaction.ts`` and ``session/prompt.ts`` of OpenCode 1.18.9.
"""

from __future__ import annotations

import copy
import itertools
import random
import threading
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from tests.unit.test_http_bridge_turn_errors import BRIDGE, OVERFLOW, Server

if TYPE_CHECKING:
    from collections.abc import Iterator

#: The window, and what each request carries besides the conversation, in characters.
WINDOW = 400_000
OVERHEAD = 40_000
#: How much of the end of the conversation a compaction keeps, and of a tool's output.
TAIL = 32_000
TOOL_OUTPUT = 2_000
DENSE = "\u5b57"
#: Where a turn may be made to end: in its first or second compaction, or in the first
#: request, or the first one after a compaction.
POINTS = ("summary 1", "summary 2", "request 1", "repetition")
FAULTS = [None, *itertools.product(("error", "stop", "kill"), POINTS)]


@pytest.fixture(autouse=True)
def _no_timers(monkeypatch):
    timer = SimpleNamespace(start=lambda: None, daemon=True)
    monkeypatch.setattr(threading, "Timer", lambda *_args, **_kwargs: timer)


def _part(message: dict[str, Any]) -> dict[str, Any] | None:
    return next((p for p in message["parts"] if p["type"] == "compaction"), None)


def _is_prompt(message: dict[str, Any]) -> bool:
    return message["info"]["role"] == "user" and _part(message) is None


def _length(text: str) -> int:
    """What a text takes of the window: a character of dense text as much as four others."""
    return len(text) + 3 * text.count(DENSE)


def _size(messages: list[dict[str, Any]], output: int = WINDOW) -> int:
    texts = [part for message in messages for part in message["parts"] if "text" in part]
    return sum(
        min(output, len(p["text"])) if p["type"] == "tool" else _length(p["text"]) for p in texts
    )


class OpenCode(Server):
    """The server's side of a session, whose turns run to their end one at a time."""

    def __init__(self, *, slow: bool) -> None:
        super().__init__()
        self.ids = itertools.count(1)
        #: Whether an abort takes effect during the summary that follows, or after it.
        self.slow = slow
        self.aborting = False
        self.answer()
        self.status("idle")
        self.sent: list[str] = []
        self.window = WINDOW

    def move(self, window: int) -> None:
        """Go on with another model, for which a new bridge resumes the session."""
        self.window = window
        self.bridge.model = f"model with {window}"
        self.bridge._compaction_open = True

    def _request(self, method: str, path: str, payload: Any = None, *, timeout: float = 30) -> Any:
        if path.endswith("/abort"):
            self.aborting = True
            return None
        answer = super()._request(method, path, payload, timeout=timeout)
        for message in self.history:
            for part in message["parts"]:
                self._own(part, message["info"]["id"])
        return answer

    def _own(self, part: dict[str, Any], message_id: str) -> None:
        part.setdefault("id", f"p-{next(self.ids):05}")
        part["messageID"] = message_id

    def add(self, role: str, *parts: dict[str, Any], **info: Any) -> dict[str, Any]:
        message = {"info": {"id": f"m-{next(self.ids):05}", "role": role, **info}, "parts": []}
        for part in parts:
            message["parts"].append({k: v for k, v in part.items() if k != "id"})
            self._own(message["parts"][-1], message["info"]["id"])
        self.history.append(message)
        return message

    def turn(self, prompt: str, *, output: int = 0, fault: Any = None) -> str:
        """Send ``prompt``, for which the agent first runs a tool with that much output.

        The result is ``answered``, ``too long``, or the fault that ended the turn.
        """
        self.sent.append(prompt)
        number = len(self.sent)
        command = {"id": f"turn-{number}", "type": "turn", "prompt": prompt}
        self.asked = {}
        self.bridge.command(command)
        if self.asked["parts"]:
            self.add("user", *copy.deepcopy(self.asked["parts"]))
        self.status("busy")
        self.kind, self.point = fault or (None, None)
        self.requests = self.compactions = 0
        self.aborting = False
        answered = False
        while not answered and not self.aborting:
            last = next(m for m in reversed(self.history) if m["info"]["role"] == "user")
            if _part(last) is not None:
                if not self._compact(last):
                    break
            else:
                state = self._respond(last["info"]["id"], output)
                if state == "error":
                    break
                answered = state == "answered"
                output = 0 if state == "tool" else output
        if self.kind == "killed":
            # A new bridge resumes the session.
            self.bridge._turn_id = None
            self.bridge._compaction_open = True
            return "kill"
        self.aborted() if self.aborting else self.status("idle")
        if answered:
            return "answered"
        return self.kind if fault and self.point is None else "too long"

    def _faulty(self, point: str) -> str | None:
        """The fault to have here, and only once."""
        if self.point != point:
            return None
        self.point = None
        if self.kind == "stop":
            interrupt = {"id": "stop", "type": "interrupt", "turn_id": self.bridge._turn_id}
            self.bridge.command(interrupt)
        elif self.kind == "kill":
            self.kind, self.aborting = "killed", True
        return self.kind

    def _failed(self, kind: str) -> dict[str, Any]:
        name = "APIError" if kind == "error" else "MessageAbortedError"
        error = {"name": name, "data": {"message": "no credit"}}
        if kind == "error":
            self.event("session.error", error=error)
        return {} if kind == "killed" else {"error": error}

    def _respond(self, parent: str, output: int) -> str:
        carried = BRIDGE["carried_messages"](self.history)
        reply = self.add("assistant", parentID=parent, modelID=self.bridge.model)
        info = reply["info"]
        self.message(info["id"], mode="build")
        self.requests += 1
        fault = self._faulty("request 1") if self.requests == 1 else None
        if fault is None and self.compactions:
            fault = self._faulty("repetition")
        if fault is not None:
            info.update(self._failed(fault))
            return "error"
        if OVERHEAD + _size(carried) > self.window:
            self.event("session.error", error=OVERFLOW)
            request = self.add("user", {"type": "compaction", "auto": True, "overflow": True})
            part = {**request["parts"][0], "sessionID": "session-a"}
            self.event("message.part.updated", part=part)
            return "overflow"
        info["finish"] = "tool-calls" if output else "stop"
        self.message(info["id"], mode="build", finish=info["finish"])
        if output:
            reply["parts"].append({"type": "tool", "text": "x" * output})
        return "tool" if output else "answered"

    def _compact(self, request: dict[str, Any]) -> bool:
        messages = BRIDGE["carried_messages"](self.history)
        at = messages.index(request)
        repeat = next((i for i in reversed(range(at)) if _is_prompt(messages[i])), None)
        if repeat is None or not any(map(_is_prompt, messages[:repeat])):
            repeat = None
        head = messages[: at if repeat is None else repeat]
        head = [m for m in head if _part(m) is None and m["info"].get("summary") is not True]
        tail_at = self._tail(head)
        summary = self.add("assistant", summary=True, parentID=request["info"]["id"])
        info = summary["info"]
        self.message(info["id"], summary=True, mode="compaction")
        self.compactions += 1
        fault = self._faulty(f"summary {self.compactions}")
        if fault is None and self.aborting and self.slow:
            fault = "stop"
        if fault is not None:
            info.update(self._failed(fault))
            return False
        if _size(head[:tail_at], TOOL_OUTPUT) + TOOL_OUTPUT > self.window:
            info.update(finish="error", error=OVERFLOW)
            self.event("session.error", error=OVERFLOW)
            self.message(info["id"], summary=True, mode="compaction", finish="error")
            return False
        info["finish"] = "stop"
        summary["parts"].append({"type": "text", "text": "a summary " * 200})
        if tail_at is not None:
            request["parts"][0]["tail_start_id"] = head[tail_at]["info"]["id"]
        if repeat is None:
            self.add("user", {"type": "text", "text": "Continue", "synthetic": True})
        else:
            self.add("user", *messages[repeat]["parts"])
        self.message(info["id"], summary=True, mode="compaction", finish="stop")
        self.event("session.compacted")
        return True

    @staticmethod
    def _tail(head: list[dict[str, Any]]) -> int | None:
        """Where the end of the conversation begins that is kept, of the last two turns."""
        starts = [i for i, message in enumerate(head) if _is_prompt(message)][-2:]
        if not starts:
            return None
        first = next((i for i in range(starts[0], len(head)) if _size(head[i:]) <= TAIL), None)
        return first or None

    def check(self, case: Any) -> None:
        """Every message of the owner is there, and each counts as one turn."""
        texts = [part["text"] for m in self.history for part in m["parts"] if "text" in part]
        for prompt in self.sent:
            ends = (prompt[:20], prompt[-20:])
            assert any(t.startswith(ends[0]) and t.endswith(ends[1]) for t in texts), case
        assert BRIDGE["fork_payload"](self.history, len(self.sent)) == {}, case
        with pytest.raises(BRIDGE["BridgeError"]):
            BRIDGE["fork_payload"](self.history, len(self.sent) + 1)


def _prompt(number: int, size: int, filler: str = "x") -> str:
    return f"message {number} begins {filler * max(0, size - 40)} message {number} ends"


def _history(*sizes: int, slow: bool) -> OpenCode:
    server = OpenCode(slow=slow)
    for number, size in enumerate(sizes):
        assert server.turn(_prompt(number, size)) == "answered"
    return server


def _goes_on(server: OpenCode, case: Any, *last: str) -> None:
    """Once a message has failed for its length, at most one more does."""
    ends = [*last, *(server.turn(f"short message {number}") for number in range(3))]
    failed = next((i for i, end in enumerate(ends) if end == "too long"), len(ends))
    assert ends[failed + 2 :] == ["answered"] * len(ends[failed + 2 :]), (case, ends)
    assert set(ends[len(last) :]) <= {"too long", "answered"}, (case, ends)
    assert ends[-1] == "answered", (case, ends)
    server.check(case)


@pytest.mark.parametrize("fault", FAULTS, ids=lambda fault: " in ".join(fault) if fault else "none")
@pytest.mark.parametrize(
    "history", [(), (30_000,) * 2, (45_000,) * 6], ids=["none", "short", "long"]
)
def test_a_chat_goes_on_after_a_prompt_of_any_length(history, fault) -> None:
    for tenths, output, slow in itertools.product(
        range(1, 16), (0, WINDOW // 5, WINDOW), (True, False)
    ):
        server = _history(*history, slow=slow)
        end = server.turn(_prompt(90, WINDOW * tenths // 10), output=output, fault=fault)
        _goes_on(server, (tenths * 10, output, slow), end)
        # Up to there the prompt fits, also with the server's repetition of it.
        whole = all("left out here" not in str(message) for message in server.history)
        assert whole or tenths > 4, (tenths * 10, output, slow)


def _whole(server: OpenCode, prompt: str) -> bool:
    texts = [part.get("text") for message in server.history for part in message["parts"]]
    return prompt in texts


@pytest.mark.parametrize("size", [20_000, 50_000])
@pytest.mark.parametrize("fault", FAULTS, ids=lambda fault: " in ".join(fault) if fault else "none")
@pytest.mark.parametrize(
    "history", [(), (30_000,) * 2, (45_000,) * 6], ids=["none", "short", "long"]
)
def test_a_question_after_a_prompt_that_does_not_fit_stays_whole(history, fault, size) -> None:
    """The long prompt loses its middle, and the owner's next question nothing."""
    for tenths, slow in itertools.product(range(1, 16), (True, False)):
        case = (tenths * 10, slow)
        server = _history(*history, slow=slow)
        end = server.turn(_prompt(90, WINDOW * tenths // 10), fault=fault)
        question = _prompt(91, size)
        _goes_on(server, case, end, server.turn(question))
        # With less history less is known of the window.
        assert _whole(server, question) or (size == 50_000 and len(history) < 6), case


def test_an_answered_message_is_not_cut_for_an_equal_one_that_failed() -> None:
    server = OpenCode(slow=True)
    prompt = _prompt(1, WINDOW // 2)
    ends = [server.turn(prompt), *(server.turn(_prompt(n, 45_000)) for n in range(2, 5))]
    assert ends == ["answered"] * 4
    assert server.turn(prompt) == "too long"

    assert server.turn("again") == "answered"
    assert server.history[0]["parts"][0]["text"] == prompt
    server.check(None)


@pytest.mark.parametrize("fault", FAULTS, ids=lambda fault: " in ".join(fault) if fault else "none")
@pytest.mark.parametrize("window", [WINDOW * 3 // 10, WINDOW * 4 // 10, WINDOW * 8 // 10])
def test_a_chat_goes_on_with_a_model_of_a_smaller_window(window, fault) -> None:
    """What the last answer saw is only known to fit the model that gave it."""
    histories = [(45_000,) * 6, (100_000,) * 2, (20_000,) * 12, (150_000, 80_000, 20_000)]
    sizes = [100, 20_000, 50_000, 80_000, WINDOW // 2]
    for history, size, slow in itertools.product(histories, sizes, (True, False)):
        server = _history(*history, slow=slow)
        server.move(window)
        _goes_on(server, (history, size, slow), server.turn(_prompt(90, size), fault=fault))


def test_older_texts_are_not_cut_one_at_a_time_before_a_dense_one() -> None:
    """All of them look short beside what is known to fit, and yet they did not fit."""
    server = _history(*(44_500,) * 8, slow=True)
    for number in range(10, 13):
        # Each joins the one before.
        assert server.turn(_prompt(number, 12_100), fault=("error", "summary 1")) == "error"

    _goes_on(server, None, server.turn(_prompt(20, 45_000, DENSE)))


def _turns(rng: random.Random) -> Iterator[tuple[str, int, Any]]:
    """Turns of any size, some with the text of an earlier one, and many that fail."""
    texts: list[str] = []
    for number in range(rng.randint(3, 10)):
        size = rng.choice([100, 20_000, 50_000, 60_000, *(WINDOW * n // 20 for n in range(3, 31))])
        repeats = texts and rng.random() < 0.3
        texts.append(rng.choice(texts) if repeats else _prompt(number, size))
        output = rng.choice([0, 0, 1_000, 100_000, WINDOW])
        yield texts[-1], output, rng.choice([None, *FAULTS])


@pytest.mark.parametrize("block", range(10))
def test_a_chat_goes_on_after_any_turns(block: int) -> None:
    for seed in range(block * 100, block * 100 + 100):
        rng = random.Random(seed)
        server = OpenCode(slow=rng.random() < 0.5)
        end = "answered"
        for prompt, output, fault in _turns(rng):
            if rng.random() < 0.1:
                server.move(WINDOW * rng.randint(3, 10) // 10)
            end = server.turn(prompt, output=output, fault=fault)
            server.check(seed)
        _goes_on(server, seed, end)
