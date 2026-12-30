"""Agent CLI versions this host downloaded, kept as local Docker images.

``runtime_downloads`` builds each version into an image of its own: the sandbox image plus
``/opt/runtimes/<runtime>/<version>``. Docker is the store because the runner, each turn
process and the sandbox manager share nothing else.

A retained chat never runs from one of these images: the version's files are copied into
its writable layer the first time a member starts (``runtime_install``), so they can be
removed without touching any chat. Images are keyed by the sandbox image they were built
on, since the check a version passed is a check against that image.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from cloud_agent_host.container.chat_sandbox_models import (
    CHAT_NAMESPACE_LABEL,
    CHAT_RUNTIME_LABEL,
    CHAT_RUNTIME_VERSION_LABEL,
)
from cloud_agent_shared.runtime_catalog import downloadable_runtimes
from cloud_agent_shared.runtime_downloads import is_exact_version

if TYPE_CHECKING:
    from collections.abc import Callable, Collection

LABEL = "org.freeinference.runtime-download"
#: Which deployment downloaded it: some machines' Docker daemon is shared by several.
NAMESPACE_LABEL = f"{LABEL}.namespace"
RUNTIME_LABEL = f"{LABEL}.runtime"
VERSION_LABEL = f"{LABEL}.version"
#: Transient install and probe containers, which a restarted runner removes.
WORK_LABEL = f"{LABEL}.work"
#: The stopped container a chat copies a tree out of (``tree_copy``), which pins its image
#: until the copy, or else the downloader, removes it.
SOURCE_LABEL = f"{LABEL}.source"

#: How old the menu may be before it is read again in the background.
_CACHE_S = 5.0
#: The oldest menu answered without waiting for Docker.
_STALE_S = 60.0
#: How long what chats run is reused for a menu too long to report.
_IN_USE_CACHE_S = 60.0


@dataclass(frozen=True)
class RuntimeImage:
    """One downloaded version, built on one sandbox image."""

    runtime: str
    version: str
    #: The first 12 hex digits of the sandbox image ID it was built on.
    base: str
    ref: str


def repository(namespace: str) -> str:
    """This deployment's repository name for downloaded versions.

    The readable name loses case and punctuation, so the digest of the exact namespace
    keeps two deployments on one Docker daemon apart.
    """
    digest = hashlib.sha256(namespace.encode()).hexdigest()[:12]
    readable = re.sub(r"[^a-z0-9]+", "-", namespace.lower()).strip("-") or "default"
    return f"{readable}-agent-runtime-{digest}"


def short_id(image_id: str) -> str:
    """``sha256:abcdef…`` → ``abcdef012345``: what tags and labels carry."""
    return image_id.removeprefix("sha256:")[:12]


def image_ref(namespace: str, runtime: str, version: str, base: str) -> str:
    """The tag of ``runtime`` ``version`` built on sandbox image ``base``."""
    return f"{repository(namespace)}:{runtime}_{version}_{short_id(base)}"


def _parse(ref: str, namespace: str) -> RuntimeImage | None:
    repo, _, tag = ref.rpartition(":")
    if repo != repository(namespace):
        return None
    parts = tag.split("_")
    if len(parts) != 3:
        return None
    runtime, version, base = parts
    if runtime not in downloadable_runtimes() or not is_exact_version(version):
        return None
    if not re.fullmatch(r"[0-9a-f]{12}", base):
        return None
    return RuntimeImage(runtime=runtime, version=version, base=base, ref=ref)


def discover(docker: str, namespace: str) -> list[RuntimeImage]:
    """Every downloaded version this deployment holds; empty if Docker cannot say."""
    return discover_or_none(docker, namespace) or []


def discover_or_none(docker: str, namespace: str) -> list[RuntimeImage] | None:
    """Every downloaded version this deployment holds; ``None`` if Docker cannot say."""
    listed = _read(
        docker,
        [
            "image",
            "ls",
            "--filter",
            f"label={NAMESPACE_LABEL}={namespace}",
            "--format",
            "{{.Repository}}:{{.Tag}}",
        ],
    )
    if listed is None:
        return None
    found = (_parse(line.strip(), namespace) for line in listed.splitlines())
    return [image for image in found if image is not None]


def _read(docker: str, args: list[str], timeout: float = 15) -> str | None:
    """What one Docker command prints, or None if it fails."""
    try:
        done = subprocess.run(
            [docker, *args], capture_output=True, text=True, timeout=timeout, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def chat_versions(docker: str, namespace: str) -> set[tuple[str, str]] | None:
    """The (runtime, version) each chat container and checkpoint image of ``namespace`` runs.

    ``None`` when Docker cannot say: a caller removing images must then keep every version.
    """
    owned = [
        "--filter",
        f"label={CHAT_NAMESPACE_LABEL}={namespace}",
        "--filter",
        f"label={CHAT_RUNTIME_VERSION_LABEL}",
    ]
    fields = "\t".join(
        '{{.Label "' + label + '"}}' for label in (CHAT_RUNTIME_LABEL, CHAT_RUNTIME_VERSION_LABEL)
    )
    containers = _read(docker, ["ps", "--all", *owned, "--format", fields])
    images = _read(docker, ["image", "ls", "--quiet", "--no-trunc", *owned])
    if containers is None or images is None:
        return None
    found: set[tuple[str, str]] = set()
    for line in containers.splitlines():
        runtime, _, version = line.partition("\t")
        found.add((runtime, version))
    ids = sorted(set(images.split()))
    if ids:
        # ``image ls`` cannot print labels; one inspect reads them all.
        inspected = _read(docker, ["image", "inspect", "--format", "{{json .Config.Labels}}", *ids])
        if inspected is None:
            return None
        for line in inspected.splitlines():
            with contextlib.suppress(ValueError):
                labels = json.loads(line)
                if isinstance(labels, dict):
                    found.add(
                        (
                            str(labels.get(CHAT_RUNTIME_LABEL) or ""),
                            str(labels.get(CHAT_RUNTIME_VERSION_LABEL) or ""),
                        )
                    )
    return {pair for pair in found if all(pair)}


def image_id(docker: str, ref: str) -> str | None:
    """The full ID of a local image, or None if it is not there."""
    value = (_read(docker, ["image", "inspect", ref, "--format", "{{.Id}}"], 30) or "").strip()
    return value if value.startswith("sha256:") else None


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("-", 1)[0].split("."))


def by_runtime(images: list[RuntimeImage]) -> dict[str, list[str]]:
    """Downloaded versions per runtime, oldest first."""
    versions: dict[str, set[str]] = {}
    for image in images:
        versions.setdefault(image.runtime, set()).add(image.version)
    return {runtime: sorted(found, key=_version_key) for runtime, found in versions.items()}


class DownloadedVersions:
    """A cached :func:`discover_or_none`, for the version stamp, read off the paths that wait on it.

    Listing images takes seconds on a host that holds many, and every beat and claim asks. A
    menu older than ``_CACHE_S`` is answered and read again in the background; a caller waits
    for Docker only for the first menu, after :meth:`invalidate`, or past ``_STALE_S``. While
    Docker cannot say, the menu held stands: a chat created without its version keeps another.
    """

    def __init__(self, docker: str, namespace: str) -> None:
        self._docker = docker
        self._namespace = namespace
        self._lock = threading.Lock()
        #: When the menu held was read; ``None`` makes the next caller wait for a new one.
        self._read_at: float | None = None
        self._versions: dict[str, list[str]] = {}
        #: Moved on by every invalidation and awaited read, so a background read begun
        #: before either never replaces it.
        self._generation = 0
        self._refresher: threading.Thread | None = None
        #: The versions this host was told to hold, wired in by the runner.
        self.targets: Callable[[], Collection[tuple[str, str]]] | None = None
        #: Its own lock: reading what chats run must not hold up a menu already held.
        self._in_use_lock = threading.Lock()
        self._in_use: set[tuple[str, str]] = set()
        self._in_use_at = float("-inf")

    def versions(self, *, fresh: bool = False) -> dict[str, list[str]]:
        """Downloaded versions per runtime; ``fresh`` waits for Docker to be read now."""
        with self._lock:
            now = time.monotonic()
            if fresh or self._read_at is None or now - self._read_at >= _STALE_S:
                images = discover_or_none(self._docker, self._namespace)
                if images is not None:
                    self._versions = by_runtime(images)
                    self._generation += 1
                if images is not None or self._read_at is not None:
                    # After a failure too, or each caller would wait for a Docker that hangs. But
                    # not without a current menu: the next caller must ask for it again.
                    self._read_at = now
            elif now - self._read_at >= _CACHE_S and self._refresher is None:
                self._refresher = threading.Thread(
                    target=self._refresh,
                    args=(self._generation,),
                    name="agent-runtime-versions",
                    daemon=True,
                )
                self._refresher.start()
            return {runtime: list(found) for runtime, found in self._versions.items()}

    def _refresh(self, generation: int) -> None:
        """Read Docker in the background; keep what it says unless something newer came first."""
        started = time.monotonic()
        images: list[RuntimeImage] | None = None
        try:
            images = discover_or_none(self._docker, self._namespace)
        finally:
            with self._lock:
                self._refresher = None
                if images is not None and generation == self._generation:
                    self._versions = by_runtime(images)
                    self._read_at = started

    def needed(self) -> set[tuple[str, str]]:
        """What a menu too long to report keeps first: targets, and what chats run."""
        with self._in_use_lock:
            if time.monotonic() - self._in_use_at >= _IN_USE_CACHE_S:
                found = chat_versions(self._docker, self._namespace)
                if found is not None:
                    self._in_use = found
                self._in_use_at = time.monotonic()
            needed = set(self._in_use)
        if self.targets is not None:
            needed.update(self.targets())
        return needed

    def invalidate(self) -> None:
        """Make the next caller wait for Docker: a version was added or removed."""
        with self._lock:
            self._read_at = None
            self._generation += 1
