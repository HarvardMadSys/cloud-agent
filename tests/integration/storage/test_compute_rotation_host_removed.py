"""A Host removed during its move: the replacement's copy goes only when the old server has the files."""

from __future__ import annotations

import pytest
from tests.support.admin_sandboxes import seed
from tests.support.compute_rotation import ready_slot, rig, rotation_of, run_all, successor_of

from cloud_agent.domain.compute import public_operation
from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.ports.external.compute_provider import ProviderError
from cloud_agent.schemas.compute import RotateComputeRequest

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]
SILENT, ENDED = "source_silent_copy_kept", "source_ended_copy_kept"


class Removal:
    """A move that has copied once, on whose old server ``removed`` and the machine's end follow."""

    def __init__(self, r, db, store, hosts, source, host) -> None:
        self.r, self.db, self.store, self.hosts = r, db, store, hosts
        self.source, self.host = source, host
        self.unreachable = False
        for name in ("inventory", "stop", "transfer", "deploy"):
            setattr(r.nodes, name, self._over_ssh(getattr(r.nodes, name)))
        execute = r.worker.execute_claimed

        async def with_maintenance(operation):
            # The pool's maintenance runs all the time.
            await hosts.finish_host_removals()
            await execute(operation)
            await hosts.finish_host_removals()

        r.worker.execute_claimed = with_maintenance

    def _over_ssh(self, call):
        async def answer(node, *args, **kwargs):
            if self.unreachable and node.display_name == "first-node":
                raise ProviderError("ssh_connection_failed", "SSH verification failed")
            return await call(node, *args, **kwargs)

        return answer

    async def sql(self, statement: str, *args) -> None:
        async with self.db.acquire() as conn:
            await conn.execute(statement, *args)

    async def copied(self) -> None:
        """Run the move until its replacement holds the first copy."""
        await self.r.commands.rotate(
            self.r.allocation_id,
            RotateComputeRequest(request_id="move", expected_revision=self.source["revision"]),
            actor="admin",
        )
        for _ in range(60):
            candidates = await successor_of(self.db, self.r.allocation_id)
            if candidates:
                [acquire] = await self.r.repo.list_operations(
                    allocation_id=candidates[0]["id"], kinds=["acquire"]
                )
                if acquire["state"] == "succeeded":
                    return
            operation = await self.r.repo.claim_operation(worker_id="rotation-test")
            if operation is not None:
                await self.r.worker.execute_claimed(operation)
            else:
                await self.sql(
                    "UPDATE agent_compute_operations SET next_attempt_at=NOW() "
                    "WHERE state='waiting'"
                )
        raise AssertionError("the replacement was never copied to")

    async def settle(self) -> dict:
        await run_all(self.r, self.db)
        return await rotation_of(self.r, self.r.allocation_id)

    async def machine_ends(self, how: str) -> None:
        if how in ("silent", "ended"):
            self.unreachable = True
        if how == "ended":
            await self.r.repo.observe_allocation(
                allocation_id=self.r.allocation_id,
                observation={
                    "external_id": self.source["external_id"],
                    "observed_state": "terminated",
                    "provider_state": "expired_not_found",
                    "scope_complete": True,
                },
            )

    async def remove(self, how: str) -> None:
        if how == "forced":
            await self.sql(
                "UPDATE agent_runner_hosts SET last_heartbeat_at=NOW() - INTERVAL '11 minutes' "
                "WHERE host=$1",
                self.host,
            )
            forced = await self.hosts.remove_host(host=self.host, force=True, reason="gone")
            assert forced == "ok"
        elif how == "at-once":
            assert await self.hosts.remove_host(host=self.host, allow_unmoved=True) == "ok"
        elif how == "after-a-turn":
            await self.sql("UPDATE agent_runner_hosts SET slots_used=1 WHERE host=$1", self.host)
            outcome = await self.hosts.remove_host(host=self.host, allow_unmoved=True)
            assert outcome == "draining"
            await self.settle_once()
            await self.sql("UPDATE agent_runner_hosts SET slots_used=0 WHERE host=$1", self.host)
        else:
            # Its sandbox stops into a checkpoint first, and is then another Host's.
            await self.sql(
                "UPDATE agent_runner_hosts SET status='draining',removal_requested_at=NOW(),"
                "removal_moves_out=TRUE WHERE host=$1",
                self.host,
            )
            await self.sql("UPDATE agent_sandboxes SET host='another' WHERE host=$1", self.host)
        await self.hosts.finish_host_removals()
        row = await self.hosts.get_host(host=self.host)
        assert (row["status"], row["enrolled"]) == ("disabled", False)

    async def settle_once(self) -> None:
        operation = await self.r.repo.claim_operation(worker_id="rotation-test")
        if operation is not None:
            await self.r.worker.execute_claimed(operation)

    async def cancel(self, acknowledged: str | None = None) -> ConflictCode | None:
        rotation = await rotation_of(self.r, self.r.allocation_id)
        try:
            await self.r.repo.cancel_operation(rotation["id"], acknowledged_reason=acknowledged)
        except StorageConflict as conflict:
            return conflict.code
        await run_all(self.r, self.db)
        return None

    def released(self) -> int:
        return len(self.r.cloud.released)


