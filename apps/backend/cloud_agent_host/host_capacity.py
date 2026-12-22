"""Bounded host-capacity observation for the runner's own Docker host.

Measures the Linux host running the Docker Engine, not this container: CPU, memory, the
filesystem of the sandbox writable layers, and a count of retained chat containers.

- The host's proc files are three read-only binds, never ``pid: host``, which would show
  a runner every process on the machine. A missing file is a missing measurement.
- The inventory is its own read-only ``docker container ls``: the sandbox manager's
  ``list()`` reconciles, and monitoring must not write lifecycle state.
- Storage is this container's own ``statvfs("/")``, the filesystem of the storage driver's
  upper directories. A project quota there would return the quota rather than the disk, so
  the number is withheld unless the deployment attested the topology in a verdict file.
- Sampling runs on a daemon thread, so a slow Docker never delays the heartbeat.
- A capped or timed-out inventory is unavailable, never a plausible smaller count.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal

from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.observe.sandbox_inventory import (
    REASON_DOCKER_LINE_LIMIT,
    REASON_DOCKER_MALFORMED_OUTPUT,
    REASON_DOCKER_OUTPUT_LIMIT,
    REASON_DOCKER_TIMEOUT,
    REASON_DOCKER_UNAVAILABLE,
    REASON_NAMESPACE_UNSET,
    CommandResult,
    CommandStatus,
    SandboxInventory,
    build_inventory,
    docker_list_argv,
    parse_docker_rows,
    run_bounded_command,
    unavailable_inventory,
)
from cloud_agent_shared.host_capacity import (
    CPU_MISSING_COUNTER_RESET,
    CPU_MISSING_INVALID_SAMPLE,
    CPU_MISSING_SOURCE_UNAVAILABLE,
    CPU_MISSING_WARMING_UP,
    MEMORY_MISSING_INVALID_SAMPLE,
    MEMORY_MISSING_SOURCE_UNAVAILABLE,
    SCHEMA_VERSION,
    SOURCE,
    STORAGE_MISSING_DISABLED,
    STORAGE_MISSING_SOURCE_UNAVAILABLE,
    STORAGE_MISSING_UNSUPPORTED,
    STORAGE_MISSING_UNVERIFIED,
    memory_usage,
    storage_bytes_in_range,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence


logger = get_logger(__name__)

#: Set to a falsey value to stop sampling on this host.
ENV_CAPACITY_ENABLED = "AGENT_HOST_CAPACITY_ENABLED"

#: ``off`` stops measuring storage; anything else measures the root overlay.
ENV_STORAGE_PROBE = "AGENT_HOST_STORAGE_PROBE"
STORAGE_PROBE_OFF = "off"

#: The probe's identity on the wire: this root's overlay, whose upper layer sits on the
#: sandbox writable layer's filesystem.
STORAGE_SOURCE_OVERLAY_ROOT: Final = "linux_overlay_root_statvfs"

#: Where the deployment writes its topology verdict. The directory is the bind mount, so
#: each sample sees a file replaced underneath a running replica.
DEFAULT_STORAGE_VERDICT_PATH = "/run/cloud-agent/storage-probe/verdict.json"
VERDICT_SCHEMA_VERSION: Final = 1
VERDICT_VERIFIED: Final = "verified"

VERDICT_MAX_BYTES = 16 * 1024

MOUNTINFO_PATH = "/proc/self/mountinfo"
CONTAINER_ROOT = "/"
OVERLAY_FSTYPE: Final = "overlay"
UPPERDIR_OPTION: Final = "upperdir="

#: Where the compose file mounts the host proc files. Not configurable: a typo must fail
#: visibly instead of measuring something else.
DEFAULT_PROC_ROOT = "/run/host-metrics"

PROC_STAT_FILE = "stat"
PROC_MEMINFO_FILE = "meminfo"
PROC_BOOT_ID_FILE = "boot_id"

#: The heartbeat's interval, so every beat has a fresh observation.
SAMPLE_INTERVAL_S = 30.0

#: A longer CPU interval is a gap, not an average: the baseline is rebuilt.
MAX_CPU_WINDOW_S = 90.0

DOCKER_TIMEOUT_S = 2.0
DOCKER_MAX_STDOUT_BYTES = 1024 * 1024
DOCKER_MAX_LINES = 4096
DOCKER_MAX_STDERR_BYTES = 8192
PROC_MAX_BYTES = 256 * 1024

#: An older cached observation is not sent at all.
MAX_SAMPLE_AGE_MS = 300_000

_KIB = 1024

#: The accounted columns of /proc/stat's aggregate line. The kernel already counts
#: ``guest`` and ``guest_nice`` inside ``user`` and ``nice``.
_CPU_FIELDS = ("user", "nice", "system", "idle", "iowait", "irq", "softirq", "steal")


def capacity_enabled() -> bool:
    """Whether this host samples capacity: unless the setting is explicitly falsey."""
    raw = os.environ.get(ENV_CAPACITY_ENABLED, "").strip().lower()
    return raw not in {"0", "false", "no", "off"}


@dataclass(frozen=True)
class CpuCounters:
    """One aggregate CPU sample from ``/proc/stat``, in USER_HZ ticks."""

    fields: tuple[int, ...]
    logical_count: int

    @property
    def total(self) -> int:
        """Every accounted tick."""
        return sum(self.fields)

    @property
    def idle(self) -> int:
        """Ticks idle or waiting on I/O: a disk bottleneck is not a saturated CPU."""
        return self.fields[3] + self.fields[4]


def cpu_busy_percent(*, delta_total: int, delta_idle: int) -> float | None:
    """The non-idle share of one CPU interval, or ``None`` when it cannot produce one."""
    if delta_total <= 0 or delta_idle < 0 or delta_idle > delta_total:
        return None
    return 100.0 * (delta_total - delta_idle) / delta_total


def parse_cpu_stat(text: str) -> CpuCounters:
    """The aggregate counters and CPU count of ``/proc/stat``; ``ValueError`` if unusable."""
    aggregate: tuple[int, ...] | None = None
    logical_count = 0
    for line in text.splitlines():
        if line.startswith("cpu ") and aggregate is None:
            parts = line.split()
            if len(parts) < len(_CPU_FIELDS) + 1:
                raise ValueError("aggregate cpu line has too few columns")
            try:
                aggregate = tuple(int(part) for part in parts[1 : len(_CPU_FIELDS) + 1])
            except ValueError as exc:
                raise ValueError("aggregate cpu line is not numeric") from exc
            if any(value < 0 for value in aggregate):
                raise ValueError("aggregate cpu line has a negative counter")
        elif line.startswith("cpu") and line[3:4].isdigit():
            logical_count += 1
    if aggregate is None:
        raise ValueError("no aggregate cpu line")
    if logical_count <= 0:
        raise ValueError("no per-cpu lines")
    return CpuCounters(fields=aggregate, logical_count=logical_count)


def parse_meminfo(text: str) -> tuple[int | None, int | None]:
    """``(MemTotal, MemAvailable)`` in bytes, each ``None`` when absent or unparseable."""
    values: dict[str, int] = {}
    for line in text.splitlines():
        name, _, rest = line.partition(":")
        if name not in {"MemTotal", "MemAvailable"}:
            continue
        parts = rest.split()
        if not parts:
            continue
        try:
            values[name] = int(parts[0]) * _KIB
        except ValueError:
            continue
    return values.get("MemTotal"), values.get("MemAvailable")


def parse_boot_id(text: str) -> str | None:
    """The host's boot id as a canonical UUID string, or ``None``."""
    try:
        return str(uuid.UUID(text.strip()))
    except ValueError:
        return None


