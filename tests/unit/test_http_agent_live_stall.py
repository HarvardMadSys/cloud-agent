"""An OpenCode/Kilo server that stops answering for a while costs at most the turn (#1910).

On a loaded host the server went a minute and more without a heartbeat or an answer. The
bridge gave up on it after 60 s of a silent event stream, 30 s of an unanswered prompt or
5 s of an unanswered abort, and either of the last two left the session unsaved, so the
task could take no more messages. ``_StalledServer`` answers every request only if the
bridge waits ``STALL_S`` for it, as a server that stalls that long and then goes on would.
"""

from __future__ import annotations

import json
import runpy
import threading
from pathlib import Path
from typing import Any

import pytest

BRIDGE_SCRIPT = Path(__file__).resolve().parents[2] / "deploy/sandbox/http-agent-live-bridge"

#: Longer than every limit the bridge had before #1910, and within the one it has now.
STALL_S = 90.0


class _StalledServer:
    """A server that answers after ``STALL_S``: a request that waits less times out."""

    def __init__(self, bridge_error: type[Exception]) -> None:
        self.bridge_error = bridge_error
        self.answered: list[str] = []

    def request(self, method: str, path: str, payload: Any = None, *, timeout: float = 30) -> Any:
        if timeout < STALL_S:
            raise self.bridge_error(f"{method} {path} failed: timed out")
        self.answered.append(path)
        return None


def _bridge(namespace: dict[str, Any]) -> Any:
    """A bridge on the stalled server, idle, whose event stream is connected."""
    bridge = object.__new__(namespace["Bridge"])
    bridge.runtime = "opencode"
    bridge.session_id = "ses_a"
    bridge.model = "model-a"
    bridge.child = None
    bridge.config = namespace["_RUNTIMES"]["opencode"]
    bridge.base_url = "http://127.0.0.1:1"
    bridge.auth = "Basic none"
    bridge.workdir = "/workspace"
    bridge._events_connected = threading.Event()
    bridge._events_connected.set()
    bridge._stopping = threading.Event()
    bridge._turn_lock = threading.Lock()
    bridge._turn_id = None
    bridge._turn_saw_busy = False
    bridge._turn_failed = False
    bridge._questions = set()
    bridge._permission_sessions = {"ses_a"}
    bridge._turn_processes = set
    bridge._stop_processes = lambda _processes: None
    bridge._start_context_read = lambda *_args: None
    bridge.emitted = []
    bridge.emit = bridge.emitted.append
    bridge.server = _StalledServer(namespace["BridgeError"])
    bridge.request = bridge.server.request
    return bridge


@pytest.fixture
def namespace() -> dict[str, Any]:
    return runpy.run_path(str(BRIDGE_SCRIPT))


def test_a_prompt_the_stalled_server_answers_late_is_accepted(namespace):
    """The prompt waits for the server rather than leaving the turn unknown."""
    bridge = _bridge(namespace)

    bridge.command({"id": "turn-a", "type": "turn", "prompt": "hello"})

    assert bridge.server.answered == ["/session/ses_a/prompt_async"]
    assert bridge.emitted == [{"bridge": "turn_accepted", "turn_id": "turn-a"}]
    assert bridge._turn_id == "turn-a"


def test_a_turn_whose_stream_was_lost_ends_failed_and_keeps_the_session(namespace):
    """The abort waits for the stalled server, so the turn settles and a follow-up runs."""
    bridge = _bridge(namespace)
    bridge._turn_id = "turn-a"
    bridge._turn_saw_busy = True

    bridge._event_stream_lost("timed out")

    assert bridge.server.answered == ["/session/ses_a/abort"]
    assert [item["bridge"] for item in bridge.emitted] == ["diagnostic", "settled"]
    assert bridge.emitted[-1] == {"bridge": "settled", "turn_id": "turn-a", "status": "failed"}
    assert bridge._turn_id is None

    # The stream reconnects, and the session takes the next turn.
    bridge._events_connected.set()
    bridge.command({"id": "turn-b", "type": "turn", "prompt": "and now?"})
    assert bridge.emitted[-1] == {"bridge": "turn_accepted", "turn_id": "turn-b"}


class _SilentThenEndedStream:
    """An event stream that sends nothing for ``STALL_S``, then its frames, then ends."""

    def __init__(self, timeout: float) -> None:
        self.timeout = timeout

    def __enter__(self) -> _SilentThenEndedStream:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def __iter__(self):
        if self.timeout < STALL_S:
            raise TimeoutError("timed out")
        connected = {"type": "server.connected", "properties": {}}
        yield b"data: " + json.dumps(connected).encode() + b"\n"
        yield b"\n"


def test_an_event_stream_silent_while_the_server_stalls_is_not_lost(namespace):
    """Nothing is lost while the connection stays open, so silence alone is waited out."""
    bridge = _bridge(namespace)
    reasons = []

    def lost(reason: str) -> None:
        reasons.append(reason)
        bridge._stopping.set()

    bridge._event_stream_lost = lost
    bridge._open = lambda _request, *, timeout: _SilentThenEndedStream(timeout)

    bridge._events()

    assert reasons == ["closed by server"]
