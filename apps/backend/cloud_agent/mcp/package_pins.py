"""Pinning a pasted command's package to the release that is current now.

A sandbox runs only an exactly pinned package, and almost no configuration
anyone copies names one. So an import asks the public registry, once, which
release a bare name or tag means and writes it into the command the owner
confirms. What it cannot pin stays as pasted, with the reason.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import httpx

from cloud_agent.logging_utils import get_logger
from cloud_agent.mcp.launch import (
    LaunchPlanError,
    is_exact_release,
    package_index,
    split_package_reference,
)
from cloud_agent.outbound.clients import AddressPolicy, outbound_client
from cloud_agent.outbound.http_body import (
    IDENTITY_ENCODING_HEADERS,
    iter_response_bytes,
)
from cloud_agent.outbound.tls import shared_tls_context

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from cloud_agent.mcp.config_import import ImportDraft, ImportResult

logger = get_logger(__name__)

NPM_REGISTRY = "https://registry.npmjs.org"
PYPI_JSON_API = "https://pypi.org/pypi"
LOOKUP_TIMEOUT_S = 5.0
#: A preview runs on each edit of the paste, and saving it asks again.
CACHE_S = 600.0
MAX_CACHED = 1024
CONCURRENT_LOOKUPS = 4
#: For one import's lookups together; each step of a lookup waits at most the time left.
LOOKUP_DEADLINE_S = 15.0
#: When a lookup still running is stopped: an answer that keeps trickling in ends no read timeout.
LOOKUP_BACKSTOP_S = 1.0
#: The most read of one answer: PyPI's names every file of every release of the package.
MAX_ANSWER_BYTES = 4 * 1024 * 1024
#: The most packages one import asks a registry about, a small part of the cache.
MAX_LOOKUPS = 64

_RUNNERS = {"npx": "npm", "uvx": "pypi"}
#: ASCII only, as npm takes no name that URL encoding changes, and at most 214 characters.
_NPM_NAME = re.compile(r"^(?=.{1,214}\Z)(?:@[A-Za-z0-9][\w.~-]*/)?[A-Za-z0-9][\w.~-]*\Z", re.ASCII)
_PYPI_NAME = re.compile(
    r"^(?P<name>[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)(?:\[[A-Za-z0-9._,-]+\])?$"
)
#: A dist-tag (``latest``, ``next``): a name, not a version or a range.
_TAG = re.compile(r"^[A-Za-z][A-Za-z0-9._-]{0,63}$")
#: One registry lookup: the ecosystem, the package's name and the tag.
_Query = tuple[str, str, str]


def _pypi_name(name: str) -> str:
    """PEP 503's normal form of a PyPI name, which PyPI serves without a redirect."""
    return re.sub(r"[-_.]+", "-", name).lower()


@dataclass(frozen=True)
class _Package:
    """The package a command starts, as the paste names it."""

    ecosystem: str
    #: The name the registry knows it by, without extras.
    name: str
    #: The name as the command writes it, extras included.
    written: str
    #: The version or tag the paste gave; ``None`` for a bare name.
    version: str | None
    #: A PyPI range (``>=1.2``, ``~=1.2``): not one release, and not a tag.
    ranged: bool = False
    #: Written the way the installer takes one release: ``@`` for npm, ``==`` for uv.
    as_release: bool = True

    def pinned(self, version: str) -> str:
        """The package reference that names exactly ``version``."""
        separator = "@" if self.ecosystem == "npm" else "=="
        return f"{self.written}{separator}{version}"

    @property
    def exact(self) -> bool:
        """Whether the paste already names one release as the installer needs it."""
        return self.version is not None and is_exact_release(self.version) and self.as_release


class Releases:
    """The release a public registry names for a package now, cached briefly."""

    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._transport = transport
        self._clock = clock
        self._found: dict[tuple[str, str, str], tuple[float, str]] = {}

    def cached(self, ecosystem: str, name: str, tag: str) -> str | None:
        """The release a lookup found for ``name`` recently, or ``None``."""
        cached = self._found.get((ecosystem, name, tag))
        if cached is not None and self._clock() - cached[0] < CACHE_S:
            return cached[1]
        return None

    async def current(
        self, ecosystem: str, name: str, tag: str, *, timeout: float = LOOKUP_TIMEOUT_S
    ) -> str | None:
        """The exact version ``tag`` names for ``name``, or ``None``. Never raises."""
        key = (ecosystem, name, tag)
        cached = self.cached(*key)
        if cached is not None:
            return cached
        try:
            version = await self._lookup(ecosystem, name, tag, timeout)
        # A RecursionError is an answer nested deeper than the parser reads.
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, RecursionError) as exc:
            logger.info(
                "agent_mcp_package_lookup_failed",
                extra={
                    "event": "agent_mcp_package_lookup_failed",
                    "ecosystem": ecosystem,
                    "package": name,
                    "error": type(exc).__name__,
                },
            )
            return None
        if version is not None:
            if len(self._found) >= MAX_CACHED:
                self._found.clear()
            self._found[key] = (self._clock(), version)
        return version

    async def _lookup(self, ecosystem: str, name: str, tag: str, timeout: float) -> str | None:
        if ecosystem == "npm":
            url = f"{NPM_REGISTRY}/{quote(name, safe='@/')}/{quote(tag, safe='')}"
        else:
            url = f"{PYPI_JSON_API}/{quote(_pypi_name(name), safe='')}/json"
        client = outbound_client(
            AddressPolicy.CODE_NAMED,
            timeout=timeout,
            transport=self._transport,
            verify=shared_tls_context(),
            headers={"accept": "application/json", **IDENTITY_ENCODING_HEADERS},
        )
        answer = bytearray()
        async with client, client.stream("GET", url) as response:
            if response.status_code != 200:
                return None
            async for chunk in iter_response_bytes(response):
                answer.extend(chunk)
                if len(answer) > MAX_ANSWER_BYTES:
                    raise ValueError("the registry's answer is too long")
        document: Any = json.loads(answer)
        if ecosystem == "pypi":
            document = document.get("info") if isinstance(document, dict) else None
        value = document.get("version") if isinstance(document, dict) else None
        return value if isinstance(value, str) and is_exact_release(value) else None


