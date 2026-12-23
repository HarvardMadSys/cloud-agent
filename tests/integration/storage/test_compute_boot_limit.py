"""A server its provider created and never shows ready."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from tests.support.compute_rotation import rig

from cloud_agent.application.compute_autoscale import CloudLabAutoscaler
from cloud_agent.application.compute_creation_progress import BOOT_LIMIT
from cloud_agent.ports.errors import ConflictCode, StorageConflict

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _stuck(store, hosts, monkeypatch):
    """The rig's first server, requested and never ready."""
    r = await rig(store, hosts, monkeypatch)
    r.cloud.stuck_types = {"first"}
    return r


async def _look(r, db, *, waited: timedelta | None = None) -> dict:
    """Run the next due operation, as if it had waited that long for the node by now."""
    async with db.acquire() as conn:
        await conn.execute(
            """UPDATE agent_compute_operations
               SET next_attempt_at=NOW(),result=result || $1::jsonb
               WHERE state IN ('pending','waiting')""",
            json.dumps(
                {}
                if waited is None
                else {
                    "boot_looked_at": datetime.now(UTC).isoformat(),
                    "boot_waited_seconds": waited.total_seconds(),
                }
            ),
        )
    claimed = await r.repo.claim_operation(worker_id="boot-limit")
    assert claimed is not None
    await r.worker.execute_claimed(claimed)
    return await r.repo.get_operation(claimed["id"])


def _reasons(operation: dict) -> list[str]:
    return [reason["code"] for reason in operation["result"].get("blocked_reasons") or []]


