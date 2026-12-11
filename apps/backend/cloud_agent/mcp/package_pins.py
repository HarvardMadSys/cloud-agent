"""Pinning a pasted command's package to the release that is current now.

A sandbox server runs one exactly pinned package (``launch._check_sandbox``):
``npx some-server`` would install whatever the registry publishes next, in a
sandbox where the server holds its keys. Almost no configuration anyone copies
names a version, though. READMEs say ``npx -y @scope/server`` or
``@scope/server@latest``, so refusing those made the most common paste fail.

An import therefore asks the registry, once, which release the pasted package
means today (no version, or a tag such as ``latest``) and writes that exact
version into the command the owner confirms and the platform stores. The
version is still decided once, when it is saved, and shown before it is: it
changes only when the owner edits the connection.

What it cannot pin stays as pasted, with a warning that says what to do, and
saving it is refused as before: a range (``^1.2``), a package or tag the
registry does not know, or a registry that cannot be reached.

What one import asks is bounded, whatever the paste holds. A release found
recently is answered from the cache. Each other package is looked up once,
however many servers name it, a few at a time, at most :data:`MAX_LOOKUPS`
of them. Each step of a lookup (connecting, the TLS handshake, each read)
waits at most the time left until a deadline, and a lookup still running a
little after it is stopped. A package not looked up is treated as one whose
lookup failed.

The registries are the public ones the sandbox's ``npx`` and ``uvx`` install
from.
"""

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import httpx

from cloud_agent.logging_utils import get_logger
from cloud_agent.mcp.launch import LaunchPlanError, is_exact_release, split_package_reference

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from cloud_agent.mcp.config_import import ImportDraft, ImportResult

logger = get_logger(__name__)

NPM_REGISTRY = "https://registry.npmjs.org"
PYPI_JSON_API = "https://pypi.org/pypi"
LOOKUP_TIMEOUT_S = 5.0
#: How long a release a registry named is reused. A preview runs on each edit
#: of the paste, and saving it asks again.
CACHE_S = 600.0
MAX_CACHED = 1024
#: How many lookups one import runs at once.
CONCURRENT_LOOKUPS = 4
#: How long one import's lookups may take, all together. The MCP catalog's
#: timeout for one request to its registry is a setting whose default is 15 s
#: (``mcp_catalog_request_timeout_s``), and 15 s is three rounds of lookups
#: that each wait their whole :data:`LOOKUP_TIMEOUT_S`. Each step of a lookup
#: (connecting, the TLS handshake, each read) waits at most the time left, so
#: a stalled step normally ends through its own timeout, which closes its
#: connection. A package not looked up by then keeps what was pasted, with
#: the warning a failed lookup gives.
LOOKUP_DEADLINE_S = 15.0
#: How much later an import stops a lookup still running. Its steps each wait
#: at most the time left, but together they can take longer: an answer that
#: keeps arriving, too slowly for a read timeout to end it, is the usual case.
LOOKUP_BACKSTOP_S = 1.0
#: The most packages one import asks a registry about; a release found
#: recently is answered from the cache and does not count. Four times the
#: servers one sandbox runs (``MAX_SANDBOX_MCP_SERVERS``), and a small part of
#: the cache (:data:`MAX_CACHED`), so one import does not fill it. The rest
#: keep what was pasted, as a package not looked up in time does.
MAX_LOOKUPS = 64

_RUNNERS = {"npx": "npm", "uvx": "pypi"}
#: A name npm publishes under: ASCII only, as npm takes no name that URL encoding
#: changes, and at most 214 characters, scope included. A longer name, or one
#: with a letter outside ASCII, is not looked up.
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
        """The exact version ``tag`` names for ``name``, or ``None``. Never raises.

        ``timeout`` bounds each step of a lookup: connecting, the TLS
        handshake, and each write and read.
        """
        key = (ecosystem, name, tag)
        cached = self.cached(*key)
        if cached is not None:
            return cached
        try:
            version = await self._lookup(ecosystem, name, tag, timeout)
        # A RecursionError is an answer nested deeper than the parser reads:
        # unreadable, like any other answer that is not JSON.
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
        async with httpx.AsyncClient(
            timeout=timeout,
            transport=self._transport,
            headers={"accept": "application/json"},
        ) as client:
            response = await client.get(url)
        if response.status_code != 200:
            return None
        document: Any = response.json()
        if ecosystem == "pypi":
            document = document.get("info") if isinstance(document, dict) else None
        value = document.get("version") if isinstance(document, dict) else None
        return value if isinstance(value, str) and is_exact_release(value) else None


