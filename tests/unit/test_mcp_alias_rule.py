"""One default-alias rule for every path that binds a connection to a conversation (#803).

A connection with no explicit alias asks for its template when that is a
usable alias, else ``mcp<id>``. When two connections ask for the same name, the
first in the request keeps it and the second is told apart by its own id, the
way job admission has always done it, rather than by a position number.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from tests.unit.test_mcp_connections_api import _OWNER, FakeStore, _client, _seed

from cloud_agent.mcp.binding_aliases import binding_aliases, default_alias


@pytest.mark.parametrize(
    ("row", "alias"),
    [
        ({"id": 3, "template": "github"}, "github"),
        ({"id": 3, "template": " docs "}, "docs"),
        ({"id": 3, "template": None}, "mcp3"),
        ({"id": 3, "template": "not/usable"}, "mcp3"),
    ],
)
def test_the_default_is_the_template_or_the_connection_id(row: dict[str, Any], alias: str) -> None:
    assert default_alias(row) == alias


def _capabilities(store: FakeStore, connection_id: int) -> None:
    store.capabilities[connection_id] = {
        "connection_id": connection_id,
        "capability_revision": 1,
        "config_revision": 1,
        "protocol_version": "2025-11-25",
        "server_name": "wiki",
        "server_version": "1",
        "tools": [{"name": "search", "description": "Find", "input_schema": None}],
        "resources": [],
        "resource_templates": [],
        "prompts": [],
        "support": {},
        "discovered_at": datetime.now(UTC),
    }


@pytest.mark.parametrize("reverse", [False, True], ids=["in-order", "reversed"])
def test_a_second_connection_of_one_template_is_told_apart_by_its_id(reverse: bool) -> None:
    store = FakeStore()
    first = _seed(store, template="docs")
    second = _seed(store, template="docs")
    for connection_id in (first, second):
        _capabilities(store, connection_id)
    store.threads["thread-1"] = {"id": "thread-1", "user_id": _OWNER}
    selected = [first, second][::-1] if reverse else [first, second]

    with _client(store) as client:
        response = client.put(
            "/v1/agent/mcp/threads/thread-1/bindings",
            json={
                "bindings": [
                    {"connection_id": connection_id, "tools": {"search": "allow"}}
                    for connection_id in selected
                ]
            },
        )

    assert response.status_code == 200
    aliases = {row["connection_id"]: row["alias"] for row in store.bindings["thread-1"]}
    expected = binding_aliases(
        [(connection_id, None, "docs") for connection_id in selected],
    )
    assert aliases == dict(zip(selected, expected, strict=True))
    assert aliases[selected[0]] == "docs"
    assert aliases[selected[1]] == f"docs-{selected[1]}"
