"""The agent is told that the owner stopped a prompt.

OpenCode and Kilo send a stopped prompt again with the next one. If the Stop came before any
text or tool call, nothing in that request showed it, and the agent did both.
"""

import threading
import time

import pytest
from tests.unit.test_http_bridge_early_stop import RUNTIMES, Server


def _names(server):
    return type(server.bridge).__init__.__globals__


def _texts(server):
    return [[part["text"] for part in m["parts"]] for m in server.history]


def _sent(server, monkeypatch):
    """The history as it is when the bridge sends its first ``settled``, and each prompt."""
    seen = {"settled": [], "prompt": []}
    emit, request = server.bridge.emit, server.bridge.request

    def emitting(line):
        if line["bridge"] == "settled":
            seen["settled"].append(_texts(server))
        emit(line)

    def requesting(method, path, payload=None, **options):
        if path.endswith("/prompt_async"):
            seen["prompt"].append(_texts(server))
        return request(method, path, payload, **options)

    monkeypatch.setattr(server.bridge, "emit", emitting)
    monkeypatch.setattr(server.bridge, "request", requesting)
    return seen


@pytest.fixture
def stop_file(tmp_path):
    return tmp_path / "stopped-turn.json"


@RUNTIMES
@pytest.mark.parametrize("start_s", [0.0, 0.3])
def test_the_note_is_stored_before_the_turn_settles(runtime, start_s, monkeypatch, stop_file):
    """Also in a Kilo whose server is replaced after a Stop during its first prompt."""
    server = Server(runtime, monkeypatch, start_s=start_s, answer_s=None)
    monkeypatch.setitem(_names(server), "STOP_FILE", stop_file)
    seen = _sent(server, monkeypatch)
    server.prompt()
    if not start_s:
        server.seen("_turn_saw_busy")
    server.stop()
    assert server.settled().get("retire", False) is (runtime == "kilo")

    note = _names(server)["STOPPED_NOTE"]
    assert seen["settled"] == [[["go"], ["go"], ["go", note]]]
    assert not stop_file.exists()
    # A stopped prompt stays a turn, and its note is none.
    fork = _names(server)["fork_payload"]
    history = [*server.history, _message_after(server)]
    assert fork(history, 2, 3) == {"messageID": history[-1]["info"]["id"]}


def _message_after(server):
    part = {"id": "prt_x", "messageID": "msg_x", "type": "text", "text": "next"}
    return {"info": {"id": "msg_x", "role": "user"}, "parts": [part]}


def test_the_note_is_stored_when_the_server_is_given_up(monkeypatch, stop_file):
    server = Server("opencode", monkeypatch, start_s=None, limits=(0.2, 20.0))
    monkeypatch.setitem(_names(server), "STOP_FILE", stop_file)
    seen = _sent(server, monkeypatch)
    server.prompt()
    server.stop()
    assert server.settled()["retire"] is True
    assert seen["settled"][0][-1] == ["go", _names(server)["STOPPED_NOTE"]]


def test_a_prompt_that_the_server_never_stored_leaves_the_one_before_as_it_is(
    monkeypatch, stop_file
):
    server = Server("kilo", monkeypatch, start_s=None, limits=(0.2, 20.0))
    monkeypatch.setitem(_names(server), "STOP_FILE", stop_file)
    server.prompt()
    server.stop()
    assert server.settled()["prompt_lost"] is True
    assert _texts(server) == [["go"], ["go"]]

    later = _next_process(server, "kilo", monkeypatch, stop_file)
    later.prompt("turn-2")
    assert _texts(later)[:2] == [["go"], ["go"]]
    assert not stop_file.exists()


def _next_process(server, runtime, monkeypatch, stop_file):
    later = Server(runtime, monkeypatch, start_s=0.0)
    later.history = server.history
    monkeypatch.setitem(_names(later), "STOP_FILE", stop_file)
    return later


@RUNTIMES
@pytest.mark.parametrize("fault", ["fails", "hangs"])
@pytest.mark.parametrize("same_process", [True, False])
def test_a_note_that_could_not_be_stored_is_made_up_for(
    runtime, fault, same_process, monkeypatch, stop_file
):
    server = Server(runtime, monkeypatch, start_s=0.0)
    names = _names(server)
    monkeypatch.setitem(names, "STOP_FILE", stop_file)
    monkeypatch.setitem(names, "NOTE_LIMIT_S", 0.2)
    monkeypatch.setitem(names, "LATE_NOTE_LIMIT_S", 1.0)
    answered, broken = server.request, threading.Event()
    broken.set()

    def request(method, path, payload=None, *, timeout=30):
        if method == "PATCH" and broken.is_set():
            if fault == "hangs":
                threading.Event().wait(timeout)
            raise server.error("timed out")
        return answered(method, path, payload, timeout=timeout)

    monkeypatch.setattr(server.bridge, "request", request)
    server.prompt()
    server.seen("_server_answered")
    server.stop()
    server.settled(timeout=1.0)
    assert _texts(server)[-1] == ["go"]
    assert stop_file.exists()

    broken.clear()
    if not same_process:
        server = _next_process(server, runtime, monkeypatch, stop_file)
    seen = _sent(server, monkeypatch)
    server.prompt("turn-2")
    assert seen["prompt"][0][2] == ["go", names["STOPPED_NOTE"]]
    assert not stop_file.exists()


