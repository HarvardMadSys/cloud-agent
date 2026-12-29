"""Synchronize public server metadata without putting the Registry on a request path.

Only a complete, successful sync replaces the durable snapshot. Syncing never
contacts a listed server, installs a package, or changes a user's connections.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import re
from array import array
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol
from urllib.parse import urlsplit

from cloud_agent.domain.backoff import doubling_backoff
from cloud_agent.domain.loop_passes import pass_recorder
from cloud_agent.logging_utils import get_logger
from cloud_agent.outbound.http_body import (
    IDENTITY_ENCODING_HEADERS,
    iter_response_bytes,
)
from cloud_agent.settings import SETTINGS_BY_KEY, number_setting
from cloud_agent_shared.storable_text import is_storable_json, storable_text

if TYPE_CHECKING:
    from contextlib import AbstractAsyncContextManager

    import httpx

    from cloud_agent.domain.mcp_catalog import McpCatalogSave, McpCatalogSync, StoredMcpCatalog

logger = get_logger(__name__)
REGISTRY_URL = str(SETTINGS_BY_KEY["mcp_registry_url"].default)
_OFFICIAL = "io.modelcontextprotocol.registry/official"
# An editorial shortlist for common coding workflows, matched by publisher identifier, never by
# display name.
_RECOMMENDED = (
    "io.github.github/github-mcp-server",
    "io.github.upstash/context7",
    "io.github.microsoft/playwright-mcp",
    "app.linear/linear",
    "com.notion/mcp",
    "com.figma.mcp/mcp",
    "com.supabase/mcp",
    "io.github.getsentry/sentry-mcp",
)
_RECOMMENDED_RANK = {name: index for index, name in enumerate(_RECOMMENDED)}
# What one scan may hold and read before it gives up, so that a Registry which never stops paging
# cannot exhaust this process: twice the directory it would replace, or these floors. On 2026-12-10
# the public Registry listed 86,227 active servers in 876 pages, 66 MiB as a scan counts them, and
# grew by 7,000 to 10,000 servers a week.
_MAX_CHECKPOINT_ENTRIES = 1_500_000
_MAX_CHECKPOINT_BYTES = 1024 * 1024 * 1024
_MAX_PAGES = 30_000
# The pages a scan may read for each entry it may hold: a page lists up to 100 records, and half may
# be ones the directory leaves out.
_ENTRIES_PER_PAGE = 50
_NPM_REGISTRY = (None, "https://registry.npmjs.org", "https://registry.npmjs.org/")
_PYPI_REGISTRY = (None, "https://pypi.org", "https://pypi.org/")
_MAX_CURSOR_BYTES = 16 * 1024
_ENTRY_MEMORY_OVERHEAD = 256
_CURSOR_MEMORY_OVERHEAD = 64
_MAX_METADATA_URL_BYTES = 8 * 1024
_MAX_HEADER_NAME_BYTES = 256
_MAX_HEADER_VALUE_BYTES = 8 * 1024
_MAX_REMOTE_HEADERS = 64
_MAX_PACKAGE_ENVIRONMENT_VARIABLES = 128
_MAX_SERVER_REMOTES = 256
_MAX_SERVER_PACKAGES = 256
_MAX_CONFIGURATIONS_PER_ENTRY = 128
_MAX_CONFIGURATION_BYTES = 64 * 1024
_MAX_ENTRY_CONFIGURATION_BYTES = 1024 * 1024
# What a save writes in one round trip: this many entries, or fewer once their JSON reaches
# _BATCH_BYTES.
_BATCH = 4096
_BATCH_BYTES = 8 * 1024 * 1024
# The different words a search looks for: a typed search or a pasted server name has one to five, and
# each reads every entry that still matches.
_MAX_SEARCH_WORDS = 8


# One validated entry as a scan keeps it: its compact JSON, its search text, and the key that orders
# the directory.
_Scanned = tuple[bytes, bytes, tuple[int, bool, str, str]]


class _ScannedEntries:
    """A scan's validated entries, each its compact JSON and search text in one buffer.

    Kept as dictionaries until the scan can publish, they would be a second copy of
    the directory that the allocator keeps resident. The bytes of an entry a later
    page replaces stay until they outnumber the live ones; then it is compacted.
    """

    def __init__(self) -> None:
        self._buffer = bytearray()
        # Per slot: where its JSON starts, where its search text starts, and its end.
        self._spans: array[int] = array("Q")
        self._keys: list[tuple[int, bool, str, str]] = []
        self._slots: dict[str, int] = {}
        self._dead = 0

    def __len__(self) -> int:
        return len(self._slots)

    def __contains__(self, name: object) -> bool:
        return name in self._slots

    def size(self, name: str) -> int:
        """What the named entry counts against the checkpoint bound, or 0 if absent."""
        slot = self._slots.get(name)
        if slot is None:
            return 0
        return self._spans[3 * slot + 1] - self._spans[3 * slot] + _ENTRY_MEMORY_OVERHEAD

    def put(self, name: str, scanned: _Scanned) -> None:
        """Add an entry, or replace the one with its name."""
        data, text, key = scanned
        if (replaced := self._slots.get(name)) is not None:
            self._dead += self._spans[3 * replaced + 2] - self._spans[3 * replaced]
        buffer = self._buffer
        start = len(buffer)
        self._slots[name] = len(self._keys)
        self._keys.append(key)
        self._spans.extend((start, start + len(data), start + len(data) + len(text)))
        buffer += data
        buffer += text
        if 2 * self._dead > len(buffer):
            self._compact()

    def _compact(self) -> None:
        buffer = bytearray()
        spans: array[int] = array("Q")
        keys: list[tuple[int, bool, str, str]] = []
        slots: dict[str, int] = {}
        with memoryview(self._buffer) as view:
            for name, slot in self._slots.items():
                start, text_start, end = self._spans[3 * slot : 3 * slot + 3]
                offset = len(buffer)
                slots[name] = len(keys)
                keys.append(self._keys[slot])
                spans.extend((offset, offset + text_start - start, offset + end - start))
                buffer += view[start:end]
        self._buffer, self._spans, self._keys, self._slots = buffer, spans, keys, slots
        self._dead = 0

    def ordered(self) -> CatalogEntries:
        """The live entries in directory order, compacted into a buffer of their own."""
        entries = CatalogEntries()
        spans, keys = self._spans, self._keys
        with memoryview(self._buffer) as view:
            for slot in sorted(self._slots.values(), key=keys.__getitem__):
                start, text_start, end = spans[3 * slot : 3 * slot + 3]
                rank, unconfigured, _, _ = keys[slot]
                entries.append(
                    view[start:text_start],
                    view[text_start:end],
                    recommended=rank < len(_RECOMMENDED) and not unconfigured,
                )
        return entries


@dataclass
class _CatalogFetchCheckpoint:
    """Validated pages from one scan, never exposed as the live catalogue."""

    registry_url: str
    sync: McpCatalogSync | None = None
    # The directory this scan would replace: its entries, and its bytes as a
    # scan counts them. The scan may hold twice that, and the floors at least.
    saved_entries: int = 0
    saved_bytes: int = 0
    entries: _ScannedEntries = field(default_factory=_ScannedEntries)
    cursors: set[str] = field(default_factory=set)
    entry_bytes: int = 0
    cursor_bytes: int = 0
    next_cursor: str | None = None
    pages: int = 0
    # The whole directory, in order, once the last page is checkpointed.
    complete: CatalogEntries | None = None

    @property
    def max_entries(self) -> int:
        """How many entries this scan may hold."""
        return max(_MAX_CHECKPOINT_ENTRIES, 2 * self.saved_entries)

    @property
    def max_bytes(self) -> int:
        """How many bytes, as a scan counts them, this scan may hold."""
        return max(_MAX_CHECKPOINT_BYTES, 2 * self.saved_bytes)

    @property
    def max_pages(self) -> int:
        """How many pages this scan may read."""
        return max(_MAX_PAGES, 2 * self.saved_entries // _ENTRIES_PER_PAGE)

    def restart(self) -> None:
        """Discard a cursor the Registry has proved cannot be continued."""
        self.entries = _ScannedEntries()
        self.cursors.clear()
        self.entry_bytes = 0
        self.cursor_bytes = 0
        self.next_cursor = None
        self.pages = 0
        self.complete = None


def _sort_key(entry: dict[str, Any]) -> tuple[int, bool, str, str]:
    return (
        _RECOMMENDED_RANK.get(entry["name"], len(_RECOMMENDED)),
        not bool(entry["configurations"]),
        entry["label"].casefold(),
        entry["name"],
    )


def _utf8_within(value: str, limit: int) -> bool:
    try:
        return len(value.encode()) <= limit
    except UnicodeError:
        return False


def _https(value: Any) -> str | None:
    """Allow plain public HTTPS metadata links, without fetching their targets."""
    if not isinstance(value, str) or re.search(r"[\s{}$\x00]", value):
        return None
    try:
        if not _utf8_within(value, _MAX_METADATA_URL_BYTES):
            return None
        parsed = urlsplit(value)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.fragment
            or parsed.port == 0
        ):
            return None
        host = parsed.hostname.lower()
        if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
            return None
        try:
            if not ipaddress.ip_address(host).is_global:
                return None
        except ValueError:
            pass
        return value
    except (UnicodeError, ValueError):
        return None


def _config(label: str, body: dict[str, Any], title: str) -> dict[str, str] | None:
    rendered = json.dumps({"mcpServers": {label: body}}, indent=2)
    if len(rendered.encode()) > _MAX_CONFIGURATION_BYTES:
        return None
    return {"label": title, "json": rendered}


def _header_value(header: dict[str, Any]) -> str | None:
    """Represent a single credential input the importer can preserve."""
    name = header.get("name")
    if (
        not isinstance(name, str)
        or not _utf8_within(name, _MAX_HEADER_NAME_BYTES)
        or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", name)
    ):
        return None
    # The importer keeps no ordinary HTTP header, so never quietly drop one and present the
    # resulting config as ready to use.
    if not re.search(
        r"authorization|authentication|\bauth\b|token|secret|key|password", name, re.I
    ):
        return None
    value = header.get("value")
    if not value:
        return "${env:MCP_TOKEN}"
    if not isinstance(value, str):
        return None
    if not _utf8_within(value, _MAX_HEADER_VALUE_BYTES):
        return None
    # The importer supports one whole value, optionally prefixed by an auth scheme.
    match = re.fullmatch(r"(?:(Bearer|Basic|Token) )?\{[\w.-]+\}", value, re.I)
    if match:
        return (f"{match[1]} " if match[1] else "") + "${env:MCP_TOKEN}"
    if "{" in value or "$" in value or "\x00" in value:
        return None
    return value


def _remote_options(label: str, remote: dict[str, Any]) -> list[dict[str, str]]:
    url = _https(remote.get("url"))
    if not url or remote.get("type") != "streamable-http":
        return []
    body: dict[str, Any] = {"url": url, "type": "http"}
    headers = remote.get("headers") or []
    if (
        not isinstance(headers, list)
        or len(headers) > _MAX_REMOTE_HEADERS
        or any(not isinstance(h, dict) for h in headers)
    ):
        return []
    required = [h for h in headers if h.get("isRequired")]
    if len(required) > 1:
        return []
    if required:
        value = _header_value(required[0])
        if value is None:
            return []
        body["headers"] = {required[0]["name"]: value}
    options = [_config(label, body, f"{url} (streamable-http)")]
    if not required:
        options += [
            _config(
                label, {**body, "headers": {header["name"]: value}}, f"{url} · {header['name']}"
            )
            for header in headers
            if (value := _header_value(header)) is not None
        ]
    return [option for option in options if option is not None]


def _package_launcher(
    kind: Any, name: str, version: str, registry_base_url: Any
) -> tuple[str, list[str]] | None:
    if (
        kind == "npm"
        and re.fullmatch(r"(?:@[a-z0-9._-]+/)?[a-z0-9][a-z0-9._-]*", name)
        and registry_base_url in _NPM_REGISTRY
    ):
        return "npx", ["-y", f"{name}@{version}"]
    if (
        kind == "pypi"
        and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name)
        and registry_base_url in _PYPI_REGISTRY
    ):
        return "uvx", [f"{name}=={version}"]
    return None


def _package_environment(variables: list[Any]) -> dict[str, str] | None:
    """Prefill a package's literal and secret variables; None for any it cannot."""
    env: dict[str, str] = {}
    for variable in variables:
        if not isinstance(variable, dict):
            return None
        name = variable.get("name")
        if (
            not isinstance(name, str)
            or not _utf8_within(name, _MAX_HEADER_NAME_BYTES)
            or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name)
        ):
            return None
        value = variable.get("value", variable.get("default"))
        if (
            isinstance(value, str)
            and _utf8_within(value, _MAX_HEADER_VALUE_BYTES)
            and not re.search(r"[{}$\x00]", value)
        ):
            env[name] = value
        elif variable.get("isRequired"):
            if not variable.get("isSecret"):
                return None
            env[name] = "${env:" + name + "}"
    return env


