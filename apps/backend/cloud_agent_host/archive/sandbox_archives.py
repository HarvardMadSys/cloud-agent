"""Lifecycle orchestration for export-only retained-sandbox S3 archives.

Only the trusted sandbox manager constructs this service: no S3 credential or client ever reaches
the agent container.
"""

from __future__ import annotations

import errno
import hashlib
import itertools
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any, BinaryIO, Final, cast

from cloud_agent_host.archive.sandbox_archive_bundle import (
    BoundedDigestWriter,
    spool_sandbox_archive,
)
from cloud_agent_host.archive.sandbox_archive_presigned import archive_fault_passes
from cloud_agent_host.archive.sandbox_archive_s3 import (
    SandboxArchiveAlreadyExists,
    SandboxArchiveDeadlineExceeded,
    SandboxArchiveReceipt,
    SandboxArchiveS3Uploader,
    is_sandbox_archive_conditional_conflict,
)
from cloud_agent_host.container.chat_sandbox_models import ArchiveExportTooLarge
from cloud_agent_host.session_lifecycle import ARCHIVE_OPERATION_TIMEOUT_S
from cloud_agent_shared.errors import SandboxError
from cloud_agent_shared.sandbox_archive_settings import MAX_ARCHIVE_BYTES, SandboxArchivePolicy

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Sequence
    from pathlib import Path

    from cloud_agent_host.archive.running_retry import RunningRetry
    from cloud_agent_host.archive.sandbox_archive_bundle import ArchivePhase, SpooledSandboxArchive
    from cloud_agent_host.archive.sandbox_archive_runtime import _FinalArchiveMarker
    from cloud_agent_host.archive.sandbox_capture_gate import CaptureGate, CaptureWaiter
    from cloud_agent_host.archive.sandbox_checkpoints import (
        CheckpointRestore,
        SandboxCheckpointCapture,
        SandboxCheckpointReceipt,
    )
    from cloud_agent_host.archive.sandbox_initial_uploads import (
        InitialUploadReservation,
        InitialUploadSpool,
        SpooledInitialUpload,
    )
    from cloud_agent_host.container.chat_sandbox import (
        ChatSandboxInspection,
        ChatSandboxManager,
        ChatSandboxSpec,
    )
    from cloud_agent_host.container.retained_backend import RetainedChatBackend
    from cloud_agent_host.member_manifest import SharedMemberManifest
    from cloud_agent_shared.environment_snapshots import EnvironmentSnapshotRef
    from cloud_agent_shared.sandbox_restore import SandboxCheckpointMember

logger = logging.getLogger(__name__)

GIB: Final = 1024 * 1024 * 1024
# The object limit is for compressed bytes, and Docker streams the workspace uncompressed. Source
# trees, virtual environments and ``node_modules`` usually compress to between a half and a quarter,
# so the streams may hold this many times the object limit.
RAW_BYTES_PER_ARCHIVE_BYTE: Final = 4
# Building one bundle holds the uncompressed Docker streams and the compressed object. This is one
# build at the largest object limit (4 GiB), or two at the default one (2 GiB).
DEFAULT_ARCHIVE_SPOOL_BUDGET_BYTES: Final = 20 * GIB
# What archives leave free on the disk of their scratch space, which every sandbox shares.
SCRATCH_DISK_RESERVE_BYTES: Final = GIB
# The share of an operation's time that building its bundle may take. The upload has the rest.
ARCHIVE_BUILD_TIME_SHARE: Final = 2 / 3
#: How long after a checkpoint's first upload failed another one may still begin.
CHECKPOINT_UPLOAD_RETRY_WINDOW_S: Final = 60.0
INITIAL_ARCHIVE_MARKER_FORMAT_VERSION: Final = 2
# A new chat's first prompt waits for this archive: level 1 is about 2.4 times as fast as 6 for
# 10-14% more bytes. The marker names its bundle's exact bytes, so a probe's rebuild must use the
# level that wrote them; a new level must be rebuilt for one release before it is written.
INITIAL_ARCHIVE_COMPRESSION_LEVEL: Final = 1
# A final bundle is never rebuilt to match a digest, so its level only trades bytes for the stop's
# time. One that outgrows the object ceiling at 1 is written again at 6.
FINAL_ARCHIVE_COMPRESSION_LEVELS: Final = (1, 6)
_SHA256 = re.compile(r"[0-9a-f]{64}")
_GIT_OBJECT_ID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
_ERROR_TYPE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")


