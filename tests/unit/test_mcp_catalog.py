"""Directory sync stays complete, durable and independent of MCP connections."""

from __future__ import annotations

import asyncio
import gc
import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api.mcp_connections import router
from cloud_agent.mcp.catalog import _RECOMMENDED_RANK, McpCatalog, catalog_entry, fetch_catalog
from cloud_agent.mcp.config_import import parse_import
from cloud_agent.ports.mcp_catalog import McpCatalogSave, McpCatalogSync, StoredMcpCatalog
from cloud_agent.settings import number_setting

_REGISTRY = "https://registry.modelcontextprotocol.io"


def record(name="com.example/docs", *, status="active", **server):
    return {
        "server": {
            "name": name,
            "title": "Docs",
            "description": "Team knowledge",
            "version": "1.2.3",
            **server,
        },
        "_meta": {
            "io.modelcontextprotocol.registry/official": {"status": status, "isLatest": True}
        },
    }


def sync(
    registry_url: str = _REGISTRY, *, revision: int = 1, generation: int = 1
) -> McpCatalogSync:
    return McpCatalogSync(registry_url, revision, generation)


def stored(snapshot):
    """A snapshot as the repository stores it: its entries and its whole source fence."""
    return {"registry_url": None, "settings_revision": None, "generation": 0, **snapshot}


def jsonb_text(value) -> str:
    """``value`` as Postgres renders a jsonb: keys by length then bytes, spaced separators."""
    if isinstance(value, dict):
        items = sorted(value.items(), key=lambda item: (len(item[0].encode()), item[0].encode()))
        pairs = (f"{json.dumps(key, ensure_ascii=False)}: {jsonb_text(v)}" for key, v in items)
        return "{" + ", ".join(pairs) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(map(jsonb_text, value)) + "]"
    return json.dumps(value, ensure_ascii=False)


def read(snapshot):
    """One read of the stored snapshot (or of none), delivering an entry per batch."""

    @asynccontextmanager
    async def opened():
        if snapshot is None:
            yield None
            return
        fields = stored(snapshot)

        async def batches():
            for entry in fields["entries"]:
                text = jsonb_text(entry).encode()
                yield [(text, entry["name"], entry["label"], entry["description"])]

        yield StoredMcpCatalog(
            synced_at=fields["synced_at"],
            registry_url=fields["registry_url"],
            settings_revision=fields["settings_revision"],
            generation=fields["generation"],
            batches=batches(),
        )

    return opened()


def held(catalog):
    """What the catalog holds, in the shape the repository stores it."""
    snapshot = catalog.snapshot
    return {
        "entries": [snapshot.entry(position) for position in range(snapshot.size)],
        "synced_at": snapshot.synced_at,
        "registry_url": snapshot.registry_url,
        "settings_revision": snapshot.settings_revision,
        "generation": snapshot.generation,
    }


def fresh(entries):
    """A stored snapshot of ``entries`` that a restart reuses without a sync."""
    return {
        "entries": entries,
        "synced_at": datetime.now(UTC),
        "registry_url": _REGISTRY,
        "settings_revision": 1,
        "generation": 1,
    }


def holding(entries):
    """A catalog that has loaded a fresh stored snapshot of ``entries``, as a restart does."""
    catalog = McpCatalog(repository(fresh(entries)), AsyncMock())
    asyncio.run(catalog.refresh())
    return catalog


def repository(snapshot, *, source: McpCatalogSync | None = None):
    repo = AsyncMock()
    repo.read_mcp_catalog = MagicMock(side_effect=lambda: read(snapshot))
    authority = source or sync()
    repo.begin_mcp_catalog_sync.return_value = authority
    repo.save_mcp_catalog.return_value = McpCatalogSave(
        datetime.now(UTC),
        authority.registry_url,
        authority.settings_revision,
    )
    return repo


def test_missing_title_uses_publisher_for_generic_mcp_name():
    entry = catalog_entry(record("com.notion/mcp", title=None))
    assert entry["label"] == "Notion"
    assert entry["name"] == "com.notion/mcp"


def test_catalog_preserves_a_usable_public_icon_and_ignores_invalid_metadata():
    entry = catalog_entry(
        record(
            icons=[
                {"src": "https://127.0.0.1/private.svg"},
                {"src": "data:image/svg+xml,untrusted"},
                {"src": "https://example.com/dark.svg", "theme": "dark"},
                {"src": "https://example.com/tiny.png", "sizes": ["16x16"]},
                {"src": "https://example.com/icon.png", "sizes": ["96x96"]},
            ]
        )
    )
    assert entry["icon_url"] == "https://example.com/icon.png"
    assert catalog_entry(record(icons="invalid"))["icon_url"] is None


def test_registry_metadata_cannot_amplify_one_url_across_unbounded_configurations():
    oversized_url = "https://docs.example.com/" + "x" * 9_000
    headers = [{"name": f"X-Api-Key-{index}"} for index in range(1_000)]

    long_url_entry = catalog_entry(
        record(
            remotes=[
                {
                    "type": "streamable-http",
                    "url": oversized_url,
                    "headers": [{"name": "Authorization"}],
                }
            ]
        )
    )
    excess_headers_entry = catalog_entry(
        record(
            remotes=[
                {
                    "type": "streamable-http",
                    "url": "https://docs.example.com/mcp",
                    "headers": headers,
                }
            ]
        )
    )

    assert long_url_entry is not None
    assert long_url_entry["configurations"] == []
    assert excess_headers_entry is not None
    assert excess_headers_entry["configurations"] == []


def test_recommended_view_uses_exact_publishers():
    def entry(name, title="Docs", *, supported=True):
        remotes = [{"type": "streamable-http", "url": "https://docs.example.com/mcp"}]
        return catalog_entry(record(name, title=title, remotes=remotes if supported else []))

    # In the order a sync stores them, with a copycat display name and a known
    # publisher whose current recipe cannot be generated.
    catalog = holding(
        [
            entry("io.github.github/github-mcp-server", "GitHub"),
            entry("io.github.upstash/context7", "Context7"),
            entry("app.linear/linear", "Linear"),
            entry("com.notion/mcp", "Notion", supported=False),
            entry("com.example/github", "GitHub"),
        ]
    )
    first = catalog.search(limit=2, recommended=True)
    assert [e["name"] for e in first["entries"]] == [
        "io.github.github/github-mcp-server",
        "io.github.upstash/context7",
    ]
    assert first["total"] == 3
    assert first["next_offset"] == 2
    assert catalog.search(offset=2, recommended=True)["entries"][0]["name"] == "app.linear/linear"
    assert catalog.search()["total"] == 5
    assert catalog.search("com.example/github")["total"] == 1


