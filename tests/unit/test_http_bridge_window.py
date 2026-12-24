"""A chat goes on however long its prompts are, for the model's window.

``OpenCode`` is a small model of what the pinned server does with a conversation that
does not fit: ``session/compaction.ts`` and ``session/prompt.ts`` of OpenCode 1.18.9.
"""

from __future__ import annotations

import copy
import itertools
import json
import random
import threading
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from tests.unit.test_http_bridge_turn_errors import BRIDGE, OVERFLOW, TOO_LONG, Server

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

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
#: The same where the conversation is summarized in pieces. A kill can also come before the
#: server knows which part of the conversation stays behind a summary.
PIECE_POINTS = ("piece 1", "piece 2", "piece 3")
PIECE_FAULTS = [
    None,
    *itertools.product(("error", "stop", "kill"), PIECE_POINTS),
    ("kill", "boundary"),
]
BRIDGE_NAMES = BRIDGE["Bridge"].command.__globals__


class Killed(BaseException):
    """The bridge and its server are killed."""


#: The bridge's work on a chat to be summarized in pieces, done once the test has got to it.
WORK: list[Callable[[], None]] = []


def _thread(*, target: Callable[..., None], args: tuple[Any, ...] = (), daemon: bool) -> Any:
    if getattr(target, "__name__", "") != "_go_on_in_pieces":
        return threading.Thread(target=target, args=args, daemon=daemon)
    return SimpleNamespace(start=lambda: WORK.append(lambda: target(*args)))


