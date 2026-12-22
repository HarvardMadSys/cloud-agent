"""A user's MCP connections: create, read, update and disconnect."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, override

from cloud_agent.ports.mcp import McpConnectionRepository
from cloud_agent.storage.repositories.mcp._common import McpRepositoryBase

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    import asyncpg


class ConnectionsMixin(McpRepositoryBase, McpConnectionRepository):
    """Create, read, change and disconnect connections."""

    @override
    async def list_mcp_connections(self, *, user_id: str) -> list[dict[str, Any]]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"""
                SELECT {self._MCP_CONNECTION_COLUMNS}
                FROM agent_mcp_connections
                WHERE user_id = $1 AND deleted_at IS NULL
                ORDER BY label, id
                """,
                user_id,
            )
        return [self._mcp_connection(row) for row in rows]

    @override
    async def get_mcp_connection(
        self, *, connection_id: int, user_id: str | None = None
    ) -> dict[str, Any] | None:
        async with self._pool.acquire() as conn:
            if user_id is None:
                row = await conn.fetchrow(
                    f"SELECT {self._MCP_CONNECTION_COLUMNS} FROM agent_mcp_connections WHERE id = $1",
                    connection_id,
                )
            else:
                row = await conn.fetchrow(
                    f"SELECT {self._MCP_CONNECTION_COLUMNS} FROM agent_mcp_connections "
                    "WHERE id = $1 AND user_id = $2",
                    connection_id,
                    user_id,
                )
        return self._mcp_connection(row) if row is not None else None

    @override
    async def create_mcp_connection(self, **draft: Any) -> dict[str, Any]:
        return (await self.create_mcp_connections(connections=[draft]))[0]

    @override
    async def create_mcp_connections(
        self, *, connections: Sequence[Mapping[str, Any]]
    ) -> list[dict[str, Any]]:
        async with self._pool.acquire() as conn, conn.transaction():
            return [await self._insert_mcp_connection(conn, **draft) for draft in connections]

    async def _insert_mcp_connection(
        self,
        conn: asyncpg.Connection,
        *,
        user_id: str,
        label: str,
        transport: str,
        location: str,
        url: str | None,
        launch_spec: dict[str, Any] | None,
        auth_kind: str,
        auth_config: dict[str, Any],
        template: str | None = None,
        account_label: str | None = None,
        request_timeout_s: float | None = None,
        reuse_pending: bool = False,
        access_token_ciphertext: str | None = None,
        auth_config_patch: Mapping[str, Any] | None = None,
        sealed_launch_spec: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Insert one connection on ``conn`` and store any credential with it."""
        if (
            reuse_pending
            and location == "remote"
            and transport == "streamable-http"
            and url is not None
            and launch_spec is None
            and auth_kind in {"none", "oauth"}
            and not auth_config
            and access_token_ciphertext is None
            and sealed_launch_spec is None
        ):
            # Serializes setup retries even before the first row exists.
            await conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended('agent-mcp-setup:' || $1, 0))",
                user_id,
            )
            existing = await conn.fetchrow(
                f"""
                SELECT {self._MCP_CONNECTION_COLUMNS}
                FROM agent_mcp_connections
                WHERE user_id = $1 AND label = $2 AND transport = $3
                  AND location = $4 AND url = $5 AND launch_spec IS NULL
                  AND account_label IS NOT DISTINCT FROM $6::text
                  AND request_timeout_s IS NOT DISTINCT FROM $7::double precision
                  AND auth_kind IN ('none', 'oauth')
                  AND access_token_ciphertext IS NULL AND refresh_token_ciphertext IS NULL
                  AND deleted_at IS NULL AND status <> 'disabled'
                ORDER BY id LIMIT 1 FOR UPDATE
                """,
                user_id,
                label,
                transport,
                location,
                url,
                account_label,
                request_timeout_s,
            )
            if existing is not None:
                return self._mcp_connection(existing)
        stored_auth_config = dict(auth_config)
        if access_token_ciphertext is not None:
            stored_auth_config.update(auth_config_patch or {})
        stored_launch_spec = sealed_launch_spec if sealed_launch_spec is not None else launch_spec
        row = await conn.fetchrow(
            f"""
            INSERT INTO agent_mcp_connections
                (user_id, label, template, transport, location, url, launch_spec,
                 auth_kind, auth_config, account_label, status,
                 request_timeout_s, access_token_ciphertext, credential_version)
            VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb, $8, $9::jsonb, $10, 'draft',
                    $11, $12, CASE WHEN $12::text IS NULL THEN 1 ELSE 2 END)
            RETURNING {self._MCP_CONNECTION_COLUMNS}
            """,
            user_id,
            label,
            template,
            transport,
            location,
            url,
            json.dumps(dict(stored_launch_spec)) if stored_launch_spec is not None else None,
            auth_kind,
            json.dumps(stored_auth_config),
            account_label,
            request_timeout_s,
            access_token_ciphertext,
        )
        return self._mcp_connection(row)

    @override
    async def update_mcp_connection(
        self,
        *,
        connection_id: int,
        user_id: str,
        expected_config_revision: int,
        label: str | None = None,
        url: str | None = None,
        launch_spec: dict[str, Any] | None = None,
        auth_kind: str | None = None,
        account_label: str | None = None,
        request_timeout_s: float | None = None,
    ) -> dict[str, Any] | None:
        security_relevant = any(value is not None for value in (url, launch_spec, auth_kind))
        # SET sees the row as it was, so re-saving an unchanged address keeps the credential.
        retargeted = (
            "(url IS DISTINCT FROM COALESCE($4, url)"
            " OR auth_kind IS DISTINCT FROM COALESCE($6, auth_kind))"
        )
        cleared = ", ".join(
            f"{column} = CASE WHEN {retargeted} THEN NULL ELSE {column} END"
            for column in (
                "access_token_ciphertext",
                "refresh_token_ciphertext",
                "client_secret_ciphertext",
                "expires_at",
                "scopes",
                "issuer",
                "resource",
                "token_endpoint",
                "registration_endpoint",
                "client_auth_method",
                "registration",
            )
        )
        async with self._pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                f"""
                UPDATE agent_mcp_connections SET
                    label = COALESCE($3, label),
                    url = COALESCE($4, url),
                    launch_spec = COALESCE($5::jsonb, launch_spec),
                    auth_kind = COALESCE($6, auth_kind),
                    auth_config = CASE WHEN {retargeted}
                        THEN auth_config - 'client_id' - 'managed_github_oauth' - 'hint'
                        ELSE auth_config END,
                    account_label = COALESCE($7, account_label),
                    request_timeout_s = COALESCE($8, request_timeout_s),
                    status = CASE WHEN $9::boolean THEN 'draft' ELSE status END,
                    error_kind = CASE WHEN $9::boolean THEN 'none' ELSE error_kind END,
                    error_detail = CASE WHEN $9::boolean THEN NULL ELSE error_detail END,
                    {cleared},
                    refresh_rotates = refresh_rotates AND NOT {retargeted},
                    credential_version = credential_version + {retargeted}::int,
                    oauth_generation = oauth_generation + {retargeted}::int,
                    config_revision = config_revision + $9::boolean::int,
                    authorization_epoch = authorization_epoch + $9::boolean::int,
                    updated_at = NOW()
                WHERE id = $1 AND user_id = $2 AND config_revision = $10 AND deleted_at IS NULL
                RETURNING {self._MCP_CONNECTION_COLUMNS}
                """,
                connection_id,
                user_id,
                label,
                url,
                json.dumps(launch_spec) if launch_spec is not None else None,
                auth_kind,
                account_label,
                request_timeout_s,
                security_relevant,
                expected_config_revision,
            )
            if row is not None and security_relevant:
                # Under the connection's row lock, which a new discovery or authorization
                # takes to publish, so neither is deleted here after the edit commits.
                await conn.execute(
                    "DELETE FROM agent_mcp_capabilities WHERE connection_id = $1",
                    connection_id,
                )
                await conn.execute(
                    "DELETE FROM agent_mcp_oauth_flows WHERE connection_id = $1",
                    connection_id,
                )
        return self._mcp_connection(row) if row is not None else None

    @override
    async def disconnect_mcp_connection(self, *, connection_id: int, user_id: str) -> bool:
        async with self._pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                """
                UPDATE agent_mcp_connections SET
                    deleted_at = NOW(),
                    status = 'disabled',
                    access_token_ciphertext = NULL,
                    refresh_token_ciphertext = NULL,
                    client_secret_ciphertext = NULL,
                    launch_spec = launch_spec - 'env_secrets',
                    auth_config = auth_config - 'hint',
                    expires_at = NULL,
                    authorization_epoch = authorization_epoch + 1,
                    credential_version = credential_version + 1,
                    oauth_generation = oauth_generation + 1,
                    updated_at = NOW()
                WHERE id = $1 AND user_id = $2 AND deleted_at IS NULL
                RETURNING id
                """,
                connection_id,
                user_id,
            )
            if row is not None:
                await conn.execute(
                    "DELETE FROM agent_mcp_oauth_flows WHERE connection_id = $1",
                    connection_id,
                )
        return row is not None

    @override
    async def set_mcp_connection_enabled(
        self, *, connection_id: int, user_id: str, enabled: bool
    ) -> dict[str, Any] | None:
        async with self._pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                f"""
                UPDATE agent_mcp_connections
                SET enabled = $3,
                    authorization_epoch = authorization_epoch + (enabled IS DISTINCT FROM $3)::int,
                    updated_at = NOW()
                WHERE id = $1 AND user_id = $2 AND deleted_at IS NULL
                RETURNING {self._MCP_CONNECTION_COLUMNS}
                """,
                connection_id,
                user_id,
                enabled,
            )
            if row is not None and not enabled:
                await conn.execute(
                    f"UPDATE agent_mcp_invocations SET {self._EXPIRED} "
                    "WHERE connection_id = $1 AND status IN ('pending', 'approved')",
                    connection_id,
                )
        return self._mcp_connection(row) if row is not None else None

    @override
    async def set_mcp_connection_status(
        self,
        *,
        connection_id: int,
        status: str,
        error_kind: str = "none",
        error_detail: str | None = None,
        expected_config_revision: int | None = None,
        expected_authorization_epoch: int | None = None,
        expected_capability_revision: int | None = None,
        expected_credential_version: int | None = None,
    ) -> bool:
        async with self._pool.acquire() as conn:
            updated = await conn.fetchval(
                """
                UPDATE agent_mcp_connections SET
                    status = $2, error_kind = $3, error_detail = $4,
                    last_checked_at = NOW(), updated_at = NOW()
                WHERE id = $1 AND deleted_at IS NULL
                  AND ($5::bigint IS NULL OR config_revision = $5)
                  AND ($6::bigint IS NULL OR authorization_epoch = $6)
                  AND ($7::bigint IS NULL OR capability_revision = $7)
                  AND ($8::bigint IS NULL OR credential_version = $8)
                RETURNING id
                """,
                connection_id,
                status,
                error_kind,
                error_detail,
                expected_config_revision,
                expected_authorization_epoch,
                expected_capability_revision,
                expected_credential_version,
            )
        return updated is not None