@dataclass(frozen=True)
class StorageSample:
    """One usable reading of the filesystem that holds writable layers."""

    total_bytes: int
    free_bytes: int
    available_bytes: int
    #: The host mount root the deployment attested; a label only.
    target: str


@dataclass(frozen=True)
class StorageMissing:
    """Why this round produced no storage reading."""

    reason: Literal["disabled", "unsupported", "unverified", "source_unavailable"]


@dataclass(frozen=True)
class RootMount:
    """The mountinfo record for the container's own ``/``."""

    fstype: str
    upperdir: str | None


def find_root_mount(text: str) -> RootMount | None:
    r"""The mountinfo record whose mount point is ``/``, or ``None``.

    Escape sequences (``\\040``) stay as written: the upper directory is a lookup key the
    deployment script extracts the same way.
    """
    for line in text.splitlines():
        fields = line.split(" ")
        if len(fields) < 7 or fields[4] != CONTAINER_ROOT:
            continue
        try:
            separator = fields.index("-")
        except ValueError:
            return None
        if separator + 3 >= len(fields):
            return None
        options = fields[separator + 3].split(",")
        upperdir = next((o for o in options if o.startswith(UPPERDIR_OPTION)), "")
        return RootMount(
            fstype=fields[separator + 1], upperdir=upperdir.removeprefix(UPPERDIR_OPTION) or None
        )
    return None


