"""Download the agent CLI versions an admin updated to, and check each one.

Every heartbeat answer carries the control plane's *targets*, at most two exact versions
per runtime. This runner keeps each installed as a local image (``runtime_images``) built
on its sandbox image, and reports its progress on the next beat; the control plane
switches new chats to a version once every online host reports it ready.

Each step runs in a container of its own with every capability dropped, and only the
first has a network:

1. **Fetch** (``_FETCH``): npm unpacks the package and its dependencies, checking each
   against the registry's integrity hash, and runs no script. ``--before`` pins dependency
   resolution to the moment the admin asked, so every host installs the same tree.
2. **Install scripts, offline**: ``npm rebuild`` under the sandboxes' runtime, then the
   binary must report exactly the version asked for. The finished tree is copied onto a
   fresh container of the sandbox image, so the image kept is one layer.
3. **Check**: one real turn through this release's driver against a model on loopback
   (``runtime_probe``), under the sandboxes' runtime too.
4. **Keep**: only a version that passed is tagged where hosts look for it.

An agent no image may carry (``runtime_catalog.release_runtimes``) is the vendor's own
release instead, pinned in the catalog by digest for each architecture
(``_FETCH_RELEASE``). It runs only on its owner's own vendor sign-in, which no host holds,
so its check is a session the CLI must refuse for want of one.

A version is removed once no heartbeat answer names it and no chat container or checkpoint
image runs it.
"""

from __future__ import annotations

import contextlib
import logging
import subprocess
import threading
import time
from typing import TYPE_CHECKING, Any