def _package_option(label: str, package: dict[str, Any]) -> dict[str, str] | None:
    """Prefill simple pinned npm/PyPI stdio installs; leave complex recipes out."""
    if (
        package.get("transport") != {"type": "stdio"}
        or package.get("runtimeArguments")
        or package.get("packageArguments")
    ):
        return None
    kind, name, version = (package.get(key) for key in ("registryType", "identifier", "version"))
    if (
        not isinstance(name, str)
        or not isinstance(version, str)
        or not _utf8_within(name, 512)
        or not _utf8_within(version, 256)
        or not re.fullmatch(r"[0-9][A-Za-z0-9.+_-]*", version)
    ):
        return None
    launcher = _package_launcher(kind, name, version, package.get("registryBaseUrl"))
    if launcher is None:
        return None
    command, args = launcher
    if package.get("runtimeHint", command) != command:
        return None
    variables = package.get("environmentVariables") or []
    if not isinstance(variables, list) or len(variables) > _MAX_PACKAGE_ENVIRONMENT_VARIABLES:
        return None
    env = _package_environment(variables)
    if env is None:
        return None
    body: dict[str, Any] = {"command": command, "args": args}
    if env:
        body["env"] = env
    return _config(label, body, f"{kind} · {name}@{version}")


def _icon_url(icons: Any) -> str | None:
    if not isinstance(icons, list):
        return None
    candidates = [
        icon
        for icon in icons
        if isinstance(icon, dict)
        and _https(icon.get("src"))
        and icon.get("mimeType")
        in (None, "image/png", "image/jpeg", "image/jpg", "image/svg+xml", "image/webp")
    ]
    candidates = [icon for icon in candidates if icon.get("theme") != "dark"] or candidates
    for icon in candidates:
        sizes = icon.get("sizes")
        if not isinstance(sizes, list) or not sizes or "any" in sizes:
            return str(icon["src"])
        if any(
            isinstance(size, str)
            and (match := re.fullmatch(r"(\d{1,4})x(\d{1,4})", size))
            and min(int(match[1]), int(match[2])) >= 48
            for size in sizes
        ):
            return str(icon["src"])
    return str(candidates[0]["src"]) if candidates else None


