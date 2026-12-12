"""The host beat's view of this host's retained sandboxes, and its residency cleanup.

Both run on the host-heartbeat thread, so a sandbox manager that is slow or
gone costs a beat its observation or its cleanup, never the beat itself. Both
use the thread's one client, which lasts as long as the host service does.
"""

from __future__ import annotations

import contextlib
import os
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from tests.unit.test_runner_host_service import (
    FakeHandle,
    FakeHeartbeat,
    _serve,
    _SettingsSandboxManager,
    service as service,
)

from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.service import host_service, runner_stop
from cloud_agent_host.service.host_runtime import LAUNCH_STARTED, LaunchResult


@pytest.fixture
def beat_client():
    """The heartbeat thread's client, closed at the end as the host service closes it."""
    held = host_service._HostBeatSandboxManager()
    yield held
    held.close()


class _SandboxManagerProcess:
    """A sandbox manager on one port that can stop and start again, as a restart does."""

    def __init__(self) -> None:
        self.port = 0
        self.status = 200
        self._server: ThreadingHTTPServer | None = None
        self._connections: list[socket.socket] = []

    def start(self) -> None:
        process = self

        class Handler(BaseHTTPRequestHandler):
            # Kept alive, so the client's pool holds a connection across beats.
            protocol_version = "HTTP/1.1"

            def setup(self) -> None:
                super().setup()
                process._connections.append(self.connection)

            def do_GET(self) -> None:
                body = b'{"sandboxes": []}'
                self.send_response(process.status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args: Any) -> None:
                pass

        server = self._server = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        self.port = int(server.server_address[1])
        # Polled often, so that stopping it does not wait half a second.
        threading.Thread(
            target=lambda: server.serve_forever(poll_interval=0.05), daemon=True
        ).start()

    def stop(self) -> None:
        """Go as a stopped process goes: no listener, and every connection closed."""
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        for connection in self._connections:
            with contextlib.suppress(OSError):
                connection.shutdown(socket.SHUT_RDWR)
        self._connections.clear()


def test_reconstructed_running_group_reports_unknown_activity(monkeypatch, beat_client):
    """A sandbox manager restart must not renew a full idle window on every beat."""

    class Supervisor:
        def list(self):
            return [
                {
                    "thread_id": "athr_reconstructed",
                    "sandbox_id": "asbx_reconstructed",
                    "container_id": "container-reconstructed",
                    "generation": 1,
                    "activation_generation": 0,
                    "running": True,
                    "group_busy": False,
                    "terminal_count": 0,
                    "operation_count": 0,
                    "workspace_suspended": False,
                    "idle_deadline_monotonic": None,
                    "members": [],
                }
            ]

        def close(self):
            pass

    monkeypatch.setattr(host_service, "sandbox_manager_from_env", lambda **_kwargs: Supervisor())

    rows = host_service._retained_sandbox_heartbeat_rows(beat_client)

    assert rows is not None
    assert rows[0]["activity_active"] is None
    assert rows[0]["idle_remaining_seconds"] is None


# The count bound and the resource sample are independent: each value once, not crossed.
@pytest.mark.parametrize(
    ("terminal_count", "invalid_usage"), [(2, False), (4096, True), (4097, False)]
)
def test_retained_heartbeat_passes_group_resources_and_terminal_count(
    monkeypatch, beat_client, invalid_usage, terminal_count
):
    sample = {
        "sample_id": "resource-sample",
        "sample_age_ms": 4000,
        "memory_bytes": "invalid" if invalid_usage else 1024,
        "cpu_cores": 1.5,
    }
    supervisor = SimpleNamespace(
        list=lambda: [
            {
                "thread_id": "athr_source",
                "sandbox_id": "asbx_source",
                "container_id": "container-source",
                "generation": 1,
                "activation_generation": 1,
                "running": True,
                "terminal_count": terminal_count,
                "members": [],
                "resource_usage": sample,
            }
        ],
        close=Mock(),
    )
    monkeypatch.setattr(host_service, "sandbox_manager_from_env", lambda **_kwargs: supervisor)
    rows = host_service._retained_sandbox_heartbeat_rows(beat_client)
    assert rows is not None
    assert rows[0]["container_id"] == "container-source"
    assert rows[0]["activity_active"] is True
    assert rows[0]["terminal_count"] == (terminal_count if terminal_count <= 4096 else None)
    if invalid_usage:
        assert rows[0]["resource_usage"] is None
    else:
        assert rows[0]["resource_usage"]["sample_id"] == "resource-sample"
        assert rows[0]["resource_usage"]["sample_age_ms"] == 4000
        assert rows[0]["resource_usage"]["memory_bytes"] == 1024
        assert rows[0]["resource_usage"]["scope"] == "container"
    beat_client.close()
    supervisor.close.assert_called_once()


