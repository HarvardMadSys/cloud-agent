"""A placeholder in a pasted value: what is asked for, and what is stored for the answer."""

from __future__ import annotations

import json
from typing import Any

import pytest
from tests.unit.test_mcp_connections_api import _ENCRYPTION_KEY, FakeStore, _client

from cloud_agent.mcp import config_import
from cloud_agent.mcp.registry import mcp_cipher

_IMPORT = "/v1/agent/mcp/connections/import"


@pytest.fixture(autouse=True)
def _key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", _ENCRYPTION_KEY)


def _program(**env: str) -> dict[str, Any]:
    return {"command": "npx", "args": ["-y", "some-package@1.0.0"], "env": env}


def _remote(**headers: str) -> dict[str, Any]:
    return {"url": "https://x.example/mcp", "headers": headers}


def _read(entry: dict[str, Any], **rest: Any) -> config_import.ImportDraft:
    result = config_import.parse_import(json.dumps({"mcpServers": {"db": entry}, **rest}))
    [draft] = result.drafts
    return draft


@pytest.mark.parametrize(
    ("entry", "name", "inside"),
    [
        (
            _program(DATABASE_URL="postgresql://app:${DB_PASSWORD}@db.example.com/app"),
            "DATABASE_URL",
            "DB_PASSWORD",
        ),
        (_program(DATABASE_URL="postgresql://${U}:${P}@db/app"), "DATABASE_URL", "U, P"),
        (_program(AUTHORIZATION="Bearer ${TOKEN}"), "AUTHORIZATION", "TOKEN"),
        (_remote(Authorization="Bearer team-${TOKEN}"), "Authorization", "TOKEN"),
    ],
    ids=["env", "two-in-one", "env-scheme", "header"],
)
def test_a_placeholder_inside_a_longer_value_asks_for_the_whole_value(
    entry: dict[str, Any], name: str, inside: str
) -> None:
    """What is typed is stored as the whole value, so asking for the part would lose the rest."""
    draft = _read(entry)
    assert [(secret.name, secret.value) for secret in draft.secrets] == [(name, None)]
    assert draft.warnings[0] == (
        f"{name} needs {inside} from you; enter the whole value of {name}, not only that part"
    )


def test_a_whole_header_value_is_stored_without_a_second_scheme() -> None:
    store = FakeStore()
    with _client(store) as client:
        response = client.post(
            _IMPORT,
            json={
                "text": json.dumps(
                    {"mcpServers": {"db": _remote(Authorization="Bearer team-${TOKEN}")}}
                ),
                "save": True,
                "server_secrets": {"db": {"Authorization": "Bearer team-abc"}},
            },
        )
    assert response.status_code == 200, response.text
    (row,) = store.connections.values()
    assert row["auth_config"]["scheme"] == ""
    assert mcp_cipher().decrypt(row["access_token_ciphertext"]) == "Bearer team-abc"


@pytest.mark.parametrize(
    "entry",
    [
        _program(API_KEY="${API_KEY}"),
        _program(API_KEY="$API_KEY"),
        _remote(Authorization="Bearer ${env:API_KEY}"),
        _remote(Authorization="Bearer $API_KEY"),
    ],
    ids=["braces", "bare", "scheme", "scheme-bare"],
)
def test_a_placeholder_that_is_the_value_is_asked_for_by_its_name(entry: dict[str, Any]) -> None:
    draft = _read(entry)
    assert [secret.value for secret in draft.secrets] == [None]
    assert draft.warnings[0] == "API_KEY is read from the environment; provide it here"


def test_a_dollar_sign_inside_a_literal_secret_is_part_of_it() -> None:
    draft = _read(_program(DB_PASSWORD="pa$word1"))
    assert [(secret.name, secret.value) for secret in draft.secrets] == [
        ("DB_PASSWORD", "pa$word1")
    ]
    assert draft.warnings == ()


def test_every_declared_input_of_a_value_is_filled_in() -> None:
    inputs = [{"id": "user", "value": "app"}, {"id": "host", "value": "db.example.com"}]
    draft = _read(_program(TARGET="${input:user}@${input:host}"), inputs=inputs)
    assert draft.launch is not None
    assert draft.launch.env == {"TARGET": "app@db.example.com"}
    assert draft.secrets == ()
