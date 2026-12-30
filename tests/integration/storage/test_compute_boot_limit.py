"""A server its provider created that never becomes usable."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from tests.support.audit import BY_ADMIN
from tests.support.compute_rotation import rig
from tests.support.storage import partial_storage

from cloud_agent.application.compute.compute_autoscale import CloudLabAutoscaler
from cloud_agent.application.compute.compute_creation_progress import BOOT_LIMIT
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
            """UPDATE agent_compute_allocations
               SET connection_id='pool-cloudlab',ssh_connection_id='pool-ssh' WHERE id=$1""",
            r.allocation_id,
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


async def _failures(r) -> dict:
    return (await r.repo.get_cloudlab_autoscaling())["runtime"]["last_decision"]["failed_servers"]


async def _pause_ends(db, *, seconds: int = 61) -> None:
    """The cooldown is over, and the last failure is that long ago."""
    async with db.acquire() as conn:
        await conn.execute(
            """UPDATE agent_cloudlab_autoscaling_runtime
               SET cooldown_until=NOW()-INTERVAL '1 second',last_decision=jsonb_set(
                   last_decision,'{failed_servers,failed_at}',
                   to_jsonb(NOW()-make_interval(secs => $1)))""",
            seconds,
        )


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

    autoscaler = CloudLabAutoscaler(
        store=partial_storage(compute_resources=r.repo, host_pool=host_pool_store.host_pool),
        expected_deployment_sha="",
    )
    await autoscaler.reconcile()
    await _pause_ends(host_pool_db)
    await autoscaler.reconcile()

    added = [
        operation
        for operation in await r.repo.list_operations()
        if operation["requested_by"] == "system:cloudlab-autoscaler"
    ]
    assert [(operation["kind"], operation["state"]) for operation in added] == [
        ("acquire", "pending")
    ]
    # Counted once, and kept by the decision that added the next one.
    assert (await _failures(r))["count"] == 1


async def test_a_release_cut_short_after_its_answer_keeps_its_reason_and_is_counted(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    """The provider acknowledged the DELETE, and the run stopped before it recorded the end."""
    r = await _stuck(host_pool_store, hosts, monkeypatch)
    await _look(r, host_pool_db)
    await _pool(r, host_pool_db)
    save = r.worker.reconciler.save_observation

    async def stopped(operation, allocation, observation):
        if observation.state == "terminated":
            raise RuntimeError("the database connection was lost")
        return await save(operation, allocation, observation)

    with monkeypatch.context() as patched:
        patched.setattr(r.worker.reconciler, "save_observation", stopped)
        cut_short = await _look(r, host_pool_db, waited=BOOT_LIMIT)
    assert (cut_short["state"], cut_short["step"]) == ("waiting", "releasing_failed")

    ended = await _look(r, host_pool_db)

    assert (ended["state"], _reasons(ended)) == ("failed", ["resource_failed"])
    assert "did not make this server ready within 2 hours; it was released" in ended["message"]
    assert ended["result"]["provider_diagnostic"]["provider_reason_code"] == "boot_timeout"
    # Its answer is replayed; the DELETE is not sent again.
    assert r.cloud.released == list(r.cloud.experiments)
    await CloudLabAutoscaler(
        store=partial_storage(compute_resources=r.repo, host_pool=host_pool_store.host_pool),
        expected_deployment_sha="",
    ).reconcile()
    assert (await _failures(r))["count"] == 1


async def test_a_pool_stopped_by_failed_servers_goes_on_once_its_settings_are_saved(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await _stuck(host_pool_store, hosts, monkeypatch)
    await _look(r, host_pool_db)
    await _pool(r, host_pool_db)
    async with host_pool_db.acquire() as conn:
        # Two servers failed before this one, and their records are gone.
        await conn.execute(
            """UPDATE agent_cloudlab_autoscaling_runtime SET last_decision=
               '{"action":"steady",
                 "failed_servers":{"count":2,"until":"2026-01-01T00:00:00+00:00"}}'"""
        )
    await _look(r, host_pool_db, waited=BOOT_LIMIT)
    alert = AsyncMock()
    autoscaler = CloudLabAutoscaler(
        store=partial_storage(compute_resources=r.repo, host_pool=host_pool_store.host_pool),
        expected_deployment_sha="",
        alert=alert,
    )

    for _ in range(2):
        await autoscaler.reconcile()

    pool = await r.repo.get_cloudlab_autoscaling()
    assert pool["runtime"]["blocker_code"] == "failed_servers"
    assert len(await r.repo.list_operations()) == 1
    alert.assert_awaited_once()

    async with host_pool_db.acquire() as conn:
        # Tries that got no node had also made the next one wait for longer.
        await conn.execute(
            """UPDATE agent_cloudlab_autoscaling_runtime
               SET last_decision=jsonb_set(last_decision,'{failed_servers,unplaced}','5')"""
        )
    await r.repo.update_cloudlab_autoscaling(
        expected_revision=pool["policy"]["revision"],
        policy={**pool["policy"], "max_hosts": 2},
        profile_snapshots={"slot-a": {"id": "slot-a"}},
        **BY_ADMIN,
    )
    # The released server's record is still there, and is not counted again.
    await autoscaler.reconcile()

    pool = await r.repo.get_cloudlab_autoscaling()
    assert pool["runtime"]["blocker_code"] is None
    failures = await _failures(r)
    assert (failures["count"], failures["unplaced"]) == (0, 0)
    assert len(await r.repo.list_operations()) == 2