def test_a_sandbox_manager_that_never_answers_costs_the_host_beat_only_its_observation(
    monkeypatch, beat_client
):
    """The observation runs on the host-heartbeat thread, ahead of the beat itself.

    It used the sandbox manager client's 180-second ceiling, so a sandbox
    manager that accepted the request and never answered held the beat for
    three minutes -- twice the silence after which the control plane counts
    the host offline and refuses its claims.
    """
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    # Connections complete in the backlog and are never read or answered.
    listener.listen(8)
    monkeypatch.setenv("AGENT_SANDBOX_MANAGER_URL", f"http://127.0.0.1:{listener.getsockname()[1]}")
    monkeypatch.setenv("AGENT_SANDBOX_MANAGER_TOKEN", "sandbox-manager-token")
    monkeypatch.setattr(host_service, "_HOST_BEAT_SANDBOX_MANAGER_TIMEOUT_S", 0.05)
    observed: list[Any] = []
    beat = threading.Thread(
        target=lambda: observed.append(host_service._retained_sandbox_heartbeat_rows(beat_client)),
        daemon=True,
    )
    try:
        beat.start()
        beat.join(timeout=10)
        assert not beat.is_alive(), "the host beat waited on the sandbox manager"
        # "Not observed this beat", never an authoritative empty list.
        assert observed == [None]
    finally:
        listener.close()


def test_residency_cleanup_waits_on_a_silent_sandbox_manager_no_longer_than_the_beat(
    monkeypatch, beat_client
):
    """The cleanup a beat's answer asks for runs on the same heartbeat thread.

    It still used the 180-second sandbox manager client, so a sandbox manager
    that never answered held the next beat for three minutes and the host went
    offline.
    """
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(8)
    monkeypatch.setenv("AGENT_SANDBOX_MANAGER_URL", f"http://127.0.0.1:{listener.getsockname()[1]}")
    monkeypatch.setenv("AGENT_SANDBOX_MANAGER_TOKEN", "sandbox-manager-token")
    monkeypatch.setattr(host_service, "_HOST_BEAT_SANDBOX_MANAGER_TIMEOUT_S", 0.05)
    beat = threading.Thread(
        target=host_service._handle_host_residencies_lost,
        args=([{"thread_id": "athr_1", "generation": 3}], beat_client),
        daemon=True,
    )
    try:
        beat.start()
        beat.join(timeout=10)
        assert not beat.is_alive(), "the host beat waited on the sandbox manager"
    finally:
        listener.close()


def test_residency_cleanup_leaves_the_rest_to_a_later_beat_once_its_time_is_spent(
    monkeypatch, beat_client
):
    """A slow sandbox manager gets one call per beat, not one ceiling per lost member.

    Each verdict is named again by every beat while the sandbox manager still
    reports the member live, so nothing is lost by stopping; waiting out one
    ceiling per member would hold the next beat past the host's offline
    threshold.
    """
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(time, "monotonic", lambda: clock.now)
    members = [{"thread_id": f"athr_{index}"} for index in range(3)]
    fenced: list[tuple[str, int]] = []

    class SandboxManager:
        def list(self):
            return [{"members": members}]

        def shared_residency_lost(self, thread_id, *, generation):
            fenced.append((thread_id, generation))
            # A call that used the whole ceiling before it was answered.
            clock.now += host_service._HOST_BEAT_SANDBOX_MANAGER_TIMEOUT_S
            raise SandboxManagerError(503, "shared Session Supervisor is unavailable")

        def close(self):
            pass

    timeouts: list[float | None] = []

    def sandbox_manager(*, timeout=None):
        timeouts.append(timeout)
        return SandboxManager()

    monkeypatch.setattr(host_service, "sandbox_manager_from_env", sandbox_manager)

    host_service._handle_host_residencies_lost(
        [{"thread_id": f"athr_{index}", "generation": index + 1} for index in range(3)],
        beat_client,
    )

    assert timeouts == [host_service._HOST_BEAT_SANDBOX_MANAGER_TIMEOUT_S]
    assert fenced == [("athr_0", 1)]


