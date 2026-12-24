"""Turning one server of a conversation off and on again leaves its permissions as they were."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from tests.unit.test_mcp_connections_api import _OWNER, FakeStore, _client, _seed

_PATH = "/v1/agent/mcp/threads/thread-1/bindings"


#: A connection whose server runs in the sandbox.
_PROGRAM = {
    "transport": "stdio",
    "location": "sandbox",
    "url": None,
    "launch_spec": {"command": "npx", "args": ["-y", "docs-server@1.0.0"]},
    "auth_kind": "none",
    "auth_config": {},
    "access_token_ciphertext": None,
}


class _Chat:
    """A conversation with one server, used through the routes as the web app uses them."""

    def __init__(self, client: Any, store: FakeStore, connection_id: int, *, whole: bool) -> None:
        self._client = client
        self._store = store
        self._id = connection_id
        self._whole = whole

    def lists(self, *names: str) -> None:
        """The server's last discovery."""
        self._store.capabilities[self._id] = {
            "connection_id": self._id,
            "capability_revision": 1,
            "config_revision": 1,
            "protocol_version": "2025-11-25",
            "server_name": "docs",
            "server_version": "1",
            "tools": [{"name": name, "description": "", "input_schema": None} for name in names],
            "resources": [],
            "resource_templates": [],
            "prompts": [],
            "support": {},
            "discovered_at": datetime.now(UTC),
        }

    @property
    def binding(self) -> dict[str, Any]:
        (binding,) = self._client.get(_PATH).json()["bindings"]
        return binding

    def put(self, **body: Any) -> Any:
        entry = {"connection_id": self._id, **body}
        if self._whole:
            return self._client.put(_PATH, json={"bindings": [entry]})
        return self._client.put(f"{_PATH}/{self._id}", json=entry)

    def switch(self, enabled: bool, **changes: Any) -> Any:
        """What both switches of the web app send (``bindingChanges.ts``)."""
        binding = self.binding
        rules = {kind: binding[kind] for kind in ("tools", "resources", "prompts")}
        body = {
            "alias": binding["alias"],
            "enabled": enabled,
            "use_defaults": binding["selection_pending"] or (enabled and not any(rules.values())),
            **rules,
        }
        return self.put(**(body | changes))

    def allowed(self, *names: str) -> set[str]:
        """Which of ``names`` the agent could call, if the server lists them all."""
        binding = self.binding
        if not binding["enabled"]:
            return set()
        otherwise = "allow" if binding["selection_pending"] else "deny"
        return {name for name in names if binding["tools"].get(name, otherwise) != "deny"}


@pytest.fixture(params=["one-server", "whole-selection"])
def open_chat(request: pytest.FixtureRequest) -> Any:
    clients = []

    def start(*listed: str, program: bool = False, **selection: Any) -> _Chat:
        store = FakeStore()
        connection_id = _seed(store, **(_PROGRAM if program else {}))
        store.threads["thread-1"] = {"id": "thread-1", "user_id": _OWNER}
        client = _client(store)
        clients.append(client)
        chat = _Chat(client, store, connection_id, whole=request.param == "whole-selection")
        chat.lists(*listed)
        answer = chat.put(**selection)
        assert answer.status_code == 200, answer.text
        return chat

    yield start
    for client in clients:
        client.close()


_ALL = ("search", "fetch", "new")


def test_a_denied_tool_stays_denied_when_the_only_allowed_one_is_gone(open_chat: Any) -> None:
    chat = open_chat("search", "fetch", tools={"search": "deny", "fetch": "allow"})
    chat.lists("search")
    assert chat.switch(False).status_code == 200
    for _ in range(2):
        refused = chat.switch(True)
        assert refused.status_code == 400, refused.text
        error = refused.json()["detail"]["error"]
        assert error["type"] == "invalid_mcp_selection"
        assert "allow a tool and save, or reset to allow every tool" in error["message"]
    chat.lists(*_ALL)
    assert chat.binding["tools"] == {"search": "deny", "fetch": "deny"}
    assert not chat.allowed(*_ALL)

    # The way out that the refusal names: allow a tool, then use the switch.
    assert chat.switch(False, tools={"search": "deny", "fetch": "allow"}).status_code == 200
    assert chat.switch(True).status_code == 200
    assert chat.allowed(*_ALL) == {"fetch"}


def test_only_dropped_tools_were_allowed(open_chat: Any) -> None:
    chat = open_chat("fetch", tools={"fetch": "allow"})
    chat.lists("other")
    assert chat.switch(False).status_code == 200
    assert chat.switch(True).status_code == 400
    chat.lists(*_ALL)
    assert not chat.binding["enabled"] and not chat.binding["selection_pending"]


def test_a_chat_with_only_denials_is_not_switched_on(open_chat: Any) -> None:
    chat = open_chat("search", tools={"search": "deny"})
    assert chat.binding["enabled"] is False
    assert chat.switch(True).status_code == 400
    assert chat.binding["tools"] == {"search": "deny"}


def test_a_refusal_says_when_the_tools_cannot_be_shown(open_chat: Any) -> None:
    chat = open_chat("search", tools={"search": "deny"})
    chat.lists()
    refused = chat.switch(True)
    assert refused.status_code == 400
    assert "test the connection in Settings" in refused.json()["detail"]["error"]["message"]


def test_allowing_every_tool_but_one_survives(open_chat: Any) -> None:
    chat = open_chat(
        "search", "fetch", use_defaults=True, tools={"search": "deny", "fetch": "allow"}
    )
    chat.lists("other")
    assert chat.switch(False).status_code == 200
    assert chat.switch(True).status_code == 200
    # ``fetch`` was allowed before, as every tool of this chat without a denial is.
    assert chat.allowed(*_ALL) == {"fetch", "new"}


def test_a_server_without_any_choice_starts_with_every_tool(open_chat: Any) -> None:
    chat = open_chat("search", enabled=False)
    assert chat.switch(True).status_code == 200
    assert chat.allowed(*_ALL) == set(_ALL)


def test_a_program_in_the_sandbox_has_no_permissions_to_choose(open_chat: Any) -> None:
    chat = open_chat("search", "fetch", program=True, tools={"fetch": "allow"})
    chat.lists("search")
    assert chat.switch(False).status_code == 200
    assert chat.switch(True).status_code == 200
    # On, and every request that repeats it leaves it on; nothing was added to its rules.
    assert chat.switch(True).status_code == 200
    assert chat.binding["enabled"] is True
    assert chat.binding["selection_pending"] is False
    assert chat.binding["tools"] == {"fetch": "deny"}


@pytest.mark.parametrize("enabled_before", [True, False], ids=["switched-off", "switched-on"])
def test_no_client_widens_a_chat_with_its_switch(open_chat: Any, enabled_before: bool) -> None:
    """A client that asks for every tool with the switch, as the web app once did."""
    chat = open_chat("search", "fetch", tools={"search": "deny", "fetch": "allow"})
    if not enabled_before:
        assert chat.switch(False).status_code == 200
    chat.switch(not enabled_before, use_defaults=True, tools={})
    assert chat.binding["selection_pending"] is False
    assert chat.binding["tools"]["search"] == "deny"
    assert "search" not in chat.allowed(*_ALL) and "new" not in chat.allowed(*_ALL)


def test_a_switch_does_not_lose_a_denial_its_client_did_not_know(open_chat: Any) -> None:
    chat = open_chat("search", use_defaults=True, tools={"search": "deny"})
    assert chat.switch(False, tools={}).status_code == 200
    assert chat.switch(True, tools={}).status_code == 200
    assert chat.allowed(*_ALL) == {"fetch", "new"}