@dataclass(frozen=True)
class _RootReading:
    """This container's root as mounted and measured, or why it could not be."""

    mount: RootMount | None
    reason: Literal["unsupported", "source_unavailable"] | None = None
    total_bytes: int | None = None
    free_bytes: int | None = None
    available_bytes: int | None = None


def _read_root(
    mountinfo_path: str | Path, statvfs: Callable[[str], os.statvfs_result]
) -> _RootReading:
    """Measure ``/``, refusing a root that is not an overlay with an upper layer.

    The kernel's ``ovl_statfs`` answers for the upper layer's filesystem; any other root
    would describe some other disk.
    """
    mountinfo = Path(mountinfo_path)
    text = _read_text_file(mountinfo.parent, mountinfo.name)
    if text is None:
        return _RootReading(None, STORAGE_MISSING_SOURCE_UNAVAILABLE)
    mount = find_root_mount(text)
    if mount is None or mount.fstype != OVERLAY_FSTYPE or mount.upperdir is None:
        return _RootReading(mount, STORAGE_MISSING_UNSUPPORTED)
    try:
        reading = statvfs(CONTAINER_ROOT)
    except OSError:
        return _RootReading(mount, STORAGE_MISSING_SOURCE_UNAVAILABLE)
    total, free, available = (
        reading.f_frsize * blocks
        for blocks in (reading.f_blocks, reading.f_bfree, reading.f_bavail)
    )
    if not storage_bytes_in_range(total_bytes=total, free_bytes=free, available_bytes=available):
        return _RootReading(mount, STORAGE_MISSING_SOURCE_UNAVAILABLE)
    return _RootReading(mount, None, total, free, available)


@dataclass(frozen=True)
class StorageVerdictEntry:
    """One attested topology, as the deployment's script recorded it."""

    verdict: str
    mount_root: str | None = None
    size_bytes: int | None = None


def parse_storage_verdict(text: str) -> dict[str, StorageVerdictEntry] | None:
    """The deployment's verdicts by runner upper directory, or ``None`` when unusable.

    A malformed entry is skipped, so a sibling replica's cannot take this one's away.
    """
    try:
        document = json.loads(text)
    except (ValueError, RecursionError):
        return None
    if not isinstance(document, dict):
        return None
    if document.get("schema_version") != VERDICT_SCHEMA_VERSION:
        return None
    raw_entries = document.get("entries")
    if not isinstance(raw_entries, dict):
        return None
    entries: dict[str, StorageVerdictEntry] = {}
    for key, raw in raw_entries.items():
        if not isinstance(key, str) or not isinstance(raw, dict):
            continue
        verdict = raw.get("verdict")
        if not isinstance(verdict, str):
            continue
        size = raw.get("size_bytes")
        if isinstance(size, bool) or not isinstance(size, int):
            size = None
        mount_root = raw.get("mount_root")
        entries[key] = StorageVerdictEntry(
            verdict=verdict,
            mount_root=mount_root if isinstance(mount_root, str) and mount_root else None,
            size_bytes=size,
        )
    return entries