from cloud_agent_host.bounded_output import OutputLimitExceeded, capture_bounded
from cloud_agent_host.cli_versions.runtime_probe import (
    ContainerBounds,
    ProbeResult,
    probe_runtime,
    sandbox_bounds,
)
from cloud_agent_host.container.runtime_images import (
    NAMESPACE_LABEL,
    RUNTIME_LABEL,
    SOURCE_LABEL,
    VERSION_LABEL,
    WORK_LABEL,
    chat_versions,
    discover,
    discover_or_none,
    image_id,
    image_ref,
    repository,
    short_id,
)
from cloud_agent_host.container.sandbox import runtime_bin_dir
from cloud_agent_host.local_settings import host_setting
from cloud_agent_shared.runtime_catalog import downloadable_runtimes, runtime_release
from cloud_agent_shared.runtime_downloads import (
    DOWNLOAD_ERROR_MAX_CHARS,
    DOWNLOADING,
    FAILED,
    MAX_TARGETS_PER_RUNTIME,
    READY,
    DownloadReport,
    DownloadTarget,
    reports_version,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from cloud_agent_host.container.runtime_images import RuntimeImage

logger = logging.getLogger("cloud_agent_host.runtime_downloads")

#: The Docker network the fetch step runs on.
ENV_RUNTIME_DOWNLOAD_NETWORK = "AGENT_RUNTIME_DOWNLOAD_NETWORK"
#: Docker's default bridge: the one network the fetch keeps the sandboxes' runtime on.
DEFAULT_DOWNLOAD_NETWORK = "bridge"
#: The npm registry to download from; empty is the public one.
ENV_RUNTIME_REGISTRY_URL = "AGENT_RUNTIME_REGISTRY_URL"

FETCH_TIMEOUT_S = 900.0
SCRIPTS_TIMEOUT_S = 600.0
_DOCKER_TIMEOUT_S = 120.0
#: The most an install container may write to stdout, and to stderr: far past any honest install.
_INSTALL_OUTPUT_BYTES = 8 * 1024 * 1024

#: How long a version must go unneeded before it is removed. A new chat is given its version
#: when claimed, but holds it by its container's label only once that container exists.
UNNEEDED_GRACE_S = 600.0
#: How long unresolved work waits before looking again.
_POLL_S = 60.0
#: The same on a host whose targets are all ready: only a new sandbox image, which has no
#: change notification, is left to notice.
_SETTLED_AUDIT_S = 15 * 60.0
#: How old a chat's copy source must be before it counts as left behind (Docker's ``until``
#: filter); a copy streams for at most a few minutes.
LEFT_BEHIND_SOURCE_AGE = "1h"

#: Reported while each step runs; the admin page eases between them.
_PROGRESS_FETCH = 5
_PROGRESS_SCRIPTS = 55
_PROGRESS_CHECK = 75
_PROGRESS_DONE = 100

#: npm still runs a git dependency's ``prepare`` under ``--ignore-scripts``. Every script
#: goes through its script shell, so ``/bin/false`` there fails the fetch instead.
_FETCH = (
    'set -e; npm install --global --prefix "$1" --ignore-scripts --script-shell=/bin/false '
    '--no-audit --no-fund --before "$2" "$3"; rm -rf /tmp/npm-cache'
)
_SCRIPTS = 'set -e; npm rebuild --global --prefix "$1"; "$1/bin/$2" --version'
#: Arguments: the prefix, the file's URL, its pinned SHA-256 and size, the binary's name,
#: and the tarball member that is the binary (empty when the file is). HTTPS only,
#: redirects included, and nothing of the file is used until its digest matches. It
#: downloads beside the binary and is renamed to it, as a release can be hundreds of
#: megabytes. Only that one member leaves a tarball, streamed to a name this script chooses.
_FETCH_RELEASE = (
    'set -eu; mkdir -p "$1/bin"; part="$1/bin/.$5.part"; '
    'curl --fail --silent --show-error --location --proto "=https" --proto-redir "=https" '
    '--max-filesize "$4" --retry 3 --output "$part" "$2"; '
    'echo "$3  $part" | sha256sum --check --strict --quiet -; '
    'if test -n "$6"; then tar -xzOf "$part" "$6" > "$part.member"; mv "$part.member" "$part"; fi; '
    'chmod 0755 "$part"; mv "$part" "$1/bin/$5"'
)
#: A vendor's release has no install scripts: its binary need only answer.
_RELEASE_SCRIPTS = '"$1/bin/$2" --version'


class _StepError(Exception):
    """One install step failed; the message is what the admin page shows."""


def _tail(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return " | ".join(lines[-3:])[-200:]


#: A target's identity on this host: one runtime, one version.
_Key = tuple[str, str]


def _key(target: DownloadTarget) -> _Key:
    return (target.runtime, target.version)


class RuntimeDownloads:
    """Keep this host's downloaded versions in step with the control plane.

    ``apply`` and ``report`` are called from the heartbeat thread; the work runs on a thread
    of its own, one version at a time, so a long fetch never delays a beat. ``on_change`` is
    called when a report changes or a version is removed, so the heartbeat can carry it now.
    """

    def __init__(
        self,
        *,
        docker: str,
        image: str,
        namespace: str,
        image_menu: Callable[[], dict[str, list[str]]],
        network: str = DEFAULT_DOWNLOAD_NETWORK,
        registry: str | None = None,
        container_runtime: str | None = None,
        sandbox_settings: Callable[[], Mapping[str, float]] | None = None,
        probe: Callable[..., ProbeResult] = probe_runtime,
        on_change: Callable[[], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._docker = docker
        self._image = image
        self._namespace = namespace
        self._image_menu = image_menu
        self._network = network
        self._registry = registry
        self._container_runtime = container_runtime
        self._sandbox_settings = sandbox_settings
        self._probe = probe
        self._on_change = on_change
        self._clock = clock
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        #: In the control plane's order: the version new chats use comes first.
        self._targets: dict[_Key, DownloadTarget] = {}
        self._reports: dict[_Key, DownloadReport] = {}
        #: (nonce, base) last attempted per target: a failure is not retried
        #: until the admin asks again or a new sandbox image arrives.
        self._attempted: dict[_Key, tuple[str, str]] = {}
        #: Every version the latest answer named. Nothing is removed until the first one.
        self._named: frozenset[_Key] | None = None
        #: Every version an answer named since a cleanup last looked, dropped again or not:
        #: a chat claimed on it may not run it yet, so its grace period starts afresh.
        self._named_meanwhile: set[_Key] = set()
        #: Whether a cleanup is owed though there is nothing to download.
        self._cleanup_due = False
        #: When each held version was first seen unneeded; worker thread only.
        self._unneeded_since: dict[_Key, float] = {}
        self._thread: threading.Thread | None = None

    def set_registry(self, registry: str) -> bool:
        """Adopt the control plane's registry for later downloads; whether it changed.

        ``""`` is the public registry. Until the first answer, the host's own value stays.
        """
        adopted = registry.strip().rstrip("/") or None
        with self._lock:
            changed = adopted != self._registry
            self._registry = adopted
        return changed

    def registry_report(self) -> dict[str, str]:
        """The registry the next download uses, as the heartbeat reports it."""
        with self._lock:
            return {"runtime_registry_url": self._registry or ""}

    def apply(self, targets: list[Any]) -> None:
        """Adopt the targets from one heartbeat answer."""
        adopted: dict[_Key, DownloadTarget] = {}
        per_runtime: dict[str, int] = {}
        for raw in targets:
            target = DownloadTarget.from_wire(raw)
            if target is None or target.runtime not in downloadable_runtimes():
                continue
            if _key(target) not in adopted:
                if per_runtime.get(target.runtime, 0) >= MAX_TARGETS_PER_RUNTIME:
                    continue
                per_runtime[target.runtime] = per_runtime.get(target.runtime, 0) + 1
            adopted[_key(target)] = target
        # A target this host cannot use may still name a version it holds.
        named = frozenset(
            (raw["runtime"], raw["version"])
            for raw in targets
            if isinstance(raw, dict)
            and isinstance(raw.get("runtime"), str)
            and isinstance(raw.get("version"), str)
        )
        with self._lock:
            changed = adopted != self._targets
            self._targets = adopted
            if named != self._named:
                self._named = named
                self._named_meanwhile |= named
                self._cleanup_due = True
                changed = True
            for key in list(self._reports):
                current = adopted.get(key)
                if current is None or current.nonce != self._reports[key].nonce:
                    del self._reports[key]
        if changed:
            self._wake.set()

    def report(self) -> list[dict[str, object]]:
        """Each target's state on this host, as the heartbeat carries it."""
        with self._lock:
            return [report.to_wire() for report in self._reports.values()]

    def targets(self) -> frozenset[_Key]:
        """Every version this host was told to hold, for its menu to keep first."""
        with self._lock:
            return frozenset(self._targets) | (self._named or frozenset())

    def start(self) -> None:
        """Start working, on a thread of its own."""
        self._thread = threading.Thread(target=self._run, daemon=True, name="runtime-downloads")
        self._thread.start()

    def stop(self) -> None:
        """Stop taking work; a download cut short starts over on the next start."""
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=5.0)

    def _set(
        self, target: DownloadTarget, state: str, progress: int, error: str | None = None
    ) -> None:
        report = DownloadReport(
            runtime=target.runtime,
            version=target.version,
            nonce=target.nonce,
            state=state,
            progress=progress,
            error=None if error is None else error[:DOWNLOAD_ERROR_MAX_CHARS],
        )
        with self._lock:
            current = self._targets.get(_key(target))
            if current != target:
                return
            if self._reports.get(_key(target)) == report:
                return
            self._reports[_key(target)] = report
        self._changed()

    def _changed(self) -> None:
        if self._on_change is not None:
            with contextlib.suppress(Exception):
                self._on_change()

    def _next(self, base_id: str, inventory: list[RuntimeImage]) -> DownloadTarget | None:
        """The first target this host does not yet hold, settling the rest."""
        installed = {
            (image.runtime, image.version) for image in inventory if image.base == short_id(base_id)
        }
        menu = self._image_menu()
        with self._lock:
            targets = list(self._targets.values())
        for target in targets:
            if _key(target) in installed or target.version in menu.get(target.runtime, []):
                self._set(target, READY, _PROGRESS_DONE)
                continue
            if self._attempted.get(_key(target)) == (target.nonce, base_id):
                continue
            return target
        return None

    def _poll_interval(self) -> float:
        with self._lock:
            settled = (
                bool(self._targets)
                and not self._cleanup_due
                and all(
                    (report := self._reports.get(key)) is not None and report.state == READY
                    for key in self._targets
                )
            )
        return _SETTLED_AUDIT_S if settled else _POLL_S

    def _reconcile(self) -> float:
        """Run one reconciliation and return seconds until an unaided retry."""
        with self._lock:
            idle = not self._targets and not self._cleanup_due
        if idle:
            return _POLL_S
        base_id = image_id(self._docker, self._image)
        inventory = discover_or_none(self._docker, self._namespace)
        target = None
        if base_id is None:
            with self._lock:
                targets = list(self._targets.values())
            for missing in targets:
                self._set(missing, FAILED, 0, f"sandbox image {self._image} is not on this host")
        else:
            target = self._next(base_id, inventory or [])
            if target is not None:
                self._attempted[_key(target)] = (target.nonce, base_id)
                self._download(target, base_id)
                inventory = discover_or_none(self._docker, self._namespace)
        self._clean_up(inventory)
        return self._poll_interval() if target is None else 0.0

    def _run(self) -> None:
        try:
            self._remove_leftovers()
        except Exception:
            logger.exception(
                "runtime download cleanup failed",
                extra={"event": "runtime_download_cleanup_error"},
            )
        while not self._stop.is_set():
            self._wake.clear()
            delay = _POLL_S
            try:
                delay = self._reconcile()
            except Exception:
                logger.exception(
                    "runtime download loop failed", extra={"event": "runtime_download_loop_error"}
                )
                self._clean_up(discover_or_none(self._docker, self._namespace))
            if delay > 0:
                self._wake.wait(delay)

    def _download(self, target: DownloadTarget, base_id: str) -> None:
        log = {"runtime": target.runtime, "version": target.version}
        logger.info("runtime download started", extra={"event": "runtime_download_started", **log})
        self._set(target, DOWNLOADING, _PROGRESS_FETCH)
        try:
            self._install(target, base_id)
        except _StepError as exc:
            logger.warning(
                "runtime download failed",
                extra={"event": "runtime_download_failed", "error": str(exc), **log},
            )
            self._set(target, FAILED, 0, str(exc))
            return
        except Exception as exc:
            logger.exception(
                "runtime download crashed", extra={"event": "runtime_download_crashed", **log}
            )
            self._set(target, FAILED, 0, f"{target.runtime} {target.version}: {exc}")
            return
        logger.info("runtime download ready", extra={"event": "runtime_download_ready", **log})
        self._set(target, READY, _PROGRESS_DONE)

    def _docker_run(
        self, args: list[str], *, timeout: float = _DOCKER_TIMEOUT_S
    ) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(
                [self._docker, *args],
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise _StepError(f"docker {args[0]} timed out after {int(timeout)}s") from exc

    def _bounds(self) -> ContainerBounds:
        """What package code may use here: a sandbox's bounds as set now.

        Never more CPUs than Docker counts, since it refuses to create such a container.
        """
        settings = {} if self._sandbox_settings is None else self._sandbox_settings()
        try:
            memory_mib = int(host_setting("sandbox_memory_mib", settings))
            millicores = int(host_setting("sandbox_cpu_millicores", settings))
        except ValueError as exc:
            raise _StepError(str(exc)) from exc
        counted = self._docker_run(["info", "--format", "{{.NCPU}}"])
        try:
            cpus = int(counted.stdout) if counted.returncode == 0 else 0
        except ValueError:
            cpus = 0
        if cpus > 0:
            millicores = min(millicores, cpus * 1000)
        return sandbox_bounds(memory_mib, millicores)

    def _container(
        self,
        image: str,
        network: str,
        script: str,
        *args: str,
        runtime: str | None,
        bounds: ContainerBounds,
    ) -> str:
        created = self._docker_run(
            [
                "create",
                *(["--runtime", runtime] if runtime else []),
                "--network",
                network,
                # Root, so the tree is owned by root, but with every capability dropped.
                "--user",
                "0:0",
                "--cap-drop",
                "ALL",
                "--security-opt",
                "no-new-privileges",
                "--pids-limit",
                "1024",
                "--memory",
                bounds.memory,
                # No swap beyond the memory limit.
                "--memory-swap",
                bounds.memory,
                "--cpus",
                bounds.cpus,
                "--label",
                f"{WORK_LABEL}={self._namespace}",
                "--env",
                "HOME=/tmp",
                "--env",
                "npm_config_cache=/tmp/npm-cache",
                "--env",
                "npm_config_update_notifier=false",
                *(["--env", f"npm_config_registry={self._registry}"] if self._registry else []),
                "--entrypoint",
                "/bin/sh",
                image,
                "-c",
                script,
                "sh",
                *args,
            ]
        )
        if created.returncode != 0:
            raise _StepError(f"could not create an install container: {_tail(created.stderr)}")
        return created.stdout.strip()

    def _attach(self, container: str, timeout: float) -> subprocess.CompletedProcess[str]:
        """Run an install container to its end. A package's code chooses what it writes."""
        argv = [self._docker, "start", "--attach", container]
        try:
            ran = capture_bounded(
                argv,
                env=None,
                timeout=timeout,
                max_stdout_bytes=_INSTALL_OUTPUT_BYTES,
                max_stderr_bytes=_INSTALL_OUTPUT_BYTES,
            )
        except (OutputLimitExceeded, subprocess.TimeoutExpired) as exc:
            # Only the client has ended.
            self._docker_run(["rm", "-f", container])
            raise _StepError(
                f"docker start timed out after {int(timeout)}s"
                if isinstance(exc, subprocess.TimeoutExpired)
                else f"the install wrote more than {_INSTALL_OUTPUT_BYTES >> 20} MiB of output"
            ) from exc
        return subprocess.CompletedProcess(
            argv,
            ran.returncode,
            ran.stdout.decode("utf-8", "replace"),
            ran.stderr.decode("utf-8", "replace"),
        )

    def _install(self, target: DownloadTarget, base_id: str) -> None:
        definition = downloadable_runtimes()[target.runtime]
        prefix = runtime_bin_dir(target.runtime, target.version).removesuffix("/bin")
        name = f"{target.runtime} {target.version}"
        final = image_ref(self._namespace, target.runtime, target.version, base_id)
        candidate = final.replace(
            repository(self._namespace), f"{repository(self._namespace)}-candidate", 1
        )
        bounds = self._bounds()
        fetched_image = self._fetch(target, prefix, bounds)

        self._set(target, DOWNLOADING, _PROGRESS_SCRIPTS)
        scripts: str | None = None
        try:
            # Inside the try: a container Docker refuses to create must not strand the
            # fetched tree below.
            scripts = self._container(
                fetched_image,
                "none",
                _RELEASE_SCRIPTS if definition.releases else _SCRIPTS,
                prefix,
                definition.binary,
                runtime=self._container_runtime,
                bounds=bounds,
            )
            ran = self._attach(scripts, SCRIPTS_TIMEOUT_S)
            if ran.returncode != 0:
                raise _StepError(f"{name} did not install: {_tail(ran.stdout + ran.stderr)}")
            # Either stream: pi before 0.84.0 prints its version to stderr.
            if not (
                reports_version(ran.stdout, target.version)
                or reports_version(ran.stderr, target.version)
            ):
                raise _StepError(
                    f"{name} reports a different version: {_tail(ran.stdout + ran.stderr)}"
                )
            self._keep_tree(scripts, prefix, candidate, target)
        finally:
            if scripts is not None:
                self._docker_run(["rm", "-f", scripts])
            # Frees the fetch's layer, which held every file a second time.
            self._docker_run(["rmi", fetched_image])

        try:
            self._set(target, DOWNLOADING, _PROGRESS_CHECK)
            result = self._probe(
                docker=self._docker,
                image=candidate,
                runtime_id=target.runtime,
                version=target.version,
                label=f"{WORK_LABEL}={self._namespace}",
                container_runtime=self._container_runtime,
                bounds=bounds,
            )
            if not result.ok:
                raise _StepError(result.detail or f"{name} failed its check")
            tagged = self._docker_run(["tag", candidate, final])
            if tagged.returncode != 0:
                raise _StepError(f"could not keep {name}: {_tail(tagged.stderr)}")
        finally:
            self._docker_run(["rmi", candidate])
        self._forget_other_bases(target, base_id)

    def _fetch(self, target: DownloadTarget, prefix: str, bounds: ContainerBounds) -> str:
        """Download ``target`` into ``prefix`` on the sandbox image; the image saved from it."""
        definition = downloadable_runtimes()[target.runtime]
        name = f"{target.runtime} {target.version}"
        if definition.releases:
            script, args = _FETCH_RELEASE, self._release_args(target, prefix)
        else:
            script = _FETCH
            args = (prefix, target.before, f"{definition.npm_package}@{target.version}")
        # A network a host names for the fetch may be one a Kata guest cannot use, so there
        # it runs on Docker's default runtime, as it can with no package code in it.
        fetch = self._container(
            self._image,
            self._network,
            script,
            *args,
            runtime=(
                self._container_runtime if self._network == DEFAULT_DOWNLOAD_NETWORK else None
            ),
            bounds=bounds,
        )
        try:
            fetched = self._attach(fetch, FETCH_TIMEOUT_S)
            if fetched.returncode != 0:
                output = _tail(fetched.stdout + fetched.stderr)
                raise _StepError(
                    f"could not download {name} from {definition.publisher}: {output}"
                    if definition.releases
                    else f"npm could not download {name}: {output}"
                )
            committed = self._docker_run(["commit", fetch])
            if committed.returncode != 0:
                raise _StepError(
                    f"could not save the download of {name}: {_tail(committed.stderr)}"
                )
            return committed.stdout.strip()
        finally:
            self._docker_run(["rm", "-f", fetch])

    def _release_args(self, target: DownloadTarget, prefix: str) -> tuple[str, ...]:
        """``_FETCH_RELEASE``'s arguments: the file pinned for the sandbox image's architecture."""
        name = f"{target.runtime} {target.version}"
        release = runtime_release(target.runtime, target.version)
        if release is None:
            raise _StepError(f"{name} is not a release the catalog pins")
        inspected = self._docker_run(
            ["image", "inspect", "--format", "{{.Architecture}}", self._image]
        )
        architecture = inspected.stdout.strip() if inspected.returncode == 0 else ""
        asset = release.asset(architecture)
        if asset is None:
            raise _StepError(f"{name} has no release for {architecture or 'this host'}")
        binary = downloadable_runtimes()[target.runtime].binary
        return (prefix, asset.url, asset.sha256, str(asset.size), binary, asset.member)

    def _keep_tree(self, source: str, prefix: str, candidate: str, target: DownloadTarget) -> None:
        """Commit ``prefix`` from ``source`` as one layer on the sandbox image."""
        name = f"{target.runtime} {target.version}"
        created = self._docker_run(
            [
                "create",
                "--network",
                "none",
                "--label",
                f"{WORK_LABEL}={self._namespace}",
                "--entrypoint",
                "/bin/true",
                self._image,
            ]
        )
        if created.returncode != 0:
            raise _StepError(f"could not prepare {name}: {_tail(created.stderr)}")
        clean = created.stdout.strip()
        try:
            reader = subprocess.Popen(
                [self._docker, "cp", f"{source}:{prefix}", "-"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
            try:
                copied = subprocess.run(
                    [self._docker, "cp", "-", f"{clean}:{prefix.rsplit('/', 1)[0]}"],
                    stdin=reader.stdout,
                    capture_output=True,
                    timeout=SCRIPTS_TIMEOUT_S,
                    check=False,
                )
            finally:
                if reader.stdout is not None:
                    reader.stdout.close()
                try:
                    read = reader.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    reader.kill()
                    reader.wait()
                    read = -1
            if read != 0 or copied.returncode != 0:
                raise _StepError(f"could not save {name}")
            labelled = self._docker_run(
                [
                    "commit",
                    # ``docker commit`` keeps the container's labels, and every container
                    # made from the image would inherit this one. Docker cannot unset a
                    # label, but the leftover filter does not match an empty value.
                    "--change",
                    f"LABEL {WORK_LABEL}=",
                    "--change",
                    f"LABEL {NAMESPACE_LABEL}={self._namespace}",
                    "--change",
                    f"LABEL {RUNTIME_LABEL}={target.runtime}",
                    "--change",
                    f"LABEL {VERSION_LABEL}={target.version}",
                    clean,
                    candidate,
                ]
            )
            if labelled.returncode != 0:
                raise _StepError(f"could not save {name}: {_tail(labelled.stderr)}")
        finally:
            self._docker_run(["rm", "-f", clean])

    def _forget_other_bases(self, target: DownloadTarget, base_id: str) -> None:
        """Drop this version's builds on older sandbox images: a chat has its own copy."""
        for image in discover(self._docker, self._namespace):
            if (image.runtime, image.version) == (
                target.runtime,
                target.version,
            ) and image.base != short_id(base_id):
                self._docker_run(["rmi", image.ref])

    def _clean_up(self, inventory: list[RuntimeImage] | None) -> None:
        """Remove what nothing needs; a failure is logged, never raised.

        ``inventory`` is ``None`` when Docker could not say what this host holds.
        """
        try:
            self._remove_left_behind_sources()
            self._remove_unneeded(inventory)
        except Exception:
            with self._lock:
                self._cleanup_due = True
            logger.exception(
                "runtime download cleanup failed",
                extra={"event": "runtime_download_cleanup_error"},
            )

    def _remove_left_behind_sources(self) -> None:
        """Remove the copy sources chats' processes died before removing.

        Each pins its version's image. ``container prune`` removes only containers that are
        not running, and ``until`` keeps the young ones, whose copy may still run.
        """
        self._docker_run(
            [
                "container",
                "prune",
                "--force",
                "--filter",
                f"label={SOURCE_LABEL}={self._namespace}",
                "--filter",
                f"until={LEFT_BEHIND_SOURCE_AGE}",
            ]
        )

    def _remove_unneeded(self, inventory: list[RuntimeImage] | None) -> None:
        """Remove the versions held here that nothing has needed for the grace period.

        A version is needed while the latest answer names it, or a chat container or
        checkpoint image of this deployment runs it. Builds on older sandbox images go by
        the same rule.
        """
        with self._lock:
            self._cleanup_due = False
            named = self._named
            named_meanwhile, self._named_meanwhile = self._named_meanwhile, set()
        for key in named_meanwhile:
            self._unneeded_since.pop(key, None)
        if named is None:
            # Time unneeded counts only while answers say what is needed.
            self._unneeded_since.clear()
            return
        if inventory is None:
            with self._lock:
                self._cleanup_due = True
            return
        held = [image for image in inventory if (image.runtime, image.version) not in named]
        if not held:
            self._unneeded_since.clear()
            return
        in_use = chat_versions(self._docker, self._namespace)
        if in_use is None:
            with self._lock:
                self._cleanup_due = True
            return
        now = self._clock()
        unneeded = {(image.runtime, image.version) for image in held} - in_use
        self._unneeded_since = {key: self._unneeded_since.get(key, now) for key in unneeded}
        waiting = removed = False
        for image in held:
            key = (image.runtime, image.version)
            if key not in unneeded:
                # Nothing tells this worker when that chat is deleted: look again.
                waiting = True
                continue
            if now - self._unneeded_since[key] < UNNEEDED_GRACE_S:
                waiting = True
                continue
            # An answer may have named it since this pass began.
            with self._lock:
                if self._named is None or key in self._named or key in self._named_meanwhile:
                    continue
            # Never forced: Docker refuses an image a container still uses, such as the
            # source a chat is copying from, and the next cleanup tries again.
            if self._docker_run(["rmi", image.ref]).returncode != 0:
                waiting = True
                continue
            removed = True
            logger.info(
                "runtime download removed",
                extra={
                    "event": "runtime_download_removed",
                    "runtime": image.runtime,
                    "version": image.version,
                },
            )
        if waiting:
            with self._lock:
                self._cleanup_due = True
        if removed:
            self._changed()

    def _remove_leftovers(self) -> None:
        """Remove work a runner stopped mid-download left behind."""
        listed = self._docker_run(
            ["ps", "--all", "--quiet", "--filter", f"label={WORK_LABEL}={self._namespace}"]
        )
        for container in listed.stdout.split():
            self._docker_run(["rm", "-f", container])
        candidates = self._docker_run(
            [
                "image",
                "ls",
                f"{repository(self._namespace)}-candidate",
                "--filter",
                f"label={NAMESPACE_LABEL}={self._namespace}",
                "--format",
                "{{.Repository}}:{{.Tag}}",
            ]
        )
        for ref in candidates.stdout.split():
            self._docker_run(["rmi", ref])
        # The image of a fetched version has no tag, and Docker 29 lists those only when asked.
        # It took the label from its container; a version that is kept has it empty.
        fetched = self._docker_run(
            [
                "image",
                "ls",
                "--quiet",
                "--no-trunc",
                "--filter",
                "dangling=true",
                "--filter",
                f"label={WORK_LABEL}={self._namespace}",
            ]
        )
        for image in fetched.stdout.split():
            self._docker_run(["rmi", image])