def carried_by_checkpoint(
    marker: SandboxInitialArchiveMarker | _FinalArchiveMarker, spec: ChatSandboxSpec
) -> bool:
    """Whether a marker came into this container with the checkpoint it was restored from.

    A checkpoint is the stopped container committed whole, markers included, and a restore always
    raises the generation. So this group's marker of an earlier generation describes the earlier
    container's lifecycle, and readers treat it as absent. Its deployment namespace is not
    compared: the checkpoint was taken on another host, which is another deployment.
    """
    return marker.sandbox_id == spec.sandbox_id and marker.generation < spec.generation


def names_container(
    marker: SandboxInitialArchiveMarker | _FinalArchiveMarker,
    *,
    namespace: str,
    spec: ChatSandboxSpec,
    container_id: str,
) -> bool:
    """Whether a marker was written by this deployment for exactly this container."""
    return (
        marker.namespace_sha256 == hashlib.sha256(namespace.encode("utf-8")).hexdigest()
        and marker.sandbox_id == spec.sandbox_id
        and marker.generation == spec.generation
        and marker.container_id == container_id
    )


class ArchiveBuildTooSlow(SandboxError):
    """A workspace over the object limit was not archived in the whole time a build may take.

    The next build may be faster, but nothing says that one ever is.
    """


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


class _TooLargeAtLevel(Exception):
    """A trial write outgrew the object ceiling at its gzip level."""


class _TrialWriter(BoundedDigestWriter):
    """Bound a write by the object ceiling, raising ``_TooLargeAtLevel`` past it.

    Outgrowing it is no failure: a final's next gzip level may still fit, and a rebuild that
    outgrows it is simply not the marked bundle.
    """

    def write(self, chunk: bytes | bytearray | memoryview) -> int:
        """Write and hash ``chunk``, unless the bundle has outgrown a limit."""
        for maximum, _message in self._limits:
            if self.size + len(chunk) > maximum:
                raise _TooLargeAtLevel
        return super().write(chunk)


@dataclass
class _BuiltArchive:
    stream: BinaryIO
    size: int
    sha256: str

    def close(self) -> None:
        self.stream.close()


@dataclass
class _Capture:
    """One admitted operation: its deadline, and how it is counted when it ends.

    ``outcome`` is True once stored and None when it stores nothing; otherwise it failed.
    """

    deadline: float
    outcome: bool | None = False
    slot: CaptureWaiter | None = None
    #: Uncompressed bytes read from Docker so far.
    raw_bytes: int = 0