def test_residency_cleanup_fences_every_named_member_a_prompt_sandbox_manager_holds(
    monkeypatch, beat_client
):
    fenced: list[tuple[str, int]] = []
    sandbox_manager = SimpleNamespace(
        list=lambda: [{"members": [{"thread_id": "athr_1"}, {"thread_id": "athr_2"}]}],
        shared_residency_lost=lambda thread_id, *, generation: fenced.append(
            (thread_id, generation)
        ),
        close=Mock(),
    )
    monkeypatch.setattr(host_service, "sandbox_manager_from_env", lambda **_kwargs: sandbox_manager)

    host_service._handle_host_residencies_lost(
        [
            {"thread_id": "athr_1", "generation": 4},
            {"thread_id": "athr_gone", "generation": 1},
            {"thread_id": "athr_2", "generation": 7},
        ],
        beat_client,
    )

    assert fenced == [("athr_1", 4), ("athr_2", 7)]
    beat_client.close()
    sandbox_manager.close.assert_called_once()


@pytest.mark.parametrize("checkpoint", [{"checkpoint_id": "c" * 32}, "not-a-receipt", None])
def test_retained_heartbeat_forwards_the_latest_checkpoint_receipt(
    monkeypatch, beat_client, checkpoint
):
    supervisor = SimpleNamespace(
        list=lambda: [
            {
                "thread_id": "athr_source",
                "sandbox_id": "asbx_source",
                "container_id": "container-source",
                "generation": 1,
                "activation_generation": 1,
                "running": False,
                "members": [],
                "checkpoint": checkpoint,
            }
        ],
        close=Mock(),
    )
    monkeypatch.setattr(host_service, "sandbox_manager_from_env", lambda **_kwargs: supervisor)

    rows = host_service._retained_sandbox_heartbeat_rows(beat_client)

    assert rows is not None
    assert rows[0]["checkpoint"] == (checkpoint if isinstance(checkpoint, dict) else None)


def test_consecutive_beats_and_their_cleanup_share_one_client(monkeypatch, beat_client):
    """One client for the heartbeat thread: not a pool and a TLS context built every beat."""

    class SandboxManager:
        def __init__(self) -> None:
            self.listed = 0
            self.closed = 0

        def list(self) -> list[dict[str, Any]]:
            self.listed += 1
            return []

        def close(self) -> None:
            self.closed += 1

    built: list[tuple[dict[str, Any], SandboxManager]] = []

    def sandbox_manager(**kwargs: Any) -> SandboxManager:
        built.append((kwargs, SandboxManager()))
        return built[-1][1]

    monkeypatch.setattr(host_service, "sandbox_manager_from_env", sandbox_manager)

    for _ in range(3):
        assert host_service._retained_sandbox_heartbeat_rows(beat_client) == []
    host_service._handle_host_residencies_lost(
        [{"thread_id": "athr_1", "generation": 1}], beat_client
    )

    assert [kwargs for kwargs, _client in built] == [
        {"timeout": host_service._HOST_BEAT_SANDBOX_MANAGER_TIMEOUT_S}
    ]
    client = built[0][1]
    assert (client.listed, client.closed) == (4, 0)
    beat_client.close()
    assert client.closed == 1


def test_a_failed_beat_leaves_the_next_one_working_through_a_sandbox_manager_restart(
    monkeypatch, beat_client
):
    """A refused or unreachable call costs its own beat only, on the same client."""
    manager = _SandboxManagerProcess()
    manager.start()
    monkeypatch.setenv("AGENT_SANDBOX_MANAGER_URL", f"http://127.0.0.1:{manager.port}")
    monkeypatch.setenv("AGENT_SANDBOX_MANAGER_TOKEN", "sandbox-manager-token")
    built: list[dict[str, Any]] = []
    from_env = host_service.sandbox_manager_from_env

    def sandbox_manager(**kwargs: Any) -> Any:
        built.append(kwargs)
        return from_env(**kwargs)

    monkeypatch.setattr(host_service, "sandbox_manager_from_env", sandbox_manager)

    def observe() -> list[dict[str, Any]] | None:
        return host_service._retained_sandbox_heartbeat_rows(beat_client)

    try:
        assert observe() == []
        manager.status = 503
        assert observe() is None
        manager.status = 200
        assert observe() == []
        manager.stop()
        assert observe() is None
        assert observe() is None
        manager.start()
        assert observe() == []
        assert observe() == []
        # A restart between two beats: the pool holds the connection the old
        # process answered on, and the next beat must not be lost with it.
        manager.stop()
        manager.start()
        assert observe() == []
    finally:
        manager.stop()
    assert len(built) == 1


