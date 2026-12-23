"""A server that is being released is not moved to a replacement node."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from tests.support.compute_rotation import ready_slot, rig, run_all

from cloud_agent.domain.compute import ComputeRefusal
from cloud_agent.ports.external.compute_provider import ProviderReceipt
from cloud_agent.schemas.compute import RetireComputeRequest, RotateComputeRequest

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _run_due(r, db) -> None:
    """Let every wait elapse once and run what is due then."""
    async with db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET next_attempt_at=NOW() WHERE state='waiting'"
        )
    while (operation := await r.repo.claim_operation(worker_id="release-test")) is not None:
        await r.worker.execute_claimed(operation)


async def _only(r, kind: str) -> dict:
    [operation] = await r.repo.list_operations(allocation_id=r.allocation_id, kinds=[kind])
    return operation


async def _moves(r) -> list[dict]:
    return await r.repo.list_operations(allocation_id=r.allocation_id, kinds=["rotate"])


def _lists_nodes(r, external_id: str, whole: bool) -> None:
    shown = r.cloud.experiments[external_id]
    r.cloud.experiments[external_id] = shown.model_copy(
        update={"scope_complete": whole, "state": "ready" if whole else "pending"}
    )


async def _released_with_its_extension_given_up(r, db) -> str:
    """Two hours before its lease ends, a server restarts, and its renewal went unanswered.

    The release was requested meanwhile and has not run: the renewal held it back until now.
    """
    server, _ = await ready_slot(r, db)
    experiment = server["external_id"]
    r.cloud.experiments[experiment] = r.cloud.experiments[experiment].model_copy(
        update={"expires_at": datetime.now(UTC) + timedelta(hours=2)}
    )
    await r.commands.queue_inspection(server, request_key="inspect:two-hours-left")
    await _run_due(r, db)
    r.cloud.extend = AsyncMock(
        side_effect=lambda ref, _request: ProviderReceipt(outcome="unknown", resource=ref)
    )
    await r.worker.reconciler.schedule()
    await _run_due(r, db)
    assert (await _only(r, "extend"))["result"]["external_pending"] is True

    server = await r.repo.get_allocation(r.allocation_id)
    await r.commands.retire(
        r.allocation_id,
        RetireComputeRequest(request_id="release", expected_revision=server["revision"]),
        actor="admin",
    )
    _lists_nodes(r, experiment, whole=False)
    async with db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET next_attempt_at=NOW(),result=result || "
            "jsonb_build_object('extension_requested_at',(NOW()-INTERVAL '11 minutes')::text) "
            "WHERE kind='extend'"
        )
    extension = await r.repo.claim_operation(worker_id="release-test", kinds=("extend",))
    assert extension is not None
    await r.worker.execute_claimed(extension)
    assert (await _only(r, "extend"))["step"] == "extension_unconfirmed"
    assert (await _only(r, "retire"))["state"] == "pending"
    return experiment


async def test_a_server_being_released_is_not_moved_and_its_records_can_be_removed(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    experiment = await _released_with_its_extension_given_up(r, host_pool_db)

    for _ in range(3):
        # First the release has not run yet, then it waits for the node list.
        await r.worker.reconciler.schedule()
        assert await _moves(r) == []
        server = await r.repo.get_allocation(r.allocation_id)
        with pytest.raises(ComputeRefusal) as refused:
            await r.commands.rotate(
                r.allocation_id,
                RotateComputeRequest(request_id="move", expected_revision=server["revision"]),
                actor="admin",
            )
        assert refused.value.code == "resource_retiring"
        await _run_due(r, host_pool_db)
        assert (await _only(r, "retire"))["state"] == "waiting"
    assert server["desired_state"] == "absent"

    _lists_nodes(r, experiment, whole=True)
    await run_all(r, host_pool_db)
    assert (await _only(r, "retire"))["state"] == "succeeded"
    server = await r.repo.get_allocation(r.allocation_id)
    await r.commands.remove_server(r.allocation_id, expected_revision=server["revision"])
    assert await r.repo.get_allocation(r.allocation_id) is None


@pytest.mark.parametrize("has_run", [False, True], ids=["queued", "waiting"])
async def test_a_server_whose_release_was_cancelled_is_moved_again(
    host_pool_db, host_pool_store, hosts, monkeypatch, has_run
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    await _released_with_its_extension_given_up(r, host_pool_db)
    if has_run:
        await _run_due(r, host_pool_db)
    await r.worker.reconciler.schedule()
    assert await _moves(r) == []

    await r.repo.cancel_operation((await _only(r, "retire"))["id"])
    await r.worker.reconciler.schedule()

    [move] = await _moves(r)
    assert move["parameters"]["trigger"] == "renewal_refused"
