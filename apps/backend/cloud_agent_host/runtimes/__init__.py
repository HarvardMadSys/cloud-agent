"""Agent CLI dialect adapters, exposed through a stable package API.

Each CLI's knowledge lives in one package: ``adapter`` builds its resident live process
and normalizes its events, ``session`` speaks its live protocol, ``member`` defines its
launch steps, and ``cli`` lists it for ``registry``, which finds the packages by itself.
``http_bridge`` serves OpenCode and Kilo, ``acp`` Grok Build, Muse Code and Antigravity.
Every package here must have a ``cli`` module, or the host does not start. Code that several
CLIs share is therefore in a module of this directory, such as ``context_snapshot``, and not in
a package of its own.

This module exports the dialect layer only. The sessions, ``live``, ``member_launch`` and
the ``member`` and ``cli`` modules build on :mod:`cloud_agent_host.drivers`, which imports this API,
so they are imported by their own module names. Contract fixtures under
``tests/fixtures/agent_runtime_streams/`` pin the observed CLI formats.
"""

from .acp.adapter import GrokRuntime
from .base import (
    EMPTY_RUNTIME_MCP_CONFIG,
    MCP_SERVERS_ENV,
    MCP_TOKEN_ENV,
    MERGED_MCP_SERVER_NAME,
    AgentRuntime,
    ExactBaseUrl,
    MessagesBaseUrl,
    MessagesViaChatUrl,
    ResponsesViaChatUrl,
    RuntimeConnectionUnsupportedError,
    RuntimeEffortUnsupportedError,
    RuntimeMCPConfig,
    RuntimeMCPUnavailableError,
    SubscriptionBaseUrl,
    compat_launch,
    connection_base_url,
    merged_mcp_server,
    meter_launch,
)
from .claude.adapter import ClaudeCodeRuntime
from .codex.adapter import CodexRuntime
from .events import (
    DIFF,
    ERROR,
    LIFECYCLE,
    MAX_INIT_TOOLS,
    MESSAGE,
    RAW,
    RAW_TEXT_CHARS,
    SERVER_FAILED_PREFIX,
    TEXT_LIMITS,
    THINKING,
    TOOL_RESULT,
    TOOL_USE,
    USAGE,
    NormalizedEvent,
    context_payload,
    cut_by_runner,
    cut_once_masked,
    one_of,
    raw_payload,
    sent_whole_chars,
)
from .http_bridge.adapter import KiloRuntime, OpencodeRuntime
from .pi.adapter import PI_MCP_BRIDGE, PiRuntime
from .preview import REPLY_PREVIEW, ReplyPreview
from .registry import get_runtime, meters_direct_plan, registered_runtimes

__all__ = [
    "DIFF",
    "EMPTY_RUNTIME_MCP_CONFIG",
    "ERROR",
    "LIFECYCLE",
    "MAX_INIT_TOOLS",
    "MCP_SERVERS_ENV",
    "MCP_TOKEN_ENV",
    "MERGED_MCP_SERVER_NAME",
    "MESSAGE",
    "PI_MCP_BRIDGE",
    "RAW",
    "RAW_TEXT_CHARS",
    "REPLY_PREVIEW",
    "SERVER_FAILED_PREFIX",
    "TEXT_LIMITS",
    "THINKING",
    "TOOL_RESULT",
    "TOOL_USE",
    "USAGE",
    "AgentRuntime",
    "ClaudeCodeRuntime",
    "CodexRuntime",
    "ExactBaseUrl",
    "GrokRuntime",
    "KiloRuntime",
    "MessagesBaseUrl",
    "MessagesViaChatUrl",
    "NormalizedEvent",
    "OpencodeRuntime",
    "PiRuntime",
    "ReplyPreview",
    "ResponsesViaChatUrl",
    "RuntimeConnectionUnsupportedError",
    "RuntimeEffortUnsupportedError",
    "RuntimeMCPConfig",
    "RuntimeMCPUnavailableError",
    "SubscriptionBaseUrl",
    "compat_launch",
    "connection_base_url",
    "context_payload",
    "cut_by_runner",
    "cut_once_masked",
    "get_runtime",
    "merged_mcp_server",
    "meter_launch",
    "meters_direct_plan",
    "one_of",
    "raw_payload",
    "registered_runtimes",
    "sent_whole_chars",
]
