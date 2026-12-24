"""The one binding check a new session's admission and a selection change share (#803)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError
from tests.unit.test_mcp_connections_api import FakeStore, _client, _seed

from cloud_agent.application.mcp_binding_selection import prepare_bindings
from cloud_agent.domain.errors import Refused
from cloud_agent.schemas.mcp import McpBindingInput

_OWNER = "user-owner"
BOTH = pytest.mark.parametrize("require_usable", [True, False], ids=["admission", "route"])


class _Store:
    """The two reads the check makes, in memory."""

    def __init__(self) -> None:
        self.connections: dict[int, dict[str, Any]] = {}
        self.capabilities: dict[int, dict[str, Any]] = {}

    def add(self, *, tools: tuple[str, ...] | None = ("search",), **overrides: Any) -> int:
        connection_id = len(self.connections) + 1
        self.connections[connection_id] = {
            "id": connection_id,
            "user_id": _OWNER,
            "label": "Docs",
            "template": None,
            "transport": "streamable-http",
            "location": "remote",
            "url": "https://mcp.example.com/mcp",
            "auth_kind": "none",
            "auth_config": {},
            "status": "active",
            "enabled": True,
            "deleted_at": None,
            **overrides,
        }
        if tools is not None:
            self.capabilities[connection_id] = self.capability_row(
                connection_id,
                tools=[{"name": name, "description": "", "input_schema": None} for name in tools],
            )
        return connection_id

    @staticmethod
    def capability_row(connection_id: int, *, tools: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "connection_id": connection_id,
            "capability_revision": 1,
            "config_revision": 1,
            "protocol_version": "2025-11-25",
            "server_name": "docs",
            "server_version": "1",
            "tools": tools,
            "resources": [],
            "resource_templates": [],
            "prompts": [],
            "support": {},
            "discovered_at": datetime.now(UTC),
        }

    async def get_mcp_connection(
        self, *, connection_id: int, user_id: str
    ) -> dict[str, Any] | None:
        row = self.connections.get(connection_id)
        return dict(row) if row is not None and row["user_id"] == user_id else None

    async def get_mcp_capabilities(self, *, connection_id: int) -> dict[str, Any] | None:
        return self.capabilities.get(connection_id)


async def _prepare(
    store: _Store, *entries: dict[str, Any], require_usable: bool, **kwargs: Any
) -> list[dict[str, Any]]:
    return await prepare_bindings(
        store,  # type: ignore[arg-type]
        [McpBindingInput(**entry) for entry in entries],
        user_id=_OWNER,
        require_usable=require_usable,
        **kwargs,
    )


@BOTH
@pytest.mark.parametrize(
    ("entry", "enabled"),
    [
        ({"tools": {"search": "deny"}}, False),
        ({"tools": {}}, False),
        ({"tools": {"search": "confirm"}}, True),
        ({"tools": {"search": "allow"}}, True),
        ({"use_defaults": True}, True),
        ({"tools": {"search": "allow"}, "enabled": False}, False),
    ],
)
async def test_a_binding_is_on_only_when_a_rule_allows_or_defaults_are_asked_for(
    require_usable: bool, entry: dict[str, Any], enabled: bool
) -> None:
    """Rule 1: a selection of nothing but ``deny`` is the server switched off, on both paths."""
    store = _Store()
    connection_id = store.add()
    (stored,) = await _prepare(
        store, {"connection_id": connection_id, **entry}, require_usable=require_usable
    )
    assert stored["enabled"] is enabled
    assert stored["selection_pending"] is bool(entry.get("use_defaults"))


@BOTH
@pytest.mark.parametrize("tools", [None, ("search",)], ids=["undiscovered", "discovered"])
async def test_a_tool_the_server_did_not_list_is_refused(
    require_usable: bool, tools: tuple[str, ...] | None
) -> None:
    """Rule 2: also before the first discovery, since it could grant something after it."""
    store = _Store()
    connection_id = store.add(tools=tools)
    with pytest.raises(Refused) as refused:
        await _prepare(
            store,
            {"connection_id": connection_id, "tools": {"delete_all": "deny"}},
            require_usable=require_usable,
        )
    assert refused.value.kind == "invalid"
    assert "does not offer: delete_all" in refused.value.message


@pytest.mark.parametrize("connected", [True, False], ids=["connection-on", "connection-off"])
@pytest.mark.parametrize("enabled", [True, False], ids=["switched-on", "switched-off"])
async def test_a_switch_works_after_the_server_dropped_a_tool(
    enabled: bool, connected: bool
) -> None:
    """The switch sends the rules the session holds back unchanged."""
    store = _Store()
    connection_id = store.add(tools=("search",), enabled=connected)
    held = {"search": "allow", "fetch": "allow", "delete": "deny"}
    (stored,) = await _prepare(
        store,
        {"connection_id": connection_id, "tools": held, "enabled": enabled},
        require_usable=False,
        held={connection_id: held},
    )
    assert stored["enabled"] is enabled
    # A later tool named ``fetch`` is not allowed by the old rule, and one named ``delete``
    # stays refused, also where a session allows every tool it has no rule for.
    assert stored["rules"] == {"search": {"policy": "allow"}, "delete": {"policy": "deny"}}


@pytest.mark.parametrize("single", [True, False], ids=["one-server", "whole-selection"])
def test_the_routes_know_the_rules_a_conversation_holds(single: bool) -> None:
    """What a conversation reads can be sent back, whatever the server lists by then."""
    store = FakeStore()
    connection_id = _seed(store)
    store.threads["thread-1"] = {"id": "thread-1", "user_id": _OWNER}
    offered = [{"name": n, "description": "", "input_schema": None} for n in ("search", "fetch")]
    store.capabilities[connection_id] = _Store().capability_row(connection_id, tools=offered)
    path = "/v1/agent/mcp/threads/thread-1/bindings"
    with _client(store) as client:
        chosen = {"connection_id": connection_id, "tools": {"search": "allow", "fetch": "allow"}}
        assert client.put(path, json={"bindings": [chosen]}).status_code == 200
        store.capabilities[connection_id]["tools"] = offered[:1]
        (binding,) = client.get(path).json()["bindings"]
        assert binding["tools"] == chosen["tools"]

        switched = {**chosen, "alias": binding["alias"], "enabled": False}
        answer = (
            client.put(f"{path}/{connection_id}", json=switched)
            if single
            else client.put(path, json={"bindings": [switched]})
        )
    assert answer.status_code == 200, answer.text
    (binding,) = answer.json()["bindings"]
    assert binding["enabled"] is False and binding["tools"] == {"search": "allow"}


async def test_a_dropped_tools_rule_can_be_sent_back_but_not_changed() -> None:
    store = _Store()
    connection_id = store.add()
    with pytest.raises(Refused, match="does not offer: fetch"):
        await _prepare(
            store,
            {"connection_id": connection_id, "tools": {"search": "allow", "fetch": "allow"}},
            require_usable=False,
            held={connection_id: {"search": "allow", "fetch": "deny"}},
        )


async def test_switching_on_with_no_allowed_tool_left_says_what_to_do() -> None:
    store = _Store()
    connection_id = store.add()
    held = {"fetch": "allow", "search": "deny"}
    entry = {"connection_id": connection_id, "tools": held}
    with pytest.raises(Refused, match="Choose its tools again"):
        await _prepare(store, entry, require_usable=False, held={connection_id: held})
    (stored,) = await _prepare(
        store, {**entry, "enabled": False}, require_usable=False, held={connection_id: held}
    )
    assert stored["enabled"] is False


async def test_a_switch_keeps_every_rule_while_the_new_address_is_unread() -> None:
    """A new address drops the last discovery, which says nothing about any tool."""
    store = _Store()
    connection_id = store.add(tools=None)
    held = {"search": "allow", "fetch": "deny"}
    (stored,) = await _prepare(
        store,
        {"connection_id": connection_id, "tools": held, "enabled": False},
        require_usable=False,
        held={connection_id: held},
    )
    assert stored["rules"] == {name: {"policy": policy} for name, policy in held.items()}


async def test_a_turned_off_connection_is_checked_against_its_last_discovery() -> None:
    """Resolving skips a turned-off connection's tools; the check still reads them."""
    store = _Store()
    connection_id = store.add(enabled=False)
    (stored,) = await _prepare(
        store,
        {"connection_id": connection_id, "tools": {"search": "allow"}, "enabled": False},
        require_usable=False,
    )
    assert stored["rules"] == {"search": {"policy": "allow"}}


