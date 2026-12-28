"""A deletion waits for a server that a move left with a copy of the Host's files."""

from __future__ import annotations

from datetime import timedelta

import pytest
from tests.integration.storage.test_compute_rotation_cancel import move as move
from tests.support.compute_rotation import run_all, successor_of
from tests.support.sandbox_deletions import request_delete, worker_fence

from cloud_agent.application import compute_rotation, compute_steps
from cloud_agent.domain.compute import RECLAIMED_QUIET_SECONDS
from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.ports.external.compute_provider import ProviderError
from cloud_agent.storage._sql.erasure_leftovers import servers_with_copies

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


@pytest.fixture
def effects(monkeypatch) -> dict[str, str]:
    said = {}

    async def deliver(event, details):
        said[event] = details.get("effect", "")

    monkeypatch.setattr(compute_steps, "deliver_event", deliver)
    return said


async def _replacement(move) -> dict:
    [replacement] = await successor_of(move.db, move.r.allocation_id)
    return replacement


async def _old_server_ends_before_the_stop(move, effects) -> dict:
    await move.machine_ends("ended")
    rotation = await move.settle()
    assert (rotation["state"], rotation["result"]["last_copy"]["reason"]) == (
        "blocked",
        "source_ended_copy_kept",
    )
    assert "deletions" in effects["compute_rotation_failed"]
    assert "deletions" in rotation["message"]
    async with move.db.acquire() as conn:
        assert not await conn.fetch("SELECT 1 FROM agent_host_admission_holds")
    return await _replacement(move)


async def _kept_as_a_server(move, effects) -> dict:
    """An administrator had released the old server when the move was cancelled."""
    replacement = await _old_server_ends_before_the_stop(move, effects)
    await move.sql(
        "UPDATE agent_compute_allocations SET release_committed_at=NOW() WHERE id=$1",
        move.r.allocation_id,
    )
    assert await move.cancel() is None
    kept = await move.r.repo.get_allocation(replacement["id"])
    assert (kept["observed_state"], kept["predecessor_id"]) == ("ready", None)
    return kept


async def _replacement_ended(move, monkeypatch) -> dict:
    """The Host had moved, and the old server was not cleaned up yet."""
    monkeypatch.setattr(compute_rotation, "_VERIFY_TIMEOUT", timedelta(minutes=10))
    reached = False

    async def unreachable(source, target):
        nonlocal reached
        if target is not None:
            reached = True
            raise ProviderError("ssh_connection_failed", "SSH verification failed")

    monkeypatch.setattr(move.r.nodes, "revoke_transfer", unreachable)
    for _ in range(60):
        if reached:
            break
        await move.settle_once()
        await move.sql(
            "UPDATE agent_compute_operations SET next_attempt_at=NOW() WHERE state='waiting'"
        )
        await move.last_heartbeat(timedelta(0))
    assert reached
    await move.sql(
        "UPDATE agent_compute_allocations SET observed_state='terminated' WHERE id=$1",
        (await _replacement(move))["id"],
    )
    rotation = await move.settle()
    assert (rotation["state"], rotation["step"]) == ("failed", "replacement_ended")
    assert "Deletions of the Host's chats" in rotation["message"]
    return await move.r.repo.get_allocation(move.r.allocation_id)


@pytest.fixture(params=["blocked", "kept-as-a-server", "replacement-ended"])
async def copy(move, effects, monkeypatch, request) -> dict:
    """The server that is left, and has a copy."""
    if request.param == "blocked":
        server = await _old_server_ends_before_the_stop(move, effects)
    elif request.param == "kept-as-a-server":
        server = await _kept_as_a_server(move, effects)
    else:
        server = await _replacement_ended(move, monkeypatch)
    await move.last_heartbeat(timedelta(days=1))
    return server


async def _ends(move, server: dict) -> None:
    await move.sql(
        "UPDATE agent_compute_allocations SET observed_state='terminated' WHERE id=$1",
        server["id"],
    )


async def test_a_deletion_ends_once_the_server_with_the_copy_has(move, copy):
    assert await request_delete(move.store, "sandbox", discard=True) == "accepted"
    gone = {"reclaimed_quiet_seconds": RECLAIMED_QUIET_SECONDS}
    claim = await move.store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=60)
    assert not await move.store.sandbox.complete_admin_sandbox_discard(
        **worker_fence(claim), **gone
    )
    await move.sql(
        "UPDATE agent_sandboxes SET deletion_retry_exhausted_at=NOW(),"
        "deletion_claim_expires_at=NULL"
    )
    assert not await move.store.sandbox.recover_reclaimed_admin_sandbox_discard(**gone)

    await _ends(move, copy)

    assert await move.store.sandbox.recover_reclaimed_admin_sandbox_discard(**gone)
    detail = await move.store.admin_sandboxes.detail("sandbox")
    assert detail.sandbox.deletion_state == "deleted"


async def test_an_account_has_files_on_the_server_until_it_ends(move, copy):
    async with move.db.acquire() as conn:
        owner = await conn.fetchval("SELECT user_id FROM agent_sandboxes")
        assert await servers_with_copies(conn, owner) == [copy["name"]]
        await _ends(move, copy)
        assert await servers_with_copies(conn, owner) == []


async def test_the_old_servers_records_stay_while_a_deletion_waits(move, effects):
    """Without them the deletion could never end."""
    server = await _kept_as_a_server(move, effects)
    await move.last_heartbeat(timedelta(days=1))
    assert await request_delete(move.store, "sandbox", discard=True) == "accepted"

    async def remove() -> None:
        row = await move.r.repo.get_allocation(move.r.allocation_id)
        await move.r.repo.remove_allocation(
            allocation_id=row["id"], expected_revision=row["revision"]
        )

    with pytest.raises(StorageConflict) as waiting:
        await remove()
    assert waiting.value.code is ConflictCode.RETAINED_GROUPS_PRESENT

    await _ends(move, server)
    await move.sql("UPDATE agent_sandboxes SET deletion_retry_exhausted_at=NOW()")
    assert await move.store.sandbox.recover_reclaimed_admin_sandbox_discard(
        reclaimed_quiet_seconds=RECLAIMED_QUIET_SECONDS
    )
    await remove()


async def test_a_finished_move_leaves_no_copy(move):
    assert (await move.settle())["state"] == "succeeded"
    await run_all(move.r, move.db)
    async with move.db.acquire() as conn:
        owner = await conn.fetchval("SELECT user_id FROM agent_sandboxes")
        assert await servers_with_copies(conn, owner) == []
