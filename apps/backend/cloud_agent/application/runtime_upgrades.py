"""Updating an agent CLI from the admin Settings page.

An update stores a target, every host downloads and checks it, and the heartbeat that
reports the last host ready switches new chats over. This module asks the registry what
is current and reduces the hosts' reports to the one state the page shows.

An agent no image may carry (``runtime_catalog.release_runtimes``) has no npm package:
its versions are the vendor releases this deployment pins.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx

from cloud_agent.domain.host_pool import HOST_ONLINE
from cloud_agent.domain.runtimes import KIND_SELECTION, KIND_UPDATE
from cloud_agent.outbound.clients import AddressPolicy, outbound_client
from cloud_agent.outbound.tls import shared_tls_context
from cloud_agent_shared.runtime_catalog import (
    RuntimeDefinition,
    downloadable_runtimes,
    release_runtimes,
)
from cloud_agent_shared.runtime_downloads import (
    DEFAULT_REGISTRY_URL,
    FAILED,
    READY,
    find_report,
    is_exact_version,
)

#: The page's states. ``downloading`` covers fetching and checking.
STATE_DOWNLOADING = "downloading"
STATE_UPDATED = "updated"
STATE_FAILED = "failed"

#: How long a registry answer is reused: the page polls while an update runs.
REGISTRY_CACHE_S = 3600.0
#: How long a failed registry read is reused before npm is asked again.
REGISTRY_FAILURE_CACHE_S = 60.0
_REGISTRY_TIMEOUT_S = 10.0
#: A version list is one large document; opencode's is about 15 MB.
_VERSIONS_TIMEOUT_S = 30.0
#: No answer is held past this, uncompressed: four times the largest version list.
_MAX_ANSWER_BYTES = 64 * 1024 * 1024
#: npm's abbreviated document: every version, without each one's readme.
_ABBREVIATED = "application/vnd.npm.install-v1+json; q=1.0, application/json; q=0.8"
#: A release, not ``-alpha.1`` or ``-beta``: the menu lists only these.
_STABLE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")


def configured_registry_url() -> str:
    """The saved registry (``runtime_registry_url``), ``""`` for the public one."""
    from cloud_agent.settings import text_setting

    return text_setting("runtime_registry_url").strip().rstrip("/")


def registry_url() -> str:
    """The npm registry this deployment reads, without a trailing slash."""
    return configured_registry_url() or DEFAULT_REGISTRY_URL


def registry_lagging_hosts(hosts: list[dict[str, Any]]) -> list[str]:
    """Online hosts that report downloading from another registry, by name.

    A host that reports none downloads nothing, so no update waits for it.
    """
    configured = configured_registry_url()
    lagging: list[str] = []
    for host in hosts:
        if host.get("status") != HOST_ONLINE:
            continue
        reported = (host.get("config_reports") or {}).get("runtime_registry_url")
        if reported is None:
            continue
        if str(reported).strip().rstrip("/") != configured:
            lagging.append(str(host.get("host")))
    return sorted(lagging)


def _package_path(package: str) -> str:
    return quote(package, safe="@/")


def version_key(version: str) -> tuple[tuple[int, int, int], int, str]:
    """Order exact versions: a release after its own prereleases."""
    core, _, pre = version.partition("-")
    major, minor, patch = (int(part) for part in core.split("."))
    return (major, minor, patch), 0 if pre else 1, pre


@dataclass(frozen=True)
class NpmVersions:
    """What npm publishes of one package, as the version menu lists it."""

    #: Stable releases, newest first.
    versions: list[str]
    #: npm's message when the whole package is deprecated, else None.
    deprecated: str | None = None
    error: str | None = None


def stable_versions(document: object) -> tuple[list[str], str | None]:
    """The releases worth offering from an npm package document, newest first.

    Prereleases and deprecated releases are left out. When npm's latest release is itself
    deprecated, the message is about the package: every release is listed with it.
    """
    if not isinstance(document, dict) or not isinstance(document.get("versions"), dict):
        return [], None
    published: dict[str, Any] = document["versions"]
    tags = document.get("dist-tags")
    latest = tags.get("latest") if isinstance(tags, dict) else None
    latest_entry = published.get(latest) if isinstance(latest, str) else None
    package_note = latest_entry.get("deprecated") if isinstance(latest_entry, dict) else None
    package_deprecated = isinstance(package_note, str) and bool(package_note)
    found = [
        version
        for version, entry in published.items()
        if _STABLE.fullmatch(version)
        and is_exact_version(version)
        and isinstance(entry, dict)
        and (package_deprecated or not entry.get("deprecated"))
    ]
    found.sort(key=version_key, reverse=True)
    return found, (package_note if package_deprecated else None)


class _AnswerTooLarge(ValueError):
    """A registry answer past ``_MAX_ANSWER_BYTES``."""


def _unread(package: str, exc: Exception) -> str:
    """Why a registry read gave nothing, as the page shows it."""
    if isinstance(exc, _AnswerTooLarge):
        return f"npm's answer for {package} is too large"
    return f"could not reach the npm registry: {exc.__class__.__name__}"


class RegistryClient:
    """The latest version of each agent package, cached for an hour. Never raises."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Any = time.monotonic,
    ) -> None:
        self._base_url = base_url
        self._transport = transport
        self._clock = clock
        self._latest: dict[str, tuple[float, str | None, str | None]] = {}
        self._versions: dict[str, tuple[float, NpmVersions]] = {}
        #: One read of a package's large version list at a time.
        self._version_reads: dict[str, asyncio.Lock] = {}
        self._lock = asyncio.Lock()

    def _registry(self) -> str:
        """Read once per call, so an answer is cached under the registry that gave it."""
        return self._base_url or registry_url()

    def _client(self, registry: str) -> httpx.AsyncClient:
        return outbound_client(
            AddressPolicy.CODE_NAMED,
            base_url=registry,
            timeout=_REGISTRY_TIMEOUT_S,
            transport=self._transport,
            verify=shared_tls_context(),
            headers={"accept": "application/json"},
        )

    async def _get(
        self,
        registry: str,
        path: str,
        *,
        accept: str = "application/json",
        timeout_s: float = _REGISTRY_TIMEOUT_S,
    ) -> tuple[int, bytes]:
        """The status, and the body of a 200, read no further than ``_MAX_ANSWER_BYTES``."""
        async with (
            self._client(registry) as client,
            client.stream("GET", path, headers={"accept": accept}, timeout=timeout_s) as response,
        ):
            if response.status_code != 200:
                return response.status_code, b""
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body += chunk
                if len(body) > _MAX_ANSWER_BYTES:
                    raise _AnswerTooLarge
            return 200, bytes(body)

    def _stamp(self, *, ok: bool) -> float:
        """A failure is cached briefly, so an outage does not slow every poll of the page."""
        return self._clock() - (0 if ok else REGISTRY_CACHE_S - REGISTRY_FAILURE_CACHE_S)

    async def latest(self, package: str) -> tuple[str | None, str | None]:
        """``(version, None)``, or ``(None, why it is unknown)``."""
        registry = self._registry()
        key = f"{registry} {package}"
        async with self._lock:
            cached = self._latest.get(key)
            if cached is not None and self._clock() - cached[0] < REGISTRY_CACHE_S:
                return cached[1], cached[2]
        version: str | None = None
        error: str | None = None
        try:
            status, body = await self._get(registry, f"/{_package_path(package)}/latest")
            if status != 200:
                error = f"npm answered {status} for {package}"
            else:
                value = json.loads(body).get("version")
                if is_exact_version(value):
                    version = value
                else:
                    error = f"npm returned no usable version for {package}"
        except (httpx.HTTPError, ValueError, AttributeError) as exc:
            error = _unread(package, exc)
        async with self._lock:
            self._latest[key] = (self._stamp(ok=version is not None), version, error)
        return version, error

    async def versions(self, package: str) -> NpmVersions:
        """Every stable release of ``package`` worth offering, cached for an hour."""
        registry = self._registry()
        key = f"{registry} {package}"
        async with self._lock:
            read = self._version_reads.setdefault(key, asyncio.Lock())
        async with read:
            async with self._lock:
                cached = self._versions.get(key)
                if cached is not None and self._clock() - cached[0] < REGISTRY_CACHE_S:
                    return cached[1]
            result = await self._read_versions(package, registry)
            async with self._lock:
                self._versions[key] = (self._stamp(ok=result.error is None), result)
            return result

    async def _read_versions(self, package: str, registry: str) -> NpmVersions:
        try:
            status, body = await self._get(
                registry,
                f"/{_package_path(package)}",
                accept=_ABBREVIATED,
                timeout_s=_VERSIONS_TIMEOUT_S,
            )
            if status != 200:
                return NpmVersions([], error=f"npm answered {status} for {package}")
            # Off the event loop: the document can be many megabytes.
            document = await asyncio.to_thread(json.loads, body)
        except (httpx.HTTPError, ValueError) as exc:
            return NpmVersions([], error=_unread(package, exc))
        found, deprecated = stable_versions(document)
        if not found:
            return NpmVersions([], error=f"npm lists no stable release of {package}")
        return NpmVersions(found, deprecated=deprecated)

    async def has_version(self, package: str, version: str) -> bool | None:
        """Whether npm publishes ``package@version``; None if npm cannot say."""
        try:
            status, _ = await self._get(
                self._registry(), f"/{_package_path(package)}/{quote(version)}"
            )
        except (httpx.HTTPError, _AnswerTooLarge):
            return None
        if status == 404:
            return False
        return True if status == 200 else None


