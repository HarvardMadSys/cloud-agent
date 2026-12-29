"""Calls stopped on the wire at one statement, and claims whose statements are kept.

For tests of what two hosts' claims do to each other, and of what a claim
sends to the database.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

import asyncpg
from tests.support.agent_jobs import shared_claim_attestation
from tests.support.db import db_config

from cloud_agent.storage.assembly import Storage

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable


class _HeldConnection:
    """A connection that stops around its first statement containing ``marker``."""

    def __init__(self, conn: Any, held: HeldPool) -> None:
        self._conn = conn
        self._held = held

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)

    async def fetch(self, query: str, *args: Any) -> Any:
        return await self._run(self._conn.fetch, query, args)

    async def fetchrow(self, query: str, *args: Any) -> Any:
        return await self._run(self._conn.fetchrow, query, args)

    async def _run(self, call: Callable[..., Awaitable[Any]], query: str, args: Any) -> Any:
        if self._held.marker not in query or self._held.reached.is_set():
            return await call(query, *args)
        if not self._held.after:
            await self._held.stop()
        result = await call(query, *args)
        if self._held.after:
            await self._held.stop()
        return result


class HeldPool:
    """The real pool, its connections held before, or ``after``, one statement."""

    def __init__(self, pool: Any, marker: str, *, after: bool = False) -> None:
        self._pool = pool
        self.marker = marker
        self.after = after
        self.reached = asyncio.Event()
        self.go_on = asyncio.Event()

    async def stop(self) -> None:
        self.reached.set()
        await asyncio.wait_for(self.go_on.wait(), timeout=10)

    @asynccontextmanager
    async def acquire(self) -> AsyncIterator[Any]:
        async with self._pool.acquire() as conn:
            yield _HeldConnection(conn, self)


@asynccontextmanager
async def held_claim(
    held: HeldPool, *, host: str, cap: int, exceptions: bool = False
) -> AsyncIterator[asyncio.Task]:
    """A claim stopped where ``held`` says, let go when the block sets ``go_on`` or ends."""
    task = asyncio.create_task(
        Storage(held).attempt_commands.claim_job(
            worker_id=f"{host}-worker",
            lease_ttl_seconds=60,
            host=host,
            host_credential_hash=f"{host}-credential-hash",
            claim_attestation=shared_claim_attestation(),
            max_running_turns_per_user=cap,
            running_turn_exceptions=exceptions,
        )
    )
    try:
        await asyncio.wait_for(held.reached.wait(), timeout=10)
        yield task
    finally:
        held.go_on.set()
        await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), timeout=10)


@asynccontextmanager
async def recorded(captured: list[Any]) -> AsyncIterator[Storage]:
    """A store whose statements are kept in ``captured`` as they were sent."""

    async def capture(conn: asyncpg.Connection) -> None:
        conn.add_query_logger(captured.append)

    pool = await asyncpg.create_pool(**db_config(), min_size=1, max_size=1, init=capture)
    try:
        yield Storage(pool)
    finally:
        await pool.close()