@pytest.fixture
async def removal(host_pool_db, host_pool_store, hosts, monkeypatch) -> Removal:
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, host = await ready_slot(r, host_pool_db)
    return Removal(r, host_pool_db, host_pool_store, hosts, source, host)


@pytest.mark.parametrize("how", ["forced", "at-once", "after-a-turn", "moving-out"])
@pytest.mark.parametrize("machine", ["answers", "silent", "ended", "emptied"])
async def test_the_copy_is_released_only_when_the_old_server_has_the_files(removal, machine, how):
    await seed(removal.db, removal.store, "sandbox", state="stopped", host=removal.host)
    if machine != "emptied":
        removal.r.nodes.holding.add("first-node")
    await removal.copied()
    await removal.machine_ends(machine)
    await removal.remove(how)

    rotation = await removal.settle()

    # A sandbox that was moved out is another Host's: an empty server lacks nothing.
    if machine == "answers" or (machine, how) == ("emptied", "moving-out"):
        assert (rotation["state"], rotation["step"]) == ("cancelled", "host_removed")
        assert removal.released() == 1
        assert removal.source["external_id"] not in removal.r.cloud.released
        return
    reason = ENDED if machine == "ended" else SILENT
    assert rotation["state"] == "blocked", rotation
    assert rotation["result"]["blocked_reasons"][0]["code"] == reason
    assert public_operation(rotation)["cancel_acknowledgement"] == reason
    assert removal.released() == 0
    async with removal.db.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM agent_host_admission_holds") == 0

    assert await removal.cancel() is ConflictCode.ROTATION_COPY_UNACKNOWLEDGED
    assert removal.released() == 0
    assert await removal.cancel(reason) is None
    assert removal.released() == 1


async def test_a_retry_asks_the_old_server_again(removal):
    await removal.copied()
    await removal.machine_ends("silent")
    await removal.remove("forced")
    rotation = await removal.settle()
    await removal.r.repo.retry_operation(rotation["id"])
    assert (await removal.settle())["state"] == "blocked"
    assert removal.released() == 0

    removal.unreachable = False
    await removal.r.repo.retry_operation(rotation["id"])
    rotation = await removal.settle()
    assert (rotation["state"], rotation["step"]) == ("cancelled", "host_removed")
    assert removal.released() == 1


async def test_a_cancel_right_after_the_removal_waits_for_that_answer(removal):
    await removal.copied()
    await removal.machine_ends("silent")
    await removal.remove("forced")

    assert await removal.cancel() is ConflictCode.ROTATION_HOST_REMOVED

    assert (await removal.settle())["result"]["last_copy"]["reason"] == SILENT
    assert await removal.cancel(SILENT) is None


async def test_a_move_that_had_blocked_before_the_removal_asks_before_a_cancel(removal):
    await removal.copied()
    # It stopped for another reason while the old Host still answered.
    await removal.sql("UPDATE agent_compute_operations SET state='blocked' WHERE kind='rotate'")
    await removal.machine_ends("silent")
    await removal.remove("forced")

    assert await removal.cancel() is ConflictCode.ROTATION_HOST_REMOVED

    rotation = await rotation_of(removal.r, removal.r.allocation_id)
    await removal.r.repo.retry_operation(rotation["id"])
    rotation = await removal.settle()
    assert rotation["result"]["blocked_reasons"][0]["code"] == SILENT
    assert removal.released() == 0


async def test_a_cancel_of_a_move_that_copied_nothing_needs_no_answer(removal):
    await removal.r.commands.rotate(
        removal.r.allocation_id,
        RotateComputeRequest(request_id="move", expected_revision=removal.source["revision"]),
        actor="admin",
    )
    await removal.remove("forced")
    assert await removal.cancel() is None