def encode_marker(payload: dict[str, object]) -> bytes:
    """Return a marker's canonical bytes: sorted, compact ASCII JSON and a newline."""
    return (json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def decode_marker(
    payload: bytes, *, keys: frozenset[str], what: str, optional: frozenset[str] = frozenset()
) -> dict[str, Any]:
    """Parse a marker that has exactly ``keys``, and any of ``optional``.

    The caller refuses the marker it builds unless that encodes back to ``payload``.
    """
    try:
        value = json.loads(payload.decode("ascii"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SandboxError(f"{what} is not canonical JSON") from exc
    if not isinstance(value, dict) or set(value) - optional != keys:
        raise SandboxError(f"{what} has an invalid schema")
    return value


def check_marker_identity(
    what: str, *, namespace_sha256: object, ids: dict[str, object], generation: object
) -> None:
    """Refuse a marker whose namespace hash, ids or generation are malformed."""
    if not isinstance(namespace_sha256, str) or not _SHA256.fullmatch(namespace_sha256):
        raise ValueError(f"{what} namespace identity is invalid")
    for name, value in ids.items():
        if not isinstance(value, str) or not value or "\x00" in value or len(value) > 256:
            raise ValueError(f"{what} {name} is invalid")
    if isinstance(generation, bool) or not isinstance(generation, int) or generation < 1:
        raise ValueError(f"{what} generation is invalid")


_INITIAL_MARKER_KEYS: Final = frozenset(
    {
        "base_sha",
        "bundle_sha256",
        "bundle_size_bytes",
        "container_id",
        "format_version",
        "generation",
        "namespace_sha256",
        "policy",
        "preparation_id",
        "sandbox_id",
    }
)


@dataclass(frozen=True)
class SandboxInitialArchiveMarker:
    """Strict canonical identity for a prepared immutable baseline."""

    namespace_sha256: str
    sandbox_id: str
    generation: int
    container_id: str
    preparation_id: str
    base_sha: str
    policy: SandboxArchivePolicy
    bundle_size_bytes: int
    bundle_sha256: str
    format_version: int = INITIAL_ARCHIVE_MARKER_FORMAT_VERSION

    def __post_init__(self) -> None:
        if self.format_version != INITIAL_ARCHIVE_MARKER_FORMAT_VERSION:
            raise ValueError("initial archive marker format version is unsupported")
        check_marker_identity(
            "initial archive marker",
            namespace_sha256=self.namespace_sha256,
            ids={
                "sandbox id": self.sandbox_id,
                "container id": self.container_id,
                "preparation id": self.preparation_id,
            },
            generation=self.generation,
        )
        if not isinstance(self.base_sha, str) or not _GIT_OBJECT_ID.fullmatch(self.base_sha):
            raise ValueError("initial archive marker base SHA is invalid")
        if not isinstance(self.policy, SandboxArchivePolicy) or not self.policy.enabled:
            raise ValueError("initial archive marker policy must be enabled")
        if (
            isinstance(self.bundle_size_bytes, bool)
            or not isinstance(self.bundle_size_bytes, int)
            or self.bundle_size_bytes < 1
            or self.bundle_size_bytes > self.policy.max_archive_bytes
        ):
            raise ValueError("initial archive marker bundle size is invalid")
        if not isinstance(self.bundle_sha256, str) or not _SHA256.fullmatch(self.bundle_sha256):
            raise ValueError("initial archive marker bundle SHA-256 is invalid")

    def encode(self) -> bytes:
        """Encode this marker as bounded canonical JSON."""
        return encode_marker(
            {
                "base_sha": self.base_sha,
                "bundle_sha256": self.bundle_sha256,
                "bundle_size_bytes": self.bundle_size_bytes,
                "container_id": self.container_id,
                "format_version": self.format_version,
                "generation": self.generation,
                "namespace_sha256": self.namespace_sha256,
                "policy": self.policy.as_dict(),
                "preparation_id": self.preparation_id,
                "sandbox_id": self.sandbox_id,
            }
        )

    @classmethod
    def decode(cls, payload: bytes) -> SandboxInitialArchiveMarker:
        """Decode and validate one canonical initial-archive marker."""
        value = decode_marker(payload, keys=_INITIAL_MARKER_KEYS, what="initial archive marker")
        try:
            policy = value.pop("policy", None)
            if not isinstance(policy, dict):
                raise ValueError("initial archive marker policy is invalid")
            marker = cls(policy=SandboxArchivePolicy.from_mapping(policy), **value)
        except (TypeError, ValueError) as exc:
            raise SandboxError("initial archive marker has invalid values") from exc
        if marker.encode() != payload:
            raise SandboxError("initial archive marker is not canonical")
        return marker


class SandboxArchiveService:
    """Capture immutable points and synchronously persist stopped sandboxes.

    Final capture has no in-memory queue: the stop hook returns only after S3 accepted the object,
    so a clean stop cannot silently lose an archive. The capture gate applies backpressure before
    Docker starts copying bytes.
    """

    def __init__(
        self,
        manager: ChatSandboxManager,
        *,
        namespace: str,
        uploader: SandboxArchiveS3Uploader,
        capture_slots: CaptureGate,
        max_upload_attempts: int = 3,
        retry_delay_s: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
        operation_timeout_s: float = ARCHIVE_OPERATION_TIMEOUT_S,
        clock: Callable[[], float] = time.monotonic,
        checkpoint_capture: SandboxCheckpointCapture | None = None,
        initial_uploads: InitialUploadSpool | None = None,
    ) -> None:
        self._manager = manager
        self._namespace = namespace
        self._namespace_sha256 = hashlib.sha256(namespace.encode("utf-8")).hexdigest()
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
        self._initial_uploads = initial_uploads
        phases = (
            ("initial", "final")
            if checkpoint_capture is None
            else ("initial", "final", "checkpoint")
        )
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
            # Its input, up to ``raw_ratio`` times the object limit, and its output, up to it.
            raw_ratio = RAW_BYTES_PER_ARCHIVE_BYTE if phase in ("initial", "final") else 1
            spool_bytes = (raw_ratio + 1) * self._policy.max_archive_bytes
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
            if phase == "final":
                # Its container is stopped and its chat waits, so what ran before it, such as a
                # checkpoint, takes nothing from its own time.
                operation.deadline = self._new_deadline()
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

    def capture_initial(
        self,
        backend: RetainedChatBackend,
        *,
        expected_container_id: str,
        preparation_id: str,
        base_sha: str,
        marker_payload: bytes | None,
    ) -> dict[str, object]:
        """Build the one pre-prompt workspace baseline and store it.

        ``marker_payload`` is the marker the supervisor read from this exact container under the
        barrier it still holds. While the hand-off spool has room, this returns
        ``upload: pending`` once the bundle is durable there and committed under the container's
        marker; the upload follows in the background.
        """
        _validate_preparation_id(preparation_id)
        with self._capture("initial", urgent=True) as operation:
            deadline = operation.deadline
            if backend.manager is not self._manager:
                raise SandboxError("initial archive uses a different retained sandbox manager")
            inspection = self._exact_inspection(
                backend.spec,
                expected_container_id=expected_container_id,
                running=True,
                deadline=deadline,
            )
            self._refuse_existing_initial(
                backend.spec,
                inspection,
                marker_payload,
                preparation_id=preparation_id,
                base_sha=base_sha,
            )
            reservation = self._reserve_initial(backend.spec)
            try:
                archive = self._build(
                    backend.spec,
                    inspection,
                    phase="initial",
                    base_sha=base_sha,
                    compression_levels=(INITIAL_ARCHIVE_COMPRESSION_LEVEL,),
                    operation=operation,
                    stream=None if reservation is None else reservation.stream,
                )
            except BaseException:
                if reservation is not None:
                    self._discard_initial(reservation)
                raise
            try:
                marker = SandboxInitialArchiveMarker(
                    namespace_sha256=self._namespace_sha256,
                    sandbox_id=backend.spec.sandbox_id,
                    generation=backend.spec.generation,
                    container_id=inspection.container_id,
                    preparation_id=preparation_id,
                    base_sha=base_sha,
                    policy=self._policy,
                    bundle_size_bytes=archive.size,
                    bundle_sha256=archive.sha256,
                )
                if reservation is not None:
                    pending = self._hand_off_initial(backend.spec, inspection, reservation, marker)
                    reservation = None
                    # The background upload counts it.
                    operation.outcome = None
                    return pending
                self._manager.markers.write_initial_archive_marker(
                    backend.spec,
                    marker.encode(),
                    expected_container_id=inspection.container_id,
                )
                self._check_deadline(deadline)
                receipt = self._upload_initial(
                    sandbox_id=backend.spec.sandbox_id,
                    generation=backend.spec.generation,
                    archive=archive,
                    deadline=deadline,
                )
                operation.outcome = True
                return receipt
            finally:
                archive.close()
                if reservation is not None:
                    self._discard_initial(reservation)

    def _refuse_existing_initial(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        payload: bytes | None,
        *,
        preparation_id: str,
        base_sha: str,
    ) -> None:
        """Clear a checkpoint's carried marker; refuse a capture over any other."""
        if payload is None:
            return
        existing = SandboxInitialArchiveMarker.decode(payload)
        if carried_by_checkpoint(existing, spec):
            # A marker is never overwritten, so the earlier generation's goes first.
            self._manager.markers.delete_initial_archive_marker(
                spec, payload, expected_container_id=inspection.container_id
            )
            return
        if (
            not self._prepared_here(existing, spec, inspection.container_id, preparation_id)
            or existing.base_sha != base_sha
        ):
            raise SandboxError("existing initial archive marker does not match this preparation")
        raise SandboxError("initial sandbox archive is already prepared and must be probed")

    def _prepared_here(
        self,
        marker: SandboxInitialArchiveMarker,
        spec: ChatSandboxSpec,
        container_id: str,
        preparation_id: str,
    ) -> bool:
        """Whether this container prepared the marker, for this preparation, under this policy."""
        return (
            names_container(marker, namespace=self._namespace, spec=spec, container_id=container_id)
            and marker.preparation_id == preparation_id
            and marker.policy == self._policy
        )

    def _entry_id(self, spool: InitialUploadSpool, spec: ChatSandboxSpec) -> str:
        return spool.entry_id(
            namespace_sha256=self._namespace_sha256,
            sandbox_id=spec.sandbox_id,
            generation=spec.generation,
        )

    def _reserve_initial(self, spec: ChatSandboxSpec) -> InitialUploadReservation | None:
        """Scratch space in the hand-off spool, or ``None`` to store synchronously."""
        spool = self._initial_uploads
        if spool is None:
            return None
        return spool.reserve(self._entry_id(spool, spec), self._policy.max_archive_bytes)

    def _discard_initial(self, handoff: InitialUploadReservation | SpooledInitialUpload) -> None:
        assert self._initial_uploads is not None
        self._initial_uploads.discard(handoff)

    def _hand_off_initial(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        reservation: InitialUploadReservation,
        marker: SandboxInitialArchiveMarker,
    ) -> dict[str, object]:
        """Publish the bundle durably, write the marker naming it, then commit it.

        Publishing goes first, so a marker never names bytes this host could lose.
        """
        assert self._initial_uploads is not None
        encoded = marker.encode()
        # If this fails, only the reservation is left, which the caller drops.
        entry = self._initial_uploads.publish(
            reservation, marker=encoded, size=marker.bundle_size_bytes
        )
        try:
            self._manager.markers.write_initial_archive_marker(
                spec, encoded, expected_container_id=inspection.container_id
            )
            self._initial_uploads.commit(entry)
        except BaseException:
            self._discard_initial(entry)
            raise
        return {
            "enabled": True,
            "stored": False,
            "upload": "pending",
            "size_bytes": marker.bundle_size_bytes,
            "sha256": marker.bundle_sha256,
        }

    def upload_spooled_initial(self, entry: SpooledInitialUpload) -> dict[str, object] | None:
        """Store one committed hand-off's exact bundle, off any request, then forget it.

        ``None`` when there is nothing left to store: a probe stored it first, or the bundle lost
        its marked bytes.
        """
        spool = self._initial_uploads
        if spool is None:
            raise SandboxError("initial archive hand-off is not configured")
        marker = SandboxInitialArchiveMarker.decode(entry.marker)
        if marker.namespace_sha256 != self._namespace_sha256 or marker.policy != self._policy:
            raise SandboxError("initial archive hand-off belongs to another archive service")
        self._admit_capture("initial")
        outcome: bool | None = False
        try:
            receipt = self._upload_spooled(spool, entry, marker, deadline=self._new_deadline())
            outcome = None if receipt is None else True
        finally:
            self._finish_capture("initial", uploaded=outcome)
        if receipt is None:
            return None
        logger.info(
            "deferred initial sandbox archive uploaded",
            extra={
                "event": "sandbox_initial_archive_uploaded",
                "deferred": True,
                "archive_sha256": marker.bundle_sha256,
                "archive_size_bytes": marker.bundle_size_bytes,
            },
        )
        return receipt

    def _upload_spooled(
        self,
        spool: InitialUploadSpool,
        entry: SpooledInitialUpload,
        marker: SandboxInitialArchiveMarker,
        *,
        deadline: float,
    ) -> dict[str, object] | None:
        """Upload a hand-off's bundle, then remove it.

        ``None`` if another uploader already removed it, or it lost the marked bytes.
        """
        with spool.claim(entry.entry_id, timeout=self._remaining(deadline)):
            if spool.find(entry.entry_id, entry.marker) is None:
                return None
            stream = spool.open_bundle(
                entry, size=marker.bundle_size_bytes, sha256=marker.bundle_sha256
            )
            if stream is None:
                return None
            archive = _BuiltArchive(
                stream=stream, size=marker.bundle_size_bytes, sha256=marker.bundle_sha256
            )
            try:
                receipt = self._upload_initial(
                    sandbox_id=marker.sandbox_id,
                    generation=marker.generation,
                    archive=archive,
                    deadline=deadline,
                )
            finally:
                archive.close()
            spool.remove(entry)
        return receipt

    def probe_initial(
        self,
        backend: RetainedChatBackend,
        *,
        expected_container_id: str,
        preparation_id: str,
        marker_payload: bytes | None,
    ) -> dict[str, object]:
        """Resolve a prior prepared baseline without reading its S3 body.

        An authoritative 404 uploads the bytes the marker names: from this host's hand-off, else by
        rebuilding the frozen prepared state, stored only if it still matches the marker. Every
        identity mismatch, drift or other HEAD failure stops the activation before the runner can
        reset the workspace.
        """
        _validate_preparation_id(preparation_id)
        with self._capture("initial", urgent=True) as operation:
            deadline = operation.deadline
            if backend.manager is not self._manager:
                raise SandboxError("initial archive probe uses a different retained manager")
            inspection = self._exact_inspection(
                backend.spec,
                expected_container_id=expected_container_id,
                running=True,
                deadline=deadline,
            )
            marker = (
                None
                if marker_payload is None
                else SandboxInitialArchiveMarker.decode(marker_payload)
            )
            if marker is None or carried_by_checkpoint(marker, backend.spec):
                operation.outcome = None
                return {"enabled": True, "prepared": False, "stored": False}
            if not self._prepared_here(
                marker, backend.spec, inspection.container_id, preparation_id
            ):
                raise SandboxError("initial archive marker does not match this preparation")
            identity = {
                "prepared": True,
                "stored": True,
                "base_sha": marker.base_sha,
                "size_bytes": marker.bundle_size_bytes,
                "sha256": marker.bundle_sha256,
            }
            if self._initial_stored(backend.spec, marker, deadline=deadline):
                operation.outcome = None
                return {"enabled": True, **identity}
            assert marker_payload is not None
            receipt = self._store_marked_initial(
                backend.spec, inspection, marker_payload, marker, operation=operation
            )
            operation.outcome = True
            return {**receipt, **identity}

    def _initial_stored(
        self, spec: ChatSandboxSpec, marker: SandboxInitialArchiveMarker, *, deadline: float
    ) -> bool:
        """Whether S3 holds exactly the marked object; any doubt fails the probe."""
        try:
            stored = self._uploader.initial_exists(
                namespace=self._namespace,
                sandbox_id=spec.sandbox_id,
                generation=spec.generation,
                size=marker.bundle_size_bytes,
                sha256=marker.bundle_sha256,
                deadline=deadline,
            )
            self._check_deadline(deadline)
        except Exception as exc:
            if isinstance(exc, SandboxArchiveDeadlineExceeded):
                raise SandboxError("initial sandbox archive probe timed out") from exc
            try:
                self._check_deadline(deadline)
            except SandboxError:
                raise SandboxError("initial sandbox archive probe timed out") from exc
            raise SandboxError("initial sandbox archive status could not be verified") from exc
        return stored

    def _store_marked_initial(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        payload: bytes,
        marker: SandboxInitialArchiveMarker,
        *,
        operation: _Capture,
    ) -> dict[str, object]:
        """Upload the bytes ``marker`` names, which S3 does not hold.

        Once a deferred capture's prompt ran, only its hand-off still holds them. Without one, never
        delete the marker and rerun a potentially non-idempotent setup: a timed-out conditional
        write can still commit after HEAD returns 404. The rebuild runs under the supervisor's
        writer freeze and may store only the exact bytes the marker names.
        """
        deadline = operation.deadline
        spool = self._initial_uploads
        entry = None if spool is None else spool.find(self._entry_id(spool, spec), payload)
        if spool is not None and entry is not None:
            receipt = self._upload_spooled(spool, entry, marker, deadline=deadline)
            if receipt is not None:
                return receipt
        # A missing entry may be one the background upload just stored and removed. Only S3 can say,
        # and a rebuild after the prompt changed the workspace could only fail.
        if spool is not None and self._initial_stored(spec, marker, deadline=deadline):
            return {"enabled": True, "stored": True, "already_exists": True}
        archive = self._rebuild_initial(spec, inspection, marker, operation=operation)
        try:
            return self._upload_initial(
                sandbox_id=spec.sandbox_id,
                generation=spec.generation,
                archive=archive,
                deadline=deadline,
            )
        finally:
            archive.close()

    def queue_final(
        self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection
    ) -> SandboxArchiveReceipt:
        """Spool and store a stopped container before its clean stop succeeds."""
        with self._capture("final") as operation:
            exact = self._exact_inspection(
                spec,
                expected_container_id=inspection.container_id,
                running=False,
                deadline=operation.deadline,
            )
            archive = self._build(
                spec,
                exact,
                phase="final",
                base_sha=None,
                compression_levels=FINAL_ARCHIVE_COMPRESSION_LEVELS,
                operation=operation,
            )
            try:
                receipt = self._upload_final(
                    sandbox_id=spec.sandbox_id,
                    generation=spec.generation,
                    archive=archive,
                    deadline=operation.deadline,
                )
                operation.outcome = True
                return receipt
            finally:
                archive.close()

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

    def _build(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        *,
        phase: ArchivePhase,
        base_sha: str | None,
        compression_levels: Sequence[int],
        operation: _Capture,
        stream: BinaryIO | None = None,
    ) -> _BuiltArchive:
        """Spool once, then keep the bundle of the first level that fits the object ceiling.

        Each level but the last is a trial in scratch space of its own; only the last is written to
        ``stream``. A build that ran out of its whole share of the operation's time is
        :class:`ArchiveBuildTooSlow` when it had read more than the object limit from Docker. A
        smaller workspace, or one that waited for its slot, only timed out.
        """
        build_deadline = self._clock() + ARCHIVE_BUILD_TIME_SHARE * self._operation_timeout_s
        ends = min(operation.deadline, build_deadline)
        try:
            with self._spool(
                spec,
                inspection,
                phase=phase,
                base_sha=base_sha,
                operation=operation,
                deadline=ends,
            ) as spooled:
                write = partial(self._write, spooled, phase=phase, deadline=ends)
                *trials, last = compression_levels
                for level in trials:
                    with suppress(_TooLargeAtLevel):
                        return write(compression_level=level, trial=True)
                return write(compression_level=last, stream=stream)
        except (ArchiveExportTooLarge, ArchiveNoSpace):
            raise
        except SandboxError as exc:
            maximum = self._policy.max_archive_bytes
            if (
                build_deadline < operation.deadline
                and self._clock() >= build_deadline
                and operation.raw_bytes > maximum
            ):
                raise ArchiveBuildTooSlow(
                    f"sandbox archive of more than {maximum} uncompressed bytes was not built in "
                    f"{ARCHIVE_BUILD_TIME_SHARE * self._operation_timeout_s:.0f} seconds"
                ) from exc
            raise

    def _rebuild_initial(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        marker: SandboxInitialArchiveMarker,
        *,
        operation: _Capture,
    ) -> _BuiltArchive:
        """Rebuild the frozen workspace as exactly the bundle ``marker`` names, or raise."""
        deadline = operation.deadline
        with self._spool(
            spec,
            inspection,
            phase="initial",
            base_sha=marker.base_sha,
            operation=operation,
            deadline=deadline,
        ) as spooled:
            try:
                archive = self._write(
                    spooled,
                    phase="initial",
                    compression_level=INITIAL_ARCHIVE_COMPRESSION_LEVEL,
                    deadline=deadline,
                    trial=True,
                )
            except _TooLargeAtLevel:
                # The marked bundle fitted under the object ceiling, so this is not it.
                pass
            else:
                if (
                    archive.size == marker.bundle_size_bytes
                    and archive.sha256 == marker.bundle_sha256
                ):
                    return archive
                archive.close()
        raise SandboxError("prepared workspace no longer matches its initial archive marker")

    @contextmanager
    def _spool(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        *,
        phase: ArchivePhase,
        base_sha: str | None,
        operation: _Capture,
        deadline: float,
    ) -> Iterator[SpooledSandboxArchive]:
        """Spool one lifecycle point's streams within the limit and the disk's free space.

        Streams over the limit raise :class:`ArchiveExportTooLarge`, and streams within it that the
        disk has no room for :class:`ArchiveNoSpace`. So does a disk or quota that others fill
        before the bundle is written.
        """
        self._check_deadline(deadline)
        # Immutable sandbox and container facts only, so that the same stopped bytes stay
        # deterministic: membership may not be known yet when a replacement manager retries.
        metadata: dict[str, object] = {
            "sandbox_namespace": self._namespace,
            "sandbox": {
                "sandbox_id": spec.sandbox_id,
                "generation": spec.generation,
                "origin_thread_id": spec.thread_id,
                "runtime_id": spec.runtime_id,
                "runtime_version": spec.runtime_version,
                "sandbox_image_digest": spec.sandbox_image_digest,
            },
            "container": {
                "container_id": inspection.container_id,
                "image": inspection.image,
                "sandbox_runtime": inspection.sandbox_runtime,
            },
        }
        if base_sha is not None:
            metadata["base_sha"] = base_sha

        def fetch_archive(path: str, destination: BinaryIO, *, max_bytes: int) -> int:
            self._check_deadline(deadline)
            try:
                return self._manager.files.export_archive(
                    spec,
                    path,
                    destination,
                    max_bytes=max_bytes,
                    expected_container_id=inspection.container_id,
                    deadline=deadline,
                )
            finally:
                # ``spool_sandbox_archive`` counts what it is given.
                operation.raw_bytes += cast("BoundedDigestWriter", destination).size
                self._check_deadline(deadline)

        limit = RAW_BYTES_PER_ARCHIVE_BYTE * self._policy.max_archive_bytes
        free = free_scratch_bytes()
        room = self._room_for_streams(operation, free)
        with _full_disk_as_no_space(operation), ExitStack() as stack:
            try:
                if room <= 0:
                    raise ArchiveNoSpace(0, free_bytes=free)
                spooled = stack.enter_context(
                    spool_sandbox_archive(
                        phase=phase,
                        fetch_archive=fetch_archive,
                        metadata=metadata,
                        max_member_bytes=min(limit, room),
                        max_total_bytes=min(limit, room),
                    )
                )
            except ArchiveExportTooLarge as exc:
                if room < limit:
                    raise ArchiveNoSpace(room, free_bytes=free) from exc
                raise
            yield spooled

    def _room_for_streams(self, operation: _Capture, free_bytes: int) -> int:
        """How many uncompressed bytes ``free_bytes`` have room for, with the bundle made from them.

        What the other running captures may spool is taken as used. A bundle is no larger than its
        streams or the object limit.
        """
        assert operation.slot is not None
        room = free_bytes - self._capture_slots.reserved_beside(operation.slot)
        return max(room // 2, room - self._policy.max_archive_bytes)

    def _write(
        self,
        spooled: SpooledSandboxArchive,
        *,
        phase: ArchivePhase,
        compression_level: int,
        deadline: float,
        trial: bool = False,
        stream: BinaryIO | None = None,
    ) -> _BuiltArchive:
        """Write one bundle from ``spooled`` to ``stream`` or new scratch space.

        For a ``trial``, outgrowing the object ceiling raises :class:`_TooLargeAtLevel`.
        """
        self._check_deadline(deadline)
        if stream is None:
            stream = cast(
                "BinaryIO",
                tempfile.TemporaryFile(  # noqa: SIM115 - ownership passes to queue/uploader.
                    prefix=f"sandbox-{phase}-archive-"
                ),
            )
        maximum = self._policy.max_archive_bytes
        writer = _TrialWriter if trial else BoundedDigestWriter
        bounded = writer(
            stream,
            limits=(
                (maximum, f"compressed sandbox archive exceeds the {maximum}-byte object limit"),
            ),
            what="a compressed sandbox archive",
            source="sandbox archive bundle builder",
            check=lambda: self._check_deadline(deadline),
        )
        try:
            spooled.write(cast("BinaryIO", bounded), compression_level=compression_level)
            bounded.flush()
            self._check_deadline(deadline)
            if bounded.size <= 0:
                raise SandboxError("sandbox archive bundle is empty")
            stream.seek(0)
            return _BuiltArchive(
                stream=stream,
                size=bounded.size,
                sha256=bounded.sha256,
            )
        except BaseException:
            stream.close()
            raise

    def _upload_with_retries(
        self,
        phase: ArchivePhase,
        *,
        sandbox_id: str,
        generation: int,
        archive: _BuiltArchive,
        deadline: float,
    ) -> SandboxArchiveReceipt:
        """Retry one immutable bundle without ever rebuilding its bytes."""
        timed_out = f"{phase} sandbox archive operation timed out"
        attempt = 0
        while True:
            attempt += 1
            try:
                self._check_deadline(deadline)
                archive.stream.seek(0)
                receipt = self._uploader.upload(
                    namespace=self._namespace,
                    sandbox_id=sandbox_id,
                    generation=generation,
                    phase=phase,
                    body=archive.stream,
                    size=archive.size,
                    sha256=archive.sha256,
                    deadline=deadline,
                )
                self._check_deadline(deadline)
                return receipt
            except SandboxArchiveAlreadyExists:
                raise
            except Exception as exc:
                retry_delay = self._retry_delay_s * attempt
                # The uploader already retried S3's conditional-write 409 race itself.
                conflict = phase == "initial" and is_sandbox_archive_conditional_conflict(exc)
                if isinstance(exc, SandboxArchiveDeadlineExceeded) or (
                    not conflict and self._clock() >= deadline
                ):
                    raise SandboxError(timed_out) from exc
                if conflict or attempt == self._max_upload_attempts:
                    logger.error(
                        "%s sandbox archive upload failed",
                        phase,
                        extra={
                            "event": f"sandbox_{phase}_archive_upload_failed",
                            "attempts": attempt,
                            "error_type": safe_archive_error_type(exc),
                        },
                    )
                    raise SandboxError(f"{phase} sandbox archive could not be stored") from exc
                if self._clock() + retry_delay >= deadline:
                    raise SandboxError(timed_out) from exc
                self._sleep(retry_delay)
                if self._clock() >= deadline:
                    raise SandboxError(timed_out) from exc

    def _upload_initial(
        self, *, sandbox_id: str, generation: int, archive: _BuiltArchive, deadline: float
    ) -> dict[str, object]:
        try:
            receipt = self._upload_with_retries(
                "initial",
                sandbox_id=sandbox_id,
                generation=generation,
                archive=archive,
                deadline=deadline,
            )
        except SandboxArchiveAlreadyExists as exc:
            # An earlier attempt committed these exact bytes and its response was lost: the
            # uploader accepts the 412 only after an exact-key metadata match.
            return {
                "enabled": True,
                "stored": True,
                "already_exists": True,
                "bucket": exc.bucket,
                "key": exc.key,
            }
        return {
            "enabled": True,
            "stored": True,
            "already_exists": False,
            "bucket": receipt.bucket,
            "key": receipt.key,
            "size_bytes": receipt.size,
            "sha256": receipt.sha256,
            "version_id": receipt.version_id,
        }

    def _upload_final(
        self, *, sandbox_id: str, generation: int, archive: _BuiltArchive, deadline: float
    ) -> SandboxArchiveReceipt:
        receipt = self._upload_with_retries(
            "final",
            sandbox_id=sandbox_id,
            generation=generation,
            archive=archive,
            deadline=deadline,
        )
        logger.info(
            "sandbox final archive uploaded",
            extra={
                "event": "sandbox_final_archive_uploaded",
                "archive_sha256": receipt.sha256,
                "archive_size_bytes": receipt.size,
            },
        )
        return receipt


@contextmanager
def _full_disk_as_no_space(operation: _Capture) -> Iterator[None]:
    """Raise :class:`ArchiveNoSpace` for a build that found the disk or the quota full."""
    try:
        yield
    except ArchiveNoSpace:
        raise
    except (SandboxError, OSError) as exc:
        if not disk_was_full(exc):
            raise
        raise ArchiveNoSpace(operation.raw_bytes, free_bytes=free_scratch_bytes()) from exc


def _validate_preparation_id(value: str) -> None:
    if not isinstance(value, str) or not value or "\x00" in value or len(value) > 256:
        raise ValueError("initial archive preparation id is invalid")
