"""Host settings and configuration added for frontend management (WP2)."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from tests.unit.test_agent_runner import (
    _configure_host,
    _stamp,
)
from tests.unit.test_runner_host_service import service as service

from cloud_agent import settings
from cloud_agent.application.compute import runtime_upgrades
from cloud_agent.schemas.hosts import HostHeartbeatRequest
from cloud_agent_host import control_plane_client, local_settings
from cloud_agent_host.cli_versions.runtime_downloads import RuntimeDownloads
from cloud_agent_host.container.sandbox import ContainerBackend
from cloud_agent_host.service import attempt_lease, host_capabilities, host_service, runner_stop
from cloud_agent_host.service.runtime_settings import RuntimeSettings
from cloud_agent_host.turn import turn_child
from cloud_agent_shared.host_settings import (
    HOST_SETTINGS_BY_KEY,
    RUNNER_SETTING_KEYS,
    validate_admin_change,
)


@pytest.fixture(autouse=True)
def _no_snapshot():
    settings.reset_settings()
    yield
    settings.reset_settings()


def test_the_lease_is_a_bounded_runner_setting() -> None:
    lease = HOST_SETTINGS_BY_KEY["lease_ttl_s"]
    assert lease.env == "AGENT_LEASE_TTL"
    assert lease.scope == "runner"
    assert "lease_ttl_s" in RUNNER_SETTING_KEYS
    # A renewal is sent one interval after the last and may take a whole request timeout.
    unrenewable = attempt_lease.HEARTBEAT_INTERVAL_S + control_plane_client._HEARTBEAT_TIMEOUT_S
    assert lease.minimum > unrenewable
    assert lease.maximum == 900
    with pytest.raises(ValueError, match="Move a turn after silence of"):
        validate_admin_change({"lease_ttl_s": 40})
    assert validate_admin_change({"lease_ttl_s": 300}) == {"lease_ttl_s": 300}


def test_the_local_lease_is_reported_and_an_admin_value_replaces_it(monkeypatch) -> None:
    monkeypatch.setenv("AGENT_LEASE_TTL", "300")
    local = local_settings._runner_local_settings()
    assert local["lease_ttl_s"] == 300.0
    runtime = RuntimeSettings(local)
    assert runtime.turn_settings()["lease_ttl_s"] == 300.0
    runtime.apply({**local, "lease_ttl_s": 600})
    assert runtime.turn_settings()["lease_ttl_s"] == 600
    applied, reported_local = runtime.report()
    assert applied["lease_ttl_s"] == 600
    assert reported_local["lease_ttl_s"] == 300.0


def test_a_claim_asks_for_the_admin_lease(service, monkeypatch) -> None:
    monkeypatch.setenv("AGENT_LEASE_TTL", "300")
    identity, backend, _released = service
    identity.settings = {"lease_ttl_s": 600}
    asked: list[float] = []

    def claim(**kwargs: Any) -> None:
        asked.append(kwargs["lease_ttl"])
        runner_stop.STOPPING.set()

    monkeypatch.setattr(host_service, "claim_payload", claim)
    host_service.run_forever(
        base_url="http://control", worker_id="runner-a", backend=backend, host="host-a", tick_s=0.0
    )

    assert asked == [600]


def test_a_handed_over_turn_keeps_the_lease_it_was_claimed_with() -> None:
    """The child renews with the lease the parent's claim asked for."""
    settings_seen = turn_child._turn_host_settings({"lease_ttl_s": 480, "agent_timeout_s": 900})
    assert settings_seen["lease_ttl_s"] == 480.0


@pytest.mark.parametrize("key", ["restore_points_per_sandbox", "sandbox_disk_mib"])
@pytest.mark.parametrize("admin", [0, 3])
def test_a_turn_runs_with_the_admin_value_even_when_it_is_zero(monkeypatch, key, admin) -> None:
    monkeypatch.setenv(HOST_SETTINGS_BY_KEY[key].env, "20")
    runtime = RuntimeSettings(local_settings._runner_local_settings())
    runtime.apply({key: admin})
    assert runtime.report()[0][key] == admin

    turn = turn_child._turn_host_settings(runtime.turn_settings())

    assert local_settings.host_setting(key, turn) == admin


def test_a_zero_the_setting_does_not_allow_is_read_from_the_environment(monkeypatch) -> None:
    monkeypatch.setenv("AGENT_LEASE_TTL", "300")
    turn = turn_child._turn_host_settings({"lease_ttl_s": 0})
    assert local_settings.host_setting("lease_ttl_s", turn) == 300


@pytest.mark.parametrize("raw", ["500", "eight"])
def test_an_unusable_local_capacity_is_the_default(monkeypatch, raw) -> None:
    monkeypatch.setenv("AGENT_SHARED_RESIDENT_CAPACITY", raw)
    assert local_settings.host_setting("shared_resident_capacity", None) == 8


def test_a_usable_local_capacity_is_kept(monkeypatch) -> None:
    monkeypatch.setenv("AGENT_SHARED_RESIDENT_CAPACITY", "16")
    assert local_settings.host_setting("shared_resident_capacity", None) == 16


