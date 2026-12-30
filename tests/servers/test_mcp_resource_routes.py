"""Concrete resource reads retain their connection and template scope."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.servers.test_mcp_relay_host import (
    FakeStore,
    StubHost,
    _auth,
    _binding,
    _rpc,
    _secrets as _secrets,
    _snapshot,
)

from cloud_agent.api.deps import get_storage
from cloud_agent.mcp import runtime as mcp_runtime
from cloud_agent.relays.mcp import relay as mcp_relay

pytestmark = pytest.mark.asyncio
_TEMPLATE = "repo://files/{path}"


@pytest.fixture
def store():
    snapshots = {}
    for connection_id in (7, 8):
        snapshot = _snapshot(connection_id, resources=("repo://notes",))
        snapshot["resource_templates"] = [
            {"name": _TEMPLATE, "input_schema": {"mimeType": "text/plain"}}
        ]
        snapshots[connection_id] = snapshot
    return FakeStore(
        bindings=[
            _binding(index, alias, resource_rules={"repo://notes": "allow", _TEMPLATE: "allow"})
            for index, alias in ((7, "github"), (8, "docs"))
        ],
        snapshots=snapshots,
    )


@pytest.fixture
async def client(store, monkeypatch):
    app = FastAPI()
    app.include_router(mcp_relay.router)
    app.dependency_overrides[get_storage] = lambda: store
    host = StubHost()
    monkeypatch.setattr(mcp_runtime, "_HOST_INSTANCE", host)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as api:
        yield api, host


async def _read(client, uri):
    api, _ = client
    return await api.post("/v1/agent/mcp", json=_rpc("resources/read", uri=uri), headers=_auth())


async def test_duplicate_upstream_uris_remain_separately_addressable(client, store):
    api, host = client
    listed = await api.post("/v1/agent/mcp", json=_rpc("resources/list"), headers=_auth())
    uris = {item["uri"] for item in listed.json()["result"]["resources"]}
    assert uris == {"mcp-resource://7/repo://notes", "mcp-resource://8/repo://notes"}
    store.bindings.reverse()
    for connection_id in (7, 8):
        uri = f"mcp-resource://{connection_id}/repo://notes"
        response = await _read(client, uri)
        assert response.json()["result"]["contents"][0]["uri"] == uri
        assert host.opened[-1]["connection"].connection_id == str(connection_id)
        assert host.read[-1]["uri"] == "repo://notes"
    store.bindings = [row for row in store.bindings if row["connection_id"] == 8]
    response = await _read(client, "mcp-resource://7/repo://notes")
    assert "error" in response.json()
    assert len(host.read) == 2


async def test_listed_template_can_be_expanded_and_read_verbatim(client):
    api, host = client
    listed = await api.post("/v1/agent/mcp", json=_rpc("resources/templates/list"), headers=_auth())
    templates = listed.json()["result"]["resourceTemplates"]
    assert len(templates) == 2
    assert templates[0]["mimeType"] == "text/plain"
    uri = templates[0]["uriTemplate"].replace("{path}", "a%2Fb%252F")
    response = await _read(client, uri)
    assert response.json()["result"]["contents"][0]["uri"] == uri
    assert host.read == [{"uri": "repo://files/a%2Fb%252F"}]


@pytest.mark.parametrize(
    "uri",
    [
        None,
        "repo://notes",
        "mcp-resource://99/repo://notes",
        "mcp-resource://7/repo://files/a/b",
    ],
)
async def test_invalid_or_unbound_resources_never_reach_upstream(client, uri):
    response = await _read(client, uri)
    assert "error" in response.json()
    assert client[1].opened == []


@pytest.mark.parametrize(
    "change", ["deny", "unselected", "disabled", "exact-deny", "template-deny", "ambiguous"]
)
async def test_resource_scopes_are_enforced_before_templates_dispatch(client, store, change):
    rules = store.bindings[0]["resource_rules"]
    if change == "deny":
        rules[_TEMPLATE] = "deny"
    elif change == "unselected":
        del rules[_TEMPLATE]
    elif change == "disabled":
        store.bindings[0]["enabled"] = False
    elif change == "exact-deny":
        store.snapshots[7]["resources"].append({"name": "repo://files/secret"})
        rules["repo://files/secret"] = "deny"
    else:
        other = "repo://files/{+path}"
        store.snapshots[7]["resource_templates"].append({"name": other})
        rules[other] = "deny" if change == "template-deny" else "allow"
    response = await _read(client, "mcp-resource://7/repo://files/secret")
    assert "error" in response.json()
    assert client[1].opened == []


async def test_indeterminate_denied_template_cannot_fall_through_to_an_allow_rule(
    client, store, monkeypatch
):
    from cloud_agent.mcp import resource_template_values

    denied = "repo://files/{a}{b}{a}{b}"
    store.snapshots[7]["resource_templates"].append({"name": denied})
    store.bindings[0]["resource_rules"][denied] = "deny"
    monkeypatch.setattr(resource_template_values, "MAX_MATCH_STEPS", 100)
    response = await _read(client, "mcp-resource://7/repo://files/different")
    assert "too ambiguous" in response.json()["error"]["message"]
    assert client[1].opened == []


async def test_the_templates_of_one_read_share_its_limit(client, store, monkeypatch):
    """The match found first is not used: a template that was not decided may deny it."""
    from cloud_agent.mcp import resource_template_values

    names = [_TEMPLATE, *(f"repo://files/{{name}}{{;part_{part}}}" for part in range(9))]
    store.snapshots[7]["resource_templates"] = [{"name": name} for name in names]
    store.bindings[0]["resource_rules"] = dict.fromkeys(names, "allow")
    monkeypatch.setattr(resource_template_values, "MAX_MATCH_STEPS", 100)
    response = await _read(client, "mcp-resource://7/repo://files/different")
    assert "too ambiguous" in response.json()["error"]["message"]
    assert client[1].opened == []


async def test_a_hundred_templates_that_begin_alike_can_be_read(client, store):
    names = [
        f"app://workspaces/{{workspace}}/kinds/{kind:03d}/items/{{item}}/revisions/{{revision}}/files{{/path*}}{{?format,page}}"
        for kind in range(100)
    ]
    store.snapshots[7]["resource_templates"] = [{"name": name} for name in names]
    store.bindings[0]["resource_rules"] = dict.fromkeys(names, "allow")
    uri = (
        "app://workspaces/Research%20lab/kinds/042/items/7/revisions/3/files/src/main.py?format=md"
    )
    response = await _read(client, f"mcp-resource://7/{uri}")
    assert "result" in response.json()
    assert client[1].read == [{"uri": uri}]


async def test_a_full_listing_of_templates_that_begin_alike_can_be_read(client, store):
    """As many as a discovery stores: the texts between their variables tell them apart."""
    names = [
        f"app://workspaces/{{workspace}}/kinds/{kind:04d}/items/{{item}}/revisions/{{revision}}"
        for kind in range(2000)
    ]
    store.snapshots[7]["resource_templates"] = [{"name": name} for name in names]
    store.bindings[0]["resource_rules"] = dict.fromkeys(names, "allow")
    uri = "app://workspaces/Research%20lab/kinds/1042/items/7/revisions/3"
    response = await _read(client, f"mcp-resource://7/{uri}")
    assert "result" in response.json()
    assert client[1].read == [{"uri": uri}]


async def test_repeated_variable_denial_cannot_fall_through_to_a_broader_template(client, store):
    allowed = "repo://files/{+path}"
    denied = "repo://files/{+part}/{+part}"
    store.snapshots[7]["resource_templates"] = [{"name": allowed}, {"name": denied}]
    store.bindings[0]["resource_rules"] = {allowed: "allow", denied: "deny"}
    response = await _read(client, "mcp-resource://7/repo://files/a/b/a/b")
    assert "error" in response.json()
    assert client[1].opened == []


async def test_unselected_ambiguous_template_does_not_break_an_allowed_read(
    client, store, monkeypatch
):
    from cloud_agent.mcp import resource_template_values

    store.snapshots[7]["resource_templates"].append({"name": "repo://files/{a}{b}{a}{b}"})
    monkeypatch.setattr(resource_template_values, "MAX_MATCH_STEPS", 100)
    response = await _read(client, "mcp-resource://7/repo://files/different")
    assert "result" in response.json()
    assert client[1].read == [{"uri": "repo://files/different"}]
