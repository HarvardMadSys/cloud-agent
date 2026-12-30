"""A refusal that a proxy gives in place of the control plane passes, and ends nothing."""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cloud_agent.api import environments, hosts, worker
from cloud_agent.api.deps import get_storage
from cloud_agent.api.errors import typed_error
from cloud_agent_host.control_plane_answers import NotTheControlPlane, is_own_refusal
from cloud_agent_host.control_plane_client import (
    ControlPlane,
    _log_control_failure,
    worker_client,
)
from cloud_agent_host.measurement_delivery import classify_exception
from cloud_agent_host.normalized_event import NormalizedEvent
from cloud_agent_host.service import attempt_lease, enrollment
from cloud_agent_host.service.attempt_lease import Heartbeater, _retry_control_receipt

if TYPE_CHECKING:
    from collections.abc import Iterator

_PAGE = b"<!DOCTYPE html><html><head><title>Forbidden</title></head><body></body></html>"
_REFUSED = b'{"detail":{"error":{"type":"unauthorized","message":"This credential is not valid."}}}'
_JOB = "job-1"


@contextmanager
def _server(answers: list[tuple[int, bytes]]) -> Iterator[tuple[str, list[str]]]:
    """Gives ``answers`` in turn, the last one from then on; and the paths asked for."""
    asked: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            asked.append(self.path)
            status, body = answers.pop(0) if len(answers) > 1 else answers[0]
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", asked
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize(
    ("status", "body", "own"),
    [
        (401, _REFUSED, True),
        (403, _REFUSED, True),
        (404, b'{"detail":"Not Found"}', True),
        (404, _PAGE, False),
        (401, b"", False),
        (403, _PAGE, False),
        (403, b'{"detail":"Forbidden"}', False),
        (403, b'{"error":{"message":"denied"}}', False),
        (403, b'{"type":"about:blank","title":"Denied","status":403,"detail":"Blocked"}', False),
        (403, b"[" * 100_000, False),
    ],
)
def test_the_control_planes_refusals_are_told_by_their_form(
    status: int, body: bytes, own: bool
) -> None:
    assert is_own_refusal(status, body) is own


def test_what_the_control_plane_refuses_a_host_or_a_turn_with_is_its_own() -> None:
    app = FastAPI()
    app.include_router(hosts.router)
    app.include_router(worker.router)
    app.include_router(environments.router)
    app.dependency_overrides[get_storage] = object
    with TestClient(app) as client:
        answers = [
            client.post("/v1/agent/host/heartbeat", json={}, headers={"Authorization": credential})
            for credential in ("", "Bearer wrong")
        ]
        answers += [
            client.post(
                f"/v1/agent/worker/jobs/{_JOB}/heartbeat",
                json={"lease_ttl_seconds": 60},
                headers={"Authorization": credential},
            )
            for credential in ("", "Bearer wrong")
        ]
        for path in ("claim", "run-1"):
            answers += [
                client.post(
                    f"/v1/agent/worker/environment-runs/{path}",
                    json={},
                    headers={"Authorization": credential},
                )
                for credential in ("", "Bearer wrong")
            ]
        answers.append(client.post("/v1/agent/host/not-there"))
    assert [answer.status_code for answer in answers] == [401] * 8 + [404]
    assert all(is_own_refusal(answer.status_code, answer.content) for answer in answers)
    assert isinstance(typed_error(403, "refused", "No.").detail["error"], dict)


@pytest.mark.parametrize("status", [401, 403])
def test_a_host_goes_on_after_a_proxys_refusal_and_stops_at_the_control_planes(
    status: int,
) -> None:
    identity = enrollment.HostIdentity(host="h1", credential="c", interval_s=0.01)
    pool = enrollment.HostHeartbeat(base_url="", identity=identity)
    with _server([(status, _PAGE), (status, b""), (status, _PAGE), (401, _REFUSED)]) as (
        url,
        asked,
    ):
        pool._base_url = url
        pool.start()
        try:
            assert pool.removed.wait(timeout=10)
        finally:
            pool.stop()
        time.sleep(0.05)
        assert len(asked) == 4


@pytest.fixture
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(attempt_lease, "_CONTROL_RETRY_INTERVAL_S", 0.01)
    monkeypatch.setattr("cloud_agent_host.control_plane_client._RETRY_FIRST_DELAY_S", 0.01)


@pytest.mark.parametrize("status", [401, 403, 404])
def test_a_turn_keeps_its_lease_through_a_proxys_refusal(quick: None, status: int) -> None:
    with _server([(status, _PAGE), (status, _PAGE), (200, b"{}"), (401, _REFUSED)]) as (url, asked):
        control = ControlPlane(url, "token")
        control.job_id = _JOB
        heart = Heartbeater(control, ttl=30, interval=0.01)
        heart.start()
        try:
            _until(lambda: heart.lease_lost)
        finally:
            heart.stop()
            control.close()
    # The control plane's own refusal is what ended it.
    assert len(asked) == 4


def test_events_and_receipts_outlast_a_proxys_refusal(quick: None) -> None:
    stored = b'{"event_ids":[1]}'
    with _server([(403, _PAGE), (200, stored), (401, _PAGE), (200, b"{}")]) as (url, asked):
        control = ControlPlane(url, "token")
        control.job_id = _JOB
        heart = Heartbeater(control, ttl=30, interval=30)
        try:
            control.append_event(NormalizedEvent("assistant", {"text": "hi"}))
            control.flush()
            _retry_control_receipt("receipt", _JOB, lambda: control._post("receipt"), heart=heart)
        finally:
            control.close()
    assert len(asked) == 4


def test_a_measurement_a_proxy_refused_is_sent_again() -> None:
    with _server([(403, _PAGE)]) as (url, _asked):
        control = ControlPlane(url, "token")
        try:
            with pytest.raises(NotTheControlPlane) as refused:
                control.record_measurement(_JOB, {})
        finally:
            control.close()
    assert classify_exception(refused.value).retryable


def test_the_log_has_the_status_of_a_proxys_refusal(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level("WARNING"):
        _log_control_failure("heartbeat", _JOB, NotTheControlPlane(403))
    assert "error_type=NotTheControlPlane status_code=403" in caplog.text


def test_a_refusal_of_something_else_is_named_as_that() -> None:
    with (
        _server([(403, _PAGE)]) as (url, _asked),
        worker_client(base_url=url) as client,
        pytest.raises(NotTheControlPlane, match="HTTP 403, but not from the control plane"),
    ):
        client.post("/any")


def _until(reached) -> None:
    deadline = time.monotonic() + 10
    while not reached():
        assert time.monotonic() < deadline, "not reached in 10 s"
        time.sleep(0.01)
