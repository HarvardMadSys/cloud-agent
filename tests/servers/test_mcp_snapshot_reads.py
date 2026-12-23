"""How often a connection's stored tool list, its largest read, is loaded."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.servers.test_mcp_relay_host import (
    _THREAD,
    FakeStore,
    StubHost,
    _auth,
    _binding,
    _connection,
    _rpc,
    _secrets as _secrets,
    _snapshot,
)
from tests.support.mcp_held_calls import hold_confirm_rules
from tests.support.storage import OneFake

from cloud_agent.api import _mcp_relay_approval, mcp_relay
from cloud_agent.api.deps import get_storage
from cloud_agent.application.turn_claim import mcp_bindings
from cloud_agent.mcp import runtime as mcp_runtime
from cloud_agent.mcp.registry import resolve_for_thread
from cloud_agent_shared.runtime_catalog import runtimes_supporting_mcp

pytestmark = pytest.mark.asyncio


class CountingStore(FakeStore):
    """One connection offering a tool and a resource, counting reads of its row and its list."""

    def __init__(self, policy: str = "allow") -> None:
        rule = {"policy": policy, "fingerprint": ""}
        super().__init__(
            connections={7: _connection(7, "GitHub")},
            bindings=[
                _binding(
                    7, "github", rules={"get_issue": rule}, resource_rules={"repo://notes": policy}
                )
            ],
            snapshots={7: _snapshot(7, "get_issue", resources=("repo://notes",))},
        )
        self.wait_action = "pending"
        self.connection_reads = 0
        self.snapshot_reads = 0

    async def get_mcp_connection(self, **kwargs):
        self.connection_reads += 1
        return await super().get_mcp_connection(**kwargs)

    async def get_mcp_capabilities(self, **kwargs):
        self.snapshot_reads += 1
        return await super().get_mcp_capabilities(**kwargs)

    async def list_mcp_bindings(self, *, thread_id):
        assert thread_id == _THREAD
        return [dict(binding) for binding in self.bindings]


@pytest.fixture
def upstream(monkeypatch):
    host = StubHost()
    monkeypatch.setattr(mcp_runtime, "_HOST_INSTANCE", host)
    return host


async def _post(store, document):
    app = FastAPI()
    app.include_router(mcp_relay.router)
    app.dependency_overrides[get_storage] = lambda: OneFake(store)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as api:
        return (await api.post("/v1/agent/mcp", json=document, headers=_auth())).json()


async def test_a_call_reads_the_list_to_find_its_tool_and_to_check_it_again(upstream):
    store = CountingStore()
    assert "result" in await _post(store, _rpc("tools/call", name="github__get_issue"))
    assert len(upstream.called) == 1
    # Both checks still read the connection itself, after the catalogue did.
    assert (store.connection_reads, store.snapshot_reads) == (3, 2)


async def test_a_resource_read_reads_the_list_once(upstream):
    store = CountingStore()
    document = _rpc("resources/read", uri="mcp-resource://7/repo://notes")
    assert "result" in await _post(store, document)
    assert len(upstream.read) == 1
    assert (store.connection_reads, store.snapshot_reads) == (2, 1)


async def test_a_held_call_never_reads_the_list_while_it_waits(upstream, monkeypatch):
    hold_confirm_rules(monkeypatch)
    monkeypatch.setattr(_mcp_relay_approval, "APPROVAL_POLL_S", 0.01)
    store = CountingStore(policy="confirm")
    call = asyncio.create_task(_post(store, _rpc("tools/call", name="github__get_issue")))
    await asyncio.wait_for(store.invocation_created.wait(), timeout=2)
    async with asyncio.timeout(5):
        while store.connection_reads < 20:
            await asyncio.sleep(0.01)
    store.approved = {**store.created_invocations[0], "status": "approved"}
    assert "result" in await asyncio.wait_for(call, timeout=5)
    assert len(upstream.called) == 1
    assert store.snapshot_reads == 2, "only the reads made before the call was held"


async def test_a_claim_names_its_servers_without_reading_their_lists(monkeypatch):
    store = CountingStore()
    claim = {"runtime": runtimes_supporting_mcp()[0], "thread_id": _THREAD}
    aliases, servers = await mcp_bindings(SimpleNamespace(mcp=store), claim)
    assert "github" in aliases and servers == []
    assert (store.connection_reads, store.snapshot_reads) == (1, 0)
    # Any other caller still gets them.
    [(resolved, _binding_row)] = await resolve_for_thread(store, thread_id=_THREAD)
    assert resolved.snapshot is not None and store.snapshot_reads == 1
