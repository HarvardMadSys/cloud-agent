"""Persistence for the public MCP directory, separate from user connections.

It holds no credentials and no user-owned configuration.
"""

from __future__ import annotations

from contextlib import aclosing, asynccontextmanager
from typing import TYPE_CHECKING, Any

from cloud_agent import settings
from cloud_agent.domain.mcp_catalog import (
    McpCatalogSave,
    McpCatalogSync,
    StoredMcpCatalog,
)

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, AsyncIterator, Iterable, Sequence

    import asyncpg

# Entries per fetch: what one read holds of a snapshot's rows at a time.
_BATCH = 1024


class PostgresMcpCatalogRepository:
    """Keep the last complete directory across restarts and failed syncs.

    Store one complete snapshot so readers never see half a sync.
    """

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
                """SELECT synced_at, registry_url, generation
                   FROM agent_mcp_catalog_snapshots WHERE singleton = TRUE"""
            )
            if row is None:
                yield None
                return
            async with aclosing(_entry_batches(conn)) as batches:
                yield StoredMcpCatalog(
                    synced_at=row["synced_at"],
                    registry_url=row["registry_url"],
                    generation=int(row["generation"]),
                    batches=batches,
                )

    async def begin_mcp_catalog_sync(self) -> McpCatalogSync:
        """Issue a monotonic, database-ordered scan generation for the authoritative settings row."""
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                """SELECT "values" ->> 'mcp_registry_url' AS registry_url,
                          nextval('agent_mcp_catalog_generation_seq') AS generation
                   FROM agent_settings WHERE id = TRUE"""
            )
        return McpCatalogSync(
            registry_url=_registry_url(row),
            generation=int(row["generation"]),
        )

    async def save_mcp_catalog(
        self, batches: Iterable[Sequence[str]], sync: McpCatalogSync
    ) -> McpCatalogSave:
        """Publish the entries, each one JSON object, in order, a batch at a time, if allowed.

        ``batches`` is read only when the write is allowed, a batch per round
        trip to the database. Return the source checked under the settings lock.
        """
        # The shared lock makes the address check and cache write one ordered
        # operation with an administrator's settings update. The address alone
        # decides what a scan reads, so a save of another setting leaves the
        # scan valid. The database-issued generation, rather than a process
        # clock, fences concurrent scanners: the snapshot row is written first,
        # so a fenced-out scan writes no entry, and its lock keeps a newer
        # scan's entries out until this one commits. Each entry is a row, so no
        # single value grows with the directory.
        async with self._pool.acquire() as conn, conn.transaction():
            current = await conn.fetchrow(
                """SELECT revision, "values" ->> 'mcp_registry_url' AS registry_url
                   FROM agent_settings WHERE id = TRUE FOR SHARE"""
            )
            current_registry_url = _registry_url(current)
            if current_registry_url != sync.registry_url:
                return McpCatalogSave(None, registry_url=current_registry_url)
            # Nothing reads settings_revision: a CHECK wants it wherever there is an address.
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
                int(current["revision"]),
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
        return McpCatalogSave(saved_at, registry_url=current_registry_url)


def _registry_url(row: Any) -> str:
    """The address the settings row names; one that was returned to its default is not in it."""
    if row is None:
        raise RuntimeError("MCP Registry setting is not initialized")
    url = row["registry_url"]
    if url is None:
        url = settings.SETTINGS_BY_KEY["mcp_registry_url"].default
    return str(url).rstrip("/")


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
