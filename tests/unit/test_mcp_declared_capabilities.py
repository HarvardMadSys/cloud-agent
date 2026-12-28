"""Advertised optional capabilities have a working handler on the shipping host."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest
from tests.unit.test_mcp_upstream_sessions import SessionServer, _open

from cloud_agent.mcp import protocol, transports
from cloud_agent.mcp.jsonrpc import decode


@pytest.mark.asyncio
async def test_handshake_does_not_offer_an_unimplemented_elicitation_form():
    wire = AsyncMock()
    wire.request.return_value = {"protocolVersion": "2025-11-25", "capabilities": {}}
    await protocol.initialize(wire)
    advertised = wire.request.call_args.args[1]["capabilities"]
    assert advertised == {}
    stateless = protocol.request_meta("2026-07-28")[protocol.META_CLIENT_CAPABILITIES]
    assert stateless == {"roots": {"listChanged": False}}


@pytest.mark.asyncio
async def test_a_server_that_keeps_calls_waiting_for_the_roots_it_was_offered_answers(monkeypatch):
    """It asks on a stream of its own, as the SDK's reference server does; no one opens that."""

    class AskingServer(SessionServer):
        offered = False

        async def __call__(self, request):
            body = json.loads(request.content or b"{}")
            if body.get("method") == "initialize":
                self.offered = "roots" in body["params"]["capabilities"]
            if body.get("method") == "tools/call" and self.offered:
                await asyncio.Event().wait()
            return await super().__call__(request)

    built, session = await _open(monkeypatch, AskingServer())
    async with asyncio.timeout(30):
        assert (await built.call_tool(session, name="t")).content[0].text == "ok"
    await built.aclose()


def test_a_roots_request_returns_the_empty_authorized_set():
    request = decode('{"jsonrpc":"2.0","id":7,"method":"roots/list"}')[0]
    answer = json.loads(transports._answer(request))
    assert answer == {"jsonrpc": "2.0", "id": 7, "result": {"roots": []}}
