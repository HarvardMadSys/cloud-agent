"""A Stop just after a prompt, while OpenCode's or Kilo's server has not started its run.

``Server`` answers as OpenCode 1.18.9 and Kilo 7.4.17 do: it takes a prompt at once and
starts the run later. OpenCode answers an abort in between and then runs the prompt. Kilo
does not answer such an abort, and drops the run. OpenCode stores the prompt as it takes
it, and Kilo as the run starts.
"""

import copy
import itertools
import json
import runpy
import threading
import time
from pathlib import Path

import pytest
from tests.unit.test_live_sessions import _LiveProcess, _protocol_context, _turn_lines

from cloud_agent_host.drivers import TurnInput
from cloud_agent_host.runtimes import KiloRuntime
from cloud_agent_host.runtimes.live import driver_for

SCRIPT = Path(__file__).resolve().parents[2] / "deploy/sandbox/http-agent-live-bridge"
RUNTIMES = pytest.mark.parametrize("runtime", ["opencode", "kilo"])


class _Process:
    """The server's process, which only its end is asked of."""

    pid = -1
    ended = False

    def poll(self):
        return 0 if self.ended else None

    def terminate(self):
        self.ended = True

    def wait(self, timeout=None):
        return 0


_IDS = itertools.count(1)


def _message(role, age_ms=0, **info):
    created = time.time() * 1000 + age_ms
    message_id = f"msg_{next(_IDS):05}"
    info = {"id": message_id, "role": role, "time": {"created": created}, **info}
    part = {"id": f"prt_{next(_IDS):05}", "messageID": message_id, "type": "text", "text": "go"}
    return {"info": info, "parts": [part]}


