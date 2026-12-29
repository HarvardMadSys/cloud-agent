"""An MCP request keeps its original attempt and residency through asynchronous waits."""

from __future__ import annotations

import asyncio
import json

import pytest
from tests.servers.test_mcp_relay_host import (
    _HOST_URL,
    _RESIDENCY,
    _THREAD,
    _residency_auth,
    _rpc,
    _secrets as _secrets,
    _snapshot,
    client as client,
    host as host,
    store as store,
)
from tests.support.log_ids import AccessLines

from cloud_agent.relays.mcp import callers as _mcp_relay_callers, relay as mcp_relay

pytestmark = pytest.mark.asyncio


async def test_residency_is_rechecked_after_oauth_refresh(client, store, host, monkeypatch):
    refreshing = asyncio.Event()
    proceed = asyncio.Event()
    original = _mcp_relay_callers.ensure_fresh

    async def held_refresh(*args, **kwargs):
        refreshing.set()
        await proceed.wait()
        return await original(*args, **kwargs)

    monkeypatch.setattr(_mcp_relay_callers, "ensure_fresh", held_refresh)
    task = asyncio.create_task(
        client.post(
            _HOST_URL,
            json=_rpc("tools/call", name="docs__search", arguments={"q": "review"}),
            headers=_residency_auth(),
        )
    )
    await asyncio.wait_for(refreshing.wait(), 30)
    store.residency_turn = None
    proceed.set()
    response = await asyncio.wait_for(task, 30)
    assert response.status_code == 401 or "error" in response.json()
    assert host.called == []


async def test_a_requests_log_lines_name_the_turn_that_was_verified(client, store):
    job_id, attempt_id, _ = store.residency_turn
    lines = AccessLines.of(client)
    asked = {"json": _rpc("tools/list"), "headers": _residency_auth()}
    assert (await client.post(_HOST_URL, **asked)).status_code == 200
    store.residency_turn = None
    assert (await client.post(_HOST_URL, **asked)).status_code == 401
    named = {"job_id": job_id, "attempt_id": attempt_id, "thread_id": _THREAD}
    assert lines.ids == [named, {}]


async def test_request_cannot_move_to_the_next_turn(client, store, host):
    reading = asyncio.Event()
    proceed = asyncio.Event()

    async def delayed_body():
        # The endpoint authenticates before it starts reading the request body.
        reading.set()
        await proceed.wait()
        yield json.dumps(
            _rpc("tools/call", name="docs__search", arguments={"q": "old turn"})
        ).encode()

    task = asyncio.create_task(
        client.post(
            _HOST_URL,
            content=delayed_body(),
            headers={
                **_residency_auth(),
                "Content-Type": "application/json",
            },
        )
    )
    await asyncio.wait_for(reading.wait(), 30)
    store.live_turns = {("ajob_next", 9, 1)}
    store.residency_turn = ("ajob_next", 9, 1)
    proceed.set()
    response = await asyncio.wait_for(task, 30)
    assert response.status_code == 401
    assert host.opened == []
    assert host.called == []


@pytest.mark.parametrize(
    ("method", "params"),
    [
        ("tools/call", {"name": "docs__search", "arguments": {}}),
        ("resources/read", {"uri": "mcp-resource://8/repo://notes"}),
        ("prompts/get", {"name": "docs__summarize", "arguments": {}}),
    ],
)
async def test_residency_is_rechecked_after_opening_upstream(
    client, store, host, monkeypatch, method, params
):
    store.snapshots[8] = _snapshot(8, "search", resources=("repo://notes",), prompts=("summarize",))
    store.bindings[1]["resource_rules"] = {"repo://notes": "allow"}
    store.bindings[1]["prompt_rules"] = {"summarize": "allow"}
    opening = asyncio.Event()
    proceed = asyncio.Event()
    original = host.open

    async def held_open(*args, **kwargs):
        opening.set()
        await proceed.wait()
        return await original(*args, **kwargs)

    monkeypatch.setattr(host, "open", held_open)
    task = asyncio.create_task(
        client.post(_HOST_URL, json=_rpc(method, **params), headers=_residency_auth())
    )
    await asyncio.wait_for(opening.wait(), 30)
    store.residency_turn = None
    proceed.set()
    response = await asyncio.wait_for(task, 30)
    assert "error" in response.json()
    assert host.called == host.read == host.prompts == []


@pytest.mark.parametrize("revoke", [False, True])
async def test_web_search_keeps_the_residency_through_admission(client, store, monkeypatch, revoke):
    monkeypatch.setattr(mcp_relay.web_search, "configured", lambda: True)
    original = store.acquire_web_search
    called = []

    async def admission(**kwargs):
        result = await original(**kwargs)
        if revoke:
            store.residency_turn = None
        return result

    async def search(arguments, *, client=None):
        called.append(arguments)
        return {"query": arguments["query"], "organic": []}

    monkeypatch.setattr(store, "acquire_web_search", admission)
    monkeypatch.setattr(mcp_relay.web_search, "search", search)
    response = await client.post(
        _HOST_URL,
        json=_rpc("tools/call", name="web_search", arguments={"query": "package version"}),
        headers=_residency_auth(),
    )
    assert store.search_acquired[0]["residency_generation"] == _RESIDENCY
    assert store.search_released == ["search-call-1"]
    if revoke:
        assert called == []
        assert "error" in response.json()
    else:
        assert len(called) == 1
        assert "result" in response.json()
