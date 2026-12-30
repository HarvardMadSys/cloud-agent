"""Focused lifecycle tests for retained-sandbox archive orchestration."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import tarfile
import tempfile
import threading
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, BinaryIO, cast

import pytest

from cloud_agent_host.archive import sandbox_archive_bundle, sandbox_archives
from cloud_agent_host.archive.sandbox_archive_bundle import SpooledSandboxArchive
from cloud_agent_host.archive.sandbox_archive_s3 import (
    ArchivePhase,
    SandboxArchiveReceipt,
    SandboxArchiveS3Uploader,
    archive_destination,
)
from cloud_agent_host.archive.sandbox_archives import (
    ArchiveBuildTooSlow,
    SandboxArchiveService,
)
from cloud_agent_host.archive.sandbox_capture_gate import CaptureGate
from cloud_agent_host.container.chat_sandbox import (
    ChatSandboxInspection,
    ChatSandboxManager,
    ChatSandboxSpec,
    ChatSandboxStatus,
)
from cloud_agent_host.container.chat_sandbox_models import ArchiveExportTooLarge
from cloud_agent_host.member_manifest import SharedMemberManifest
from cloud_agent_shared.errors import SandboxError
from cloud_agent_shared.sandbox_archive_settings import (
    SANDBOX_ARCHIVE_PREFIX,
    SandboxArchivePolicy,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.archive.sandbox_capture_gate import CaptureWaiter

_ACCOUNT = "123456789012"
_REGION = "us-east-1"
_KMS_KEY = "arn:aws:kms:us-east-1:123456789012:key/12345678-1234-1234-1234-123456789abc"
_NAMESPACE = "host-pool-east"
_CONTAINER_ID = "container-exact-123"


def _config() -> SandboxArchivePolicy:
    return archive_destination(
        SandboxArchivePolicy(
            enabled=True,
            region=_REGION,
            kms_key_arn=_KMS_KEY,
            expected_bucket_owner=_ACCOUNT,
        )
    )


def _spec() -> ChatSandboxSpec:
    return ChatSandboxSpec(
        thread_id="thread-origin",
        sandbox_id="sandbox-123",
        generation=7,
        runtime_id="codex",
        runtime_version="1.2.3",
        sandbox_image_digest="sha256:image",
    )


def _inspection(spec: ChatSandboxSpec, *, running: bool) -> ChatSandboxInspection:
    return ChatSandboxInspection(
        container_id=_CONTAINER_ID,
        name=spec.container_name,
        status=ChatSandboxStatus.RUNNING if running else ChatSandboxStatus.STOPPED,
        running=running,
        image="sha256:image",
        labels=spec.docker_labels(),
        mounts=(),
        networks=("sandbox-network",),
        sandbox_runtime="io.containerd.kata.v2",
    )


def _members() -> tuple[SharedMemberManifest, ...]:
    # Deliberately unsorted: the service should make manifest output stable.
    return (
        SharedMemberManifest(
            thread_id="thread-z",
            native_session_id="native-z",
            context_status="live",
        ),
        SharedMemberManifest(thread_id="thread-a"),
    )


class _Manager:
    def __init__(self, spec: ChatSandboxSpec, *, running: bool) -> None:
        self.backend = SimpleNamespace(image="sha256:image", runtime="runc")
        self.files = self.markers = self
        self.current = _inspection(spec, running=running)
        self.payloads: dict[str, bytes] = {
            "/workspace": b"workspace docker archive",
            "/agent-state": b"native agent history",
            "/home/agent/.freeinference-platform": b"platform state",
        }
        self.export_calls: list[dict[str, object]] = []

    def inspect(self, container_name: str) -> ChatSandboxInspection | None:
        if container_name != self.current.name:
            return None
        return self.current

    def export_archive(
        self,
        spec: ChatSandboxSpec,
        path: str,
        destination: BinaryIO,
        *,
        max_bytes: int,
        expected_container_id: str | None = None,
        deadline: float | None = None,
    ) -> int:
        self.export_calls.append(
            {
                "spec": spec,
                "path": path,
                "max_bytes": max_bytes,
                "expected_container_id": expected_container_id,
                "deadline": deadline,
            }
        )
        if path not in self.payloads:
            raise FileNotFoundError(path)
        payload = self.payloads[path]
        if len(payload) > max_bytes:
            raise ArchiveExportTooLarge(f"chat sandbox archive for {path!r} exceeds its byte limit")
        written = destination.write(payload)
        assert written == len(payload)
        return written


class _Uploader:
    def __init__(
        self,
        config: SandboxArchivePolicy,
        *,
        outcomes: list[BaseException | None] | None = None,
        entered: threading.Event | None = None,
        release: threading.Event | None = None,
    ) -> None:
        self.config = config
        self.outcomes = list(outcomes or [])
        self.entered = entered
        self.release = release
        self.calls: list[dict[str, Any]] = []
        self.bodies: list[BinaryIO] = []
        self.close_calls = 0

    def close(self) -> None:
        self.close_calls += 1

    def upload(
        self,
        *,
        namespace: str,
        sandbox_id: str,
        generation: int,
        phase: str,
        body: BinaryIO,
        size: int,
        sha256: str | None = None,
        deadline: float | None = None,
    ) -> SandboxArchiveReceipt:
        position = body.tell()
        payload = body.read(size)
        self.calls.append(
            {
                "namespace": namespace,
                "sandbox_id": sandbox_id,
                "generation": generation,
                "phase": phase,
                "size": size,
                "sha256": sha256,
                "position": position,
                "deadline": deadline,
                "payload": payload,
                "thread": threading.current_thread().name,
            }
        )
        self.bodies.append(body)
        if self.entered is not None:
            self.entered.set()
        if self.release is not None:
            self.release.wait(timeout=10)
        outcome = self.outcomes.pop(0) if self.outcomes else None
        if outcome is not None:
            raise outcome
        digest = hashlib.sha256(payload).hexdigest()
        return SandboxArchiveReceipt(
            phase=cast("ArchivePhase", phase),
            bucket=self.config.bucket,
            key=f"{SANDBOX_ARCHIVE_PREFIX}/v1/opaque/{phase}.tar.gz",
            size=size,
            sha256=digest,
            version_id="version-1",
        )

    def upload_checkpoint(self, **kwargs: Any) -> SandboxArchiveReceipt:
        raise AssertionError("checkpoint capture is faked in these tests")


def _no_sleep(_delay: float) -> None:
    return


def _zero_clock() -> float:
    return 0.0


class _ContendedSlot(CaptureGate):
    """The one capture slot, saying when a capture has to wait for it."""

    def __init__(self) -> None:
        super().__init__(1)
        self.contended = threading.Event()
        self.urgent: list[bool] = []

    def acquire(
        self, *, timeout: float | None = None, urgent: bool = False, **options: Any
    ) -> CaptureWaiter | None:
        self.urgent.append(urgent)
        slot = super().acquire(timeout=0, urgent=urgent, **options)
        if slot is not None:
            return slot
        self.contended.set()
        return super().acquire(timeout=timeout, urgent=urgent, **options)


def _service(
    manager: _Manager,
    uploader: _Uploader,
    *,
    capture_slots: CaptureGate | None = None,
    max_upload_attempts: int = 3,
    retry_delay_s: float = 0,
    sleep: Callable[[float], None] = _no_sleep,
    operation_timeout_s: float = 12 * 60,
    clock: Callable[[], float] = _zero_clock,
) -> SandboxArchiveService:
    return SandboxArchiveService(
        cast("ChatSandboxManager", manager),
        namespace=_NAMESPACE,
        uploader=cast("SandboxArchiveS3Uploader", uploader),
        capture_slots=capture_slots or CaptureGate(1),
        max_upload_attempts=max_upload_attempts,
        retry_delay_s=retry_delay_s,
        sleep=sleep,
        operation_timeout_s=operation_timeout_s,
        clock=clock,
    )


def _read_bundle(payload: bytes) -> tuple[list[str], dict[str, Any], dict[str, bytes]]:
    with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as archive:
        names = archive.getnames()
        contents: dict[str, bytes] = {}
        for member in archive.getmembers():
            stream = archive.extractfile(member)
            assert stream is not None
            contents[member.name] = stream.read()
    return names, json.loads(contents["manifest.json"]), contents


class _GateHolder(threading.Thread):
    """One capture holding the gate from when it is admitted until told to finish."""

    def __init__(self, gate: CaptureGate, name: str, *, urgent: bool, order: list[str]) -> None:
        super().__init__(name=name, daemon=True)
        self.gate, self.urgent, self.order = gate, urgent, order
        self.holding = threading.Event()
        self.finish = threading.Event()

    def run(self) -> None:
        if slot := self.gate.acquire(timeout=5, urgent=self.urgent):
            self.order.append(self.name)
            self.holding.set()
            self.finish.wait(5)
            self.gate.release(slot)


def _gate_queue_is(gate: CaptureGate, count: int) -> None:
    deadline = time.monotonic() + 5
    while len(gate._waiting) != count:
        assert time.monotonic() < deadline, "the captures never queued"
        time.sleep(0.001)


def _hold_gate(gate: CaptureGate, name: str, *, urgent: bool, order: list[str]) -> _GateHolder:
    capture = _GateHolder(gate, name, urgent=urgent, order=order)
    capture.start()
    return capture


def test_an_urgent_capture_goes_first_but_overtakes_a_waiting_one_at_most_twice() -> None:
    gate = CaptureGate(1)
    order: list[str] = []
    held = gate.acquire(timeout=1)
    assert held is not None
    final = _hold_gate(gate, "final", urgent=False, order=order)
    _gate_queue_is(gate, 1)
    first = _hold_gate(gate, "first", urgent=True, order=order)
    _gate_queue_is(gate, 2)

    gate.release(held)
    assert first.holding.wait(5)
    second = _hold_gate(gate, "second", urgent=True, order=order)
    _gate_queue_is(gate, 2)
    third = _hold_gate(gate, "third", urgent=True, order=order)
    _gate_queue_is(gate, 3)
    first.finish.set()
    assert second.holding.wait(5)
    second.finish.set()
    assert final.holding.wait(5), "overtaken twice, the final archive goes next"
    final.finish.set()
    assert third.holding.wait(5)
    third.finish.set()
    for capture in (final, first, second, third):
        capture.join(5)

    assert order == ["first", "second", "final", "third"]


def test_the_capture_gate_is_a_bounded_semaphore_otherwise() -> None:
    gate = CaptureGate(1)
    slot = gate.acquire(timeout=0)
    assert slot is not None
    assert not gate.acquire(timeout=0)
    assert not gate.acquire(timeout=0.01, urgent=True)
    assert gate._waiting == [], "a wait that ended leaves nothing queued"
    gate.release(slot)
    with pytest.raises(ValueError, match="released too many times"):
        gate.release(slot)
    assert gate.acquire(timeout=0, urgent=True)


def test_a_capture_nobody_waits_for_is_told_when_another_comes() -> None:
    gate, told = CaptureGate(1), []
    slot = gate.acquire(timeout=0, gives_way=lambda: told.append("gives way"))
    assert slot is not None and told == []
    waiting = threading.Thread(target=lambda: gate.release(gate.acquire(timeout=5)))
    waiting.start()
    deadline = time.monotonic() + 5
    while not told and time.monotonic() < deadline:
        time.sleep(0.005)
    assert told == ["gives way"]
    gate.release(slot)
    waiting.join(5)
    # One that had given its slot back is told nothing.
    assert gate.acquire(timeout=0) is not None
    assert told == ["gives way"]


def test_a_capture_that_finds_room_beside_it_ends_no_other() -> None:
    gate, told = CaptureGate(1, spool_budget_bytes=8), []
    slot = gate.acquire(timeout=0, spool_bytes=4, gives_way=lambda: told.append("gives way"))
    beside = gate.acquire(timeout=0, urgent=True, spool_bytes=4)
    assert slot is not None and beside is not None and beside.beside
    assert told == []
    # The one place beside it is taken, so the next has to wait.
    assert gate.acquire(timeout=0, urgent=True, spool_bytes=4) is None
    assert told == ["gives way"]


@pytest.mark.parametrize(
    ("same_disk", "state_room", "beside"),
    [(False, 8, True), (False, 7, False), (True, 12, True), (True, 11, False)],
)
def test_captures_are_admitted_beside_each_other_by_the_room_where_they_spool(
    same_disk: bool, state_room: int, beside: bool
) -> None:
    """A checkpoint and a restore spool in the host's state, and an archive in temporary files."""
    state = Path("/state/checkpoint-spool")

    def disk(directory: Path | None) -> tuple[int, int]:
        if same_disk or directory == state:
            return 1, state_room
        return 2, 4

    for held_in, comes_in in ((state, None), (None, state)):
        gate, told = CaptureGate(1, spool_budget_bytes=100, disk=disk), []
        sizes = {state: 8, None: 4}
        assert gate.acquire(
            timeout=0,
            spool_bytes=sizes[held_in],
            spool_dir=held_in,
            gives_way=lambda told=told: told.append("gives way"),
        )
        comes = gate.acquire(
            timeout=0, urgent=True, spool_bytes=sizes[comes_in], spool_dir=comes_in
        )
        assert (comes is not None) is beside
        assert told == ([] if beside else ["gives way"])


