"""What a server that is told to stop does with the requests it has open.

The server is uvicorn, told by a real signal, and gives open requests longer than any of these
tests may take. The change stream is the real route.
"""

from __future__ import annotations

import asyncio
import os
import signal
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import httpx
import pytest
import uvicorn
from fastapi import FastAPI

from cloud_agent.api import changes, workspace
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api.deps import get_owner_change_signal, get_storage
from cloud_agent.workers.owner_change_signal import OwnerChangeSignal
from cloud_agent.workers.stop_notice import STOP_NOTICE, ProcessStopping, StopNotice

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterator

#: What uvicorn gives open requests here. A test that needs it has failed.
_GRACE_S = 30
_AT_ONCE_S = 10


@pytest.fixture(autouse=True)
def raised_again() -> Iterator[list[int]]:
    """The signals uvicorn raises once more when it has stopped, which would end pytest."""
    raised: list[int] = []
    numbers = (signal.SIGTERM, signal.SIGINT)
    before = {
        number: signal.signal(number, lambda sent, _frame: raised.append(sent))
        for number in numbers
    }
    yield raised
    for number, handler in before.items():
        signal.signal(number, handler)


class _Server:
    """A listener with the owner's change stream and a request that works for as long as told."""

    def __init__(self) -> None:
        self.work_done = asyncio.Event()
        self.work_started = asyncio.Event()
        self.shut_down = False
        app = FastAPI(lifespan=self._lifespan)
        app.include_router(changes.router)
        app.dependency_overrides[require_agent_owner] = lambda: {"user_id": "u1"}
        app.dependency_overrides[get_storage] = lambda: SimpleNamespace()
        app.dependency_overrides[get_owner_change_signal] = OwnerChangeSignal
        app.add_api_route("/work", self._work)
        self.uvicorn = uvicorn.Server(
            uvicorn.Config(
                app,
                host="127.0.0.1",
                port=0,
                log_config=None,
                timeout_graceful_shutdown=_GRACE_S,
            )
        )

    @asynccontextmanager
    async def _lifespan(self, _app: FastAPI) -> AsyncIterator[None]:
        with STOP_NOTICE.given_by_signals():
            yield
        self.shut_down = True

    async def _work(self) -> dict[str, bool]:
        self.work_started.set()
        await self.work_done.wait()
        return {"done": True}

    @asynccontextmanager
    async def serving(self) -> AsyncIterator[httpx.AsyncClient]:
        """Serve until told to stop, or until the block ends."""
        self.stopped = asyncio.create_task(self.uvicorn.serve())
        async with asyncio.timeout(20):
            while not self.uvicorn.started:
                await asyncio.sleep(0.01)
        port = self.uvicorn.servers[0].sockets[0].getsockname()[1]
        try:
            async with httpx.AsyncClient(
                base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=20
            ) as client:
                yield client
        finally:
            self.uvicorn.should_exit = self.uvicorn.force_exit = True
            await self.stopped


async def test_a_stopping_server_ends_its_streams_and_lets_other_requests_finish(
    raised_again: list[int],
) -> None:
    server = _Server()
    async with server.serving() as client, asyncio.timeout(_AT_ONCE_S):
        work = asyncio.create_task(client.get("/work"))
        await server.work_started.wait()
        async with client.stream("GET", "/v1/agent/changes") as stream:
            frames = stream.aiter_text()
            assert "hello" in await anext(frames)
            os.kill(os.getpid(), signal.SIGTERM)
            # The end of a whole answer: a stream cut off raises here.
            assert [frame async for frame in frames] == []
        assert not server.shut_down, "the shutdown waits for the request that still works"
        server.work_done.set()
        assert (await work).json() == {"done": True}
        await server.stopped
    assert server.shut_down
    assert raised_again == [signal.SIGTERM]
    assert not STOP_NOTICE.given


async def test_a_second_interrupt_still_tells_the_server_to_skip_its_shutdown(
    raised_again: list[int],
) -> None:
    server = _Server()
    async with server.serving() as client, asyncio.timeout(_AT_ONCE_S):
        work = asyncio.create_task(client.get("/work"))
        await server.work_started.wait()
        os.kill(os.getpid(), signal.SIGINT)
        assert not server.uvicorn.force_exit
        os.kill(os.getpid(), signal.SIGINT)
        assert server.uvicorn.force_exit
        server.work_done.set()
        await asyncio.gather(work, server.stopped)
    assert not server.shut_down
    assert raised_again == [signal.SIGINT, signal.SIGINT]


async def test_the_servers_handlers_are_back_once_the_block_ends() -> None:
    before = {number: signal.getsignal(number) for number in (signal.SIGTERM, signal.SIGINT)}
    with STOP_NOTICE.given_by_signals():
        assert all(signal.getsignal(number) is not before[number] for number in before)
    assert {number: signal.getsignal(number) for number in before} == before


async def test_a_wait_ends_for_the_notice_and_keeps_its_own_timeout() -> None:
    async def waiting(limit: float | None) -> None:
        async with STOP_NOTICE.ends_wait(), asyncio.timeout(limit):
            await asyncio.Event().wait()

    with pytest.raises(TimeoutError):
        await waiting(0.01)
    parked: Any = asyncio.create_task(waiting(None))
    await asyncio.sleep(0)
    STOP_NOTICE.give()
    with pytest.raises(ProcessStopping):
        await asyncio.wait_for(parked, _AT_ONCE_S)
    with pytest.raises(ProcessStopping):
        async with STOP_NOTICE.ends_wait():
            pytest.fail("a wait began after the notice")


@pytest.mark.parametrize("_time", ["first", "again"])
async def test_a_notice_given_in_one_test_is_not_there_in_the_next(_time: str) -> None:
    assert vars(STOP_NOTICE) == vars(StopNotice())
    STOP_NOTICE.give()


class _Shell:
    """A terminal's stream that is cut inside a frame until told, and quiet after it."""

    def __init__(self) -> None:
        self.rest = asyncio.Event()
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield b"event: output\ndata: "
        await self.rest.wait()
        yield b"{}\n\n"
        await asyncio.Event().wait()

    async def aclose(self) -> None:
        self.closed = True


class _Connected:
    async def is_disconnected(self) -> bool:
        return False


async def test_a_terminals_stream_ends_after_the_frame_it_is_in() -> None:
    shell = _Shell()
    relay = workspace._relay_terminal_stream(shell, _Connected())  # type: ignore[arg-type]
    assert await anext(relay) == b"event: output\ndata: "
    rest = asyncio.ensure_future(anext(relay))
    await asyncio.sleep(0.01)

    STOP_NOTICE.give()
    await asyncio.sleep(0.01)
    assert not rest.done()
    shell.rest.set()

    assert await asyncio.wait_for(rest, _AT_ONCE_S) == b"{}\n\n"
    assert await asyncio.wait_for(anext(relay, None), _AT_ONCE_S) is None
    assert shell.closed
