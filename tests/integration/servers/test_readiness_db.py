"""``ask_database`` against a real pool: free, exhausted, unanswering and closed."""

from __future__ import annotations

import asyncio
import contextlib
import time
from functools import partial
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import asyncpg
import pytest
from tests.support.db import assert_pool_idle, db_config

from cloud_agent.bootstrap import readiness as module
from cloud_agent.bootstrap.background_loops import LoopState
from cloud_agent.bootstrap.readiness import ESSENTIAL_LOOPS, Readiness, ask_database

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_TIMEOUT_S = 0.3


@pytest.fixture(autouse=True)
def _short_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module, "DATABASE_TIMEOUT_S", _TIMEOUT_S)


def _over(pool: asyncpg.Pool) -> Readiness:
    alive: Any = [LoopState(name, True, None, 0) for name in ESSENTIAL_LOOPS]  # type: ignore[arg-type]
    loops: Any = SimpleNamespace(states=lambda: alive)
    # These tests are about the database; a configured deployment is the setup.
    return Readiness(
        partial(ask_database, pool),
        loops,
        unconfigured=list,
        timeout_seconds=_TIMEOUT_S,
        ttl_seconds=0,
    )


@contextlib.asynccontextmanager
async def _pool(**where: Any) -> AsyncIterator[asyncpg.Pool]:
    pool = await asyncpg.create_pool(**{**db_config(), **where}, min_size=2, max_size=2)
    try:
        yield pool
    finally:
        pool.terminate()


async def _timed(readiness: Readiness) -> tuple[tuple[str, ...], float]:
    began = time.monotonic()
    return await readiness.failed_checks(), time.monotonic() - began


async def test_an_exhausted_pool_is_not_waited_for_past_the_timeout() -> None:
    async with _pool() as pool:
        readiness = _over(pool)
        assert await readiness.failed_checks() == ()

        async with pool.acquire(), pool.acquire():
            failed, took = await _timed(readiness)
            assert failed == ("database",)
            assert took < _TIMEOUT_S + 1

        async with asyncio.timeout(5):
            while await readiness.failed_checks():
                await asyncio.sleep(0.01)
        await assert_pool_idle(pool)


async def test_a_server_that_stops_answering_costs_one_connection_and_no_caller() -> None:
    """Its connection stays open and silent, as behind a network that drops everything."""
    config = db_config()
    flowing = asyncio.Event()
    flowing.set()
    copies: set[asyncio.Task[None]] = set()
    writers: list[asyncio.StreamWriter] = []

    async def copy(source: asyncio.StreamReader, sink: asyncio.StreamWriter) -> None:
        while data := await source.read(65536):
            await flowing.wait()
            sink.write(data)

    async def relay(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        up_reader, up_writer = await asyncio.open_connection(config["host"], config["port"])
        writers.extend((writer, up_writer))
        copies.add(asyncio.create_task(copy(reader, up_writer)))
        copies.add(asyncio.create_task(copy(up_reader, writer)))

    server = await asyncio.start_server(relay, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        async with _pool(host="127.0.0.1", port=port, ssl=False) as pool:
            readiness = _over(pool)
            assert await readiness.failed_checks() == ()

            flowing.clear()
            for _ in range(5):
                failed, took = await _timed(readiness)
                assert failed == ("database",)
                assert took < _TIMEOUT_S + 1

            flowing.set()
            async with asyncio.timeout(10):
                while await readiness.failed_checks():
                    await asyncio.sleep(0.05)
    finally:
        server.close()
        for task in copies:
            task.cancel()
        await asyncio.gather(*copies, return_exceptions=True)
        for writer in writers:
            writer.close()


async def test_a_closed_pool_is_a_failed_check_and_not_an_error() -> None:
    async with _pool() as pool:
        await pool.close()
        assert await _over(pool).failed_checks() == ("database",)
