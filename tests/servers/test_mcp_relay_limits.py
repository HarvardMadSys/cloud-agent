"""What the MCP relay holds at once: requests in flight, their bodies, and how long one may arrive."""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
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
from tests.servers.test_relay_requests import _Mcp
from tests.support.services import use_services

from cloud_agent.api.deps import get_storage
from cloud_agent.mcp import host as host_module
from cloud_agent.relays.limits import RelayBusy, RelayLimits
from cloud_agent.relays.mcp import relay as mcp_relay
from cloud_agent.workers.process_services import ListenerServices

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

pytestmark = pytest.mark.asyncio

_CALL = _rpc("tools/call", name="docs__search", arguments={"q": "nsi"})
_SSE = {"accept": "application/json, text/event-stream"}
#: What the fake host's tool answers.
_ANSWER = b"upstream says hi"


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


class _SlowReader:
    """The relay behind a connection that takes no more of an answer until the caller reads on."""

    def __init__(self, store: FakeStore) -> None:  # noqa: F811
        self.answered = asyncio.Semaphore(0)
        self.read = asyncio.Event()
        self._app = FastAPI()
        use_services(self._app, ListenerServices)
        self._app.include_router(mcp_relay.router)
        self._app.dependency_overrides[get_storage] = lambda: store

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        async def taken(message: Any) -> None:
            if message["type"] == "http.response.body":
                if message["body"]:
                    self.answered.release()
                else:
                    await self.read.wait()
            await send(message)

        await self._app(scope, receive, taken)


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
    # The call holds eight values, which take memory of their own once decoded.
    counted = len(body) + 8 * 200
    limits, tool = _limits(monkeypatch, residency_body_bytes=counted + 10), _HeldTool(host)
    async with asyncio.timeout(10):
        first = asyncio.ensure_future(client.post(_HOST_URL, content=body, headers=_auth()))
        await tool.running.acquire()
        assert limits.held == counted
        refused = await client.post(_HOST_URL, content=body, headers=_auth())
        assert refused.status_code == 429 and refused.headers["retry-after"] == "5"
        tool.end.set()
        assert (await first).status_code == 200
    assert (limits.in_flight, limits.held) == (0, 0)


@pytest.mark.parametrize("escaped", [True, False])
async def test_text_that_takes_four_bytes_a_character_is_counted_so(
    client: AsyncClient,  # noqa: F811
    host: StubHost,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    escaped: bool,
) -> None:
    call = _rpc("tools/call", name="docs__search", arguments={"q": "x" * 1_000 + "\U0001f600"})
    body = json.dumps(call, ensure_ascii=escaped)
    limits, tool = _limits(monkeypatch), _HeldTool(host)
    async with asyncio.timeout(10):
        answer = asyncio.ensure_future(
            client.post(_HOST_URL, content=body.encode(), headers=_auth())
        )
        await tool.running.acquire()
        assert limits.held == 4 * len(body) + 8 * 200
        tool.end.set()
        assert (await answer).status_code == 200


