"""A lease change saved while a server moves to a new node stays with the server."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.compute_rotation import ready_slot, rig, rotation_of, run_all, successor_of
from tests.support.services import use_services

from cloud_agent.api import admin_compute
from cloud_agent.api.deps import verify_admin_access
from cloud_agent.application.configuration import checked_edits
from cloud_agent.domain.compute import LEASE_IS_ON_THE_OTHER_NODE
from cloud_agent.domain.configuration import ConfigurationChanged, Edit, SettingsRefused
from cloud_agent.schemas.compute import RotateComputeRequest

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_LEFT_ALONE = {"enabled": False, "rotation_enabled": False}


@pytest.fixture(name="move")
async def _move(host_pool_db, host_pool_store, hosts, monkeypatch):
    """A server about to move, and a way to act when its nodes reach a step."""
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, host = await ready_slot(r, host_pool_db)
    app = FastAPI()
    app.include_router(admin_compute.router)
    use_services(app, storage=host_pool_store, compute_commands=r.commands)
    app.dependency_overrides[verify_admin_access] = lambda: "admin:ada"

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:

        async def save(allocation_id: str, **changes):
            row = await r.repo.get_allocation(allocation_id)
            return await client.patch(
                f"/admin/agent/compute-allocations/{allocation_id}/policy",
                json={
                    "expected_revision": row["revision"],
                    "policy": {**row["policy"], **changes.pop("policy", {})},
                    **changes,
                },
            )

        def when(step: str, node: str, action) -> None:
            """Run ``action`` the first time ``step`` reaches ``node``, before its effect."""
            original, ran = getattr(r.nodes, step), []

            async def reached(*args, **kwargs):
                end = args[1] if step == "transfer" else args[0]
                if end.display_name == node and not ran:
                    ran.append(True)
                    await action()
                return await original(*args, **kwargs)

            monkeypatch.setattr(r.nodes, step, reached)

        async def run() -> dict:
            current = await r.repo.get_allocation(source["id"])
            await r.commands.rotate(
                source["id"],
                RotateComputeRequest(request_id="move-now", expected_revision=current["revision"]),
                actor="admin",
            )
            await run_all(r, host_pool_db)
            return await rotation_of(r, source["id"])

        async def server() -> dict:
            """The allocation the Host is on."""
            node = await host_pool_db.fetchval(
                """SELECT n.allocation_id FROM agent_runner_hosts h
                   JOIN agent_compute_nodes n ON n.id = h.compute_node_id WHERE h.host = $1""",
                host,
            )
            return await r.repo.get_allocation(node)

        yield SimpleNamespace(
            r=r,
            db=host_pool_db,
            store=host_pool_store,
            host=host,
            source=source,
            save=save,
            when=when,
            run=run,
            server=server,
        )


async def _switch_records(db) -> list[dict]:
    rows = await db.fetch(
        """SELECT target_id, details::text FROM agent_admin_audit_log
           WHERE action='agent.compute.allocation.policy' AND actor_id='service:compute-rotation'
           ORDER BY id"""
    )
    return [{"target": row["target_id"], **json.loads(row["details"])} for row in rows]


async def test_a_change_during_the_preparation_goes_along(move):
    async def leave_alone():
        answer = await move.save(move.source["id"], policy=_LEFT_ALONE)
        assert answer.status_code == 200, answer.text

    move.when("stop", "first-node", leave_alone)

    rotation = await move.run()

    assert rotation["state"] == "succeeded", rotation
    server = await move.server()
    assert server["id"] != move.source["id"]
    assert server["policy"] == {**move.source["policy"], **_LEFT_ALONE}
    [record] = await _switch_records(move.db)
    assert record["target"] == server["id"]
    assert record["changes"] == {
        "enabled": {"previous": True, "value": False},
        "rotation_enabled": {"previous": True, "value": False},
    }
    assert (record["host"], record["revision"]) == (move.host, server["policy_revision"])


async def test_a_lease_nobody_manages_any_more_stays_so(move):
    async def only_watch():
        answer = await move.save(move.source["id"], policy=_LEFT_ALONE, management_mode="observe")
        assert answer.status_code == 200, answer.text

    move.when("stop", "first-node", only_watch)
    await move.r.commands.rotate(
        move.source["id"],
        RotateComputeRequest(request_id="move-now", expected_revision=move.source["revision"]),
        actor="admin",
    )
    for _ in range(60):
        claimed = await move.r.repo.claim_operation(worker_id="rotation-test")
        if claimed is None:
            await move.db.execute(
                "UPDATE agent_compute_operations SET next_attempt_at=NOW() WHERE state='waiting'"
            )
            continue
        await move.r.worker.execute_claimed(claimed)
        if (await move.server())["id"] != move.source["id"]:
            break
    server = await move.server()
    assert server["id"] != move.source["id"]
    assert server["management_mode"] == "observe"


async def test_a_move_without_a_change_records_none(move):
    assert (await move.run())["state"] == "succeeded"
    assert (await move.server())["policy"] == move.source["policy"]
    assert await _switch_records(move.db) == []


async def test_a_change_after_the_switch_stays(move):
    refused = []

    async def leave_alone():
        # The old node keeps its records until its release.
        refused.append(await move.save(move.source["id"], policy=_LEFT_ALONE))
        answer = await move.save((await move.server())["id"], policy=_LEFT_ALONE)
        assert answer.status_code == 200, answer.text

    move.when("deploy", "t1-node", leave_alone)

    assert (await move.run())["state"] == "succeeded"

    server = await move.server()
    assert server["id"] != move.source["id"]
    assert server["policy"] == {**move.source["policy"], **_LEFT_ALONE}
    [answer] = refused
    assert answer.status_code == 409
    assert "other node" in answer.text


async def test_a_review_from_before_the_switch_changes_neither_node(move):
    conflicts, refusals = [], []

    async def leave_alone():
        async def save(allocation_id: str, reviewed: int) -> None:
            edits, _ = checked_edits([Edit("lease", _LEFT_ALONE, allocation_id, reviewed)])
            await move.store.configuration.save(edits, actor_id="admin:ada", admin_ip="192.0.2.1")

        reviewed = move.source["policy_revision"]
        with pytest.raises(SettingsRefused) as refused:
            await save(move.source["id"], reviewed)
        refusals.extend(refused.value.refusals)
        server = (await move.server())["id"]
        with pytest.raises(ConfigurationChanged) as raised:
            await save(server, reviewed)
        conflicts.extend(raised.value.conflicts)
        await save(server, conflicts[0].revision)

    move.when("deploy", "t1-node", leave_alone)

    assert (await move.run())["state"] == "succeeded"

    server = await move.server()
    assert server["id"] != move.source["id"]
    assert server["policy"] == {**move.source["policy"], **_LEFT_ALONE}
    assert {one.key: one.message for one in refusals} == dict.fromkeys(
        _LEFT_ALONE, LEASE_IS_ON_THE_OTHER_NODE
    )
    assert {one.key: one.value for one in conflicts} == dict.fromkeys(_LEFT_ALONE, True)


async def test_the_node_being_prepared_takes_no_change_of_its_own(move):
    refused = []

    async def change():
        [candidate] = await successor_of(move.db, move.source["id"])
        refused.append(await move.save(candidate["id"], policy=_LEFT_ALONE))

    move.when("stop", "first-node", change)
    assert (await move.run())["state"] == "succeeded"
    assert [answer.status_code for answer in refused] == [409]


async def test_a_move_that_fails_before_the_switch_keeps_the_change(move):
    move.r.nodes.fail_final_copy = True
    saved = {**_LEFT_ALONE, "node_types": ["t1"]}

    async def leave_alone():
        assert (await move.save(move.source["id"], policy=saved)).status_code == 200

    move.when("stop", "first-node", leave_alone)

    rotation = await move.run()

    assert rotation["state"] != "succeeded", rotation
    server = await move.server()
    assert server["id"] == move.source["id"]
    assert server["policy"] == {**move.source["policy"], **saved}


async def test_a_move_that_goes_back_after_the_switch_brings_the_change_back(move):
    move.r.nodes.fail_start_on = {"t1-node"}
    saved = {**_LEFT_ALONE, "node_types": ["t1"]}

    async def leave_alone():
        server = await move.server()
        assert server["id"] != move.source["id"]
        assert (await move.save(server["id"], policy=saved)).status_code == 200

    move.when("deploy", "t1-node", leave_alone)

    rotation = await move.run()

    assert rotation["state"] != "succeeded", rotation
    server = await move.server()
    assert server["id"] == move.source["id"]
    assert server["policy"] == {**move.source["policy"], **saved}
    [record] = await _switch_records(move.db)
    assert record["target"] == move.source["id"]