@dataclass(frozen=True)
class UpgradeState:
    """One runtime's update, as the page shows it."""

    version: str
    state: str
    progress: int
    error: str | None
    previous_version: str | None
    requested_at: str | None
    activated_at: str | None
    #: ``update`` for the Update button's, ``selection`` for an admin's own
    #: choice that some host could not download.
    kind: str = KIND_UPDATE


def _eligible(hosts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The hosts an update waits for: the ones a new chat could be given to."""
    return [host for host in hosts if host["status"] == HOST_ONLINE and host["enrolled"]]


def default_version(runtime: str, hosts: list[dict[str, Any]]) -> str | None:
    """The image default every online host agrees on, or None."""
    versions = {
        host["runtime_versions"].get(runtime)
        for host in _eligible(hosts)
        if host["runtime_versions"].get(runtime)
    }
    return versions.pop() if len(versions) == 1 else None


def _host_reports(
    runtime: str, version: str, nonce: str, eligible: list[dict[str, Any]]
) -> tuple[list[str], list[int]]:
    """Each eligible host's failure for this request, and its progress on it."""
    failures: list[str] = []
    progress: list[int] = []
    for host in eligible:
        report = find_report(host["runtime_downloads"], runtime, version)
        if report is not None and report.nonce != nonce:
            report = None  # about an earlier request
        if report is not None and report.state == FAILED:
            failures.append(f"{host['host']}: {report.error or 'download failed'}")
        if version in (host["runtime_versions_available"].get(runtime) or []) or (
            report is not None and report.state == READY
        ):
            progress.append(100)
        else:
            progress.append(0 if report is None else report.progress)
    return failures, progress


def upgrade_state(
    runtime: str, target: dict[str, Any] | None, hosts: list[dict[str, Any]]
) -> UpgradeState | None:
    """Reduce every host's report on ``target`` to one state and one number.

    A version the admin chose by hand is shown only when a host failed to download it: that
    host starts new chats on its own default.
    """
    if not isinstance(target, dict) or not is_exact_version(target.get("version")):
        return None
    version = str(target["version"])
    nonce = str(target.get("nonce") or "")
    failures, progress = _host_reports(runtime, version, nonce, _eligible(hosts))
    activated = target.get("activated_at")
    kind = KIND_SELECTION if target.get("kind") == KIND_SELECTION else KIND_UPDATE
    if kind == KIND_SELECTION and not failures:
        return None
    if failures:
        state, error = STATE_FAILED, "; ".join(failures)
    elif activated:
        state, error = STATE_UPDATED, None
    else:
        state, error = STATE_DOWNLOADING, None
    if state == STATE_UPDATED:
        percent = 100
    elif progress:
        percent = round(sum(progress) / len(progress))
    else:
        percent = 0
    # Never 100 before the switch: a full bar says new chats now use the version.
    if state == STATE_DOWNLOADING:
        percent = min(percent, 99)
    return UpgradeState(
        version=version,
        state=state,
        progress=percent,
        error=error,
        previous_version=target.get("previous_version"),
        requested_at=target.get("requested_at"),
        activated_at=activated,
        kind=kind,
    )


def is_newer(candidate: str | None, current: str | None) -> bool:
    """Whether ``candidate`` is a later release than ``current``."""
    if not is_exact_version(candidate):
        return False
    if not is_exact_version(current):
        return True
    return version_key(str(candidate)) > version_key(str(current))


def update_runtimes() -> list[str]:
    """The runtimes this page can update, in display order."""
    return sorted(downloadable_runtimes())


def pinned_versions(runtime: str) -> list[str]:
    """The vendor releases of ``runtime`` this deployment pins, newest first; ``[]`` for npm's."""
    definition = release_runtimes().get(runtime)
    if definition is None:
        return []
    return sorted((release.version for release in definition.releases), key=version_key)[::-1]


async def latest_version(
    registry: RegistryClient, definition: RuntimeDefinition
) -> tuple[str | None, str | None]:
    """``(version, None)`` for the newest an agent can move to, or ``(None, why)``.

    npm's latest release, or the newest vendor release pinned here.
    """
    pinned = pinned_versions(definition.name)
    if pinned:
        return pinned[0], None
    return await registry.latest(definition.npm_package)