class Server:
    """A bridge and the server it talks to."""

    def __init__(self, runtime, monkeypatch, *, start_s=0.3, answer_s=0.0, limits=(20.0, 5.0)):
        monkeypatch.setenv(f"{runtime.upper()}_GATEWAY_MODEL", "model-a")
        namespace = runpy.run_path(str(SCRIPT))
        self.error = namespace["BridgeError"]
        code = namespace["Bridge"].__init__.__globals__
        for name, value in zip(("RUN_START_LIMIT_S", "STOP_SETTLE_LIMIT_S"), limits, strict=True):
            monkeypatch.setitem(code, name, value)
        monkeypatch.setitem(code, "PROMPT_STORE_LIMIT_S", 0.3)
        monkeypatch.setitem(code, "ABORT_GRACE_S", 0.1)
        self.runtime, self.start_s, self.answer_s = runtime, start_s, answer_s
        self.lock, self.run, self.aborts = threading.Lock(), None, 0
        self.history = [_message("user", -60_000), _message("assistant", -50_000, finish="stop")]
        self.emitted = []
        bridge = self.bridge = namespace["Bridge"](runtime)
        bridge.session_id = "chat"
        bridge.child = _Process()
        bridge.request = self.request
        bridge.emit = self.emitted.append
        bridge._start_context_read = lambda *_: None
        bridge._get_bounded = self.read
        bridge._still_running = lambda: False
        bridge._turn_processes = set
        bridge._events_connected.set()

    def event(self, kind, **properties):
        value = {"type": kind, "properties": {"sessionID": "chat", **properties}}
        self.bridge._event_payload(json.dumps(value))

    def request(self, method, path, payload=None, *, timeout=30):
        if path.split("?")[0].endswith("/prompt_async"):
            self.run = "waiting"
            if self.runtime == "opencode":
                self.history.append(_message("user"))
            if self.start_s is not None:
                threading.Timer(self.start_s, self.begin).start()
        elif path.endswith("/abort"):
            self.aborts += 1
            with self.lock:
                early, busy = self.run == "waiting", self.run == "busy"
                if busy or (early and self.runtime == "kilo"):
                    self.run = None
            if early and self.runtime == "kilo":
                raise self.error("POST /session/chat/abort failed: timed out")
            if busy:
                self.event("session.idle")
        elif method == "GET" and path.split("?")[0].endswith("/message"):
            return copy.deepcopy(self.history)
        elif method == "PATCH":
            self.store(*path.split("/")[4::2], payload)
        return [] if method == "GET" else {}

    def store(self, message_id, part_id, part):
        """Write a part, new or not. The servers list the parts in the order of their ids."""
        assert (message_id, part_id) == (part["messageID"], part["id"])
        [message] = [m for m in self.history if m["info"]["id"] == message_id]
        parts = {**{p["id"]: p for p in message["parts"]}, part_id: part}
        message["parts"] = [parts[key] for key in sorted(parts)]

    def read(self, path):
        assert path == "/session/chat/message?limit=10"
        assert not self.bridge.child.ended
        return self.history

    def begin(self):
        with self.lock:
            if self.run != "waiting":
                return
            self.run = "busy"
            if self.runtime == "kilo":
                self.history.append(_message("user"))
        self.event("session.status", status={"type": "busy"})
        if self.answer_s is not None:
            threading.Timer(self.answer_s, self.answer).start()

    def answer(self):
        if self.run == "busy":
            self.event("message.updated", info={"id": "m", "role": "assistant"})

    def prompt(self, turn_id="turn-1"):
        self.bridge.command({"id": turn_id, "type": "turn", "prompt": "go"})

    def stop(self, turn_id="turn-1"):
        self.bridge.command({"id": "stop", "type": "interrupt", "turn_id": turn_id})

    def seen(self, mark):
        """Wait until the bridge has read what sets ``mark``."""
        deadline = time.monotonic() + 5
        while not getattr(self.bridge, mark):
            assert time.monotonic() < deadline, f"no {mark}: {self.emitted}"
            time.sleep(0.01)

    def settled(self, timeout=5.0):
        """The line that ends the first turn, which must come."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for line in self.emitted:
                if line["bridge"] == "settled":
                    return line
            time.sleep(0.01)
        raise AssertionError(f"the turn stays open: {self.emitted}")


@RUNTIMES
def test_a_stop_before_the_run_starts_ends_the_run(runtime, monkeypatch):
    """The abort was lost, and the stopped prompt ran to its end or stayed open."""
    server = Server(runtime, monkeypatch)
    server.prompt()
    server.stop()
    assert server.settled()["status"] == "completed"
    assert server.aborts == 1
    assert server.run is None
    assert not server.bridge.child.ended


@pytest.mark.parametrize(("answer_s", "retire"), [(None, True), (0.0, None)])
def test_a_kilo_server_stopped_before_its_first_answer_is_replaced(answer_s, retire, monkeypatch):
    """Kilo ended every later turn of that server at once, without an answer."""
    server = Server("kilo", monkeypatch, start_s=0.0, answer_s=answer_s)
    server.prompt()
    server.seen("_turn_saw_busy" if answer_s is None else "_server_answered")
    server.stop()
    assert server.settled().get("retire") is retire


def test_a_kilo_server_that_has_answered_stays_after_an_early_stop(monkeypatch):
    server = Server("kilo", monkeypatch, start_s=0.0)
    server.prompt()
    server.seen("_server_answered")
    server.event("session.idle")
    assert "retire" not in server.settled()
    server.emitted.clear()
    server.answer_s = None
    server.prompt("turn-2")
    server.stop("turn-2")
    assert "retire" not in server.settled()


def _is_given_up(server, status="completed", *, lost=False):
    """The turn settles as stopped, not as lost, and its server is ended for a new one."""
    settled = {"bridge": "settled", "turn_id": "turn-1", "status": status, "retire": True}
    if lost:
        settled["prompt_lost"] = True
    assert server.settled() == settled
    assert server.bridge.child.ended
    assert not [line for line in server.emitted if line["bridge"] == "fatal"]


@RUNTIMES
def test_a_stopped_turn_settles_when_the_server_never_runs_it(runtime, monkeypatch):
    """The host waited three minutes and then closed the chat for good."""
    server = Server(runtime, monkeypatch, start_s=None, limits=(0.3, 20.0))
    server.prompt()
    asked = time.monotonic()
    server.stop()
    _is_given_up(server, lost=runtime == "kilo")
    assert time.monotonic() - asked < 2
    assert server.aborts == 0


def test_commands_are_read_while_a_stop_waits_for_the_run(monkeypatch):
    server = Server("opencode", monkeypatch, start_s=None)
    server.prompt()
    server.event("question.asked", id="q", questions=[])
    asked = time.monotonic()
    server.stop()
    server.stop()  # Pressed again.
    answer = {"turn_id": "turn-1", "request_id": "q", "answers": [["yes"]]}
    server.bridge.command({"id": "answer", "type": "question", **answer})
    assert time.monotonic() - asked < 1
    assert server.emitted[-1] == {"bridge": "question_answered", "id": "answer"}
    server.begin()
    server.settled()
    assert server.aborts == 1


def test_a_stop_reaches_no_turn_after_its_own(monkeypatch):
    """The turn ends by itself just as the Stop is about to look for its run."""
    server = Server("opencode", monkeypatch, start_s=None)
    server.prompt()
    server.stop()
    server.event("session.status", status={"type": "busy"})
    server.event("session.idle")
    server.settled()
    aborts = server.aborts
    server.prompt("turn-2")
    server.begin()
    time.sleep(0.1)
    assert server.aborts == aborts
    assert server.bridge._turn_id == "turn-2"


@pytest.mark.parametrize("failure", [None, ValueError("no JSON"), OSError("cut")])
def test_the_limit_holds_whatever_the_requests_of_a_stop_do(failure, monkeypatch):
    """The abort is answered, no idle follows, and the next request hangs or fails."""
    server = Server("opencode", monkeypatch, start_s=0.0, limits=(20.0, 0.3))
    server.prompt()
    server.seen("_turn_saw_busy")
    release, answered = threading.Event(), server.request

    def request(method, path, payload=None, *, timeout=30):
        if path.endswith("/abort"):
            return True
        if path.endswith("/message"):
            release.wait(min(timeout, 5))
            raise failure or server.error("timed out")
        return answered(method, path, payload, timeout=timeout)

    server.bridge.request = request
    stop = threading.Thread(target=server.stop)
    stop.start()
    if failure is not None:
        release.set()
    _is_given_up(server)
    release.set()
    stop.join(5)
    assert not stop.is_alive()


@RUNTIMES
@pytest.mark.parametrize("started", [True, False])
def test_a_stopped_turn_is_not_lost_with_the_event_stream(runtime, started, monkeypatch):
    """The abort fails as the Stop's did, or is answered and lost before the run starts."""
    server = Server(runtime, monkeypatch, start_s=0.0 if started else None, limits=(20.0, 20.0))
    server.prompt()
    if started:
        server.seen("_turn_saw_busy")
    answered = server.request

    def hang(method, path, payload=None, *, timeout=30):
        if started and path.endswith("/abort"):
            raise server.error("POST /session/chat/abort failed: timed out")
        return answered(method, path, payload, timeout=timeout)

    server.bridge.request = hang
    server.stop()
    server.bridge._event_stream_lost("timed out")
    _is_given_up(server, lost=runtime == "kilo" and not started)


