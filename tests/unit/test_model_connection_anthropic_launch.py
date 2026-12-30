"""Claude Code on an owner's Anthropic Messages connection: their URL, their key, nothing else."""

from __future__ import annotations

import json

import pytest

from cloud_agent.application.models.model_connection_anthropic import messages_url, models_url
from cloud_agent_host.cli_connection import (
    MessagesBaseUrl,
    RuntimeConnectionUnsupportedError,
    RuntimeMCPConfig,
    SubscriptionBaseUrl,
)
from cloud_agent_host.container.chat_sandbox_models import claude_member_config_dir
from cloud_agent_host.loopback.protocol_translator import MAX_QUIET_TRY_S
from cloud_agent_host.native_memories import NATIVE_MEMORY_DIRS
from cloud_agent_host.runtimes import ClaudeCodeRuntime, CodexRuntime, PiRuntime
from cloud_agent_host.runtimes.base import MCP_TOKEN_ENV
from cloud_agent_shared.model_connections import anthropic_base_url
from cloud_agent_shared.subscriptions import CLAUDE_SUBSCRIPTION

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
    argv, other = _prepare("https://api.example.com")

    assert "ENABLE_TOOL_SEARCH" not in anthropic
    assert other["ENABLE_TOOL_SEARCH"] == "false"
    # The task list and the 200K window hold on every connection.
    for env in (anthropic, other):
        assert env["CLAUDE_CODE_ENABLE_TODO_TOOLS"] == "1"
        assert env["CLAUDE_CODE_DISABLE_1M_CONTEXT"] == "1"
    # Effort stays Auto on a connection.
    assert "--effort" not in argv


@pytest.mark.parametrize(
    ("listed", "told", "shown"),
    [
        # The provider lists no size, or one the CLI itself would hardly fit in.
        (None, None, 200_000),
        (4_096, None, 200_000),
        # Too small to compact ahead of the provider's refusal, but still the model's size.
        (64_000, None, 64_000),
        (128_000, "128000", 128_000),
        # As much as the CLI assumes, or more.
        (200_000, None, 200_000),
        (1_000_000, None, 200_000),
    ],
)
def test_claude_code_works_by_the_context_size_the_provider_lists(listed, told, shown):
    runtime = ClaudeCodeRuntime()
    _argv, env = runtime.prepare_live(
        workdir="/workspace",
        model="glm-4.6",
        model_base_url=MessagesBaseUrl("https://api.example.com"),
        credential=_KEY,
        context_length=listed,
    )
    assert env.get("CLAUDE_CODE_MAX_CONTEXT_TOKENS") == told
    assert env.get("CLAUDE_CODE_AUTO_COMPACT_WINDOW") == told

    ended = {
        "type": "result",
        "subtype": "success",
        "result": "ok",
        "modelUsage": {"glm-4.6": {"contextWindow": 200_000}},
    }
    event = runtime.parse_event(json.dumps(ended))
    assert event is not None
    assert event.payload["context_windows"] == {"glm-4.6": shown}


def test_claude_code_waits_longer_than_the_helper_for_a_provider_that_is_still_at_work():
    """Else it asks again, and the owner pays again, after ten minutes of pings."""
    _argv, env = _prepare("https://api.example.com")
    limit = int(env["CLAUDE_STREAM_IDLE_TIMEOUT_MS"])
    assert MAX_QUIET_TRY_S * 1000 < limit <= 1_800_000, "its maximum"
    # Anthropic's own API is left to the CLI's defaults.
    _argv, env = _prepare("https://api.anthropic.com")
    assert "CLAUDE_STREAM_IDLE_TIMEOUT_MS" not in env


def test_every_chat_opens_with_the_same_text_except_on_anthropics_own_api():
    """A provider reuses a prompt it has read only while the text is the same."""
    chats = [claude_member_config_dir(slot, f"thread-{slot}") for slot in (0, 1)]
    launches = [_prepare("https://api.example.com", config_dir=chat) for chat in chats]
    settings = [json.loads(argv[argv.index("--settings") + 1]) for argv, _env in launches]
    # The directory the host reads the notes from, under a path that names no chat.
    assert settings[0]["autoMemoryDirectory"] == NATIVE_MEMORY_DIRS["claude-code"]
    assert settings[0] == settings[1]
    assert [env["CLAUDE_CODE_ATTRIBUTION_HEADER"] for _argv, env in launches] == ["0", "0"]

    argv, env = _prepare("https://api.anthropic.com", config_dir=chats[0])
    assert "CLAUDE_CODE_ATTRIBUTION_HEADER" not in env
    assert "autoMemoryDirectory" not in argv[argv.index("--settings") + 1]


@pytest.mark.parametrize("runtime", [PiRuntime(), CodexRuntime()])
def test_an_openai_runtime_refuses_a_messages_connection(runtime):
    with pytest.raises(RuntimeConnectionUnsupportedError, match="Anthropic Messages"):
        runtime.prepare_live(
            workdir="/workspace",
            model="claude-sonnet-4-5",
            model_base_url=MessagesBaseUrl("https://api.example.com/v1"),
            credential=_KEY,
        )


def test_a_subscription_launch_sets_nothing_that_outranks_the_login() -> None:
    _, env = ClaudeCodeRuntime().prepare_live(
        workdir="/workspace",
        model="opus",
        model_base_url=SubscriptionBaseUrl(CLAUDE_SUBSCRIPTION.origin),
        credential="",
        config_dir="/config",
    )
    assert env["ANTHROPIC_MODEL"] == "opus"
    assert not set(CLAUDE_SUBSCRIPTION.clear_env) & set(env)