def _active_latest_server(record: Mapping[str, Any]) -> Mapping[str, Any] | None:
    metadata = record.get("_meta")
    if not isinstance(metadata, Mapping):
        return None
    official = metadata.get(_OFFICIAL)
    if not isinstance(official, Mapping):
        return None
    if official.get("status") != "active" or official.get("isLatest") is not True:
        return None
    server = record.get("server")
    if not isinstance(server, Mapping):
        return None
    return server


def _entry_label(server: Mapping[str, Any], name: str) -> str:
    fallback = name.rsplit("/", 1)[-1]
    if fallback.lower() in {"mcp", "mcp-server", "server"}:
        publisher = name.split("/", 1)[0].partition(".")[2]
        fallback = (publisher or name).removesuffix(".mcp")
        fallback = fallback[:1].upper() + fallback[1:]
    return storable_text(str(server.get("title") or fallback)[:200])


def catalog_entry(record: Mapping[str, Any]) -> dict[str, Any] | None:
    """Normalize one active latest record, preserving its publisher identifier."""
    server = _active_latest_server(record)
    if server is None:
        return None
    name = server.get("name")
    # The name is the server's identity, so one that cannot be stored drops the record rather than
    # being listed under another name.
    if not isinstance(name, str) or not name or len(name) > 250 or not is_storable_json(name):
        return None
    label = _entry_label(server, name)
    options: dict[str, dict[str, str]] = {}
    option_bytes = 0

    def add_options(candidates: list[dict[str, str]]) -> bool:
        nonlocal option_bytes
        for option in candidates:
            rendered = option["json"]
            if rendered in options:
                continue
            size = len(rendered.encode())
            if (
                len(options) >= _MAX_CONFIGURATIONS_PER_ENTRY
                or option_bytes + size > _MAX_ENTRY_CONFIGURATION_BYTES
            ):
                return False
            options[rendered] = option
            option_bytes += size
        return True

    remotes = server.get("remotes") or []
    if isinstance(remotes, list):
        for remote in remotes[:_MAX_SERVER_REMOTES]:
            if isinstance(remote, dict) and not add_options(_remote_options(label, remote)):
                break
    packages = server.get("packages") or []
    if isinstance(packages, list) and len(options) < _MAX_CONFIGURATIONS_PER_ENTRY:
        for package in packages[:_MAX_SERVER_PACKAGES]:
            if (
                isinstance(package, dict)
                and (option := _package_option(label, package))
                and not add_options([option])
            ):
                break
    repository = server.get("repository")
    repository_url = repository.get("url") if isinstance(repository, Mapping) else None
    entry: dict[str, Any] = {
        "name": name,
        "label": label,
        "description": storable_text(str(server.get("description") or "")[:2000]),
        "version": storable_text(str(server.get("version") or "")[:100]),
        "icon_url": _icon_url(server.get("icons")),
        "website_url": _https(server.get("websiteUrl")) or _https(repository_url),
        "configurations": list(options.values()),
    }
    # A backstop for a gap in a validator: the directory is saved as one document, so one string
    # Postgres refuses would fail every sync. Keep the refused text out of the log.
    if not is_storable_json(entry):
        logger.warning(
            "MCP directory left out %r: a validator let through text Postgres refuses", name
        )
        return None
    return entry