async def test_the_pool_releases_a_server_that_never_registers_its_keys(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await _stuck(host_pool_store, hosts, monkeypatch)
    await _pool(r, host_pool_db)
    await _look(r, host_pool_db)
    ((external_id, experiment),) = r.cloud.experiments.items()
    r.cloud.experiments[external_id] = experiment.model_copy(
        update={"state": "ready", "raw_state": "ready", "scope_complete": True}
    )
    waiting = await _look(r, host_pool_db)
    assert (waiting["state"], waiting["step"]) == ("waiting", "waiting_for_registration")
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_node_registrations SET expires_at=NOW()-INTERVAL '1 minute'"
        )

    ended = await _look(r, host_pool_db)

    assert (ended["state"], _reasons(ended)) == ("failed", ["resource_failed"])
    assert ended["message"] == (
        "This server did not register its SSH host keys in time; it was released"
    )
    diagnostic = ended["result"]["provider_diagnostic"]
    assert diagnostic["provider_reason_code"] == "registration_expired"
    assert r.cloud.released == [external_id]
    assert r.nodes.calls == []
    autoscaler = CloudLabAutoscaler(
        store=partial_storage(compute_resources=r.repo, host_pool=host_pool_store.host_pool),
        expected_deployment_sha="",
    )
    await autoscaler.reconcile()
    await _pause_ends(host_pool_db)
    await autoscaler.reconcile()
    pool = await r.repo.get_cloudlab_autoscaling()
    assert [member["state"] for member in pool["members"]] == ["released", "provisioning"]
    assert (await _failures(r))["count"] == 1


@pytest.mark.parametrize("placed", [True, False])
async def test_a_pool_whose_servers_fail_at_once_waits_between_them_and_stops_unless_none_is_free(
    host_pool_db, host_pool_store, hosts, monkeypatch, placed
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    (r.cloud.broken_types if placed else r.cloud.failing_types).add("first")
    await _pool(r, host_pool_db)
    alert = AsyncMock()
    autoscaler = CloudLabAutoscaler(
        store=partial_storage(compute_resources=r.repo, host_pool=host_pool_store.host_pool),
        expected_deployment_sha="",
        alert=alert,
    )

    # As when the pool requested its first server.
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_cloudlab_autoscaling_runtime SET cooldown_until=NOW()+INTERVAL '10 minutes'"
        )
    for number in range(1, 6):
        assert (await _look(r, host_pool_db))["state"] == "failed"
        # The pool is below its minimum, and stays so while the cooldown runs.
        for _ in range(3):
            await autoscaler.reconcile()
        assert len(await r.repo.list_operations()) == number
        # The pause is a minute, and doubles while no node is free.
        pause = 60 if placed else 60 * 2 ** (number - 1)
        await _pause_ends(host_pool_db, seconds=pause - 5)
        await autoscaler.reconcile()
        assert len(await r.repo.list_operations()) == number
        await _pause_ends(host_pool_db, seconds=pause + 1)
        await autoscaler.reconcile()
        if len(await r.repo.list_operations()) == number:
            break

    pool = await r.repo.get_cloudlab_autoscaling()
    assert len(r.cloud.created) == len(r.cloud.released) == (3 if placed else 5)
    assert pool["runtime"]["blocker_code"] == ("failed_servers" if placed else None)
    assert alert.await_count == (1 if placed else 0)


