"""Live, revision-fenced sandbox archive policy inside the sandbox manager.

The supervisor binds this controller once; each new policy revision swaps the immutable S3 service
behind it. A capture or a load in flight keeps the service it began with.

A stop owes a checkpoint. It is on record before Docker stops the container, so a manager that takes
over after a kill can still take it, and a stopped container without a record gets none.
"""

from __future__ import annotations

import logging
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from cloud_agent_host.archive.checkpoint_retries import MAX_CHECKPOINT_RECOVERIES
from cloud_agent_host.archive.owed_checkpoints import CheckpointedRun, OwedCheckpoints
from cloud_agent_host.archive.sandbox_archive_s3 import (
    SandboxArchiveS3Uploader,
    archive_destination,
)
from cloud_agent_host.archive.sandbox_archives import (
    DEFAULT_ARCHIVE_SPOOL_BUDGET_BYTES,
    CaptureSlotTimeout,
    SandboxArchiveService,
    safe_archive_error_type,
    scratch_disk,
)
from cloud_agent_host.archive.sandbox_capture_gate import CaptureGate
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicy

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping, Sequence

    from cloud_agent_host.archive.running_retry import RunningRetry
    from cloud_agent_host.archive.sandbox_archive_s3 import S3ArchiveClient
    from cloud_agent_host.archive.sandbox_checkpoint_store import OwedCheckpoint
    from cloud_agent_host.archive.sandbox_checkpoints import (
        CheckpointRestore,
        SandboxCheckpointCapture,
    )
    from cloud_agent_host.container.chat_sandbox import (
        ChatSandboxInspection,
        ChatSandboxManager,
        ChatSandboxSpec,
    )
    from cloud_agent_host.member_manifest import SharedMemberManifest
    from cloud_agent_shared.environment_snapshots import EnvironmentSnapshotRef
    from cloud_agent_shared.sandbox_incidents import UnarchivedKind


