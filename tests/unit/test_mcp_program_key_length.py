"""A program's sealed key is refused when it is too short to be masked."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import pytest
from tests.unit.test_mcp_connections_api import _ENCRYPTION_KEY, FakeStore, _client, _seed

from cloud_agent.mcp import sandbox_servers
from cloud_agent.mcp.models import (
    ConnectionConfig,
    ExecutionLocation,
    LaunchSpec,
    McpConnection,
    Transport,
)
from cloud_agent.mcp.registry import mcp_cipher
from cloud_agent_shared.sandbox_mcp import MAX_SECRET_BYTES

_REFUSAL = (
    "Secret API_KEY must contain at least 8 characters; "
    "a shorter value cannot be masked in the chat's output"
)

_LAUNCH = {
    "command": "npx",
    "args": ["-y", "@scope/search-mcp@1.0.0"],
    "env": {"API_KEY": "secret://API_KEY"},
}

_PROGRAM = {
    "label": "Search",
    "transport": "stdio",
    "location": "sandbox",
    "auth_kind": "none",
    "launch": _LAUNCH,
}


@pytest.fixture(autouse=True)
def _key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", _ENCRYPTION_KEY)


def _message(response: Any) -> str:
    return response.json()["detail"]["error"]["message"]


def _paste(env: dict[str, str]) -> str:
    return json.dumps(
        {
            "mcpServers": {
                "search": {
                    "command": "npx",
                    "args": ["-y", "@scope/search-mcp@1.0.0"],
                    "env": env,
                }
            }
        }
    )


@pytest.mark.parametrize("value", ["1234567", "  abc   "])
def test_a_new_program_with_a_short_key_is_refused(value: str) -> None:
    store = FakeStore()
    with _client(store) as client:
        response = client.post(
            "/v1/agent/mcp/connections", json={**_PROGRAM, "env_secrets": {"API_KEY": value}}
        )

    assert response.status_code == 400, response.text
    assert response.json()["detail"]["error"] == {
        "type": "invalid_request_error",
        "message": _REFUSAL,
    }
    assert not store.connections


@pytest.mark.parametrize(
    "value", ["x" * (MAX_SECRET_BYTES + 1), "\u00e9" * (MAX_SECRET_BYTES // 2 + 1)]
)
def test_a_key_longer_than_the_host_takes_is_refused_at_every_save(value: str) -> None:
    """The host refuses the same length, in bytes, when a chat starts the program."""
    store = FakeStore()
    connection_id = _seed(
        store,
        transport="stdio",
        location="sandbox",
        url=None,
        launch_spec={**_LAUNCH, "mounts": []},
        auth_kind="none",
        auth_config={},
        access_token_ciphertext=None,
    )
    before = dict(store.connections)
    connections = "/v1/agent/mcp/connections"
    imported = {
        "text": _paste({"API_KEY": "${env:API_KEY}"}),
        "save": True,
        "server_secrets": {"search": {"API_KEY": value}},
    }
    edit = {"expected_config_revision": 1, "env_secrets": {"API_KEY": value}}
    with _client(store) as client:
        answers = [
            client.post(connections, json={**_PROGRAM, "env_secrets": {"API_KEY": value}}),
            client.post(f"{connections}/import", json=imported),
            client.patch(f"{connections}/{connection_id}", json=edit),
        ]

    for answer in answers:
        assert answer.status_code == 400, answer.text
        assert "Secret API_KEY must be at most 32768 bytes" in answer.text
        assert value[:64] not in answer.text
    assert store.connections == before


def test_the_longest_key_the_host_takes_is_saved() -> None:
    store = FakeStore()
    key = {"API_KEY": "x" * MAX_SECRET_BYTES}
    with _client(store) as client:
        response = client.post("/v1/agent/mcp/connections", json={**_PROGRAM, "env_secrets": key})
    assert response.status_code == 201, response.text


def test_a_supplied_value_the_launch_does_not_name_is_not_judged() -> None:
    """Only a value that is sealed is a program's key."""
    store = FakeStore()
    with _client(store) as client:
        response = client.post(
            "/v1/agent/mcp/connections",
            json={**_PROGRAM, "env_secrets": {"API_KEY": "12345678", "UNUSED": "x"}},
        )
    assert response.status_code == 201, response.text


def test_an_edit_judges_the_key_it_sets_and_drops_one_inside_the_launch() -> None:
    """A key an edit sets beside the launch is judged; one inside the document is dropped."""
    store = FakeStore()
    connection_id = _seed(
        store,
        transport="stdio",
        location="sandbox",
        url=None,
        launch_spec={**_LAUNCH, "mounts": []},
        auth_kind="none",
        auth_config={},
        access_token_ciphertext=None,
    )
    with _client(store) as client:
        beside = client.patch(
            f"/v1/agent/mcp/connections/{connection_id}",
            json={
                "expected_config_revision": 1,
                "launch": _LAUNCH,
                "env_secrets": {"API_KEY": "abc"},
            },
        )
        inside = client.patch(
            f"/v1/agent/mcp/connections/{connection_id}",
            json={
                "expected_config_revision": 1,
                "launch": {**_LAUNCH, "env_secrets": {"API_KEY": "abc"}},
            },
        )

    assert beside.status_code == 400, beside.text
    assert _message(beside) == _REFUSAL
    assert inside.status_code == 200, inside.text
    assert "env_secrets" not in store.connections[connection_id]["launch_spec"]


