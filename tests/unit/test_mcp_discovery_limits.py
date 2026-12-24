"""A server's catalogue is bounded in what discovery reads, keeps and waits for."""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import httpx
import pytest
from tests.unit.test_mcp_host_sessions_and_results import Transport
from tests.unit.test_mcp_protocol_and_authorization import _connection

from cloud_agent.mcp import host, jsonrpc, protocol
from cloud_agent.mcp.models import ConnectionConfig, ExecutionLocation, Transport as Kind
from cloud_agent.mcp.net_policy import EgressPolicy
from cloud_agent.mcp.transports import connect_streamable

if TYPE_CHECKING:
    from collections.abc import Iterator

    from cloud_agent.mcp.models import CapabilitySnapshot

pytestmark = pytest.mark.asyncio


class Pages:
    """A transport that answers each list method from a list of pages, in order."""

    def __init__(self, pages: dict[str, list[dict[str, object]]]) -> None:
        self._pages = pages
        self.calls: list[tuple[str, dict[str, object] | None]] = []

    async def request(
        self, method: str, params: dict | None = None, *, input_schema=None
    ) -> object:
        self.calls.append((method, params))
        pages = self._pages.get(method)
        if pages is None:
            raise jsonrpc.JsonRpcError(jsonrpc.METHOD_NOT_FOUND, f"no {method}")
        index = int(str((params or {}).get("cursor") or "0"))
        page = dict(pages[index])
        if index + 1 < len(pages):
            page["nextCursor"] = str(index + 1)
        return page

    async def notify(self, method: str) -> None:
        self.calls.append((method, None))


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


async def test_what_is_kept_is_bounded_in_values_across_pages() -> None:
    schema = {"enum": [0] * (protocol.MAX_CATALOGUE_VALUES // 2)}
    described = [{"name": f"tool-{index}", "inputSchema": schema} for index in range(2)]
    pages = [{"tools": [tool]} for tool in described]
    with pytest.raises(protocol.ProtocolError, match="more than 250,000 JSON values"):
        await discover({protocol.TOOLS_LIST: pages})

    within = await discover({protocol.TOOLS_LIST: pages[:1]})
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


class Listing:
    """A server that lists nothing, page after page, each time after a notification of ``note`` bytes."""

    def __init__(self, *, note: int = 0, over: str = "") -> None:
        self._note = note
        #: The method answered with more values than one message may hold.
        self._over = over
        self.asked: list[str] = []

    def _messages(self, body: dict[str, object]) -> Iterator[object]:
        yield {"jsonrpc": "2.0", "method": "notifications/message", "params": "x" * self._note}
        method = str(body["method"])
        self.asked.append(method)
        key = {"resources/templates/list": "resourceTemplates"}.get(method, method.split("/")[0])
        result: dict[str, object] = {key: [], "content": [{"type": "text", "text": "ok"}]}
        if method == protocol.SERVER_DISCOVER:
            result = {"capabilities": {"tools": {}, "resources": {}}}
        elif method == protocol.TOOLS_LIST and not self._over:
            result["nextCursor"] = str(len(self.asked))
        elif method == self._over:
            result[key] = [0] * jsonrpc.MAX_MESSAGE_VALUES
        yield {"jsonrpc": "2.0", "id": body["id"], "result": result}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        frames = (json.dumps(message) for message in self._messages(json.loads(request.content)))
        return httpx.Response(
            200,
            content="".join(f"data: {frame}\n\n" for frame in frames),
            headers={"content-type": "text/event-stream"},
        )

    def reached_by(self, monkeypatch: pytest.MonkeyPatch) -> host.McpHost:
        """A host whose connections reach this server through the real transport."""

        async def connect(config: object) -> object:
            client = httpx.AsyncClient(transport=httpx.MockTransport(self))
            return await connect_streamable(config, client=client)

        monkeypatch.setattr(host, "connect_streamable", connect)
        return host.McpHost(policy=EgressPolicy(allow_private=True))


_LOCAL = _connection(
    config=ConnectionConfig(
        Kind.STREAMABLE_HTTP, ExecutionLocation.REMOTE, url="https://127.0.0.1:9/mcp"
    )
)


async def test_all_that_a_server_sends_counts_toward_what_a_discovery_reads(monkeypatch) -> None:
    """A notification is decoded like a result, so it is charged like one, as it arrives."""
    server = Listing(note=300 * 1024)
    monkeypatch.setattr(protocol, "MAX_DISCOVERY_READ_BYTES", 1024 * 1024)
    built = server.reached_by(monkeypatch)
    key = host.SessionKey(connection_id="7", member="diagnostic")
    with pytest.raises(host.HostError, match="sent more than 1 MiB") as raised:
        await built.discover(_LOCAL, secret=None, key=key, capability_revision=2)
    assert raised.value.kind == "protocol_incompatible"
    assert server.asked == ["server/discover", "tools/list", "tools/list", "tools/list"]

    session = await built.open(_LOCAL, secret=None, key=key)
    for _ in range(5):
        # A session lasts as long as its chat, so its calls are bounded one by one.
        assert (await built.call_tool(session, name="t")).content[0].text == "ok"
    await built.aclose()


async def test_a_page_of_too_many_values_is_refused_and_not_left_out(monkeypatch) -> None:
    """The templates are optional, but a list that is there is not dropped without a word."""
    built = Listing(over=protocol.RESOURCES_TEMPLATES_LIST).reached_by(monkeypatch)
    key = host.SessionKey(connection_id="7", member="diagnostic")
    with pytest.raises(host.HostError, match="more than 250,000 JSON values"):
        await built.discover(_LOCAL, secret=None, key=key, capability_revision=2)
    await built.aclose()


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
