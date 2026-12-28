"""What waits for a database whose machine vanished, or whose connection was lost, goes on."""

from __future__ import annotations

import asyncio
import contextlib
from typing import TYPE_CHECKING

import asyncpg
import pytest
from tests.support.db import db_config

from cloud_agent import settings
from cloud_agent.bootstrap import lost_connections
from cloud_agent.bootstrap.background_loops import BackgroundLoops
from cloud_agent.bootstrap.lifespan import create_database_pool
from cloud_agent.storage.assembly import Storage

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


class _Address:
    """The database's address. After ``vanish`` open connections are silent; new ones work."""

    def __init__(self, host: str, port: int) -> None:
        self._target = (host, port)
        self._machine = 0
        self._sessions: set[asyncio.Task[None]] = set()
        self._writers: list[asyncio.StreamWriter] = []

    def vanish(self) -> None:
        self._machine += 1

    async def connect(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        machine = self._machine
        up_reader, up_writer = await asyncio.open_connection(*self._target)

        async def copy(source: asyncio.StreamReader, sink: asyncio.StreamWriter) -> None:
            while data := await source.read(65536):
                if machine != self._machine:
                    await asyncio.Event().wait()
                sink.write(data)

        for source, sink in ((reader, up_writer), (up_reader, writer)):
            session = asyncio.create_task(copy(source, sink))
            self._sessions.add(session)
        self._writers.extend((writer, up_writer))

    async def close(self) -> None:
        for session in self._sessions:
            session.cancel()
        await asyncio.gather(*self._sessions, return_exceptions=True)
        for writer in self._writers:
            writer.close()


@pytest.fixture
async def address(db: asyncpg.Pool) -> AsyncIterator[tuple[_Address, str]]:
    """In front of the emptied database: a settings row left in it would decide later starts."""
    config = db_config()
    made = _Address(config["host"], int(config["port"]))
    server = await asyncio.start_server(made.connect, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    where = f"127.0.0.1:{port}/{config['database']}"
    try:
        yield made, f"postgresql://{config['user']}:{config['password']}@{where}"
    finally:
        server.close()
        await made.close()


async def test_a_saved_setting_arrives_although_the_database_went_silent(
    address: tuple[_Address, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "y" * 44)
    monkeypatch.setattr(settings, "SETTINGS_READ_DEADLINE_S", 0.2)
    monkeypatch.setattr(lost_connections, "CANCEL_CONFIRMATION_S", 0.2)
    sleep = asyncio.sleep
    monkeypatch.setattr(settings.asyncio, "sleep", lambda _seconds: sleep(0.02))
    database, dsn = address
    pool = await create_database_pool(dsn)
    direct = await asyncpg.connect(**db_config())
    repository = Storage(pool).settings
    await settings.initialize_settings(repository)
    loops = BackgroundLoops()
    task = loops.start(
        "settings_task", lambda: settings.synchronize_settings(repository), asyncio.create_task
    )
    try:
        await sleep(0.2)
        database.vanish()
        revision = await direct.fetchval(
            "UPDATE agent_settings SET revision = revision + 1 WHERE id RETURNING revision"
        )
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(15):
                while settings._revision < revision:
                    await sleep(0.02)
        assert settings._revision == revision
    finally:
        loops.stop()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        pool.terminate()
        settings.reset_settings()
        await direct.close()


@pytest.mark.parametrize("lost_by", ["the server", "the pool"])
async def test_a_large_write_ends_when_its_connection_is_lost(lost_by: str) -> None:
    """The server reads nothing while the first row waits for a lock, so the write waits as well."""
    config = db_config()
    where = f"{config['host']}:{config['port']}/{config['database']}"
    pool = await create_database_pool(f"postgresql://{config['user']}:{config['password']}@{where}")
    direct = await asyncpg.connect(**config)
    await direct.execute("DROP TABLE IF EXISTS lost_write")
    await direct.execute("CREATE TABLE lost_write (id int PRIMARY KEY, body bytea)")
    lock = direct.transaction()
    await lock.start()
    await direct.execute("INSERT INTO lost_write VALUES (0, '')")
    writer = await pool.acquire()
    server_pid = writer.get_server_pid()

    async def write() -> None:
        async with writer.transaction():
            rows = [(number, b"x" * 200_000) for number in range(200)]
            await writer.executemany("INSERT INTO lost_write VALUES ($1, $2)", rows)

    writing = asyncio.create_task(write())
    try:
        done, _ = await asyncio.wait({writing}, timeout=1)
        assert not done
        if lost_by == "the server":
            assert await pool.fetchval("SELECT pg_terminate_backend($1)", server_pid)
        else:
            writer.terminate()
        done, _ = await asyncio.wait({writing}, timeout=10)
        assert done, "the write still waits on a connection that is gone"
        assert writing.exception() is not None
        await pool.release(writer)
        assert await pool.fetchval("SELECT 1") == 1
    finally:
        writing.cancel()
        await lock.rollback()
        await direct.execute("DROP TABLE lost_write")
        await direct.close()
        pool.terminate()
