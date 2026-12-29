"""Expired archives are purged periodically, and one failed pass never stops the loop."""

from __future__ import annotations

import asyncio

import pytest
from tests.support.storage import capability_mock, partial_storage

from cloud_agent.workers import agent_memory as worker


async def test_maintenance_purges_and_survives_failures():
    purged = asyncio.Event()
    calls = 0

    async def purge():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("temporary")
        purged.set()

    memories = capability_mock("agent_memory")
    memories.purge_memories.side_effect = purge
    store = partial_storage(agent_memory=memories)
    task = asyncio.create_task(worker.maintain_agent_memories(store, interval_seconds=0.001))
    try:
        await asyncio.wait_for(purged.wait(), timeout=30)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert calls == 2