def test_an_out_of_range_local_capacity_no_longer_withholds_shared_live(monkeypatch) -> None:
    """The P1 debt: a bad bootstrap value hid the host from shared-live placement."""
    _configure_host(monkeypatch)
    monkeypatch.setenv("AGENT_SHARED_RESIDENT_CAPACITY", "500")
    capabilities = host_capabilities._shared_live_host_capabilities(
        ContainerBackend(image="img"), _stamp()
    )
    assert "shared-sandbox-v1" in capabilities


def _downloads(registry: str | None = None) -> RuntimeDownloads:
    return RuntimeDownloads(
        docker="docker",
        image="img",
        namespace="ns",
        image_menu=dict,
        registry=registry,
    )


def test_the_downloader_adopts_the_answered_registry_and_reports_it() -> None:
    downloads = _downloads("https://env.example.org")
    # Until the first answer, the environment's value.
    assert downloads.registry_report() == {"runtime_registry_url": "https://env.example.org"}
    assert downloads.set_registry("https://npm.example.org/") is True
    assert downloads.registry_report() == {"runtime_registry_url": "https://npm.example.org"}
    assert downloads.set_registry("https://npm.example.org") is False
    # Empty is the public registry: no npm_config_registry override.
    assert downloads.set_registry("") is True
    assert downloads.registry_report() == {"runtime_registry_url": ""}


def test_the_heartbeat_keeps_only_known_bounded_config_reports() -> None:
    body = HostHeartbeatRequest.model_validate(
        {
            "config_reports": {
                "runtime_registry_url": "https://npm.example.org",
                "unknown_report": "x",
                "runtime_registry_url_extra": 3,
            }
        }
    )
    assert body.config_reports == {"runtime_registry_url": "https://npm.example.org"}
    assert HostHeartbeatRequest.model_validate({}).config_reports is None
    too_long = HostHeartbeatRequest.model_validate(
        {"config_reports": {"runtime_registry_url": "https://" + "a" * 3000}}
    )
    assert too_long.config_reports == {}


def _hosts(*reports: dict[str, str] | None, status: str = "online") -> list[dict[str, Any]]:
    return [
        {"host": f"runner-{index}", "status": status, "config_reports": report}
        for index, report in enumerate(reports)
    ]


def test_with_the_public_registry_saved_a_host_without_a_report_is_not_lagging(
    monkeypatch,
) -> None:
    monkeypatch.delenv("AGENT_RUNTIME_REGISTRY_URL", raising=False)
    assert runtime_upgrades.registry_url() == "https://registry.npmjs.org"
    assert runtime_upgrades.registry_lagging_hosts(_hosts(None, {"runtime_registry_url": ""})) == []
    assert runtime_upgrades.registry_lagging_hosts(
        _hosts({"runtime_registry_url": "https://other.example.org"})
    ) == ["runner-0"]


def test_with_another_registry_saved_only_hosts_reporting_it_are_current(monkeypatch) -> None:
    row = settings.initial_settings()
    row.update(settings.encode_changes({"runtime_registry_url": "https://npm.example.org/"}))
    settings.apply_settings(1, row)
    assert runtime_upgrades.registry_url() == "https://npm.example.org"
    hosts = _hosts(
        {"runtime_registry_url": "https://npm.example.org"},
        {"runtime_registry_url": ""},
    )
    assert runtime_upgrades.registry_lagging_hosts(hosts) == ["runner-1"]
    # Offline hosts are not waited for.
    assert (
        runtime_upgrades.registry_lagging_hosts(
            _hosts({"runtime_registry_url": ""}, status="offline")
        )
        == []
    )


def test_a_host_that_downloads_nothing_is_not_waited_for(monkeypatch) -> None:
    """Only a container backend downloads versions, and only it reports a registry."""
    row = settings.initial_settings()
    row.update(settings.encode_changes({"runtime_registry_url": "https://npm.example.org/"}))
    settings.apply_settings(1, row)
    assert runtime_upgrades.registry_lagging_hosts(_hosts(None, {})) == []


@pytest.mark.asyncio
async def test_an_answer_is_cached_under_the_registry_it_came_from() -> None:
    """Switching registry mid-request must not file A's answer under B."""
    asked: list[str] = []

    def save(url: str) -> None:
        row = settings.initial_settings()
        row.update(settings.encode_changes({"runtime_registry_url": url}))
        settings.apply_settings(len(asked) + 2, row)

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.host)
        if request.url.host == "a.example.org":
            save("https://b.example.org")  # saved while A's request is in flight
        if request.url.path.endswith("/latest"):
            return httpx.Response(200, json={"version": f"1.0.{len(asked)}"})
        return httpx.Response(200, json={"versions": {f"1.0.{len(asked)}": {}}})

    save("https://a.example.org")
    client = runtime_upgrades.RegistryClient(transport=httpx.MockTransport(answer))
    await client.latest("pkg")
    await client.latest("pkg")
    save("https://a.example.org")
    await client.versions("pkg")
    await client.versions("pkg")
    assert asked == ["a.example.org", "b.example.org", "a.example.org", "b.example.org"]