def _registry_url(value: str) -> str:
    registry_url = value.rstrip("/")
    if _https(registry_url) is None:
        raise ValueError("MCP Registry must be a public HTTPS URL")
    return registry_url


# Shared, because json.dumps would build an encoder for each of tens of thousands of entries.
_COMPACT = json.JSONEncoder(separators=(",", ":"))


def _search_text(name: str | None, label: str | None, description: str | None) -> bytes:
    """What a search reads: the casefolded name, label and description, in UTF-8."""
    return f"{name} {label} {description}".casefold().encode(errors="surrogatepass")


def _checkpoint_page(
    state: _CatalogFetchCheckpoint,
    page_entries: dict[str, _Scanned],
    page_sizes: dict[str, int],
    cursor: str | None,
) -> None:
    """Commit one validated page without letting retained state grow unbounded."""
    entry_count = len(state.entries) + sum(name not in state.entries for name in page_entries)
    entry_bytes = state.entry_bytes + sum(
        size - state.entries.size(name) for name, size in page_sizes.items()
    )
    cursor_bytes = state.cursor_bytes
    if cursor:
        if not _utf8_within(cursor, _MAX_CURSOR_BYTES):
            state.restart()
            raise ValueError("Registry cursor exceeded size limit")
        cursor_bytes += len(cursor.encode()) + _CURSOR_MEMORY_OVERHEAD
    if entry_count > state.max_entries or entry_bytes + cursor_bytes > state.max_bytes:
        state.restart()
        raise ValueError("Registry checkpoint exceeded size limit")
    for name, scanned in page_entries.items():
        state.entries.put(name, scanned)
    state.entry_bytes = entry_bytes
    state.cursor_bytes = cursor_bytes
    if cursor:
        state.cursors.add(cursor)


