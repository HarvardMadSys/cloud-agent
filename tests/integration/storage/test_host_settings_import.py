"""A host's own values move into admin settings once, then obey resets."""

from __future__ import annotations

import asyncpg
import pytest
from tests.support.audit import BY_ADMIN
from tests.support.configuration import save_settings
from tests.support.db import db_config

from cloud_agent.domain.host_pool import hash_secret
from cloud_agent_host.service.runtime_settings import RuntimeSettings
from cloud_agent_shared.host_settings import RUNNER_SETTING_KEYS, default_values, merge_admin_values

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _imported(_store, host: str) -> bool:
    conn = await asyncpg.connect(**db_config())
    try:
        return await conn.fetchval(
            "SELECT settings_imported FROM agent_runner_hosts WHERE host = $1", host
        )
    finally:
        await conn.close()


async def test_custom_environment_is_imported_once_and_reset_uses_the_default(upgrade_store):
    hosts = upgrade_store.host_pool
    credential = hash_secret("legacy")
    await hosts.register_host(host="runner-a", credential_hash=credential)
    legacy = {
        **default_values(RUNNER_SETTING_KEYS),
        "agent_timeout_s": 10800.0,
        "chat_idle_timeout_s": 600,
        "terminal_input_max_kib": True,
        "unknown": 3,
    }
    # A beat that carries no report leaves the import open for the one that does.
    await hosts.record_host_heartbeat(host="runner-a", credential_hash=credential)
    assert not await _imported(upgrade_store, "runner-a")

    first = await hosts.record_host_heartbeat(
        host="runner-a", credential_hash=credential, settings_local=legacy
    )

    assert first["settings_desired"] == {"agent_timeout_s": 10800, "chat_idle_timeout_s": 600}
    assert await _imported(upgrade_store, "runner-a")
    runtime = RuntimeSettings(legacy)
    runtime.apply(merge_admin_values((await hosts.host_settings())[1], first["settings_desired"]))
    assert runtime.turn_settings()["agent_timeout_s"] == 10800

    await hosts.set_runner_host_settings(
        host="runner-a", changes={"agent_timeout_s": None, "chat_idle_timeout_s": None}, **BY_ADMIN
    )
    later = await hosts.record_host_heartbeat(
        host="runner-a", credential_hash=credential, settings_local=legacy
    )
    assert later["settings_desired"] == {}
    runtime.apply(merge_admin_values((await hosts.host_settings())[1], later["settings_desired"]))
    assert runtime.turn_settings() == default_values(RUNNER_SETTING_KEYS)


async def test_a_former_default_is_not_taken_for_a_value_somebody_chose(upgrade_store):
    """A server of an earlier release gets the new default, and keeps what was set on it."""
    hosts = upgrade_store.host_pool
    desired = {}
    for host, reserve in (("runner-a", 1024), ("runner-b", 2048)):
        await hosts.register_host(host=host, credential_hash=hash_secret(host))
        local = {**default_values(RUNNER_SETTING_KEYS), "storage_min_available_mib": reserve}
        answer = await hosts.record_host_heartbeat(
            host=host, credential_hash=hash_secret(host), settings_local=local
        )
        desired[host] = answer["settings_desired"]
    assert desired == {"runner-a": {}, "runner-b": {"storage_min_available_mib": 2048}}


async def test_partial_runner_report_waits_for_the_sandbox_managers_legacy_settings(upgrade_store):
    hosts = upgrade_store.host_pool
    credential = hash_secret("legacy")
    await hosts.register_host(
        host="runner-a", credential_hash=credential, sandbox_manager_url="http://sandbox_manager"
    )
    runner_local = {**default_values(RUNNER_SETTING_KEYS), "agent_timeout_s": 10800}
    first = await hosts.record_host_heartbeat(host="runner-a", settings_local=runner_local)
    assert first["settings_desired"] == {"agent_timeout_s": 10800}
    assert not await _imported(upgrade_store, "runner-a")

    full_local = {**default_values(), **runner_local, "terminal_max_sessions": 99}
    second = await hosts.record_host_heartbeat(host="runner-a", settings_local=full_local)
    assert second["settings_desired"] == {"agent_timeout_s": 10800, "terminal_max_sessions": 99}
    assert await _imported(upgrade_store, "runner-a")

    third = await hosts.record_host_heartbeat(
        host="runner-a", settings_local={**full_local, "terminal_max_sessions": 120}
    )
    assert third["settings_desired"] == second["settings_desired"]


