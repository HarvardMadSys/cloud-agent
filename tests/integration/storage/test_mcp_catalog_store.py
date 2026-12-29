"""A stored MCP catalog streams back exactly as decoding each stored entry serves it."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import asyncpg.cursor
import httpx
import pytest
from tests.support.db import assert_pool_idle

from cloud_agent.mcp.catalog import McpCatalog
from cloud_agent.settings import SETTINGS_BY_KEY
from cloud_agent.storage.repositories.mcp_catalog import PostgresMcpCatalogRepository

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_REGISTRY = "https://registry.example"


def _entry(index: int) -> dict[str, object]:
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
    # As a save writes them: each entry's compact JSON, a batch per round trip.
    encoded = [json.dumps(entry, separators=(",", ":")) for entry in entries]
    batches = [encoded[first : first + 1_000] for first in range(0, len(encoded), 1_000)]
    assert (await catalog.save_mcp_catalog(batches, sync)).saved_at is not None


def _page(name: str, cursor: str | None = None) -> httpx.Response:
    """A Registry page of one server."""
    official = {"status": "active", "isLatest": True}
    server = {
        "server": {"name": name, "version": "1.0.0"},
        "_meta": {"io.modelcontextprotocol.registry/official": official},
    }
    return httpx.Response(200, json={"servers": [server], "metadata": {"nextCursor": cursor}})


async def _save_setting(pool, key: str, value: str) -> None:
    await pool.execute(
        """UPDATE agent_settings
           SET revision = revision + 1,
               "values" = jsonb_set("values", ARRAY[$1::text], to_jsonb($2::text))
           WHERE id = TRUE""",
        key,
        value,
    )


async def _no_session_left_in_a_transaction(pool) -> None:
    for _ in range(50):
        async with pool.acquire() as conn:
            busy = await conn.fetch(
                """SELECT state, left(query, 60) AS query FROM pg_stat_activity
                   WHERE datname = current_database() AND pid <> pg_backend_pid()
                     AND backend_type = 'client backend' AND state <> 'idle'"""
            )
        if not busy:
            return
        # A connection that a cancelled task releases is reset under a shield.
        await asyncio.sleep(0.1)
    raise AssertionError(f"sessions left busy: {[dict(row) for row in busy]}")


async def test_a_restart_serves_the_stored_document_in_order_across_read_batches(mcp_pool):
    """More entries than one read batch: order, jsonb key order and text survive the stream."""
    entries = [_entry(index) for index in range(5_000)]
    await _store(mcp_pool, entries)
    async with mcp_pool.acquire() as conn:
        # Each stored entry, decoded, in the directory's order.
        rows = await conn.fetch("SELECT entry FROM agent_mcp_catalog_entries ORDER BY position")
        document = [json.loads(row["entry"]) for row in rows]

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


async def test_a_read_left_unfinished_or_failed_mid_stream_releases_its_connection(mcp_pool):
    await _store(mcp_pool, [_entry(index) for index in range(5_000)])
    catalog = PostgresMcpCatalogRepository(mcp_pool)
    async with asyncio.timeout(30):
        # More reads than the pool has connections, of each kind: each one must come back.
        for _ in range(mcp_pool.get_max_size() + 1):
            async with catalog.read_mcp_catalog() as stored:
                assert stored is not None
                first = await anext(stored.batches)
            assert first[0][1] == "com.example/server-0"
        for _ in range(mcp_pool.get_max_size() + 1):
            with pytest.raises(RuntimeError, match="consumer failed"):
                async with catalog.read_mcp_catalog() as stored:
                    assert stored is not None
                    await anext(stored.batches)
                    await anext(stored.batches)
                    raise RuntimeError("consumer failed")
        async with mcp_pool.acquire() as conn:
            assert await conn.fetchval("SELECT 1") == 1
    await assert_pool_idle(mcp_pool)
    await _no_session_left_in_a_transaction(mcp_pool)


async def test_a_read_open_while_another_process_saves_sees_one_snapshot(mcp_pool):
    """The header and every entry come from one snapshot, though a save commits between them."""
    await _store(mcp_pool, [_entry(index) for index in range(3_000)])
    catalog = PostgresMcpCatalogRepository(mcp_pool)
    async with asyncio.timeout(30):
        async with catalog.read_mcp_catalog() as stored:
            assert stored is not None
            # Another process publishes a newer, different directory before a row is read.
            newer = await catalog.begin_mcp_catalog_sync()
            batch = [json.dumps(_entry(index)) for index in range(5_000, 6_000)]
            assert (await catalog.save_mcp_catalog([batch], newer)).saved_at is not None
            names = [name async for batch in stored.batches for _, name, _, _ in batch]
        assert stored.generation < newer.generation
        assert names == [f"com.example/server-{index}" for index in range(3_000)]
        async with catalog.read_mcp_catalog() as stored:
            assert stored is not None
            assert stored.generation == newer.generation
            names = [name async for batch in stored.batches for _, name, _, _ in batch]
        assert names == [f"com.example/server-{index}" for index in range(5_000, 6_000)]


@pytest.mark.parametrize("cancelled_fetch", [5])
async def test_a_load_cancelled_inside_a_fetch_leaves_no_session_in_a_transaction(
    mcp_pool, monkeypatch, cancelled_fetch
):
    """Cancelled while a fetch waits on the server: the first one, or one mid-stream."""
    await _store(mcp_pool, [_entry(index) for index in range(10_000)])
    entered = asyncio.Event()
    fetches = 0
    fetch = asyncpg.cursor.Cursor.fetch

    async def counted(self, n, *, timeout=None):
        nonlocal fetches
        fetches += 1
        if fetches == cancelled_fetch:
            entered.set()
        return await fetch(self, n, timeout=timeout)

    monkeypatch.setattr(asyncpg.cursor.Cursor, "fetch", counted)
    catalog = McpCatalog(PostgresMcpCatalogRepository(mcp_pool), AsyncMock())
    refresh = asyncio.create_task(catalog.refresh())
    await asyncio.wait_for(entered.wait(), 10)
    refresh.cancel()
    with pytest.raises(asyncio.CancelledError):
        await refresh

    assert (catalog.snapshot, fetches) == (None, cancelled_fetch)
    await assert_pool_idle(mcp_pool)
    await _no_session_left_in_a_transaction(mcp_pool)


@asynccontextmanager
async def _stale(pool, registry):
    """A catalog whose stored directory is due for a scan, which ``registry`` answers."""
    await _store(pool, [_entry(0)])
    await pool.execute(
        "UPDATE agent_mcp_catalog_snapshots SET synced_at = synced_at - interval '2 days'"
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(registry)) as client:
        yield McpCatalog(PostgresMcpCatalogRepository(pool), client)


def _names(catalog: McpCatalog) -> list[str]:
    return [entry["name"] for entry in catalog.search()["entries"]]


async def test_a_scan_survives_a_save_of_another_setting(mcp_pool):
    async def registry(_: httpx.Request) -> httpx.Response:
        await _save_setting(mcp_pool, "site.app_name", "Renamed")
        return _page("com.example/scanned")

    async with _stale(mcp_pool, registry) as catalog:
        await catalog.refresh()

    assert _names(catalog) == ["com.example/scanned"]


async def test_a_scan_is_discarded_by_a_save_of_the_registry_address(mcp_pool):
    async def registry(_: httpx.Request) -> httpx.Response:
        await _save_setting(mcp_pool, "mcp_registry_url", "https://other-registry.example")
        return _page("com.example/scanned")

    async with _stale(mcp_pool, registry) as catalog:
        with pytest.raises(RuntimeError, match="source fence changed"):
            await catalog.refresh()

    assert _names(catalog) == ["com.example/server-0"]
    async with PostgresMcpCatalogRepository(mcp_pool).read_mcp_catalog() as stored:
        assert stored is not None
        names = [name async for batch in stored.batches for _, name, _, _ in batch]
    assert names == ["com.example/server-0"]


@pytest.mark.parametrize("stored", ['"values" - $1', "jsonb_set(\"values\", ARRAY[$1], 'null')"])
async def test_a_registry_address_returned_to_its_default_is_read_as_that(mcp_pool, stored):
    """The save removes the value from the row, which the scan reads in SQL."""
    default = SETTINGS_BY_KEY["mcp_registry_url"].default
    await _store(mcp_pool, [_entry(0)])
    await mcp_pool.execute(f'UPDATE agent_settings SET "values" = {stored}', "mcp_registry_url")

    repository = PostgresMcpCatalogRepository(mcp_pool)
    sync = await repository.begin_mcp_catalog_sync()
    assert sync.registry_url == default
    saved = await repository.save_mcp_catalog([[json.dumps(_entry(1))]], sync)
    assert (saved.saved_at is not None, saved.registry_url) == (True, default)


async def test_an_interrupted_scan_reads_on_after_a_save_of_another_setting(mcp_pool):
    asked: list[str | None] = []

    def registry(request: httpx.Request) -> httpx.Response:
        cursor = request.url.params.get("cursor")
        asked.append(cursor)
        if cursor is None:
            return _page("com.example/first", "page-2")
        return httpx.Response(503) if len(asked) == 2 else _page("com.example/second")

    async with _stale(mcp_pool, registry) as catalog:
        with pytest.raises(httpx.HTTPStatusError):
            await catalog.refresh()
        await _save_setting(mcp_pool, "site.app_name", "Renamed")
        await catalog.refresh()

    assert asked == [None, "page-2", "page-2"]
    assert _names(catalog) == ["com.example/first", "com.example/second"]


async def test_a_scan_that_lost_takes_the_winner_though_another_setting_was_saved(mcp_pool):
    async def registry(_: httpx.Request) -> httpx.Response:
        repository = PostgresMcpCatalogRepository(mcp_pool)
        newer = await repository.begin_mcp_catalog_sync()
        winner = json.dumps(_entry(1))
        assert (await repository.save_mcp_catalog([[winner]], newer)).saved_at is not None
        await _save_setting(mcp_pool, "site.app_name", "Renamed")
        return _page("com.example/late")

    async with _stale(mcp_pool, registry) as catalog:
        await catalog.refresh()

    assert _names(catalog) == ["com.example/server-1"]


async def _saved_from_another_address_meanwhile(pool) -> None:
    """The address changes, another process saves that directory, and the address changes back."""
    await _save_setting(pool, "mcp_registry_url", "https://other-registry.example")
    repository = PostgresMcpCatalogRepository(pool)
    newer = await repository.begin_mcp_catalog_sync()
    saved = await repository.save_mcp_catalog([[json.dumps(_entry(1))]], newer)
    assert saved.saved_at is not None
    await _save_setting(pool, "mcp_registry_url", _REGISTRY)


async def test_a_scan_that_a_newer_one_fenced_out_is_not_saved_again(mcp_pool):
    asked: list[str | None] = []

    async def registry(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.params.get("cursor"))
        if len(asked) == 1:
            await _saved_from_another_address_meanwhile(mcp_pool)
        return _page(f"com.example/scan-{len(asked)}")

    async with _stale(mcp_pool, registry) as catalog:
        with pytest.raises(RuntimeError, match="source fence changed"):
            await catalog.refresh()
        await catalog.refresh()

    assert asked == [None, None]
    assert _names(catalog) == ["com.example/scan-2"]


async def test_an_interrupted_scan_that_a_newer_one_fenced_out_starts_again(mcp_pool):
    asked: list[str | None] = []

    def registry(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.params.get("cursor"))
        if len(asked) == 2:
            return httpx.Response(503)
        return _page(f"com.example/page-{len(asked)}", "page-2" if len(asked) == 1 else None)

    async with _stale(mcp_pool, registry) as catalog:
        with pytest.raises(httpx.HTTPStatusError):
            await catalog.refresh()
        await _saved_from_another_address_meanwhile(mcp_pool)
        await catalog.refresh()

    assert asked == [None, "page-2", None]
    assert _names(catalog) == ["com.example/page-3"]
