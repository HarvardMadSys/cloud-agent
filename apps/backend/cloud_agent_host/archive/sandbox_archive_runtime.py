"""Live, revision-fenced sandbox archive policy inside the sandbox manager.

The supervisor binds this controller once; each new policy revision swaps the immutable S3 service
behind it. An archive in flight keeps the service it began with, and a failed final archive pins its
service for the exact stopped container, so a policy change cannot turn its retry into an unarchived
successful stop.

A lifecycle whose native history cannot be proven flushed (a crash, a reboot, a stop that bypassed
the broker, or a failed transport close) is never archived: its marker records an explicit
``skipped`` final, and the sandbox continues. So does one whose archive is too large to store.
"""

from __future__ import annotations

import hashlib
import logging
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from cloud_agent_host.archive.checkpoint_retries import MAX_CHECKPOINT_RECOVERIES
from cloud_agent_host.archive.final_space_waits import FinalSpaceWaits
from cloud_agent_host.archive.owed_checkpoints import CheckpointedRun, OwedCheckpoints
from cloud_agent_host.archive.sandbox_archive_s3 import (
    SandboxArchiveReceipt,
    SandboxArchiveS3Uploader,
    archive_destination,
    lifecycle_object_key,
)
from cloud_agent_host.archive.sandbox_archives import (
    DEFAULT_ARCHIVE_SPOOL_BUDGET_BYTES,
    ArchiveBuildTooSlow,
    ArchiveNoSpace,
    CaptureSlotTimeout,
    SandboxArchiveService,
    SandboxInitialArchiveMarker,
    carried_by_checkpoint,
    check_marker_identity,
    decode_marker,
    encode_marker,
    free_scratch_bytes,
    names_container,
    safe_archive_error_type,
    scratch_disk,
)
from cloud_agent_host.archive.sandbox_capture_gate import CaptureGate
from cloud_agent_host.archive.sandbox_initial_uploads import InitialUploadSpool, InitialUploadWorker
from cloud_agent_host.container.chat_sandbox_models import ArchiveExportTooLarge
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicy

logger = logging.getLogger(__name__)

# The final states that complete a stopped lifecycle; ``skipped`` never uploads.
_COMPLETED_FINAL_STATES = frozenset({"uploaded", "skipped"})
# How many times a final whose build ran out of time is built before it counts as too large.
MAX_SLOW_FINAL_BUILDS = 3
_FINAL_MARKER_KEYS = frozenset(
    {
        "container_id",
        "format_version",
        "generation",
        "namespace_sha256",
        "policy",
        "receipt",
        "sandbox_id",
        "state",
    }
)

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
    from pathlib import Path

    from cloud_agent_host.archive.running_retry import RunningRetry
    from cloud_agent_host.archive.sandbox_archive_s3 import S3ArchiveClient
    from cloud_agent_host.archive.sandbox_checkpoint_store import OwedCheckpoint
    from cloud_agent_host.archive.sandbox_checkpoints import (
        CheckpointRestore,
        SandboxCheckpointCapture,
    )
    from cloud_agent_host.archive.sandbox_initial_uploads import SpooledInitialUpload
    from cloud_agent_host.container.chat_sandbox import (
        ChatSandboxInspection,
        ChatSandboxManager,
        ChatSandboxSpec,
    )
    from cloud_agent_host.container.retained_backend import RetainedChatBackend
    from cloud_agent_host.member_manifest import SharedMemberManifest
    from cloud_agent_shared.environment_snapshots import EnvironmentSnapshotRef
    from cloud_agent_shared.sandbox_incidents import UnarchivedKind


#: One stopped container's lifecycle: sandbox id, generation and container id.
_LifecycleKey = tuple[str, int, str]


@dataclass(eq=False)
class _ServiceSlot:
    """One immutable service, and the calls and retries that still own it."""

    policy: SandboxArchivePolicy
    service: SandboxArchiveService
    active: int = 0
    pins: set[_LifecycleKey] = field(default_factory=set)


