"""Store and read back the checkpoints and installation snapshots of a host's sandboxes.

Only the trusted sandbox manager constructs this service: no S3 credential or client ever reaches
the agent container.
"""

from __future__ import annotations

import errno
import itertools
import logging
import os
import re
import shutil
import tempfile
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any, BinaryIO, Final

from cloud_agent_host.archive.sandbox_archive_presigned import archive_fault_passes
from cloud_agent_host.session_lifecycle import ARCHIVE_OPERATION_TIMEOUT_S
from cloud_agent_shared.errors import SandboxError
from cloud_agent_shared.sandbox_archive_settings import MAX_ARCHIVE_BYTES

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator
    from pathlib import Path

    from cloud_agent_host.archive.running_retry import RunningRetry
    from cloud_agent_host.archive.sandbox_archive_s3 import (
        SandboxArchiveReceipt,
        SandboxArchiveS3Uploader,
    )
    from cloud_agent_host.archive.sandbox_capture_gate import CaptureGate, CaptureWaiter
    from cloud_agent_host.archive.sandbox_checkpoints import (
        CheckpointRestore,
        SandboxCheckpointCapture,
        SandboxCheckpointReceipt,
    )
    from cloud_agent_host.container.chat_sandbox import (
        ChatSandboxInspection,
        ChatSandboxManager,
        ChatSandboxSpec,
    )
    from cloud_agent_host.member_manifest import SharedMemberManifest
    from cloud_agent_shared.environment_snapshots import EnvironmentSnapshotRef
    from cloud_agent_shared.sandbox_restore import SandboxCheckpointMember

logger = logging.getLogger(__name__)

GIB: Final = 1024 * 1024 * 1024
# The object limit is for compressed bytes, and Docker streams a container uncompressed. Source
# trees, virtual environments and ``node_modules`` usually compress to between a half and a quarter,
# so the streams may hold this many times the object limit.
RAW_BYTES_PER_ARCHIVE_BYTE: Final = 4
# A capture holds its input and its output, each up to the object limit. This is two captures at the
# largest object limit (4 GiB).
DEFAULT_ARCHIVE_SPOOL_BUDGET_BYTES: Final = 20 * GIB
# What captures leave free on the disk of their scratch space, which every sandbox shares.
SCRATCH_DISK_RESERVE_BYTES: Final = GIB
#: How long after a checkpoint's first upload failed another one may still begin.
CHECKPOINT_UPLOAD_RETRY_WINDOW_S: Final = 60.0
_ERROR_TYPE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")


class CaptureSlotTimeout(SandboxError):
    """The host's other captures took all the time this one had."""


class ArchiveNoSpace(SandboxError):
    """The disk had room for only ``room_bytes`` of a workspace. There may be more next time.

    ``free_bytes`` is what archives might take of the disk then, other running ones included.
    """

    def __init__(self, room_bytes: int, *, free_bytes: int) -> None:
        super().__init__("the disk has too little free space to build a sandbox archive")
        self.room_bytes = room_bytes
        self.free_bytes = free_bytes


def disk_was_full(error: BaseException) -> bool:
    """Whether ``error``, or one that led to it, found no space or no quota left to write."""
    current: BaseException | None = error
    for _ in range(8):
        if current is None:
            break
        if isinstance(current, OSError) and current.errno in (errno.ENOSPC, errno.EDQUOT):
            return True
        current = current.__cause__ or current.__context__
    return False


def free_scratch_bytes(directory: Path | None = None) -> int:
    """How much archives may take of the disk of ``directory``, or of the temporary files' disk."""
    free = shutil.disk_usage(directory or tempfile.gettempdir()).free
    return max(0, free - SCRATCH_DISK_RESERVE_BYTES)


def scratch_disk(directory: Path | None = None) -> tuple[int, int]:
    """The disk of ``directory``, or of temporary files, and how much archives may take of it."""
    return os.stat(directory or tempfile.gettempdir()).st_dev, free_scratch_bytes(directory)


def safe_archive_error_type(error: BaseException) -> str:
    """Return a bounded class name without copying provider-controlled text."""
    name = type(error).__name__
    return name if _ERROR_TYPE.fullmatch(name) else "Error"