@pytest.mark.parametrize("missing", ["AGENT_SANDBOX_MANAGER_URL", "AGENT_SANDBOX_MANAGER_TOKEN"])
def test_a_beat_without_the_sandbox_manager_settings_is_unobserved_and_the_next_asks_again(
    monkeypatch, beat_client, missing
):
    """No client is kept for a beat that could not build one; the first beat that can, does."""
    manager = _SandboxManagerProcess()
    manager.start()
    monkeypatch.setenv("AGENT_SANDBOX_MANAGER_URL", f"http://127.0.0.1:{manager.port}")
    monkeypatch.setenv("AGENT_SANDBOX_MANAGER_TOKEN", "sandbox-manager-token")
    configured = os.environ[missing]
    monkeypatch.delenv(missing)
    try:
        assert host_service._retained_sandbox_heartbeat_rows(beat_client) is None
        # The cleanup an answer asks for is skipped the same way, not raised.
        host_service._handle_host_residencies_lost(
            [{"thread_id": "athr_1", "generation": 1}], beat_client
        )
        assert host_service._retained_sandbox_heartbeat_rows(beat_client) is None
        monkeypatch.setenv(missing, configured)
        assert host_service._retained_sandbox_heartbeat_rows(beat_client) == []
    finally:
        manager.stop()


def test_a_beat_in_flight_keeps_its_client_until_it_returns(monkeypatch):
    """The service's stop waits for the heartbeat thread only so long; it never closes under it."""
    listing, release = threading.Event(), threading.Event()
    client = SimpleNamespace(list=Mock(), close=Mock())

    def held_list() -> list[dict[str, Any]]:
        listing.set()
        assert release.wait(timeout=10)
        return []

    client.list.side_effect = held_list
    monkeypatch.setattr(host_service, "sandbox_manager_from_env", lambda **_kwargs: client)
    beat_client = host_service._HostBeatSandboxManager()
    observed: list[Any] = []
    beat = threading.Thread(
        target=lambda: observed.append(host_service._retained_sandbox_heartbeat_rows(beat_client)),
        daemon=True,
    )
    beat.start()
    assert listing.wait(timeout=10)
    beat_client.close()
    client.close.assert_not_called()
    release.set()
    beat.join(timeout=10)
    assert observed == [[]]
    client.close.assert_called_once()
    # A stopped service builds no other client: a beat after it is unobserved.
    assert host_service._retained_sandbox_heartbeat_rows(beat_client) is None
    client.close.assert_called_once()


def test_the_host_service_closes_its_beat_client_as_it_stops(service, monkeypatch):
    """Built at the first beat, kept for the next ones, and closed once with the heartbeat."""
    _identity, backend, _released = service

    class SandboxManager(_SettingsSandboxManager):
        def __init__(self) -> None:
            self.closed = 0

        def list(self) -> list[dict[str, Any]]:
            return []

        def close(self) -> None:
            self.closed += 1

    built: list[tuple[dict[str, Any], SandboxManager]] = []

    def sandbox_manager(**kwargs: Any) -> SandboxManager:
        built.append((kwargs, SandboxManager()))
        return built[-1][1]

    class Beating(FakeHeartbeat):
        def start(self) -> None:
            super().start()
            for _ in range(2):
                assert self.kwargs["retained_sandbox_beats"]() == []
            self.kwargs["on_residencies_lost"]([{"thread_id": "athr_1", "generation": 1}])

    monkeypatch.setattr(host_service, "sandbox_manager_from_env", sandbox_manager)
    monkeypatch.setattr(host_service, "HostHeartbeat", Beating)
    monkeypatch.setattr(host_service, "claim_payload", lambda **_k: runner_stop.STOPPING.set())

    assert _serve(backend, launch=lambda _p: LaunchResult(LAUNCH_STARTED, FakeHandle())) == 0

    beats = [
        client
        for kwargs, client in built
        if kwargs == {"timeout": host_service._HOST_BEAT_SANDBOX_MANAGER_TIMEOUT_S}
    ]
    assert len(beats) == 1
    assert beats[0].closed == 1