@dataclass(eq=False)
class _ServiceSlot:
    """One immutable service, and the calls that still use it."""

    policy: SandboxArchivePolicy
    service: SandboxArchiveService
    active: int = 0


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
        on_unarchived: Callable[[UnarchivedKind, str, str, int | None], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Store through ``s3_client``, shared by every policy's service and closed last.

        ``on_unarchived`` hears why a checkpoint was not stored, with the sandbox id, the container
        id and the bytes that were allowed or that the disk had room for.
        """
        self._manager = manager
        self._namespace = namespace
        self._s3_client = s3_client
        self._checkpoint_capture = checkpoint_capture
        self._on_unarchived = on_unarchived
        self._owed = (
            None
            if checkpoint_capture is None
            else OwedCheckpoints(
                checkpoint_capture.store, on_given_up=self._report_unarchived, clock=clock
            )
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
        self._started = False
        self._closed = False

    def _new_service(self, policy: SandboxArchivePolicy) -> SandboxArchiveService:
        return SandboxArchiveService(
            self._manager,
            uploader=SandboxArchiveS3Uploader(policy, client=self._s3_client),
            capture_slots=self._capture_slots,
            checkpoint_capture=self._checkpoint_capture,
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

    def leave_checkpoints(self) -> None:
        """Begin no more checkpoints of stops: this manager ends, and the next one takes them.

        Its records say what is owed. A stop without such a record still gets its checkpoint here,
        and one that has begun is finished.
        """
        if self._owed is not None:
            self._owed.leave()

    def close(self) -> None:
        """Stop policy changes after lifecycle callers have drained.

        The S3 client closes after every service that used it.
        """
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

    def owe_checkpoint(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        members: tuple[SharedMemberManifest, ...],
        *,
        start_seq: int | None,
    ) -> None:
        """Record before Docker stops a container what the checkpoint of that stop covers.

        Only this manager knows the run's start fence and its members, and it may be killed before
        the checkpoint is taken. A run without a start fence owes nothing that could be used.
        """
        if self._owed is None or start_seq is None:
            return
        with self._condition:
            policy = self._policy
        if policy is None or policy.checkpoints_enabled:
            self._owed.stopping(spec, inspection, members, start_seq)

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

    def _report_unarchived(
        self, kind: UnarchivedKind, sandbox_id: str, container_id: str, limit: int | None
    ) -> None:
        if self._on_unarchived is not None:
            self._on_unarchived(kind, sandbox_id, container_id, limit)

    def drop_checkpoint(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> None:
        """Take no checkpoint of the run that ends now: a chat's own history was not flushed."""
        if self._owed is not None:
            self._owed.unusable(spec, inspection)

    def started(self, sandbox_id: str) -> None:
        """Try the checkpoint of the run before no more: its container has started again."""
        if self._owed is not None:
            self._owed.forget_due(sandbox_id)

    def take_checkpoint(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        members: tuple[SharedMemberManifest, ...],
        *,
        start_seq: int | None,
        later: bool = False,
    ) -> None:
        """Checkpoint a clean stop, or leave that to :meth:`retry_checkpoint`.

        ``start_seq`` labels the run the stop ended; its checkpoint records it. ``later`` leaves the
        checkpoint to a retry, which holds nobody up. Nothing here fails the stop.
        """
        debts = self._owed
        if debts is None:
            return
        with self._condition:
            policy = self._policy
            slot = self._checkpoint_slot_locked() if self._started else None
        if slot is None:
            if policy is None or policy.checkpoints_enabled:
                debts.leave_to_retry(spec, inspection)
            else:
                debts.settle(spec.sandbox_id)
            return
        try:
            run = debts.stopping(spec, inspection, members, start_seq)
            if not debts.leave_to_retry(spec, inspection, run, wanted=later):
                self._capture_checkpoint(debts, slot, spec, inspection, run)
        finally:
            self._release(slot)

    def leave_checkpoint(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> None:
        """Leave to a retry what is on record of a container that this manager found stopped.

        Without a record nothing says which run the container's state is of, so it gets none.
        """
        if self._owed is not None:
            self._owed.leave_to_retry(spec, inspection)

    def _checkpoint_slot_locked(self) -> _ServiceSlot | None:
        """The current service, held for the caller, while the policy has checkpoints taken."""
        slot = self._current
        if slot is None or not slot.policy.checkpoints_enabled:
            return None
        slot.active += 1
        return slot

    def checkpoints_due(self) -> list[str]:
        """The sandboxes whose owed checkpoint :meth:`retry_checkpoint` is to take now.

        None before the policy is delivered, which says whether any is taken.
        """
        return self._owed.due() if self._owed is not None and self.configured else []

    def checkpoint_not_begun(
        self, spec: ChatSandboxSpec, container_id: str, error_type: str
    ) -> None:
        """Have a due checkpoint that could not be begun tried again later, or give it up."""
        if self._owed is not None:
            self._owed.not_begun(spec, container_id, error_type)

    def retry_checkpoint(
        self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection, retry: RunningRetry
    ) -> None:
        """Take the checkpoint a stop still owes: its manager ended, or a fault passed.

        One begun ``MAX_CHECKPOINT_RECOVERIES`` more times and not stored is given up. One that
        gave way does not count as begun. With checkpoints turned off since, it is owed no more.
        """
        if self._owed is None:
            return
        owed = self._owed.of(spec, inspection)
        if owed is None:
            if self._owed.unreadable(spec.sandbox_id):
                raise SandboxError("the record of the owed checkpoint cannot be read")
            self._owed.forget_due(spec.sandbox_id)
            return
        if self._receipt_start_seq(spec, inspection) == owed.start_seq:
            self._owed.settle(spec.sandbox_id, owed)
            return
        if owed.recoveries >= MAX_CHECKPOINT_RECOVERIES:
            self._owed.give_up(spec, inspection.container_id, "ManagerKilled", owed)
            return
        with self._condition:
            self._require_running_locked()
            slot = self._checkpoint_slot_locked()
        if slot is None:
            self._owed.settle(spec.sandbox_id, owed)
            return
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
        """Checkpoint a cleanly stopped container.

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

    def forget_sandbox(self, sandbox_id: str) -> None:
        """Drop what this host kept to upload for a sandbox whose container it removed.

        The control plane signs no upload for a sandbox this host does not hold, so no retry could
        store it.
        """
        if self._owed is not None:
            self._owed.settle(sandbox_id)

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
        return list(slots)

    def _closable_locked(self) -> list[SandboxArchiveService]:
        closable = [slot for slot in self._retired if slot.active == 0]
        for slot in closable:
            self._retired.discard(slot)
        return [slot.service for slot in closable]