#: Unit tests replace it, so none reaches a registry.
releases = Releases()


def _package(ecosystem: str, reference: str) -> _Package | None:
    try:
        written, version = split_package_reference(reference)
    except LaunchPlanError:
        return None
    if ecosystem == "npm":
        if not _NPM_NAME.match(written):
            return None
        return _Package("npm", written, written, version)
    match = _PYPI_NAME.match(written)
    if match is None:
        return None
    as_release = "==" in reference
    ranged = version is not None and not as_release and "@" not in reference
    return _Package("pypi", match["name"], written, version, ranged, as_release)


def _target(draft: ImportDraft) -> tuple[int, _Package] | None:
    """Which argument names the draft's package, and that package."""
    launch = draft.launch
    if launch is None:
        return None
    runner = launch.command.replace("\\", "/").rsplit("/", 1)[-1].lower()
    ecosystem = _RUNNERS.get(runner)
    if ecosystem is None:
        return None
    try:
        index = package_index(runner, launch.args)
    except LaunchPlanError:  # saving it gives the reason
        return None
    package = _package(ecosystem, launch.args[index]) if index is not None else None
    return (index, package) if index is not None and package is not None else None


def _given(package: _Package) -> str | None:
    """The release the paste names itself, if it names one."""
    if package.version is not None and is_exact_release(package.version) and not package.ranged:
        return package.version
    return None


def _query(package: _Package) -> _Query | None:
    """The lookup that pins ``package``, or ``None`` for a named release, a range, or a tag on PyPI."""
    tag = package.version or "latest"
    if _given(package) is not None or package.ranged or not _TAG.match(tag):
        return None
    if package.ecosystem == "pypi":
        if tag != "latest":
            return None
        return "pypi", _pypi_name(package.name), tag
    return "npm", package.name, tag


async def _look_up(queries: Iterable[_Query | None]) -> dict[_Query, str | None]:
    """What each distinct lookup found; one missing from the result was not made in time."""
    wanted = dict.fromkeys(query for query in queries if query is not None)
    found: dict[_Query, str | None] = {
        query: version for query in wanted if (version := releases.cached(*query)) is not None
    }
    asking = [query for query in wanted if query not in found][:MAX_LOOKUPS]
    loop = asyncio.get_running_loop()
    deadline = loop.time() + LOOKUP_DEADLINE_S
    gate = asyncio.Semaphore(CONCURRENT_LOOKUPS)

    async def one(query: _Query) -> None:
        async with gate:
            left = deadline - loop.time()
            if left > 0:
                timeout = min(LOOKUP_TIMEOUT_S, left)
                found[query] = await releases.current(*query, timeout=timeout)

    tasks: list[asyncio.Task[None]] = []

    def stop() -> None:  # these lookups only: the caller's task is never cancelled here
        for task in tasks:
            task.cancel()

    backstop = loop.call_at(deadline + LOOKUP_BACKSTOP_S, stop)
    try:
        async with asyncio.TaskGroup() as lookups:
            tasks.extend(lookups.create_task(one(query)) for query in asking)
    finally:
        backstop.cancel()
    if len(found) < len(wanted):
        logger.info(
            "agent_mcp_package_lookups_stopped",
            extra={
                "event": "agent_mcp_package_lookups_stopped",
                "packages": len(wanted),
                "answered": len(found),
            },
        )
    return found


def _release(
    package: _Package, found: Mapping[_Query, str | None]
) -> tuple[str | None, str | None]:
    """The release to pin and what the owner is told, or ``None`` and why not."""
    example = package.pinned("1.2.3")
    given = _given(package)
    if given is not None:
        return given, None  # ``uvx pkg@1.2.3``: rewritten as ``==``, nothing to say
    query = _query(package)
    if query is None:
        return None, f"name one release of {package.name}, for example {example}"
    version = found.get(query)
    if version is None:  # the lookup failed, or was not made in time
        return None, (
            f"the current release of {package.name} could not be looked up; "
            f"name one, for example {example}"
        )
    return version, f"pinned to {package.name} {version}, its current release"


def _pinned(
    draft: ImportDraft,
    target: tuple[int, _Package] | None,
    found: Mapping[_Query, str | None],
) -> ImportDraft:
    if target is None or draft.launch is None or target[1].exact:
        return draft
    index, package = target
    version, note = _release(package, found)
    if version is None:
        return replace(draft, unpinned=note)
    warnings = (*draft.warnings, note) if note else draft.warnings
    args = list(draft.launch.args)
    args[index] = package.pinned(version)
    return replace(draft, launch=replace(draft.launch, args=tuple(args)), warnings=warnings)


async def pin_import(result: ImportResult) -> ImportResult:
    """``result`` with each command's package pinned to one release where it can be."""
    targets = [_target(draft) for draft in result.drafts]
    found = await _look_up(_query(target[1]) for target in targets if target is not None)
    pairs = zip(result.drafts, targets, strict=True)
    return replace(result, drafts=tuple(_pinned(draft, target, found) for draft, target in pairs))