async def _read_page(
    client: httpx.AsyncClient, registry_url: str, state: _CatalogFetchCheckpoint
) -> dict[str, Any]:
    params = {"version": "latest", "limit": "100"}
    if state.next_cursor is not None:
        params["cursor"] = state.next_cursor
    async with client.stream(
        "GET",
        f"{registry_url}/v0.1/servers",
        params=params,
        timeout=number_setting("mcp_catalog_request_timeout_s"),
        follow_redirects=False,
        headers=IDENTITY_ENCODING_HEADERS,
    ) as response:
        # A rejected cursor cannot make progress on a retry, so start over. Rate limits and request
        # timeouts stay resumable.
        if (
            400 <= response.status_code < 500
            and response.status_code not in {408, 429}
            and state.next_cursor is not None
        ):
            state.restart()
        response.raise_for_status()
        data = bytearray()
        async for chunk in iter_response_bytes(response):
            data.extend(chunk)
            if len(data) > 5_000_000:
                raise ValueError("Registry page exceeded size limit")
    page = json.loads(data)
    # A malformed response says nothing about the cursor, so keep the checkpoint and retry this
    # page.
    if (
        not isinstance(page, dict)
        or not isinstance(page.get("servers"), list)
        or not isinstance(page.get("metadata"), dict)
    ):
        raise ValueError("Invalid Registry page")
    return page


def _page_entries(
    state: _CatalogFetchCheckpoint, records: list[Any]
) -> tuple[dict[str, _Scanned], dict[str, int]]:
    """Normalize and encode one page's records, refusing a page that would overflow the checkpoint."""
    page_entries: dict[str, _Scanned] = {}
    page_sizes: dict[str, int] = {}
    page_bytes = 0
    max_entries, max_bytes = state.max_entries, state.max_bytes
    for record in records:
        if not isinstance(record, Mapping):
            continue
        entry = catalog_entry(record)
        if entry is not None:
            name = entry["name"]
            data = _COMPACT.encode(entry).encode()
            size = len(data) + _ENTRY_MEMORY_OVERHEAD
            next_page_bytes = page_bytes + size - page_sizes.get(name, 0)
            next_page_count = len(page_entries) + (name not in page_entries)
            if (
                len(state.entries) + next_page_count > max_entries
                or state.entry_bytes + state.cursor_bytes + next_page_bytes > max_bytes
            ):
                state.restart()
                raise ValueError("Registry checkpoint exceeded size limit")
            text = _search_text(name, entry["label"], entry["description"])
            page_entries[name] = (data, text, _sort_key(entry))
            page_sizes[name] = size
            page_bytes = next_page_bytes
    return page_entries, page_sizes