def test_an_urgent_capture_spools_beside_a_background_one_while_both_fit() -> None:
    gate = CaptureGate(1, spool_budget_bytes=8)
    final = gate.acquire(timeout=0, spool_bytes=4)
    assert final is not None

    first = gate.acquire(timeout=0, urgent=True, spool_bytes=4)
    assert first is not None and first.beside
    # One urgent place, and the budget is spent: anything more waits as before.
    assert gate.acquire(timeout=0, urgent=True) is None
    assert gate.acquire(timeout=0) is None

    gate.release(first)
    assert gate.acquire(timeout=0, spool_bytes=4) is None, "the shared slot is still held"
    gate.release(final)
    assert gate.acquire(timeout=0, spool_bytes=4) is not None


@pytest.mark.parametrize(
    ("budget", "urgent", "beside"),
    [
        pytest.param(7, True, False, id="the-two-would-not-fit"),
        pytest.param(8, False, False, id="background-work-never"),
    ],
)
def test_only_an_urgent_capture_whose_worst_case_fits_spools_beside(
    budget: int, urgent: bool, beside: bool
) -> None:
    gate = CaptureGate(1, spool_budget_bytes=budget)
    assert gate.acquire(timeout=0, spool_bytes=4) is not None

    assert (gate.acquire(timeout=0, urgent=urgent, spool_bytes=4) is not None) is beside


