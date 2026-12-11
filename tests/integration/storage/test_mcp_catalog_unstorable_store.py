"""A Registry record Postgres cannot store leaves the rest of the directory syncing.

Postgres's jsonb refuses U+0000 and an unpaired surrogate, and the directory is
saved as one document. Such a record used to fail every save, while each later
sync fetched it again: the directory froze until the Registry dropped it. Now
its display text is saved with each such character replaced by U+FFFD, a link
or address holding one is left out, and a name holding one drops the record.
"""

from __future__ import annotations

import json

import httpx
import pytest

from cloud_agent.mcp.catalog import McpCatalog
from cloud_agent.storage.repositories.mcp_catalog import PostgresMcpCatalogRepository

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_REGISTRY = "https://registry.example"


def _record(name: str, **server: object) -> dict[str, object]:
    return {
        "server": {
            "name": name,
            "title": "Docs",
            "description": "Team knowledge",
            "version": "1.2.3",
            **server,
        },
        "_meta": {
            "io.modelcontextprotocol.registry/official": {"status": "active", "isLatest": True}
        },
    }


def _remote(url: str) -> list[dict[str, str]]:
    return [{"type": "streamable-http", "url": url}]


# One page with the ASCII escapes a Registry sends: "\u0000" and "\ud800".
_PAGE = json.dumps(
    {
        "servers": [
            _record("com.example/good", remotes=_remote("https://good.example.com/mcp")),
            _record("com.example/nul-title", title="nul \x00 title"),
            _record("com.example/surrogate-description", description="lone \ud800 surrogate"),
            _record("com.example/nul-address", remotes=_remote("https://bad.example.com/\x00")),
            _record("com.example/nul-\x00-name"),
        ],
        "metadata": {},
    }
).encode()


async def _stored(pool):
    return await pool.fetchrow(
        """SELECT generation,
                  ARRAY(SELECT entry ->> 'name' FROM jsonb_array_elements(entries) AS entry
                        ORDER BY 1) AS names
           FROM agent_mcp_catalog_snapshots WHERE singleton = TRUE"""
    )


def _unreachable(request: httpx.Request) -> httpx.Response:
    raise AssertionError(f"a fresh stored directory needs no Registry request: {request.url}")


async def test_a_record_postgres_refuses_does_not_stop_the_directory_saving(mcp_pool):
    async with mcp_pool.acquire() as conn:
        await conn.execute(
            """INSERT INTO agent_settings (id, revision, "values")
               VALUES (TRUE, 1, jsonb_build_object('mcp_registry_url', $1::text))""",
            _REGISTRY,
        )
    fetches = 0

    def registry(_: httpx.Request) -> httpx.Response:
        nonlocal fetches
        fetches += 1
        return httpx.Response(200, content=_PAGE)

    kept = [
        "com.example/good",
        "com.example/nul-address",
        "com.example/nul-title",
        "com.example/surrogate-description",
    ]
    async with httpx.AsyncClient(transport=httpx.MockTransport(registry)) as client:
        catalog = McpCatalog(PostgresMcpCatalogRepository(mcp_pool), client)
        await catalog.refresh()
        first = await _stored(mcp_pool)
        assert first is not None and first["names"] == kept

        # Stale, so the next refresh syncs again and meets the same records.
        await mcp_pool.execute(
            "UPDATE agent_mcp_catalog_snapshots SET synced_at = synced_at - interval '2 days'"
        )
        await catalog.refresh()
        second = await _stored(mcp_pool)

    assert fetches == 2
    assert second["names"] == kept and second["generation"] > first["generation"]
    listed = catalog.search(limit=100)["entries"]
    assert sorted(entry["name"] for entry in listed) == kept
    by_name = {entry["name"]: entry for entry in listed}
    assert by_name["com.example/nul-title"]["label"] == "nul \ufffd title"
    assert by_name["com.example/surrogate-description"]["description"] == "lone \ufffd surrogate"
    # Its only address is refused, so it is listed with nothing to import.
    assert by_name["com.example/nul-address"]["configurations"] == []

    async with httpx.AsyncClient(transport=httpx.MockTransport(_unreachable)) as client:
        restarted = McpCatalog(PostgresMcpCatalogRepository(mcp_pool), client)
        await restarted.refresh()
    assert restarted.search(limit=100)["entries"] == listed
