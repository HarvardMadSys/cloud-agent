"""Agent CLI dialect adapters, exposed through a stable package API.

Each CLI's knowledge lives in one package: ``adapter`` builds its resident live process
and normalizes its events, ``session`` speaks its live protocol, ``member`` defines its
launch steps, and ``cli`` lists it for ``registry``, which finds the packages by itself.
``http_bridge`` serves OpenCode and Kilo, ``acp`` Grok Build, Muse Code and Antigravity.
Every package here must have a ``cli`` module, or the host does not start. Code that several
CLIs share is therefore in a module of this directory, such as ``context_snapshot``, and not in
a package of its own.

This module exports the dialect layer only. The sessions, ``live``, ``member_launch`` and
the ``member`` and ``cli`` modules build on :mod:`cloud_agent_host.drivers` and on this API, so they
are imported by their own module names. Contract fixtures under
``tests/fixtures/agent_runtime_streams/`` pin the observed CLI formats.
"""

from .acp.adapter import GrokRuntime
from .base import (
    MCP_SERVERS_ENV,
    MCP_TOKEN_ENV,
    MERGED_MCP_SERVER_NAME,
    AgentRuntime,
    RuntimeEffortUnsupportedError,
    RuntimeMCPUnavailableError,
    merged_mcp_server,
)
from .claude.adapter import ClaudeCodeRuntime
from .codex.adapter import CodexRuntime
from .http_bridge.adapter import KiloRuntime, OpencodeRuntime
from .pi.adapter import PI_MCP_BRIDGE, PiRuntime
from .registry import get_runtime, meters_direct_plan, registered_runtimes

__all__ = [
    "MCP_SERVERS_ENV",
    "MCP_TOKEN_ENV",
    "MERGED_MCP_SERVER_NAME",
    "PI_MCP_BRIDGE",
    "AgentRuntime",
    "ClaudeCodeRuntime",
    "CodexRuntime",
    "GrokRuntime",
    "KiloRuntime",
    "OpencodeRuntime",
    "PiRuntime",
    "RuntimeEffortUnsupportedError",
    "RuntimeMCPUnavailableError",
    "get_runtime",
    "merged_mcp_server",
    "meters_direct_plan",
    "registered_runtimes",
]
