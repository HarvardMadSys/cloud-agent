"""What a heartbeat stores and answers: its address, its residencies, its configuration."""

from __future__ import annotations

from typing import Any

import pytest

# Imported pytest fixtures are intentionally named by test parameters.
# ruff: noqa: F811
from tests.unit.test_host_pool_api import (  # noqa: F401 - shared pytest fixtures
    _enroll,
    _live_group,
    client,
    residency_client,
)


async def test_a_heartbeat_names_its_address_only_as_sandbox_manager_url(client):
    """A beat that carries ``broker_url`` instead reports no address."""
    async_client, store = client
    credential = await _enroll(async_client, store)

    response = await async_client.post(
        "/v1/agent/host/heartbeat",
        json={"broker_url": "http://sandbox-manager-a:8092"},
        headers={"Authorization": f"Bearer {credential}"},
    )

    assert response.status_code == 200, response.text
    assert store.rows["runner-a"]["sandbox_manager_url"] == "http://sandbox_manager.test:8092"


async def test_a_residency_two_groups_report_is_renewed_once_and_lost_once(residency_client):
    """A member that two retained groups both report is still one residency."""
    client, store = residency_client
    credential = await _enroll(client, store)
    store.beat_extends = {("th-1", 1)}  # th-gone is not extended, so it is lost
    group = _live_group(("th-1", 1), ("th-gone", 4))
    second = {**group, "sandbox_id": "asbx_2", "container_id": "fedcba9876543210"}

    response = await client.post(
        "/v1/agent/host/heartbeat",
        json={"retained_sandboxes": [group, second]},
        headers={"Authorization": f"Bearer {credential}"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["residencies_lost"] == [{"thread_id": "th-gone", "generation": 4}]


_TOO_WIDE = 2**63


@pytest.mark.parametrize(
    "bad",
    [
        {"generation": _TOO_WIDE},
        {"activation_generation": _TOO_WIDE},
        {"thread_id": "th\x00"},
        {"container_id": "0123456789abcde\x00"},
    ],
    ids=lambda bad: next(iter(bad)),
)
async def test_a_sandbox_a_beat_cannot_store_costs_the_others_nothing(
    residency_client, caplog, bad: dict[str, Any]
):
    """A refused beat renews no lease, so every chat on the host would lose its work."""
    client, store = residency_client
    credential = await _enroll(client, store)
    store.beat_extends = {("th-1", 1)}
    good = _live_group(("th-1", 1))
    other = {**_live_group(("th-2", 1)), "sandbox_id": "asbx_2", **bad}

    with caplog.at_level("WARNING"):
        response = await client.post(
            "/v1/agent/host/heartbeat",
            json={"retained_sandboxes": [other, good]},
            headers={"Authorization": f"Bearer {credential}"},
        )

    assert response.status_code == 200, response.text
    # The good sandbox's member was renewed; the other was not asked about.
    assert response.json()["residencies_lost"] == []
    (dropped,) = [r for r in caplog.records if r.getMessage() == "agent_host_beat_rows_dropped"]
    assert (dropped.row, dropped.dropped) == ("RetainedSandboxBeat", 1)
    assert dropped.first_refusal.startswith(f"{next(iter(bad))}:")


@pytest.mark.parametrize(
    "bad",
    [
        {"residency_generation": _TOO_WIDE},
        {"process_generation": _TOO_WIDE},
        {"thread_id": "th\x00"},
    ],
    ids=lambda bad: next(iter(bad)),
)
async def test_a_member_a_beat_cannot_store_costs_its_group_nothing(
    residency_client, bad: dict[str, Any]
):
    client, store = residency_client
    credential = await _enroll(client, store)
    group = _live_group(("th-1", 1), ("th-gone", 4), ("th-bad", 1))
    group["members"][2].update(bad)

    response = await client.post(
        "/v1/agent/host/heartbeat",
        json={"retained_sandboxes": [group]},
        headers={"Authorization": f"Bearer {credential}"},
    )

    assert response.status_code == 200, response.text
    assert {row["thread_id"] for row in response.json()["residencies_lost"]} == {"th-1", "th-gone"}


async def test_a_heartbeat_only_overwrites_what_it_carries(client):
    """A liveness-only beat must not blank what enrollment declared."""
    async_client, store = client
    credential = await _enroll(async_client, store, slots_total=4, capabilities=["kata"])

    await async_client.post(
        "/v1/agent/host/heartbeat", json={}, headers={"Authorization": f"Bearer {credential}"}
    )

    assert store.rows["runner-a"]["slots_total"] == 4
    assert store.rows["runner-a"]["capabilities"] == ["kata"]


async def test_a_heartbeat_names_the_saved_registry_and_keeps_the_hosts_report(client, monkeypatch):
    """Every host is told the one registry, and says which one it uses (WP2)."""
    from cloud_agent import settings

    async_client, store = client
    credential = await _enroll(async_client, store)
    monkeypatch.setenv("AGENT_RUNTIME_REGISTRY_URL", "https://npm.example.org/")
    settings.reset_settings()
    response = await async_client.post(
        "/v1/agent/host/heartbeat",
        json={"config_reports": {"runtime_registry_url": "", "unknown": "x"}},
        headers={"Authorization": f"Bearer {credential}"},
    )
    assert response.status_code == 200
    assert response.json()["runtime_registry_url"] == "https://npm.example.org"
    assert store.rows["runner-a"]["config_reports"] == {"runtime_registry_url": ""}