async def test_delayed_report_with_an_old_credential_cannot_import_environment_settings(
    upgrade_store,
):
    hosts = upgrade_store.host_pool
    old = hash_secret("old")
    await hosts.register_host(host="runner-a", credential_hash=old)
    await hosts.register_host(host="runner-a", credential_hash=hash_secret("new"))

    row = await hosts.record_host_heartbeat(
        host="runner-a",
        credential_hash=old,
        settings_local={**default_values(RUNNER_SETTING_KEYS), "agent_timeout_s": 10800},
    )

    # The whole beat is refused for the replaced credential, import included.
    assert row is None
    assert (await hosts.get_host(host="runner-a"))["settings_desired"] == {}
    assert not await _imported(upgrade_store, "runner-a")


@pytest.mark.parametrize("global_change", [False, True])
async def test_admin_reset_preserves_unrelated_values_from_a_late_sandbox_manager_report(
    upgrade_store, global_change
):
    hosts = upgrade_store.host_pool
    await hosts.register_host(
        host="runner-a",
        credential_hash=hash_secret("legacy"),
        sandbox_manager_url="http://sandbox_manager",
    )
    runner_local = default_values(RUNNER_SETTING_KEYS)
    await hosts.record_host_heartbeat(host="runner-a", settings_local=runner_local)
    assert not await _imported(upgrade_store, "runner-a")

    saved = {"agent_timeout_s": 900, "terminal_max_sessions": 32}
    for changes in (saved, dict.fromkeys(saved)):
        if global_change:
            await save_settings(upgrade_store, "servers", changes, reviewed=None)
        else:
            await hosts.set_runner_host_settings(host="runner-a", changes=changes, **BY_ADMIN)
    assert not await _imported(upgrade_store, "runner-a")

    full_local = {
        **default_values(),
        "agent_timeout_s": 10800,
        "terminal_max_sessions": 99,
        "terminal_idle_ttl_s": 900,
    }
    row = await hosts.record_host_heartbeat(host="runner-a", settings_local=full_local)
    assert row["settings_desired"] == {"terminal_idle_ttl_s": 900}
    assert await _imported(upgrade_store, "runner-a")
    effective = merge_admin_values((await hosts.host_settings())[1], row["settings_desired"])
    assert effective["agent_timeout_s"] == 7200
    assert effective["terminal_max_sessions"] == 64
    assert effective["terminal_idle_ttl_s"] == 900


async def test_global_reset_protects_future_hosts_without_discarding_other_legacy_values(
    upgrade_store,
):
    hosts = upgrade_store.host_pool
    await save_settings(upgrade_store, "servers", {"agent_timeout_s": 900}, reviewed=0)
    await save_settings(upgrade_store, "servers", {"agent_timeout_s": None}, reviewed=1)
    await hosts.register_host(host="new-runner", credential_hash=hash_secret("legacy"))
    row = await hosts.record_host_heartbeat(
        host="new-runner",
        settings_local={
            **default_values(RUNNER_SETTING_KEYS),
            "agent_timeout_s": 10800,
            "source_import_max_mib": 4096,
        },
    )
    assert row["settings_desired"] == {"source_import_max_mib": 4096}
    assert await _imported(upgrade_store, "new-runner")
    conn = await asyncpg.connect(**db_config())
    try:
        assert await conn.fetchval(
            "SELECT host_settings_import_excluded FROM agent_runner_policy WHERE id"
        ) == ["agent_timeout_s"]
    finally:
        await conn.close()


async def test_a_host_reports_the_registry_it_downloads_from(upgrade_store):
    hosts = upgrade_store.host_pool
    credential = hash_secret("legacy")
    await hosts.register_host(host="runner-a", credential_hash=credential)
    first = await hosts.record_host_heartbeat(host="runner-a", credential_hash=credential)
    assert first["config_reports"] == {}
    second = await hosts.record_host_heartbeat(
        host="runner-a",
        credential_hash=credential,
        config_reports={"runtime_registry_url": "https://npm.example.org"},
    )
    assert second["config_reports"] == {"runtime_registry_url": "https://npm.example.org"}
    # A beat without the report leaves it in place.
    third = await hosts.record_host_heartbeat(host="runner-a", credential_hash=credential)
    assert third["config_reports"] == {"runtime_registry_url": "https://npm.example.org"}
    listed = {row["host"]: row for row in await hosts.list_runner_hosts()}
    assert listed["runner-a"]["config_reports"]["runtime_registry_url"] == (
        "https://npm.example.org"
    )
    # The Agents page reads it from its own snapshot.
    _, _, snapshot = await hosts.runtime_upgrade_snapshot()
    assert snapshot[0]["config_reports"] == {"runtime_registry_url": "https://npm.example.org"}
