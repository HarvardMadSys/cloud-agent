"""An unexpected error during an operation does not freeze its server."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import asyncpg
import pytest
from tests.support.audit import BY_ADMIN
from tests.support.compute_resources import resource
from tests.support.compute_workflow import rig, run_next
from tests.support.db import db_config
from tests.support.migrations import apply_migrations, downgrade_to

from cloud_agent.domain.compute import public_operation
from cloud_agent.domain.compute_values import RenewalPolicy
from cloud_agent.schemas.compute import UpdateComputePolicy

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_BEFORE = "0170_drop_mcp_sessions"
_REVISION = "0171_interrupted_operations"


async def test_one_database_error_during_a_read_leaves_the_server_readable(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    assert (await run_next(r))["state"] == "succeeded"
    allocation = await r.repo.get_allocation(r.op["allocation_id"])
    await r.commands.queue_inspection(allocation, request_key="inspect:one")
    original = type(r.repo).observe_allocation
    failed = []

    async def deadlock_once(self, **kwargs):
        if not failed:
            failed.append(True)
            raise asyncpg.DeadlockDetectedError("deadlock detected")
        return await original(self, **kwargs)

    monkeypatch.setattr(type(r.repo), "observe_allocation", deadlock_once)
    interrupted = await run_next(r)
    assert interrupted["state"] == "waiting"
    assert "deadlock" not in interrupted["message"]

    # A renewal that falls due meanwhile does not wait for the read.
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            """UPDATE agent_compute_allocations
            SET expires_at=NOW()+INTERVAL '20 minutes',policy=$2::jsonb WHERE id=$1""",
            allocation["id"],
            '{"enabled":true,"reason":"keep","renew_before_seconds":7200,'
            '"extend_to_horizon_seconds":28800}',
        )
    await r.worker.reconciler.schedule()
    renewal = await r.repo.claim_operation(worker_id="other")
    assert renewal is not None and renewal["kind"] == "extend"
    assert await r.repo.finish_operation(
        operation_id=renewal["id"],
        generation=renewal["generation"],
        worker_id="other",
        state="cancelled",
        step="pending",
    )

    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET next_attempt_at=NOW() WHERE id=$1",
            interrupted["id"],
        )
    again = await run_next(r)
    assert (again["id"], again["state"]) == (interrupted["id"], "succeeded")


async def test_an_extension_that_keeps_failing_lets_its_server_go_on_and_can_be_retried(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    alerts = []

    async def deliver(event, details):
        alerts.append((event, details["reason"]))

    monkeypatch.setattr("cloud_agent.application.compute.compute_steps.deliver_event", deliver)
    r = await rig(host_pool_store, hosts, monkeypatch)
    assert (await run_next(r))["state"] == "succeeded"
    allocation = await r.repo.get_allocation(r.op["allocation_id"])
    target = datetime.now(UTC) + timedelta(hours=8)
    extension = await r.repo.create_operation(
        request_id="extend",
        fingerprint="extend",
        kind="extend",
        allocation_id=allocation["id"],
        parameters={"target_expires_at": target.isoformat(), "reason": "keep"},
        requested_by="admin",
    )
    r.provider.extend = AsyncMock(side_effect=RuntimeError("a bug after the request"))

    async def due_now() -> None:
        async with host_pool_db.acquire() as conn:
            await conn.execute(
                "UPDATE agent_compute_operations SET next_attempt_at=NOW() WHERE id=$1",
                extension["id"],
            )

    inspect = r.provider.inspect.return_value
    await run_next(r)
    r.provider.inspect.side_effect = RuntimeError("a bug in every later read")
    await r.commands.queue_inspection(allocation, request_key="inspect:held")
    for _ in range(4):
        await due_now()
        stopped = await run_next(r)
        assert (stopped["id"], stopped["state"]) == (extension["id"], "waiting")
    # The request may be outstanding, so the read of the same server waits.
    assert await r.repo.claim_operation(worker_id="other") is None
    await due_now()
    stopped = await run_next(r)
    assert (stopped["id"], stopped["state"]) == (extension["id"], "blocked")
    assert stopped["result"]["external_pending"] is True
    assert alerts == [("compute_operation_failing", "extend failed 6 times")]

    r.provider.inspect.side_effect = None
    r.provider.inspect.return_value = inspect.model_copy(update={"observed_at": datetime.now(UTC)})
    read = await run_next(r)
    assert (read["kind"], read["state"]) == ("inspect", "succeeded")
    assert public_operation(stopped)["allowed_actions"] == ["retry"]
    r.provider.inspect.return_value = inspect.model_copy(
        update={"observed_at": datetime.now(UTC), "expires_at": target}
    )
    await r.repo.retry_operation(extension["id"])
    retried = await run_next(r)
    assert (retried["id"], retried["state"]) == (extension["id"], "succeeded")
    r.provider.extend.assert_awaited_once()


async def test_the_upgrade_settles_the_operations_an_error_had_stopped(upgrade_store: Storage):
    """Only a create stays ``unknown``: its provider may hold a resource nobody has identified."""
    repo = upgrade_store.compute_resources
    config = db_config()
    allocation_id, _, _ = await resource(upgrade_store)
    repeated = ["inspect", "extend", "retire", "discard", "upgrade", "import"]
    kinds = [*repeated, "acquire", "rotate"]
    conn = await asyncpg.connect(**config)
    try:
        await conn.executemany(
            """INSERT INTO agent_compute_operations
                   (id,request_id,fingerprint,kind,allocation_id,state,step,next_attempt_at)
               VALUES ($1,$1,$1,$1,$2,'unknown','saved',NOW()+INTERVAL '1 hour')""",
            [(kind, allocation_id) for kind in kinds],
        )
        assert await repo.claim_operation(worker_id="worker") is None

        downgrade_to(config, _BEFORE)
        apply_migrations(config, _REVISION)

        rows = await conn.fetch(
            "SELECT kind,state,step FROM agent_compute_operations WHERE id=ANY($1::text[])", kinds
        )
        assert {row["kind"]: (row["state"], row["step"]) for row in rows} == {
            **dict.fromkeys(repeated, ("waiting", "saved")),
            "acquire": ("unknown", "saved"),
            "rotate": ("blocked", "saved"),
        }
        await conn.execute("UPDATE agent_compute_operations SET state='failed' WHERE id='acquire'")
    finally:
        await conn.close()
    claimed = await repo.claim_operation(worker_id="worker")
    assert claimed is not None and claimed["id"] in repeated


async def test_a_server_only_observed_during_the_upgrade_keeps_its_machine(
    upgrade_store: Storage, monkeypatch
):
    """What the upgrade notes say to do before the upgrade to keep a server being released."""
    config = db_config()
    r = await rig(upgrade_store, upgrade_store.host_pool, monkeypatch)
    assert (await run_next(r))["state"] == "succeeded"
    allocation_id = r.op["allocation_id"]
    release = await r.repo.create_operation(
        request_id="retire",
        fingerprint="retire",
        kind="retire",
        allocation_id=allocation_id,
        parameters={},
        requested_by="admin",
    )
    healthy = r.provider.inspect.return_value
    r.provider.inspect.side_effect = RuntimeError("a lost connection")
    await run_next(r)
    r.provider.inspect.side_effect = None
    conn = await asyncpg.connect(**config)
    try:
        # The control plane being replaced ended it this way.
        await conn.execute(
            "UPDATE agent_compute_operations SET state='unknown',result='{}' WHERE id=$1",
            release["id"],
        )
    finally:
        await conn.close()

    async def shown() -> dict:
        return r.commands.allocation_view(await r.repo.get_allocation(allocation_id))

    async def save(policy: dict, mode: str) -> None:
        await r.commands.update_policy(
            allocation_id,
            UpdateComputePolicy(
                expected_revision=(await shown())["revision"],
                policy=RenewalPolicy(**policy),
                management_mode=mode,
            ),
            **BY_ADMIN,
        )

    renewed = {"enabled": True, "reason": "keep", "extend_to_horizon_seconds": 86400}
    await save(renewed, "manage")
    noted = (await shown())["policy"]
    await save({**noted, "enabled": False, "rotation_enabled": False}, "observe")
    downgrade_to(config, _BEFORE)
    # To the newest: the service as it is now runs next.
    apply_migrations(config)

    resumed = await run_next(r)
    assert (resumed["id"], resumed["state"]) == (release["id"], "blocked")
    assert resumed["result"]["blocked_reasons"][0]["code"] == "unmanaged_scope"
    assert public_operation(resumed)["allowed_actions"] == ["retry", "cancel"]
    await r.repo.cancel_operation(release["id"])
    await save(noted, "manage")
    r.provider.inspect.return_value = healthy.model_copy(update={"observed_at": datetime.now(UTC)})
    allocation = await r.repo.get_allocation(allocation_id)
    await r.commands.queue_inspection(allocation, request_key="inspect:after")
    assert (await run_next(r))["state"] == "succeeded"

    kept = await r.repo.get_allocation(allocation_id)
    assert (kept["desired_state"], kept["observed_state"]) == ("present", "ready")
    assert kept["holds"] == []
    assert kept["management_mode"] == "manage"
    assert (await shown())["policy"] == noted == RenewalPolicy(**renewed).model_dump()
    r.provider.release.assert_not_awaited()


async def test_a_release_queued_behind_a_stopped_read_is_kept_from_running_by_cancelling_it(
    upgrade_store: Storage, monkeypatch
):
    config = db_config()
    r = await rig(upgrade_store, upgrade_store.host_pool, monkeypatch)
    assert (await run_next(r))["state"] == "succeeded"
    allocation = await r.repo.get_allocation(r.op["allocation_id"])
    await r.commands.queue_inspection(allocation, request_key="inspect:stopped")
    conn = await asyncpg.connect(**config)
    try:
        await conn.execute(
            "UPDATE agent_compute_operations SET state='unknown' WHERE kind='inspect'"
        )
    finally:
        await conn.close()
    release = await r.repo.create_operation(
        request_id="retire",
        fingerprint="retire",
        kind="retire",
        allocation_id=allocation["id"],
        parameters={},
        requested_by="admin",
    )
    assert await r.repo.claim_operation(worker_id="worker") is None

    assert (await r.repo.cancel_operation(release["id"]))["state"] == "cancelled"
    downgrade_to(config, _BEFORE)
    # To the newest: the service as it is now runs next.
    apply_migrations(config)

    read = await run_next(r)
    assert (read["kind"], read["state"]) == ("inspect", "succeeded")
    assert await r.repo.claim_operation(worker_id="worker") is None
    kept = await r.repo.get_allocation(allocation["id"])
    assert (kept["desired_state"], kept["observed_state"]) == ("present", "ready")
    r.provider.release.assert_not_awaited()


@pytest.mark.parametrize(
    ("result", "paused"),
    [
        ('{"hold_set":true}', False),
        ('{"hold_set":true,"source_stopping":false,"source_stopped":false}', False),
        ('{"hold_set":true,"source_stopping":true}', True),
        ('{"hold_set":true,"source_stopping":true,"source_stopped":true,"rebound":true}', True),
    ],
)
async def test_the_upgrade_lifts_a_moves_pause_only_before_its_host_began_to_stop(
    upgrade_store: Storage, result, paused
):
    config = db_config()
    allocation_id, _, _ = await resource(upgrade_store, upgrade_store.host_pool)
    conn = await asyncpg.connect(**config)
    try:
        await conn.execute(
            """INSERT INTO agent_compute_operations
                   (id,request_id,fingerprint,kind,allocation_id,state,step,result)
               VALUES ('move','move','move','rotate',$1,'unknown','draining',$2::jsonb)""",
            allocation_id,
            result,
        )
        await conn.execute(
            """INSERT INTO agent_host_admission_holds(host,allocation_id,purpose,source_id,scope)
               VALUES ('machine',$1,'rotation','move','all_claims'),
                      ('machine',$1,'lease_deadline',$1,'new_groups')""",
            allocation_id,
        )

        downgrade_to(config, _BEFORE)
        apply_migrations(config, _REVISION)

        move = await conn.fetchrow(
            "SELECT state,(result->>'hold_set')::boolean AS hold_set "
            "FROM agent_compute_operations WHERE id='move'"
        )
        assert (move["state"], move["hold_set"]) == ("blocked", paused)
        holds = {
            row["purpose"] for row in await conn.fetch("SELECT * FROM agent_host_admission_holds")
        }
        assert holds == {"lease_deadline"} | ({"rotation"} if paused else set())
    finally:
        await conn.close()
