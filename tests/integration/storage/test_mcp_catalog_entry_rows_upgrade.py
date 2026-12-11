"""Upgrading over an MCP directory saved as one jsonb array.

``0150_mcp_catalog_entry_rows`` moves each entry of
``agent_mcp_catalog_snapshots.entries`` into a row of
``agent_mcp_catalog_entries``. This test saves a directory at the previous
revision, upgrades over it, and reads it back as a restart does.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import asyncpg
import pytest
from tests.support.db import db_config
from tests.support.migrations import apply_migrations, downgrade_to

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_PREVIOUS_REVISION = "0149_email_verification_codes"

#: Out of alphabetical order, as the directory orders its recommended servers first.
_ENTRIES = [
    {"name": f"com.example/{name}", "label": name, "description": "Docs", "configurations": []}
    for name in ("b", "a", "c")
]


async def test_an_upgrade_keeps_the_saved_directory_and_its_order(upgrade_store: Storage):
    config = db_config()
    downgrade_to(config, _PREVIOUS_REVISION)
    conn = await asyncpg.connect(**config)
    try:
        await conn.execute(
            """INSERT INTO agent_mcp_catalog_snapshots
                      (singleton, entries, synced_at, registry_url, settings_revision, generation)
               VALUES (TRUE, $1::jsonb, now(), 'https://registry.example', 1, 7)""",
            json.dumps(_ENTRIES),
        )
    finally:
        await conn.close()

    apply_migrations(config)

    async with upgrade_store.mcp_catalog.read_mcp_catalog() as stored:
        assert stored is not None
        rows = [row async for batch in stored.batches for row in batch]
    assert (stored.registry_url, stored.settings_revision, stored.generation) == (
        "https://registry.example",
        1,
        7,
    )
    assert [json.loads(entry) for entry, _, _, _ in rows] == _ENTRIES
    assert [(name, label) for _, name, label, _ in rows] == [
        ("com.example/b", "b"),
        ("com.example/a", "a"),
        ("com.example/c", "c"),
    ]
