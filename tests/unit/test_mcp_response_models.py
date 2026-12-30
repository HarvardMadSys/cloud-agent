"""The MCP routes' typed response models describe the payloads the routes sent before them.

Each route's JSON is compared with the form the route built by hand, key order included, so a model
neither adds, drops nor reorders a key.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock

import pytest
from tests.support.services import use_services
from tests.unit.test_mcp_connections_api import _OWNER, FakeStore, _client, _seed

from cloud_agent.api import mcp_connections
from cloud_agent.application.integrations import mcp_connection_inputs as inputs
from cloud_agent.mcp import config_import
from cloud_agent.mcp.package_pins import pin_import


def _same(sent: Any, built: Any) -> None:
    """Equal, with every object's keys in the same order."""
    assert json.dumps(sent) == json.dumps(built)


def _snapshot(connection_id: int) -> dict[str, Any]:
    return {
        "connection_id": connection_id,
        "capability_revision": 1,
        "config_revision": 1,
        "protocol_version": "2025-11-25",
        "server_name": "wiki",
        "server_version": "1",
        "tools": [
            {
                "name": "search",
                "description": "Find",
                "input_schema": {"type": "object", "properties": {"q": {"type": "string"}}},
                "annotations": {"readOnlyHint": True},
            }
        ],
        "resources": [{"name": "page", "description": "A page", "input_schema": None}],
        "resource_templates": [],
        "prompts": [{"name": "summarize", "description": "Summarize"}],
        "discovered_at": datetime.now(UTC),
    }


_CAPABILITIES = [
    {"kind": "tool", "name": "search", "description": "Find"},
    {"kind": "resource", "name": "page", "description": "A page"},
    {"kind": "prompt", "name": "summarize", "description": "Summarize"},
]


@pytest.mark.parametrize("browser_sign_in", [False, True])
def test_templates_are_sent_as_written(monkeypatch, browser_sign_in) -> None:
    """A key a template leaves out stays out; none is sent as ``null``."""
    client_credentials = ("client-id", "client-secret") if browser_sign_in else None
    monkeypatch.setattr(mcp_connections, "_github_browser_client", lambda: client_credentials)
    with _client(FakeStore()) as client:
        response = client.get("/v1/agent/mcp/connections")
    assert response.status_code == 200
    templates = mcp_connections._templates()
    assert {"location", "launch"} <= set().union(*templates)
    assert any("documentation_url" not in template for template in templates)
    _same(response.json()["templates"], templates)


def test_a_connection_is_sent_with_its_enum_values() -> None:
    store = FakeStore()
    _seed(store, status="error", error_kind="needs_authorization")
    with _client(store) as client:
        [sent] = client.get("/v1/agent/mcp/connections").json()["connections"]
    assert {key: sent[key] for key in ("transport", "location", "auth_kind", "status")} == {
        "transport": "streamable-http",
        "location": "remote",
        "auth_kind": "static",
        "status": "error",
    }
    assert sent["error_kind"] == "needs_authorization"


def test_a_listing_takes_its_counts_from_the_database(monkeypatch) -> None:
    """In one query for all connections, and without any server's stored lists."""
    store = FakeStore()
    read, new = _seed(store), _seed(store)
    server = {"server_name": "wiki", "server_version": "1", "protocol_version": "2025-11-25"}
    counts = {"tool_count": 3, "resource_count": 2, "prompt_count": 1}
    summaries = AsyncMock(return_value={read: {**server, **counts}})
    monkeypatch.setattr(store, "get_mcp_capability_summaries", summaries, raising=False)
    full_read = AsyncMock(side_effect=AssertionError("a stored list was read"))
    monkeypatch.setattr(store, "get_mcp_capabilities", full_read)
    with _client(store) as client:
        sent = client.get("/v1/agent/mcp/connections").json()["connections"]
    shown = [{key: view[key] for key in (*server, *counts)} for view in sent]
    assert shown == [{**server, **counts}, {**dict.fromkeys(server), **dict.fromkeys(counts, 0)}]
    summaries.assert_awaited_once_with(connection_ids=[read, new])


def test_a_chat_reads_what_its_servers_offer_at_once(monkeypatch) -> None:
    """In one query for all of them, and without any server's stored lists."""
    store = FakeStore()
    first, second, off = _seed(store), _seed(store), _seed(store, enabled=False)
    store.threads["thread-1"] = {"id": "thread-1", "user_id": _OWNER}
    with _client(store) as client:
        path = "/v1/agent/mcp/threads/thread-1/bindings"
        for connection_id in (first, second, off):
            body = {"connection_id": connection_id, "alias": f"server-{connection_id}"}
            assert client.put(f"{path}/{connection_id}", json=body).status_code == 200
        offers = AsyncMock(
            return_value={first: [{"kind": "tool", "name": "search", "description": None}]}
        )
        monkeypatch.setattr(store, "list_mcp_offers", offers, raising=False)
        full_read = AsyncMock(side_effect=AssertionError("a stored list was read"))
        monkeypatch.setattr(store, "get_mcp_capabilities", full_read)
        sent = client.get(path).json()["bindings"]
    assert {view["connection_id"]: view["capabilities"] for view in sent} == {
        first: [{"kind": "tool", "name": "search", "description": ""}],
        second: [],
        off: [],
    }
    (asked,) = offers.await_args_list
    assert sorted(asked.kwargs["connection_ids"]) == [first, second]