@dataclass(frozen=True)
class _FinalArchiveMarker:
    """Canonical root-owned fence for one stopped container's final policy."""

    namespace_sha256: str
    sandbox_id: str
    generation: int
    container_id: str
    policy: SandboxArchivePolicy
    state: str = "pending"
    object_key: str | None = None
    archive_size_bytes: int | None = None
    archive_sha256: str | None = None
    version_id: str | None = None
    #: How many builds of this pending final ran out of time (:class:`ArchiveBuildTooSlow`).
    slow_builds: int = 0

    @classmethod
    def create(
        cls,
        *,
        namespace: str,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        policy: SandboxArchivePolicy,
    ) -> _FinalArchiveMarker:
        return cls(
            namespace_sha256=hashlib.sha256(namespace.encode("utf-8")).hexdigest(),
            sandbox_id=spec.sandbox_id,
            generation=spec.generation,
            container_id=inspection.container_id,
            policy=policy,
        )

    def __post_init__(self) -> None:
        check_marker_identity(
            "final archive marker",
            namespace_sha256=self.namespace_sha256,
            ids={"sandbox id": self.sandbox_id, "container id": self.container_id},
            generation=self.generation,
        )
        if self.state not in {"pending"} | _COMPLETED_FINAL_STATES:
            raise ValueError("final archive marker state is invalid")
        if (
            isinstance(self.slow_builds, bool)
            or not isinstance(self.slow_builds, int)
            or not 0 <= self.slow_builds < MAX_SLOW_FINAL_BUILDS
            or (self.slow_builds and self.state != "pending")
        ):
            raise ValueError("final archive marker build count is invalid")
        receipt_values = (
            self.object_key,
            self.archive_size_bytes,
            self.archive_sha256,
            self.version_id,
        )
        if self.state != "uploaded":
            if any(value is not None for value in receipt_values):
                raise ValueError("non-uploaded final archive marker contains a receipt")
        else:
            expected_key = lifecycle_object_key(
                namespace_sha256=self.namespace_sha256,
                sandbox_sha256=hashlib.sha256(self.sandbox_id.encode("utf-8")).hexdigest(),
                generation=self.generation,
                phase="final",
            )
            if not self.policy.enabled:
                raise ValueError("disabled final archive marker cannot be uploaded")
            if (
                self.object_key != expected_key
                or not isinstance(self.archive_size_bytes, int)
                or isinstance(self.archive_size_bytes, bool)
                or self.archive_size_bytes <= 0
                or self.archive_size_bytes > self.policy.max_archive_bytes
                or not isinstance(self.archive_sha256, str)
                or len(self.archive_sha256) != 64
                or any(character not in "0123456789abcdef" for character in self.archive_sha256)
                or not isinstance(self.version_id, str)
                or not self.version_id
                or self.version_id.strip() != self.version_id
                or len(self.version_id) > 1024
                or self.version_id.lower() == "null"
                or "\x00" in self.version_id
            ):
                raise ValueError("uploaded final archive marker receipt is invalid")

    def with_receipt(self, receipt: SandboxArchiveReceipt) -> _FinalArchiveMarker:
        if self.state != "pending":
            raise SandboxError("only a pending final archive can accept an upload receipt")
        if receipt.phase != "final" or receipt.bucket != self.policy.bucket:
            raise SandboxError("final archive upload returned an unexpected destination")
        return replace(
            self,
            state="uploaded",
            object_key=receipt.key,
            archive_size_bytes=receipt.size,
            archive_sha256=receipt.sha256,
            version_id=receipt.version_id,
            slow_builds=0,
        )

    def encode(self) -> bytes:
        # Written once there is something to count, so every other marker keeps its bytes.
        counted = {"slow_builds": self.slow_builds} if self.slow_builds else {}
        return encode_marker(
            {
                **counted,
                "container_id": self.container_id,
                "format_version": 1,
                "generation": self.generation,
                "namespace_sha256": self.namespace_sha256,
                "policy": self.policy.as_dict(),
                "receipt": (
                    None
                    if self.state != "uploaded"
                    else {
                        "archive_sha256": self.archive_sha256,
                        "archive_size_bytes": self.archive_size_bytes,
                        "object_key": self.object_key,
                        "version_id": self.version_id,
                    }
                ),
                "sandbox_id": self.sandbox_id,
                "state": self.state,
            }
        )

    @classmethod
    def decode(cls, payload: bytes) -> _FinalArchiveMarker:
        value = decode_marker(
            payload,
            keys=_FINAL_MARKER_KEYS,
            optional=frozenset({"slow_builds"}),
            what="final archive marker",
        )
        if value["format_version"] != 1 or isinstance(value["format_version"], bool):
            raise SandboxError("final archive marker format version is unsupported")
        if not isinstance(value["policy"], dict):
            raise SandboxError("final archive marker policy is invalid")
        receipt = value["receipt"]
        if receipt is not None and (
            not isinstance(receipt, dict)
            or set(receipt) != {"archive_sha256", "archive_size_bytes", "object_key", "version_id"}
        ):
            raise SandboxError("final archive marker receipt is invalid")
        try:
            marker = cls(
                namespace_sha256=value["namespace_sha256"],
                sandbox_id=value["sandbox_id"],
                generation=value["generation"],
                container_id=value["container_id"],
                policy=SandboxArchivePolicy.from_mapping(value["policy"]),
                state=value["state"],
                object_key=None if receipt is None else receipt["object_key"],
                archive_size_bytes=None if receipt is None else receipt["archive_size_bytes"],
                archive_sha256=None if receipt is None else receipt["archive_sha256"],
                version_id=None if receipt is None else receipt["version_id"],
                slow_builds=value.get("slow_builds", 0),
            )
        except (TypeError, ValueError) as exc:
            raise SandboxError("final archive marker has invalid values") from exc
        if marker.encode() != payload:
            raise SandboxError("final archive marker is not canonical")
        return marker