def test_a_pasted_short_key_is_refused_in_the_preview_and_at_the_save() -> None:
    store = FakeStore()
    with _client(store) as client:
        preview = client.post(
            "/v1/agent/mcp/connections/import", json={"text": _paste({"API_KEY": "abc"})}
        )
        saved = client.post(
            "/v1/agent/mcp/connections/import",
            json={"text": _paste({"API_KEY": "abc"}), "save": True},
        )

    assert preview.status_code == 200, preview.text
    assert preview.json()["drafts"] == []
    assert preview.json()["rejected"] == [{"name": "search", "reason": _REFUSAL}]
    assert saved.status_code == 200, saved.text
    assert saved.json()["saved"] == []
    assert saved.json()["rejected"] == [{"name": "search", "reason": _REFUSAL}]
    assert not store.connections


def test_a_paste_placed_at_a_removed_location_is_refused_at_the_preview() -> None:
    """A program runs only in the sandbox; no other place is left to judge it for."""
    store = FakeStore()
    body = {"text": _paste({"API_KEY": "abc"}), "locations": {"search": "user-connector"}}
    with _client(store) as client:
        preview = client.post("/v1/agent/mcp/connections/import", json=body)

    assert preview.status_code == 400
    assert "use one of: remote, sandbox" in preview.json()["detail"]["error"]["message"]
    assert not store.connections


def test_a_pasted_eight_character_key_is_previewed_and_saved() -> None:
    store = FakeStore()
    with _client(store) as client:
        preview = client.post(
            "/v1/agent/mcp/connections/import", json={"text": _paste({"API_KEY": "12345678"})}
        )
        saved = client.post(
            "/v1/agent/mcp/connections/import",
            json={"text": _paste({"API_KEY": "12345678"}), "save": True},
        )

    assert preview.status_code == 200, preview.text
    assert [draft["label"] for draft in preview.json()["drafts"]] == ["search"]
    assert preview.json()["rejected"] == []
    assert saved.status_code == 200, saved.text
    (row,) = store.connections.values()
    sealed = row["launch_spec"]["env_secrets"]["API_KEY"]
    assert mcp_cipher(_ENCRYPTION_KEY).decrypt(sealed) == "12345678"


def test_a_short_key_typed_in_for_a_paste_is_refused_at_the_save() -> None:
    """A value the paste left to the owner is judged when it is sealed."""
    text = _paste({"API_KEY": "${env:API_KEY}"})
    store = FakeStore()
    with _client(store) as client:
        preview = client.post("/v1/agent/mcp/connections/import", json={"text": text})
        saved = client.post(
            "/v1/agent/mcp/connections/import",
            json={"text": text, "save": True, "server_secrets": {"search": {"API_KEY": "abc"}}},
        )

    assert preview.status_code == 200, preview.text
    assert [draft["label"] for draft in preview.json()["drafts"]] == ["search"]
    assert saved.status_code == 400, saved.text
    assert _message(saved) == f"search: {_REFUSAL}"
    assert not store.connections


def test_a_short_key_stored_before_the_rule_still_opens_at_the_claim(monkeypatch) -> None:
    """Refused only when saved: a stored program keeps running, unmasked as before."""
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "sandbox-mcp-test-key")
    launch = replace(
        LaunchSpec(
            command="npx", args=("-y", "@scope/search-mcp@1.0.0"), env={"KEY": "secret://KEY"}
        ),
        sealed_env={"KEY": mcp_cipher().encrypt("abc")},
    )
    connection = McpConnection(
        connection_id="7",
        user_id="u",
        label="x",
        config=ConnectionConfig(
            transport=Transport.STDIO, location=ExecutionLocation.SANDBOX, launch=launch
        ),
    )

    server = sandbox_servers.sandbox_mcp_server(connection, "search")

    assert server is not None
    assert server.secret_env == {"KEY": "abc"}
    assert server.secrets() == {}


def test_only_a_sandbox_programs_key_is_judged() -> None:
    assert sandbox_servers.short_key_refusal(ExecutionLocation.SANDBOX, {"API_KEY": "abc"}) == (
        _REFUSAL
    )
    assert sandbox_servers.short_key_refusal(ExecutionLocation.REMOTE, {"K": "a"}) is None
    assert sandbox_servers.short_key_refusal(ExecutionLocation.SANDBOX, {"K": ""}) is None
