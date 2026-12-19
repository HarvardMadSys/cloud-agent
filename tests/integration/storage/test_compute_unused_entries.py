"""An account or a server setup nothing uses can be removed; one in use cannot."""

from __future__ import annotations

import asyncio
import json
from uuid import uuid4

import pytest
from tests.support.db import wait_for_lock_wait as _wait_for_lock_wait

from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.storage._sql.compute_admission import lock_compute_entry
from cloud_agent.storage._sql.runner_policy import lock_runner_policy

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _account(repo, connection_id: str, provider_id: str = "cloudlab") -> dict:
    return await repo.save_connection(
        connection_id=connection_id,
        name=connection_id,
        provider_id=provider_id,
        configuration={},
        secret_ciphertext="ciphertext",
        masked_summary="configured",
    )


async def _setup(repo, profile_id: str, *, ready: bool = True, request_id: str = "old") -> dict:
    return await repo.save_deployment_profile(
        profile_id=profile_id,
        label="Server setup",
        configuration={
            "deployment_sha": "a" * 40,
            "deploy_root": "/opt/cloud-agent",
            "files": [],
            "automatic_setup": {
                "request_id": request_id,
                "ready": ready,
                "endpoint": {"model_port": 8002},
            },
        },
        source_bundle=b"bundle",
        source_sha256="b" * 64,
        secret_ciphertext="ciphertext",
    )


def _snapshot(profile_id: str) -> dict:
    """What a server keeps of the stored setup it was added with."""
    return {"id": profile_id, "source_bundle": f"stored-profile:{profile_id}:bundle"}


async def _server(repo, *, connection_id=None, ssh_connection_id=None, profile_id=None) -> str:
    request = str(uuid4())
    operation = await repo.create_allocation_operation(
        request_id=request,
        fingerprint=request,
        kind="acquire",
        allocation={
            "name": "server",
            "provider_id": "cloudlab",
            "mode": "provision",
            "management_mode": "manage",
            "release_supported": True,
            "connection_id": connection_id,
            "ssh_connection_id": ssh_connection_id,
            "deployment_profile": _snapshot(profile_id) if profile_id else {},
        },
        parameters={},
        requested_by="admin",
    )
    return operation["allocation_id"]


async def _end(repo, allocation_id: str) -> None:
    await repo.observe_allocation(
        allocation_id=allocation_id,
        observation={"observed_state": "terminated", "scope_complete": True},
    )


async def _settle_acquisition(repo, allocation_id: str) -> None:
    """The worker gives the server's acquisition up, as after a refusal it cannot pass."""
    claimed = await repo.claim_operation(worker_id="worker")
    assert claimed is not None and claimed["allocation_id"] == allocation_id
    assert await repo.finish_operation(
        operation_id=claimed["id"],
        generation=claimed["generation"],
        worker_id="worker",
        state="failed",
        step="failed",
        message="refused",
    )


async def _remove_account(repo, connection_id: str) -> None:
    row = await repo.get_connection(connection_id)
    await repo.remove_connection(connection_id=connection_id, expected_revision=row["revision"])


async def _remove_setup(repo, profile_id: str) -> dict:
    row = await repo.get_deployment_profile(profile_id)
    return await repo.remove_deployment_profile(
        profile_id=profile_id, expected_revision=row["revision"]
    )


async def _refusal(call) -> ConflictCode:
    with pytest.raises(StorageConflict) as refused:
        await call
    return refused.value.code


def _setup_request(connection_id: str) -> dict:
    """Server setup's saved request, as far as a removal reads it."""
    control = {"connection_id": connection_id, "address": "control", "port": 22, "username": "cc"}
    return {"request": {"request_id": "setup", "control": control}, "source_commit": "a" * 40}


