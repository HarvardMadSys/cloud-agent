"""The one binding check a new session's admission and a selection change share (#803)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest
from pydantic import ValidationError
from tests.support.storage import partial_storage

from cloud_agent.application.integrations.mcp_binding_selection import prepare_bindings
from cloud_agent.domain.errors import Refused
from cloud_agent.mcp.registry import binding_from_row
from cloud_agent.schemas.mcp import McpBindingInput

if TYPE_CHECKING:
    from cloud_agent.mcp.models import ThreadBinding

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
            self.capabilities[connection_id] = {
                "connection_id": connection_id,
                "capability_revision": 1,
                "config_revision": 1,
                "protocol_version": "2025-11-25",
                "server_name": "docs",
                "server_version": "1",
                "tools": [
                    {"name": name, "description": "", "input_schema": None} for name in tools
                ],
                "resources": [],
                "resource_templates": [],
                "prompts": [],
                "discovered_at": datetime.now(UTC),
            }
        return connection_id

    async def get_mcp_connection(
        self, *, connection_id: int, user_id: str
    ) -> dict[str, Any] | None:
        row = self.connections.get(connection_id)
        if row is None or row["user_id"] != user_id or row["deleted_at"] is not None:
            return None
        return dict(row)

    async def get_mcp_capabilities(self, *, connection_id: int) -> dict[str, Any] | None:
        return self.capabilities.get(connection_id)


async def _prepare(
    store: _Store, *entries: dict[str, Any], require_usable: bool, **kwargs: Any
) -> list[dict[str, Any]]:
    return await prepare_bindings(
        partial_storage(mcp=store),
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


def _held(connection_id: int, tools: dict[str, str], **overrides: Any) -> dict[int, ThreadBinding]:
    """The binding a session has now."""
    row = {
        "thread_id": "",
        "connection_id": connection_id,
        "rules": {name: {"policy": policy} for name, policy in tools.items()},
        **overrides,
    }
    return {connection_id: binding_from_row(row)}


@pytest.mark.parametrize("connected", [True, False], ids=["connection-on", "connection-off"])
@pytest.mark.parametrize("enabled", [True, False], ids=["switched-on", "switched-off"])
@pytest.mark.parametrize("everything", [True, False], ids=["allows-the-rest", "denies-the-rest"])
async def test_a_switch_works_after_the_server_dropped_a_tool(
    enabled: bool, connected: bool, everything: bool
) -> None:
    """The switch sends the rules the session holds back unchanged."""
    store = _Store()
    connection_id = store.add(tools=("search",), enabled=connected)
    rules = {"search": "allow", "fetch": "allow", "delete": "deny"}
    (stored,) = await _prepare(
        store,
        {
            "connection_id": connection_id,
            "tools": rules,
            "enabled": enabled,
            "use_defaults": everything,
        },
        require_usable=False,
        held=_held(connection_id, rules, enabled=not enabled, selection_pending=everything),
    )
    assert stored["enabled"] is enabled
    # A later tool named ``fetch`` is as any the session never saw: allowed only where every
    # tool without a rule is.
    assert {name: rule["policy"] for name, rule in stored["rules"].items()} == (
        {"search": "allow", "delete": "deny"}
        if everything
        else {"search": "allow", "fetch": "deny", "delete": "deny"}
    )
    assert stored["selection_pending"] is everything


async def test_a_dropped_tools_rule_can_be_sent_back_but_not_changed() -> None:
    store = _Store()
    connection_id = store.add()
    with pytest.raises(Refused, match="does not offer: fetch"):
        await _prepare(
            store,
            {"connection_id": connection_id, "tools": {"search": "allow", "fetch": "allow"}},
            require_usable=False,
            held=_held(connection_id, {"search": "allow", "fetch": "deny"}),
        )


async def test_denying_the_last_tool_turns_the_server_off() -> None:
    """A change of permissions, not of the switch: it is stored, never refused."""
    store = _Store()
    connection_id = store.add()
    (stored,) = await _prepare(
        store,
        {"connection_id": connection_id, "tools": {"search": "deny"}},
        require_usable=False,
        held=_held(connection_id, {"search": "allow"}),
    )
    assert stored["enabled"] is False


async def test_a_switch_keeps_every_rule_while_the_new_address_is_unread() -> None:
    """A new address drops the last discovery, which says nothing about any tool."""
    store = _Store()
    connection_id = store.add(tools=None)
    rules = {"search": "allow", "fetch": "deny"}
    (stored,) = await _prepare(
        store,
        {"connection_id": connection_id, "tools": rules, "enabled": False},
        require_usable=False,
        held=_held(connection_id, rules),
    )
    assert stored["rules"] == {name: {"policy": policy} for name, policy in rules.items()}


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
