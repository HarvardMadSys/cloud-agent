"""Durable public directory cache; no credentials or user-owned configuration."""

from __future__ import annotations

from contextlib import aclosing, asynccontextmanager
from typing import TYPE_CHECKING

from cloud_agent.ports.mcp_catalog import McpCatalogSave, McpCatalogSync, StoredMcpCatalog

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, AsyncIterator, Iterable, Sequence

    import asyncpg

# Entries per fetch: what one read holds of a snapshot's rows at a time.
_BATCH = 1024


class PostgresMcpCatalogRepository:
    """Store one complete snapshot so readers never see half a sync."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    @asynccontextmanager
    async def read_mcp_catalog(self) -> AsyncIterator[StoredMcpCatalog | None]:
        """Open one consistent read of the last complete snapshot and its source fence.

        The entries stream in order through a cursor, so this process never
        holds every entry's fields at once. Both statements read one snapshot
        of the database: the entries the snapshot row's generation saved.
        """
        async with (
            self._pool.acquire() as conn,
            conn.transaction(isolation="repeatable_read", readonly=True),
        ):
            row = await conn.fetchrow(
                """SELECT synced_at, registry_url, settings_revision, generation
                   FROM agent_mcp_catalog_snapshots WHERE singleton = TRUE"""
            )
            if row is None:
                yield None
                return
            async with aclosing(_entry_batches(conn)) as batches:
                yield StoredMcpCatalog(
                    synced_at=row["synced_at"],
                    registry_url=row["registry_url"],
                    settings_revision=row["settings_revision"],
                    generation=int(row["generation"]),
                    batches=batches,
                )

    async def begin_mcp_catalog_sync(self) -> McpCatalogSync:
        """Issue a database-ordered generation for the current Registry setting."""
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                """SELECT revision, "values" ->> 'mcp_registry_url' AS registry_url,
                          nextval('agent_mcp_catalog_generation_seq') AS generation
                   FROM agent_settings WHERE id = TRUE"""
            )
        if row is None or not isinstance(row["registry_url"], str):
            raise RuntimeError("MCP Registry setting is not initialized")
        return McpCatalogSync(
            registry_url=row["registry_url"].rstrip("/"),
            settings_revision=int(row["revision"]),
            generation=int(row["generation"]),
        )

    async def save_mcp_catalog(
        self, batches: Iterable[Sequence[str]], sync: McpCatalogSync
    ) -> McpCatalogSave:
        """Publish only while the scan's authoritative settings still hold.

        The shared lock makes the settings check and cache write one ordered
        operation with an administrator's settings update. The database-issued
        generation, rather than a process clock, fences concurrent scanners:
        the snapshot row is written first, so a fenced-out scan writes no
        entry, and its lock keeps a newer scan's entries out until this one
        commits. Each entry is a row, so no single value grows with the
        directory; a batch is written per round trip.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            current = await conn.fetchrow(
                """SELECT revision, "values" ->> 'mcp_registry_url' AS registry_url
                   FROM agent_settings WHERE id = TRUE FOR SHARE"""
            )
            if current is None or not isinstance(current["registry_url"], str):
                raise RuntimeError("MCP Registry setting is not initialized")
            current_registry_url = current["registry_url"].rstrip("/")
            current_settings_revision = int(current["revision"])
            if (
                current_settings_revision != sync.settings_revision
                or current_registry_url != sync.registry_url
            ):
                return McpCatalogSave(
                    None,
                    registry_url=current_registry_url,
                    settings_revision=current_settings_revision,
                )
            saved_at = await conn.fetchval(
                """INSERT INTO agent_mcp_catalog_snapshots
                          (singleton, synced_at, registry_url, settings_revision, generation)
                   VALUES (TRUE, statement_timestamp(), $1, $2, $3)
                   ON CONFLICT (singleton) DO UPDATE
                   SET synced_at = EXCLUDED.synced_at,
                       registry_url = EXCLUDED.registry_url,
                       settings_revision = EXCLUDED.settings_revision,
                       generation = EXCLUDED.generation
                   WHERE agent_mcp_catalog_snapshots.generation < EXCLUDED.generation
                   RETURNING synced_at""",
                sync.registry_url,
                sync.settings_revision,
                sync.generation,
            )
            if saved_at is not None:
                await conn.execute("DELETE FROM agent_mcp_catalog_entries")
                position = 0
                for batch in batches:
                    await conn.execute(
                        """INSERT INTO agent_mcp_catalog_entries (position, entry)
                           SELECT $1::integer + listed.ordinal::integer - 1, listed.entry::jsonb
                           FROM unnest($2::text[]) WITH ORDINALITY AS listed(entry, ordinal)""",
                        position,
                        batch,
                    )
                    position += len(batch)
        return McpCatalogSave(
            saved_at,
            registry_url=current_registry_url,
            settings_revision=current_settings_revision,
        )


async def _entry_batches(
    conn: asyncpg.Connection,
) -> AsyncGenerator[list[tuple[bytes, str | None, str | None, str | None]]]:
    cursor = await conn.cursor(
        """SELECT convert_to(entry::text, 'UTF8'), entry ->> 'name',
                  entry ->> 'label', entry ->> 'description'
           FROM agent_mcp_catalog_entries
           ORDER BY position"""
    )
    while rows := await cursor.fetch(_BATCH):
        yield [(row[0], row[1], row[2], row[3]) for row in rows]
