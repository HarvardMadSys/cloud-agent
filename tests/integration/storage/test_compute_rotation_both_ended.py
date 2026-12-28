"""A move that stays blocked while it holds its Host, until both of its servers have ended."""

from __future__ import annotations

from datetime import timedelta

import pytest
from tests.integration.storage.test_compute_rotation_cancel import move as move
from tests.support.compute_rotation import rotation_of, successor_of
from tests.support.sandbox_deletions import request_delete, worker_fence

from cloud_agent.application import compute_rotation, compute_steps
from cloud_agent.application.compute_clock import now
from cloud_agent.domain.compute import RECLAIMED_QUIET_SECONDS
from cloud_agent.ports.external.compute_provider import ProviderError

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

WAITS = "deletions of chats on this Host and erasures of their accounts wait"


@pytest.fixture
def alerts(monkeypatch) -> list[tuple[str, str]]:
    sent = []

    async def deliver(event, details):
        sent.append((event, f"{details['reason']} {details.get('effect', '')}"))

    monkeypatch.setattr(compute_steps, "deliver_event", deliver)
    return sent


async def _server(move, allocation_id: str, state: str) -> None:
    await move.sql(
        "UPDATE agent_compute_allocations SET observed_state=$2 WHERE id=$1", allocation_id, state
    )


@pytest.fixture(params=["last-copy", "start"])
async def blocked(move, alerts, monkeypatch, request) -> str:
    """The old server ends during the last copy, or once its Host starts on the replacement."""
    monkeypatch.setattr(compute_rotation, "_VERIFY_TIMEOUT", timedelta(0))
    monkeypatch.setattr(compute_rotation, "_RESTART_TIMEOUT", timedelta(0))
    nodes = move.r.nodes
    inner = nodes.transfer if request.param == "last-copy" else nodes.deploy

    async def ends(*args, **kwargs):
        if request.param == "start" or kwargs["final"]:
            await _server(move, move.r.allocation_id, "terminated")
            raise ProviderError("ssh_connection_failed", "SSH verification failed")
        return await inner(*args, **kwargs)

    monkeypatch.setattr(nodes, "transfer" if request.param == "last-copy" else "deploy", ends)
    rotation = await move.settle()
    assert (rotation["state"], rotation["result"]["blocked_reasons"][0]["code"]) == (
        "blocked",
        "source_ended_copy_kept",
    )
    [(event, told)] = [alert for alert in alerts if "source_ended" in alert[1]]
    assert event == "compute_rotation_failed"
    assert WAITS in told and WAITS in rotation["message"]
    await move.last_heartbeat(timedelta(days=1))
    [replacement] = await successor_of(move.db, move.r.allocation_id)
    return replacement["id"]


async def _daily(move, alerts, days: float) -> list[tuple[str, str]]:
    before = len(alerts)
    snapshot = await move.r.repo.scheduling_inventory()
    await move.r.reconciler.rotation.ended_source.remind_of_kept(
        snapshot.kept_moves, snapshot.allocations, now() + timedelta(days=days)
    )
    return alerts[before:]


async def _deletes(move) -> bool:
    claim = await move.store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=60)
    done = await move.store.sandbox.complete_admin_sandbox_discard(
        **worker_fence(claim), reclaimed_quiet_seconds=RECLAIMED_QUIET_SECONDS
    )
    await move.sql("UPDATE agent_sandboxes SET deletion_claim_expires_at=NOW()-INTERVAL '1 s'")
    return done


async def test_an_erasure_waits_only_while_a_server_may_hold_the_files(move, blocked):
    """The chat went on elsewhere, and its earlier container was left on this Host."""
    async with move.db.acquire() as conn:
        owner = await conn.fetchval("SELECT user_id FROM agent_sandboxes")
    impact = move.store.admin_account_impact.account_impact
    await move.sql("UPDATE agent_sandboxes SET host='elsewhere'")
    await move.sql(
        "INSERT INTO agent_superseded_container_removals"
        "(request_id,sandbox_id,generation,container_id,host,origin_thread_id) "
        "SELECT 'r',id,generation,container_id,$1,origin_thread_id FROM agent_sandboxes",
        move.host,
    )
    assert move.host in (await impact(owner))["hosts_to_clear"]

    await _server(move, blocked, "terminated")

    assert move.host not in (await impact(owner))["hosts_to_clear"]


async def test_deletions_wait_only_while_a_server_may_hold_the_files(move, blocked, alerts):
    assert await request_delete(move.store, "sandbox", discard=True) == "accepted"
    assert not await _deletes(move)
    [(_, told)] = await _daily(move, alerts, 1.1)
    assert WAITS in told

    await _server(move, blocked, "terminated")

    assert await _deletes(move)
    # The move still waits for an administrator, who hears of it every day until it ends.
    [(event, told)] = await _daily(move, alerts, 2.2)
    assert event == "compute_rotation_blocked"
    assert "have ended" in told and WAITS not in told
    rotation = await rotation_of(move.r, move.r.allocation_id)
    await move.r.repo.retry_operation(rotation["id"])
    assert (await move.settle())["state"] == "failed"
    assert await _daily(move, alerts, 9) == []