async def test_a_connection_that_cannot_be_used_is_refused_only_when_required() -> None:
    """Rule 3: admission refuses it; a running session keeps it, shown as unavailable."""
    store = _Store()
    connection_id = store.add(enabled=False)
    entry = {"connection_id": connection_id, "use_defaults": True}
    with pytest.raises(Refused) as refused:
        await _prepare(store, entry, require_usable=True)
    assert "cannot be used: This connection is turned off." in refused.value.message
    (stored,) = await _prepare(store, entry, require_usable=False)
    assert stored["connection_id"] == connection_id


@BOTH
async def test_a_connection_the_caller_does_not_have_is_refused(require_usable: bool) -> None:
    store = _Store()
    theirs = store.add(user_id="someone-else")
    with pytest.raises(Refused) as refused:
        await _prepare(store, {"connection_id": theirs}, require_usable=require_usable)
    assert refused.value.message == f"you have no MCP connection with id {theirs}."


@BOTH
async def test_an_unknown_policy_is_refused(require_usable: bool) -> None:
    store = _Store()
    connection_id = store.add()
    with pytest.raises(Refused, match="unknown MCP policy 'maybe'"):
        await _prepare(
            store,
            {"connection_id": connection_id, "tools": {"search": "maybe"}},
            require_usable=require_usable,
        )


@BOTH
async def test_both_paths_give_the_same_default_aliases(require_usable: bool) -> None:
    """One alias rule: the template, and a suffix of the connection's own id on a clash."""
    store = _Store()
    first, second = store.add(template="docs"), store.add(template="docs")
    stored = await _prepare(
        store,
        {"connection_id": first, "use_defaults": True},
        {"connection_id": second, "use_defaults": True},
        require_usable=require_usable,
    )
    assert [row["alias"] for row in stored] == ["docs", f"docs-{second}"]


async def test_an_alias_a_kept_binding_holds_is_not_given_away() -> None:
    store = _Store()
    kept, changed = store.add(template="docs"), store.add(template="docs")
    (stored,) = await _prepare(
        store,
        {"connection_id": changed, "use_defaults": True},
        require_usable=False,
        reserved=[(kept, "docs")],
    )
    assert stored["alias"] == f"docs-{changed}"
    with pytest.raises(Refused, match="used by more than one connection"):
        await _prepare(
            store,
            {"connection_id": changed, "alias": "docs", "use_defaults": True},
            require_usable=False,
            reserved=[(kept, "docs")],
        )


@pytest.mark.parametrize(
    "entry",
    [{"alias": "x" * 41}, {"tool": {"search": "allow"}}],
    ids=["alias-over-40", "unknown-field"],
)
def test_the_request_model_refuses_a_long_alias_and_unknown_fields(entry: dict[str, Any]) -> None:
    """Rule 4: one request model for both paths, with the 40-character alias cap."""
    with pytest.raises(ValidationError):
        McpBindingInput(connection_id=1, **entry)