class _ScanUnfinished(TimeoutError):
    """A scan ran out of time after reading further: the next attempt reads on from there.

    It is no failure, whose backoff would refresh a growing directory ever less often.
    """


async def fetch_catalog(
    client: httpx.AsyncClient,
    *,
    checkpoint: _CatalogFetchCheckpoint | None = None,
    registry_url: str | None = None,
) -> CatalogEntries:
    """Fetch bounded pages, resuming a ``checkpoint`` of pages validated in this process."""
    registry_url = _registry_url(registry_url or REGISTRY_URL)
    state = checkpoint or _CatalogFetchCheckpoint(registry_url)
    if state.registry_url != registry_url:
        raise ValueError("MCP Registry changed during directory sync")
    if state.complete is not None:
        return state.complete
    read = state.pages
    try:
        async with asyncio.timeout(number_setting("mcp_catalog_sync_timeout_s")) as deadline:
            while state.pages < state.max_pages:
                page = await _read_page(client, registry_url, state)
                page_entries, page_sizes = _page_entries(state, page["servers"])
                cursor = page["metadata"].get("nextCursor")
                if cursor is not None and not isinstance(cursor, str):
                    state.restart()
                    raise ValueError("Invalid Registry cursor")
                if cursor and cursor in state.cursors:
                    state.restart()
                    raise ValueError("Registry pagination did not advance")
                _checkpoint_page(state, page_entries, page_sizes, cursor)
                state.pages += 1
                if not cursor:
                    if not state.entries:
                        state.restart()
                        raise ValueError("Registry returned an empty directory")
                    state.complete = state.entries.ordered()
                    state.entries = _ScannedEntries()
                    return state.complete
                state.next_cursor = cursor
    except TimeoutError as exc:
        if deadline.expired() and state.pages > read:
            raise _ScanUnfinished from exc
        raise
    state.restart()
    raise ValueError("Registry exceeded page limit")


@dataclass(frozen=True, slots=True)
class CatalogSnapshot:
    """An immutable directory, held as one buffer so the collector tracks none of its entries.

    Entry ``i`` runs from ``starts[i]`` to ``text_starts[i]``, and its search text
    from there to ``starts[i + 1]``.
    """

    buffer: bytearray
    starts: array[int]
    text_starts: array[int]
    recommended: tuple[int, ...]
    synced_at: datetime
    registry_url: str | None
    generation: int

    @property
    def size(self) -> int:
        """How many entries the snapshot holds."""
        return len(self.text_starts)

    @property
    def counted_bytes(self) -> int:
        """The entries' size as a scan counts it: each one's JSON and a fixed overhead."""
        json_bytes = sum(self.text_starts) - sum(self.starts) + self.starts[-1]
        return json_bytes + _ENTRY_MEMORY_OVERHEAD * self.size

    def entry(self, position: int) -> dict[str, Any]:
        """Decode one entry for a response."""
        return json.loads(self.buffer[self.starts[position] : self.text_starts[position]])

    def matching(self, term: str, positions: Iterable[int]) -> list[int]:
        """The given entries whose search text contains ``term``, in order."""
        # UTF-8 is self-synchronizing: encoded text contains the term exactly when the decoded text
        # does.
        needle = term.encode(errors="surrogatepass")
        buffer, starts, text_starts = self.buffer, self.starts, self.text_starts
        return [p for p in positions if buffer.find(needle, text_starts[p], starts[p + 1]) >= 0]