@pytest.mark.parametrize(
    ("runtime", "answers"), [("opencode", True), ("kilo", True), ("kilo", False)]
)
def test_a_prompt_does_not_run_after_its_turn_was_lost_with_the_event_stream(
    runtime, answers, monkeypatch
):
    """The abort was lost before the run started, and the prompt of the failed turn still ran.

    Kilo may answer that abort or not. The chat was closed for good when it did not.
    """
    server = Server(runtime, monkeypatch, start_s=None)
    if runtime == "kilo" and answers:
        answered = server.request
        server.bridge.request = lambda method, path, *rest, **options: (
            {} if path.endswith("/abort") else answered(method, path, *rest, **options)
        )
    server.prompt()
    server.bridge._event_stream_lost("timed out")
    _is_given_up(server, "failed", lost=runtime == "kilo")


@RUNTIMES
@pytest.mark.parametrize("stored", [True, False])
def test_a_prompt_is_stored_once_it_has_its_parts(stored, runtime, monkeypatch):
    """The server writes a message before its parts, and may end in between.

    A Fork counts no message without parts, so a number for one moved every later turn's.
    """
    server = Server(runtime, monkeypatch, start_s=None)
    prompt = _message("user", 1000)
    parts, prompt["parts"] = prompt["parts"], []
    reads = []

    def read(path):
        reads.append(path)
        if stored and len(reads) == 3:
            prompt["parts"] = parts
        return [prompt]

    server.bridge._get_bounded = read
    server.prompt()
    server.bridge._event_stream_lost("timed out")
    _is_given_up(server, "failed", lost=not stored)
    assert not stored or len(reads) == 3


@pytest.mark.parametrize("answer", [None, {}, [{}], [{"info": {"role": "user"}}], OSError("cut")])
def test_a_prompt_is_not_called_lost_when_the_server_does_not_say(answer, monkeypatch):
    server = Server("kilo", monkeypatch, start_s=None)

    def read(_path):
        if isinstance(answer, Exception):
            raise answer
        return answer

    server.bridge._get_bounded = read
    server.prompt()
    server.bridge._event_stream_lost("timed out")
    _is_given_up(server, "failed")


@pytest.mark.parametrize("lost", [True, False])
@pytest.mark.parametrize("retire", [True, False])
def test_the_host_replaces_a_server_that_the_bridge_gives_up(retire, lost, tmp_path):
    process = _LiveProcess()
    context, _ = _protocol_context(process, tmp_path)
    process.feed = _turn_lines({"bridge": "ready", "session_id": "session-a"})
    session = driver_for(KiloRuntime()).launch_live(context)
    session.ensure_started(model="model-a", reasoning_effort=None)
    turn = session.start_turn(TurnInput(prompt="go", model="model-a"))
    turn.interrupt()
    settled = {"bridge": "settled", "turn_id": turn.protocol_turn_id, "status": "completed"}
    process.feed = _turn_lines(
        settled | ({"retire": True} if retire else {}) | ({"prompt_lost": True} if lost else {})
    )
    list(turn.iter_events())
    assert turn.wait().status == "cancelled"
    assert turn.wait().native_turn_settled
    assert session.retire_after_turn is retire
    assert turn.wait().prompt_lost is lost
