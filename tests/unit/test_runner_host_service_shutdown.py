"""The host service stops what it started, in order, however it ends.

A runner starts several background services before it claims anything: the
settings client, the capacity sampler, the profiling policy sync, the retained
stop worker, the heartbeat. A clean shutdown stops them in one order, and a
failure part-way through starting must still stop the ones already running.
"""

from __future__ import annotations

from typing import Any

import pytest
from tests.support.runner_fakes import NoRuntimeDownloads

from cloud_agent_host.container.sandbox import ProcessBackend
from cloud_agent_host.service import host_capabilities, host_service, runner_stop
from cloud_agent_host.service.enrollment import HostIdentity
from cloud_agent_shared import shared_protocol
from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicy


class _Recorder:
    """A service that writes its name into ``events`` when it is stopped."""

    def __init__(self, name: str, events: list[str]) -> None:
        self.name = name
        self.events = events

    def stop(self, *_args: Any) -> None:
        self.events.append(f"{self.name}.stop")

    def close(self) -> None:
        self.events.append(f"{self.name}.close")


class _SettingsClient(_Recorder):
    def apply_host_settings(self, settings: dict[str, int]) -> dict[str, object]:
        return {"applied": dict(settings), "local": {}}

    def apply_sandbox_archive_settings(self, settings: dict[str, Any]) -> dict[str, int]:
        return {"applied_revision": int(settings["revision"])}


class _PolicySync(_Recorder):
    fail_install = False
    fail_stop = False

    def __init__(self, events: list[str], **_kwargs: Any) -> None:
        super().__init__("policy_sync", events)

    def install(self) -> None:
        if _PolicySync.fail_install:
            raise RuntimeError("policy store unavailable")

    def start(self) -> None:
        self.events.append("policy_sync.start")

    def stop(self, *_args: Any) -> None:
        super().stop()
        if _PolicySync.fail_stop:
            raise RuntimeError("policy sync would not close")


class _Heartbeat(_Recorder):
    fail = False
    fail_stop = False

    def __init__(self, events: list[str], **kwargs: Any) -> None:
        if _Heartbeat.fail:
            raise RuntimeError("heartbeat could not be built")
        super().__init__("heartbeat", events)
        self.identity: HostIdentity = kwargs["identity"]
        self.removed = __import__("threading").Event()

    @property
    def claimable(self) -> bool:
        return True

    @property
    def credential(self) -> str:
        return self.identity.credential

    def start(self) -> None:
        # The loop stops at its first check: these tests are about what
        # surrounds it, not what it claims.
        runner_stop.STOPPING.set()

    def stop(self, *_args: Any) -> None:
        super().stop()
        if _Heartbeat.fail_stop:
            raise RuntimeError("heartbeat would not stop")

    def wake(self) -> None:
        pass


@pytest.fixture
def events(monkeypatch) -> list[str]:
    """``run_forever`` with every background service replaced by a recorder."""
    runner_stop.STOPPING.clear()
    _PolicySync.fail_install = False
    _PolicySync.fail_stop = False
    _Heartbeat.fail = False
    _Heartbeat.fail_stop = False
    recorded: list[str] = []
    monkeypatch.setenv("AGENT_DEPLOYMENT_SHA", "sha")
    monkeypatch.setenv("AGENT_HOST_SLOTS", "3")
    identity = HostIdentity(
        host="host-a",
        credential="host-cred",
        status="online",
        sandbox_archive_settings=SandboxArchivePolicy().as_dict(),
    )
    monkeypatch.setattr(host_service, "ensure_enrolled", lambda **_kw: identity)
    clients = iter(("settings_client", "policy_client"))
    monkeypatch.setattr(
        host_service, "sandbox_manager_from_env", lambda: _SettingsClient(next(clients), recorded)
    )
    monkeypatch.setattr(
        host_service, "_start_host_capacity_collector", lambda _b: _Recorder("capacity", recorded)
    )
    monkeypatch.setattr(
        host_service, "ProfilingPolicySync", lambda **kw: _PolicySync(recorded, **kw)
    )
    monkeypatch.setattr(host_service, "HostHeartbeat", lambda **kw: _Heartbeat(recorded, **kw))
    monkeypatch.setattr(host_service, "RuntimeDownloads", NoRuntimeDownloads)
    for module in (host_service, host_capabilities):
        monkeypatch.setattr(
            module,
            "_shared_live_host_capabilities",
            lambda _b, _s: [shared_protocol.SHARED_SANDBOX_CAPABILITY],
        )
    yield recorded
    runner_stop.STOPPING.clear()


def _serve() -> int:
    backend = ProcessBackend(acknowledged_unsafe=True)
    backend.preflight = lambda **_kw: None  # type: ignore[method-assign]
    return host_service.run_forever(
        base_url="http://control",
        worker_id="runner-a",
        backend=backend,
        host="host-a",
        spawn_turn=lambda _payload: pytest.fail("nothing is claimed"),
        tick_s=0.0,
    )


def _stops(events: list[str]) -> list[str]:
    return [event for event in events if event.endswith((".stop", ".close"))]


def test_a_clean_shutdown_stops_the_heartbeat_first_and_the_settings_client_last(events):
    assert _serve() == 0

    # The policy sync owns the second client, so its own stop closes that one.
    assert _stops(events) == [
        "heartbeat.stop",
        "policy_sync.stop",
        "capacity.stop",
        "settings_client.close",
    ]


def test_a_failure_while_starting_still_stops_what_already_started(events):
    _Heartbeat.fail = True

    with pytest.raises(RuntimeError, match="heartbeat could not be built"):
        _serve()

    assert _stops(events) == ["policy_sync.stop", "capacity.stop", "settings_client.close"]


def test_a_policy_sync_that_cannot_install_is_closed_and_the_host_still_serves(events):
    _PolicySync.fail_install = True

    assert _serve() == 0

    # Closed where it failed, and never started or stopped again.
    assert _stops(events) == [
        "policy_sync.stop",
        "heartbeat.stop",
        "capacity.stop",
        "settings_client.close",
    ]
    assert "policy_sync.start" not in events


def test_a_stop_that_raises_does_not_keep_the_rest_running(events):
    _Heartbeat.fail_stop = True

    with pytest.raises(RuntimeError, match="heartbeat would not stop"):
        _serve()

    assert _stops(events) == [
        "heartbeat.stop",
        "policy_sync.stop",
        "capacity.stop",
        "settings_client.close",
    ]


def test_a_policy_sync_that_cannot_install_or_close_still_lets_the_host_serve(events):
    _PolicySync.fail_install = True
    _PolicySync.fail_stop = True

    assert _serve() == 0
    assert _stops(events) == [
        "policy_sync.stop",
        "heartbeat.stop",
        "capacity.stop",
        "settings_client.close",
    ]