class OverlayRootStorageProbe:
    """Read this runner's root filesystem, and report it only when attested.

    A rebuilt container has a new upper directory and a resized filesystem another size, so
    neither matches an earlier attestation.
    """

    source = STORAGE_SOURCE_OVERLAY_ROOT

    def __init__(
        self,
        *,
        verdict_path: str | Path = DEFAULT_STORAGE_VERDICT_PATH,
        mountinfo_path: str | Path = MOUNTINFO_PATH,
        statvfs: Callable[[str], os.statvfs_result] = os.statvfs,
    ) -> None:
        self._verdict_path = Path(verdict_path)
        self._mountinfo_path = mountinfo_path
        self._statvfs = statvfs

    def sample(self) -> StorageSample | StorageMissing:
        """Take one reading, or say why there is none."""
        root = _read_root(self._mountinfo_path, self._statvfs)
        if root.reason is not None:
            return StorageMissing(reason=root.reason)
        assert root.mount is not None and root.mount.upperdir is not None
        assert root.total_bytes is not None
        assert root.free_bytes is not None and root.available_bytes is not None
        text = _read_text_file(
            self._verdict_path.parent, self._verdict_path.name, max_bytes=VERDICT_MAX_BYTES
        )
        entry = (parse_storage_verdict(text or "") or {}).get(root.mount.upperdir)
        if entry is not None and entry.verdict == STORAGE_MISSING_UNSUPPORTED:
            return StorageMissing(reason=STORAGE_MISSING_UNSUPPORTED)
        if (
            entry is None
            or entry.verdict != VERDICT_VERIFIED
            or entry.size_bytes != root.total_bytes
            or entry.mount_root is None
        ):
            return StorageMissing(reason=STORAGE_MISSING_UNVERIFIED)
        return StorageSample(
            total_bytes=root.total_bytes,
            free_bytes=root.free_bytes,
            available_bytes=root.available_bytes,
            target=entry.mount_root,
        )


def describe_storage_probe(
    *,
    mountinfo_path: str | Path = MOUNTINFO_PATH,
    statvfs: Callable[[str], os.statvfs_result] = os.statvfs,
) -> dict[str, Any]:
    """The probe's own reading, before any verdict, for the deployment to attest.

    The filesystem type is reported even on failure, for the operator's log.
    """
    root = _read_root(mountinfo_path, statvfs)
    return {
        "ok": root.reason is None,
        "reason": root.reason,
        "fstype": root.mount and root.mount.fstype,
        "upperdir": root.mount and root.mount.upperdir,
        "total_bytes": root.total_bytes,
        "free_bytes": root.free_bytes,
        "available_bytes": root.available_bytes,
    }


def build_storage_probe() -> OverlayRootStorageProbe | None:
    """The storage probe, or ``None`` when the deployment switched it off."""
    if os.environ.get(ENV_STORAGE_PROBE, "").strip().lower() == STORAGE_PROBE_OFF:
        return None
    return OverlayRootStorageProbe()


def main(argv: Sequence[str] | None = None) -> int:
    """Print the probe's reading as JSON; a host that cannot be measured is not an error."""
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] != ["describe"]:
        print("usage: python -m cloud_agent_host.host_capacity describe", file=sys.stderr)
        return 2
    print(json.dumps(describe_storage_probe(), sort_keys=True))
    return 0


def _read_text_file(root: Path, name: str, *, max_bytes: int = PROC_MAX_BYTES) -> str | None:
    """Read one fixed file, or ``None`` if it is missing, too long or not UTF-8."""
    try:
        data = (root / name).read_bytes()
    except OSError:
        return None
    if len(data) > max_bytes:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


