"""A Host is paused while its server answers under another identity, and no longer."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from tests.support.compute_workflow import rig, run_next

from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.ports.external.compute_provider import ProviderError, ProviderReceipt
from cloud_agent.storage._sql.compute_admission import host_compute_admission

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _served(host_pool_store, hosts, monkeypatch):
    r = await rig(host_pool_store, hosts, monkeypatch)
    done = await run_next(r)
    assert done["state"] == "succeeded", done
    return r, await r.repo.get_allocation(r.op["allocation_id"])


def _answers(r, **changes) -> None:
    """What the provider shows from now on: the healthy server, with ``changes``."""

    async def inspect(_ref):
        now = datetime.now(UTC)
        return r.observation.model_copy(
            update={"observed_at": now, "expires_at": now + timedelta(hours=4), **changes}
        )

    r.provider.inspect.side_effect = inspect


def _renamed(r):
    node = r.observation.nodes[0]
    return (node.model_copy(update={"instance_identity": "someone-else"}),)


_RESTARTING = {"state": "pending", "raw_state": "provisioned", "scope_complete": False}


async def _read(r, allocation_id: str, key: str) -> dict:
    allocation = await r.repo.get_allocation(allocation_id)
    await r.commands.queue_inspection(allocation, request_key=f"inspect:{key}")
    return await run_next(r)


async def _admission(db, allocation) -> tuple[bool, bool]:
    async with db.acquire() as conn:
        return await host_compute_admission(conn, allocation["hosts"][0]["host"])


async def test_the_pause_ends_once_the_known_nodes_answer_again(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r, allocation = await _served(host_pool_store, hosts, monkeypatch)
    _answers(r, nodes=_renamed(r))
    odd = await _read(r, allocation["id"], "odd")
    assert odd["result"]["blocked_reasons"][0]["code"] == "resource_state_conflict"
    assert await _admission(host_pool_db, allocation) == (False, False)

    # A list without its nodes, as during a restart, confirms nothing.
    _answers(r, **_RESTARTING, nodes=())
    assert (await _read(r, allocation["id"], "restarting"))["state"] == "succeeded"
    assert await _admission(host_pool_db, allocation) == (False, False)
    _answers(r, nodes=_renamed(r))
    assert (await _read(r, allocation["id"], "still-odd"))["state"] == "blocked"
    assert await _admission(host_pool_db, allocation) == (False, False)

    _answers(r)
    assert (await _read(r, allocation["id"], "itself"))["state"] == "succeeded"
    assert await _admission(host_pool_db, allocation) == (True, True)


@pytest.mark.parametrize("nodes_listed", [True, False], ids=["nodes-listed", "no-node-listed"])
async def test_a_release_during_a_restart_waits_and_can_be_cancelled(
    host_pool_db, host_pool_store, hosts, monkeypatch, nodes_listed
):
    """CloudLab reports a complete node list only for a ``ready`` experiment."""
    r, allocation = await _served(host_pool_store, hosts, monkeypatch)
    _answers(r, **_RESTARTING, **({} if nodes_listed else {"nodes": ()}))
    await r.repo.create_operation(
        request_id="retire",
        fingerprint="retire",
        kind="retire",
        allocation_id=allocation["id"],
        parameters={},
        requested_by="admin",
    )
    release = await run_next(r)
    assert release["state"] == "waiting", release
    assert release["result"]["blocked_reasons"][0]["code"] == "resource_scope_incomplete"
    r.provider.release.assert_not_awaited()

    assert (await r.repo.cancel_operation(release["id"]))["state"] == "cancelled"
    _answers(r)
    assert (await _read(r, allocation["id"], "after"))["state"] == "succeeded"
    assert await _admission(host_pool_db, allocation) == (True, True)


async def _queue(r, allocation, kind: str, **parameters) -> str:
    row = await r.repo.create_operation(
        request_id=kind,
        fingerprint=kind,
        kind=kind,
        allocation_id=allocation["id"],
        parameters=parameters,
        requested_by="admin",
    )
    return row["id"]


async def _run_due(r, db) -> None:
    """Let every wait elapse and run each due operation once."""
    async with db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET next_attempt_at=NOW() WHERE state='waiting'"
        )
    while (claimed := await r.repo.claim_operation(worker_id="workflow")) is not None:
        await r.worker.execute_claimed(claimed)


async def test_a_release_goes_on_by_itself_once_the_provider_lists_every_node_again(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    """Meanwhile a read of the server only waits, and no extension is sent for it."""
    r, allocation = await _served(host_pool_store, hosts, monkeypatch)
    alerts = AsyncMock()
    monkeypatch.setattr("cloud_agent.application.compute.compute_steps.deliver_event", alerts)
    r.provider.extend = AsyncMock()
    _answers(r, **_RESTARTING, nodes=())
    release = await _queue(r, allocation, "retire")
    read = await _queue(r, allocation, "inspect")
    target = datetime.now(UTC) + timedelta(hours=12)
    extension = await _queue(
        r, allocation, "extend", target_expires_at=target.isoformat(), reason="Finish"
    )

    for _ in range(12):
        await _run_due(r, host_pool_db)
    for operation in (release, read, extension):
        waiting = await r.repo.get_operation(operation)
        assert waiting["state"] == "waiting", waiting
        assert waiting["result"]["blocked_reasons"][0]["code"] == "resource_scope_incomplete"
    assert [call.args[1]["reason"] for call in alerts.await_args_list] == [
        "retire waits: resource_scope_incomplete"
    ]

    _answers(r)
    r.provider.release.return_value = ProviderReceipt(
        outcome="confirmed",
        resource=r.observation.ref,
        observation=r.observation.model_copy(update={"state": "terminated", "nodes": ()}),
    )
    await _run_due(r, host_pool_db)
    assert (await r.repo.get_operation(release))["state"] == "succeeded"
    r.provider.release.assert_awaited_once()
    r.provider.extend.assert_not_awaited()
    assert alerts.await_count == 1


async def test_a_release_gets_its_turn_after_an_extension_whose_answer_was_lost(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    """The extension is sent while the list is whole for a moment, and holds the release back."""
    r, allocation = await _served(host_pool_store, hosts, monkeypatch)
    alerts = AsyncMock()
    monkeypatch.setattr("cloud_agent.application.compute.compute_steps.deliver_event", alerts)
    lease_end = datetime.now(UTC) + timedelta(hours=4)
    _answers(r, **_RESTARTING, nodes=(), expires_at=lease_end)
    release = await _queue(r, allocation, "retire")
    await _run_due(r, host_pool_db)
    _answers(r, expires_at=lease_end)
    r.provider.extend = AsyncMock(side_effect=ProviderError("result_unknown", "no answer"))
    target = (lease_end + timedelta(hours=8)).isoformat()
    extension = await _queue(r, allocation, "extend", target_expires_at=target, reason="Finish")
    assert (await run_next(r))["id"] == extension

    _answers(r, **_RESTARTING, nodes=(), expires_at=lease_end)
    await _run_due(r, host_pool_db)
    assert (await r.repo.get_operation(release))["result"]["incomplete_reads"] == 1
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET result=result || jsonb_build_object("
            "'extension_requested_at',(NOW() - INTERVAL '11 minutes')::text) WHERE id=$1",
            extension,
        )
    for _ in range(9):
        await _run_due(r, host_pool_db)
    given_up = await r.repo.get_operation(extension)
    assert (given_up["state"], given_up["step"]) == ("blocked", "extension_unconfirmed")
    r.provider.extend.assert_awaited_once()
    assert (await r.repo.get_operation(release))["result"]["incomplete_reads"] >= 9
    assert [call.args[1]["reason"] for call in alerts.await_args_list] == [
        "retire waits: resource_scope_incomplete"
    ]


async def test_an_alert_whose_worker_stopped_is_sent_by_the_one_that_claims_next(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r, allocation = await _served(host_pool_store, hosts, monkeypatch)
    alerts = AsyncMock(side_effect=[asyncio.CancelledError(), None])
    monkeypatch.setattr("cloud_agent.application.compute.compute_steps.deliver_event", alerts)
    _answers(r, **_RESTARTING, nodes=())
    release = await _queue(r, allocation, "retire")
    for _ in range(9):
        await _run_due(r, host_pool_db)
    assert alerts.await_count == 1
    assert (await r.repo.get_operation(release))["state"] == "running"

    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET lease_expires_at=NOW() WHERE id=$1", release
        )
    for _ in range(3):
        await _run_due(r, host_pool_db)
    assert alerts.await_count == 2
    assert (await r.repo.get_operation(release))["state"] == "waiting"


@pytest.mark.parametrize("submitted", [False, True], ids=["not-committed", "delete-unanswered"])
async def test_a_server_whose_release_waits_for_the_node_list_can_be_forced_out(
    host_pool_db, host_pool_store, hosts, monkeypatch, submitted
):
    """What an administrator can do when the machine is gone and the list never comes."""
    r, allocation = await _served(host_pool_store, hosts, monkeypatch)
    release = await _queue(r, allocation, "retire")
    if submitted:
        r.provider.release.side_effect = ProviderError("result_unknown", "no answer")
        await _run_due(r, host_pool_db)
    _answers(r, state="ready", scope_complete=False, nodes=())
    for _ in range(9):
        await _run_due(r, host_pool_db)
    waiting = await r.repo.get_operation(release)
    assert waiting["state"] == "waiting", waiting
    assert bool(waiting["result"].get("external_pending")) is submitted
    assert ("cancel the release" in waiting["message"]) is not submitted
    assert "choose Remove server and tick that it is" in waiting["message"]
    if submitted:
        with pytest.raises(StorageConflict) as refused:
            await r.repo.cancel_operation(release)
        assert refused.value.code is ConflictCode.RELEASE_COMMITTED

    server = await r.repo.get_allocation(allocation["id"])
    with pytest.raises(StorageConflict) as refused:
        await r.commands.remove_server(server["id"], expected_revision=server["revision"])
    # The web offers the forced removal after either refusal.
    assert refused.value.code is (
        ConflictCode.EXTERNAL_OPERATION_UNRESOLVED
        if submitted
        else ConflictCode.RESOURCE_RELEASE_REQUIRED
    )
    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_runner_hosts SET last_heartbeat_at=NOW() - INTERVAL '20 minutes'"
        )
    kept_by = await r.commands.force_remove_server(
        server["id"], expected_revision=server["revision"], on_ended=AsyncMock()
    )
    assert kept_by is None
    assert await r.repo.get_allocation(server["id"]) is None


async def test_a_release_still_pauses_a_server_with_another_identity(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    """Even in an incomplete list, a node that is not a known one is a changed identity."""
    r, allocation = await _served(host_pool_store, hosts, monkeypatch)
    _answers(r, **_RESTARTING, nodes=_renamed(r))
    await r.repo.create_operation(
        request_id="retire",
        fingerprint="retire",
        kind="retire",
        allocation_id=allocation["id"],
        parameters={},
        requested_by="admin",
    )
    release = await run_next(r)
    assert release["state"] == "blocked", release
    assert release["result"]["blocked_reasons"][0]["code"] == "resource_identity_changed"
    await r.repo.cancel_operation(release["id"])
    assert await _admission(host_pool_db, allocation) == (False, False)
