"""Transport sessions a relay holds open to an MCP server."""

from __future__ import annotations

from typing import Any, override

from cloud_agent.ports.mcp import McpConnectionRepository
from cloud_agent.storage.repositories.mcp._common import McpRepositoryBase


class TransportSessionsMixin(McpRepositoryBase, McpConnectionRepository):
    """Open, close and reap transport sessions."""

    @override
    async def open_mcp_transport_session(
        self,
        *,
        handle: str,
        connection_id: int,
        member: str,
        job_id: str | None,
        attempt_id: int | None,
        owner_lease_generation: int,
        protocol_version: str,
        upstream_session_id: str | None,
        config_revision: int,
        authorization_epoch: int,
    ) -> None:
        async with self._pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO agent_mcp_transport_sessions
                    (handle, connection_id, member, job_id, attempt_id,
                     owner_lease_generation, protocol_version, upstream_session_id,
                     config_revision, authorization_epoch)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
                ON CONFLICT (handle) DO UPDATE SET
                    owner_lease_generation = EXCLUDED.owner_lease_generation,
                    protocol_version = EXCLUDED.protocol_version,
                    upstream_session_id = EXCLUDED.upstream_session_id,
                    config_revision = EXCLUDED.config_revision,
                    authorization_epoch = EXCLUDED.authorization_epoch,
                    last_used_at = NOW()
                """,
                handle,
                connection_id,
                member,
                job_id,
                attempt_id,
                owner_lease_generation,
                protocol_version,
                upstream_session_id,
                config_revision,
                authorization_epoch,
            )

    @override
    async def close_mcp_transport_session(self, *, handle: str) -> bool:
        async with self._pool.acquire() as conn:
            deleted = await conn.fetchval(
                "DELETE FROM agent_mcp_transport_sessions WHERE handle = $1 RETURNING handle",
                handle,
            )
        return deleted is not None

    @override
    async def reap_mcp_transport_sessions(
        self, *, connection_id: int, member: str, keep_handle: str
    ) -> list[dict[str, Any]]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """
                DELETE FROM agent_mcp_transport_sessions
                WHERE connection_id = $1 AND member = $2 AND handle <> $3
                RETURNING handle, owner_lease_generation
                """,
                connection_id,
                member,
                keep_handle,
            )
        return [dict(row) for row in rows]