@pytest.fixture(autouse=True)
def _by_hand(monkeypatch, tmp_path):
    timer = SimpleNamespace(start=lambda: None, daemon=True)
    names = {"Thread": _thread, "Event": threading.Event, "Timer": lambda *_args, **_kwargs: timer}
    monkeypatch.setitem(BRIDGE_NAMES, "threading", SimpleNamespace(**names))
    monkeypatch.setitem(BRIDGE_NAMES, "PIECE_FILE", tmp_path / "summary-piece.json")
    monkeypatch.setitem(BRIDGE_NAMES, "REST_TIMEOUT_S", 0)
    WORK.clear()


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
        #: Whether the plugin that limits a summary is loaded.
        self.plugin = True
        #: What the summaries of the last turn made in pieces were asked to take in.
        self.pieces: list[int] = []
        self.stopping: threading.Thread | None = None

    @property
    def piece_file(self) -> Path:
        return BRIDGE_NAMES["PIECE_FILE"]

    def move(self, window: int) -> None:
        """Go on with another model, for which a new bridge resumes the session."""
        self.window = window
        self.bridge.model = f"model with {window}"
        self.bridge._compaction_open = True

    def _request(self, method: str, path: str, payload: Any = None, *, timeout: float = 30) -> Any:
        if path.endswith("/abort"):
            self.aborting = True
            return None
        if path.endswith("/summarize"):
            self._summarize()
            return True
        if method == "PATCH" and self.piece_file.exists() and self._faulty("boundary"):
            raise Killed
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
        self.pieces = []
        answered = self._run(output)
        while WORK:
            self.asked = {}
            try:
                WORK.pop()()
            except Killed:
                self.kind = "killed"
                break
            if not self.asked:
                break
            self.add("user", *copy.deepcopy(self.asked["parts"]))
            self.status("busy")
            answered = self._run(0)
        if self.stopping is not None:
            self.stopping.join()
            self.stopping = None
        if self.kind == "killed":
            # A new bridge resumes the session.
            self.bridge._turn_id = None
            self.bridge._compaction_open = True
            self.bridge._end_piece()
            return "kill"
        assert self.bridge._turn_id is None
        if answered:
            return "answered"
        return self.kind if fault and self.point is None else "too long"

    def _run(self, output: int) -> bool:
        """Let the server work until it is idle, and tell whether it has answered."""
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
        if self.kind != "killed":
            self.aborted() if self.aborting else self.status("idle")
        return answered

    def _faulty(self, point: str) -> str | None:
        """The fault to have here, and only once."""
        if self.point != point:
            return None
        self.point = None
        if self.kind == "stop":
            interrupt = {"id": "stop", "type": "interrupt", "turn_id": self.bridge._turn_id}
            if self.bridge._errors.piece_ended is None:
                self.bridge.command(interrupt)
            else:
                # The bridge aborts until the summaries have ended.
                self.stopping = threading.Thread(target=self.bridge.command, args=(interrupt,))
                self.stopping.start()
                while not self.aborting:
                    pass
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

    def _summarize(self) -> None:
        """Summarize what the plugin lets through, and keep the end of the conversation."""
        view = BRIDGE["carried_messages"](self.history)
        head = [m for m in view if _part(m) is None and m["info"].get("summary") is not True]
        tail_at = self._tail(head)
        taken = head[:tail_at]
        request = self.add("user", {"type": "compaction", "auto": False})
        self.status("busy")
        summary = self.add("assistant", summary=True, parentID=request["info"]["id"])
        info = summary["info"]
        self.message(info["id"], summary=True, mode="compaction")
        size = _size(taken, TOOL_OUTPUT)
        if self.plugin:
            piece = json.loads(self.piece_file.read_text())
            ids = [message["info"]["id"] for message in taken]
            taken = taken[: ids.index(piece["until"]) if piece["until"] in ids else None]
            size = sum(min(piece["most"], _size([m], TOOL_OUTPUT)) for m in taken)
            size *= 4 if DENSE in str(taken) and size == piece["most"] else 1
            self.piece_file.with_name("summary-piece.json.read").touch()
        self.pieces.append(size)
        fault = self._faulty(f"piece {len(self.pieces)}")
        if fault == "killed":
            raise Killed
        if fault == "error" or (fault == "stop" and self.slow):
            info.update(self._failed(fault))
        elif size + TOOL_OUTPUT > self.window:
            info.update(finish="error", error=OVERFLOW)
            self.event("session.error", error=OVERFLOW)
        else:
            info["finish"] = "stop"
            summary["parts"].append({"type": "text", "text": "a summary " * 200})
            if tail_at is not None:
                request["parts"][0]["tail_start_id"] = head[tail_at]["info"]["id"]
            self.event("session.compacted")
        self.status("idle")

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
        yield texts[-1], output, rng.choice([None, *FAULTS, *PIECE_FAULTS])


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


#: Conversations that fit the first model, and not even the request for their summary the next.
MANY = {
    "short": (5_000,) * 50,
    "shorter": (1_000,) * 250,
    "mixed": (5_000,) * 20 + (90_000, 300, 60_000) + (2_000,) * 20,
    "one long": (5_000,) * 10 + (200_000,) + (5_000,) * 10,
}


def _told(server: OpenCode, kind: str) -> list[dict[str, Any]]:
    """The events of a kind that the last turn showed."""
    turn = f"turn-{len(server.sent)}"
    lines = [line for line in server.emitted if line.get("turn_id") == turn]
    return [line["event"] for line in lines if line.get("event", {}).get("type") == kind]


@pytest.mark.parametrize("history", MANY.values(), ids=MANY)
@pytest.mark.parametrize("window", [80_000, 120_000, 200_000])
def test_a_chat_too_long_to_be_summarized_at_once_goes_on(history, window) -> None:
    """No message fails, and the owner is told of one summary."""
    server = _history(*history, slow=True)
    stored = copy.deepcopy(server.history)
    server.move(window)

    assert server.turn(_prompt(500, 5_000)) == "answered"

    assert len(server.pieces) > 1
    assert len(server.pieces) <= 4 * sum(history) / window + 6
    assert [line["bridge"] for line in server.emitted].count("summarizing") == 1
    assert len(_told(server, "session.compacted")) == 1
    # What is stored stays whole, also of the one message that is summarized without its middle.
    assert server.history[: len(stored)] == stored
    assert [e["properties"]["error"]["name"] for e in _told(server, "session.error")] == (
        ["HistoryShortened"] if max(history) > max(server.pieces[-2:]) else []
    )
    _goes_on(server, None, server.turn("another message"))


