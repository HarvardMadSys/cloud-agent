"""Claude Code on an owner's Anthropic Messages connection: their URL, their key, nothing else.

The CLI's SDK appends ``/v1/messages`` to ``ANTHROPIC_BASE_URL`` (observed
against the CLI: ``/v1/messages?beta=true``, with ``x-api-key`` and
``anthropic-version: 2023-06-01``), so one trailing ``/v1`` is dropped and any
other path is kept. The check posts to the same URL. The key reaches the CLI
only through its environment, never an argument, and never under an OpenAI
name; an OpenAI-style adapter refuses a Messages connection outright.
"""

from __future__ import annotations

import pytest

from cloud_agent.application.model_connection_anthropic import messages_url, models_url
from cloud_agent_host.runtimes import (
    ClaudeCodeRuntime,
    CodexRuntime,
    MessagesBaseUrl,
    PiRuntime,
    RuntimeConnectionUnsupportedError,
    RuntimeMCPConfig,
)
from cloud_agent_host.runtimes.base import MCP_TOKEN_ENV
from cloud_agent_shared.model_connections import anthropic_base_url

_KEY = "sk-ant-owner-fixture-0123456789"

#: Base URL as typed -> ANTHROPIC_BASE_URL -> where the CLI posts.
_SHAPES = [
    ("https://api.example.com/v1", "https://api.example.com"),
    ("https://gateway.example/anthropic/v1", "https://gateway.example/anthropic"),
    # Only a final ``/v1`` segment is the SDK's; ``/v1beta`` or an inner one is the provider's.
    ("https://gateway.example/v1beta", "https://gateway.example/v1beta"),
    ("https://gateway.example/v1/anthropic", "https://gateway.example/v1/anthropic"),
]


def _prepare(base: str, **extra: object) -> tuple[list[str], dict[str, str]]:
    return ClaudeCodeRuntime().prepare_live(
        workdir="/workspace",
        model="claude-sonnet-4-5",
        model_base_url=MessagesBaseUrl(base),
        credential=_KEY,
        **extra,  # type: ignore[arg-type]
    )


@pytest.mark.parametrize(("base", "expected"), _SHAPES)
def test_the_cli_and_the_check_reach_the_same_messages_endpoint(base, expected):
    _argv, env = _prepare(base)
    assert env["ANTHROPIC_BASE_URL"] == expected == anthropic_base_url(base)
    # The SDK's own join, which the CLI was observed to make.
    assert messages_url(base) == f"{env['ANTHROPIC_BASE_URL']}/v1/messages?beta=true"
    assert models_url(base) == f"{expected}/v1/models"


def test_the_owner_key_and_model_reach_only_the_environment():
    argv, env = _prepare(
        "https://api.example.com/v1",
        mcp_config=RuntimeMCPConfig(
            server_ids=("notion",), base_url="http://mcp.local:9", credential="mcp-token"
        ),
    )
    assert env["ANTHROPIC_API_KEY"] == _KEY
    assert env["ANTHROPIC_MODEL"] == env["CLAUDE_CODE_SUBAGENT_MODEL"] == "claude-sonnet-4-5"
    assert all(_KEY not in arg for arg in argv)
    # The bearer spelling is never set, and no OpenAI name carries the key.
    assert "ANTHROPIC_AUTH_TOKEN" not in env
    assert not any(name.startswith("OPENAI_") for name in env)
    # The MCP relay keeps its own scoped token, apart from the inference key.
    assert env[MCP_TOKEN_ENV] == "mcp-token"
    assert "mcp.local" in " ".join(argv) and "api.example.com" not in " ".join(argv)


def test_anthropics_own_api_keeps_the_clis_tool_search():
    """There the CLI searched its tools before 2.1.337 too; behind any other host it did not."""
    _argv, anthropic = _prepare("https://api.anthropic.com")
    _argv, other = _prepare("https://api.example.com")

    assert "ENABLE_TOOL_SEARCH" not in anthropic
    assert other["ENABLE_TOOL_SEARCH"] == "false"
    # The task list and the 200K window hold on every connection.
    for env in (anthropic, other):
        assert env["CLAUDE_CODE_ENABLE_TODO_TOOLS"] == "1"
        assert env["CLAUDE_CODE_DISABLE_1M_CONTEXT"] == "1"


def test_effort_stays_auto_on_a_connection():
    argv, _env = _prepare("https://api.example.com")
    assert "--effort" not in argv


def test_a_plain_address_is_normalized_for_claude_code():
    _argv, env = ClaudeCodeRuntime().prepare_live(
        workdir="/workspace",
        model="glm-5.1",
        model_base_url="http://relay.local:8080/v1",
        credential="grant",
    )
    assert env["ANTHROPIC_BASE_URL"] == "http://relay.local:8080"
    assert env["ANTHROPIC_API_KEY"] == "grant"


@pytest.mark.parametrize("runtime", [PiRuntime(), CodexRuntime()])
def test_an_openai_runtime_refuses_a_messages_connection(runtime):
    with pytest.raises(RuntimeConnectionUnsupportedError, match="Anthropic Messages"):
        runtime.prepare_live(
            workdir="/workspace",
            model="claude-sonnet-4-5",
            model_base_url=MessagesBaseUrl("https://api.example.com/v1"),
            credential=_KEY,
        )