async def test_a_server_keeps_both_its_accounts_until_its_records_are_removed(
    host_pool_db, host_pool_store
):
    repo = host_pool_store.compute_resources
    await _account(repo, "cloud")
    await _account(repo, "key", provider_id="existing_ssh")
    allocation_id = await _server(repo, connection_id="cloud", ssh_connection_id="key")

    for connection_id in ("cloud", "key"):
        assert (
            await _refusal(_remove_account(repo, connection_id)) is ConflictCode.CONNECTION_IN_USE
        )
    # Ending the server does not free them: its records still name them.
    await _end(repo, allocation_id)
    for connection_id in ("cloud", "key"):
        assert (
            await _refusal(_remove_account(repo, connection_id)) is ConflictCode.CONNECTION_IN_USE
        )

    allocation = await repo.get_allocation(allocation_id)
    await repo.remove_allocation(
        allocation_id=allocation_id, expected_revision=allocation["revision"]
    )
    # Nothing names them now: each goes with its credential.
    await _remove_account(repo, "cloud")
    await _remove_account(repo, "key")
    assert await repo.get_connection("cloud") is None
    assert await repo.get_connection("key") is None
    assert not {"cloud", "key"} & {row["id"] for row in await repo.list_connections()}


async def test_paused_autoscaling_keeps_the_accounts_it_names(host_pool_db, host_pool_store):
    repo = host_pool_store.compute_resources
    await _account(repo, "cloud")
    await _account(repo, "key", provider_id="existing_ssh")
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            """UPDATE agent_cloudlab_autoscaling_policy
               SET enabled=FALSE,connection_id='cloud',ssh_connection_id='key'"""
        )

    for connection_id in ("cloud", "key"):
        assert (
            await _refusal(_remove_account(repo, connection_id)) is ConflictCode.CONNECTION_IN_USE
        )
        assert await repo.get_connection(connection_id) is not None


async def test_server_setup_keeps_the_key_its_saved_request_names(host_pool_db, host_pool_store):
    repo = host_pool_store.compute_resources
    await _account(repo, "old", provider_id="existing_ssh")
    await _account(repo, "new", provider_id="existing_ssh")
    await repo.set_provider_defaults("automatic_setup", _setup_request("old"))

    assert await _refusal(_remove_account(repo, "old")) is ConflictCode.SETUP_CONNECTION_IN_USE
    # Configuring with another key lets the first go, and keeps the second.
    await repo.set_provider_defaults("automatic_setup", _setup_request("new"))
    await _remove_account(repo, "old")
    assert await _refusal(_remove_account(repo, "new")) is ConflictCode.SETUP_CONNECTION_IN_USE
    assert await repo.get_connection("new") is not None


async def test_server_setup_cannot_save_a_request_naming_a_removed_key(
    host_pool_db, host_pool_store
):
    repo = host_pool_store.compute_resources
    await _account(repo, "removed", provider_id="existing_ssh")
    await _remove_account(repo, "removed")

    saved = repo.set_provider_defaults("automatic_setup", _setup_request("removed"))

    assert await _refusal(saved) is ConflictCode.RECORD_NOT_FOUND
    assert await repo.provider_defaults("automatic_setup") == {}


@pytest.mark.parametrize("provider", ["cloudlab", "chameleon"])
async def test_provider_defaults_keep_the_key_new_servers_sign_in_with(
    host_pool_db, host_pool_store, provider
):
    repo = host_pool_store.compute_resources
    await _account(repo, "old", provider_id="existing_ssh")
    await _account(repo, "account", provider_id=provider)
    # Only a saved SSH key can be named: not an unknown id, nor a cloud account.
    for named in ("missing", "account"):
        saved = repo.set_provider_defaults(provider, {"ssh_connection_id": named})
        assert await _refusal(saved) is ConflictCode.RECORD_NOT_FOUND
    await repo.set_provider_defaults(provider, {"ssh_connection_id": "old"})

    assert await _refusal(_remove_account(repo, "old")) is ConflictCode.DEFAULTS_CONNECTION_IN_USE
    # Choosing no key, or another, lets it go.
    await repo.set_provider_defaults(provider, {"ssh_connection_id": ""})
    await _remove_account(repo, "old")
    assert await repo.get_connection("old") is None


