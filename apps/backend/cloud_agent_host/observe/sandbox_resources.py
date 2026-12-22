"""Bounded background Docker resource observation for retained sandbox groups.

The heartbeat and the group inventory only read this collector's cache; neither waits for Docker.
The measurements belong to the whole shared container, never to one member's turn.
"""

from __future__ import annotations

import contextlib
import json
import math
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import httpx

from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.observe.resources import daemon_client
from cloud_agent_shared.sandbox_resources import SandboxResourceSample

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

logger = get_logger(__name__)

MAX_TARGETS = 4096
MAX_SAMPLE_AGE_MS = 300_000
MAX_STATS_BYTES = 512 * 1024
INTERVAL_S = 15.0
READ_TIMEOUT_S = 1.0
CYCLE_BUDGET_S = 5.0
MAX_READS_PER_CYCLE = 64
_COUNTERS = ("cpu_usec", "io_read_bytes", "io_write_bytes", "net_rx_bytes", "net_tx_bytes")


def _counter(value: Any) -> int | None:
    """Read a Docker integer counter without treating bad data as zero."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _network_counter(networks: dict[str, Any], key: str) -> int | None:
    """Sum one direction, only when every reported interface measured it."""
    values = [_counter(_mapping(interface).get(key)) for interface in networks.values()]
    if not values or None in values:
        return None
    return sum(value for value in values if value is not None)


@dataclass(frozen=True)
class DockerResourceReading:
    """One daemon reading, with the container's cumulative counters.

    ``None`` means unavailable, never zero. ``mono`` is on the host's monotonic clock.
    """

    mono: float
    cpu_usec: int | None = None
    mem_bytes: int | None = None
    io_read_bytes: int | None = None
    io_write_bytes: int | None = None
    net_rx_bytes: int | None = None
    net_tx_bytes: int | None = None
    memory_limit_bytes: int | None = None
    pids: int | None = None
    #: Not part of the reported sample.
    pids_limit: int | None = None


def reading_from_stats(stats: dict[str, Any], *, mono: float) -> DockerResourceReading:
    """Parse one stats document, each metric independently of a malformed sibling.

    Memory subtracts the page cache, as ``docker stats`` does. Block I/O that is not listed is
    unmeasured, not zero: some Docker versions never populate it on cgroup v2.
    """
    memory = _mapping(stats.get("memory_stats"))
    mem_usage = _counter(memory.get("usage"))
    inactive = _counter(_mapping(memory.get("stats")).get("inactive_file")) or 0
    cpu_ns = _counter(
        _mapping(_mapping(stats.get("cpu_stats")).get("cpu_usage")).get("total_usage")
    )
    pids = _mapping(stats.get("pids_stats"))
    io_entries = _mapping(stats.get("blkio_stats")).get("io_service_bytes_recursive")
    io_totals: dict[str, int | None] = {"read": None, "write": None}
    if isinstance(io_entries, list):
        invalid: set[str] = set()
        for entry in io_entries:
            if not isinstance(entry, dict):
                continue
            op = str(entry.get("op") or "").lower()
            if op not in io_totals:
                continue
            value = _counter(entry.get("value"))
            if value is None:
                invalid.add(op)
            else:
                io_totals[op] = (io_totals[op] or 0) + value
        for op in invalid:
            io_totals[op] = None
    networks = _mapping(stats.get("networks"))
    return DockerResourceReading(
        mono=mono,
        cpu_usec=None if cpu_ns is None else cpu_ns // 1000,
        mem_bytes=None if mem_usage is None else max(0, mem_usage - inactive),
        io_read_bytes=io_totals["read"],
        io_write_bytes=io_totals["write"],
        net_rx_bytes=_network_counter(networks, "rx_bytes"),
        net_tx_bytes=_network_counter(networks, "tx_bytes"),
        memory_limit_bytes=_counter(memory.get("limit")),
        pids=_counter(pids.get("current")),
        pids_limit=_counter(pids.get("limit")),
    )


def resource_sample(
    current: DockerResourceReading,
    previous: DockerResourceReading | None,
) -> SandboxResourceSample:
    """Derive interval rates, warming up after a missing reading or a counter reset."""
    window = None if previous is None else current.mono - previous.mono
    if window is not None and not 0 < window <= MAX_SAMPLE_AGE_MS / 1000:
        window = None
    if previous is not None and any(
        getattr(current, key) is not None
        and getattr(previous, key) is not None
        and getattr(current, key) < getattr(previous, key)
        for key in _COUNTERS
    ):
        # A container that restarted under the same ID resets every counter, even one that did not
        # fall between the two readings.
        window = None

    def rate(key: str) -> float | None:
        value = getattr(current, key)
        before = None if previous is None else getattr(previous, key)
        if window is None or value is None or before is None:
            return None
        try:
            result = (value - before) / window
        except OverflowError:
            return None
        return result if math.isfinite(result) else None

    cpu_rate = rate("cpu_usec")
    return SandboxResourceSample(
        sample_id=str(uuid.uuid4()),
        sample_age_ms=0.0,
        cpu_cores=None if cpu_rate is None else cpu_rate / 1_000_000,
        cpu_window_seconds=None if cpu_rate is None else window,
        memory_bytes=current.mem_bytes,
        memory_limit_bytes=current.memory_limit_bytes,
        pids=current.pids,
        io_read_bytes=current.io_read_bytes,
        io_write_bytes=current.io_write_bytes,
        net_rx_bytes=current.net_rx_bytes,
        net_tx_bytes=current.net_tx_bytes,
        io_read_bytes_per_second=rate("io_read_bytes"),
        io_write_bytes_per_second=rate("io_write_bytes"),
        net_rx_bytes_per_second=rate("net_rx_bytes"),
        net_tx_bytes_per_second=rate("net_tx_bytes"),
    )


class SandboxResourceCollector:
    """Fairly sample a bounded exact-ID target set outside the heartbeat path."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        client_factory: Callable[[], httpx.Client] = lambda: daemon_client(
            timeout_s=READ_TIMEOUT_S
        ),
        on_reading: Callable[[str, DockerResourceReading], None] | None = None,
    ) -> None:
        """``on_reading`` sees every reading as it is taken, outside the lock."""
        self._clock = clock
        self._on_reading = on_reading
        self._client_factory = client_factory
        self._lock = threading.Lock()
        self._targets: dict[str, object] = {}
        self._rotation: deque[str] = deque()
        self._previous: dict[str, DockerResourceReading] = {}
        self._samples: dict[str, tuple[SandboxResourceSample, float]] = {}
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        """Start one worker; construction alone never opens the Docker socket."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, daemon=True, name="sandbox-resource-collector"
        )
        self._thread.start()

    def close(self) -> None:
        """Stop the worker and release its client before sandbox manager shutdown."""
        self._stop.set()
        self._wake.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=READ_TIMEOUT_S + 2.0)
        with self._lock:
            self._targets.clear()
            self._rotation.clear()
            self._previous.clear()
            self._samples.clear()

    def sync_targets(self, rows: Sequence[Mapping[str, Any]]) -> None:
        """Take the running targets from the label-verified group listing."""
        identities = dict.fromkeys(
            row["container_id"]
            for row in rows[:MAX_TARGETS]
            if row.get("running") is True
            and isinstance(row.get("container_id"), str)
            and 0 < len(row["container_id"]) <= 128
        )
        with self._lock:
            changed = identities.keys() != self._targets.keys()
            for container in self._targets.keys() - identities.keys():
                self._previous.pop(container, None)
                self._samples.pop(container, None)
            self._targets = {
                container: self._targets.get(container, object()) for container in identities
            }
            self._rotation = deque(
                container for container in self._rotation if container in self._targets
            )
            queued = set(self._rotation)
            self._rotation.extend(container for container in identities if container not in queued)
        if changed:
            self._wake.set()

    def latest(self, container_id: str) -> dict[str, Any] | None:
        """Read the cache without Docker I/O, with the sample's true age."""
        with self._lock:
            cached = self._samples.get(container_id)
        if cached is None:
            return None
        sample, sampled_at = cached
        age_ms = max(0.0, (self._clock() - sampled_at) * 1000)
        if not math.isfinite(age_ms) or age_ms > MAX_SAMPLE_AGE_MS:
            return None
        payload = sample.model_dump()
        payload["sample_age_ms"] = age_ms
        return payload

    def sample_cycle(self, client: httpx.Client) -> int:
        """Observe at most one fair, bounded batch; never hold the lock during I/O."""
        deadline = self._clock() + CYCLE_BUDGET_S
        with self._lock:
            count = min(len(self._rotation), MAX_READS_PER_CYCLE)
        reads = 0
        for _ in range(count):
            remaining = deadline - self._clock()
            if remaining <= 0 or self._stop.is_set():
                break
            with self._lock:
                if not self._rotation:
                    break
                container = self._rotation.popleft()
                self._rotation.append(container)
                token = self._targets.get(container)
            if token is None:
                continue
            reading = self._read(client, container, timeout=min(READ_TIMEOUT_S, remaining))
            reads += 1
            with self._lock:
                if self._targets.get(container) is not token:
                    continue
                if reading is None:
                    self._previous.pop(container, None)
                    self._samples.pop(container, None)
                else:
                    sample = resource_sample(reading, self._previous.get(container))
                    self._previous[container] = reading
                    self._samples[container] = (sample, reading.mono)
            if reading is not None and self._on_reading is not None:
                with contextlib.suppress(Exception):
                    self._on_reading(container, reading)
        return reads

    def _read(
        self, client: httpx.Client, container: str, *, timeout: float
    ) -> DockerResourceReading | None:
        deadline = self._clock() + timeout
        try:
            with client.stream(
                "GET",
                f"/containers/{container}/stats",
                params={"stream": "false", "one-shot": "true"},
                headers={"Accept-Encoding": "identity"},
                timeout=timeout,
            ) as response:
                if response.is_error:
                    return None
                content = bytearray()
                for chunk in response.iter_bytes():
                    if (
                        self._stop.is_set()
                        or self._clock() >= deadline
                        or len(content) + len(chunk) > MAX_STATS_BYTES
                    ):
                        return None
                    content.extend(chunk)
                if self._stop.is_set() or self._clock() >= deadline:
                    return None
                body = json.loads(content)
                sampled_at = self._clock()
                if sampled_at >= deadline:
                    return None
                return reading_from_stats(body, mono=sampled_at) if isinstance(body, dict) else None
        except (httpx.HTTPError, httpx.StreamError, OSError, TypeError, ValueError, OverflowError):
            return None

    def _run(self) -> None:
        client: httpx.Client | None = None
        try:
            while not self._stop.is_set():
                self._wake.clear()
                try:
                    if client is None:
                        client = self._client_factory()
                    self.sample_cycle(client)
                except Exception:
                    logger.warning("sandbox_resource_sample_failed", exc_info=True)
                self._wake.wait(INTERVAL_S)
        finally:
            if client is not None:
                with contextlib.suppress(Exception):
                    client.close()
