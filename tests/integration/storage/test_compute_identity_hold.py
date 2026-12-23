"""A Host is paused while its server answers under another identity, and no longer."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from tests.support.compute_workflow import rig, run_next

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