def test_two_captures_spool_together_only_while_the_disk_has_room_for_both() -> None:
    free = 8
    gate = CaptureGate(1, spool_budget_bytes=100, disk=lambda _directory: (0, free))
    # Alone, a capture is not held back: its own streams are bounded by what is free.
    background = gate.acquire(timeout=0, spool_bytes=5)
    assert background is not None

    assert gate.acquire(timeout=0, urgent=True, spool_bytes=5) is None
    free = 10
    beside = gate.acquire(timeout=0, urgent=True, spool_bytes=5)
    assert beside is not None
    assert (gate.reserved_beside(beside), gate.reserved_beside(background)) == (5, 5)


def _record_write_levels(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Record the gzip level of every bundle the service writes from now on."""
    levels: list[int] = []
    write = SpooledSandboxArchive.write

    def recording(
        self: SpooledSandboxArchive, out: BinaryIO, *, compression_level: int
    ) -> dict[str, object]:
        levels.append(compression_level)
        return write(self, out, compression_level=compression_level)

    monkeypatch.setattr(SpooledSandboxArchive, "write", recording)
    return levels


def _gzip_xfl(payload: bytes) -> int:
    """RFC 1952 XFL, byte 8: 2 for level 9, 4 for level 1, 0 for the levels between."""
    return payload[8]


def test_a_final_that_outgrows_the_ceiling_at_level_1_is_written_again_at_6(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Level 1 writes more bytes than 6, so a final that fitted at level 6 must still fit."""
    ceiling = 48 * 1024
    config = archive_destination(
        replace(_config(), max_archive_bytes=ceiling, multipart_threshold_bytes=ceiling)
    )
    spec = _spec()
    manager = _Manager(spec, running=False)
    # Under the ceiling raw, so under it at any level that compresses at all.
    manager.payloads["/agent-state"] = b"native agent history\n" * 2190
    uploader = _Uploader(config)
    service = _service(manager, uploader)
    levels = _record_write_levels(monkeypatch)
    real_gzip_file = gzip.GzipFile
    real_temporary_file = tempfile.TemporaryFile
    scratch: list[BinaryIO] = []

    def stored_at_level_1(*args: Any, compresslevel: int, **kwargs: Any) -> gzip.GzipFile:
        # Content level 1 compresses worse than 6, at the extreme: not at all.
        level = 0 if compresslevel == 1 else compresslevel
        return real_gzip_file(*args, compresslevel=level, **kwargs)

    def recorded_scratch(*args: Any, prefix: str = "", **kwargs: Any) -> BinaryIO:
        stream = cast("BinaryIO", real_temporary_file(*args, prefix=prefix, **kwargs))
        if prefix.startswith("sandbox-final-archive-"):
            # The trial's scratch space is gone before the next level takes its own.
            assert all(earlier.closed for earlier in scratch)
            scratch.append(stream)
        return stream

    monkeypatch.setattr(sandbox_archive_bundle, "gzip", SimpleNamespace(GzipFile=stored_at_level_1))
    monkeypatch.setattr(sandbox_archives.tempfile, "TemporaryFile", recorded_scratch)
    service.start()
    try:
        receipt = service.queue_final(spec, manager.current)
    finally:
        service.close()

    assert levels == [1, 6]
    assert len(scratch) == 2
    (upload,) = uploader.calls
    assert _gzip_xfl(upload["payload"]) == 0
    assert receipt.size == upload["size"] <= ceiling
    _, _, contents = _read_bundle(upload["payload"])
    assert contents["paths/agent-state.tar"] == manager.payloads["/agent-state"]
    assert service.status()["phases"]["final"] == {"pending": 0, "uploaded": 1, "failed": 0}


def test_a_final_that_outgrows_the_ceiling_at_level_6_too_is_too_large(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only level 6's overflow ends the final, with the class that makes it a skipped one."""
    ceiling = 64 * 1024
    config = archive_destination(
        replace(_config(), max_archive_bytes=ceiling, multipart_threshold_bytes=ceiling)
    )
    spec = _spec()
    manager = _Manager(spec, running=False)
    uploader = _Uploader(config)
    service = _service(manager, uploader)
    attempted: list[int] = []

    def oversized(
        self: SpooledSandboxArchive, out: BinaryIO, *, compression_level: int
    ) -> dict[str, object]:
        attempted.append(compression_level)
        out.write(bytes(ceiling + 1))
        raise AssertionError("the bounded writer accepted an oversized bundle")

    monkeypatch.setattr(SpooledSandboxArchive, "write", oversized)
    service.start()
    try:
        with pytest.raises(ArchiveExportTooLarge, match=f"exceeds the {ceiling}-byte object limit"):
            service.queue_final(spec, manager.current)
    finally:
        service.close()

    assert attempted == [1, 6]
    assert uploader.calls == []
    assert service.status()["phases"]["final"] == {"pending": 0, "uploaded": 0, "failed": 1}


def test_a_final_failure_other_than_size_is_not_retried_at_level_6(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = _spec()
    manager = _Manager(spec, running=False)
    uploader = _Uploader(_config())
    service = _service(manager, uploader)
    attempted: list[int] = []

    def timed_out(
        self: SpooledSandboxArchive, out: BinaryIO, *, compression_level: int
    ) -> dict[str, object]:
        attempted.append(compression_level)
        raise SandboxError("sandbox archive operation timed out")

    monkeypatch.setattr(SpooledSandboxArchive, "write", timed_out)
    service.start()
    try:
        with pytest.raises(SandboxError, match="timed out"):
            service.queue_final(spec, manager.current)
    finally:
        service.close()

    assert attempted == [1]
    assert uploader.calls == []


def test_final_capture_requires_the_exact_stopped_container() -> None:
    spec = _spec()
    manager = _Manager(spec, running=True)
    uploader = _Uploader(_config())
    service = _service(manager, uploader)
    service.start()
    try:
        with pytest.raises(SandboxError, match="exact stopped container"):
            service.queue_final(spec, manager.current)

        manager.current = _inspection(spec, running=False)
        stale = replace(manager.current, container_id="container-replaced")
        with pytest.raises(SandboxError, match="identity changed"):
            service.queue_final(spec, stale)
    finally:
        service.close()

    assert manager.export_calls == []
    assert uploader.calls == []


def test_final_spools_and_uploads_before_the_stop_hook_returns() -> None:
    spec = _spec()
    manager = _Manager(spec, running=False)
    uploader = _Uploader(_config())
    service = _service(manager, uploader)
    service.start()
    service.queue_final(spec, manager.current)
    service.close()

    assert [call["path"] for call in manager.export_calls] == [
        "/workspace",
        "/agent-state",
        "/home/agent/.freeinference-platform",
    ]
    assert all(call["expected_container_id"] == _CONTAINER_ID for call in manager.export_calls)
    assert len(uploader.calls) == 1
    upload = uploader.calls[0]
    assert {
        key: upload[key] for key in ("namespace", "sandbox_id", "generation", "phase", "position")
    } == {
        "namespace": _NAMESPACE,
        "sandbox_id": spec.sandbox_id,
        "generation": spec.generation,
        "phase": "final",
        "position": 0,
    }
    assert upload["thread"] == threading.current_thread().name
    names, manifest, contents = _read_bundle(upload["payload"])
    assert names == [
        "manifest.json",
        "paths/workspace.tar",
        "paths/agent-state.tar",
        "paths/freeinference-platform.tar",
    ]
    assert contents["paths/workspace.tar"] == manager.payloads["/workspace"]
    assert contents["paths/agent-state.tar"] == manager.payloads["/agent-state"]
    assert (
        contents["paths/freeinference-platform.tar"]
        == manager.payloads["/home/agent/.freeinference-platform"]
    )
    assert manifest["phase"] == "final"
    assert "base_sha" not in manifest["metadata"]
    assert "members" not in manifest["metadata"]
    assert service.status() == {
        "enabled": True,
        "running": False,
        "pending": 0,
        "uploaded": 1,
        "failed": 0,
        "phases": {
            "final": {"pending": 0, "uploaded": 1, "failed": 0},
        },
    }
    assert uploader.bodies[0].closed


def test_final_omits_an_absent_optional_platform_path() -> None:
    spec = _spec()
    manager = _Manager(spec, running=False)
    manager.payloads.pop("/home/agent/.freeinference-platform")
    uploader = _Uploader(_config())
    service = _service(manager, uploader)
    service.start()
    service.queue_final(spec, manager.current)
    service.close()

    names, manifest, _contents = _read_bundle(uploader.calls[0]["payload"])
    assert names == ["manifest.json", "paths/workspace.tar", "paths/agent-state.tar"]
    assert manifest["payload_count"] == 2
    assert service.status()["uploaded"] == 1


def test_final_retry_rewinds_the_same_spool_before_each_attempt() -> None:
    spec = _spec()
    manager = _Manager(spec, running=False)
    uploader = _Uploader(_config(), outcomes=[RuntimeError("transient"), None])
    delays: list[float] = []
    service = _service(
        manager,
        uploader,
        max_upload_attempts=2,
        retry_delay_s=0.25,
        sleep=delays.append,
    )
    service.start()
    service.queue_final(spec, manager.current)
    service.close()

    assert [call["position"] for call in uploader.calls] == [0, 0]
    assert uploader.calls[0]["payload"] == uploader.calls[1]["payload"]
    assert uploader.bodies[0] is uploader.bodies[1]
    assert uploader.bodies[0].closed
    assert delays == [0.25]
    assert service.status()["uploaded"] == 1
    assert service.status()["failed"] == 0


def test_final_exhaustion_is_reported_and_never_counted_as_a_clean_success(
    caplog: pytest.LogCaptureFixture,
) -> None:
    spec = _spec()
    manager = _Manager(spec, running=False)
    unsafe = "https://user:secret@example.com/private-final?token=leaked"
    errors: list[BaseException | None] = [
        RuntimeError(unsafe),
        RuntimeError(unsafe),
    ]
    uploader = _Uploader(_config(), outcomes=errors)
    service = _service(manager, uploader, max_upload_attempts=2)
    service.start()
    try:
        with pytest.raises(SandboxError, match="final sandbox archive could not be stored") as exc:
            service.queue_final(spec, manager.current)
        assert exc.value.__cause__ is errors[-1]
    finally:
        service.close()

    assert len(uploader.calls) == 2
    assert uploader.bodies[0] is uploader.bodies[1]
    assert uploader.bodies[0].closed
    assert service.status()["uploaded"] == 0
    assert service.status()["failed"] == 1
    record = next(
        record
        for record in caplog.records
        if getattr(record, "event", None) == "sandbox_final_archive_upload_failed"
    )
    assert record.error_type == "RuntimeError"  # type: ignore[attr-defined]
    assert record.exc_info is None
    assert unsafe not in caplog.text


def test_close_is_bounded_and_prevents_a_waiter_from_starting_copy() -> None:
    spec = _spec()
    manager = _Manager(spec, running=False)
    entered = threading.Event()
    release = threading.Event()
    uploader = _Uploader(_config(), entered=entered, release=release)
    slot = _ContendedSlot()
    service = _service(manager, uploader, capture_slots=slot)
    service.start()
    failures: list[BaseException] = []

    def capture() -> None:
        try:
            service.queue_final(spec, manager.current)
        except BaseException as exc:
            failures.append(exc)

    active = threading.Thread(target=capture, name="active-final")
    waiter = threading.Thread(target=capture, name="waiting-final")
    close_done = threading.Event()

    def close_service() -> None:
        service.close()
        close_done.set()

    closer = threading.Thread(target=close_service, name="archive-close")
    active.start()
    try:
        assert entered.wait(timeout=5)
        waiter.start()
        assert slot.contended.wait(timeout=5), "the waiting final did not wait for the slot"
        assert waiter.is_alive()
        closer.start()
        # Closing stops new work at once, then waits for the work it admitted.
        deadline = time.monotonic() + 5
        while service.status()["running"] and time.monotonic() < deadline:
            time.sleep(0.01)
        closer.join(timeout=0.05)
        assert closer.is_alive()
        assert uploader.close_calls == 0
        assert service.status()["running"] is False
        assert len(manager.export_calls) == 3
    finally:
        release.set()
        active.join(timeout=5)
        waiter.join(timeout=5)
        closer.join(timeout=5)

    assert not active.is_alive()
    assert not waiter.is_alive()
    assert not closer.is_alive()
    assert close_done.is_set()
    assert uploader.close_calls == 1
    assert len(uploader.calls) == 1
    assert len(manager.export_calls) == 3
    assert len(failures) == 1
    assert isinstance(failures[0], SandboxError)
    assert "not running" in str(failures[0])
    assert service.status() == {
        "enabled": True,
        "running": False,
        "pending": 0,
        "uploaded": 1,
        "failed": 1,
        "phases": {
            "final": {"pending": 0, "uploaded": 1, "failed": 1},
        },
    }


@pytest.mark.parametrize(
    ("free_gib", "raw_limit_gib"),
    [
        pytest.param(100, 8, id="four-times-the-object-limit"),
        # 1 GiB stays free, and the bundle has room beside the streams.
        pytest.param(10, 7, id="what-the-disk-has-room-for"),
        pytest.param(3, 1, id="half-the-room-for-a-bundle-below-its-limit"),
    ],
)
def test_the_uncompressed_streams_have_their_own_limit(
    monkeypatch: pytest.MonkeyPatch, free_gib: int, raw_limit_gib: int
) -> None:
    gib = 1024**3
    monkeypatch.setattr(
        sandbox_archives.shutil, "disk_usage", lambda _path: SimpleNamespace(free=free_gib * gib)
    )
    config = _config()
    assert config.max_archive_bytes == 2 * gib
    spec = _spec()
    manager = _Manager(spec, running=False)
    service = _service(manager, _Uploader(config))
    service.start()
    try:
        service.queue_final(spec, manager.current)
    finally:
        service.close()

    assert {call["max_bytes"] for call in manager.export_calls} == {raw_limit_gib * gib}


@pytest.mark.parametrize(
    ("read_bytes", "slot_wait_s", "expected"),
    [
        pytest.param(65, 0, ArchiveBuildTooSlow, id="large-with-its-whole-share"),
        pytest.param(64, 0, SandboxError, id="no-larger-than-the-object-limit"),
        pytest.param(65, 300, ArchiveBuildTooSlow, id="a-final-after-a-long-wait"),
    ],
)
def test_a_build_is_too_slow_only_for_a_large_workspace_that_had_its_whole_share_of_the_time(
    read_bytes: int, slot_wait_s: int, expected: type[SandboxError]
) -> None:
    """Docker or the disk may have stalled: time alone says nothing about the workspace."""
    now = 0.0

    class Gate(CaptureGate):
        def acquire(self, **kwargs: Any) -> CaptureWaiter | None:
            nonlocal now
            now += slot_wait_s
            return super().acquire(**kwargs)

    class SlowManager(_Manager):
        def export_archive(
            self,
            _spec: ChatSandboxSpec,
            _path: str,
            destination: BinaryIO,
            *,
            deadline: float | None = None,
            **_kwargs: Any,
        ) -> int:
            nonlocal now
            assert deadline is not None
            destination.write(b"x" * read_bytes)
            now = deadline
            raise SandboxError("chat sandbox archive export timed out")

    spec = _spec()
    manager = SlowManager(spec, running=False)
    uploader = _Uploader(replace(_config(), max_archive_bytes=64, multipart_threshold_bytes=64))
    service = _service(manager, uploader, capture_slots=Gate(1), clock=lambda: now)
    service.start()
    try:
        with pytest.raises(SandboxError) as caught:
            service.queue_final(spec, manager.current)
    finally:
        service.close()

    assert type(caught.value) is expected
    assert uploader.calls == []


def test_operation_deadline_expires_before_copy_when_capture_admission_consumes_budget() -> None:
    spec = _spec()
    manager = _Manager(spec, running=False)
    uploader = _Uploader(_config())
    readings = iter((0.0, 2.0))
    service = _service(
        manager,
        uploader,
        operation_timeout_s=1.0,
        clock=lambda: next(readings, 2.0),
    )
    service.start()
    try:
        with pytest.raises(SandboxError, match="timed out"):
            service.queue_final(spec, manager.current)
    finally:
        service.close()

    assert manager.export_calls == []
    assert uploader.calls == []


def test_a_final_that_waited_for_a_checkpoint_keeps_its_whole_time() -> None:
    now = 0.0

    class Gate(CaptureGate):
        def acquire(self, **kwargs: Any) -> CaptureWaiter | None:
            nonlocal now
            now += 0.75
            return super().acquire(**kwargs)

    spec = _spec()
    manager = _Manager(spec, running=False)
    uploader = _Uploader(_config())
    service = _service(
        manager, uploader, capture_slots=Gate(1), operation_timeout_s=1.0, clock=lambda: now
    )
    service.start()
    try:
        service.queue_final(spec, manager.current)
    finally:
        service.close()

    assert [call["deadline"] for call in uploader.calls] == [1.75]


def test_final_retries_stop_before_backoff_would_cross_operation_deadline() -> None:
    spec = _spec()
    manager = _Manager(spec, running=False)
    uploader = _Uploader(
        _config(),
        outcomes=[RuntimeError("first"), RuntimeError("second"), None],
    )
    now = 0.0
    delays: list[float] = []

    def clock() -> float:
        return now

    def sleep(delay: float) -> None:
        nonlocal now
        delays.append(delay)
        now += delay

    service = _service(
        manager,
        uploader,
        max_upload_attempts=3,
        retry_delay_s=0.6,
        sleep=sleep,
        operation_timeout_s=1.0,
        clock=clock,
    )
    service.start()
    try:
        with pytest.raises(SandboxError, match="operation timed out") as excinfo:
            service.queue_final(spec, manager.current)
    finally:
        service.close()

    assert isinstance(excinfo.value.__cause__, RuntimeError)
    assert len(uploader.calls) == 2
    assert [call["deadline"] for call in uploader.calls] == [1.0, 1.0]
    assert delays == [0.6]
    assert service.status()["failed"] == 1


class _Capture:
    def __init__(self, *, error: BaseException | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.error = error

    def spool_dir(self) -> Path:
        return Path(tempfile.gettempdir())

    def capture(
        self, spec, inspection, members, *, upload, max_bytes, deadline, start_seq=None
    ) -> Any:
        self.calls.append(
            {
                "sandbox_id": spec.sandbox_id,
                "container_id": inspection.container_id,
                "members": members,
                "upload": upload,
                "max_bytes": max_bytes,
                "deadline": deadline,
            }
        )
        if self.error is not None:
            raise self.error
        return SimpleNamespace(size_bytes=1)


def _checkpoint_service(manager: _Manager, capture: _Capture) -> SandboxArchiveService:
    uploader = _Uploader(_config())
    return SandboxArchiveService(
        cast("ChatSandboxManager", manager),
        namespace=_NAMESPACE,
        uploader=cast("SandboxArchiveS3Uploader", uploader),
        capture_slots=CaptureGate(1),
        operation_timeout_s=60,
        clock=_zero_clock,
        checkpoint_capture=cast("Any", capture),
    )


def test_checkpoint_capture_refuses_a_restarted_container_and_counts_failures() -> None:
    spec = _spec()
    manager = _Manager(spec, running=True)
    capture = _Capture()
    service = _checkpoint_service(manager, capture)
    service.start()

    with pytest.raises(SandboxError, match="exact stopped container"):
        service.capture_checkpoint(spec, _inspection(spec, running=False), _members())

    assert capture.calls == []
    assert service.status()["phases"]["checkpoint"]["failed"] == 1


def test_a_service_without_checkpoints_keeps_its_status_shape() -> None:
    spec = _spec()
    manager = _Manager(spec, running=False)
    service = _service(manager, _Uploader(_config()))
    service.start()

    assert set(service.status()["phases"]) == {"final"}
    with pytest.raises(SandboxError, match="not configured"):
        service.capture_checkpoint(spec, manager.current, _members())