class CatalogEntries:
    """A directory's entries in order, gathered into the form a snapshot holds."""

    def __init__(self) -> None:
        self._buffer = bytearray()
        self._starts: array[int] = array("Q", [0])
        self._text_starts: array[int] = array("Q")
        self._recommended: list[int] = []

    def __len__(self) -> int:
        return len(self._text_starts)

    def __getitem__(self, position: int) -> dict[str, Any]:
        position = range(len(self))[position]
        return json.loads(self._buffer[self._starts[position] : self._text_starts[position]])

    def __iter__(self) -> Iterator[dict[str, Any]]:
        return map(self.__getitem__, range(len(self)))

    def add(
        self, entry: bytes, name: str | None, label: str | None, description: str | None
    ) -> None:
        """Append an entry as storage returns it."""
        recommended = name in _RECOMMENDED_RANK and bool(json.loads(entry)["configurations"])
        self.append(entry, _search_text(name, label, description), recommended=recommended)

    def append(
        self, entry: bytes | memoryview, text: bytes | memoryview, *, recommended: bool
    ) -> None:
        """Append an encoded entry and its search text."""
        if recommended:
            self._recommended.append(len(self))
        buffer = self._buffer
        buffer += entry
        self._text_starts.append(len(buffer))
        buffer += text
        self._starts.append(len(buffer))

    def batches(self, deadline: asyncio.Timeout | None = None) -> Iterator[list[str]]:
        """The entries' JSON objects in order, a batch per round trip, each given the whole ``deadline``."""
        starts, text_starts = self._starts, self._text_starts
        position = 0
        while position < len(self):
            batch: list[str] = []
            size = 0
            with memoryview(self._buffer) as view:
                while position < len(self) and len(batch) < _BATCH and size < _BATCH_BYTES:
                    entry = view[starts[position] : text_starts[position]]
                    batch.append(str(entry, "utf-8"))
                    size += len(entry)
                    position += 1
            if deadline is not None:
                _extend(deadline)
            yield batch

    def snapshot(
        self,
        *,
        synced_at: datetime,
        registry_url: str | None,
        generation: int,
    ) -> CatalogSnapshot:
        """Publish the entries, in place, with their source fence."""
        return CatalogSnapshot(
            buffer=self._buffer,
            starts=self._starts,
            text_starts=self._text_starts,
            recommended=tuple(self._recommended),
            synced_at=synced_at,
            registry_url=registry_url,
            generation=generation,
        )


def _extend(deadline: asyncio.Timeout) -> None:
    """Give the next round trip to storage the whole storage timeout again.

    The timeout bounds each round trip, not the read or save a directory grows into.
    Each move costs a timer, so the deadline moves at most once a tenth of it.
    """
    timeout = number_setting("mcp_catalog_storage_timeout_s")
    when = asyncio.get_running_loop().time() + timeout
    current = deadline.when()
    if current is None or when - current >= timeout / 10:
        deadline.reschedule(when)


async def load_catalog(
    stored: StoredMcpCatalog, deadline: asyncio.Timeout | None = None
) -> CatalogSnapshot:
    """Index a stored snapshot batch by batch, each given the whole storage timeout."""
    entries = CatalogEntries()
    async for batch in stored.batches:
        for entry, name, label, description in batch:
            entries.add(entry, name, label, description)
        if deadline is not None:
            _extend(deadline)
    return entries.snapshot(
        synced_at=stored.synced_at,
        registry_url=stored.registry_url,
        generation=stored.generation,
    )


class _SavedDirectory(Protocol):
    """What the directory asks of ``Storage.mcp_catalog``."""

    def read_mcp_catalog(self) -> AbstractAsyncContextManager[StoredMcpCatalog | None]: ...

    async def begin_mcp_catalog_sync(self) -> McpCatalogSync: ...

    async def save_mcp_catalog(
        self, batches: Iterable[Sequence[str]], sync: McpCatalogSync
    ) -> McpCatalogSave: ...


