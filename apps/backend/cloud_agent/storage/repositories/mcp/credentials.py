"""A connection's credentials, client registration, token refresh and OAuth flows."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, override

from cloud_agent.ports.mcp import McpConnectionRepository
from cloud_agent.storage.repositories.mcp._common import McpRepositoryBase

if TYPE_CHECKING:
    from collections.abc import Mapping


class CredentialsMixin(McpRepositoryBase, McpConnectionRepository):
    """Store credentials, refresh tokens and run OAuth flows."""

    @staticmethod
    async def _lock_oauth_flow(conn: Any, state_hash: str) -> bool:
        return bool(
            await conn.fetchval(
                "SELECT 1 FROM agent_mcp_oauth_flows WHERE state_hash = $1 FOR UPDATE",
                state_hash,
            )
        )

    @override
    async def set_mcp_credential(
        self,
        *,
        connection_id: int,
        expected_authorization_epoch: int,
        access_token_ciphertext: str | None,
        refresh_token_ciphertext: str | None = None,
        client_secret_ciphertext: str | None = None,
        expires_at: Any = None,
        scopes: list[str] | None = None,
        issuer: str | None = None,
        resource: str | None = None,
        refresh_rotates: bool = False,
        client_auth_method: str | None = None,
        registration: str | None = None,
        token_endpoint: str | None = None,
        registration_endpoint: str | None = None,
        auth_config_patch: Mapping[str, Any] | None = None,
        bump_epoch: bool = False,
        clear_refresh: bool = False,
        expected_oauth_generation: int | None = None,
        expected_config_revision: int | None = None,
        expected_refresh_generation: int | None = None,
        reset_status: bool = False,
        expected_credential_version: int | None = None,
    ) -> bool:
        async with self._pool.acquire() as conn, conn.transaction():
            if not await self._lock_connection(conn, connection_id):
                return False
            updated = await conn.fetchval(
                """
                UPDATE agent_mcp_connections SET
                    access_token_ciphertext = $3,
                    refresh_token_ciphertext = CASE
                        WHEN $5::text IS NOT NULL THEN $5::text
                        WHEN $4::boolean THEN NULL
                        ELSE refresh_token_ciphertext END,
                    client_secret_ciphertext = CASE
                        WHEN $6::text IS NOT NULL THEN $6::text
                        WHEN $16::jsonb->>'client_id' <> auth_config->>'client_id'
                          OR $9::text <> issuer THEN NULL
                        ELSE client_secret_ciphertext END,
                    expires_at = $7,
                    scopes = COALESCE($8, scopes),
                    issuer = COALESCE($9, issuer),
                    resource = COALESCE($10, resource),
                    refresh_rotates = $11,
                    client_auth_method = COALESCE($12, client_auth_method),
                    registration = COALESCE($13, registration),
                    token_endpoint = COALESCE($14, token_endpoint),
                    registration_endpoint = COALESCE($15, registration_endpoint),
                    auth_config = auth_config || $16::jsonb,
                    credential_version = credential_version + 1,
                    oauth_generation = oauth_generation + $4::boolean::int,
                    authorization_epoch = authorization_epoch + CASE WHEN $17::boolean THEN 1 ELSE 0 END,
                    refresh_lease_expires_at = CASE
                        WHEN $20::bigint IS NULL THEN refresh_lease_expires_at
                        ELSE NULL END,
                    status = CASE WHEN $21::boolean THEN 'draft' ELSE status END,
                    error_kind = CASE WHEN $21::boolean THEN 'none' ELSE error_kind END,
                    error_detail = CASE WHEN $21::boolean THEN NULL ELSE error_detail END,
                    last_checked_at = CASE WHEN $21::boolean THEN NULL ELSE last_checked_at END,
                    updated_at = NOW()
                WHERE id = $1 AND authorization_epoch = $2 AND deleted_at IS NULL
                  AND oauth_generation = COALESCE($18::bigint, oauth_generation)
                  AND config_revision = COALESCE($19::bigint, config_revision)
                  AND ($20::bigint IS NULL
                       OR (refresh_generation = $20 AND refresh_lease_expires_at > clock_timestamp()))
                  AND credential_version = COALESCE($22::bigint, credential_version)
                RETURNING id
                """,
                connection_id,
                expected_authorization_epoch,
                access_token_ciphertext,
                clear_refresh,
                refresh_token_ciphertext,
                client_secret_ciphertext,
                expires_at,
                list(scopes) if scopes is not None else None,
                issuer,
                resource,
                refresh_rotates,
                client_auth_method,
                registration,
                token_endpoint,
                registration_endpoint,
                json.dumps(dict(auth_config_patch or {})),
                bump_epoch,
                expected_oauth_generation,
                expected_config_revision,
                expected_refresh_generation,
                reset_status,
                expected_credential_version,
            )
        return updated is not None

    @override
    async def set_mcp_client_registration(
        self,
        *,
        connection_id: int,
        user_id: str,
        issuer: str | None,
        client_id: str,
        client_secret_ciphertext: str | None,
    ) -> bool:
        async with self._pool.acquire() as conn:
            updated = await conn.fetchval(
                """
                UPDATE agent_mcp_connections SET
                    auth_config = auth_config || jsonb_build_object('client_id', $3::text),
                    client_secret_ciphertext = CASE
                        WHEN $4::text IS NOT NULL THEN $4::text
                        WHEN auth_config->>'client_id' IS DISTINCT FROM $3::text THEN NULL
                        ELSE client_secret_ciphertext END,
                    registration = 'preregistered',
                    issuer = $5,
                    oauth_generation = oauth_generation + 1,
                    updated_at = NOW()
                WHERE id = $1 AND user_id = $2 AND deleted_at IS NULL
                  AND (issuer IS NULL OR issuer = $5)
                RETURNING id
                """,
                connection_id,
                user_id,
                client_id,
                client_secret_ciphertext,
                issuer,
            )
        return updated is not None

    @override
    async def claim_mcp_refresh(
        self,
        *,
        connection_id: int,
        expected_credential_version: int,
        lease_seconds: float,
    ) -> dict[str, Any] | None:
        if lease_seconds <= 0:
            raise ValueError("an MCP refresh lease must be positive")
        async with self._pool.acquire() as conn, conn.transaction():
            if not await self._lock_connection(conn, connection_id):
                return None
            row = await conn.fetchrow(
                f"""
                UPDATE agent_mcp_connections
                SET refresh_generation = refresh_generation + 1,
                    refresh_lease_expires_at = clock_timestamp() + make_interval(secs => $3),
                    updated_at = NOW()
                WHERE id = $1 AND credential_version = $2 AND deleted_at IS NULL
                  AND (refresh_lease_expires_at IS NULL OR refresh_lease_expires_at <= clock_timestamp())
                RETURNING {self._MCP_CONNECTION_COLUMNS}
                """,
                connection_id,
                expected_credential_version,
                lease_seconds,
            )
        return self._mcp_connection(row) if row is not None else None

    @override
    async def release_mcp_refresh_claim(
        self, *, connection_id: int, refresh_generation: int
    ) -> bool:
        async with self._pool.acquire() as conn, conn.transaction():
            if not await self._lock_connection(conn, connection_id):
                return False
            updated = await conn.fetchval(
                """
                UPDATE agent_mcp_connections
                SET refresh_lease_expires_at = NULL, updated_at = NOW()
                WHERE id = $1 AND refresh_generation = $2 AND deleted_at IS NULL
                  AND refresh_lease_expires_at > clock_timestamp()
                RETURNING id
                """,
                connection_id,
                refresh_generation,
            )
        return updated is not None

    @override
    async def create_mcp_oauth_flow(
        self,
        *,
        state_hash: str,
        user_id: str,
        connection_id: int,
        config_revision: int,
        authorization_epoch: int,
        expected_oauth_generation: int,
        code_verifier_ciphertext: str,
        client_id: str,
        client_secret_ciphertext: str | None,
        client_auth_method: str,
        registration: str,
        issuer: str,
        resource: str,
        redirect_uri: str,
        scopes: list[str],
        authorization_endpoint: str,
        token_endpoint: str,
        registration_endpoint: str | None,
        expires_at: Any,
    ) -> int | None:
        async with self._pool.acquire() as conn, conn.transaction():
            generation = await conn.fetchval(
                """
                UPDATE agent_mcp_connections
                SET oauth_generation = oauth_generation + 1, updated_at = NOW()
                WHERE id = $1 AND user_id = $2 AND deleted_at IS NULL
                  AND config_revision = $3
                  AND authorization_epoch = $4
                  AND oauth_generation = $5
                RETURNING oauth_generation
                """,
                connection_id,
                user_id,
                config_revision,
                authorization_epoch,
                expected_oauth_generation,
            )
            if generation is None:
                return None
            await conn.execute(
                "DELETE FROM agent_mcp_oauth_flows WHERE connection_id = $1 AND consumed_at IS NULL",
                connection_id,
            )
            await conn.execute(
                """
                INSERT INTO agent_mcp_oauth_flows
                    (state_hash, user_id, connection_id, config_revision,
                     authorization_epoch, oauth_generation, code_verifier_ciphertext,
                     client_id, client_secret_ciphertext, client_auth_method, registration,
                     issuer, resource, redirect_uri, scopes, authorization_endpoint,
                     token_endpoint, registration_endpoint, expires_at)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14,
                        $15, $16, $17, $18, $19)
                """,
                state_hash,
                user_id,
                connection_id,
                config_revision,
                authorization_epoch,
                int(generation),
                code_verifier_ciphertext,
                client_id,
                client_secret_ciphertext,
                client_auth_method,
                registration,
                issuer,
                resource,
                redirect_uri,
                list(scopes),
                authorization_endpoint,
                token_endpoint,
                registration_endpoint,
                expires_at,
            )
        return int(generation)

    @override
    async def consume_mcp_oauth_flow(
        self, *, state_hash: str, user_id: str
    ) -> dict[str, Any] | None:
        async with self._pool.acquire() as conn, conn.transaction():
            if not await self._lock_oauth_flow(conn, state_hash):
                return None
            row = await conn.fetchrow(
                """
                UPDATE agent_mcp_oauth_flows
                SET consumed_at = NOW()
                WHERE state_hash = $1 AND user_id = $2
                  AND consumed_at IS NULL AND expires_at > clock_timestamp()
                RETURNING *
                """,
                state_hash,
                user_id,
            )
        if row is None:
            return None
        record = dict(row)
        record["scopes"] = list(record.get("scopes") or [])
        return record
