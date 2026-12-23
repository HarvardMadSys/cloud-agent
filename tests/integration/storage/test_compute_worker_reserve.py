"""Long operations never take the worker that reads and renews servers."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from tests.support.compute_resources import resource

from cloud_agent.workers import compute_resources
from cloud_agent.workers.compute_resources import CONCURRENCY, SHORT_KINDS, ComputeResourceWorker

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _queue(repo, allocation_id: str, kind: str) -> str:
    request = f"{kind}:{allocation_id}"
    operation = await repo.create_operation(
        request_id=request,
        fingerprint=request,
        kind=kind,
        allocation_id=allocation_id,
        parameters={},
        requested_by="compute",
    )
    return operation["id"]


async def _claim(repo, *, short: bool) -> dict | None:
    return await repo.claim_operation(
        worker_id="short" if short else "any", kinds=SHORT_KINDS if short else None
    )


async def _expire_lease(db, operation_id: str) -> None:
    async with db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET lease_expires_at=NOW()-INTERVAL '1 second' "
            "WHERE id=$1",
            operation_id,
        )


async def test_servers_are_read_while_every_other_worker_waits_for_a_deployment(
    host_pool_store, hosts, monkeypatch
):
    repo = host_pool_store.compute_resources
    turns_ended = asyncio.Event()
    read = asyncio.Event()

    async def execute(operation):
        if operation["kind"] == "upgrade":
            await turns_ended.wait()
        await repo.finish_operation(
            operation_id=operation["id"],
            generation=operation["generation"],
            worker_id=operation["worker_id"],
            state="succeeded",
            step="done",
        )
        if operation["kind"] == "inspect":
            read.set()

    # More rollouts than workers, and a read of a server that is not part of them.
    moving = [
        (await resource(host_pool_store, hosts, name=f"moving-{number}"))[0]
        for number in range(CONCURRENCY + 2)
    ]
    other, _, _ = await resource(host_pool_store, hosts, name="other")
    for allocation_id in moving:
        await _queue(repo, allocation_id, "upgrade")
    await _queue(repo, other, "inspect")
    reconciler = SimpleNamespace(
        execute=execute,
        repository=repo,
        schedule=AsyncMock(),
        commands=SimpleNamespace(configuration=None),
    )
    monkeypatch.setattr(compute_resources, "current_poll_seconds", lambda _configuration: 30)
    worker = ComputeResourceWorker(reconciler, autoscaler=AsyncMock())
    running = asyncio.create_task(worker.run())
    try:
        await asyncio.wait_for(read.wait(), 10)
        states = [op["state"] for op in await repo.list_operations() if op["kind"] == "upgrade"]
        assert "succeeded" not in states
    finally:
        turns_ended.set()
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)


async def test_a_worker_for_short_kinds_takes_a_read_before_older_long_work(host_pool_store, hosts):
    """A server queued for a rollout is still read while it waits for its turn."""
    repo = host_pool_store.compute_resources
    allocation_id, _, _ = await resource(host_pool_store, hosts)
    upgrade = await _queue(repo, allocation_id, "upgrade")
    assert await _claim(repo, short=True) is None
    read = await _queue(repo, allocation_id, "inspect")

    claimed = await _claim(repo, short=True)

    assert claimed is not None and claimed["id"] == read
    # One operation of a server at a time, whichever worker asks.
    assert await _claim(repo, short=False) is None
    assert await repo.finish_operation(
        operation_id=read,
        generation=claimed["generation"],
        worker_id="short",
        state="succeeded",
        step="observed",
    )
    claimed = await _claim(repo, short=False)
    assert claimed is not None and claimed["id"] == upgrade


async def test_a_worker_for_short_kinds_respects_an_unsettled_operation_it_cannot_claim(
    host_pool_db, host_pool_store, hosts
):
    repo = host_pool_store.compute_resources
    allocation_id, _, _ = await resource(host_pool_store, hosts)
    upgrade = await _queue(repo, allocation_id, "upgrade")
    assert (await _claim(repo, short=False))["id"] == upgrade
    await _queue(repo, allocation_id, "inspect")
    assert await _claim(repo, short=True) is None

    # Its worker died: it is recovered first, by a worker that may run it.
    await _expire_lease(host_pool_db, upgrade)
    assert await _claim(repo, short=True) is None
    recovered = await _claim(repo, short=False)
    assert (recovered["id"], recovered["generation"]) == (upgrade, 2)

    async with host_pool_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_compute_operations SET state='unknown' WHERE id=$1", upgrade
        )
    assert await _claim(repo, short=True) is None


async def test_a_worker_for_short_kinds_recovers_a_read_whose_worker_died(
    host_pool_db, host_pool_store, hosts
):
    repo = host_pool_store.compute_resources
    allocation_id, _, _ = await resource(host_pool_store, hosts)
    read = await _queue(repo, allocation_id, "inspect")
    lost = await _claim(repo, short=False)
    assert lost["id"] == read and await _claim(repo, short=True) is None
    await _expire_lease(host_pool_db, read)

    recovered = await _claim(repo, short=True)

    assert (recovered["id"], recovered["generation"]) == (read, lost["generation"] + 1)
    assert not await repo.finish_operation(
        operation_id=read,
        generation=lost["generation"],
        worker_id="any",
        state="succeeded",
        step="observed",
    )