@dataclass
class _Capture:
    """One admitted operation: its deadline, and how it is counted when it ends.

    ``outcome`` is True once stored and None when it stores nothing; otherwise it failed.
    """

    deadline: float
    outcome: bool | None = False
    slot: CaptureWaiter | None = None


class SandboxArchiveService:
    """Capture stopped sandboxes and load what was stored, a bounded number at a time.

    A capture returns only after S3 accepted the object. The capture gate applies backpressure
    before Docker starts copying bytes.
    """

    def __init__(
        self,
        manager: ChatSandboxManager,
        *,
        uploader: SandboxArchiveS3Uploader,
        capture_slots: CaptureGate,
        max_upload_attempts: int = 3,
        retry_delay_s: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
        operation_timeout_s: float = ARCHIVE_OPERATION_TIMEOUT_S,
        clock: Callable[[], float] = time.monotonic,
        checkpoint_capture: SandboxCheckpointCapture | None = None,
    ) -> None:
        self._manager = manager
        self._uploader = uploader
        self._policy = uploader.config
        self._capture_slots = capture_slots
        self._max_upload_attempts = max_upload_attempts
        self._retry_delay_s = retry_delay_s
        self._sleep = sleep
        self._operation_timeout_s = operation_timeout_s
        self._clock = clock
        self._lock = threading.Condition()
        self._accepting = False
        self._closing = False
        self._closed = False
        self._checkpoint_capture = checkpoint_capture
        phases = () if checkpoint_capture is None else ("checkpoint",)
        self._phase_counts = {phase: {"pending": 0, "uploaded": 0, "failed": 0} for phase in phases}

    def start(self) -> None:
        """Allow archive captures before the sandbox manager accepts requests."""
        with self._lock:
            if self._closed or self._closing:
                raise RuntimeError("sandbox archive service is closed")
            self._accepting = True

    def close(self) -> None:
        """Reject new captures, drain admitted work, then close the uploader."""
        with self._lock:
            if self._closed:
                return
            if self._closing:
                while not self._closed:
                    self._lock.wait()
                return
            self._closing = True
            self._accepting = False
            while any(counts["pending"] for counts in self._phase_counts.values()):
                self._lock.wait()
        try:
            self._uploader.close()
        finally:
            with self._lock:
                self._closed = True
                self._closing = False
                self._lock.notify_all()

    def status(self) -> dict[str, object]:
        """Return bounded operational counters without object or user ids."""
        with self._lock:
            phases = {phase: dict(counts) for phase, counts in self._phase_counts.items()}
            return {
                "enabled": True,
                "running": self._accepting and not self._closed,
                "pending": sum(counts["pending"] for counts in phases.values()),
                "uploaded": sum(counts["uploaded"] for counts in phases.values()),
                "failed": sum(counts["failed"] for counts in phases.values()),
                "phases": phases,
            }

    @contextmanager
    def _capture(
        self,
        phase: str | None,
        *,
        urgent: bool = False,
        spool_bytes: int | None = None,
        spool_dir: Path | None = None,
        retry: RunningRetry | None = None,
        deadline: float | None = None,
    ) -> Iterator[_Capture]:
        """Admit one operation, hold a capture slot while it runs, then count it.

        Restores and loads pass no phase and are not counted. ``urgent`` is an operation someone is
        waiting on: it goes ahead of background work. ``spool_bytes`` is the most it can spool,
        by default a capture's worst case, and ``spool_dir`` where, unless it is with the temporary
        files. A ``retry`` that gives way does not count as failed. ``deadline`` is that of an
        operation already begun.
        """
        if spool_bytes is None:
            spool_bytes = 2 * self._policy.max_archive_bytes
        operation = _Capture(self._new_deadline() if deadline is None else deadline)
        if phase is not None:
            self._admit_capture(phase)
        try:
            operation.slot = self._acquire_capture_slot(
                operation.deadline,
                urgent=urgent,
                spool_bytes=spool_bytes,
                spool_dir=spool_dir,
                retry=retry,
            )
            yield operation
        except BaseException:
            if retry is not None and (retry.abandoned or operation.slot is None):
                operation.outcome = None
            raise
        finally:
            if operation.slot is not None:
                self._capture_slots.release(operation.slot)
            if phase is not None:
                self._finish_capture(phase, uploaded=operation.outcome)

    def _admit_capture(self, phase: str) -> None:
        """Count an operation before it can wait for scarce capture capacity."""
        with self._lock:
            if not self._accepting or self._closed:
                raise SandboxError("sandbox archive service is not running")
            self._phase_counts[phase]["pending"] += 1

    def _finish_capture(self, phase: str, *, uploaded: bool | None) -> None:
        with self._lock:
            counts = self._phase_counts[phase]
            counts["pending"] -= 1
            if uploaded is not None:
                counts["uploaded" if uploaded else "failed"] += 1
            self._lock.notify_all()

    def capture_checkpoint(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        members: Iterable[SharedMemberManifest | SandboxCheckpointMember],
        *,
        start_seq: int | None = None,
        retry: RunningRetry | None = None,
    ) -> SandboxCheckpointReceipt:
        """Upload a restorable checkpoint of an exact cleanly stopped container.

        ``start_seq`` labels the run the stop ended. A ``retry`` ends early, with some error, once
        it is told to stop.
        """
        capture = self._require_checkpoints()
        with self._capture("checkpoint", spool_dir=capture.spool_dir(), retry=retry) as operation:
            exact = self._exact_inspection(
                spec,
                expected_container_id=inspection.container_id,
                running=False,
                deadline=operation.deadline,
            )
            receipt = capture.capture(
                spec,
                exact,
                members,
                upload=partial(self._store_checkpoint, retry=retry),
                max_bytes=self._policy.max_archive_bytes,
                deadline=operation.deadline,
                start_seq=start_seq,
                retry=retry,
            )
            operation.outcome = True
            return receipt

    def _store_checkpoint(
        self,
        *,
        body: BinaryIO,
        deadline: float,
        retry: RunningRetry | None = None,
        **checkpoint: Any,
    ) -> SandboxArchiveReceipt:
        """Upload one checkpoint, and again after a fault that may pass.

        The host's other captures wait for this one, so no further upload begins later than
        ``CHECKPOINT_UPLOAD_RETRY_WINDOW_S`` after the first one failed.
        """
        uploader = self._uploader if retry is None else self._uploader.giving_way(retry)
        retries_end: float | None = None
        for attempt in itertools.count(1):
            body.seek(0)
            try:
                return uploader.upload_checkpoint(body=body, deadline=deadline, **checkpoint)
            except Exception as exc:
                now = self._clock()
                if retries_end is None:
                    retries_end = min(deadline, now + CHECKPOINT_UPLOAD_RETRY_WINDOW_S)
                delay = self._retry_delay_s * attempt
                if (
                    attempt >= self._max_upload_attempts
                    or now + delay >= retries_end
                    or not archive_fault_passes(exc)
                ):
                    raise
            (self._sleep if retry is None else retry.wait)(delay)
        raise AssertionError("unreachable checkpoint upload retry state")

    def restore_checkpoint(self, sandbox_id: str, restore: CheckpointRestore) -> str:
        """Load the image a moved group is recreated from, under the capture budget.

        A restore spools the object twice, so it takes a host-wide capture slot too, unless the
        image is already here. The policy's size limit is for captures: one lowered since must not
        strand a stored checkpoint.
        """
        capture = self._require_checkpoints()
        self._require_accepting()
        deadline = self._new_deadline()
        local = capture.local_checkpoint(sandbox_id, restore, deadline=deadline)
        if local is not None:
            return local
        with self._capture(
            None,
            urgent=True,
            spool_bytes=2 * restore.size_bytes,
            spool_dir=capture.spool_dir(),
            deadline=deadline,
        ) as operation:
            return capture.restore(
                sandbox_id,
                restore,
                download=self._uploader.download_checkpoint,
                max_bytes=MAX_ARCHIVE_BYTES,
                deadline=operation.deadline,
            )

    def capture_environment_snapshot(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        *,
        owner: str,
        snapshot_id: str,
    ) -> dict[str, Any]:
        """Upload an installation snapshot of a stopped environment run's container."""
        capture = self._require_checkpoints()
        with self._capture("checkpoint", spool_dir=capture.spool_dir()) as operation:
            exact = self._exact_inspection(
                spec,
                expected_container_id=inspection.container_id,
                running=False,
                deadline=operation.deadline,
            )
            receipt = capture.capture_environment(
                spec,
                exact,
                owner=owner,
                snapshot_id=snapshot_id,
                upload=self._uploader.upload_environment_snapshot,
                max_bytes=self._policy.max_archive_bytes,
                deadline=operation.deadline,
            )
            operation.outcome = True
            return receipt

    def load_environment_snapshot(self, snapshot: EnvironmentSnapshotRef) -> str:
        """Load an installation snapshot's image under the capture budget, unless it is here."""
        capture = self._require_checkpoints()
        self._require_accepting()
        deadline = self._new_deadline()
        local = capture.local_environment(snapshot, deadline=deadline)
        if local is not None:
            return local
        with self._capture(
            None,
            urgent=True,
            spool_bytes=2 * snapshot.size_bytes,
            spool_dir=capture.spool_dir(),
            deadline=deadline,
        ) as operation:
            return capture.load_environment(
                snapshot,
                download=self._uploader.download_environment_snapshot,
                max_bytes=MAX_ARCHIVE_BYTES,
                deadline=operation.deadline,
            )

    def delete_environment_snapshot(
        self, *, owner: str, snapshot_id: str, key: str, version_id: str | None
    ) -> None:
        """Delete one snapshot's stored object."""
        self._require_accepting()
        self._uploader.delete_environment_snapshot(
            owner=owner, snapshot_id=snapshot_id, key=key, version_id=version_id
        )

    def _require_checkpoints(self) -> SandboxCheckpointCapture:
        if self._checkpoint_capture is None:
            raise SandboxError("sandbox checkpoints are not configured on this sandbox manager")
        return self._checkpoint_capture

    def _require_accepting(self) -> None:
        with self._lock:
            if not self._accepting or self._closed:
                raise SandboxError("sandbox archive service is not running")

    def _new_deadline(self) -> float:
        return self._clock() + self._operation_timeout_s

    def _remaining(self, deadline: float) -> float:
        remaining = deadline - self._clock()
        if remaining <= 0:
            raise SandboxError("sandbox archive operation timed out")
        return remaining

    def _check_deadline(self, deadline: float) -> None:
        self._remaining(deadline)

    def _acquire_capture_slot(
        self,
        deadline: float,
        *,
        urgent: bool,
        spool_bytes: int,
        spool_dir: Path | None,
        retry: RunningRetry | None,
    ) -> CaptureWaiter:
        """Backpressure before Docker copy, then fence a concurrent close.

        A ``retry`` takes only a free slot, and leaves it to any other that has to wait.
        """
        self._require_accepting()
        slot = self._capture_slots.acquire(
            timeout=self._remaining(deadline) if retry is None else 0,
            urgent=urgent,
            spool_bytes=spool_bytes,
            spool_dir=spool_dir,
            gives_way=None if retry is None else retry.abandon,
        )
        if slot is None:
            raise CaptureSlotTimeout("sandbox archive timed out waiting for capture capacity")
        try:
            self._check_deadline(deadline)
            self._require_accepting()
        except BaseException:
            self._capture_slots.release(slot)
            raise
        return slot

    def _exact_inspection(
        self,
        spec: ChatSandboxSpec,
        *,
        expected_container_id: str,
        running: bool,
        deadline: float,
    ) -> ChatSandboxInspection:
        self._check_deadline(deadline)
        if not expected_container_id:
            raise SandboxError("sandbox archive has no exact container identity")
        inspection = self._manager.inspect(spec.container_name)
        self._check_deadline(deadline)
        if inspection is None:
            raise SandboxError("sandbox archive container is missing")
        if inspection.container_id != expected_container_id:
            raise SandboxError("sandbox archive container identity changed")
        if inspection.running is not running:
            state = "running" if running else "stopped"
            raise SandboxError(f"sandbox archive requires the exact {state} container")
        return inspection