async def test_a_pool_without_a_cooldown_still_pauses_after_each_failure(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    r.cloud.failing_types = {"first"}
    await _pool(r, host_pool_db)
    async with host_pool_db.acquire() as conn:
        await conn.execute("UPDATE agent_cloudlab_autoscaling_policy SET cooldown_seconds=0")
    autoscaler = CloudLabAutoscaler(
        store=partial_storage(compute_resources=r.repo, host_pool=host_pool_store.host_pool),
        expected_deployment_sha="",
    )

    assert (await _look(r, host_pool_db))["state"] == "failed"
    for _ in range(5):
        await autoscaler.reconcile()
    assert len(await r.repo.list_operations()) == 1
    assert (await _failures(r))["count"] == 0

    await _pause_ends(host_pool_db)
    await autoscaler.reconcile()
    assert len(await r.repo.list_operations()) == 2
    # The next one fails as well, and the pause starts again.
    assert (await _look(r, host_pool_db))["state"] == "failed"
    await autoscaler.reconcile()
    assert len(await r.repo.list_operations()) == 2


def _without_nodes(r) -> None:
    """The provider shows the server as ready and does not list its nodes."""
    ((external_id, experiment),) = r.cloud.experiments.items()
    r.cloud.experiments[external_id] = experiment.model_copy(
        update={"state": "ready", "raw_state": "ready", "scope_complete": False, "nodes": ()}
    )


async def test_a_new_server_shown_ready_before_its_nodes_is_set_up_once_they_are_listed(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await _stuck(host_pool_store, hosts, monkeypatch)
    await _look(r, host_pool_db)
    ((external_id, experiment),) = r.cloud.experiments.items()
    _without_nodes(r)

    early = await _look(r, host_pool_db)

    assert (early["state"], early["step"], _reasons(early)) == (
        "waiting",
        "waiting_for_resource",
        [],
    )
    assert early["message"].endswith("has not listed all its nodes yet.")
    r.cloud.experiments[external_id] = experiment
    await r.cloud.finish_boot(external_id)
    assert (await _look(r, host_pool_db))["state"] == "succeeded"


@pytest.mark.parametrize("pooled", [False, True])
async def test_a_server_whose_nodes_are_never_listed_ends_like_one_that_never_boots(
    host_pool_db, host_pool_store, hosts, monkeypatch, pooled
):
    told = []

    async def deliver(event, details):
        if event == "compute_server_boot_timeout":
            told.append(details["reason"])

    monkeypatch.setattr("cloud_agent.application.compute.compute_steps.deliver_event", deliver)
    r = await _stuck(host_pool_store, hosts, monkeypatch)
    await _look(r, host_pool_db)
    if pooled:
        await _pool(r, host_pool_db)
    _without_nodes(r)
    late = await _look(r, host_pool_db, waited=BOOT_LIMIT - timedelta(minutes=1))
    assert late["state"] == "waiting"

    ended = await _look(r, host_pool_db, waited=BOOT_LIMIT)

    assert (ended["state"], _reasons(ended)) == (
        ("failed", ["resource_failed"]) if pooled else ("blocked", ["boot_timeout"])
    )
    assert bool(r.cloud.released) is pooled
    # It is ready, so nobody is told that it does not boot.
    assert ended["message"].startswith(
        "CloudLab did not list this server's nodes within 2 hours; it was released"
        if pooled
        else "CloudLab shows this server as ready, but has not listed all its nodes within 2 hours."
    )
    assert told == ([] if pooled else ["nodes not listed after 2 hours"])
