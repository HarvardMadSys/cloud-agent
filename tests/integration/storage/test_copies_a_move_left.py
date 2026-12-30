"""A deletion waits for a server that a move left with a copy of the Host's files."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from tests.integration.storage.test_compute_rotation_cancel import move as move
from tests.support.compute_rotation import run_all, successor_of
from tests.support.sandbox_deletions import request_delete, worker_fence

from cloud_agent.application.compute import compute_rotation, compute_steps
from cloud_agent.application.compute.compute_clock import now
from cloud_agent.domain.compute import ENDING_A_COPY, RECLAIMED_QUIET_SECONDS
from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.ports.external.compute_provider import ProviderError
from cloud_agent.storage._sql.erasure_leftovers import servers_with_copies

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


@pytest.fixture
def effects(monkeypatch) -> dict[str, str]:
    said = {}

    async def deliver(event, details):
        said[event] = " ".join(details.get(key) or "" for key in ("host", "effect", "reason"))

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


async def _copies(move) -> list[str]:
    async with move.db.acquire() as conn:
        owner = await conn.fetchval("SELECT user_id FROM agent_sandboxes")
        return await servers_with_copies(conn, owner)


async def _remind(move, effects, days: float) -> str:
    effects.pop("compute_rotation_copy_kept", None)
    await move.r.reconciler.rotation.ended_source.remind_of_kept(
        await move.r.repo.scheduling_inventory(), now() + timedelta(days=days)
    )
    return effects.get("compute_rotation_copy_kept", "")


async def test_the_server_is_brought_up_every_day_until_it_ends(move, copy, effects):
    said = [await _remind(move, effects, days) for days in (0.5, 1.1, 1.5, 2.2)]
    assert [bool(text) for text in said] == [False, True, False, True]
    assert copy["name"] in said[1] or "Retry or cancel the move" in said[1]
    assert "eletions of" in said[1]

    await _ends(move, copy)

    assert await _remind(move, effects, 9) == ""


async def test_a_kept_replacement_deleted_at_its_provider_ends_on_an_administrators_word(
    move, effects
):
    """The way that the messages name: the provider no longer shows it, which proves nothing."""
    server = await _kept_as_a_server(move, effects)
    async with move.db.acquire() as conn:
        message = await conn.fetchval(
            "SELECT message FROM agent_compute_operations WHERE kind='rotate'"
        )
    assert ENDING_A_COPY in message and ENDING_A_COPY in await _remind(move, effects, 2)
    assert await _copies(move) == [server["name"]]
    await move.last_heartbeat(timedelta(days=1))

    server = await move.r.repo.get_allocation(server["id"])
    await move.r.commands.force_remove_server(
        server["id"], expected_revision=server["revision"], on_ended=AsyncMock()
    )

    assert await _copies(move) == []


@pytest.mark.parametrize(("state", "told"), [("waiting", False), ("blocked", True)])
async def test_a_server_whose_release_is_stuck_is_brought_up(move, effects, state, told):
    server = await _kept_as_a_server(move, effects)
    await move.sql(
        "INSERT INTO agent_compute_operations(id,request_id,fingerprint,kind,allocation_id,state) "
        "VALUES ('discard','discard','f','discard',$1,$2)",
        server["id"],
        state,
    )
    assert bool(await _remind(move, effects, 2)) is told


async def _finish(move) -> None:
    assert (await move.settle())["state"] == "succeeded"
    await run_all(move.r, move.db)


async def _old_records_are_removed(move) -> None:
    old = await move.r.repo.get_allocation(move.r.allocation_id)
    assert old["observed_state"] == "terminated"
    await move.r.repo.remove_allocation(allocation_id=old["id"], expected_revision=old["revision"])


async def test_a_finished_move_leaves_no_copy(move):
    await _finish(move)
    assert await _copies(move) == []


@pytest.mark.parametrize("records", ["kept", "removed"])
@pytest.mark.parametrize("again", [False, True], ids=["removed", "enrolled-again"])
async def test_a_finished_move_leaves_no_copy_once_its_host_is_removed(
    move, effects, records, again
):
    """The server has the Host's own files, also when it runs there under another name."""
    await _finish(move)
    if records == "removed":
        await _old_records_are_removed(move)
    async with move.db.acquire() as conn, conn.transaction():
        node = await conn.fetchval(
            "DELETE FROM agent_runner_hosts WHERE host=$1 RETURNING compute_node_id", move.host
        )
        if again:
            await conn.execute(
                "INSERT INTO agent_runner_hosts (host,credential_hash,compute_node_id) "
                "VALUES ('another','hash',$1)",
                node,
            )

    assert await _copies(move) == []
    assert (await move.r.repo.scheduling_inventory()).kept_copies == []


async def test_a_replacement_that_the_host_left_again_has_a_copy(move):
    """The Host did not start there, and went back."""
    move.r.nodes.fail_start_on = {"t1-node"}
    marks = []
    rebind = move.r.repo.rebind_slot_host

    async def rebinds(**kwargs):
        await rebind(**kwargs)
        async with move.db.acquire() as conn:
            marks.append(
                await conn.fetchval(
                    "SELECT o.result->>'host_moved_in' FROM agent_compute_operations o "
                    "JOIN agent_compute_allocations a ON a.id=o.allocation_id "
                    "WHERE o.kind='acquire' AND a.predecessor_id=$1 ORDER BY a.created_at LIMIT 1",
                    move.r.allocation_id,
                )
            )

    move.r.repo.rebind_slot_host = rebinds
    await move.settle()
    assert marks[:2] == ["true", "false"]
