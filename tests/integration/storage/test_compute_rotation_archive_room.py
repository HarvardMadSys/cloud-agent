"""A move whose archives do not fit on the replacement leaves the old Host running."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from tests.support.compute_rotation import ready_slot, rig, rotation_of, run_all

from cloud_agent.application import compute_steps
from cloud_agent.ports.external.compute_provider import ProviderError
from cloud_agent.ports.external.host_bootstrap import ArchiveRoom
from cloud_agent.schemas.compute import RotateComputeRequest
from cloud_agent.storage._sql.compute_admission import host_compute_admission

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

GIB = 1024**3


async def _queue(r, source):
    await r.commands.rotate(
        r.allocation_id,
        RotateComputeRequest(request_id="move-now", expected_revision=source["revision"]),
        actor="admin",
    )


async def _move(r, db, source):
    await _queue(r, source)
    await run_all(r, db)
    return await rotation_of(r, r.allocation_id)


async def test_archives_that_stay_and_do_not_fit_block_the_move_before_the_host_stops(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, host = await ready_slot(r, host_pool_db)
    # Two GiB stay free for the system.
    r.nodes.room = ArchiveRoom(needed_bytes=40 * GIB, lasting_bytes=40 * GIB, free_bytes=41 * GIB)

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


class Looks:
    """The archives a move finds at each look, with what the admin and the Host saw before it."""

    def __init__(self, r, db, host, monkeypatch, *rooms) -> None:
        self.r, self.db, self.host, self.rooms = r, db, host, list(rooms)
        self.claims: list[bool] = []
        self.alerts: list[tuple[str, str]] = []
        self.expires: list[datetime] = []
        r.nodes.archive_room = self.look

        async def deliver(event, fields):
            self.alerts.append((event, fields["reason"]))

        monkeypatch.setattr(compute_steps, "deliver_event", deliver)

    async def look(self, source, target, *, host):
        room = self.rooms.pop(0)
        if self.expires:
            # Read by the next run of the move.
            async with self.db.acquire() as conn:
                await conn.execute(
                    "UPDATE agent_compute_allocations SET expires_at=$2 WHERE id=$1",
                    self.r.allocation_id,
                    self.expires.pop(0),
                )
        if isinstance(room, Exception):
            raise room
        return room

    async def run(self) -> dict:
        """Run the move to its end, and note at every wait whether the Host may take work."""
        execute = self.r.worker.execute_claimed

        async def noted(operation):
            await execute(operation)
            rotation = await rotation_of(self.r, self.r.allocation_id)
            if rotation["state"] == "waiting" and rotation["step"] == "waiting_for_disk":
                async with self.db.acquire() as conn:
                    self.claims.append((await host_compute_admission(conn, self.host))[1])

        self.r.worker.execute_claimed = noted
        await run_all(self.r, self.db)
        return await rotation_of(self.r, self.r.allocation_id)

    @property
    def waits(self) -> list[str]:
        return [why for event, why in self.alerts if event == "compute_rotation_waits_for_disk"]


SHORT = ArchiveRoom(needed_bytes=40 * GIB, lasting_bytes=4096, free_bytes=20 * GIB)


@pytest.mark.parametrize(
    "second",
    [SHORT, ProviderError("ssh_connection_failed", "The connection was lost.", retryable=True)],
    ids=["still-short", "no-answer"],
)
async def test_a_move_goes_on_by_itself_once_the_archives_are_stored(
    host_pool_db, host_pool_store, hosts, monkeypatch, second
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, host = await ready_slot(r, host_pool_db)
    gone = ArchiveRoom(needed_bytes=4096, lasting_bytes=4096, free_bytes=20 * GIB)
    looks = Looks(r, host_pool_db, host, monkeypatch, SHORT, second, gone)
    await _queue(r, source)

    rotation = await looks.run()

    assert rotation["state"] == "succeeded", rotation
    assert rotation["result"]["attempts"] == []
    # The Host took new work during both waits, and the admin heard of it once.
    assert looks.claims == [True, True]
    [why] = looks.waits
    assert "22.0 GiB missing" in why
    assert looks.rooms == []


async def test_the_admin_reads_the_figures_before_the_lease_of_a_move_without_room_ends(
    host_pool_db, host_pool_store, hosts, monkeypatch
):
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, host = await ready_slot(r, host_pool_db)
    looks = Looks(r, host_pool_db, host, monkeypatch, SHORT, SHORT, SHORT)
    # A turn may take two hours, and the switch gets 40 minutes.
    late = (datetime.now(UTC) + timedelta(hours=2)).replace(microsecond=0)
    looks.expires = [late, datetime.now(UTC) + timedelta(minutes=39)]
    await _queue(r, source)

    rotation = await looks.run()

    assert rotation["state"] == "blocked"
    [reason] = rotation["result"]["blocked_reasons"]
    assert reason["code"] == "replacement_disk_full"
    assert "40.0 GiB of archives" in reason["message"]
    assert "20.0 GiB free" in reason["message"]
    # First with the old end of the lease, then with the new one. A new turn could outlast that.
    assert len(looks.waits) == 2
    assert f"by {late - timedelta(minutes=40):%Y-%m-%d %H:%M} UTC" in looks.waits[1]
    assert looks.claims == [True, False]
    assert ("compute_rotation_blocked", "replacement_disk_full") in looks.alerts
    assert ("stop", "first-node") not in r.nodes.calls
    async with host_pool_db.acquire() as conn:
        assert await host_compute_admission(conn, host) == (True, True)
    assert r.cloud.released == []