class McpCatalog:
    """Process-local read view of a durable, periodically refreshed public directory."""

    def __init__(self, repository: _SavedDirectory, client: httpx.AsyncClient) -> None:
        self.repository = repository
        self.client = client
        self.snapshot: CatalogSnapshot | None = None
        self._fetch_checkpoint: _CatalogFetchCheckpoint | None = None

    async def refresh(self) -> None:
        """Reuse a fresh durable snapshot or atomically publish one complete fetch."""
        async with asyncio.timeout(number_setting("mcp_catalog_storage_timeout_s")) as deadline:
            async with self.repository.read_mcp_catalog() as stored:
                held = self.snapshot
                if stored is not None and held is not None and held.generation == stored.generation:
                    # This process already holds those entries; the saved row says when they were
                    # synced.
                    loaded: CatalogSnapshot | None = replace(
                        held,
                        synced_at=stored.synced_at,
                        registry_url=stored.registry_url,
                    )
                else:
                    loaded = None if stored is None else await load_catalog(stored, deadline)
            current_sync = await self.repository.begin_mcp_catalog_sync()
        if loaded is not None:
            self.snapshot = loaded
        registry_url = _registry_url(current_sync.registry_url)
        if registry_url != current_sync.registry_url:
            current_sync = replace(current_sync, registry_url=registry_url)
        if (
            loaded is not None
            and loaded.registry_url == registry_url
            and (datetime.now(UTC) - loaded.synced_at).total_seconds()
            < number_setting("mcp_catalog_sync_seconds")
        ):
            self._fetch_checkpoint = None
            return
        # Validated only here, so a bad setting does not hide the durable snapshot loaded above.
        registry_url = _registry_url(registry_url)
        checkpoint = self._fetch_checkpoint
        if (
            checkpoint is None
            or checkpoint.registry_url != registry_url
            or checkpoint.sync is None
            # A directory saved since that scan began refuses it at every attempt.
            or (loaded is not None and loaded.generation >= checkpoint.sync.generation)
        ):
            saved = self.snapshot
            checkpoint = _CatalogFetchCheckpoint(
                registry_url,
                sync=current_sync,
                saved_entries=saved.size if saved else 0,
                saved_bytes=saved.counted_bytes if saved else 0,
            )
            self._fetch_checkpoint = checkpoint
        entries = await fetch_catalog(self.client, checkpoint=checkpoint, registry_url=registry_url)
        if checkpoint.sync is None:  # pragma: no cover - constructed above
            raise RuntimeError("MCP catalog checkpoint has no database fence")
        winner = None
        async with asyncio.timeout(number_setting("mcp_catalog_storage_timeout_s")) as deadline:
            save = await self.repository.save_mcp_catalog(
                entries.batches(deadline), checkpoint.sync
            )
            if save.saved_at is None:
                async with self.repository.read_mcp_catalog() as stored:
                    if (
                        stored is not None
                        and stored.generation > checkpoint.sync.generation
                        and stored.registry_url == save.registry_url
                    ):
                        winner = await load_catalog(stored, deadline)
        if save.saved_at is not None:
            self.snapshot = entries.snapshot(
                synced_at=save.saved_at,
                registry_url=checkpoint.sync.registry_url,
                generation=checkpoint.sync.generation,
            )
        elif winner is not None:
            # Another process published a newer scan first, which fenced this one out.
            self.snapshot = winner
        else:
            raise RuntimeError("MCP catalog source fence changed during sync")
        self._fetch_checkpoint = None

    async def run(self) -> None:
        """Refresh forever, backing off after failures and going straight on after an unfinished scan."""
        succeeded = pass_recorder()
        failures = 0
        while True:
            try:
                await self.refresh()
                succeeded()
                failures = 0
                age = (
                    (datetime.now(UTC) - self.snapshot.synced_at).total_seconds()
                    if self.snapshot
                    else 0
                )
                delay = max(1, number_setting("mcp_catalog_sync_seconds") - age)
            except _ScanUnfinished:
                logger.info("MCP directory scan ran out of time; reading on where it stopped")
                delay = 0
            except Exception:
                failures += 1
                logger.warning("MCP directory sync failed; keeping cached servers", exc_info=True)
                first = number_setting("mcp_catalog_retry_seconds")
                longest = max(first, number_setting("mcp_catalog_sync_seconds"))
                delay = doubling_backoff(first, longest, failures)
            await asyncio.sleep(delay)

    def search(
        self, query: str = "", offset: int = 0, limit: int = 24, *, recommended: bool = False
    ) -> dict[str, Any]:
        """Search only local metadata; requests never depend on Registry availability.

        An entry matches when it holds the first eight different words of ``query``.
        """
        snapshot = self.snapshot
        matches: Sequence[int] = ()
        entries: list[dict[str, Any]] = []
        if snapshot is not None:
            matches = snapshot.recommended if recommended else range(snapshot.size)
            for term in list(dict.fromkeys(query.casefold().split()))[:_MAX_SEARCH_WORDS]:
                matches = snapshot.matching(term, matches)
            entries = [snapshot.entry(position) for position in matches[offset : offset + limit]]
        synced_at = snapshot.synced_at if snapshot else None
        return {
            "entries": entries,
            "total": len(matches),
            "next_offset": offset + limit if offset + limit < len(matches) else None,
            "synced_at": synced_at.isoformat() if synced_at else None,
            "stale": not synced_at
            or (datetime.now(UTC) - synced_at).total_seconds()
            > 2 * number_setting("mcp_catalog_sync_seconds"),
        }
