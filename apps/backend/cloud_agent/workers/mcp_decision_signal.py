"""Wake a tool call held for its owner's approval when it is decided."""

from __future__ import annotations

from cloud_agent.workers.notifications import KeyedSignal


class McpDecisionSignal(KeyedSignal):
    """Per-call wake-ups for the calls this relay process holds."""

    channel = "agent_mcp_decisions"
