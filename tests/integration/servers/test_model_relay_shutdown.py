"""The model relay stops with answers in flight: the real listener, its lifespan and Postgres.

Only the caller's turn, the provider and the network between relay and database are stand-ins.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from typing import TYPE_CHECKING, Any

import httpx
import pytest
import uvicorn
from tests.servers.test_model_relay import _Caller, _OpenStream, _placeholder, _Store
from tests.support.db import db_config

from cloud_agent import settings
from cloud_agent.api.deps import get_storage
from cloud_agent.app import create_model_relay_app
from cloud_agent.bootstrap import lifespan
from cloud_agent.relays.model import relay as model_relay
from cloud_agent.storage.assembly import Storage

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    import asyncpg

pytestmark = [pytest.mark.asyncio, pytest.mark.dbtest]


class _DatabaseLink:
    """The relay's way to Postgres, which can stop carrying anything without closing."""

    def __init__(self, host: str, port: int) -> None:
        self._target = (host, port)
        self._open = asyncio.Event()
        self._open.set()
        self._writers: list[asyncio.StreamWriter] = []

    async def start(self) -> int:
        self._server = await asyncio.start_server(self._carry, "127.0.0.1", 0)
        port: int = self._server.sockets[0].getsockname()[1]
        return port

    def stop_answering(self) -> None:
        self._open.clear()

    async def close(self) -> None:
        self._server.close()
        for writer in self._writers:
            writer.close()

    async def _carry(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        far_reader, far_writer = await asyncio.open_connection(*self._target)
        self._writers += [writer, far_writer]
        await asyncio.gather(self._pump(reader, far_writer), self._pump(far_reader, writer))

    async def _pump(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        with contextlib.suppress(OSError):
            while data := await reader.read(65536):
                await self._open.wait()
                writer.write(data)
                await writer.drain()
        writer.close()


class _Relay:
    """The listener as uvicorn runs it, and callers with an answer open."""

    def __init__(self, server: uvicorn.Server, serving: asyncio.Task[None], port: int) -> None:
        self.server, self._serving, self._port = server, serving, port
        self._writers: list[asyncio.StreamWriter] = []

    async def open_answer(self) -> None:
        """Send one request, and return once its answer has begun."""
        reader, writer = await asyncio.open_connection("127.0.0.1", self._port)
        self._writers.append(writer)
        head = (
            "POST /v1/chat/completions HTTP/1.1\r\nHost: relay\r\n"
            f"Content-Type: application/json\r\nAuthorization: Bearer {_placeholder()}\r\n"
            f"Content-Length: {len(_Caller.BODY)}\r\n\r\n"
        )
        writer.write(head.encode() + _Caller.BODY)
        await reader.readuntil(b"data: first")

    async def stop(self) -> float:
        """Stop as on SIGTERM; how long that took."""
        started = time.monotonic()
        self.server.should_exit = True
        await asyncio.wait_for(self._serving, 30)
        for writer in self._writers:
            writer.close()
        return time.monotonic() - started


@pytest.fixture
async def link() -> AsyncIterator[tuple[_DatabaseLink, int]]:
    config = db_config()
    database = _DatabaseLink(str(config["host"]), int(config["port"]))
    port = await database.start()
    yield database, port
    await database.close()


@pytest.fixture
async def relay(pool: asyncpg.Pool, link, monkeypatch) -> AsyncIterator[_Relay]:
    config = db_config()
    monkeypatch.setenv(
        "AGENT_DATABASE_URL",
        f"postgresql://{config['user']}:{config['password']}@127.0.0.1:{link[1]}/{config['database']}",
    )
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "model-relay-shutdown-test-" + "t" * 32)
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "model-relay-shutdown-test-" + "k" * 32)
    monkeypatch.setenv("AGENT_LOCAL_SESSION_SECRET", "s" * 48)
    # The main listener writes the settings row, before any relay starts.
    await settings.initialize_settings(Storage(pool).settings, seed=True)
    settings.reset_settings()
    app = create_model_relay_app()

    class Turn(_Store):
        """One running turn, whose use goes to the listener's own storage."""

        async def record_operator_request(self, **charge: Any) -> None:
            await app.state.services.storage.operator_models.record_operator_request(**charge)

    async def provider(request: httpx.Request) -> httpx.Response:
        await request.aread()
        headers = {"content-type": "text/event-stream"}
        return httpx.Response(200, headers=headers, stream=_OpenStream())

    async def allowed(_base_url: str) -> None:
        return None

    upstream = model_relay.relay_client(httpx.MockTransport(provider))
    app.dependency_overrides[get_storage] = lambda: Turn()
    app.dependency_overrides[model_relay.get_relay_client] = lambda: upstream
    app.dependency_overrides[model_relay.get_endpoint_guard] = lambda: allowed
    server = uvicorn.Server(
        # The deployed listener waits ten seconds for open answers.
        uvicorn.Config(app, host="127.0.0.1", port=0, log_config=None, timeout_graceful_shutdown=1)
    )
    serving = asyncio.create_task(server.serve())
    while not server.started:
        assert not serving.done(), serving
        await asyncio.sleep(0.01)
    yield _Relay(server, serving, server.servers[0].sockets[0].getsockname()[1])
    server.should_exit = True
    await serving
    await upstream.aclose()
    settings.reset_settings()


async def test_every_answer_a_stop_cuts_is_recorded_once(relay: _Relay, pool: asyncpg.Pool) -> None:
    """uvicorn cancels the requests and ends the application without waiting for them."""
    for _ in range(3):
        await relay.open_answer()
    await relay.stop()
    rows = await pool.fetch("SELECT * FROM agent_operator_model_usage")
    assert [(row["requests"], row["estimated_requests"]) for row in rows] == [(3, 3)]


async def test_a_database_that_does_not_answer_delays_a_stop_only_within_its_bound(
    relay: _Relay, link, pool: asyncpg.Pool, monkeypatch, caplog
) -> None:
    monkeypatch.setattr(model_relay, "CUT_REQUESTS_S", 0.5)
    monkeypatch.setattr(lifespan, "POOL_CLOSE_S", 0.5)
    await relay.open_answer()
    link[0].stop_answering()
    with caplog.at_level(logging.WARNING):
        took = await relay.stop()
    # A second for open answers, half a second for each of two waits and the pool, and a second
    # after each wait for what it cancelled.
    assert took < 8
    events = [record.message for record in caplog.records]
    # Its statement was sent, so it may have been counted: reported, not written again.
    assert events.count("agent_model_relay_charge_unknown") == 1
    assert "agent_database_pool_dropped" in events
    assert await pool.fetchval("SELECT count(*) FROM agent_operator_model_usage") == 0
