"""A move whose archives do not fit on the replacement leaves the old Host running."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from tests.support.compute_rotation import ready_slot, rig, rotation_of, run_all

from cloud_agent.ports.external.compute_provider import ProviderError
from cloud_agent.ports.external.host_bootstrap import ArchiveRoom
from cloud_agent.schemas.compute import RotateComputeRequest
from cloud_agent.storage._sql.compute_admission import host_compute_admission

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

GIB = 1024**3


async def _move(r, db, source):
    await r.commands.rotate(
        r.allocation_id,
        RotateComputeRequest(request_id="move-now", expected_revision=source["revision"]),
        actor="admin",
    )
    await run_all(r, db)
    return await rotation_of(r, r.allocation_id)


async def test_archives_that_do_not_fit_block_the_move_before_the_host_stops(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, host = await ready_slot(r, host_pool_db)
    # Two GiB stay free for the system.
    r.nodes.room = ArchiveRoom(needed_bytes=40 * GIB, free_bytes=41 * GIB)

    rotation = await _move(r, host_pool_db, source)

    assert rotation["state"] == "blocked"
    [reason] = rotation["result"]["blocked_reasons"]
    assert reason["code"] == "replacement_disk_full"
    assert "40.0 GiB of archives" in reason["message"]
    assert "41.0 GiB free" in reason["message"]
    assert ("stop", "first-node") not in r.nodes.calls
    async with host_pool_db.acquire() as conn:
        new_groups, claims = await host_compute_admission(conn, host)
    assert new_groups and claims
    assert r.cloud.released == []

    # Once they are uploaded, a retry goes on with the same replacement.
    r.nodes.room = ArchiveRoom(needed_bytes=GIB, free_bytes=41 * GIB)
    await r.repo.retry_operation(rotation["id"])
    await run_all(r, host_pool_db)
    assert (await rotation_of(r, r.allocation_id))["state"] == "succeeded"
    assert r.nodes.calls.count(("stage", "t1-node")) == 1


@pytest.mark.parametrize(
    "answer",
    [
        ArchiveRoom(needed_bytes=0, free_bytes=0),
        ProviderError("ssh_connection_failed", "The connection was lost.", retryable=True),
    ],
    ids=["nothing-to-copy", "no-answer"],
)
async def test_a_move_goes_on_without_archives_or_without_an_answer(
    host_pool_db, host_pool_store, hosts, monkeypatch, answer
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, _ = await ready_slot(r, host_pool_db)
    r.nodes.archive_room = AsyncMock(side_effect=[answer])

    rotation = await _move(r, host_pool_db, source)

    assert rotation["state"] == "succeeded", rotation
