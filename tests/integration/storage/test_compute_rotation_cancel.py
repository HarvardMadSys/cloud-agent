"""Cancelling a move deletes the replacement's copy only once the old server showed the files."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from tests.integration.storage.test_compute_rotation_host_removed import SILENT, Removal
from tests.support.admin_sandboxes import seed
from tests.support.compute_rotation import ready_slot, rig, rotation_of, run_all

from cloud_agent.application.compute import compute_rotation_ended
from cloud_agent.domain.compute import public_operation
from cloud_agent.ports.errors import ConflictCode, StorageConflict

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


class Cancel(Removal):
    """A move with a first copy, cancelled as the admin page does it."""

    async def in_state(self, state: str) -> None:
        await self.sql(
            "UPDATE agent_compute_operations SET state=$1,next_attempt_at=NOW()+INTERVAL '1 day' "
            "WHERE kind='rotate'",
            state,
        )

    async def last_heartbeat(self, ago: timedelta) -> None:
        await self.sql(
            "UPDATE agent_runner_hosts SET last_heartbeat_at=NOW()-$2::interval WHERE host=$1",
            self.host,
            ago,
        )

    async def cancel(self, acknowledged: str | None = None) -> ConflictCode | None:
        rotation = await rotation_of(self.r, self.r.allocation_id)
        try:
            await self.r.commands.cancel_operation(rotation["id"], acknowledged_reason=acknowledged)
        except StorageConflict as conflict:
            return conflict.code
        await run_all(self.r, self.db)
        return None

    async def look(self) -> None:
        """The worker takes the move up once, with a heartbeat of the old Host just before."""
        await self.last_heartbeat(timedelta(seconds=1))
        await self.sql(
            "UPDATE agent_compute_operations SET next_attempt_at=NOW() WHERE kind='rotate'"
        )
        await self.settle_once()
        rotation = await rotation_of(self.r, self.r.allocation_id)
        assert rotation["state"] == "waiting", rotation

    async def shown_reason(self) -> str | None:
        rotation = await rotation_of(self.r, self.r.allocation_id)
        return public_operation(rotation)["cancel_acknowledgement"]


@pytest.fixture
async def move(host_pool_db, host_pool_store, hosts, monkeypatch) -> Cancel:
    r = await rig(host_pool_store, hosts, monkeypatch)
    source, host = await ready_slot(r, host_pool_db)
    made = Cancel(r, host_pool_db, host_pool_store, hosts, source, host)
    r.commands.bootstrap = r.nodes
    await seed(host_pool_db, host_pool_store, "sandbox", state="stopped", host=host)
    r.nodes.holding.add("first-node")
    await made.copied()
    return made


@pytest.mark.parametrize("state", ["blocked", "waiting"])
@pytest.mark.parametrize("ago", [timedelta(seconds=5), timedelta(hours=1)], ids=["just", "long"])
@pytest.mark.parametrize("removed", [False, True], ids=["in-the-pool", "removed"])
@pytest.mark.parametrize("machine", ["silent", "emptied", "another-container"])
async def test_a_server_that_does_not_show_its_files_makes_a_cancel_ask(
    move, state, ago, removed, machine
):
    """Also in the first minute after its machine ended, when its last heartbeat is still fresh."""
    await move.in_state(state)
    await move.last_heartbeat(ago)
    await move.machine_ends(machine)
    if machine == "emptied":
        move.r.nodes.holding.discard("first-node")
    if machine == "another-container":
        # One that a self-test left, or a chat that is deleted.
        move.r.nodes.container_ids = ("container-left",)
    if removed:
        await move.remove("forced")
    assert await move.shown_reason() is None

    assert await move.cancel() is ConflictCode.ROTATION_COPY_UNACKNOWLEDGED

    assert move.released() == 0
    assert await move.shown_reason() == SILENT
    assert await move.cancel(SILENT) is None
    assert move.released() == 1
    assert move.source["external_id"] not in move.r.cloud.released


@pytest.mark.parametrize("ago", [timedelta(seconds=5), timedelta(hours=1)], ids=["just", "long"])
@pytest.mark.parametrize("removed", [False, True], ids=["in-the-pool", "removed"])
async def test_a_server_that_shows_its_files_needs_no_confirmation(move, ago, removed):
    await move.in_state("blocked")
    await move.last_heartbeat(ago)
    if removed:
        await move.remove("forced")

    assert await move.cancel() is None

    assert move.released() == 1
    assert move.source["external_id"] not in move.r.cloud.released


async def test_a_cancel_that_meets_the_worker_deletes_nothing(move):
    """The move runs on while the old server is asked, so the answer cannot be saved."""
    await move.in_state("blocked")
    await move.machine_ends("silent")
    answer = move.r.nodes.inventory

    async def slow(*args, **kwargs):
        await move.in_state("running")
        return await answer(*args, **kwargs)

    move.r.nodes.inventory = slow
    assert await move.cancel() is ConflictCode.OPERATION_IN_FLIGHT
    assert move.released() == 0


async def test_a_worker_that_clears_the_reason_in_between_does_not_let_the_cancel_through(move):
    await move.in_state("waiting")
    await move.machine_ends("silent")
    record = move.r.repo.record_last_copy

    async def then_a_worker_runs(*args, **kwargs):
        recorded = await record(*args, **kwargs)
        await move.sql(
            "UPDATE agent_compute_operations SET result=result-'last_copy' WHERE kind='rotate'"
        )
        return recorded

    move.r.repo.record_last_copy = then_a_worker_runs
    assert await move.cancel() is ConflictCode.ROTATION_COPY_UNACKNOWLEDGED
    assert move.released() == 0


@pytest.mark.parametrize("machine", ["silent", "another-container"])
async def test_the_question_stays_while_the_host_answers_but_its_files_are_not_seen(
    move, machine, monkeypatch
):
    """The Host's heartbeat is fresh all the time, and a turn there keeps the move waiting."""
    move.r.repo.running_attempts = AsyncMock(return_value=1)
    move.unreachable = machine == "silent"
    if machine == "another-container":
        move.r.nodes.container_ids = ("container-left",)
    assert await move.cancel() is ConflictCode.ROTATION_COPY_UNACKNOWLEDGED

    await move.look()
    assert await move.shown_reason() == SILENT
    # A server that hangs is not asked at each run: other moves would wait for it.
    asked = move.r.nodes.inventory = AsyncMock(side_effect=move.r.nodes.inventory)
    await move.look()
    asked.assert_not_awaited()
    assert await move.shown_reason() == SILENT
    monkeypatch.setattr(compute_rotation_ended, "_ASK_HOST_AFTER", timedelta(0))

    # It shows them again, so nothing has to be confirmed any more.
    move.unreachable = False
    move.r.nodes.container_ids = ("container-sandbox",)
    await move.look()
    assert await move.shown_reason() is None
    assert await move.cancel() is None


async def test_a_move_whose_copy_is_already_given_up_is_cancelled_without_a_question(move):
    """The release of that replacement goes on whatever the administrator answers."""
    await move.in_state("blocked")
    await move.machine_ends("silent")
    await move.sql(
        "INSERT INTO agent_compute_operations(id,request_id,fingerprint,kind,allocation_id,"
        "parameters,state,next_attempt_at) SELECT 'd','discard:'||allocation_id,'d','discard',"
        "allocation_id,'{}','pending',NOW() FROM agent_compute_operations "
        "WHERE kind='acquire' AND parameters ? 'rotation_operation_id'"
    )
    assert await move.cancel() is None
