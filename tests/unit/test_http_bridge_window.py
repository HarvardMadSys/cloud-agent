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
import time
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
#: server knows which part of the conversation stays behind a summary, and before it is
#: asked to go on.
PIECE_POINTS = ("piece 1", "piece 2", "piece 3", "after pieces")
PIECE_FAULTS = [
    None,
    *itertools.product(("error", "stop", "kill"), PIECE_POINTS),
    *itertools.product(("kill",), ("boundary", "last boundary", "deletion", "go on")),
]
BRIDGE_NAMES = BRIDGE["Bridge"].command.__globals__


class Killed(BaseException):
    """The bridge and its server are killed."""


#: The bridge's work between two runs of the server, done once the test has got to it.
WORK: list[Callable[[], None]] = []


def _thread(*, target: Callable[..., None], args: tuple[Any, ...] = (), daemon: bool) -> Any:
    by_hand = {"_go_on_in_pieces", "_compact", "_send_behind_summary"}
    if getattr(target, "__name__", "") not in by_hand:
        return threading.Thread(target=target, args=args, daemon=daemon)
    return SimpleNamespace(start=lambda: WORK.append(lambda: target(*args)))


@pytest.fixture(autouse=True)
def _by_hand(monkeypatch, tmp_path):
    timer = SimpleNamespace(start=lambda: None, daemon=True)
    names = {"Thread": _thread, "Event": threading.Event, "Timer": lambda *_args, **_kwargs: timer}
    monkeypatch.setitem(BRIDGE_NAMES, "threading", SimpleNamespace(**names))
    clocks = {"monotonic": time.monotonic, "time": time.time, "sleep": lambda _s: time.sleep(0.001)}
    monkeypatch.setitem(BRIDGE_NAMES, "time", SimpleNamespace(**clocks))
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

    #: The error for a request that does not fit. It compacts only for one with this name.
    refusal = OVERFLOW

    def __init__(self, *, slow: bool) -> None:
        super().__init__()
        self.ids = itertools.count(1)
        #: What a bridge starts with. Whatever else it knows ends with it.
        self.given = {"runtime", "session_id", "model", "request", "emit", "_start_context_read"}
        self.given |= {"_events_connected", "_turn_lock", "_questions"}
        #: Whether an abort takes effect during the summary that follows, or after it.
        self.slow = slow
        self.aborting = False
        self.answer()
        self.status("idle")
        self.sent: list[str] = []
        #: Errors that were reported and are stored only after the next read of the session.
        self.unstored: list[tuple[dict[str, Any], dict[str, Any]]] = []
        self.window = WINDOW
        #: Whether the plugin that limits a summary is loaded, and whether its hooks are called.
        self.plugin = self.hooks = True
        #: Whether every summary is refused, whatever its length.
        self.refusing = False
        #: Whether each message meets a new bridge, as after a pause or another model.
        self.renewed = False
        #: What the summaries of the last turn made in pieces were asked to take in.
        self.pieces: list[int] = []
        self.stopping: threading.Thread | None = None
        #: The beginnings of the prompts before which the conversation was summarized in pieces.
        self.in_pieces: set[str] = set()
        #: The ids of the messages that went into a summary.
        self.summarized: set[str] = set()

    @property
    def piece_file(self) -> Path | None:
        return BRIDGE_NAMES["PIECE_FILE"]

    def move(self, window: int) -> None:
        """Go on with another model, for which a new bridge resumes the session."""
        self.window = window
        self.bridge.model = f"model with {window}"
        self.renew()

    def renew(self) -> None:
        """Have a new bridge resume the session, with nothing but what is stored."""
        for name in self.bridge.__dict__.keys() - self.given:
            delattr(self.bridge, name)
        self.bridge._turn_id = None
        self.bridge._compaction_open = True
        self.bridge._end_piece()

    def _request(self, method: str, path: str, payload: Any = None, *, timeout: float = 30) -> Any:
        if path.endswith("/abort"):
            self.aborting = True
            return None
        if path.endswith("/summarize"):
            self._summarize()
            return True
        if path.endswith("/message") and payload and "messageID" not in payload:
            assert payload["noReply"] is True
            return copy.deepcopy(self.add("user", *payload["parts"]))
        writing = self.piece_file is not None and self.piece_file.exists()
        if method == "PATCH" and writing:
            until = json.loads(self.piece_file.read_text())["until"]
            last = until == [m for m in self.history if _is_prompt(m)][-1]["info"]["id"]
            if self._faulty("boundary") or (last and self._faulty("last boundary")):
                raise Killed
        if method == "DELETE" and writing and self._faulty("deletion"):
            super()._request(method, path)
            raise Killed
        goes_on = path.endswith("/prompt_async") and payload["parts"] == [BRIDGE["GO_ON"]]
        if goes_on and self._faulty("go on"):
            raise Killed
        answer = super()._request(method, path, payload, timeout=timeout)
        if method == "GET":
            self._store_errors()
        for message in self.history:
            for part in message["parts"]:
                self._own(part, message["info"]["id"])
        return answer

    def _store_errors(self) -> None:
        for info, error in self.unstored:
            info["error"] = error
        self.unstored.clear()

    def _refuse(self, info: dict[str, Any]) -> None:
        """Report a refusal that the server took for any failed request."""
        self.event("session.error", error=self.refusal)
        self.unstored.append((info, self.refusal))

    def _own(self, part: dict[str, Any], message_id: str) -> None:
        part.setdefault("id", f"p-{next(self.ids):05}")
        part.update(messageID=message_id, sessionID="session-a")

    def add(self, role: str, *parts: dict[str, Any], **info: Any) -> dict[str, Any]:
        info = {"role": role, "time": {"created": time.time() * 1000}, **info}
        message = {"info": {"id": f"m-{next(self.ids):05}", **info}, "parts": []}
        for part in parts:
            message["parts"].append({k: v for k, v in part.items() if k != "id"})
            self._own(message["parts"][-1], message["info"]["id"])
        self.history.append(message)
        return message

    def turn(self, prompt: str, *, output: int = 0, fault: Any = None) -> str:
        """Send ``prompt``, for which the agent first runs a tool with that much output.

        The result is ``answered``, ``too long``, or the fault that ended the turn.
        """
        self._store_errors()
        if self.renewed:
            self.renew()
        if self.piece_file is not None:
            loaded = self.piece_file.with_name("summary-piece.json.loaded")
            loaded.touch() if self.plugin else loaded.unlink(missing_ok=True)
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
        self.resumed = False
        answered = self._run(output)
        while WORK:
            self.asked = {}
            try:
                WORK.pop()()
            except Killed:
                self.kind = "killed"
                break
            if not self.asked:
                continue
            if self.asked["parts"]:
                self.add("user", *copy.deepcopy(self.asked["parts"]))
                self.resumed = True
                self.in_pieces.add(prompt[:20])
            self.status("busy")
            answered = self._run(0)
        if self.stopping is not None:
            self.stopping.join()
            self.stopping = None
        if self.kind == "killed":
            self.renew()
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
        if self.compactions or self.pieces:
            self.check_view(self.history, "request")
        carried = BRIDGE["carried_messages"](self.history)
        reply = self.add("assistant", parentID=parent, modelID=self.bridge.model)
        info = reply["info"]
        self.message(info["id"], mode="build")
        self.requests += 1
        fault = self._faulty("request 1") if self.requests == 1 else None
        if fault is None and self.compactions:
            fault = self._faulty("repetition")
        if fault is None and self.resumed:
            fault = self._faulty("after pieces")
        if fault is not None:
            info.update(self._failed(fault))
            return "error"
        if OVERHEAD + _size(carried) > self.window:
            if self.refusal is not OVERFLOW:
                self._refuse(info)
                return "error"
            self.event("session.error", error=self.refusal)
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
        if self.refusing or _size(head[:tail_at], TOOL_OUTPUT) + TOOL_OUTPUT > self.window:
            if self.refusal is not OVERFLOW:
                self._refuse(info)
                # It goes on as after an error that is not about the length.
                self._keep_tail(request, head, tail_at)
                return False
            info.update(finish="error", error=self.refusal)
            self.event("session.error", error=self.refusal)
            self.message(info["id"], summary=True, mode="compaction", finish="error")
            return False
        info["finish"] = "stop"
        self.summarized |= {m["info"]["id"] for m in head[:tail_at]}
        summary["parts"].append({"type": "text", "text": "a summary " * 200})
        self._keep_tail(request, head, tail_at)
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
        if self.plugin and self.hooks:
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
        elif self.refusing or size + TOOL_OUTPUT > self.window:
            if self.refusal is OVERFLOW:
                info.update(finish="error", error=self.refusal)
                self.event("session.error", error=self.refusal)
            else:
                self._refuse(info)
                self._keep_tail(request, head, tail_at)
        else:
            info["finish"] = "stop"
            self.summarized |= {message["info"]["id"] for message in taken}
            summary["parts"].append({"type": "text", "text": "a summary " * 200})
            self._keep_tail(request, head, tail_at)
            self.event("session.compacted")
        self.status("idle")
        # The answer to the bridge's request comes last.
        self._store_errors()

    @staticmethod
    def _keep_tail(
        request: dict[str, Any], head: list[dict[str, Any]], tail_at: int | None
    ) -> None:
        """Note on the request which end of the conversation stays behind its summary."""
        if tail_at is not None:
            request["parts"][0]["tail_start_id"] = head[tail_at]["info"]["id"]

    @staticmethod
    def _tail(head: list[dict[str, Any]]) -> int | None:
        """Where the end of the conversation begins that is kept, of the last two turns."""
        starts = [i for i, message in enumerate(head) if _is_prompt(message)][-2:]
        if not starts:
            return None
        first = next((i for i in range(starts[0], len(head)) if _size(head[i:]) <= TAIL), None)
        return first or None

    def check_view(self, history: list[dict[str, Any]], case: Any) -> None:
        """The model sees each prompt or a summary of it, and none twice for the pieces."""
        prompts: dict[str, bool] = {}
        for message in filter(_is_prompt, history):
            for text in (p["text"] for p in message["parts"] if not p.get("synthetic")):
                # The server may have written it again, and summarized that.
                summarized = message["info"]["id"] in self.summarized
                prompts[text[:20]] = prompts.get(text[:20], False) or summarized
        for begins, summarized in prompts.items():
            assert summarized or _seen(history, begins), (case, begins)
        for begins in self.in_pieces:
            if sum(prompt.startswith(begins) for prompt in self.sent) == 1:
                assert _seen(history, begins) <= 1, (case, begins)

    def _mended(self) -> list[dict[str, Any]]:
        """The session without a compaction left at its end, as the next prompt meets it."""
        left = BRIDGE["unfinished_compaction"](self.history)
        if left is None:
            return self.history
        return [m for m in self.history if m not in (left.request, *left.leftovers)]

    def check(self, case: Any) -> None:
        """Every message of the owner is there, and each counts as one turn."""
        texts = [part["text"] for m in self.history for part in m["parts"] if "text" in part]
        for prompt in self.sent:
            ends = (prompt[:20], prompt[-20:])
            assert any(t.startswith(ends[0]) and t.endswith(ends[1]) for t in texts), case
        self.check_view(self._mended(), case)
        turns = len(self.sent)
        assert BRIDGE["fork_payload"](self.history, turns, turns) == {}, case
        with pytest.raises(BRIDGE["BridgeError"]):
            BRIDGE["fork_payload"](self.history, turns + 1)