async def test_a_body_of_too_many_values_is_refused_before_it_is_decoded(
    client: AsyncClient,  # noqa: F811
    host: StubHost,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    limits = _limits(monkeypatch)
    monkeypatch.setattr(mcp_relay, "MAX_RELAY_BODY_VALUES", 20)
    most = _rpc("tools/call", name="docs__search", arguments={"q": [0] * 12})
    assert (await client.post(_HOST_URL, json=most, headers=_auth())).status_code == 200
    # Not even JSON, which only decoding would tell.
    refused = await client.post(_HOST_URL, content=b"[" + b"," * 20, headers=_auth())
    assert refused.status_code == 413
    assert "limited to 20 JSON values" in refused.json()["error"]["message"]
    assert len(host.called) == 1
    assert (limits.in_flight, limits.held) == (0, 0)


async def test_a_chat_is_given_one_list_at_a_time_until_it_has_read_it(
    store: FakeStore,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    limits, relay = _limits(monkeypatch), _SlowReader(store)
    async with (
        asyncio.timeout(10),
        AsyncClient(transport=ASGITransport(app=relay), base_url="http://test") as api,
    ):
        first = asyncio.ensure_future(api.post(_HOST_URL, json=_rpc("tools/list"), headers=_auth()))
        await relay.answered.acquire()
        assert limits.in_flight == 1

        second = asyncio.ensure_future(
            api.post(_HOST_URL, json=_rpc("resources/list"), headers=_auth())
        )
        while limits.in_flight < 2:
            await asyncio.sleep(0)
        for _ in range(100):
            await asyncio.sleep(0)
        assert relay.answered.locked()

        relay.read.set()
        for listed in await asyncio.gather(first, second):
            assert listed.status_code == 200 and "result" in listed.json()
    assert (limits.in_flight, limits.held) == (0, 0)


async def test_a_batch_runs_nothing_more_once_its_answers_are_large(
    client: AsyncClient,  # noqa: F811
    host: StubHost,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mcp_relay, "MAX_BATCH_ANSWER_BYTES", 20)
    batch = [
        {**_CALL, "id": 1},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {**_CALL, "id": 2},
    ]
    first, second = (await client.post(_HOST_URL, json=batch, headers=_auth())).json()
    assert first["id"] == 1 and "upstream says hi" in json.dumps(first["result"])
    assert second["id"] == 2 and "in another request" in second["error"]["message"]
    assert len(host.called) == 1


async def test_large_answers_count_until_they_are_read(
    store: FakeStore,  # noqa: F811
    host: StubHost,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Many pictures at once stay within what a residency may hold; the calls still say they ran."""
    limits, relay = _limits(monkeypatch, residency_body_bytes=2_500_000), _SlowReader(store)
    picture = host_module.ContentBlock(type="image", data="a" * 1_000_000, mime_type="image/png")

    async def call_tool(_session: Any, **_kwargs: Any) -> Any:
        return host_module.ToolResult(content=(picture,))

    monkeypatch.setattr(host, "call_tool", call_tool)
    async with (
        asyncio.timeout(10),
        AsyncClient(transport=ASGITransport(app=relay), base_url="http://test") as api,
    ):
        calls = [
            asyncio.ensure_future(api.post(_HOST_URL, json=_CALL, headers=_auth()))
            for _ in range(4)
        ]
        for _ in calls:
            await relay.answered.acquire()
        assert 2_000_000 < limits.held < 2_500_000
        relay.read.set()
        answers = [answered.json()["result"] for answered in await asyncio.gather(*calls)]
    kinds = [answer["content"][0]["type"] for answer in answers]
    assert sorted(kinds) == ["image", "image", "text", "text"]
    told = answers[kinds.index("text")]
    assert told["isError"] is False
    assert told["content"][0]["text"].startswith("The tool ran, but its result is left out")
    assert (limits.in_flight, limits.held) == (0, 0)


@pytest.mark.parametrize("accept", [{}, _SSE], ids=["json", "event-stream"])
async def test_a_web_search_whose_answer_does_not_fit_is_told_to_have_run(
    client: AsyncClient,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    accept: dict[str, str],
) -> None:
    """Its answer has no ``isError``, and its quota is spent: "try again" would spend it twice."""
    limits = _limits(monkeypatch, body_bytes=100_000)
    searched: list[Any] = []

    async def search(arguments: Any, *, client: Any = None) -> dict[str, Any]:
        searched.append(arguments)
        return {"organic": [{"snippet": "x" * 100_000}]}

    monkeypatch.setattr(mcp_relay.web_search, "configured", lambda: True)
    monkeypatch.setattr(mcp_relay.web_search, "search", search)
    call = _rpc("tools/call", name="web_search", arguments={"query": "release"})
    answer = await client.post(_HOST_URL, json=call, headers={**_auth(), **accept})
    text = answer.text if not accept else answer.text.split("data: ", 1)[1]
    result = json.loads(text)["result"]
    assert result["isError"] is False
    assert result["content"][0]["text"] == (
        "The tool ran, but its result is left out: "
        "the relay already holds as many unread answers as it may."
    )
    assert len(searched) == 1 and (limits.in_flight, limits.held) == (0, 0)


@pytest.mark.parametrize("bound", ["residency_body_bytes", "body_bytes"])
async def test_a_body_counts_while_the_rest_of_it_arrives(
    client: AsyncClient,  # noqa: F811
    host: StubHost,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    bound: str,
) -> None:
    body = json.dumps(_CALL).encode()
    limits = _limits(monkeypatch, **{bound: len(body) + 8 * 200})
    begun, go_on = asyncio.Event(), asyncio.Event()

    async def slowly() -> AsyncIterator[bytes]:
        yield body[:-1]
        begun.set()
        await go_on.wait()
        yield body[-1:]

    async with asyncio.timeout(10):
        first = asyncio.ensure_future(client.post(_HOST_URL, content=slowly(), headers=_auth()))
        await begun.wait()
        assert limits.held == len(body) - 1
        refused = await client.post(_HOST_URL, content=b" " * 2_000, headers=_auth())
        assert refused.status_code == 429 and refused.headers["retry-after"] == "5"
        assert host.called == []
        go_on.set()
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


@pytest.mark.parametrize("bound", ["per_residency", "per_person", "total"])
@pytest.mark.parametrize(
    ("accept", "answering"),
    [(_SSE, False), (_SSE, True), ({}, True)],
    ids=["event-stream-before-the-answer", "event-stream-during-it", "json-during-it"],
)
async def test_a_place_is_free_for_the_chat_the_person_and_all_once_its_caller_leaves(
    monkeypatch: pytest.MonkeyPatch, accept: dict[str, str], answering: bool, bound: str
) -> None:
    limits, relay = _limits(monkeypatch, **{bound: 1}), _Mcp(monkeypatch)
    relay.upstream.may_answer.clear()
    async with asyncio.timeout(10), relay.started():
        call = relay.call(headers=accept, stops_at=_ANSWER)
        await relay.upstream.asked.acquire()
        if answering:
            relay.upstream.may_answer.set()
            await call.stopped.wait()
        assert (await relay.call().answer()).status == 429
        call.leave()
        assert await call.ended() is None
        assert (limits.in_flight, limits.held) == (0, 0)
        relay.upstream.may_answer.set()
        assert (await relay.call().answer()).status == 200


@pytest.mark.parametrize("bound", ["per_residency", "per_person", "total"])
async def test_a_call_answered_in_json_keeps_its_place_until_its_tool_ends(
    monkeypatch: pytest.MonkeyPatch, bound: str
) -> None:
    """Its caller has left before the answer, which the relay learns when it sends one."""
    limits, relay = _limits(monkeypatch, **{bound: 1}), _Mcp(monkeypatch)
    relay.upstream.may_answer.clear()
    async with asyncio.timeout(10), relay.started():
        call = relay.call()
        await relay.upstream.asked.acquire()
        call.leave()
        for _ in range(100):
            await asyncio.sleep(0)
        assert (await relay.call().answer()).status == 429
        relay.upstream.may_answer.set()
        assert await call.ended() is None
        assert (limits.in_flight, limits.held) == (0, 0)
        assert (await relay.call().answer()).status == 200


def test_one_person_cannot_take_every_place() -> None:
    limits = RelayLimits(name="MCP", per_residency=2, per_person=3, total=4)
    held = [limits.admit(chat, person="a") for chat in ("one", "one", "two")]
    with pytest.raises(RelayBusy, match="already have 3 MCP requests in flight together"):
        limits.admit("two", person="a")
    limits.admit("three", person="b").release()
    held.pop().release()
    limits.admit("two", person="a").release()
