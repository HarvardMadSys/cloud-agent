"""Postgres persistence for MCP connections and selections, one mixin per concern."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.storage.repositories.mcp.capabilities import CapabilitiesMixin
from cloud_agent.storage.repositories.mcp.connections import ConnectionsMixin
from cloud_agent.storage.repositories.mcp.credentials import CredentialsMixin

if TYPE_CHECKING:
    import asyncpg


class PostgresMcpConnectionRepository(
    ConnectionsMixin,
    CredentialsMixin,
    CapabilitiesMixin,
):
    """Per-user connections, and session selections."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Use the control plane pool."""
        self._pool = pool
