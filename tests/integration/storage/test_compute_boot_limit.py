"""A server its provider created and never shows ready."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from tests.support.compute_rotation import rig

from cloud_agent.application.compute_creation_progress import BOOT_LIMIT

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _stuck(store, hosts, monkeypatch):
    """The rig's first server, requested and never ready."""
    r = await rig(store, hosts, monkeypatch)
    r.cloud.stuck_types = {"first"}
    return r


async def _look(r, db, *, waited: timedelta = timedelta(0)) -> dict:
    """Run the next due operation as if the wait for the node had begun ``waited`` ago."""
    began = (datetime.now(UTC) - waited).isoformat()
    async with db.acquire() as conn:
        await conn.execute(
            """UPDATE agent_compute_operations
               SET next_attempt_at=NOW(),result=(
                   SELECT COALESCE(jsonb_object_agg(key,CASE
                       WHEN key IN ('submitted_at','boot_wait_since') THEN to_jsonb($1::text)
                       ELSE value END),'{}')
                   FROM jsonb_each(result))
               WHERE state IN ('pending','waiting')""",
            began,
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


async def test_a_retry_waits_as_long_again_and_lets_the_node_register(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await _stuck(host_pool_store, hosts, monkeypatch)
    await _look(r, host_pool_db)
    stopped = await _look(r, host_pool_db, waited=BOOT_LIMIT)
    async with host_pool_db.acquire() as conn:
        # The node's registration was open for as long as the wait.
        await conn.execute(
            "UPDATE agent_compute_node_registrations SET expires_at=NOW()-INTERVAL '1 minute'"
        )

    await r.repo.retry_operation(stopped["id"])
    again = await _look(r, host_pool_db, waited=BOOT_LIMIT)

    assert (again["state"], _reasons(again)) == ("waiting", [])
    await r.cloud.finish_boot(next(iter(r.cloud.experiments)))
    assert (await _look(r, host_pool_db))["state"] == "succeeded"


async def test_the_pool_releases_its_server_that_never_boots_and_can_add_another(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await _stuck(host_pool_store, hosts, monkeypatch)
    await _look(r, host_pool_db)
    # The pool's from here on: the rig requests its server without an account.
    async with host_pool_db.acquire() as conn:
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

    ended = await _look(r, host_pool_db, waited=BOOT_LIMIT)

    assert (ended["state"], _reasons(ended)) == ("failed", ["resource_failed"])
    assert "did not make this server ready within 2 hours; it was released" in ended["message"]
    assert r.cloud.released == list(r.cloud.experiments)
    pool = await r.repo.get_cloudlab_autoscaling()
    assert [member["state"] for member in pool["members"]] == ["released"]
    another = await r.repo.create_autoscale_allocation_operation(
        expected_revision=pool["policy"]["revision"],
        expected_generation=pool["runtime"]["generation"],
        request_id="another",
        fingerprint="another",
        allocation={"name": "another"},
        parameters={},
        requested_by="system:cloudlab-autoscaler",
        decision={"action": "scale_up_minimum"},
        cooldown_seconds=0,
    )
    assert another["operation"]["state"] == "pending"
