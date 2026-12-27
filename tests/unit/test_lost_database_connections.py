"""A pooled connection whose server is gone is given up, and the pool opens another."""

from __future__ import annotations

import asyncio
import socket
import time

import pytest
from tests.support.fake_postgres import FakePostgres

from cloud_agent.bootstrap import lost_connections
from cloud_agent.bootstrap.lifespan import DATABASE_POOL_SIZE, create_database_pool


async def test_the_kernel_watches_every_pooled_connection() -> None:
    """A machine that lost its power closes nothing, so only an unanswered probe tells."""
    expected = {
        (socket.IPPROTO_TCP, socket.TCP_KEEPIDLE): 30,
        (socket.IPPROTO_TCP, socket.TCP_KEEPINTVL): 10,
        (socket.IPPROTO_TCP, socket.TCP_KEEPCNT): 3,
        # In milliseconds. Probes are sent on an idle connection alone; this covers a statement
        # that was sent and never acknowledged.
        (socket.IPPROTO_TCP, socket.TCP_USER_TIMEOUT): 60_000,
    }
    async with FakePostgres() as server:
        pool = await create_database_pool(server.dsn)
        try:
            for conn in [await pool.acquire() for _ in range(DATABASE_POOL_SIZE)]:
                connected = conn._con._transport.get_extra_info("socket")
                assert connected.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE)
                assert {key: connected.getsockopt(*key) for key in expected} == expected
        finally:
            pool.terminate()


@pytest.mark.parametrize("in_transaction", [False, True])
async def test_a_deadline_ends_a_statement_the_server_never_answers(
    monkeypatch: pytest.MonkeyPatch, in_transaction: bool
) -> None:
    """Also when it answers no request to cancel, which the caller would wait for."""
    monkeypatch.setattr(lost_connections, "CANCEL_CONFIRMATION_S", 0.1)
    async with FakePostgres() as server:
        pool = await create_database_pool(server.dsn)

        async def ask() -> None:
            async with pool.acquire() as conn:
                if in_transaction:
                    async with conn.transaction():
                        server.stall_queries = True
                        await conn.execute("SELECT 1")
                server.stall_queries = True
                await conn.execute("SELECT 1")

        try:
            began = time.monotonic()
            asking = asyncio.create_task(asyncio.wait_for(ask(), 0.1))
            done, _ = await asyncio.wait({asking}, timeout=5)
            assert done, "the caller still waits, long after its deadline"
            assert time.monotonic() - began < 3
            assert asking.exception() is not None

            server.stall_queries = False
            async with asyncio.timeout(3):
                while pool.get_size() < DATABASE_POOL_SIZE:
                    await asyncio.sleep(0.01)
                held = [await pool.acquire() for _ in range(DATABASE_POOL_SIZE)]
            for conn in held:
                assert await conn.execute("SELECT 1") == "SELECT 1"
        finally:
            server.close_sessions()
            pool.terminate()
