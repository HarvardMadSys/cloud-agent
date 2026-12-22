"""Persistence for the public MCP directory, separate from user connections."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterable, Sequence
    from contextlib import AbstractAsyncContextManager
    from datetime import datetime


@dataclass(frozen=True)
class McpCatalogSync:
    """Database-issued authority for one resumable Registry scan."""

    registry_url: str
    settings_revision: int
    generation: int


@dataclass(frozen=True)
class McpCatalogSave:
    """Outcome plus the settings authority observed by the fenced write."""

    saved_at: datetime | None
    registry_url: str
    settings_revision: int


@dataclass(frozen=True)
class StoredMcpCatalog:
    """The last complete snapshot as one open read returns it.

    A snapshot holds tens of thousands of entries. ``batches`` yields each
    entry once, in stored order, a bounded batch at a time: its JSON object
    encoded as UTF-8, then its name, label and description (None where the
    object has none). A reader indexes
    the entries as they arrive instead of holding every entry's fields at
    once. They can be read only while the read that returned them is open.
    """

    synced_at: datetime
    registry_url: str | None
    settings_revision: int | None
    generation: int
    batches: AsyncIterator[Sequence[tuple[bytes, str | None, str | None, str | None]]]


class McpCatalogRepository(Protocol):
    """Keep the last complete directory across restarts and failed syncs."""

    def read_mcp_catalog(self) -> AbstractAsyncContextManager[StoredMcpCatalog | None]:
        """Open one consistent read of the last complete snapshot and its source fence.

        The entries stream in order through a cursor, so this process never
        holds every entry's fields at once. Both statements read one snapshot
        of the database: the entries the snapshot row's generation saved.
        """
        ...

    async def begin_mcp_catalog_sync(self) -> McpCatalogSync:
        """Issue a monotonic, database-ordered scan generation for the authoritative settings row."""
        ...

    async def save_mcp_catalog(
        self, batches: Iterable[Sequence[str]], sync: McpCatalogSync
    ) -> McpCatalogSave:
        """Publish the entries, each one JSON object, in order, a batch at a time, if allowed.

        ``batches`` is read only when the write is allowed, a batch per round
        trip to the database. Return the source checked under the settings lock.
        """
        ...
