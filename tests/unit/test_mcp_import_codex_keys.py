"""The keys only Codex uses for a server's headers and environment, in a pasted ``config.toml``."""

from __future__ import annotations

from cloud_agent.mcp.config_import import ImportDraft, parse_import
from cloud_agent.mcp.models import AuthKind


def _draft(entry: str) -> ImportDraft:
    result = parse_import(f"[mcp_servers.docs]\n{entry}\n")
    assert result.rejected == ()
    [draft] = result.drafts
    return draft


def _asked(draft: ImportDraft) -> list[tuple[str, str, str | None]]:
    return [(secret.target, secret.name, secret.value) for secret in draft.secrets]


def test_a_bearer_token_read_from_the_environment_is_asked_for() -> None:
    draft = _draft('url = "https://docs.example.com/mcp"\nbearer_token_env_var = "DOCS_TOKEN"')

    assert draft.auth_kind is AuthKind.STATIC
    assert (draft.header_auth.header_name, draft.header_auth.scheme) == ("Authorization", "Bearer")
    assert _asked(draft) == [("header", "Authorization", None)]
    assert draft.warnings == ("DOCS_TOKEN is read from the environment; provide it here",)


def test_a_key_written_into_a_fixed_header_is_imported() -> None:
    draft = _draft(
        'url = "https://docs.example.com/mcp"\nhttp_headers = { Authorization = "Bearer abc123" }'
    )

    assert draft.auth_kind is AuthKind.STATIC
    assert _asked(draft) == [("header", "Authorization", "abc123")]


def test_a_fixed_header_that_would_be_lost_refuses_the_server() -> None:
    result = parse_import(
        '[mcp_servers.docs]\nurl = "https://docs.example.com/mcp"\n'
        'bearer_token_env_var = "DOCS_TOKEN"\nhttp_headers = { X-Region = "eu" }\n'
    )

    assert result.drafts == ()
    [(name, reason)] = result.rejected
    assert name == "docs"
    assert "would lose X-Region" in reason


def test_a_header_read_from_the_environment_is_asked_for() -> None:
    draft = _draft(
        'url = "https://docs.example.com/mcp"\nenv_http_headers = { X-Api-Key = "DOCS_KEY" }'
    )

    assert draft.header_auth.header_name == "X-Api-Key"
    assert _asked(draft) == [("header", "X-Api-Key", None)]


def test_variables_forwarded_to_a_program_are_asked_for() -> None:
    draft = _draft(
        'command = "npx"\nenv = { MODE = "fast" }\n'
        'env_vars = ["DOCS_TOKEN", { name = "DOCS_REGION", source = "local" }]'
    )

    assert draft.launch is not None
    assert draft.launch.env["MODE"] == "fast"
    assert _asked(draft) == [("env", "DOCS_TOKEN", None), ("env", "DOCS_REGION", None)]
