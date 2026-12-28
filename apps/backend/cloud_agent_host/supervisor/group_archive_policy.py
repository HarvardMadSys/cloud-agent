"""What a shared group's lifecycle asks of the archive that keeps its history."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Collection

    from cloud_agent_host.archive.running_retry import RunningRetry
    from cloud_agent_host.archive.sandbox_archive_runtime import SandboxArchiveController
    from cloud_agent_host.archive.sandbox_checkpoints import CheckpointRestore
    from cloud_agent_host.container.chat_sandbox import ChatSandboxInspection, ChatSandboxSpec
    from cloud_agent_host.supervisor.shared_session_state import SharedMemberManifest
    from cloud_agent_shared.environment_snapshots import EnvironmentSnapshotRef


class GroupArchivePolicy(Protocol):
    """The archive transitions that bracket one group's start and stop."""

    def prepare_final(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        members: tuple[SharedMemberManifest, ...],
        *,
        start_seq: int | None,
    ) -> None:
        """Durably bind the next exact stop to the current policy, before Docker stop.

        ``members`` and ``start_seq`` are what :meth:`stopped` will be given.
        """
        ...

    def stopped(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        members: tuple[SharedMemberManifest, ...],
        *,
        start_seq: int | None,
        checkpoint_later: bool,
    ) -> None:
        """Archive one clean stop; ``start_seq`` labels the run the stop ended.

        ``checkpoint_later`` leaves its checkpoint to :meth:`retry_checkpoint`.
        """
        ...

    def record_run(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        members: tuple[SharedMemberManifest, ...],
        *,
        start_seq: int | None,
    ) -> bool | None:
        """Keep what a checkpoint of this running container covers, for a manager that takes over.

        ``False`` when it could not be written, ``None`` while no checkpoints are taken. Both are
        asked again.
        """
        ...

    def invalidate_final(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> None:
        """Durably skip this lifecycle's archive."""
        ...

    def markerless_final(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> bool:
        """Fence a recovered markerless lifecycle; ``True`` once a marker authorizes it."""
        ...

    def prepare_start(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> None:
        """Arm the start fail-stop fence, which :meth:`started` clears."""
        ...

    def started(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> None:
        """Clear the start fence once the container is safely running."""
        ...

    def restore_checkpoint(self, sandbox_id: str, restore: CheckpointRestore) -> str:
        """Load a moved group's checkpoint and name its local image."""
        ...

    def environment_snapshot(self, snapshot: EnvironmentSnapshotRef) -> str:
        """Load an installation snapshot and name its local image."""
        ...

    def checkpoint_seq(
        self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection
    ) -> int | None:
        """The start fence of this exact container's last run that has or owes a checkpoint."""
        ...

    def owes_only_checkpoint(
        self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection
    ) -> bool:
        """Whether a stopped container's final archive is stored, and its checkpoint is not yet."""
        ...

    def checkpoints_due(self) -> list[str]:
        """The sandboxes whose owed checkpoint :meth:`retry_checkpoint` is to take now."""
        ...

    def retry_checkpoint(
        self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection, retry: RunningRetry
    ) -> None:
        """Take what a stopped container still owes, until ``retry`` is told to stop."""
        ...

    def checkpoint_not_begun(
        self, spec: ChatSandboxSpec, container_id: str, error_type: str
    ) -> None:
        """Have a due checkpoint that could not be begun tried again later, or give it up."""
        ...

    def finals_waiting_for_space(self, container_ids: Collection[str]) -> frozenset[str]:
        """Which of the host's containers a reconciliation leaves alone until the disk has room.

        Asked once for each reconciliation, with every container of the host.
        """
        ...

    def final_waits_for_space(self, container_id: str) -> bool:
        """Whether this container's final archive waits until the disk has room."""
        ...

    def forget(self, sandbox_id: str, *, before: int | None = None) -> None:
        """Drop what is kept for a sandbox whose container, older than ``before``, is gone."""
        ...


@dataclass(frozen=True)
class ControllerArchivePolicy:
    """The dynamic archive controller, which owns every marker transition and checkpoint."""

    controller: SandboxArchiveController

    def prepare_final(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        members: tuple[SharedMemberManifest, ...],
        *,
        start_seq: int | None,
    ) -> None:
        """Write the pre-stop policy marker, and what the stop's checkpoint has to cover."""
        self.controller.prepare_final(spec, inspection, members, start_seq=start_seq)

    def stopped(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        members: tuple[SharedMemberManifest, ...],
        *,
        start_seq: int | None,
        checkpoint_later: bool,
    ) -> None:
        """Archive the clean stop, and checkpoint it under ``start_seq``."""
        self.controller.queue_final(
            spec, inspection, members, start_seq=start_seq, checkpoint_later=checkpoint_later
        )

    def record_run(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        members: tuple[SharedMemberManifest, ...],
        *,
        start_seq: int | None,
    ) -> bool | None:
        """Have the controller record it as the checkpoint this run will owe."""
        return self.controller.record_run(spec, inspection, members, start_seq=start_seq)

    def invalidate_final(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> None:
        """Write the skipped-final marker."""
        self.controller.invalidate_final(spec, inspection)

    def markerless_final(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> bool:
        """Let the controller fence the markerless lifecycle."""
        return self.controller.prepare_markerless_final(spec, inspection)

    def prepare_start(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> None:
        """Write the start fail-stop fence."""
        self.controller.prepare_start(spec, inspection)

    def started(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> None:
        """Clear the start fail-stop fence."""
        self.controller.complete_start(spec, inspection)

    def restore_checkpoint(self, sandbox_id: str, restore: CheckpointRestore) -> str:
        """Load the checkpoint image with the current policy."""
        return self.controller.restore_checkpoint(sandbox_id, restore)

    def environment_snapshot(self, snapshot: EnvironmentSnapshotRef) -> str:
        """Load the snapshot image with the current policy."""
        return self.controller.load_environment_snapshot(snapshot)

    def checkpoint_seq(
        self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection
    ) -> int | None:
        """Read the controller's checkpoint receipts and what is still owed."""
        return self.controller.checkpoint_start_seq(spec, inspection)

    def owes_only_checkpoint(
        self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection
    ) -> bool:
        """Read the controller's record of what is still owed, and the final's marker."""
        return self.controller.owes_only_checkpoint(spec, inspection)

    def checkpoints_due(self) -> list[str]:
        """Read them from the controller's record of what is still owed."""
        return self.controller.checkpoints_due()

    def retry_checkpoint(
        self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection, retry: RunningRetry
    ) -> None:
        """Let the controller take it with the policy its stop was bound to."""
        self.controller.retry_checkpoint(spec, inspection, retry)

    def checkpoint_not_begun(
        self, spec: ChatSandboxSpec, container_id: str, error_type: str
    ) -> None:
        """Have the controller count it."""
        self.controller.checkpoint_not_begun(spec, container_id, error_type)

    def finals_waiting_for_space(self, container_ids: Collection[str]) -> frozenset[str]:
        """Read, and give the next turn to one of, the finals the controller found no room for."""
        return self.controller.finals_waiting_for_space(container_ids)

    def final_waits_for_space(self, container_id: str) -> bool:
        """Read it from the finals the controller found no room for."""
        return self.controller.final_waits_for_space(container_id)

    def forget(self, sandbox_id: str, *, before: int | None = None) -> None:
        """Drop the controller's owed checkpoint and waiting initial archives."""
        self.controller.forget_sandbox(sandbox_id, before=before)