def test_remote_choices_and_secret_headers_round_trip_through_importer():
    entry = catalog_entry(
        record(
            remotes=[
                {"type": "streamable-http", "url": "https://docs.example.com/mcp"},
                {"type": "sse", "url": "https://docs.example.com/sse"},
                {
                    "type": "streamable-http",
                    "url": "https://docs.example.com/private",
                    "headers": [
                        {
                            "name": "Authorization",
                            "isRequired": True,
                            "isSecret": True,
                            "value": "Bearer {token}",
                        },
                    ],
                },
            ]
        )
    )
    # The HTTP+SSE remote is not offered: the platform speaks Streamable HTTP only.
    assert entry and len(entry["configurations"]) == 2
    assert not any("/sse" in option["json"] for option in entry["configurations"])
    drafts = [parse_import(option["json"]).drafts[0] for option in entry["configurations"]]
    assert [str(draft.transport) for draft in drafts] == [
        "streamable-http",
        "streamable-http",
    ]
    assert drafts[-1].header_auth.scheme == "Bearer"
    assert drafts[-1].secrets[0].value is None


@pytest.mark.parametrize(
    "remote",
    [
        {"type": "streamable-http", "url": "http://docs.example.com/mcp"},
        {"type": "streamable-http", "url": "https://127.0.0.1/mcp"},
        {"type": "streamable-http", "url": "https://docs.example.com/{tenant}"},
        {
            "type": "streamable-http",
            "url": "https://docs.example.com/mcp",
            "headers": [
                {"name": "X-Region", "isRequired": True, "value": "us-east"},
            ],
        },
        {
            "type": "streamable-http",
            "url": "https://docs.example.com/mcp",
            "headers": [
                {"name": "Authorization", "isRequired": True},
                {"name": "X-Key", "isRequired": True},
            ],
        },
    ],
)
def test_incomplete_or_unsupported_recipes_are_listed_without_a_broken_install(remote):
    entry = catalog_entry(record(remotes=[remote]))
    assert entry and entry["configurations"] == []


def test_package_is_pinned_and_uses_existing_location_and_secret_flow():
    entry = catalog_entry(
        record(
            packages=[
                {
                    "registryType": "npm",
                    "identifier": "@example/docs",
                    "version": "1.2.3",
                    "transport": {"type": "stdio"},
                    "environmentVariables": [
                        {"name": "API_KEY", "isRequired": True, "isSecret": True}
                    ],
                }
            ]
        )
    )
    draft = parse_import(entry["configurations"][0]["json"]).drafts[0]
    assert draft.location == "sandbox"
    assert draft.launch.args == ("-y", "@example/docs@1.2.3")
    assert draft.secrets[0].name == "API_KEY"
    assert draft.secrets[0].value is None


def test_required_package_arguments_are_not_silently_dropped():
    entry = catalog_entry(
        record(
            packages=[
                {
                    "registryType": "npm",
                    "identifier": "@example/docs",
                    "version": "1.2.3",
                    "transport": {"type": "stdio"},
                    "packageArguments": [{"type": "positional", "isRequired": True}],
                }
            ]
        )
    )
    assert not entry["configurations"]


async def test_paginated_latest_sync_filters_inactive_and_retains_later_pages():
    requests = []

    def handle(request):
        requests.append(request)
        if "cursor" not in request.url.params:
            return httpx.Response(
                200,
                json={
                    "servers": [record(), record("com.example/old", status="deleted")],
                    "metadata": {"nextCursor": "opaque:+/cursor"},
                },
            )
        assert request.url.params["cursor"] == "opaque:+/cursor"
        return httpx.Response(200, json={"servers": [record("com.example/second")], "metadata": {}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        entries = await fetch_catalog(client)
    assert {entry["name"] for entry in entries} == {"com.example/docs", "com.example/second"}
    assert all(request.url.params["version"] == "latest" for request in requests)


async def test_a_sync_stores_the_recommended_servers_in_editorial_order():
    remotes = [{"type": "streamable-http", "url": "https://docs.example.com/mcp"}]
    servers = [
        record("com.example/github", title="GitHub", remotes=remotes),
        record("app.linear/linear", title="Linear", remotes=remotes),
        record("io.github.upstash/context7", title="Context7", remotes=remotes),
        record("io.github.github/github-mcp-server", title="GitHub", remotes=remotes),
    ]

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, json={"servers": servers, "metadata": {}})
        )
    ) as client:
        entries = await fetch_catalog(client)

    assert [entry["name"] for entry in entries] == [
        "io.github.github/github-mcp-server",
        "io.github.upstash/context7",
        "app.linear/linear",
        "com.example/github",
    ]


async def test_malformed_records_and_nested_shapes_do_not_hide_valid_entries():
    malformed = [
        None,
        [],
        {"_meta": []},
        {"_meta": {"io.modelcontextprotocol.registry/official": []}},
        {
            "_meta": {
                "io.modelcontextprotocol.registry/official": {
                    "status": "active",
                    "isLatest": True,
                }
            },
            "server": [],
        },
    ]
    valid_with_bad_repository = record("com.example/bad-repository", repository="bad")
    valid_with_bad_optional_shapes = record(
        "com.example/bad-optional-shapes",
        icons=[{"src": "https://example.com/icon.png", "mimeType": []}],
        remotes=[{"type": [], "url": "https://example.com/mcp"}],
        packages=[
            {
                "registryType": "npm",
                "identifier": "example",
                "version": "1.0.0",
                "transport": {"type": "stdio"},
                "registryBaseUrl": 123,
            }
        ],
    )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(
                200,
                json={
                    "servers": [
                        *malformed,
                        record("com.example/valid"),
                        valid_with_bad_repository,
                        valid_with_bad_optional_shapes,
                    ],
                    "metadata": {},
                },
            )
        )
    ) as client:
        entries = await fetch_catalog(client)

    assert [entry["name"] for entry in entries] == [
        "com.example/bad-optional-shapes",
        "com.example/bad-repository",
        "com.example/valid",
    ]
    assert entries[0]["configurations"] == []
    assert entries[0]["icon_url"] is None
    assert entries[1]["website_url"] is None