def test_a_note_that_fails_twice_is_not_put_behind_a_later_prompt(monkeypatch, stop_file):
    server = Server("opencode", monkeypatch, start_s=0.0)
    monkeypatch.setitem(_names(server), "STOP_FILE", stop_file)
    monkeypatch.setattr(server, "store", lambda *_: (_ for _ in ()).throw(server.error("no")))
    server.prompt()
    server.seen("_server_answered")
    server.stop()
    server.settled()
    server.prompt("turn-2")
    assert not stop_file.exists()


@pytest.mark.parametrize("content", ["", "[]", "{}", '{"session":"other","since":0,"prompt":null}'])
def test_a_file_of_another_session_or_without_sense_is_ignored(content, monkeypatch, stop_file):
    server = Server("opencode", monkeypatch, start_s=0.0)
    monkeypatch.setitem(_names(server), "STOP_FILE", stop_file)
    stop_file.write_text(content)
    server.prompt()
    assert _texts(server) == [["go"], ["go"], ["go"]]
    assert not stop_file.exists()


def test_a_turn_that_ends_by_itself_gets_no_note(monkeypatch, stop_file):
    server = Server("opencode", monkeypatch, start_s=0.0)
    monkeypatch.setitem(_names(server), "STOP_FILE", stop_file)
    server.prompt()
    server.seen("_server_answered")
    server.event("session.idle")
    server.settled()
    assert _texts(server)[-1] == ["go"]


@pytest.mark.parametrize("late", [False, True])
def test_the_requests_for_a_note_share_one_limit(late, monkeypatch, stop_file):
    """The turn cannot settle, or the next one begin, before they are done."""
    server = Server("opencode", monkeypatch, start_s=0.0)
    names = _names(server)
    monkeypatch.setitem(names, "STOP_FILE", stop_file)
    monkeypatch.setitem(names, "NOTE_LIMIT_S", 0.3)
    monkeypatch.setitem(names, "LATE_NOTE_LIMIT_S", 0.3)
    server.history = []  # So the bridge reads the whole history too.
    answered, waits = server.request, []

    def request(method, path, payload=None, *, timeout=30):
        if method == "PATCH" or "/message" in path:
            waits.append(timeout)
            time.sleep(min(timeout, 0.2))
            if timeout < 0.2:
                raise server.error("timed out")
        return answered(method, path, payload, timeout=timeout)

    monkeypatch.setattr(server.bridge, "request", request)
    server.prompt()
    server.seen("_server_answered")
    if late:
        monkeypatch.setitem(names, "NOTE_LIMIT_S", 0.0)
    server.stop()
    server.settled()
    if late:
        assert waits == []
        server.prompt("turn-2")
    assert len(waits) == 2
    assert waits[1] < 0.15
    assert stop_file.exists() is not late


@pytest.mark.parametrize("prompt_id", [None, "msg_empty"])
def test_a_prompt_without_parts_gets_no_note(prompt_id, monkeypatch):
    names = _names(Server("opencode", monkeypatch))
    info = {"id": "msg_empty", "role": "user", "time": {"created": 5}}
    assert names["_stopped_prompt"]([{"info": info, "parts": []}], 1, prompt_id) is None


@pytest.mark.parametrize(
    ("finish", "parts", "answered"),
    [
        ("stop", [{"type": "text", "text": "yes"}], True),
        ("length", [{"type": "text", "text": "yes"}], True),
        ("tool-calls", [{"type": "tool"}], False),
        # As some providers end a tool call: the server goes on all the same.
        ("stop", [{"type": "text", "text": "I look"}, {"type": "tool"}], False),
        # A search that the provider ran is part of its answer.
        ("stop", [{"type": "tool", "metadata": {"providerExecuted": True}}], True),
        (None, [], False),
    ],
)
def test_a_step_that_ran_a_tool_is_no_answer(finish, parts, answered, monkeypatch):
    names = _names(Server("opencode", monkeypatch))
    step = {"info": {"id": "msg_b", "role": "assistant", "finish": finish}, "parts": parts}
    assert names["_is_answered"]([{"info": {"id": "msg_a", "role": "user"}}, step], 0) is answered