async def test_an_administrators_server_that_never_boots_stops_for_attention(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await _stuck(host_pool_store, hosts, monkeypatch)
    requested = await _look(r, host_pool_db)
    assert (requested["state"], requested["step"]) == ("waiting", "waiting_for_resource")
    slow = await _look(r, host_pool_db, waited=BOOT_LIMIT - timedelta(minutes=1))
    assert slow["state"] == "waiting"

    stopped = await _look(r, host_pool_db, waited=BOOT_LIMIT)

    assert (stopped["state"], _reasons(stopped)) == ("blocked", ["boot_timeout"])
    assert "has not made this server ready for 2 hours" in stopped["message"]
    assert r.cloud.released == []

    # Deleted at the provider, its records end the way the message names.
    server = await r.repo.get_allocation(r.allocation_id)
    with pytest.raises(StorageConflict) as refused:
        await r.repo.remove_allocation(
            allocation_id=server["id"], expected_revision=server["revision"]
        )
    assert refused.value.code is ConflictCode.RESOURCE_RELEASE_REQUIRED
    revision = await r.repo.record_allocation_gone(
        allocation_id=server["id"], expected_revision=server["revision"], quiet_seconds=600
    )
    await r.repo.remove_allocation(allocation_id=server["id"], expected_revision=revision)


@pytest.mark.parametrize("ready_by_then", [False, True])
async def test_a_retry_waits_as_long_again_and_lets_the_node_register(
    host_pool_db, host_pool_store, hosts, monkeypatch, ready_by_then
):
    r = await _stuck(host_pool_store, hosts, monkeypatch)
    await _look(r, host_pool_db)
    stopped = await _look(r, host_pool_db, waited=BOOT_LIMIT)
    async with host_pool_db.acquire() as conn:
        # The node's registration was open for as long as the wait.
        await conn.execute(
            "UPDATE agent_compute_node_registrations SET expires_at=NOW()-INTERVAL '1 minute'"
        )

    ((external_id, experiment),) = r.cloud.experiments.items()
    if ready_by_then:
        # The node is up, and what it posted after its window closed was refused.
        r.cloud.experiments[external_id] = experiment.model_copy(
            update={"state": "ready", "raw_state": "ready", "scope_complete": True}
        )

    await r.repo.retry_operation(stopped["id"])
    again = await _look(r, host_pool_db)

    assert (again["state"], _reasons(again)) == ("waiting", [])
    assert again["step"] == (
        "waiting_for_registration" if ready_by_then else "waiting_for_resource"
    )
    assert again["result"]["boot_waited_seconds"] == 0
    await r.cloud.finish_boot(external_id)
    assert (await _look(r, host_pool_db))["state"] == "succeeded"


async def _pool(r, db) -> None:
    """Make the rig's server the auto-scaling pool's only one, with a setup for one more."""
    async with db.acquire() as conn:
        await conn.execute(
            """INSERT INTO agent_compute_connections
               (id,name,provider_id,secret_ciphertext,status)
               VALUES ('pool-cloudlab','CloudLab','cloudlab','ciphertext','verified'),
                      ('pool-ssh','SSH','existing_ssh','ciphertext','verified')"""
        )
        # Autoscaled servers sign in with the one key every server does.
        await conn.execute(
            """UPDATE agent_runner_policy SET compute_defaults=
               jsonb_set(compute_defaults,'{ssh_connection_id}',to_jsonb($1::text))
               WHERE id""",
            "pool-ssh",
        )
        await conn.execute(
            """UPDATE agent_cloudlab_autoscaling_policy
               SET enabled=TRUE,min_hosts=1,max_hosts=1,connection_id='pool-cloudlab',
                   deployment_profiles=ARRAY['slot-a']"""
        )
        await conn.execute(
            """INSERT INTO agent_cloudlab_autoscaling_profile_reservations
               (deployment_profile,profile_snapshot,allocation_id)
               VALUES ('slot-a','{"id":"slot-a"}',$1)""",
            r.allocation_id,
        )
        await conn.execute(
            """INSERT INTO agent_cloudlab_autoscaling_members
               (allocation_id,deployment_profile,state) VALUES ($1,'slot-a','provisioning')""",
            r.allocation_id,
        )


async def _timeouts(r) -> dict:
    return (await r.repo.get_cloudlab_autoscaling())["runtime"]["last_decision"]["boot_timeouts"]


async def test_the_pool_releases_its_server_that_never_boots_and_adds_another(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await _stuck(host_pool_store, hosts, monkeypatch)
    await _look(r, host_pool_db)
    # The pool's from here on: the rig requests its server without an account.
    await _pool(r, host_pool_db)

    ended = await _look(r, host_pool_db, waited=BOOT_LIMIT)

    assert (ended["state"], _reasons(ended)) == ("failed", ["resource_failed"])
    assert "did not make this server ready within 2 hours; it was released" in ended["message"]
    assert r.cloud.released == list(r.cloud.experiments)
    pool = await r.repo.get_cloudlab_autoscaling()
    assert [member["state"] for member in pool["members"]] == ["released"]

    await CloudLabAutoscaler(
        repository=r.repo, host_pool=host_pool_store.host_pool, expected_deployment_sha=""
    ).reconcile()

    added = [
        operation
        for operation in await r.repo.list_operations()
        if operation["requested_by"] == "system:cloudlab-autoscaler"
    ]
    assert [(operation["kind"], operation["state"]) for operation in added] == [
        ("acquire", "pending")
    ]
    # Counted once, and kept by the decision that added the next one.
    assert (await _timeouts(r))["count"] == 1


async def test_a_release_cut_short_after_its_answer_keeps_its_reason_and_is_counted(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    """The provider acknowledged the DELETE, and the run stopped before it recorded the end."""
    r = await _stuck(host_pool_store, hosts, monkeypatch)
    await _look(r, host_pool_db)
    await _pool(r, host_pool_db)
    save = r.worker.reconciler._save_observation

    async def stopped(operation, allocation, observation):
        if observation.state == "terminated":
            raise RuntimeError("the database connection was lost")
        return await save(operation, allocation, observation)

    with monkeypatch.context() as patched:
        patched.setattr(r.worker.reconciler, "_save_observation", stopped)
        cut_short = await _look(r, host_pool_db, waited=BOOT_LIMIT)
    assert (cut_short["state"], cut_short["step"]) == ("waiting", "releasing_failed")

    ended = await _look(r, host_pool_db)

    assert (ended["state"], _reasons(ended)) == ("failed", ["resource_failed"])
    assert "did not make this server ready within 2 hours; it was released" in ended["message"]
    assert ended["result"]["provider_diagnostic"]["provider_reason_code"] == "boot_timeout"
    # Its answer is replayed; the DELETE is not sent again.
    assert r.cloud.released == list(r.cloud.experiments)
    await CloudLabAutoscaler(
        repository=r.repo, host_pool=host_pool_store.host_pool, expected_deployment_sha=""
    ).reconcile()
    assert (await _timeouts(r))["count"] == 1


async def test_a_pool_stopped_by_boot_timeouts_goes_on_once_its_settings_are_saved(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await _stuck(host_pool_store, hosts, monkeypatch)
    await _look(r, host_pool_db)
    await _pool(r, host_pool_db)
    async with host_pool_db.acquire() as conn:
        # Two servers timed out before this one, and their records are gone.
        await conn.execute(
            """UPDATE agent_cloudlab_autoscaling_runtime SET last_decision=
               '{"action":"steady",
                 "boot_timeouts":{"count":2,"until":"2026-01-01T00:00:00+00:00"}}'"""
        )
    await _look(r, host_pool_db, waited=BOOT_LIMIT)
    alert = AsyncMock()
    autoscaler = CloudLabAutoscaler(
        repository=r.repo,
        host_pool=host_pool_store.host_pool,
        expected_deployment_sha="",
        alert=alert,
    )

    for _ in range(2):
        await autoscaler.reconcile()

    pool = await r.repo.get_cloudlab_autoscaling()
    assert pool["runtime"]["blocker_code"] == "boot_timeouts"
    assert len(await r.repo.list_operations()) == 1
    alert.assert_awaited_once()

    await r.repo.update_cloudlab_autoscaling(
        expected_revision=pool["policy"]["revision"],
        policy={**pool["policy"], "max_hosts": 2},
        profile_snapshots={"slot-a": {"id": "slot-a"}},
        requested_by="admin",
    )
    # The released server's record is still there, and is not counted again.
    await autoscaler.reconcile()

    pool = await r.repo.get_cloudlab_autoscaling()
    assert pool["runtime"]["blocker_code"] is None
    assert (await _timeouts(r))["count"] == 0
    assert len(await r.repo.list_operations()) == 2
