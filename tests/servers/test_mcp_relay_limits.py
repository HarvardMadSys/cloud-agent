"""What the MCP relay holds at once: requests in flight, their bodies, and how long one may arrive."""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Any

import pytest
from tests.servers.test_mcp_relay_host import (
    _HOST_URL,
    FakeStore,
    StubHost,
    _auth,
    _rpc,
    _secrets,  # noqa: F401  (the fixture: the relay's secrets for every test here)
    client,  # noqa: F401
    host,  # noqa: F401
    store,  # noqa: F401
)

from cloud_agent.api import mcp_relay
from cloud_agent.api._model_relay_limits import RelayLimits

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from httpx import AsyncClient

pytestmark = pytest.mark.asyncio

_CALL = _rpc("tools/call", name="docs__search", arguments={"q": "nsi"})
_SSE = {"accept": "application/json, text/event-stream"}


def _limits(monkeypatch: pytest.MonkeyPatch, **bounds: int) -> RelayLimits:
    limits = RelayLimits(name="MCP", **bounds)
    monkeypatch.setattr(mcp_relay, "_LIMITS", limits)
    return limits


class _HeldTool:
    """A tool that runs until it is told to end."""

    def __init__(self, stub: StubHost) -> None:
        self.running = asyncio.Semaphore(0)
        self.end = asyncio.Event()
        answer = stub.call_tool

        async def call_tool(session: Any, **kwargs: Any) -> Any:
            self.running.release()
            await self.end.wait()
            return await answer(session, **kwargs)

        stub.call_tool = call_tool  # type: ignore[method-assign]


@pytest.mark.parametrize("accept", [{}, _SSE], ids=["json", "event-stream"])
@pytest.mark.parametrize(
    ("bounds", "message"),
    [
        ({"per_residency": 2}, "already has 2 MCP requests in flight"),
        ({"total": 2}, "The MCP relay has as many requests"),
    ],
    ids=["residency", "all"],
)
async def test_a_request_past_those_in_flight_is_refused_before_its_body_is_read(
    client: AsyncClient,  # noqa: F811
    host: StubHost,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    accept: dict[str, str],
    bounds: dict[str, int],
    message: str,
) -> None:
    limits, tool = _limits(monkeypatch, **bounds), _HeldTool(host)
    headers = {**_auth(), **accept}
    calls = [
        asyncio.ensure_future(client.post(_HOST_URL, json=_CALL, headers=headers)) for _ in range(2)
    ]
    read: list[bytes] = []

    async def body() -> AsyncIterator[bytes]:
        read.append(b"{}")
        yield b"{}"

    async with asyncio.timeout(10):
        for _ in calls:
            await tool.running.acquire()
        refused = await client.post(_HOST_URL, content=body(), headers=headers)
        assert refused.status_code == 429 and refused.headers["retry-after"] == "5"
        assert message in refused.json()["error"]["message"]
        assert read == []

        # However long the tools ran, they are answered, and their places are there again.
        tool.end.set()
        for answered in await asyncio.gather(*calls):
            assert answered.status_code == 200 and "upstream says hi" in answered.text
    assert (limits.in_flight, limits.held) == (0, 0)
    assert (await client.post(_HOST_URL, json=_CALL, headers=headers)).status_code == 200


async def test_the_bodies_held_are_bounded_until_their_requests_are_answered(
    client: AsyncClient,  # noqa: F811
    host: StubHost,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body = json.dumps(_CALL).encode()
    limits, tool = _limits(monkeypatch, residency_body_bytes=len(body) + 10), _HeldTool(host)
    async with asyncio.timeout(10):
        first = asyncio.ensure_future(client.post(_HOST_URL, content=body, headers=_auth()))
        await tool.running.acquire()
        assert limits.held == len(body)
        refused = await client.post(_HOST_URL, content=body, headers=_auth())
        assert refused.status_code == 429 and refused.headers["retry-after"] == "5"
        tool.end.set()
        assert (await first).status_code == 200
    assert (limits.in_flight, limits.held) == (0, 0)


async def test_a_body_that_does_not_arrive_in_time_is_answered_408(
    client: AsyncClient,  # noqa: F811
    host: StubHost,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    limits = _limits(monkeypatch)
    monkeypatch.setattr(mcp_relay, "BODY_DEADLINE_S", 0.05)

    async def stalled() -> AsyncIterator[bytes]:
        yield b'{"jsonrpc": '
        await asyncio.Event().wait()

    async with asyncio.timeout(10):
        response = await client.post(_HOST_URL, content=stalled(), headers=_auth())
    assert response.status_code == 408
    assert host.called == []
    assert (limits.in_flight, limits.held) == (0, 0)


async def test_a_refused_credential_takes_no_place(
    client: AsyncClient,  # noqa: F811
    store: FakeStore,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _limits(monkeypatch, total=0)
    store.residency_turn = None
    assert (await client.post(_HOST_URL, json=_CALL, headers=_auth())).status_code == 401


async def test_a_caller_that_leaves_gives_its_place_back(
    client: AsyncClient,  # noqa: F811
    host: StubHost,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    limits, tool = _limits(monkeypatch), _HeldTool(host)
    async with asyncio.timeout(10):
        call = asyncio.ensure_future(
            client.post(_HOST_URL, json=_CALL, headers={**_auth(), **_SSE})
        )
        await tool.running.acquire()
        call.cancel()
        await asyncio.wait({call})
    assert (limits.in_flight, limits.held) == (0, 0)
