"""How much memory is left for sandboxes, and what a runner says when it is too little."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml
from tests.support.process_backend import ProcessBackend
from tests.unit.test_runner_host_service import FakeHeartbeat, service as service

from cloud_agent_host import host_capacity, memory_room
from cloud_agent_host.container.sandbox import KATA_RUNTIME
from cloud_agent_host.memory_room import (
    NEW_SANDBOX_BYTES,
    RECLAIM_BYTES,
    MemoryProbe,
    MemoryRoom,
    new_sandbox_memory_error,
    no_new_sandbox,
)
from cloud_agent_host.service import host_service, local_settings, runner_stop

GIB = 1024**3
COMPOSE = Path(__file__).parents[2] / "deploy/host/docker-compose.sandbox.yml"


class Host:
    """The files under ``/run/host-metrics``, of a server with ``total`` bytes of memory."""

    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch, *, total: int) -> None:
        self.root, self.total = root, total
        self.shm: tuple[int, int] | None = (total // 2, total // 2)
        #: Who made the directory the host's ``/dev/shm`` is read through.
        self.shm_owner = 0
        self.available(total)
        real, real_stat = os.statvfs, os.stat

        def stat(path: Any, **options: Any) -> Any:
            if path != root / memory_room.SHM_DIR:
                return real_stat(path, **options)
            return SimpleNamespace(st_uid=self.shm_owner)

        def statvfs(path: Any) -> Any:
            if Path(path) != root / memory_room.SHM_DIR:
                return real(path)
            if self.shm is None:
                raise FileNotFoundError(path)
            free, size = self.shm
            # Root keeps no blocks for itself on a tmpfs, and the page is the block.
            return SimpleNamespace(f_frsize=4096, f_blocks=size // 4096, f_bavail=free // 4096)

        monkeypatch.setattr(memory_room.os, "stat", stat)
        monkeypatch.setattr(memory_room.os, "statvfs", statvfs)
        monkeypatch.setattr(host_capacity, "DEFAULT_PROC_ROOT", str(root))

    def available(self, left: int) -> None:
        (self.root / "meminfo").write_text(
            f"MemTotal: {self.total // 1024} kB\nMemFree: 90000 kB\n"
            f"MemAvailable: {left // 1024} kB\n"
        )


@pytest.fixture
def host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Host:
    return Host(tmp_path, monkeypatch, total=16 * GIB)


def test_kata_guests_run_out_of_dev_shm_while_the_server_has_memory_left(host: Host) -> None:
    host.available(6 * GIB)
    host.shm = (GIB, 8 * GIB)
    short = MemoryProbe(kata=True).short(NEW_SANDBOX_BYTES)
    assert short is not None and "/dev/shm" in short.name and short.available_mib == 1024
    # A container of the shared kernel takes nothing from there.
    assert MemoryProbe(kata=False).short(NEW_SANDBOX_BYTES) is None


def test_dev_shm_is_not_read_through_what_another_user_put_there(host: Host) -> None:
    host.shm, host.shm_owner = (GIB, 8 * GIB), 1000
    assert MemoryProbe(kata=True).short(NEW_SANDBOX_BYTES) is None


def test_a_server_can_run_out_of_memory_before_dev_shm(host: Host) -> None:
    host.available(GIB)
    host.shm = (15 * GIB, 15 * GIB)
    for kata in (True, False):
        short = MemoryProbe(kata=kata).short(NEW_SANDBOX_BYTES)
        assert short is not None and short.name == "memory"


def test_what_cannot_be_read_is_never_a_shortage(host: Host) -> None:
    host.shm = None
    (host.root / "meminfo").unlink()
    assert MemoryProbe(kata=True).rooms() == []
    (host.root / "meminfo").write_text("MemTotal: many kB\n")
    # A tmpfs without a limit reports a size of zero.
    host.shm = (0, 0)
    assert MemoryProbe(kata=True).rooms() == []
    assert no_new_sandbox(MemoryProbe(kata=True), MemoryRoom("memory", 0, GIB)) is None


def test_a_small_server_keeps_the_same_share_free(tmp_path: Path, monkeypatch: Any) -> None:
    host = Host(tmp_path, monkeypatch, total=4 * GIB)
    host.shm = (2 * GIB, 2 * GIB)
    probe = MemoryProbe(kata=True)
    assert probe.short(RECLAIM_BYTES) is None
    host.shm = (GIB // 2 - 4096, 2 * GIB)
    assert probe.short(NEW_SANDBOX_BYTES) is not None


def test_a_shortage_ends_with_clearly_more_than_began_it(host: Host) -> None:
    probe = MemoryProbe(kata=True)
    said = []
    before = None
    for left in (2.5, 1.9, 2.5, 2.9, 3.0, 2.5):
        host.shm = (int(left * GIB), 8 * GIB)
        before = no_new_sandbox(probe, before)
        said.append(before is not None)
        if before is not None:
            error = new_sandbox_memory_error(before)
            assert "MiB of memory" in error and "torage" not in error
    assert said == [False, True, True, True, False, False]


def test_a_shortage_of_one_pool_does_not_ask_more_of_the_other(host: Host) -> None:
    probe = MemoryProbe(kata=True)
    host.available(int(2.5 * GIB))
    host.shm = (GIB, 8 * GIB)
    short = no_new_sandbox(probe, None)
    assert short is not None and "/dev/shm" in short.name
    host.shm = (5 * GIB, 8 * GIB)
    assert no_new_sandbox(probe, short) is None


@pytest.mark.parametrize("storage", [None, "900 MiB of storage available"])
def test_a_runner_without_memory_asks_for_no_new_sandbox_and_says_why(
    host: Host, service: Any, monkeypatch: pytest.MonkeyPatch, storage: str | None
) -> None:
    monkeypatch.setattr(local_settings, "new_sandbox_storage_error", lambda **_kw: storage)
    backend = ProcessBackend(acknowledged_unsafe=True)
    backend.runtime = KATA_RUNTIME  # type: ignore[attr-defined]
    host.shm = (GIB, 8 * GIB)
    seen: list[tuple[bool, str, int]] = []

    def claim(**kwargs: Any) -> None:
        beat = FakeHeartbeat.last
        assert beat is not None
        said = beat.kwargs["report"]()["new_sandbox_error"]
        seen.append((bool(kwargs["attestation"]["storage_low"]), said, beat.wakes))
        host.shm = (5 * GIB, 8 * GIB)
        if len(seen) == 2:
            runner_stop.STOPPING.set()

    monkeypatch.setattr(host_service, "claim_payload", claim)
    host_service.run_forever(
        base_url="http://control", worker_id="runner-a", backend=backend, host="host-a"
    )
    (low, said, _), (still_low, then, woken) = seen
    assert low and "1024 MiB of memory for sandboxes in /dev/shm" in said
    assert (storage or "") in said
    # The end of the shortage is reported at once, unless the storage is short as well.
    assert (still_low, then, woken) == (storage is not None, storage or "", int(storage is None))


@pytest.mark.parametrize("service_name", ["sandbox-manager", "runner"])
def test_host_compose_mounts_what_the_probe_reads(service_name: str) -> None:
    volumes = yaml.safe_load(COMPOSE.read_text())["services"][service_name]["volumes"]
    mounted = {
        volume["target"]: (volume["source"], volume["read_only"])
        for volume in volumes
        if isinstance(volume, dict)
    }
    root = host_capacity.DEFAULT_PROC_ROOT
    assert mounted[f"{root}/{host_capacity.PROC_MEMINFO_FILE}"] == ("/proc/meminfo", True)
    # An empty directory of the tmpfs tells its free space and none of its files.
    assert mounted[f"{root}/{memory_room.SHM_DIR}"] == ("/dev/shm/.cloud-agent-probe", True)