#: The lookups imports use. Unit tests replace it, so none reaches a registry.
releases = Releases()


def _package(ecosystem: str, reference: str) -> _Package | None:
    """The package ``reference`` names, or ``None`` for one this cannot read."""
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
    ecosystem = _RUNNERS.get(launch.command.replace("\\", "/").rsplit("/", 1)[-1].lower())
    # The package is the first argument that is not a flag, as the launch
    # plan reads it (``launch._install_for``).
    index = next((i for i, arg in enumerate(launch.args) if not arg.startswith("-")), None)
    if ecosystem is None or index is None:
        return None
    package = _package(ecosystem, launch.args[index])
    return (index, package) if package is not None else None


def _given(package: _Package) -> str | None:
    """The release the paste names itself, if it names one."""
    if package.version is not None and is_exact_release(package.version) and not package.ranged:
        return package.version
    return None


def _query(package: _Package) -> _Query | None:
    """The lookup that pins ``package``, or ``None`` when none should be made.

    No lookup is made for a release the paste names itself, or for what no
    lookup turns into one release: a range, or a tag on PyPI, which has none.
    """
    tag = package.version or "latest"
    if _given(package) is not None or package.ranged or not _TAG.match(tag):
        return None
    if package.ecosystem == "pypi":
        if tag != "latest":
            return None
        return "pypi", _pypi_name(package.name), tag
    return package.ecosystem, package.name, tag


async def _look_up(queries: Iterable[_Query | None]) -> dict[_Query, str | None]:
    """What each distinct lookup found, each asked once, all by the deadline.

    A release found recently is answered from the cache. Of the rest, at most
    :data:`MAX_LOOKUPS` are asked, :data:`CONCURRENT_LOOKUPS` at a time, none
    after :data:`LOOKUP_DEADLINE_S`, and each waiting at most the time left
    then. A lookup still running :data:`LOOKUP_BACKSTOP_S` later is stopped.
    A lookup missing from the result was not made in time, and reads as one
    that failed.
    """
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
    """``draft`` with its package pinned to one release, or as pasted with a warning."""
    if target is None or draft.launch is None or target[1].exact:
        return draft
    index, package = target
    version, note = _release(package, found)
    warnings = (*draft.warnings, note) if note else draft.warnings
    if version is None:
        return replace(draft, warnings=warnings)
    args = list(draft.launch.args)
    args[index] = package.pinned(version)
    return replace(draft, launch=replace(draft.launch, args=tuple(args)), warnings=warnings)


async def _pin(drafts: Sequence[ImportDraft]) -> tuple[ImportDraft, ...]:
    """``drafts`` with each command's package pinned where it can be."""
    targets = [_target(draft) for draft in drafts]
    found = await _look_up(_query(target[1]) for target in targets if target is not None)
    pairs = zip(drafts, targets, strict=True)
    return tuple(_pinned(draft, target, found) for draft, target in pairs)


async def pin_draft(draft: ImportDraft) -> ImportDraft:
    """``draft`` with its package pinned to one release, or as pasted with a warning."""
    (pinned,) = await _pin((draft,))
    return pinned


async def pin_import(result: ImportResult) -> ImportResult:
    """``result`` with each command's package pinned where it can be.

    Each package is looked up once, however many servers name it, and every
    lookup by one deadline (:func:`_look_up`).
    """
    return replace(result, drafts=await _pin(result.drafts))


__all__ = ["Releases", "pin_draft", "pin_import", "releases"]
