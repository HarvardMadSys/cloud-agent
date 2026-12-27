"""A client closed while another thread still uses it: the request keeps its connection."""

from __future__ import annotations

import http.server
import threading
from typing import TYPE_CHECKING, Any

import httpx
import pytest

from cloud_agent_host.control_plane_client import ControlPlane, keepalive_client
from cloud_agent_host.runtimes import NormalizedEvent
from cloud_agent_host.sandbox_manager_client import SandboxManagerClient
from cloud_agent_host.service.profiling_policy import ProfilingPolicySync
from cloud_agent_host.shared_client import SharedClient
from cloud_agent_shared import operation_profiling

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator


class _SlowServer:
    """Answers each request only once ``answer`` is set; ``reached`` says that one waits."""

    def __init__(self) -> None:
        reached, answer = self.reached, self.answer = threading.Event(), threading.Event()
        paths = self.paths = []

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self) -> None:
                self.rfile.read(int(self.headers["Content-Length"]))
                paths.append(self.path)
                reached.set()
                answer.wait(10)
                body = b'{"mode": "admin", "revision": 1}'
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args: Any) -> None:
                pass

        self.http = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_address[1]}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()


@pytest.fixture
def server() -> Iterator[_SlowServer]:
    slow = _SlowServer()
    try:
        yield slow
    finally:
        slow.answer.set()
        slow.http.shutdown()
        slow.http.server_close()


def _in_thread(call: Callable[[], Any]) -> tuple[threading.Thread, list[Any]]:
    """Run ``call`` beside the test, and keep what it returned or raised."""
    outcome: list[Any] = []

    def run() -> None:
        try:
            outcome.append(call())
        except Exception as exc:
            outcome.append(exc)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, outcome


def _finish(server: _SlowServer, thread: threading.Thread) -> None:
    server.answer.set()
    thread.join(10)
    assert not thread.is_alive()


def test_a_client_closed_during_a_request_closes_when_it_has_its_answer(server) -> None:
    client = keepalive_client()
    thread, outcome = _in_thread(lambda: client.post(server.url, json={}).status_code)
    assert server.reached.wait(10)
    client.close()
    assert not client.is_closed
    with pytest.raises(RuntimeError, match="closed"):
        client.post(server.url, json={})
    _finish(server, thread)
    assert outcome == [200]
    assert client.is_closed
    assert len(server.paths) == 1


def test_a_client_closed_during_a_request_that_fails_is_closed_too(server) -> None:
    client = SharedClient(timeout=0.2)
    thread, outcome = _in_thread(lambda: client.post(server.url, json={}))
    assert server.reached.wait(10)
    client.close()
    thread.join(10)
    assert isinstance(outcome[0], httpx.ReadTimeout)
    assert client.is_closed


def test_an_idle_client_closes_at_once() -> None:
    with SharedClient() as entered:
        pass
    client = SharedClient()
    client.close()
    client.close()
    assert entered.is_closed and client.is_closed


def test_a_turn_that_ends_during_an_event_upload_leaves_its_request_alone(server) -> None:
    control = ControlPlane(server.url, "ajt.turn")
    control.job_id = "ajob_1"
    control.append_event(NormalizedEvent("assistant", {"text": "hello"}))
    assert server.reached.wait(10)
    [sender] = [each for each in threading.enumerate() if each.name == "agent-event-sender"]
    control.close()
    assert not control._client.is_closed
    _finish(server, sender)
    assert control._client.is_closed


def test_the_profiling_sync_stopped_during_a_request_leaves_both_clients_to_it(
    server, monkeypatch
) -> None:
    monkeypatch.setenv("AGENT_OPERATION_PROFILE_MODE", operation_profiling.MODE_ADMIN)
    manager = SandboxManagerClient(server.url, "token")
    sync = ProfilingPolicySync(
        base_url=server.url, credential="aht.host", host="host-a", sandbox_manager=manager
    )
    sync.start()
    assert server.reached.wait(10)
    thread = sync._thread
    assert thread is not None
    sync.stop(timeout=0)
    assert not sync._client.is_closed
    _finish(server, thread)
    assert sync._client.is_closed and manager._client.is_closed
