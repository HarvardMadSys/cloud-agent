"""The autoscaling pool grows with one provider: CloudLab or Chameleon."""

from __future__ import annotations

import pytest
from tests.support.audit import BY_ADMIN

from cloud_agent.domain.chameleon import CHAMELEON_SANDBOX_STORAGE_PATH
from cloud_agent.ports.errors import ConflictCode, StorageConflict

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _connections(repo) -> None:
    for connection_id, provider_id in (
        ("chi-account", "chameleon"),
        ("lab-account", "cloudlab"),
        ("deploy-key", "existing_ssh"),
    ):
        await repo.save_connection(
            connection_id=connection_id,
            name=connection_id,
            provider_id=provider_id,
            configuration={},
            secret_ciphertext="ciphertext",
            masked_summary="configured",
            status="verified",
        )
    # The one SSH key every server signs in with.
    await repo.set_sign_in_key("deploy-key", **BY_ADMIN)


def _policy(**changes) -> dict:
    policy = {
        "enabled": True,
        "provider_id": "chameleon",
        "min_hosts": 0,
        "max_hosts": 1,
        "connection_id": "chi-account",
        "configuration": {"duration": 24, "ssh_username": "cc", "node_types": ["compute_zen3"]},
        "deployment_profiles": ["route-a"],
        "sandbox_storage_path": None,
        "renewal_policy": {},
        "scale_up_sustain_seconds": 120,
        "scale_down_idle_seconds": 3600,
        "cooldown_seconds": 600,
        "scale_down_enabled": False,
    }
    policy.update(changes)
    return policy


async def test_a_chameleon_pool_creates_chameleon_servers(host_pool_db, host_pool_store):
    repo = host_pool_store.compute_resources
    await _connections(repo)
    saved = await repo.update_cloudlab_autoscaling(
        expected_revision=0,
        policy=_policy(),
        # A path the profile carries was chosen for another machine.
        profile_snapshots={"route-a": {"id": "route-a", "sandbox_storage_path": "/mydata"}},
        **BY_ADMIN,
    )
    assert saved["policy"]["provider_id"] == "chameleon"
    # A saved policy keeps its own values: defaults changed later are not the pool's.
    await repo.set_provider_defaults(
        "chameleon",
        {"duration": 1, "ssh_username": "later", "node_types": ["changed_later"]},
        **BY_ADMIN,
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
    configured = _policy()["configuration"]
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
    with pytest.raises(StorageConflict) as refused:
        await repo.update_cloudlab_autoscaling(
            expected_revision=saved["policy"]["revision"],
            policy=_policy(provider_id="cloudlab", connection_id="lab-account", enabled=False),
            profile_snapshots={"route-a": {"id": "route-a"}},
            **BY_ADMIN,
        )
    assert refused.value.code is ConflictCode.AUTOSCALING_PROVIDER_IN_USE
    pool = await repo.get_cloudlab_autoscaling()
    assert pool["policy"]["provider_id"] == "chameleon"
    assert [member["ended"] for member in pool["members"]] == [False]


async def test_a_pool_whose_server_ended_by_itself_switches_provider(host_pool_db, host_pool_store):
    """Its lease ended and nobody has removed it here, so it is still a member."""
    repo = host_pool_store.compute_resources
    await _connections(repo)
    saved = await repo.update_cloudlab_autoscaling(
        expected_revision=0,
        policy=_policy(),
        profile_snapshots={"route-a": {"id": "route-a"}},
        **BY_ADMIN,
    )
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
    switched = await repo.update_cloudlab_autoscaling(
        expected_revision=saved["policy"]["revision"],
        policy=_policy(provider_id="cloudlab", connection_id="lab-account", enabled=False),
        profile_snapshots={"route-a": {"id": "route-a"}},
        **BY_ADMIN,
    )
    assert switched["policy"]["provider_id"] == "cloudlab"


async def test_the_account_must_belong_to_the_pools_provider(host_pool_db, host_pool_store):
    repo = host_pool_store.compute_resources
    await _connections(repo)
    with pytest.raises(StorageConflict) as refused:
        await repo.update_cloudlab_autoscaling(
            expected_revision=0,
            policy=_policy(connection_id="lab-account"),
            profile_snapshots={"route-a": {"id": "route-a"}},
            **BY_ADMIN,
        )
    assert refused.value.code is ConflictCode.AUTOSCALING_CONNECTION_UNVERIFIED


async def test_an_empty_pool_switches_provider(host_pool_db, host_pool_store):
    repo = host_pool_store.compute_resources
    await _connections(repo)
    first = await repo.update_cloudlab_autoscaling(
        expected_revision=0,
        policy=_policy(provider_id="cloudlab", connection_id="lab-account", enabled=False),
        profile_snapshots={"route-a": {"id": "route-a"}},
        **BY_ADMIN,
    )
    assert first["policy"]["provider_id"] == "cloudlab"
    second = await repo.update_cloudlab_autoscaling(
        expected_revision=first["policy"]["revision"],
        policy=_policy(enabled=False),
        profile_snapshots={"route-a": {"id": "route-a"}},
        **BY_ADMIN,
    )
    assert second["policy"]["provider_id"] == "chameleon"
