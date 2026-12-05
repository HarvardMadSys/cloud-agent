"""A stored MCP catalog streams back exactly as decoding the whole document served it."""

from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from cloud_agent.mcp.catalog import McpCatalog
from cloud_agent.storage.repositories.mcp_catalog import PostgresMcpCatalogRepository

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_REGISTRY = "https://registry.example"


def _entry(index: int) -> dict[str, object]:
    """An entry in the shape a sync stores, its keys in the order a sync writes them."""
    return {
        "name": f"com.example/server-{index}",
        "label": f"Server {index} Straße 🚀" if index % 7 == 0 else f"Server {index}",
        "description": f'Tools für Team {index}\n"quoted"' if index % 5 == 0 else "Docs",
        "version": "1.0.0",
        "icon_url": None,
        "website_url": f"https://example.com/{index}",
        "configurations": [{"label": f"Server {index}", "json": '{"url": "https://x"}'}],
    }


async def _store(pool, entries: list[dict[str, object]]) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            """INSERT INTO agent_settings (id, revision, "values")
               VALUES (TRUE, 1, jsonb_build_object('mcp_registry_url', $1::text))""",
            _REGISTRY,
        )
    catalog = PostgresMcpCatalogRepository(pool)
    sync = await catalog.begin_mcp_catalog_sync()
    document = json.dumps(entries, separators=(",", ":"))
    assert (await catalog.save_mcp_catalog(document, sync)).saved_at is not None


async def test_a_restart_serves_the_stored_document_in_order_across_read_batches(mcp_pool):
    """More entries than one read batch: order, jsonb key order and text survive the stream."""
    entries = [_entry(index) for index in range(5_000)]
    await _store(mcp_pool, entries)
    async with mcp_pool.acquire() as conn:
        # What a restart served before entries streamed: the decoded document.
        document = json.loads(
            await conn.fetchval("SELECT entries FROM agent_mcp_catalog_snapshots")
        )

    catalog = McpCatalog(PostgresMcpCatalogRepository(mcp_pool), AsyncMock())
    await catalog.refresh()

    assert catalog.search(limit=1)["total"] == len(document) == 5_000
    for offset in (0, 4_050, 4_096, 4_950):
        page = catalog.search(offset=offset, limit=100)["entries"]
        assert json.dumps(page, ensure_ascii=False) == json.dumps(
            document[offset : offset + 100], ensure_ascii=False
        )
    assert list(page[0]) == list(document[4_950])  # Postgres's key order, not the sync's
    found = catalog.search("STRASSE 🚀", limit=100)
    expected = [entry for entry in document if "Straße 🚀" in entry["label"]]
    assert found["total"] == len(expected) == 715
    assert found["entries"] == expected[:100]


async def test_a_read_left_unfinished_releases_its_connection(mcp_pool):
    await _store(mcp_pool, [_entry(index) for index in range(5_000)])
    catalog = PostgresMcpCatalogRepository(mcp_pool)
    async with asyncio.timeout(30):
        for _ in range(mcp_pool.get_max_size() + 1):
            async with catalog.read_mcp_catalog() as stored:
                assert stored is not None
                first = await anext(stored.batches)
            assert first[0][1] == "com.example/server-0"
        async with mcp_pool.acquire() as conn:
            assert await conn.fetchval("SELECT 1") == 1
