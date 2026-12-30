"""The autoscaling pool grows with one provider: CloudLab or Chameleon."""

from __future__ import annotations

import pytest
from tests.support.configuration import CLOUDLAB_POOL, save_pool, save_settings

from cloud_agent.domain.chameleon import CHAMELEON_SANDBOX_STORAGE_PATH
from cloud_agent.domain.configuration import SettingsRefused

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _connections(store) -> None:
    for connection_id, provider_id in (
        ("chi-account", "chameleon"),
        ("lab-account", "cloudlab"),
        ("deploy-key", "existing_ssh"),
    ):
        await store.compute_resources.save_connection(
            connection_id=connection_id,
            name=connection_id,
            provider_id=provider_id,
            configuration={},
            secret_ciphertext="ciphertext",
            masked_summary="configured",
            status="verified",
        )
    # The one SSH key every server signs in with.
    await save_settings(store, "compute", {"ssh_connection_id": "deploy-key"})


_CHAMELEON = {
    "enabled": True,
    "provider_id": "chameleon",
    "max_hosts": 1,
    "connection_id": "chi-account",
    "chameleon.duration": 24,
    "chameleon.ssh_username": "cc",
    "chameleon.node_types": "compute_zen3",
    "deployment_profiles": "route-a",
}
_CLOUDLAB = {
    **CLOUDLAB_POOL,
    "provider_id": "cloudlab",
    "connection_id": "lab-account",
    "deployment_profiles": "route-a",
}


async def _refused(store, changes) -> list[tuple[str, str]]:
    with pytest.raises(SettingsRefused) as refused:
        await save_pool(store, changes)
    return [(one.key, one.message) for one in refused.value.refusals]


async def test_a_chameleon_pool_creates_chameleon_servers(host_pool_db, host_pool_store):
    repo = host_pool_store.compute_resources
    await _connections(host_pool_store)
    # A path the setup carries was chosen for another machine.
    saved = await save_pool(
        host_pool_store, _CHAMELEON, setups={"route-a": {"sandbox_storage_path": "/mydata"}}
    )
    assert saved["policy"]["provider_id"] == "chameleon"
    # A saved policy keeps its own values: defaults changed later are not the pool's.
    later = {"duration": 1, "ssh_username": "later", "node_types": "changed_later"}
    await save_settings(
        host_pool_store, "compute", {f"chameleon.{key}": value for key, value in later.items()}
    )

    queued = await repo.create_autoscale_allocation_operation(
        expected_revision=1,
        expected_generation=1,
        request_id="chameleon-up",
        fingerprint="chameleon-up",
        name="pool member",
        parameters={},
        requested_by="system:cloudlab-autoscaler",
        decision={"action": "scale_up"},
        cooldown_seconds=60,
    )
    allocation = await repo.get_allocation(queued["operation"]["allocation_id"])
    assert allocation is not None
    assert allocation["provider_id"] == "chameleon"
    assert allocation["connection_id"] == "chi-account"
    assert allocation["configuration"]["credential_ref"] == "chi-account"
    assert allocation["configuration"]["ssh_credential_ref"] == "deploy-key"
    configured = {"duration": 24, "ssh_username": "cc", "node_types": ["compute_zen3"]}
    assert {key: allocation["configuration"][key] for key in configured} == configured
    assert allocation["configuration"]["host_key_source"] == "registration"
    # The policy names no storage path: the node prepares its own.
    assert allocation["deployment_profile"]["sandbox_storage_path"] == (
        CHAMELEON_SANDBOX_STORAGE_PATH
    )
    claimed = await repo.claim_operation(worker_id="worker")
    assert claimed is not None
    # The fenced credential check reads the member's own provider.
    await repo.assert_autoscale_acquire_connections_verified(
        allocation_id=claimed["allocation_id"],
        operation_id=claimed["id"],
        generation=claimed["generation"],
        worker_id="worker",
    )

    # A live member keeps the pool on its provider.
    message = "Remove every server of the pool before it uses another provider."
    assert await _refused(host_pool_store, {**_CLOUDLAB, "enabled": False}) == [
        ("provider_id", message)
    ]
    pool = await repo.get_cloudlab_autoscaling()
    assert pool["policy"]["provider_id"] == "chameleon"
    assert [member["ended"] for member in pool["members"]] == [False]


async def test_a_pool_whose_server_ended_by_itself_switches_provider(host_pool_db, host_pool_store):
    """Its lease ended and nobody has removed it here, so it is still a member."""
    repo = host_pool_store.compute_resources
    await _connections(host_pool_store)
    await save_pool(host_pool_store, _CHAMELEON)
    await repo.create_autoscale_allocation_operation(
        expected_revision=1,
        expected_generation=1,
        request_id="ended",
        fingerprint="ended",
        name="pool member",
        parameters={},
        requested_by="system:cloudlab-autoscaler",
        decision={"action": "scale_up"},
        cooldown_seconds=60,
    )
    await host_pool_db.execute("UPDATE agent_compute_allocations SET observed_state='terminated'")
    (member,) = (await repo.get_cloudlab_autoscaling())["members"]
    assert (member["state"], member["ended"]) == ("blocked", True)
    switched = await save_pool(host_pool_store, {**_CLOUDLAB, "enabled": False})
    assert switched["policy"]["provider_id"] == "cloudlab"


async def test_the_account_must_belong_to_the_pools_provider(host_pool_db, host_pool_store):
    await _connections(host_pool_store)
    assert await _refused(host_pool_store, {**_CHAMELEON, "connection_id": "lab-account"}) == [
        ("connection_id", "Check this account first.")
    ]


async def test_an_empty_pool_switches_provider(host_pool_db, host_pool_store):
    await _connections(host_pool_store)
    first = await save_pool(host_pool_store, {**_CLOUDLAB, "enabled": False})
    assert first["policy"]["provider_id"] == "cloudlab"
    second = await save_pool(host_pool_store, {**_CHAMELEON, "enabled": False})
    assert second["policy"]["provider_id"] == "chameleon"