def _seen(history: list[dict[str, Any]], begins: str) -> int:
    """How often the model is sent a text, outside the summaries."""
    texts = [p.get("text", "") for m in BRIDGE["carried_messages"](history) for p in m["parts"]]
    return sum(text.startswith(begins) for text in texts)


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
    bounded = 0
    for seed in range(block * 100, block * 100 + 100):
        rng = random.Random(seed)
        server = OpenCode(slow=rng.random() < 0.5)
        server.renewed = rng.random() < 0.5
        server.hooks = rng.random() < 0.8
        plugin, server.refusing = rng.choice([0.0, 0.5, 1.0, 1.0]), rng.random() < 0.2
        if rng.random() < 0.5:
            # Long messages, and then a model that does not even fit the request for a summary.
            for number in range(rng.randint(3, 6)):
                server.turn(_prompt(900 + number, rng.choice([30_000, 45_000, 60_000])))
            server.move(WINDOW * rng.randint(3, 5) // 10)
        end, unanswered = "answered", 0
        for prompt, output, fault in _turns(rng):
            if rng.random() < 0.1:
                server.move(WINDOW * rng.randint(3, 10) // 10)
            if server.renewed:
                server.plugin = rng.random() < plugin
            end = server.turn(prompt, output=output, fault=fault)
            unanswered = 0 if end == "answered" else unanswered + len(prompt)
            server.check(seed)
        # There is no bound for more unanswered prompts, and none without any summary: tool
        # results of earlier turns can then fill the window for good.
        if not server.refusing and unanswered <= 4 * server.window:
            _goes_on(server, seed, end)
            bounded += 1
    assert bounded > 30


#: Conversations that fit the first model, and not even the request for their summary the next.
MANY = {
    "short": (5_000,) * 50,
    "shorter": (1_000,) * 250,
    "mixed": (5_000,) * 20 + (90_000, 300, 60_000) + (2_000,) * 20,
    "one long": (5_000,) * 10 + (200_000,) + (5_000,) * 10,
}


#: Windows that the first conversation of ``MESSAGES`` does not fit, and neither does a
#: request for its summary.
SMALLER = (120_000, 200_000)
#: Conversations that can be made to fit by cutting messages.
MESSAGES = ((45_000,) * 6, (90_000, 45_000, 90_000), (45_000,) * 3 + (150_000,))


@pytest.mark.parametrize("window", SMALLER)
@pytest.mark.parametrize("history", MESSAGES, ids=str)
@pytest.mark.parametrize("renewed", [False, True], ids=["one bridge", "a new bridge each"])
@pytest.mark.parametrize("refusing", [False, True], ids=["", "refused"])
@pytest.mark.parametrize("plugin", ["loaded", "missing", "unused", "later"])
def test_what_was_found_out_about_the_pieces_outlasts_the_bridge(
    plugin, refusing, renewed, history, window
) -> None:
    """Every message can meet a new bridge, after a pause or a change of the model."""
    server = _history(*history, slow=True)
    server.move(window)
    server.renewed, server.refusing = renewed, refusing
    server.plugin, server.hooks = plugin in {"loaded", "unused"}, plugin != "unused"
    ends = [server.turn("message 0")]
    server.plugin = plugin != "missing"
    ends += [server.turn(f"message {number}") for number in range(1, 6)]

    # One more only where the pieces could be had for the first time.
    failed = 0 if plugin == "loaded" and not refusing else 1 + (plugin == "later" and refusing)
    assert ends == ["too long"] * failed + ["answered"] * (6 - failed)
    server.check(None)


def test_another_model_is_asked_for_pieces_again() -> None:
    server = _history(*MANY["short"], slow=True)
    server.move(120_000)
    server.refusing = True
    assert [server.turn(f"message {number}") for number in range(3)] == ["too long"] * 3
    assert server.pieces == []

    server.refusing = False
    server.move(130_000)
    assert server.turn("message 3") == "answered"
    assert len(server.pieces) > 1
    # The summary was made, so the first model is asked again as well.
    assert BRIDGE["_in_vain_for"](server.history) <= {None}
    server.check(None)


@pytest.mark.parametrize("point", ["after pieces", "go on"])
def test_a_prompt_stopped_behind_the_summaries_is_noted_once(point) -> None:
    server = _history(*(45_000,) * 7, slow=True)
    server.move(OVERHEAD + 80_000)
    kind = "stop" if point == "after pieces" else "kill"
    assert server.turn("do this", fault=(kind, point)) == kind
    [prompt] = [m for m in server.history if BRIDGE["_texts"](m)[:1] == ["do this"]]
    assert BRIDGE["_texts"](prompt)[1:] == [BRIDGE["STOPPED_NOTE"]] * (kind == "stop")
    assert server.turn("the next message") == "answered"
    server.check(None)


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


@pytest.mark.parametrize("size", [100, 60_000])
def test_the_model_is_sent_the_prompt_once_behind_the_summaries(size) -> None:
    """In the request that answers it, on later turns, and in a Fork at every turn."""
    server = _history(*(45_000,) * 7, slow=True)
    earlier = {message["info"]["id"] for message in server.history}
    server.move(OVERHEAD + 80_000)
    prompt = _prompt(500, size)
    assert server.turn(prompt) == "answered"
    assert len(server.pieces) > 1

    view = BRIDGE["carried_messages"](server.history)
    asked = [part["text"] for message in view for part in message["parts"] if "text" in part]
    assert asked[-2:] == [prompt, BRIDGE["GO_ON"]["text"]]
    # What no summary took in is still sent.
    assert earlier <= server.summarized | {message["info"]["id"] for message in view}
    for number in range(4):
        assert server.turn(f"message {number}") == "answered"
        assert _seen(server.history, prompt[:20]) == 1
    server.check(None)

    history, sent = server.history, server.sent
    for turn in range(1, len(sent) + 1):
        until = BRIDGE["fork_payload"](history, turn).get("messageID", "z")
        server.history = [m for m in copy.deepcopy(history) if m["info"]["id"] < until]
        server.sent = sent[:turn]
        server.check(turn)
        assert _seen(server.history, prompt[:20]) == (turn > 7), turn
        _goes_on(server, turn, server.turn("the fork's message"))


@pytest.mark.parametrize(
    "point", ["boundary", "last boundary", "deletion", "go on", "after pieces"]
)
def test_the_prompt_is_there_once_after_a_kill_behind_a_summary(point) -> None:
    server = _history(*(45_000,) * 7, slow=True)
    server.move(OVERHEAD + 80_000)
    prompt = _prompt(500, 20_000)
    assert server.turn(prompt, fault=("kill", point)) == "kill"
    assert server.point is None
    assert _seen(server.history, prompt[:20]) == 1
    view = BRIDGE["carried_messages"](server.history)
    # The summaries before the last one are in it.
    assert sum(message["info"].get("summary") is True for message in view) == 1
    assert sum(BRIDGE["_compaction_part"](message) is not None for message in view) == 1

    assert server.turn("the next message") == "answered"
    texts = [part.get("text") for message in server.history for part in message["parts"]]
    assert "the next message" in texts
    assert _seen(server.history, prompt[:20]) == 1
    server.check(None)


@pytest.mark.parametrize("kind", ["error", "stop", "kill"])
@pytest.mark.parametrize("history", [(45_000,) * 7, (90_000, 45_000, 90_000)])
def test_nothing_is_cut_after_a_turn_that_ended_before_the_first_piece(history, kind) -> None:
    """The next message has the conversation summarized in pieces, and joins the last one."""
    server = _history(*history, slow=True)
    stored = copy.deepcopy(server.history)
    server.move(OVERHEAD + 80_000)
    prompt = _prompt(500, 5_000)
    assert server.turn(prompt, fault=(kind, "piece 1")) == kind

    assert server.turn("the next message") == "answered"
    assert len(server.pieces) > 1
    assert server.history[: len(stored)] == stored
    message = next(m for m in server.history if BRIDGE["_texts"](m)[:1] == [prompt])
    note = [BRIDGE["STOPPED_NOTE"]] * (kind == "stop")
    assert [part["text"] for part in message["parts"]] == [prompt, *note, "the next message"]
    assert _seen(server.history, prompt[:20]) == 1
    _goes_on(server, None)


def test_messages_that_joined_are_summarized_for_in_pieces() -> None:
    server = _history(*(45_000,) * 7, slow=True)
    server.move(OVERHEAD + 80_000)
    prompts = [_prompt(500 + number, 5_000) for number in range(3)]
    for prompt in prompts[:2]:
        assert server.turn(prompt, fault=("error", "piece 1")) == "error"
    assert server.turn(prompts[2]) == "answered"

    view = BRIDGE["carried_messages"](server.history)
    [message] = [m for m in view if BRIDGE["_texts"](m)[:1] == [prompts[0]]]
    assert [part["text"] for part in message["parts"]] == prompts
    _goes_on(server, None)


@pytest.mark.parametrize("output", [10_000, 90_000, WINDOW])
@pytest.mark.parametrize("fault", [None, *PIECE_FAULTS[1:]], ids=str)
def test_the_steps_of_a_turn_stay_behind_the_summaries(output, fault) -> None:
    """The request that did not fit is one after a tool call of the turn."""
    # Without the tool's output the first request fits, and the summary does not.
    server = _history(*(15_000,) * 20, slow=True)
    server.window = OVERHEAD + _size(server.history) + 10_000
    prompt = _prompt(500, 5_000)
    end = server.turn(prompt, output=output, fault=fault)
    assert end == "answered" or fault, end
    _goes_on(server, (output, fault), end)


def test_an_unforeseen_error_does_not_leave_the_turn_open() -> None:
    server = _history(*(45_000,) * 7, slow=True)
    server.move(OVERHEAD + 80_000)
    piece = server.bridge._summarize_piece

    def fails(*_args: Any) -> None:
        raise StopIteration

    server.bridge._summarize_piece = fails
    assert server.turn("hello") == "too long"
    assert server.bridge._errors.piece_ended is None
    assert [e["properties"]["error"] for e in _told(server, "session.error")] == [OVERFLOW]

    server.bridge._summarize_piece = piece
    assert server.turn("again") == "answered"
    _goes_on(server, None)


@pytest.mark.parametrize("renewed", [False, True])
@pytest.mark.parametrize("loaded", [False, True])
def test_without_the_plugin_a_chat_ends_as_if_there_were_no_pieces(loaded, renewed) -> None:
    server = _history(*MANY["short"], slow=True)
    server.plugin, server.hooks = loaded, False
    server.renewed = renewed
    server.move(120_000)
    for number in range(4):
        assert server.turn(f"message {number}") == "too long"
        # That the hooks are not called is found out once.
        assert len(server.pieces) == (loaded and number == 0)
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
