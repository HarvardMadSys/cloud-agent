"""A connection's discovered capabilities and a session's bindings to them."""

from __future__ import annotations

import json
from typing import Any

from cloud_agent.storage._sql.mcp import (
    ensure_mcp_bindings,
    mcp_binding_row,
    write_mcp_bindings,
)
from cloud_agent.storage._sql.rows import load_json as _load_json
from cloud_agent.storage.repositories.mcp._common import McpRepositoryBase


class CapabilitiesMixin(McpRepositoryBase):
    """Store capabilities and a session's bindings."""

    async def get_mcp_capabilities(self, *, connection_id: int) -> dict[str, Any] | None:
        """The stored capability snapshot for one connection."""
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT * FROM agent_mcp_capabilities WHERE connection_id = $1",
                connection_id,
            )
        if row is None:
            return None
        record = dict(row)
        for key in ("tools", "resources", "resource_templates", "prompts"):
            record[key] = _load_json(record.get(key)) or []
        return record

    async def get_mcp_capability_summaries(
        self, *, connection_ids: list[int]
    ) -> dict[int, dict[str, Any]]:
        """Each connection's server, and how many tools, resources and prompts it offers.

        The database counts them, so no stored list is read or decoded. A connection whose
        server was never read is left out.
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT connection_id, server_name, server_version, protocol_version,
                       jsonb_array_length(tools) AS tool_count,
                       jsonb_array_length(resources) AS resource_count,
                       jsonb_array_length(prompts) AS prompt_count
                FROM agent_mcp_capabilities
                WHERE connection_id = ANY($1::bigint[])
                """,
                connection_ids,
            )
        return {row["connection_id"]: dict(row) for row in rows}

    async def list_mcp_offers(
        self, *, connection_ids: list[int]
    ) -> dict[int, list[dict[str, Any]]]:
        """The kind, name and description of everything each connection offers.

        The database picks them out, so no schema is read or decoded.
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT c.connection_id,
                       jsonb_agg(jsonb_build_object('kind', surface.kind, 'name', item -> 'name',
                                                    'description', item -> 'description')
                                 ORDER BY surface.place, position) AS offers
                FROM agent_mcp_capabilities c
                CROSS JOIN LATERAL (VALUES (1, 'tool', c.tools), (2, 'resource', c.resources),
                                           (3, 'resource_template', c.resource_templates),
                                           (4, 'prompt', c.prompts)) AS surface (place, kind, items)
                CROSS JOIN LATERAL jsonb_array_elements(surface.items)
                                   WITH ORDINALITY AS entry (item, position)
                WHERE c.connection_id = ANY($1::bigint[])
                GROUP BY c.connection_id
                """,
                connection_ids,
            )
        return {row["connection_id"]: _load_json(row["offers"]) for row in rows}

    async def save_mcp_capabilities(
        self,
        *,
        connection_id: int,
        config_revision: int,
        protocol_version: str,
        server_name: str,
        server_version: str,
        tools: list[dict[str, Any]],
        resources: list[dict[str, Any]],
        resource_templates: list[dict[str, Any]],
        prompts: list[dict[str, Any]],
        expected_authorization_epoch: int | None = None,
        expected_capability_revision: int | None = None,
        expected_credential_version: int | None = None,
    ) -> int:
        """Store a discovery result and return the new capability revision.

        The revision is incremented in the same statement that writes the
        snapshot, so a binding's fence can never be checked against a snapshot
        written by a different discovery.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            revision = await conn.fetchval(
                """
                UPDATE agent_mcp_connections
                SET capability_revision = capability_revision + 1, updated_at = NOW()
                WHERE id = $1 AND deleted_at IS NULL
                  AND config_revision = $2
                  AND ($3::bigint IS NULL OR authorization_epoch = $3)
                  AND ($4::bigint IS NULL OR capability_revision = $4)
                  AND ($5::bigint IS NULL OR credential_version = $5)
                RETURNING capability_revision
                """,
                connection_id,
                config_revision,
                expected_authorization_epoch,
                expected_capability_revision,
                expected_credential_version,
            )
            if revision is None:
                return 0
            await conn.execute(
                """
                INSERT INTO agent_mcp_capabilities
                    (connection_id, capability_revision, config_revision, protocol_version,
                     server_name, server_version, tools, resources, resource_templates,
                     prompts, discovered_at)
                VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb, $8::jsonb, $9::jsonb,
                        $10::jsonb, NOW())
                ON CONFLICT (connection_id) DO UPDATE SET
                    capability_revision = EXCLUDED.capability_revision,
                    config_revision = EXCLUDED.config_revision,
                    protocol_version = EXCLUDED.protocol_version,
                    server_name = EXCLUDED.server_name,
                    server_version = EXCLUDED.server_version,
                    tools = EXCLUDED.tools,
                    resources = EXCLUDED.resources,
                    resource_templates = EXCLUDED.resource_templates,
                    prompts = EXCLUDED.prompts,
                    discovered_at = NOW()
                """,
                connection_id,
                revision,
                config_revision,
                protocol_version,
                server_name,
                server_version,
                json.dumps(tools),
                json.dumps(resources),
                json.dumps(resource_templates),
                json.dumps(prompts),
            )
        return int(revision)

    async def list_mcp_bindings(self, *, thread_id: str) -> list[dict[str, Any]]:
        """Ensure default bindings for the owner's servers and return all overrides."""
        async with self._pool.acquire() as conn, conn.transaction():
            await ensure_mcp_bindings(conn, thread_id=thread_id)
            rows = await conn.fetch(
                """
                SELECT b.thread_id, b.connection_id, b.alias, b.enabled, b.selection_pending,
                       b.config_revision, b.authorization_epoch, b.capability_revision,
                       b.policy_revision, b.rules, b.resource_rules, b.prompt_rules,
                       c.label, c.transport, c.location, c.status AS connection_status,
                       c.error_kind, c.error_detail, c.deleted_at
                FROM agent_mcp_thread_bindings b
                JOIN agent_mcp_connections c ON c.id = b.connection_id
                WHERE b.thread_id = $1
                ORDER BY b.alias, b.connection_id
                """,
                thread_id,
            )
        bindings: list[dict[str, Any]] = []
        for row in rows:
            record = dict(row)
            for key in ("rules", "resource_rules", "prompt_rules"):
                record[key] = _load_json(record.get(key)) or {}
            bindings.append(record)
        return bindings

    async def save_mcp_binding(self, *, thread_id: str, binding: dict[str, Any]) -> None:
        """Store one server of a conversation's selection; the others keep theirs."""
        async with self._pool.acquire() as conn, conn.transaction():
            # Two saves of one conversation take turns, also before it has a binding.
            await conn.fetchval(
                "SELECT id FROM agent_threads WHERE id = $1 FOR NO KEY UPDATE", thread_id
            )
            row = await conn.fetchrow(
                "DELETE FROM agent_mcp_thread_bindings"
                " WHERE thread_id = $1 AND connection_id = $2 RETURNING *",
                thread_id,
                int(binding["connection_id"]),
            )
            old = mcp_binding_row(row) if row is not None else None
            unchanged = old is not None and all(
                old[key] == binding.get(key, default)
                for key, default in (
                    ("alias", ""),
                    ("enabled", True),
                    ("selection_pending", False),
                    ("config_revision", 1),
                    ("authorization_epoch", 1),
                    ("capability_revision", 1),
                    ("rules", {}),
                    ("resource_rules", {}),
                    ("prompt_rules", {}),
                )
            )
            revision = (
                int(old["policy_revision"])
                if unchanged and old is not None
                else int(await conn.fetchval("SELECT nextval('agent_mcp_policy_revision_seq')"))
            )
            await write_mcp_bindings(
                conn, thread_id=thread_id, bindings=[{**binding, "policy_revision": revision}]
            )
