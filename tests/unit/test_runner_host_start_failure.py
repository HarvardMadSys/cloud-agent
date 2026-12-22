"""A host service whose last start steps, or whose profiling sync, fail.

``test_runner_host_service_shutdown`` covers a heartbeat that cannot be built and
a policy sync that cannot install. These cover a failure after the heartbeat has
started, which must stop it too, and a sync that cannot be built at all.
"""

from __future__ import annotations

from typing import Any

import pytest
from tests.unit.test_runner_host_service import (
    FakeHandle,
    FakeHeartbeat,
    _serve,
    _SettingsSandboxManager,
    service as service,
)

from cloud_agent_host.service import host_service, runner_stop
from cloud_agent_host.service.host_runtime import LAUNCH_STARTED, LaunchResult


def _launch(_payload: dict[str, Any]) -> LaunchResult:
    return LaunchResult(LAUNCH_STARTED, FakeHandle())


class _StartFailed(Exception):
    """Raised by the step under test."""


def _fail(*_args: Any, **_kwargs: Any) -> Any:
    raise _StartFailed


@pytest.mark.parametrize(
    ("failing", "stopped"),
    [
        ("_drain_on_sigterm", ["heartbeat", "policy", "capacity", "sandbox manager"]),
        ("keepalive_client", ["heartbeat", "policy", "capacity", "sandbox manager"]),
    ],
)
def test_a_failure_after_the_heartbeat_started_stops_it_too(service, monkeypatch, failing, stopped):
    _identity, backend, _released = service
    events: list[str] = []

    class Heartbeat(FakeHeartbeat):
        def stop(self) -> None:
            events.append("heartbeat")

    class Capacity:
        def latest(self) -> tuple[None, None]:
            return None, None

        def stop(self) -> None:
            events.append("capacity")

    class Policy:
        def __init__(self, **_kwargs: Any) -> None:
            """Take what the real sync takes."""

        def install(self) -> None:
            """Install nothing."""

        def start(self) -> None:
            """Start no thread."""

        def stop(self) -> None:
            events.append("policy")

    class SandboxManager(_SettingsSandboxManager):
        def close(self) -> None:
            events.append("sandbox manager")

    monkeypatch.setattr(host_service, "HostHeartbeat", Heartbeat)
    monkeypatch.setattr(host_service, "_start_host_capacity_collector", lambda _b: Capacity())
    monkeypatch.setattr(host_service, "ProfilingPolicySync", Policy)
    monkeypatch.setattr(host_service, "sandbox_manager_from_env", SandboxManager)
    monkeypatch.setattr(host_service, failing, _fail)

    with pytest.raises(_StartFailed):
        _serve(backend, launch=_launch)

    assert events == stopped


def test_a_profiling_sync_that_cannot_be_built_closes_its_sandbox_manager_client(
    service, monkeypatch
):
    """The host serves on without it, so nothing later would close it."""
    _identity, backend, _released = service
    made: list[Any] = []
    open_when_claiming: list[int] = []

    class SandboxManager(_SettingsSandboxManager):
        def __init__(self) -> None:
            self.closed = False
            made.append(self)

        def close(self) -> None:
            self.closed = True

    def claim(**_kwargs: Any) -> None:
        open_when_claiming.append(sum(not client.closed for client in made))
        runner_stop.STOPPING.set()

    monkeypatch.setattr(host_service, "sandbox_manager_from_env", SandboxManager)
    monkeypatch.setattr(host_service.ProfilingPolicySync, "__init__", _fail)
    monkeypatch.setattr(host_service, "claim_payload", claim)

    assert _serve(backend, launch=_launch) == 0
    assert len(made) == 2, "one client for the settings and one for profiling"
    assert open_when_claiming == [1], "only the settings client is still in use"
    assert all(client.closed for client in made)