@pytest.mark.parametrize(
    "fault", PIECE_FAULTS[1:], ids=lambda fault: " in ".join(fault) if fault else "none"
)
@pytest.mark.parametrize("history", MANY.values(), ids=MANY)
def test_a_chat_goes_on_after_its_summary_in_pieces_was_cut_off(history, fault) -> None:
    for window, size, slow in itertools.product(
        (80_000, 120_000, 200_000), (100, 20_000), (True, False)
    ):
        server = _history(*history, slow=slow)
        server.move(window)
        case = (window, size, slow)
        end = server.turn(_prompt(500, size), fault=fault)
        assert end == fault[0] or server.point is not None, case
        assert not server.piece_file.exists(), case
        _goes_on(server, case, end)
        # The model still sees the end of the conversation, or a summary of it.
        assert "short message 2" in str(BRIDGE["carried_messages"](server.history)), case


@pytest.mark.parametrize("turn", [1, 30, 50, 51, 53])
def test_a_fork_from_before_or_after_the_summaries_goes_on(turn) -> None:
    server = _history(*MANY["short"], slow=True)
    server.move(120_000)
    for number in range(3):
        assert server.turn(f"message {number}") == "answered"

    until = BRIDGE["fork_payload"](server.history, turn).get("messageID", "z")
    server.history = [m for m in server.history if m["info"]["id"] < until]
    server.sent = server.sent[:turn]
    server.check(turn)
    _goes_on(server, turn, server.turn("the fork's message"))


def test_without_the_plugin_a_chat_ends_as_if_there_were_no_pieces() -> None:
    server = _history(*MANY["short"], slow=True)
    server.plugin = False
    server.move(120_000)
    for number in range(4):
        assert server.turn(f"message {number}") == "too long"
        assert len(server.pieces) == 1
        assert [e["properties"]["error"] for e in _told(server, "session.error")] == [OVERFLOW]
        server.check(number)

    server.move(WINDOW)
    assert server.turn("back to the first model") == "answered"
    server.check(None)


def test_a_provider_that_refuses_everything_is_not_asked_without_end() -> None:
    server = _history(*MANY["short"], slow=True)
    server.move(1_000)

    assert server.turn("hello") == "too long"

    assert len(server.pieces) < 8
    [diagnostic] = server.diagnostics
    assert diagnostic["detail"].startswith("The model's context window is too small for this chat")
    assert diagnostic["detail"].endswith(TOO_LONG)
    server.check(None)


def test_a_failure_for_another_reason_ends_the_pieces() -> None:
    server = _history(*MANY["short"], slow=True)
    server.move(120_000)

    assert server.turn("hello", fault=("error", "piece 2")) == "error"

    assert len(server.pieces) == 2
    errors = [event["properties"]["error"] for event in _told(server, "session.error")]
    assert [error["data"]["message"] for error in errors] == ["no credit"]
    assert server.diagnostics == []


def test_a_piece_ends_with_a_whole_turn_where_it_can() -> None:
    def message(role: str, size: int) -> dict[str, Any]:
        return {"info": {"role": role}, "parts": [{"type": "text", "text": "x" * size}]}

    user, agent = message("user", 100), message("assistant", 1_000)
    next_piece = BRIDGE["next_piece"]
    assert next_piece([user, agent, user, agent, user, agent], 2_500) == 4
    assert next_piece([user, agent, agent, agent, user], 2_500) == 3
    assert next_piece([agent, agent], 10) == 1
    assert next_piece([user, agent], 2_500) == 2