class SandboxArchiveController:
    """Apply DB policy revisions without rebinding the supervisor stop hook."""

    def __init__(
        self,
        manager: ChatSandboxManager,
        *,
        namespace: str,
        s3_client: S3ArchiveClient | None = None,
        service_factory: Callable[[SandboxArchivePolicy], SandboxArchiveService] | None = None,
        checkpoint_capture: SandboxCheckpointCapture | None = None,
        initial_upload_dir: Path | None = None,
        on_unarchived: Callable[[UnarchivedKind, str, str, int | None], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Archive through ``s3_client``, shared by every policy's service and closed last.

        ``on_unarchived`` hears why an archive or checkpoint was not stored, with the sandbox id, the
        container id and the bytes that were allowed or that the disk had room for.
        """
        self._manager = manager
        self._namespace = namespace
        self._s3_client = s3_client
        self._checkpoint_capture = checkpoint_capture
        self._on_unarchived = on_unarchived
        self._space_waits = FinalSpaceWaits(free_bytes=free_scratch_bytes, clock=clock)
        self._owed = (
            None
            if checkpoint_capture is None
            else OwedCheckpoints(
                checkpoint_capture.store, on_given_up=self._report_unarchived, clock=clock
            )
        )
        # A first prompt waits only for its initial bundle to be durable here; a worker uploads it
        # after. Without a directory every capture stores its bundle before it returns.
        self._initial_uploads: InitialUploadSpool | None = None
        self._initial_upload_worker: InitialUploadWorker | None = None
        if initial_upload_dir is not None:
            self._initial_uploads = InitialUploadSpool(
                initial_upload_dir / hashlib.sha256(namespace.encode("utf-8")).hexdigest()
            )
            self._initial_upload_worker = InitialUploadWorker(
                self._initial_uploads, self._upload_spooled_initial
            )
        self._service_factory = service_factory or self._new_service
        # One admission gate for every policy revision's service, so rapid policy changes cannot
        # multiply the host's scratch-space bound. A capture someone waits on spools beside a
        # background one only while both worst cases fit that bound.
        self._capture_slots = CaptureGate(
            1,
            spool_budget_bytes=DEFAULT_ARCHIVE_SPOOL_BUDGET_BYTES,
            disk=scratch_disk,
        )
        self._condition = threading.Condition()
        self._policy: SandboxArchivePolicy | None = None
        self._current: _ServiceSlot | None = None
        self._retired: set[_ServiceSlot] = set()
        self._final_pins: dict[_LifecycleKey, _ServiceSlot] = {}
        self._final_receipts: dict[_LifecycleKey, SandboxArchiveReceipt] = {}
        self._started = False
        self._closed = False

    def _new_service(self, policy: SandboxArchivePolicy) -> SandboxArchiveService:
        return SandboxArchiveService(
            self._manager,
            namespace=self._namespace,
            uploader=SandboxArchiveS3Uploader(policy, client=self._s3_client),
            capture_slots=self._capture_slots,
            checkpoint_capture=self._checkpoint_capture,
            initial_uploads=self._initial_uploads,
        )

    @property
    def configured(self) -> bool:
        """Whether the runner has delivered an explicit policy, including disabled."""
        with self._condition:
            return self._policy is not None

    @property
    def enabled(self) -> bool:
        """Whether the last applied policy enables new archive captures."""
        with self._condition:
            return bool(self._policy and self._policy.enabled)

    def start(self) -> None:
        """Admit policy application and start an already-configured service."""
        with self._condition:
            if self._closed:
                raise RuntimeError("sandbox archive controller is closed")
            if self._started:
                return
            if self._checkpoint_capture is not None:
                self._checkpoint_capture.remove_unused_images(self._namespace)
            if self._current is not None:
                self._current.service.start()
            self._started = True
        self._start_initial_uploads()

    def _start_initial_uploads(self) -> None:
        """Upload what a restart left; without the directory, captures stay synchronous."""
        if self._initial_uploads is None or self._initial_upload_worker is None:
            return
        try:
            self._initial_uploads.start()
        except OSError as exc:
            logger.error(
                "initial archive hand-off unavailable; captures store synchronously",
                extra={
                    "event": "sandbox_initial_archive_handoff_unavailable",
                    "error_type": safe_archive_error_type(exc),
                },
            )
            return
        self._initial_upload_worker.start()

    def _wake_initial_uploads(self) -> None:
        if self._initial_upload_worker is not None:
            self._initial_upload_worker.wake()

    def _upload_spooled_initial(self, entry: SpooledInitialUpload) -> bool:
        """Store one committed hand-off under the policy its marker pinned.

        ``False`` until a policy has been delivered: until then nothing is signed for this host. A
        disabled or rotated policy does not abandon it.
        """
        try:
            marker = SandboxInitialArchiveMarker.decode(entry.marker)
        except SandboxError:
            assert self._initial_uploads is not None
            # Written canonical and fsynced; unreadable, it names nothing.
            self._initial_uploads.remove(entry)
            raise
        with self._condition:
            if self._closed or not self._started or self._policy is None:
                return False
            slot = self._slot_for_policy_locked(marker.policy)
            slot.active += 1
        try:
            slot.service.upload_spooled_initial(entry)
        finally:
            self._release(slot)
        return True

    def leave_checkpoints(self) -> None:
        """Begin no more checkpoints of stops: this manager ends, and the next one takes them.

        Its records say what is owed. A stop without such a record still gets its checkpoint here,
        and one that has begun is finished.
        """
        if self._owed is not None:
            self._owed.leave()

    def close(self) -> None:
        """Stop policy changes after lifecycle callers have drained.

        What the background upload has not stored stays committed on disk for the next start. The S3
        client closes after every service that used it.
        """
        if self._initial_upload_worker is not None:
            self._initial_upload_worker.close()
        with self._condition:
            if self._closed:
                return
            self._closed = True
            self._started = False
            while any(slot.active for slot in self._all_slots_locked()):
                self._condition.wait()
            slots = self._all_slots_locked()
            self._current = None
            self._retired.clear()
            self._final_pins.clear()
            self._final_receipts.clear()
        try:
            self._close_services([slot.service for slot in slots])
        finally:
            if self._s3_client is not None:
                self._s3_client.close()

    def apply(self, settings: Mapping[str, Any]) -> dict[str, object]:
        """Validate and atomically apply one complete DB policy revision."""
        policy = SandboxArchivePolicy.from_mapping(settings)
        # Heartbeats re-offer the current revision, so check that before building a service.
        with self._condition:
            if self._already_applied_locked(policy):
                return self.status()
        candidate = self._service_factory(archive_destination(policy)) if policy.enabled else None
        services_to_close = [] if candidate is None else [candidate]
        try:
            with self._condition:
                # Again: another call may have applied a revision meanwhile.
                if not self._already_applied_locked(policy):
                    if candidate is not None and self._started:
                        candidate.start()
                    if self._current is not None:
                        self._retired.add(self._current)
                    self._policy = policy
                    self._current = None if candidate is None else _ServiceSlot(policy, candidate)
                    services_to_close = self._closable_locked()
                    self._condition.notify_all()
        finally:
            self._close_services(services_to_close)
        # A restart's committed hand-offs wait for the first policy.
        self._wake_initial_uploads()
        return self.status()

    def _already_applied_locked(self, policy: SandboxArchivePolicy) -> bool:
        """Whether this exact revision is current; raises for a stale or altered one."""
        if self._closed:
            raise RuntimeError("sandbox archive controller is closed")
        if self._policy is None or policy.revision > self._policy.revision:
            return False
        if policy.revision < self._policy.revision:
            raise ValueError("sandbox archive policy revision is stale")
        if not policy.equivalent(self._policy):
            raise ValueError("sandbox archive policy changed without a new revision")
        return True

    def _running_policy_locked(self) -> SandboxArchivePolicy:
        """The delivered policy; raises until there is one, and while not running."""
        self._require_running_locked()
        if self._policy is None:
            raise SandboxError("sandbox archive policy has not been delivered")
        return self._policy

    def _require_running_locked(self) -> None:
        if self._closed or not self._started:
            raise SandboxError("sandbox archive controller is not running")

    def status(self) -> dict[str, object]:
        """Return policy rollout and bounded counters, never destination identity."""
        with self._condition:
            policy = self._policy
            slot = self._current
        if slot is None:
            return {
                "configured": policy is not None,
                "enabled": False,
                "running": False,
                "applied_revision": None if policy is None else policy.revision,
            }
        return {
            **slot.service.status(),
            "configured": True,
            "enabled": True,
            "applied_revision": slot.policy.revision,
        }

    def probe_initial(
        self,
        backend: RetainedChatBackend,
        *,
        expected_container_id: str,
        preparation_id: str,
        marker_payload: bytes | None,
    ) -> dict[str, object]:
        """Probe using the immutable service revision acquired for this call.

        ``marker_payload`` is as for :meth:`capture_initial`.
        """
        slot, marker = self._acquire_initial_slot(
            backend, marker_payload, expected_container_id=expected_container_id
        )
        if slot is None:
            return {"enabled": False, "prepared": False, "stored": False}
        try:
            # A later never-settled job may recover the baseline an earlier activation created,
            # and must use that original identity throughout.
            effective_preparation_id = preparation_id if marker is None else marker.preparation_id
            return slot.service.probe_initial(
                backend,
                expected_container_id=expected_container_id,
                preparation_id=effective_preparation_id,
                marker_payload=marker_payload,
            )
        except ArchiveNoSpace as exc:
            self._report_no_space(backend.spec, expected_container_id, exc)
            raise
        finally:
            self._release(slot)

    def initial_off(self) -> dict[str, object] | None:
        """The answer of :meth:`capture_initial` without a marker while archives are off.

        ``None`` while they are on, and an error until a policy has been delivered.
        """
        with self._condition:
            self._running_policy_locked()
            return {"enabled": False, "stored": False} if self._current is None else None

    def capture_initial(
        self,
        backend: RetainedChatBackend,
        *,
        expected_container_id: str,
        preparation_id: str,
        base_sha: str,
        marker_payload: bytes | None,
    ) -> dict[str, object]:
        """Capture using the immutable service revision acquired for this call.

        ``marker_payload`` is the initial marker the supervisor read from this exact container under
        the barrier it still holds, or ``None``: nothing else writes one there.

        The answer is ``upload: pending`` once the bundle is durable in this host's hand-off spool,
        and ``upload: skipped`` for a workspace too large to archive, whose chat goes on without
        an initial archive.
        """
        slot, marker = self._acquire_initial_slot(
            backend, marker_payload, expected_container_id=expected_container_id
        )
        if slot is None:
            return {"enabled": False, "stored": False}
        try:
            if marker is not None:
                if marker.base_sha != base_sha:
                    raise SandboxError("initial archive marker does not match this preparation")
                return slot.service.probe_initial(
                    backend,
                    expected_container_id=expected_container_id,
                    preparation_id=marker.preparation_id,
                    marker_payload=marker_payload,
                )
            try:
                receipt = slot.service.capture_initial(
                    backend,
                    expected_container_id=expected_container_id,
                    preparation_id=preparation_id,
                    base_sha=base_sha,
                    marker_payload=marker_payload,
                )
            except (ArchiveExportTooLarge, ArchiveBuildTooSlow) as exc:
                # Only the build raises these, before anything is marked or stored. The person
                # waiting is not asked to try a slow build again.
                self._report_unarchived(
                    "initial_archive_too_large",
                    backend.spec.sandbox_id,
                    expected_container_id,
                    slot.policy.max_archive_bytes,
                )
                logger.warning(
                    "sandbox initial archive skipped: the workspace is too large to archive",
                    extra={
                        "event": "sandbox_initial_archive_skipped",
                        "sandbox_id": backend.spec.sandbox_id,
                        "generation": backend.spec.generation,
                        **_too_large_fields(slot.policy, exc),
                    },
                )
                return {"enabled": True, "stored": False, "upload": "skipped"}
        except ArchiveNoSpace as exc:
            self._report_no_space(backend.spec, expected_container_id, exc)
            raise
        finally:
            self._release(slot)
        if receipt.get("upload") == "pending":
            self._wake_initial_uploads()
        return receipt

    def prepare_final(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        members: tuple[SharedMemberManifest, ...] = (),
        *,
        start_seq: int | None = None,
    ) -> None:
        """Durably bind the next exact stop to the currently applied policy.

        The marker is written before Docker stop. A disabled policy is marked too: after a crash,
        that tells an intentionally unarchived stop from an earlier lifecycle's marker. The
        checkpoint of a run with a start fence is recorded as owed here, because the stop may wait
        long for its archive's turn, and only this manager knows the fence and the members.
        """
        self._prepare_final_marker(spec, inspection, stopped=False)
        capture = self._checkpoint_capture
        if capture is None or start_seq is None:
            return
        with self._condition:
            slot = self._final_pins.get(_lifecycle_key(spec, inspection))
        if slot is not None and slot.policy.checkpoints_enabled:
            capture.store.owe(spec, inspection, members, start_seq=start_seq)

    def record_run(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        members: tuple[SharedMemberManifest, ...],
        *,
        start_seq: int | None,
    ) -> bool | None:
        """Record the checkpoint a running container will owe, in case this manager is killed.

        ``None`` while checkpoints are off, which keeps nothing: they may be turned on during the
        run. ``False`` when the record could not be written.
        """
        if self._owed is None:
            return None
        with self._condition:
            policy = self._policy
        if policy is None or not policy.checkpoints_enabled:
            return None
        return self._owed.running(spec, inspection, members, start_seq)

    def prepare_markerless_final(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
    ) -> bool:
        """Fence a recovered markerless lifecycle so it can finish without upload.

        Its native history is unknown (a sandbox manager restart, a reboot, a stop that bypassed the
        broker), so it is never archived: a disabled policy gets the ordinary disabled marker, an
        enabled one an explicit ``skipped`` final. The policy lock is held through the durable
        write, so a concurrent enable cannot archive unknown history.

        A checkpoint is still taken if a manager recorded what this run holds. It is the stopped
        container itself, and so exactly what the chats would go on from here.

        ``False`` means no policy has been delivered yet, and the group must stay fenced.
        """
        with self._condition:
            self._require_running_locked()
            policy = self._policy
            if policy is None:
                return False
            if policy.enabled:
                self._write_skipped_final(
                    spec, inspection, policy, keeps_checkpoint=policy.checkpoints_enabled
                )
            else:
                self._prepare_final_marker(spec, inspection, stopped=not inspection.running)
            return True

    def prepare_start(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> None:
        """Arm a policy fence while stopped in case container start fail-stops."""
        self._prepare_final_marker(spec, inspection, stopped=True)

    def complete_start(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> None:
        """Clear the start fail-stop fence once the container is safely running."""
        # The checkpoint of the run before can no longer be taken, and its record is not of this run.
        # The next stop records its own.
        if self._owed is not None:
            self._owed.forget_due(spec.sandbox_id)
        # First, because closing a retired service is best effort: after the durable delete it could
        # turn this committed transition back into a start failure.
        self._release_final_pin(_lifecycle_key(spec, inspection))
        self._manager.markers.clear_final_archive_marker(
            spec,
            expected_container_id=inspection.container_id,
        )

    def invalidate_final(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> None:
        """Durably skip this lifecycle's archive when native history was not flushed."""
        with self._condition:
            policy = self._running_policy_locked()
        self._write_skipped_final(spec, inspection, policy)
        # A pin left by an earlier prepare must not upload this lifecycle.
        self._release_final_pin(_lifecycle_key(spec, inspection))

    def _write_skipped_final(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        policy: SandboxArchivePolicy,
        *,
        too_large: SandboxError | None = None,
        keeps_checkpoint: bool = False,
    ) -> None:
        """Record that this exact lifecycle finishes without a final archive.

        It gets no checkpoint either, unless ``keeps_checkpoint`` leaves one that is owed.
        """
        marker = replace(
            _FinalArchiveMarker.create(
                namespace=self._namespace,
                spec=spec,
                inspection=inspection,
                policy=policy,
            ),
            state="skipped",
        )
        writer = (
            self._manager.markers.write_final_archive_marker
            if inspection.running
            else self._manager.markers.write_stopped_final_archive_marker
        )
        writer(
            spec,
            marker.encode(),
            expected_container_id=inspection.container_id,
        )
        if self._owed is not None and not keeps_checkpoint:
            self._owed.settle(spec.sandbox_id)
        if too_large is not None:
            self._report_unarchived(
                "archive_too_large",
                spec.sandbox_id,
                inspection.container_id,
                policy.max_archive_bytes,
            )
        logger.warning(
            "sandbox final archive skipped: %s",
            "native history was not proven flushed"
            if too_large is None
            else "the workspace is too large to archive",
            extra={
                "event": "sandbox_final_archive_skipped",
                "sandbox_id": spec.sandbox_id,
                "generation": spec.generation,
                **(
                    {"reason": "history_not_flushed"}
                    if too_large is None
                    else _too_large_fields(policy, too_large)
                ),
            },
        )

    def _existing_final_marker(
        self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection, *, stopped: bool
    ) -> _FinalArchiveMarker | None:
        """This container's own final marker, not one a checkpoint carried into it."""
        reader = (
            self._manager.markers.read_stopped_final_archive_marker_optional
            if stopped
            else self._manager.markers.read_running_final_archive_marker
        )
        payload = reader(spec, expected_container_id=inspection.container_id)
        if payload is None:
            return None
        marker = _FinalArchiveMarker.decode(payload)
        if carried_by_checkpoint(marker, spec):
            return None
        self._require_own_marker(marker, spec, inspection)
        return marker

    def _require_own_marker(
        self,
        marker: _FinalArchiveMarker,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
    ) -> None:
        if not names_container(
            marker,
            namespace=self._namespace,
            spec=spec,
            container_id=inspection.container_id,
        ):
            raise SandboxError("final archive marker does not match the sandbox")

    def _prepare_final_marker(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        *,
        stopped: bool,
    ) -> None:
        """Pin the service of the policy that governs the next stop, then write its marker.

        The pin goes first, so a concurrent policy revision cannot close the service while the
        marker is being published.
        """
        key = _lifecycle_key(spec, inspection)
        existing = self._existing_final_marker(spec, inspection, stopped=stopped)
        added: _ServiceSlot | None = None
        with self._condition:
            policy = self._running_policy_locked()
            pinned = self._final_pins.get(key)
            if existing is not None:
                completed = existing.state in _COMPLETED_FINAL_STATES
                if completed and not stopped:
                    return
                if pinned is not None and pinned.policy != existing.policy:
                    raise SandboxError(
                        "final archive in-memory pin does not match its durable policy"
                    )
                if not completed:
                    # A pending marker is the durable revision fence: a replacement sandbox
                    # manager may hold a newer policy, but never overwrites it.
                    if existing.policy.enabled and pinned is None:
                        self._pin_locked(key, self._slot_for_policy_locked(existing.policy))
                    return
                # The completed marker closed the prior stopped lifecycle. Starting the container
                # again needs a fresh fence, so a start fail-stop cannot reuse that outcome.
                pinned = None
            if pinned is not None:
                policy = pinned.policy
            else:
                current = self._current
                if policy.enabled and (current is None or current.policy != policy):
                    raise SandboxError("sandbox archive service does not match current policy")
                self._unpin_locked(key)
                if policy.enabled and current is not None:
                    self._pin_locked(key, current)
                    added = current
            services_to_close = self._closable_locked()
            self._condition.notify_all()
        self._close_services(services_to_close)
        marker = _FinalArchiveMarker.create(
            namespace=self._namespace,
            spec=spec,
            inspection=inspection,
            policy=policy,
        )
        try:
            writer = (
                self._manager.markers.write_stopped_final_archive_marker
                if stopped
                else self._manager.markers.write_final_archive_marker
            )
            writer(
                spec,
                marker.encode(),
                expected_container_id=inspection.container_id,
            )
        except BaseException:
            if added is not None:
                self._release_final_pin(key, only=added)
            raise

    def _pin_locked(self, key: _LifecycleKey, slot: _ServiceSlot) -> None:
        self._final_pins[key] = slot
        slot.pins.add(key)

    def _unpin_locked(self, key: _LifecycleKey) -> None:
        self._final_receipts.pop(key, None)
        self._space_waits.finished(key[2])
        slot = self._final_pins.pop(key, None)
        if slot is not None:
            slot.pins.discard(key)

    def _release_final_pin(self, key: _LifecycleKey, *, only: _ServiceSlot | None = None) -> None:
        """Drop a lifecycle's pin, or only that of the slot ``only``."""
        with self._condition:
            if only is None or self._final_pins.get(key) is only:
                self._unpin_locked(key)
            services_to_close = self._closable_locked()
            self._condition.notify_all()
        self._close_services(services_to_close)

    def queue_final(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        members: tuple[SharedMemberManifest, ...],
        *,
        start_seq: int | None = None,
        checkpoint_later: bool = False,
    ) -> None:
        """Archive a clean stop, pinning failed retries to their original service.

        A stop too large to archive is recorded as skipped, which completes it.
        ``start_seq`` labels the run the stop ended; its checkpoint records it. After a restart it
        is ``None``, and the record of an owed checkpoint supplies it. ``checkpoint_later`` leaves
        the checkpoint to :meth:`retry_checkpoint`, which holds nobody up.
        """
        with self._space_waits.building(inspection.container_id):
            self._queue_final(
                spec, inspection, members, start_seq, checkpoint_later=checkpoint_later
            )

    def _queue_final(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        members: tuple[SharedMemberManifest, ...],
        start_seq: int | None,
        *,
        checkpoint_later: bool,
    ) -> None:
        key = _lifecycle_key(spec, inspection)
        slot = self._acquire_final_slot(spec, inspection, key)
        if slot is None:
            if self._owed is not None:
                self._owed.leave_to_retry(spec, inspection)
            return
        run: CheckpointedRun | None = None
        succeeded = False
        try:
            if slot.policy.checkpoints_enabled and self._owed is not None:
                run = self._owed.stopping(spec, inspection, members, start_seq)
            with self._condition:
                receipt = self._final_receipts.get(key)
            if receipt is None:
                try:
                    receipt = slot.service.queue_final(spec, inspection)
                except ArchiveNoSpace as exc:
                    self._report_no_space(
                        spec,
                        inspection.container_id,
                        exc,
                        incident=self._space_waits.failed(inspection.container_id, exc.free_bytes),
                    )
                    raise
                except (ArchiveExportTooLarge, ArchiveBuildTooSlow) as exc:
                    # A retry would export the same bytes again; one that ran out of time gets a
                    # few. A checkpoint has the same object limit, so none is taken either.
                    if isinstance(exc, ArchiveBuildTooSlow) and self._try_slow_final_again(
                        spec, inspection
                    ):
                        raise
                    self._write_skipped_final(spec, inspection, slot.policy, too_large=exc)
                    succeeded = True
                    return
                with self._condition:
                    self._final_receipts[key] = receipt
            uploaded_marker = _FinalArchiveMarker.create(
                namespace=self._namespace,
                spec=spec,
                inspection=inspection,
                policy=slot.policy,
            ).with_receipt(receipt)
            self._manager.markers.write_stopped_final_archive_marker(
                spec,
                uploaded_marker.encode(),
                expected_container_id=inspection.container_id,
            )
            if (
                run is not None
                and self._owed is not None
                and not self._owed.leave_to_retry(spec, inspection, run, wanted=checkpoint_later)
            ):
                self._capture_checkpoint(self._owed, slot, spec, inspection, run)
            succeeded = True
        finally:
            with self._condition:
                slot.active -= 1
                if succeeded:
                    self._unpin_locked(key)
                services_to_close = self._closable_locked()
                self._condition.notify_all()
            self._close_services(services_to_close)

    def _try_slow_final_again(
        self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection
    ) -> bool:
        """Count a build that ran out of time in the pending marker; ``False`` at the last one."""
        marker = self._existing_final_marker(spec, inspection, stopped=True)
        if marker is None or marker.state != "pending":
            raise SandboxError("final archive marker changed while its archive was built")
        builds = marker.slow_builds + 1
        if builds >= MAX_SLOW_FINAL_BUILDS:
            return False
        self._manager.markers.write_stopped_final_archive_marker(
            spec,
            replace(marker, slow_builds=builds).encode(),
            expected_container_id=inspection.container_id,
        )
        return True

    def finals_waiting_for_space(self, container_ids: Collection[str]) -> frozenset[str]:
        """Which of the host's stopped containers a reconciliation leaves alone for now.

        A stop that was asked for tries at once, and does not come here.
        """
        return self._space_waits.held(container_ids)

    def final_waits_for_space(self, container_id: str) -> bool:
        """Whether the disk had no room for this stopped container's final archive."""
        return self._space_waits.waiting(container_id)

    def _report_no_space(
        self,
        spec: ChatSandboxSpec,
        container_id: str,
        exc: ArchiveNoSpace,
        *,
        incident: bool = True,
    ) -> None:
        """Log a build the disk had no room for: the one line about it, whoever asked for it."""
        logger.warning(
            "sandbox archive not built: the disk has too little free space",
            extra={
                "event": "sandbox_archive_no_space",
                "sandbox_id": spec.sandbox_id,
                "generation": spec.generation,
                "room_bytes": exc.room_bytes,
            },
        )
        if incident:
            self._report_unarchived(
                "archive_no_space", spec.sandbox_id, container_id, exc.room_bytes
            )

    def _report_unarchived(
        self, kind: UnarchivedKind, sandbox_id: str, container_id: str, limit: int | None
    ) -> None:
        if self._on_unarchived is not None:
            self._on_unarchived(kind, sandbox_id, container_id, limit)

    def checkpoints_due(self) -> list[str]:
        """The sandboxes whose owed checkpoint :meth:`retry_checkpoint` is to take now."""
        return [] if self._owed is None else self._owed.due()

    def checkpoint_not_begun(
        self, spec: ChatSandboxSpec, container_id: str, error_type: str
    ) -> None:
        """Have a due checkpoint that could not be begun tried again later, or give it up."""
        if self._owed is not None:
            self._owed.not_begun(spec, container_id, error_type)

    def retry_checkpoint(
        self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection, retry: RunningRetry
    ) -> None:
        """Take the checkpoint a completed stop still owes: its manager ended, or a fault passed.

        One begun ``MAX_CHECKPOINT_RECOVERIES`` more times and not stored is given up. One that
        gave way does not count as begun.
        """
        if self._owed is None:
            return
        owed = self._owed.of(spec, inspection)
        if owed is None:
            if self._owed.unreadable(spec.sandbox_id):
                raise SandboxError("the record of the owed checkpoint cannot be read")
            self._owed.forget_due(spec.sandbox_id)
            return
        marker = self._existing_final_marker(spec, inspection, stopped=True)
        if (
            marker is None
            or marker.state not in _COMPLETED_FINAL_STATES
            or self._receipt_start_seq(spec, inspection) == owed.start_seq
        ):
            self._owed.settle(spec.sandbox_id, owed)
            return
        if owed.recoveries >= MAX_CHECKPOINT_RECOVERIES:
            self._owed.give_up(spec, inspection.container_id, "ManagerKilled", owed)
            return
        with self._condition:
            self._require_running_locked()
            slot = self._slot_for_policy_locked(marker.policy)
            slot.active += 1
        try:
            begun = self._owed.begin(spec, inspection, owed)
            if begun is None:
                return
            run = CheckpointedRun(begun.members, begun.start_seq)
            if not self._capture_checkpoint(
                self._owed, slot, spec, inspection, run, retry=retry, begun=begun
            ):
                self._owed.put_back(spec, inspection, begun, owed, stopped_midway=retry.abandoned)
        finally:
            self._release(slot)

    @staticmethod
    def _capture_checkpoint(
        debts: OwedCheckpoints,
        slot: _ServiceSlot,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        run: CheckpointedRun,
        *,
        retry: RunningRetry | None = None,
        begun: OwedCheckpoint | None = None,
    ) -> bool:
        """Checkpoint a clean stop whose final archive is already durable.

        Only an optimisation for moving the chat later: a failure is logged and the stop completes.
        After a fault that passes, the checkpoint stays owed and a retry takes it. ``begun`` is the
        record of the ``retry`` that takes it now. ``False`` when that one gave way: it was abandoned,
        or another capture had the host's slot.
        """
        try:
            receipt = slot.service.capture_checkpoint(
                spec, inspection, run.members, start_seq=run.start_seq, retry=retry
            )
        except Exception as exc:
            if retry is not None and (retry.abandoned or isinstance(exc, CaptureSlotTimeout)):
                return False
            debts.failed(spec, inspection, run, exc, slot.policy.max_archive_bytes, begun)
        else:
            logger.info(
                "sandbox checkpoint stored",
                extra={
                    "event": "sandbox_checkpoint_stored",
                    "sandbox_id": spec.sandbox_id,
                    "generation": spec.generation,
                    "size_bytes": receipt.size_bytes,
                    "new_layer_bytes": receipt.new_layer_bytes,
                    "durations_ms": receipt.durations_ms,
                },
            )
            debts.settle(spec.sandbox_id, begun)
        return True

    def _receipt_start_seq(
        self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection
    ) -> int | None:
        capture = self._checkpoint_capture
        return None if capture is None else capture.receipt_start_seq(spec, inspection)

    def checkpoint_start_seq(
        self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection
    ) -> int | None:
        """The start fence of this exact container's last run that has or owes a checkpoint."""
        owed = None if self._owed is None else self._owed.of(spec, inspection)
        return self._receipt_start_seq(spec, inspection) if owed is None else owed.start_seq

    def owes_only_checkpoint(
        self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection
    ) -> bool:
        """Whether a stopped container's final archive is stored, and its checkpoint is not yet."""
        if self._owed is None or inspection.running or not self._owed.waits(spec, inspection):
            return False
        marker = self._existing_final_marker(spec, inspection, stopped=True)
        return marker is not None and marker.state in _COMPLETED_FINAL_STATES

    def forget_sandbox(self, sandbox_id: str, *, before: int | None = None) -> None:
        """Drop what this host kept to upload for a sandbox whose container it removed.

        ``before`` limits this to generations older than the one that replaces them. The control
        plane signs no upload for a sandbox this host does not hold, so no retry could store it.
        """
        if self._owed is not None:
            self._owed.settle(sandbox_id)
        spool = self._initial_uploads
        if spool is None:
            return
        try:
            entries = spool.entries()
        except FileNotFoundError:
            return
        except OSError as exc:
            logger.warning(
                "initial archives of a removed sandbox could not be looked for",
                extra={
                    "event": "sandbox_initial_archive_handoff_unreadable",
                    "sandbox_id": sandbox_id,
                    "error_type": safe_archive_error_type(exc),
                },
            )
            return
        for entry in entries:
            try:
                marker = SandboxInitialArchiveMarker.decode(entry.marker)
            except SandboxError:
                continue
            if marker.sandbox_id != sandbox_id:
                continue
            if before is None or marker.generation < before:
                spool.remove(entry)
                logger.info(
                    "initial sandbox archive dropped with its sandbox",
                    extra={
                        "event": "sandbox_initial_archive_dropped",
                        "sandbox_id": sandbox_id,
                        "generation": marker.generation,
                    },
                )

    def restore_checkpoint(self, sandbox_id: str, restore: CheckpointRestore) -> str:
        """Load a moved group's checkpoint image with the currently applied policy."""
        with self._current_service(
            disabled="sandbox archives are disabled; a checkpoint cannot be restored"
        ) as slot:
            return slot.service.restore_checkpoint(sandbox_id, restore)

    @contextmanager
    def _current_service(self, *, disabled: str) -> Iterator[_ServiceSlot]:
        """Hold the current service for one call; raise ``disabled`` when there is none."""
        with self._condition:
            self._require_running_locked()
            slot = self._current
            if slot is None:
                raise SandboxError(disabled)
            slot.active += 1
        try:
            yield slot
        finally:
            self._release(slot)

    @contextmanager
    def _snapshot_service(self) -> Iterator[SandboxArchiveService]:
        """The current service, when it may store snapshots: they ride on checkpoints."""
        disabled = "sandbox checkpoints are disabled; snapshots are unavailable"
        with self._current_service(disabled=disabled) as slot:
            if not slot.policy.checkpoints_enabled:
                raise SandboxError(disabled)
            yield slot.service

    def capture_environment_snapshot(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        *,
        owner: str,
        snapshot_id: str,
    ) -> dict[str, Any]:
        """Save an environment run's stopped container as an installation snapshot."""
        with self._snapshot_service() as service:
            return service.capture_environment_snapshot(
                spec, inspection, owner=owner, snapshot_id=snapshot_id
            )

    def load_environment_snapshot(self, snapshot: EnvironmentSnapshotRef) -> str:
        """Load an installation snapshot's image with the currently applied policy."""
        with self._snapshot_service() as service:
            return service.load_environment_snapshot(snapshot)

    def delete_environment_snapshot(
        self, *, owner: str, snapshot_id: str, key: str, version_id: str | None
    ) -> None:
        """Delete a snapshot's stored object with the currently applied policy."""
        with self._snapshot_service() as service:
            service.delete_environment_snapshot(
                owner=owner, snapshot_id=snapshot_id, key=key, version_id=version_id
            )

    def remove_environment_snapshot_image(self, owner: str, snapshot_id: str) -> None:
        """Drop a snapshot's local image; no bucket access is needed."""
        if self._checkpoint_capture is not None:
            self._checkpoint_capture.remove_environment_image(owner, snapshot_id)

    def environment_snapshot_images(self) -> list[str]:
        """The snapshot ids of the local snapshot images; no bucket access is needed."""
        if self._checkpoint_capture is None:
            return []
        return self._checkpoint_capture.environment_images()

    def _acquire_final_slot(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        key: _LifecycleKey,
    ) -> _ServiceSlot | None:
        """Acquire an in-memory pin or reconstruct its exact persisted policy."""
        with self._condition:
            self._running_policy_locked()
            slot = self._final_pins.get(key)
            if slot is not None:
                slot.active += 1
                return slot

        # Recovery after a sandbox manager restart: only the root-owned marker may choose a policy,
        # never the current DB revision.
        marker = _FinalArchiveMarker.decode(
            self._manager.markers.read_final_archive_marker(
                spec,
                expected_container_id=inspection.container_id,
            )
        )
        self._require_own_marker(marker, spec, inspection)
        if not marker.policy.enabled or marker.state in _COMPLETED_FINAL_STATES:
            return None

        with self._condition:
            self._require_running_locked()
            slot = self._final_pins.get(key) or self._slot_for_policy_locked(marker.policy)
            self._pin_locked(key, slot)
            slot.active += 1
            return slot

    def _slot_for_policy_locked(self, policy: SandboxArchivePolicy) -> _ServiceSlot:
        """The slot serving ``policy``, or a retired one rebuilt for it from a marker."""
        slot = next(
            (candidate for candidate in self._all_slots_locked() if candidate.policy == policy),
            None,
        )
        if slot is None:
            service = self._service_factory(archive_destination(policy))
            try:
                service.start()
            except BaseException:
                self._close_services([service])
                raise
            slot = _ServiceSlot(policy, service)
            self._retired.add(slot)
        return slot

    def _acquire_initial_slot(
        self,
        backend: RetainedChatBackend,
        payload: bytes | None,
        *,
        expected_container_id: str,
    ) -> tuple[_ServiceSlot | None, SandboxInitialArchiveMarker | None]:
        """Resolve a prepared baseline before consulting the current policy.

        The root-owned marker is authoritative: recovery reconstructs its exact original service
        even after the policy was disabled or rotated.
        """
        marker = None if payload is None else SandboxInitialArchiveMarker.decode(payload)
        if marker is not None and carried_by_checkpoint(marker, backend.spec):
            marker = None
        if marker is not None and not names_container(
            marker,
            namespace=self._namespace,
            spec=backend.spec,
            container_id=expected_container_id,
        ):
            raise SandboxError("initial archive marker does not match this preparation")

        with self._condition:
            self._running_policy_locked()
            slot = self._current if marker is None else self._slot_for_policy_locked(marker.policy)
            if slot is not None:
                slot.active += 1
            return slot, marker

    def _release(self, slot: _ServiceSlot) -> None:
        with self._condition:
            slot.active -= 1
            services_to_close = self._closable_locked()
            self._condition.notify_all()
        self._close_services(services_to_close)

    @staticmethod
    def _close_services(services: Sequence[SandboxArchiveService]) -> None:
        """Close every retired client without changing committed lifecycle state."""
        for service in services:
            try:
                service.close()
            except Exception as exc:
                logger.error(
                    "retired sandbox archive service cleanup failed",
                    extra={
                        "event": "sandbox_archive_service_close_failed",
                        "error_type": safe_archive_error_type(exc),
                    },
                )

    def _all_slots_locked(self) -> list[_ServiceSlot]:
        slots = set(self._retired)
        if self._current is not None:
            slots.add(self._current)
        slots.update(self._final_pins.values())
        return list(slots)

    def _closable_locked(self) -> list[SandboxArchiveService]:
        closable = [slot for slot in self._retired if slot.active == 0 and not slot.pins]
        for slot in closable:
            self._retired.discard(slot)
        return [slot.service for slot in closable]


def _too_large_fields(policy: SandboxArchivePolicy, error: SandboxError) -> dict[str, object]:
    """The log fields that say which limit an archive exceeded."""
    return {
        "reason": "too_large",
        "detail": str(error),
        "max_archive_bytes": policy.max_archive_bytes,
    }


def _lifecycle_key(spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> _LifecycleKey:
    return (spec.sandbox_id, spec.generation, inspection.container_id)
