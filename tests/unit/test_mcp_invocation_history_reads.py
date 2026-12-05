"""One page of MCP call history reads each connection once, not once per call.

The MCP pane reads a conversation's history again on every MCP push, and a
page holds up to a hundred calls, mostly to the same few servers. The page
already read each catalogue and each conversation once; the connection that
names a row's server was still read for every row. These pin the count, the
scope of that read, and that the page shows what each row shows rendered alone.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock

from tests.support.storage import OneFake
from tests.unit.test_mcp_connections_api import _OWNER, FakeStore, _client, _seed

from cloud_agent.api import mcp_invocations

_PAGE = {"job_id": "job-1"}


def _history(store: FakeStore, connections: list[int], rows: int) -> None:
    """Seed ``rows`` calls in one conversation, spread over ``connections``, each catalogued."""
    now = datetime.now(UTC)
    for index, connection_id in enumerate(connections):
        if connection_id in store.connections:
            store.connections[connection_id]["label"] = f"Server {index}"
        store.capabilities[connection_id] = {
            "connection_id": connection_id,
            "capability_revision": 3,
            "tools": [
                {
                    "name": f"tool_{tool}",
                    "description": f"Tool {tool} of server {index}.",
                    "annotations": {"title": f"Tool {tool}"},
                }
                for tool in range(5)
            ],
            "resources": [],
            "resource_templates": [],
            "prompts": [],
        }
    for invocation_id in range(1, rows + 1):
        store.invocations[invocation_id] = {
            "id": invocation_id,
            "job_id": "job-1",
            "thread_id": "thread-1",
            "connection_id": connections[invocation_id % len(connections)],
            "capability_name": f"tool_{invocation_id % 5}",
            "capability_kind": "tool",
            "capability_revision": 3,
            "status": "pending" if invocation_id % 2 else "completed",
            "arguments_digest": f"digest-{invocation_id}",
            "arguments_ciphertext": None,
            "created_at": now - timedelta(minutes=rows - invocation_id),
            "expires_at": now + timedelta(hours=1),
            "decided_at": None,
            "result_summary": None,
        }
    store.threads["thread-1"] = {"user_id": _OWNER, "title": "Repair the integration"}


def _counting(store: FakeStore) -> AsyncMock:
    """Count the connection reads ``store`` answers."""
    reads = AsyncMock(wraps=store.get_mcp_connection)
    store.get_mcp_connection = reads  # type: ignore[method-assign]
    return reads


def test_a_page_of_fifty_calls_over_three_connections_reads_three_connections() -> None:
    store = FakeStore()
    connections = [_seed(store) for _ in range(3)]
    _history(store, connections, rows=50)
    reads = _counting(store)

    with _client(store) as client:
        response = client.get("/v1/agent/mcp/invocations", params=_PAGE)

    assert response.status_code == 200
    views = response.json()["invocations"]
    assert len(views) == 50
    assert reads.await_count == 3
    # The same read as before, by id alone: caching it per page neither adds
    # nor drops a scope.
    called = [call.kwargs for call in reads.await_args_list]
    assert sorted(called, key=lambda kwargs: kwargs["connection_id"]) == [
        {"connection_id": connection_id} for connection_id in connections
    ]
    assert {view["connection_id"]: view["connection_label"] for view in views} == {
        connections[0]: "Server 0",
        connections[1]: "Server 1",
        connections[2]: "Server 2",
    }


def test_a_connection_that_is_gone_is_read_once_and_labels_nothing() -> None:
    store = FakeStore()
    connections = [_seed(store) for _ in range(2)]
    _history(store, connections, rows=10)
    del store.connections[connections[1]]
    reads = _counting(store)

    with _client(store) as client:
        views = client.get("/v1/agent/mcp/invocations", params=_PAGE).json()["invocations"]

    assert reads.await_count == 2
    assert {
        view["connection_label"] for view in views if view["connection_id"] == connections[1]
    } == {None}


def test_the_page_shows_what_each_call_shows_rendered_alone() -> None:
    """Shared reads change how often the store is asked, never what a view says."""
    store = FakeStore()
    connections = [_seed(store) for _ in range(3)]
    _history(store, connections, rows=50)
    del store.capabilities[connections[2]]

    with _client(store) as client:
        page = client.get("/v1/agent/mcp/invocations", params=_PAGE).json()["invocations"]

    async def alone() -> list[dict[str, Any]]:
        rows = sorted(store.invocations.values(), key=lambda row: row["id"], reverse=True)
        return [
            (await mcp_invocations._invocation_view(OneFake(store), row, _OWNER)).model_dump(
                mode="json"
            )
            for row in rows
        ]

    assert page == asyncio.run(alone())


def test_each_page_reads_its_connections_again() -> None:
    """Nothing outlives the request: a renamed server shows on the next page."""
    store = FakeStore()
    connections = [_seed(store) for _ in range(3)]
    _history(store, connections, rows=50)
    reads = _counting(store)

    with _client(store) as client:
        client.get("/v1/agent/mcp/invocations", params=_PAGE)
        store.connections[connections[0]]["label"] = "Renamed"
        views = client.get("/v1/agent/mcp/invocations", params=_PAGE).json()["invocations"]

    assert reads.await_count == 6
    assert {
        view["connection_label"] for view in views if view["connection_id"] == connections[0]
    } == {"Renamed"}