async def test_removal_waits_for_a_setup_request_naming_the_key_and_then_keeps_it(
    host_pool_db, host_pool_store
):
    repo = host_pool_store.compute_resources
    seen = await _account(repo, "contested", provider_id="existing_ssh")
    async with host_pool_db.acquire() as holder, holder.transaction():
        await lock_runner_policy(holder, exclusive=True)
        removal = asyncio.create_task(
            repo.remove_connection(connection_id="contested", expected_revision=seen["revision"])
        )
        await _wait_for_lock_wait(host_pool_db, "pg_advisory_xact_lock_shared")
        # Server setup saves its request under the same lock, before the removal.
        await holder.execute(
            "UPDATE agent_runner_policy SET compute_defaults=$1::jsonb WHERE id",
            json.dumps({"automatic_setup": _setup_request("contested")}),
        )

    assert await _refusal(removal) is ConflictCode.SETUP_CONNECTION_IN_USE
    assert await repo.get_connection("contested") is not None


async def test_a_changed_or_missing_account_is_not_removed(host_pool_db, host_pool_store):
    repo = host_pool_store.compute_resources
    seen = await _account(repo, "edited")
    await repo.save_connection(
        connection_id="edited",
        name="renamed",
        provider_id="cloudlab",
        configuration={},
        secret_ciphertext="ciphertext",
        masked_summary="configured",
        expected_revision=seen["revision"],
    )

    stale = repo.remove_connection(connection_id="edited", expected_revision=seen["revision"])
    assert await _refusal(stale) is ConflictCode.REVISION_CONFLICT
    assert (await repo.get_connection("edited"))["name"] == "renamed"
    missing = repo.remove_connection(connection_id="never-saved", expected_revision=1)
    assert await _refusal(missing) is ConflictCode.RECORD_NOT_FOUND


async def test_a_setup_stays_until_its_server_ended_and_deploys_nothing(
    host_pool_db, host_pool_store
):
    repo = host_pool_store.compute_resources
    await _setup(repo, "old-setup")
    allocation_id = await _server(repo, profile_id="old-setup")

    live = _remove_setup(repo, "old-setup")
    assert await _refusal(live) is ConflictCode.DEPLOYMENT_PROFILE_HAS_SERVER
    # Observed gone, but its acquisition may still run and read the setup.
    await _end(repo, allocation_id)
    deploying = _remove_setup(repo, "old-setup")
    assert await _refusal(deploying) is ConflictCode.DEPLOYMENT_PROFILE_HAS_SERVER

    await _settle_acquisition(repo, allocation_id)
    removed = await _remove_setup(repo, "old-setup")

    assert removed["id"] == "old-setup"
    assert removed["configuration"]["automatic_setup"]["endpoint"] == {"model_port": 8002}
    assert "source_bundle" not in removed and "secret_ciphertext" not in removed
    assert await repo.get_deployment_profile("old-setup") is None
    # The ended server's record still names the setup it was deployed with.
    allocation = await repo.get_allocation(allocation_id)
    assert allocation["deployment_profile"]["id"] == "old-setup"


async def test_a_setup_its_saved_request_is_still_preparing_stays(host_pool_db, host_pool_store):
    repo = host_pool_store.compute_resources
    await _setup(repo, "preparing", ready=False, request_id="current")
    await _setup(repo, "abandoned", ready=False, request_id="earlier")
    await _setup(repo, "prepared", ready=True, request_id="current")
    await repo.set_provider_defaults(
        "automatic_setup", {"request": {"request_id": "current"}, "source_commit": "a" * 40}
    )

    pending = _remove_setup(repo, "preparing")
    assert await _refusal(pending) is ConflictCode.DEPLOYMENT_PROFILE_PENDING
    # A run an earlier request left unfinished can never be completed.
    await _remove_setup(repo, "abandoned")
    await _remove_setup(repo, "prepared")
    # Starting a new setup request lets the unfinished one go.
    await repo.set_provider_defaults(
        "automatic_setup", {"request": {"request_id": "next"}, "source_commit": "a" * 40}
    )
    await _remove_setup(repo, "preparing")
    assert not await repo.list_deployment_profiles()