def test_a_chat_without_servers_reads_no_connections(monkeypatch) -> None:
    store = FakeStore()
    store.threads["thread-1"] = {"id": "thread-1", "user_id": _OWNER}
    connections = AsyncMock(return_value=[])
    monkeypatch.setattr(store, "list_mcp_connections", connections)
    with _client(store) as client:
        sent = client.get("/v1/agent/mcp/threads/thread-1/bindings").json()
    assert sent == {"bindings": []}
    connections.assert_not_awaited()


def test_capabilities_keep_the_form_the_selection_dialog_reads() -> None:
    store = FakeStore()
    connection_id = _seed(store)
    store.capabilities[connection_id] = _snapshot(connection_id)
    with _client(store) as client:
        response = client.get(f"/v1/agent/mcp/connections/{connection_id}/capabilities")
    assert response.status_code == 200
    _same(response.json(), _CAPABILITIES)


def test_a_binding_sends_its_policies_and_capabilities_as_stored() -> None:
    store = FakeStore()
    connection_id = _seed(store)
    store.capabilities[connection_id] = _snapshot(connection_id)
    store.threads["thread-1"] = {"id": "thread-1", "user_id": _OWNER}
    with _client(store) as client:
        written = client.put(
            f"/v1/agent/mcp/threads/thread-1/bindings/{connection_id}",
            json={
                "connection_id": connection_id,
                "alias": "docs",
                "tools": {"search": "allow"},
                "resources": {"page": "deny"},
                "prompts": {"summarize": "allow"},
            },
        )
        read = client.get("/v1/agent/mcp/threads/thread-1/bindings")
    assert written.status_code == read.status_code == 200
    assert written.json() == read.json()
    (binding,) = read.json()["bindings"]
    assert list(binding) == [
        "connection_id",
        "connection_label",
        "location",
        "alias",
        "enabled",
        "selection_pending",
        "available",
        "error",
        "capabilities",
        "tools",
        "resources",
        "prompts",
    ]
    assert binding["location"] == "remote"
    assert (binding["tools"], binding["resources"], binding["prompts"]) == (
        {"search": "allow"},
        {"page": "deny"},
        {"summarize": "allow"},
    )
    _same(binding["capabilities"], _CAPABILITIES)


_PASTE = json.dumps(
    {
        "mcpServers": {
            "wiki": {
                "command": "npx",
                "args": ["-y", "@scope/wiki@1.0.0", "/home/me/notes"],
                "env": {"API_KEY": "literal-key"},
            },
            "docs": {
                "url": "https://mcp.example.com/mcp",
                "headers": {"Authorization": "Bearer pasted-token"},
            },
            "broken": "not an object",
        }
    }
)


def test_an_import_preview_is_sent_as_the_drafts_summarize_it() -> None:
    with _client(FakeStore()) as client:
        response = client.post(
            "/v1/agent/mcp/connections/import", json={"text": _PASTE, "save": False}
        )
    assert response.status_code == 200
    result = asyncio.run(pin_import(config_import.parse_import(_PASTE)))
    result = inputs.without_unusable(result, {}, [])
    drafts = [draft.summary() for draft in result.drafts]
    assert {draft["location"] for draft in drafts} == {"remote", "sandbox"}
    assert any(draft["package"] for draft in drafts) and any(draft["secrets"] for draft in drafts)
    _same(
        response.json(),
        {
            "drafts": drafts,
            "saved": [],
            "rejected": [{"name": name, "reason": reason} for name, reason in result.rejected],
        },
    )
    assert response.json()["rejected"]


def test_an_empty_catalog_keeps_its_envelope() -> None:
    with _client(FakeStore()) as client:
        response = client.get("/v1/agent/mcp/catalog")
    assert response.status_code == 200
    _same(
        response.json(),
        {"entries": [], "total": 0, "next_offset": None, "synced_at": None, "stale": True},
    )


def test_catalog_entries_are_served_as_stored() -> None:
    """A stored entry's shape is the release's that synced it, so it passes through untouched."""

    class _Catalog:
        def search(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
            return {
                "entries": [{"website_url": None, "name": "io.example/wiki", "extra": [1]}],
                "total": 1,
                "next_offset": None,
                "synced_at": "2026-12-24T00:00:00+00:00",
                "stale": False,
            }

    with _client(FakeStore()) as client:
        use_services(client.app, mcp_catalog=_Catalog())
        response = client.get("/v1/agent/mcp/catalog")
    assert response.status_code == 200
    _same(response.json(), _Catalog().search())