@pytest.mark.parametrize("failure", ["http", "cursor", "empty"])
async def test_failed_sync_keeps_durable_snapshot_and_does_not_publish_partial_results(failure):
    old = {
        "entries": [catalog_entry(record())],
        "synced_at": datetime.now(UTC) - timedelta(hours=3),
    }
    repo = repository(old)

    def handle(request):
        if failure == "empty":
            return httpx.Response(200, json={"servers": [], "metadata": {}})
        if failure == "http" and "cursor" in request.url.params:
            return httpx.Response(503)
        return httpx.Response(
            200, json={"servers": [record("com.example/new")], "metadata": {"nextCursor": "same"}}
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        catalog = McpCatalog(repo, client)
        with pytest.raises((httpx.HTTPError, ValueError)):
            await catalog.refresh()
        assert held(catalog) == stored(old)
        assert catalog.search()["stale"] is True
        repo.save_mcp_catalog.assert_not_called()


@pytest.mark.parametrize("cursor", [0, False, [], {}])
async def test_falsey_non_string_cursor_keeps_snapshot_and_restarts_scan(cursor):
    old = {
        "entries": [catalog_entry(record("com.example/old"))],
        "synced_at": datetime.now(UTC) - timedelta(hours=3),
    }
    repo = repository(old)
    requests = []

    def handle(request):
        requests.append(request.url.params.get("cursor"))
        return httpx.Response(
            200,
            json={
                "servers": [record("com.example/partial")],
                "metadata": {"nextCursor": cursor},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        catalog = McpCatalog(repo, client)
        with pytest.raises(ValueError, match="Invalid Registry cursor"):
            await catalog.refresh()
        with pytest.raises(ValueError, match="Invalid Registry cursor"):
            await catalog.refresh()

    assert requests == [None, None]
    assert held(catalog) == stored(old)
    repo.save_mcp_catalog.assert_not_called()


@pytest.mark.parametrize("terminal", [True, False])
async def test_registry_page_limit_accepts_only_a_terminal_last_page(terminal, monkeypatch):
    from cloud_agent.mcp import catalog as catalog_module

    # A first scan's floor, lowered so that paging through it stays quick.
    monkeypatch.setattr(catalog_module, "_MAX_PAGES", 1_000)
    limit = catalog_module._MAX_PAGES
    pages = 0

    def handle(_request):
        nonlocal pages
        pages += 1
        metadata = {} if terminal and pages == limit else {"nextCursor": f"cursor-{pages}"}
        return httpx.Response(
            200,
            json={"servers": [record(f"com.example/page-{pages}")], "metadata": metadata},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        if terminal:
            entries = await fetch_catalog(client)
            assert len(entries) == limit
        else:
            with pytest.raises(ValueError, match="Registry exceeded page limit"):
                await fetch_catalog(client)

    assert pages == limit


async def test_resumable_checkpoint_has_an_aggregate_memory_bound(monkeypatch):
    from cloud_agent.mcp import catalog as catalog_module

    monkeypatch.setattr(catalog_module, "_MAX_CHECKPOINT_BYTES", 900)
    cursors = []

    def handle(request):
        cursor = request.url.params.get("cursor")
        cursors.append(cursor)
        page = 1 if cursor is None else 2
        return httpx.Response(
            200,
            json={
                "servers": [record(f"com.example/page-{page}", description="x" * 300)],
                "metadata": {"nextCursor": f"cursor-{page}"},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        catalog = McpCatalog(repository(None), client)
        with pytest.raises(ValueError, match="checkpoint exceeded size limit"):
            await catalog.refresh()
        with pytest.raises(ValueError, match="checkpoint exceeded size limit"):
            await catalog.refresh()

    # Exceeding the bound releases the retained pages; a retry starts at page one.
    assert cursors == [None, "cursor-1", None, "cursor-1"]


async def test_oversized_normalized_page_stops_before_processing_every_record(monkeypatch):
    from cloud_agent.mcp import catalog as catalog_module

    monkeypatch.setattr(catalog_module, "_MAX_CHECKPOINT_BYTES", 2_500)
    original = catalog_module.catalog_entry
    processed = 0

    def tracked(record):
        nonlocal processed
        processed += 1
        return original(record)

    monkeypatch.setattr(catalog_module, "catalog_entry", tracked)
    records = [record(f"com.example/page-{index}", description="x" * 300) for index in range(20)]

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, json={"servers": records, "metadata": {}})
        )
    ) as client:
        with pytest.raises(ValueError, match="checkpoint exceeded size limit"):
            await fetch_catalog(client)

    assert 1 < processed < len(records)


async def test_a_directory_the_size_of_the_public_registry_completes(monkeypatch):
    """On 2026-12-10 the public Registry listed 86,227 active servers in 876 pages: 66 MiB as a
    scan counts them, each entry's compact JSON plus 256 bytes. A scan then held at most 64 MiB,
    so every sync failed at the 83,562nd server: a new deployment never got a directory, and an
    existing one kept an ever older copy.

    Each server here stands in for one at least as large as the Registry's average, so the scan
    holds what that directory holds without normalizing 87,600 records.
    """
    from cloud_agent.mcp import catalog as catalog_module

    average = catalog_entry(
        record(
            description="Search, read and update the team knowledge base: pages and comments.",
            websiteUrl="https://docs.example.com",
            remotes=[{"type": "streamable-http", "url": "https://docs.example.com/mcp"}],
            packages=[
                {
                    "registryType": "npm",
                    "identifier": "@example/docs-mcp",
                    "version": "1.2.3",
                    "transport": {"type": "stdio"},
                }
            ],
        )
    )
    # The Registry's entries averaged 802 bytes as the bound counts them.
    assert len(json.dumps(average, separators=(",", ":"))) + 256 >= 802
    monkeypatch.setattr(
        catalog_module,
        "catalog_entry",
        lambda listed: {**average, "name": listed["server"]["name"]},
    )

    def handle(request):
        page = int(request.url.params.get("cursor") or 0)
        servers = [{"server": {"name": f"com.example/{page}-{index}"}} for index in range(100)]
        metadata = {"nextCursor": str(page + 1)} if page < 875 else {}
        return httpx.Response(200, json={"servers": servers, "metadata": metadata})

    checkpoint = catalog_module._CatalogFetchCheckpoint(catalog_module.REGISTRY_URL)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        entries = await fetch_catalog(client, checkpoint=checkpoint)

    assert (checkpoint.pages, len(entries)) == (876, 87_600)
    # And the Registry can double before a sync gives up.
    assert 2 * len(entries) <= catalog_module._MAX_CHECKPOINT_ENTRIES
    assert 2 * checkpoint.entry_bytes <= catalog_module._MAX_CHECKPOINT_BYTES
    assert 2 * checkpoint.pages <= catalog_module._MAX_PAGES


@pytest.mark.parametrize(
    ("saved", "listed", "completes"),
    [(6, 9, True), (6, 13, False), (0, 9, False)],
    ids=["grown-past-the-floors", "past-twice-the-saved-directory", "first-scan"],
)
async def test_a_scan_may_hold_twice_the_directory_it_would_replace(
    monkeypatch, saved, listed, completes
):
    """Fixed bounds were sizes the Registry grows into: at 7,000 to 10,000 servers a week it
    reaches 300,000 servers and 192 MiB within months. Twice the saved directory grows with it,
    and still stops a Registry that lists more than that. A first scan has nothing saved to
    compare with, and stops at the floors: lowered here to four entries and 2,000 bytes."""
    from cloud_agent.mcp import catalog as catalog_module

    monkeypatch.setattr(catalog_module, "_MAX_CHECKPOINT_ENTRIES", 4)
    monkeypatch.setattr(catalog_module, "_MAX_CHECKPOINT_BYTES", 2_000)
    old = {
        "entries": [catalog_entry(record(f"com.example/saved-{index}")) for index in range(saved)],
        "synced_at": datetime.now(UTC) - timedelta(hours=3),
    }
    repo = repository(old if saved else None)
    servers = [record(f"com.example/listed-{index}") for index in range(listed)]
    registry = httpx.MockTransport(
        lambda _: httpx.Response(200, json={"servers": servers, "metadata": {}})
    )
    async with httpx.AsyncClient(transport=registry) as client:
        catalog = McpCatalog(repo, client)
        if completes:
            await catalog.refresh()
        else:
            with pytest.raises(ValueError, match="checkpoint exceeded size limit"):
                await catalog.refresh()

    names = {entry["name"] for entry in held(catalog)["entries"]} if catalog.snapshot else set()
    if completes:
        assert names == {server["server"]["name"] for server in servers}
        repo.save_mcp_catalog.assert_awaited_once()
    else:
        assert names == {entry["name"] for entry in old["entries"]}
        repo.save_mcp_catalog.assert_not_called()


async def test_transient_page_failure_resumes_without_publishing_partial_results():
    old = {
        "entries": [catalog_entry(record("com.example/old"))],
        "synced_at": datetime.now(UTC) - timedelta(hours=3),
    }
    repo = repository(old)
    first_sync = sync(generation=1)
    repo.begin_mcp_catalog_sync.side_effect = [first_sync, sync(generation=2)]
    cursors = []
    fail_once = True

    def handle(request):
        nonlocal fail_once
        cursor = request.url.params.get("cursor")
        cursors.append(cursor)
        if cursor is None:
            return httpx.Response(
                200,
                json={
                    "servers": [record("com.example/first")],
                    "metadata": {"nextCursor": "continue-here"},
                },
            )
        assert cursor == "continue-here"
        if fail_once:
            fail_once = False
            raise httpx.ReadTimeout("transient Registry timeout", request=request)
        return httpx.Response(
            200,
            json={"servers": [record("com.example/second")], "metadata": {}},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        catalog = McpCatalog(repo, client)
        with pytest.raises(httpx.ReadTimeout):
            await catalog.refresh()
        assert held(catalog) == stored(old)
        repo.save_mcp_catalog.assert_not_called()

        await catalog.refresh()

    assert cursors == [None, "continue-here", "continue-here"]
    assert {entry["name"] for entry in held(catalog)["entries"]} == {
        "com.example/first",
        "com.example/second",
    }
    repo.save_mcp_catalog.assert_awaited_once()
    assert repo.save_mcp_catalog.await_args.args[1] == first_sync


async def test_a_scan_that_read_further_before_its_time_ran_out_is_unfinished(monkeypatch):
    """Only an attempt that read a page has not failed; the next one reads on from there."""
    from cloud_agent.mcp import catalog as catalog_module

    remotes = [{"type": "streamable-http", "url": "https://docs.example.com/mcp"}]
    stalled = {3}
    requested = []

    async def handle(request):
        page = int(request.url.params.get("cursor") or 0)
        requested.append(page)
        if page in stalled:
            await asyncio.Event().wait()  # past the scan's time
        servers = [record(f"com.example/{page}-{index}", remotes=remotes) for index in range(2)]
        cursor = str(page + 1) if page < 5 else None
        return httpx.Response(200, json={"servers": servers, "metadata": {"nextCursor": cursor}})

    monkeypatch.setattr(
        catalog_module,
        "number_setting",
        lambda name: 0.5 if name == "mcp_catalog_sync_timeout_s" else number_setting(name),
    )
    checkpoint = catalog_module._CatalogFetchCheckpoint(catalog_module.REGISTRY_URL)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(catalog_module._ScanUnfinished):
            await fetch_catalog(client, checkpoint=checkpoint)
        # Nothing read before the time ran out: a failure, which the sync backs off from.
        with pytest.raises(TimeoutError) as raised:
            await fetch_catalog(client, checkpoint=checkpoint)
        assert not isinstance(raised.value, catalog_module._ScanUnfinished)
        stalled.clear()
        entries = await fetch_catalog(client, checkpoint=checkpoint)

    assert requested == [0, 1, 2, 3, 3, 3, 4, 5]
    assert len(entries) == 12


async def test_registry_change_discards_an_incomplete_checkpoint():
    old = {
        "entries": [catalog_entry(record("com.example/old"))],
        "synced_at": datetime.now(UTC) - timedelta(hours=3),
    }
    repo = repository(old)
    repo.read_mcp_catalog.side_effect = lambda: read(old)
    repo.begin_mcp_catalog_sync.side_effect = [
        sync("https://registry-one.example", revision=1, generation=1),
        sync("https://registry-two.example", revision=2, generation=2),
    ]
    requests = []

    def handle(request):
        cursor = request.url.params.get("cursor")
        requests.append((request.url.host, cursor))
        if request.url.host == "registry-one.example":
            if cursor is None:
                return httpx.Response(
                    200,
                    json={
                        "servers": [record("com.example/partial")],
                        "metadata": {"nextCursor": "old-source-cursor"},
                    },
                )
            raise httpx.ReadTimeout("old Registry timeout", request=request)
        assert request.url.host == "registry-two.example"
        assert cursor is None
        return httpx.Response(
            200,
            json={"servers": [record("com.example/replacement")], "metadata": {}},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        catalog = McpCatalog(repo, client)
        with pytest.raises(httpx.ReadTimeout):
            await catalog.refresh()
        await catalog.refresh()

    assert requests == [
        ("registry-one.example", None),
        ("registry-one.example", "old-source-cursor"),
        ("registry-two.example", None),
    ]
    assert [entry["name"] for entry in held(catalog)["entries"]] == ["com.example/replacement"]


async def test_completed_fetch_retries_storage_commit_without_refetching():
    old = {
        "entries": [catalog_entry(record("com.example/old"))],
        "synced_at": datetime.now(UTC) - timedelta(hours=3),
    }
    repo = repository(old)
    repo.save_mcp_catalog.side_effect = [
        TimeoutError("database timeout"),
        McpCatalogSave(datetime.now(UTC), _REGISTRY, 1),
    ]
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(
            200,
            json={"servers": [record("com.example/new")], "metadata": {}},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        catalog = McpCatalog(repo, client)
        with pytest.raises(TimeoutError, match="database timeout"):
            await catalog.refresh()
        assert held(catalog) == stored(old)

        await catalog.refresh()

    assert len(requests) == 1
    assert held(catalog)["entries"][0]["name"] == "com.example/new"
    assert repo.save_mcp_catalog.await_count == 2


def _storage_timeout(seconds):
    return lambda name: seconds if name == "mcp_catalog_storage_timeout_s" else number_setting(name)


async def test_a_directory_loads_in_as_many_round_trips_as_it_takes(monkeypatch):
    """Each batch a read delivers is a round trip to the database, and the storage timeout
    bounds each one. Over the whole read, it was a size the directory grows into: past it, a
    restart could never load the directory again."""
    from cloud_agent.mcp import catalog as catalog_module

    monkeypatch.setattr(catalog_module, "number_setting", _storage_timeout(0.5))
    entries = [catalog_entry(record(f"com.example/{index:02}")) for index in range(16)]

    @asynccontextmanager
    async def slow_read():
        async def batches():
            for entry in entries:
                await asyncio.sleep(0.04)  # one round trip, far inside the timeout
                text = jsonb_text(entry).encode()
                yield [(text, entry["name"], entry["label"], entry["description"])]

        yield StoredMcpCatalog(datetime.now(UTC), _REGISTRY, 1, 1, batches())

    repo = repository(None)
    repo.read_mcp_catalog = MagicMock(side_effect=slow_read)
    catalog = McpCatalog(repo, AsyncMock())
    await catalog.refresh()

    # Sixteen round trips, 0.64 s in all: more than the timeout, and none near it.
    assert catalog.search()["total"] == 16


async def test_a_directory_saves_in_as_many_round_trips_as_it_takes(monkeypatch):
    """A save writes the entries in order, a batch per round trip, and the storage timeout
    bounds each round trip rather than the whole save."""
    from cloud_agent.mcp import catalog as catalog_module

    monkeypatch.setattr(catalog_module, "number_setting", _storage_timeout(0.5))
    monkeypatch.setattr(catalog_module, "_BATCH", 2)
    servers = [record(f"com.example/{index:02}") for index in range(32)]
    written = []

    async def save(batches, source):
        for batch in batches:
            await asyncio.sleep(0.04)  # one round trip, far inside the timeout
            written.append(list(batch))
        return McpCatalogSave(datetime.now(UTC), source.registry_url, source.settings_revision)

    repo = repository(None)
    repo.save_mcp_catalog.side_effect = save
    registry = httpx.MockTransport(
        lambda _: httpx.Response(200, json={"servers": servers, "metadata": {}})
    )
    async with httpx.AsyncClient(transport=registry) as client:
        catalog = McpCatalog(repo, client)
        await catalog.refresh()

    # Sixteen round trips of two entries, 0.64 s in all.
    assert [len(batch) for batch in written] == [2] * 16
    names = [json.loads(entry)["name"] for batch in written for entry in batch]
    assert names == [server["server"]["name"] for server in servers]
    assert catalog.search()["total"] == 32


def test_a_save_batch_ends_at_its_entry_limit_or_once_its_json_reaches_the_byte_limit(
    monkeypatch,
):
    from cloud_agent.mcp import catalog as catalog_module

    entries = catalog_module.CatalogEntries()
    for index in range(5):
        entries.append(
            json.dumps({"name": f"com.example/{index}"}).encode(), b"", recommended=False
        )
    monkeypatch.setattr(catalog_module, "_BATCH", 2)
    assert [[json.loads(entry)["name"] for entry in batch] for batch in entries.batches()] == [
        ["com.example/0", "com.example/1"],
        ["com.example/2", "com.example/3"],
        ["com.example/4"],
    ]
    monkeypatch.setattr(catalog_module, "_BATCH_BYTES", 1)
    assert [len(batch) for batch in entries.batches()] == [1, 1, 1, 1, 1]


async def test_a_refresh_keeps_the_directory_it_holds_instead_of_loading_it_again():
    """Each refresh reads the saved directory's header, and loads its entries only when another
    process saved them: indexing the whole directory again every hour would only rebuild it."""
    repo = repository(fresh([catalog_entry(record())]))
    catalog = McpCatalog(repo, AsyncMock())
    await catalog.refresh()
    snapshot = catalog.snapshot
    await catalog.refresh()

    assert catalog.snapshot.buffer is snapshot.buffer
    assert repo.read_mcp_catalog.call_count == 2


async def test_the_saved_row_says_when_the_directory_a_process_holds_is_stale():
    """Every process reads the same row, so it decides staleness, not what a process holds."""
    saved = fresh([catalog_entry(record())])
    repo = repository(saved)
    registry = httpx.MockTransport(
        lambda _: httpx.Response(200, json={"servers": [record("com.example/new")], "metadata": {}})
    )
    async with httpx.AsyncClient(transport=registry) as client:
        catalog = McpCatalog(repo, client)
        await catalog.refresh()
        repo.save_mcp_catalog.assert_not_called()

        saved["synced_at"] -= timedelta(days=2)
        await catalog.refresh()

    repo.save_mcp_catalog.assert_called_once()


async def test_rejected_older_write_exposes_the_durable_winner_not_the_local_scan():
    old = {
        "entries": [catalog_entry(record("com.example/old"))],
        "synced_at": datetime.now(UTC) - timedelta(hours=3),
    }
    winner = {
        "entries": [catalog_entry(record("com.example/winner"))],
        "synced_at": datetime.now(UTC) + timedelta(seconds=1),
        "registry_url": _REGISTRY,
        "settings_revision": 1,
        "generation": 2,
    }
    repo = repository(old)
    repo.read_mcp_catalog.side_effect = [read(old), read(winner)]
    repo.save_mcp_catalog.return_value = McpCatalogSave(None, _REGISTRY, 1)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(
                200,
                json={"servers": [record("com.example/loser")], "metadata": {}},
            )
        )
    ) as client:
        catalog = McpCatalog(repo, client)
        await catalog.refresh()

    assert held(catalog) == winner
    assert catalog.search()["entries"][0]["name"] == "com.example/winner"
    assert repo.read_mcp_catalog.call_count == 2
    repo.save_mcp_catalog.assert_awaited_once()


async def test_rejected_scan_does_not_adopt_an_intermediate_registry_winner():
    registry_a = "https://registry-a.example"
    registry_b = "https://registry-b.example"
    registry_c = "https://registry-c.example"
    old = {
        "entries": [catalog_entry(record("com.example/old"))],
        "synced_at": datetime.now(UTC) - timedelta(hours=3),
        "registry_url": registry_a,
        "settings_revision": 1,
        "generation": 0,
    }
    intermediate_winner = {
        "entries": [catalog_entry(record("com.example/intermediate"))],
        "synced_at": datetime.now(UTC),
        "registry_url": registry_b,
        "settings_revision": 2,
        "generation": 2,
    }
    repo = repository(old, source=sync(registry_a, revision=1, generation=1))
    repo.read_mcp_catalog.side_effect = [
        read(old),
        read(intermediate_winner),
        read(intermediate_winner),
    ]
    repo.begin_mcp_catalog_sync.side_effect = [
        sync(registry_a, revision=1, generation=1),
        sync(registry_c, revision=3, generation=3),
    ]
    repo.save_mcp_catalog.side_effect = [
        McpCatalogSave(None, registry_c, 3),
        McpCatalogSave(datetime.now(UTC), registry_c, 3),
    ]
    requests = []

    def handle(request):
        requests.append(request.url.host)
        name = "com.example/a" if request.url.host == "registry-a.example" else "com.example/c"
        return httpx.Response(200, json={"servers": [record(name)], "metadata": {}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        catalog = McpCatalog(repo, client)
        with pytest.raises(RuntimeError, match="source fence changed"):
            await catalog.refresh()
        assert held(catalog) == stored(old)
        await catalog.refresh()

    assert requests == ["registry-a.example", "registry-c.example"]
    assert catalog.snapshot.registry_url == registry_c
    assert [entry["name"] for entry in held(catalog)["entries"]] == ["com.example/c"]


@pytest.mark.parametrize("fresh", [False, True])
async def test_invalid_registry_setting_keeps_the_durable_snapshot(fresh):
    cached = {
        "entries": [catalog_entry(record("com.example/cached"))],
        "synced_at": datetime.now(UTC) - (timedelta() if fresh else timedelta(hours=3)),
    }
    repo = repository(cached, source=sync("http://private.example"))
    client = AsyncMock()

    catalog = McpCatalog(repo, client)

    with pytest.raises(ValueError, match="public HTTPS"):
        await catalog.refresh()
    assert held(catalog) == stored(cached)
    assert catalog.search()["entries"][0]["name"] == "com.example/cached"
    repo.save_mcp_catalog.assert_not_called()
    client.stream.assert_not_called()


async def test_restart_uses_fresh_cache_without_network_and_searches_locally():
    cached = {
        "entries": [catalog_entry(record())],
        "synced_at": datetime.now(UTC),
        "registry_url": _REGISTRY,
        "settings_revision": 1,
        "generation": 1,
    }
    repo = repository(cached)
    client = AsyncMock()
    catalog = McpCatalog(repo, client)
    await catalog.refresh()
    assert catalog.search("EXAMPLE knowledge")["total"] == 1
    assert catalog.search("absent")["total"] == 0
    client.stream.assert_not_called()
    repo.save_mcp_catalog.assert_not_called()


async def test_saved_registry_url_replaces_fresh_catalog_on_next_refresh(monkeypatch):
    from cloud_agent.mcp import catalog as catalog_module

    monkeypatch.setattr(
        catalog_module,
        "number_setting",
        lambda name: 7 if name == "mcp_catalog_request_timeout_s" else number_setting(name),
    )
    cached = {
        "entries": [catalog_entry(record())],
        "synced_at": datetime.now(UTC),
        "registry_url": _REGISTRY,
        "settings_revision": 1,
        "generation": 1,
    }
    repo = repository(cached)
    repo.begin_mcp_catalog_sync.side_effect = [
        sync(),
        sync("https://registry.example", revision=2, generation=3),
    ]
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(200, json={"servers": [record("com.example/new")], "metadata": {}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
        catalog = McpCatalog(repo, http)
        await catalog.refresh()
        assert not requests
        await catalog.refresh()
    assert str(requests[0].url).startswith("https://registry.example/v0.1/servers")
    assert requests[0].extensions["timeout"]["read"] == 7
    assert catalog.search()["entries"][0]["name"] == "com.example/new"


async def test_full_refresh_removes_deleted_entries_and_commits_before_serving():
    repo = repository(
        {
            "entries": [catalog_entry(record())],
            "synced_at": datetime.now(UTC) - timedelta(hours=2),
            "registry_url": _REGISTRY,
            "settings_revision": 1,
            "generation": 1,
        }
    )
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(
                200,
                json={
                    "servers": [record(status="deleted"), record("com.example/new")],
                    "metadata": {},
                },
            )
        )
    ) as client:
        catalog = McpCatalog(repo, client)
        await catalog.refresh()
    assert [entry["name"] for entry in catalog.search()["entries"]] == ["com.example/new"]
    repo.save_mcp_catalog.assert_awaited_once()


async def test_background_failure_retries_and_shutdown_cancels_cleanly(monkeypatch):
    catalog = McpCatalog(AsyncMock(), AsyncMock())
    catalog.refresh = AsyncMock(side_effect=RuntimeError("registry unavailable"))
    sleep = AsyncMock(side_effect=asyncio.CancelledError)
    monkeypatch.setattr("cloud_agent.mcp.catalog.asyncio.sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        await catalog.run()
    sleep.assert_awaited_once_with(300)


def test_catalog_route_requires_owner_and_validates_pagination():
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[require_agent_owner] = lambda: "owner"
    client = TestClient(app)
    assert client.get("/v1/agent/mcp/catalog").json()["synced_at"] is None
    assert client.get("/v1/agent/mcp/catalog?offset=-1").status_code == 422
    assert client.get("/v1/agent/mcp/catalog?limit=101").status_code == 422
    assert client.get("/v1/agent/mcp/catalog?recommended=unknown").status_code == 422
    app.state.mcp_catalog = holding([catalog_entry(record())])
    assert client.get("/v1/agent/mcp/catalog?recommended=true").json()["total"] == 0
    assert client.get("/v1/agent/mcp/catalog?recommended=false").json()["total"] == 1
    app.dependency_overrides.clear()
    assert client.get("/v1/agent/mcp/catalog").status_code == 401


def searched_before(entries, synced_at, query="", offset=0, limit=24, *, recommended=False):
    """``McpCatalog.search`` as it read a snapshot of decoded entries, before this layout."""
    terms = query.casefold().split()
    matches = [
        entry
        for entry in entries
        if (not recommended or (entry["name"] in _RECOMMENDED_RANK and entry["configurations"]))
        and all(
            term in f"{entry['name']} {entry['label']} {entry['description']}".casefold()
            for term in terms
        )
    ]
    return {
        "entries": matches[offset : offset + limit],
        "total": len(matches),
        "next_offset": offset + limit if offset + limit < len(matches) else None,
        "synced_at": synced_at.isoformat(),
        "stale": (datetime.now(UTC) - synced_at).total_seconds()
        > 2 * number_setting("mcp_catalog_sync_seconds"),
    }


_TEXTS = [
    ("Docs", "Team knowledge"),
    ("STRASSE", "Straße maps for the road"),
    ("İstanbul", "Dotted İ and dotless ı"),  # noqa: RUF001 - casefolding cases
    ("ΣΊΣΥΦΟΣ", "Greek final ς and σ"),  # noqa: RUF001
    ("ﬁle tools", "Ligatures ﬁ and ﬀ"),
    ("Ǆemal", "Titlecase ǅ digraph"),
    ("日本語", "CJK 検索 server"),
    ("🚀 Launch", "Emoji 🚀 in text"),
    ("e\u0301clair", "Combining acute, unlike É"),
    ("Kelvin", "Kelvin sign \u212a and angstrom \u212b"),
    ("Tabs", "tab\tand\nnew line"),
    ("Quotes", 'a "quoted" \\ backslash'),
]
_DIFFERENTIAL_QUERIES = [
    {},
    {"offset": 1},
    {"offset": 7, "limit": 7},
    {"limit": 1},
    {"limit": 100},
    {"offset": 47},
    {"offset": 48},
    {"offset": 100000},
    {"recommended": "true"},
    {"recommended": "true", "offset": 3, "limit": 2},
    {"recommended": "false", "limit": 5},
    {"recommended": "true", "search": "io.github"},
    *(
        {"search": query}
        for query in (
            "docs",
            "DOCS team",
            "strasse",
            "straße",
            "ss",
            "i̇stanbul",
            "İ",
            "ı",  # noqa: RUF001
            "σίσυφοσ",
            "ς",
            "Σ",
            "file",
            "ﬁ",
            "ff",
            "ǆ",
            "dž",
            "日本",
            "検索",
            "🚀",
            "é",
            "e\u0301",
            "k",
            "\u212a",
            "å",
            '"quoted"',
            "\\",
            "new line",
            "\t",
            "github",
            "server-1",
            "com.example/server-12 docs",
            "  docs  ",
            "zzz",
        )
    ),
    {"search": "e", "offset": 2, "limit": 3},
]


@pytest.mark.parametrize("source", ["stored", "fetched"])
def test_catalog_route_serves_byte_for_byte_what_decoded_entries_served(source):
    remotes = [{"type": "streamable-http", "url": "https://docs.example.com/mcp"}]
    names = [*_RECOMMENDED_RANK, *(f"com.example/server-{index}" for index in range(40))]
    servers = [
        record(
            name,
            title=_TEXTS[index % len(_TEXTS)][0],
            description=_TEXTS[index % len(_TEXTS)][1],
            remotes=remotes if index % 3 else [],
        )
        for index, name in enumerate(names)
    ]

    async def load():
        registry = httpx.MockTransport(
            lambda _: httpx.Response(200, json={"servers": servers, "metadata": {}})
        )
        async with httpx.AsyncClient(transport=registry) as client:
            entries = await fetch_catalog(client)
            # A restart reads the stored document; a sync serves what it fetched.
            if source == "stored":
                catalog = McpCatalog(repository(fresh(entries)), client)
                served = json.loads("[" + ", ".join(map(jsonb_text, entries)) + "]")
            else:
                catalog = McpCatalog(repository(None), client)
                served = entries
            await catalog.refresh()
        return catalog, served

    catalog, served = asyncio.run(load())
    before = SimpleNamespace(
        search=lambda query="", offset=0, limit=24, *, recommended=False: searched_before(
            served, catalog.snapshot.synced_at, query, offset, limit, recommended=recommended
        )
    )
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[require_agent_owner] = lambda: "owner"
    client = TestClient(app)
    listed = 0
    for params in _DIFFERENTIAL_QUERIES:
        app.state.mcp_catalog = catalog
        now = client.get("/v1/agent/mcp/catalog", params=params)
        app.state.mcp_catalog = before
        then = client.get("/v1/agent/mcp/catalog", params=params)
        assert now.status_code == then.status_code == 200
        assert now.content == then.content, params
        listed += len(json.loads(now.content)["entries"])
    assert listed > 300  # the queries page through real matches, not empty results


@pytest.mark.parametrize("source", ["stored", "fetched"])
async def test_a_published_snapshot_leaves_the_collector_almost_nothing_to_walk(source):
    remotes = [{"type": "streamable-http", "url": "https://docs.example.com/mcp"}]
    servers = [record(f"com.example/server-{index}", remotes=remotes) for index in range(2_000)]
    registry = httpx.MockTransport(
        lambda _: httpx.Response(200, json={"servers": servers, "metadata": {}})
    )
    async with httpx.AsyncClient(transport=registry) as client:
        entries = await fetch_catalog(client)
        catalog = McpCatalog(repository(fresh(entries) if source == "stored" else None), client)
        gc.collect()
        before = len(gc.get_objects())
        await catalog.refresh()
        gc.collect()
        added = len(gc.get_objects()) - before

    assert catalog.search()["total"] == len(entries) == 2_000
    # Decoded, each entry would add at least a dictionary and a list.
    assert added < 100


async def test_a_scan_in_progress_leaves_the_collector_almost_nothing_to_walk():
    """Pages are encoded as they are checkpointed, so a scan holds no object per entry."""
    from cloud_agent.mcp import catalog as catalog_module

    remotes = [{"type": "streamable-http", "url": "https://docs.example.com/mcp"}]

    def handle(request):
        page = int(request.url.params.get("cursor") or 0)
        if page == 20:
            raise httpx.ReadTimeout("transient Registry timeout", request=request)
        servers = [record(f"com.example/{page}-{index}", remotes=remotes) for index in range(100)]
        return httpx.Response(
            200, json={"servers": servers, "metadata": {"nextCursor": str(page + 1)}}
        )

    checkpoint = catalog_module._CatalogFetchCheckpoint(catalog_module.REGISTRY_URL)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        gc.collect()
        before = len(gc.get_objects())
        with pytest.raises(httpx.ReadTimeout):
            await fetch_catalog(client, checkpoint=checkpoint)
        gc.collect()
        added = len(gc.get_objects()) - before

    assert (checkpoint.pages, len(checkpoint.entries)) == (20, 2_000)
    # As dictionaries, the retained entries alone would add two objects each.
    assert added < 100


async def test_a_name_later_pages_repeat_counts_and_stays_resident_once():
    """The latest record wins, as when entries were replaceable dictionaries; the copies it
    replaced stop counting against the checkpoint bound and stop taking memory."""
    from cloud_agent.mcp import catalog as catalog_module

    interrupted = False

    def handle(request):
        nonlocal interrupted
        page = int(request.url.params.get("cursor") or 0)
        if page == 30 and not interrupted:
            interrupted = True
            raise httpx.ReadTimeout("transient Registry timeout", request=request)
        servers = [record("com.example/repeated", description=f"version {page} " + "x" * 300)]
        if page == 0:
            servers.append(record("com.example/stable"))
        metadata = {"nextCursor": str(page + 1)} if page < 30 else {}
        return httpx.Response(200, json={"servers": servers, "metadata": metadata})

    checkpoint = catalog_module._CatalogFetchCheckpoint(catalog_module.REGISTRY_URL)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(httpx.ReadTimeout):
            await fetch_catalog(client, checkpoint=checkpoint)
        # Thirty copies were checkpointed; holding them all would take about 20 kB.
        assert len(checkpoint.entries) == 2
        assert len(checkpoint.entries._buffer) < 4_000
        entries = await fetch_catalog(client, checkpoint=checkpoint)

    assert [entry["name"] for entry in entries] == ["com.example/repeated", "com.example/stable"]
    assert entries[0]["description"].startswith("version 30 ")
    assert checkpoint.entry_bytes == sum(
        len(json.dumps(entry, separators=(",", ":")).encode()) + 256 for entry in entries
    )


def test_a_page_replacing_checkpointed_names_adds_none_to_the_entry_bound(monkeypatch):
    """The entry bound counts names: a page that replaces checkpointed entries adds only its new
    names to it.

    Driven through the checkpoint itself. A scan first bounds each page alone, counting every
    name on it as new, so through a scan the checkpoint's own count never decides.
    """
    from cloud_agent.mcp import catalog as catalog_module

    monkeypatch.setattr(catalog_module, "_MAX_CHECKPOINT_ENTRIES", 3)
    checkpoint = catalog_module._CatalogFetchCheckpoint(catalog_module.REGISTRY_URL)

    def page(*names, version="1"):
        # Normalized and encoded as a scan does it, before the checkpoint takes the page.
        records = [record(name, description=f"version {version}") for name in names]
        unbounded = catalog_module._CatalogFetchCheckpoint(catalog_module.REGISTRY_URL)
        return catalog_module._page_entries(unbounded, records)

    catalog_module._checkpoint_page(checkpoint, *page("com.example/a", "com.example/b"), "1")
    catalog_module._checkpoint_page(
        checkpoint, *page("com.example/a", "com.example/b", version="2"), "2"
    )
    catalog_module._checkpoint_page(checkpoint, *page("com.example/c"), "3")
    assert len(checkpoint.entries) == 3
    with pytest.raises(ValueError, match="checkpoint exceeded size limit"):
        catalog_module._checkpoint_page(checkpoint, *page("com.example/d"), "4")
