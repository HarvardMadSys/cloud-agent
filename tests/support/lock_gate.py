"""Run writers from the moment every one of them waits for the same advisory lock."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Coroutine

_WAITING = (
    "SELECT count(DISTINCT pid) FROM pg_locks JOIN pg_stat_activity USING (pid) "
    "WHERE NOT granted AND locktype = 'advisory' AND datname = current_database()"
)


async def run_from_one_lock(pool: Any, key: str, *writers: Coroutine[Any, Any, Any]) -> list[Any]:
    """Each writer's result or error, in order.

    The lock of ``key`` is held until all of them wait for it. A writer that ends without
    waiting fails the test, so the test needs the lock and not only a lucky order.
    """
    async with pool.acquire() as gate, gate.transaction():
        await gate.execute("SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", key)
        tasks = [asyncio.create_task(writer) for writer in writers]
        async with asyncio.timeout(30):
            while True:
                # A transaction keeps its first answer from pg_stat_activity.
                await gate.execute("SELECT pg_stat_clear_snapshot()")
                if await gate.fetchval(_WAITING) >= len(tasks):
                    break
                assert not any(task.done() for task in tasks), "a writer did not take the lock"
                await asyncio.sleep(0.01)
    async with asyncio.timeout(30):
        return await asyncio.gather(*tasks, return_exceptions=True)