class HostCapacityCollector:
    """Samples this host's CPU, memory, storage and container count on a daemon thread.

    Each replica keeps its own CPU baseline; the control plane keeps one latest report per
    host and never adds replicas together.
    """

    def __init__(
        self,
        *,
        namespace: str,
        proc_root: str | Path = DEFAULT_PROC_ROOT,
        docker_binary: str,
        interval_s: float = SAMPLE_INTERVAL_S,
        reader: Callable[[str], str | None] | None = None,
        command_runner: Callable[[Sequence[str]], CommandResult] | None = None,
        storage_probe: OverlayRootStorageProbe | None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._namespace = namespace
        self._proc_root = Path(proc_root)
        self._docker_binary = docker_binary
        self._interval_s = interval_s
        self._reader = reader or self._read_proc
        self._command_runner = command_runner or self._run_docker
        self._storage_probe = storage_probe
        self._clock = clock
        self._lock = threading.Lock()
        self._latest: tuple[dict[str, Any], float] | None = None
        self._cpu_baseline: tuple[str | None, int, tuple[int, ...], float] | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _read_proc(self, name: str) -> str | None:
        return _read_text_file(self._proc_root, name)

    def _run_docker(self, argv: Sequence[str]) -> CommandResult:
        return run_bounded_command(
            argv,
            timeout_s=DOCKER_TIMEOUT_S,
            max_stdout_bytes=DOCKER_MAX_STDOUT_BYTES,
            max_stderr_bytes=DOCKER_MAX_STDERR_BYTES,
            max_lines=DOCKER_MAX_LINES,
        )

    def start(self) -> None:
        """Begin sampling in the background."""
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, daemon=True, name="agent-host-capacity")
        self._thread.start()

    def stop(self) -> None:
        """Stop sampling and join the thread."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5.0)
            self._thread = None

    def _run(self) -> None:
        """Sample until stopped, never letting one failure end the loop."""
        while not self._stop.is_set():
            try:
                self.sample()
            except Exception:
                # A dead sampling thread is never restarted.
                logger.warning(
                    "agent_host_capacity_sample_failed",
                    exc_info=True,
                    extra={"event": "agent_host_capacity_sample_failed"},
                )
            self._stop.wait(self._interval_s)

    def latest(self) -> dict[str, Any] | None:
        """The newest observation with its current age, or ``None`` before the first.

        One older than the protocol allows is withheld, so a stalled collector reads as stale.
        """
        with self._lock:
            latest = self._latest
        if latest is None:
            return None
        payload, sampled_at = latest
        age_ms = max(0, int((self._clock() - sampled_at) * 1000))
        return None if age_ms > MAX_SAMPLE_AGE_MS else {**payload, "sample_age_ms": age_ms}

    def sample(self) -> dict[str, Any]:
        """Take one observation and publish it as the latest.

        A figure without a reading is ``None`` with its reason under ``missing``.
        """
        sampled_at = self._clock()
        boot_id = self._sample_boot_id()
        cpu_percent, cpu_count, cpu_window, cpu_reason = self._sample_cpu(
            boot_id=boot_id, sampled_at=sampled_at
        )
        total_bytes, available_bytes, memory_reason = self._sample_memory(boot_id=boot_id)
        storage = (
            StorageMissing(reason=STORAGE_MISSING_DISABLED)
            if self._storage_probe is None
            else self._storage_probe.sample()
        )
        measured = isinstance(storage, StorageSample)
        payload = {
            "schema_version": SCHEMA_VERSION,
            "sample_id": str(uuid.uuid4()),
            "linux_boot_id": boot_id,
            "source": SOURCE,
            "cpu_percent": cpu_percent,
            "cpu_logical_count": cpu_count,
            "cpu_window_seconds": cpu_window,
            "memory_total_bytes": total_bytes,
            "memory_available_bytes": available_bytes,
            "storage": (
                {"source": STORAGE_SOURCE_OVERLAY_ROOT, **asdict(storage)} if measured else None
            ),
            "inventory": self._sample_inventory().as_payload(),
            "missing": {
                "cpu": cpu_reason,
                "memory": memory_reason,
                "storage": storage.reason if isinstance(storage, StorageMissing) else None,
            },
        }
        with self._lock:
            self._latest = payload, sampled_at
        return payload

    def _sample_boot_id(self) -> str | None:
        text = self._reader(PROC_BOOT_ID_FILE)
        return None if text is None else parse_boot_id(text)

    def _sample_cpu(
        self, *, boot_id: str | None, sampled_at: float
    ) -> tuple[float | None, int | None, float | None, str | None]:
        """``(percent, logical_count, window_seconds, missing_reason)`` since the last sample.

        Every rejection clears the baseline, so the next sample starts over instead of
        averaging across the discontinuity.
        """
        # Without a boot id there is no way to know whose counters these are.
        text = None if boot_id is None else self._reader(PROC_STAT_FILE)
        if text is None:
            self._cpu_baseline = None
            return None, None, None, CPU_MISSING_SOURCE_UNAVAILABLE
        try:
            counters = parse_cpu_stat(text)
        except ValueError:
            self._cpu_baseline = None
            return None, None, None, CPU_MISSING_INVALID_SAMPLE
        previous = self._cpu_baseline
        self._cpu_baseline = (boot_id, counters.logical_count, counters.fields, sampled_at)
        if previous is None:
            return None, counters.logical_count, None, CPU_MISSING_WARMING_UP
        previous_boot, previous_count, previous_fields, previous_at = previous
        window = sampled_at - previous_at
        if (
            previous_boot != boot_id
            or previous_count != counters.logical_count
            or not 0 < window <= MAX_CPU_WINDOW_S
            or any(
                current < before
                for current, before in zip(counters.fields, previous_fields, strict=True)
            )
        ):
            return None, counters.logical_count, None, CPU_MISSING_COUNTER_RESET
        percent = cpu_busy_percent(
            delta_total=counters.total - sum(previous_fields),
            delta_idle=counters.idle - (previous_fields[3] + previous_fields[4]),
        )
        if percent is None:
            return None, counters.logical_count, None, CPU_MISSING_INVALID_SAMPLE
        return percent, counters.logical_count, window, None

    def _sample_memory(self, *, boot_id: str | None) -> tuple[int | None, int | None, str | None]:
        """``(total_bytes, available_bytes, missing_reason)`` from the host's meminfo."""
        text = None if boot_id is None else self._reader(PROC_MEMINFO_FILE)
        if text is None:
            return None, None, MEMORY_MISSING_SOURCE_UNAVAILABLE
        total_bytes, available_bytes = parse_meminfo(text)
        if total_bytes is None:
            return None, None, MEMORY_MISSING_INVALID_SAMPLE
        if available_bytes is None:
            # No fallback to MemFree, which is wrong on every healthy machine.
            return None, None, MEMORY_MISSING_SOURCE_UNAVAILABLE
        if memory_usage(total_bytes=total_bytes, available_bytes=available_bytes) is None:
            return None, None, MEMORY_MISSING_INVALID_SAMPLE
        return total_bytes, available_bytes, None

    def _sample_inventory(self) -> SandboxInventory:
        if not self._namespace:
            return unavailable_inventory(namespace=None, reason=REASON_NAMESPACE_UNSET)
        result = self._command_runner(docker_list_argv(docker_binary=self._docker_binary))
        if result.status is not CommandStatus.OK:
            return unavailable_inventory(
                namespace=self._namespace,
                reason=_REASONS.get(result.status, REASON_DOCKER_UNAVAILABLE),
            )
        try:
            rows = parse_docker_rows(result.stdout)
        except ValueError:
            return unavailable_inventory(
                namespace=self._namespace, reason=REASON_DOCKER_MALFORMED_OUTPUT
            )
        return build_inventory(rows, namespace=self._namespace)


_REASONS = {
    CommandStatus.TIMEOUT: REASON_DOCKER_TIMEOUT,
    CommandStatus.OUTPUT_LIMIT: REASON_DOCKER_OUTPUT_LIMIT,
    CommandStatus.LINE_LIMIT: REASON_DOCKER_LINE_LIMIT,
}


# Last in the file: ``python -m`` runs it on import, before anything below it exists.
if __name__ == "__main__":  # pragma: no cover - reached through the module CLI
    raise SystemExit(main())
