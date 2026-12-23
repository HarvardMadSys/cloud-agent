"""The keys only Codex writes for headers and forwarded variables are read, not dropped."""

from __future__ import annotations

import json
from typing import Any

import pytest

from cloud_agent.mcp import config_import
from cloud_agent.mcp.models import AuthKind


def _codex(body: str) -> config_import.ImportResult:
    return config_import.parse_import(f"[mcp_servers.docs]\n{body}", format_hint="toml")


def _draft(body: str) -> config_import.ImportDraft:
    result = _codex(body)
    assert result.rejected == ()
    [draft] = result.drafts
    return draft


def _json(entry: dict[str, Any]) -> config_import.ImportDraft:
    [draft] = config_import.parse_import(json.dumps({"mcpServers": {"docs": entry}})).drafts
    return draft


_URL = 'url = "https://docs.example.com/mcp"\n'


def test_a_bearer_token_variable_is_asked_for_as_the_same_header_in_json_is() -> None:
    draft = _draft(_URL + 'bearer_token_env_var = "DOCS_TOKEN"')
    assert draft.auth_kind is AuthKind.STATIC
    assert (draft.header_auth.header_name, draft.header_auth.scheme) == ("Authorization", "Bearer")
    assert [(secret.name, secret.value) for secret in draft.secrets] == [("Authorization", None)]
    assert (
        draft.summary()
        == _json(
            {
                "url": "https://docs.example.com/mcp",
                "headers": {"Authorization": "Bearer ${DOCS_TOKEN}"},
            }
        ).summary()
    )


def test_a_header_read_from_a_variable_is_asked_for() -> None:
    draft = _draft(_URL + 'env_http_headers = { X-Api-Key = "DOCS_KEY" }')
    assert draft.header_auth.header_name == "X-Api-Key"
    assert [(secret.name, secret.value) for secret in draft.secrets] == [("X-Api-Key", None)]
    assert draft.warnings == ("DOCS_KEY is read from the environment; provide it here",)


def test_a_fixed_header_is_kept() -> None:
    draft = _draft(_URL + 'http_headers = { Authorization = "Bearer abc123" }')
    assert draft.header_auth.scheme == "Bearer"
    assert [(secret.name, secret.value) for secret in draft.secrets] == [
        ("Authorization", "abc123")
    ]


def test_a_header_that_would_be_lost_is_refused_as_in_json() -> None:
    result = _codex(_URL + 'bearer_token_env_var = "T"\nhttp_headers = { X-Region = "us" }')
    assert result.drafts == ()
    [(name, reason)] = result.rejected
    assert name == "docs" and "would lose X-Region" in reason


def test_a_header_given_twice_is_refused() -> None:
    result = _codex(
        _URL + 'bearer_token_env_var = "T"\nhttp_headers = { authorization = "Bearer x" }'
    )
    assert result.rejected == (("docs", "the entry gives the header authorization twice"),)


def test_a_forwarded_variable_is_asked_for() -> None:
    draft = _draft('command = "uvx"\nargs = ["docs-mcp==1.0"]\nenv_vars = ["DOCS_TOKEN"]')
    assert draft.launch is not None
    assert draft.launch.env == {"DOCS_TOKEN": "secret://DOCS_TOKEN"}
    assert [(secret.name, secret.value) for secret in draft.secrets] == [("DOCS_TOKEN", None)]


def test_a_forwarded_variable_the_entry_also_sets_keeps_its_value() -> None:
    draft = _draft(
        'command = "uvx"\nargs = ["docs-mcp==1.0"]\nenv = { REGION = "us" }\nenv_vars = ["REGION"]'
    )
    assert draft.launch is not None and draft.launch.env == {"REGION": "us"}
    assert draft.secrets == ()


@pytest.mark.parametrize(
    "body",
    [
        _URL + 'bearer_token_env_var = "not a name"',
        _URL + "env_http_headers = { X-Api-Key = 3 }",
        'command = "uvx"\nenv_vars = ["A-B"]',
    ],
    ids=["bearer", "header", "env"],
)
def test_a_value_that_cannot_name_a_variable_is_refused(body: str) -> None:
    result = _codex(body)
    assert result.drafts == ()
    [(_, reason)] = result.rejected
    assert "which is not an environment variable" in reason
