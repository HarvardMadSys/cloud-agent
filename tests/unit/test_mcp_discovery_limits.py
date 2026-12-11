"""A server's catalogue is bounded in what discovery reads, keeps and waits for.

Discovery runs on an owner's request, its result is stored, and the relay
reloads that result with every message it routes to the server. So a catalogue
past a bound is refused rather than kept, an entry nothing could call is
dropped before it counts, and the whole discovery has one deadline.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import pytest
from tests.unit.test_mcp_host_sessions_and_results import Transport
from tests.unit.test_mcp_protocol_and_authorization import _connection

from cloud_agent.mcp import host, jsonrpc, protocol

if TYPE_CHECKING:
    from cloud_agent.mcp.models import CapabilitySnapshot

pytestmark = pytest.mark.asyncio


class Pages:
    """A transport that answers each list method from a list of pages, in order."""

    def __init__(self, pages: dict[str, list[dict[str, object]]]) -> None:
        self._pages = pages
        self.calls: list[tuple[str, dict[str, object] | None]] = []

    async def request(self, method: str, params: dict | None = None) -> object:
        self.calls.append((method, params))
        pages = self._pages.get(method)
        if pages is None:
            raise jsonrpc.JsonRpcError(jsonrpc.METHOD_NOT_FOUND, f"no {method}")
        index = int(str((params or {}).get("cursor") or "0"))
        page = dict(pages[index])
        if index + 1 < len(pages):
            page["nextCursor"] = str(index + 1)
        return page

    async def notify(self, method: str, params: dict | None = None) -> None:
        self.calls.append((method, params))


async def discover(pages: dict[str, list[dict[str, object]]]) -> CapabilitySnapshot:
    """Discover every surface ``pages`` answers for."""
    surfaces = {
        protocol.TOOLS_LIST: "tools",
        protocol.RESOURCES_LIST: "resources",
        protocol.PROMPTS_LIST: "prompts",
    }
    return await protocol.discover(
        Pages(pages),
        protocol.Handshake(
            protocol_version="2025-11-25",
            capabilities={surfaces[method]: {} for method in pages if method in surfaces},
        ),
        connection_id="7",
        config_revision=1,
        capability_revision=1,
    )


def tools(count: int, *, start: int = 0) -> list[dict[str, object]]:
    return [{"name": f"tool-{index}"} for index in range(start, start + count)]


async def test_a_surface_may_list_up_to_its_bound_and_no_further() -> None:
    limit = protocol.MAX_SURFACE_ITEMS
    half = limit // 2
    snapshot = await discover(
        {protocol.TOOLS_LIST: [{"tools": tools(half)}, {"tools": tools(limit - half, start=half)}]}
    )
    assert len(snapshot.tools) == limit

    over = [{"tools": tools(half)}, {"tools": tools(limit - half + 1, start=half)}]
    with pytest.raises(protocol.ProtocolError, match=f"more than {limit:,} entries on tools/list"):
        await discover({protocol.TOOLS_LIST: over})


async def test_paging_stops_at_the_first_page_past_a_bound() -> None:
    limit = protocol.MAX_SURFACE_ITEMS
    transport = Pages(
        {
            protocol.TOOLS_LIST: [
                {"tools": tools(limit + 1)},
                *({"tools": tools(1, start=limit + 2 + page)} for page in range(5)),
            ]
        }
    )
    with pytest.raises(protocol.ProtocolError):
        await protocol.discover(
            transport,
            protocol.Handshake(protocol_version="2025-11-25", capabilities={"tools": {}}),
            connection_id="7",
            config_revision=1,
            capability_revision=1,
        )
    assert transport.calls == [(protocol.TOOLS_LIST, None)]


async def test_the_surfaces_share_one_bound_on_the_whole_catalogue() -> None:
    per_surface = protocol.MAX_SURFACE_ITEMS
    remaining = protocol.MAX_CATALOGUE_ITEMS - per_surface
    assert 0 < remaining <= per_surface
    resources = [{"uri": f"file:///{index}"} for index in range(remaining)]
    within = await discover(
        {
            protocol.TOOLS_LIST: [{"tools": tools(per_surface)}],
            protocol.RESOURCES_LIST: [{"resources": resources}],
        }
    )
    assert len(within.tools) + len(within.resources) == protocol.MAX_CATALOGUE_ITEMS

    with pytest.raises(protocol.ProtocolError, match="in all"):
        await discover(
            {
                protocol.TOOLS_LIST: [{"tools": tools(per_surface)}],
                protocol.RESOURCES_LIST: [{"resources": resources}],
                protocol.PROMPTS_LIST: [{"prompts": [{"name": "one-too-many"}]}],
            }
        )


async def test_what_is_kept_is_bounded_in_bytes() -> None:
    half = protocol.MAX_CATALOGUE_BYTES // 2
    described = [{"name": f"tool-{index}", "description": "x" * half} for index in range(2)]
    with pytest.raises(protocol.ProtocolError, match="larger than 4 MiB"):
        await discover({protocol.TOOLS_LIST: [{"tools": described}]})

    within = await discover({protocol.TOOLS_LIST: [{"tools": described[:1]}]})
    assert [tool.name for tool in within.tools] == ["tool-0"]


async def test_what_is_read_is_bounded_even_when_nothing_is_kept() -> None:
    """Entries that are dropped were still decoded, so they count toward the read bound."""
    page = {"tools": [{"description": "x" * (protocol.MAX_DISCOVERY_READ_BYTES // 4)}]}
    transport = Pages({protocol.TOOLS_LIST: [page] * 8})
    with pytest.raises(protocol.ProtocolError, match="sent more than 16 MiB"):
        await protocol.discover(
            transport,
            protocol.Handshake(protocol_version="2025-11-25", capabilities={"tools": {}}),
            connection_id="7",
            config_revision=1,
            capability_revision=1,
        )
    assert len(transport.calls) == 4


async def test_entries_without_a_usable_name_are_dropped_before_they_count() -> None:
    nameless: list[dict[str, object]] = [{}, {"name": ""}, {"name": 7}, {"description": "x"}]
    limit = protocol.MAX_SURFACE_ITEMS
    snapshot = await discover(
        {
            protocol.TOOLS_LIST: [{"tools": nameless * limit}, {"tools": tools(limit)}],
            protocol.RESOURCES_LIST: [
                {"resources": [{}, {"uri": ""}, {"name": "no uri"}, {"uri": "file:///kept"}]}
            ],
            protocol.RESOURCES_TEMPLATES_LIST: [
                {"resourceTemplates": [{"name": "no template"}, {"uriTemplate": "file:///{p}"}]}
            ],
            protocol.PROMPTS_LIST: [{"prompts": [{"description": "no name"}, {"name": "kept"}]}],
        }
    )
    assert len(snapshot.tools) == limit
    assert all(tool.name for tool in snapshot.tools)
    assert [item.name for item in snapshot.resources] == ["file:///kept"]
    assert [item.name for item in snapshot.resource_templates] == ["file:///{p}"]
    assert [item.name for item in snapshot.prompts] == ["kept"]


async def test_discovery_has_one_deadline_and_does_not_keep_its_session(monkeypatch) -> None:
    monkeypatch.setattr(host, "DISCOVERY_TIMEOUT_S", 0.05)
    built = host.McpHost()
    transport = Transport()
    transport.release.clear()
    monkeypatch.setattr(
        built,
        "_connect",
        AsyncMock(
            return_value=(
                transport,
                protocol.Handshake(protocol_version="2025-11-25", capabilities={"tools": {}}),
            )
        ),
    )
    key = host.SessionKey(connection_id="7", member="diagnostic")
    try:
        with pytest.raises(host.HostError, match="did not finish listing") as raised:
            await asyncio.wait_for(
                built.discover(_connection(), secret=None, key=key, capability_revision=2),
                timeout=5,
            )
        assert raised.value.kind == "unreachable"
        assert transport.closed
        assert built.session(key) is None
    finally:
        await built.aclose()
