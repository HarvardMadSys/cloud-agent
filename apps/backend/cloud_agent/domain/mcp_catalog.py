"""One saved copy of the public MCP directory, and the right to replace it."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Sequence
    from datetime import datetime


@dataclass(frozen=True)
class McpCatalogSync:
    """Database-issued authority for one resumable Registry scan."""

    registry_url: str
    generation: int


@dataclass(frozen=True)
class McpCatalogSave:
    """Outcome plus the Registry address in force at the fenced write."""

    saved_at: datetime | None
    registry_url: str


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
    generation: int
    batches: AsyncIterator[Sequence[tuple[bytes, str | None, str | None, str | None]]]