async def test_autoscaling_cannot_reserve_a_setup_removed_after_it_was_chosen(
    host_pool_db, host_pool_store
):
    repo = host_pool_store.compute_resources
    await _account(repo, "cloud")
    await _account(repo, "key", provider_id="existing_ssh")
    async with host_pool_db.acquire() as conn:
        await conn.execute("UPDATE agent_compute_connections SET status='verified'")
    await _setup(repo, "chosen")
    # Read by the policy save, then removed before it reserves the route.
    snapshot = _snapshot("chosen")
    await _remove_setup(repo, "chosen")

    saved = repo.update_cloudlab_autoscaling(
        expected_revision=0,
        policy={
            "enabled": False,
            "min_hosts": 0,
            "max_hosts": 1,
            "connection_id": "cloud",
            "ssh_connection_id": "key",
            "configuration": {},
            "deployment_profiles": ["chosen"],
            "sandbox_storage_path": None,
            "renewal_policy": {},
            "slot_policy": {},
            "scale_up_sustain_seconds": 120,
            "scale_down_idle_seconds": 3600,
            "cooldown_seconds": 600,
            "scale_down_enabled": False,
        },
        profile_snapshots={"chosen": snapshot},
        requested_by="admin",
    )

    assert await _refusal(saved) is ConflictCode.DEPLOYMENT_PROFILE_REMOVED
    assert not await repo.list_reserved_deployment_profiles()
    assert (await repo.get_cloudlab_autoscaling())["policy"]["deployment_profiles"] == []


async def test_autoscaling_keeps_the_setups_it_may_deploy(host_pool_db, host_pool_store):
    repo = host_pool_store.compute_resources
    await _setup(repo, "listed")
    await _setup(repo, "reserved")
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_cloudlab_autoscaling_policy SET deployment_profiles=ARRAY['listed']"
        )
        await conn.execute(
            """INSERT INTO agent_cloudlab_autoscaling_profile_reservations
               (deployment_profile,profile_snapshot) VALUES ('reserved','{}'::jsonb)"""
        )

    for profile_id in ("listed", "reserved"):
        refused = await _refusal(_remove_setup(repo, profile_id))
        assert refused is ConflictCode.DEPLOYMENT_PROFILE_RESERVED
        assert await repo.get_deployment_profile(profile_id) is not None


async def test_a_changed_or_missing_setup_is_not_removed(host_pool_db, host_pool_store):
    repo = host_pool_store.compute_resources
    seen = await _setup(repo, "changed")
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_deployment_profiles SET revision=revision+1 WHERE id='changed'"
        )

    stale = repo.remove_deployment_profile(profile_id="changed", expected_revision=seen["revision"])
    assert await _refusal(stale) is ConflictCode.REVISION_CONFLICT
    assert await repo.get_deployment_profile("changed") is not None
    missing = repo.remove_deployment_profile(profile_id="never-saved", expected_revision=1)
    assert await _refusal(missing) is ConflictCode.RECORD_NOT_FOUND


async def test_a_server_cannot_take_a_setup_removed_after_it_was_chosen(
    host_pool_db, host_pool_store
):
    repo = host_pool_store.compute_resources
    await _setup(repo, "chosen")
    await _remove_setup(repo, "chosen")

    added = _server(repo, profile_id="chosen")

    assert await _refusal(added) is ConflictCode.DEPLOYMENT_PROFILE_REMOVED
    assert not await repo.list_allocations()


async def test_removal_waits_for_a_server_taking_the_setup_and_then_keeps_it(
    host_pool_db, host_pool_store
):
    repo = host_pool_store.compute_resources
    seen = await _setup(repo, "contested")
    async with host_pool_db.acquire() as holder, holder.transaction():
        await lock_compute_entry(holder, exclusive=True)
        removal = asyncio.create_task(
            repo.remove_deployment_profile(
                profile_id="contested", expected_revision=seen["revision"]
            )
        )
        await _wait_for_lock_wait(host_pool_db, "pg_advisory_xact_lock")
        # A new server admitted under the same fence, before the removal.
        await holder.execute(
            """INSERT INTO agent_compute_allocations (id,name,provider_id,mode,deployment_profile)
               VALUES ('taker','taker','cloudlab','provision',$1::jsonb)""",
            json.dumps(_snapshot("contested")),
        )

    assert await _refusal(removal) is ConflictCode.DEPLOYMENT_PROFILE_HAS_SERVER
    assert await repo.get_deployment_profile("contested") is not None
