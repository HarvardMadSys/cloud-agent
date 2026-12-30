"""What a shared group's lifecycle asks of the archive that keeps its history."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from cloud_agent_host.archive.running_retry import RunningRetry
    from cloud_agent_host.archive.sandbox_archive_runtime import SandboxArchiveController
    from cloud_agent_host.archive.sandbox_checkpoints import CheckpointRestore
    from cloud_agent_host.container.chat_sandbox import ChatSandboxInspection, ChatSandboxSpec
    from cloud_agent_host.member_manifest import SharedMemberManifest
    from cloud_agent_shared.environment_snapshots import EnvironmentSnapshotRef


class GroupArchivePolicy(Protocol):
    """The checkpoint of each stop, and what a group is created from."""

    def owe_checkpoint(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        members: tuple[SharedMemberManifest, ...],
        *,
        start_seq: int | None,
    ) -> None:
        """Record before Docker stops the container what the checkpoint of this stop covers.

        ``members`` and ``start_seq`` are what :meth:`take_checkpoint` will be given.
        """
        ...

    def take_checkpoint(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        members: tuple[SharedMemberManifest, ...],
        *,
        start_seq: int | None,
        later: bool,
    ) -> None:
        """Checkpoint one clean stop; ``start_seq`` labels the run it ended. It never fails a stop.

        ``later`` leaves the checkpoint to :meth:`retry_checkpoint`.
        """
        ...

    def leave_checkpoint(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> None:
        """Leave to a retry what is on record of a container this manager found stopped."""
        ...

    def drop_checkpoint(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> None:
        """Take no checkpoint of the run that ends now."""
        ...

    def started(self, sandbox_id: str) -> None:
        """Try the checkpoint of an earlier run no more: the container has started again."""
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

    def forget(self, sandbox_id: str) -> None:
        """Drop what is kept for a sandbox whose container is gone."""
        ...


@dataclass(frozen=True)
class ControllerArchivePolicy:
    """The dynamic archive controller, which owns every checkpoint."""

    controller: SandboxArchiveController

    def owe_checkpoint(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        members: tuple[SharedMemberManifest, ...],
        *,
        start_seq: int | None,
    ) -> None:
        """Have the controller record it."""
        self.controller.owe_checkpoint(spec, inspection, members, start_seq=start_seq)

    def take_checkpoint(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        members: tuple[SharedMemberManifest, ...],
        *,
        start_seq: int | None,
        later: bool,
    ) -> None:
        """Let the controller take it with the current policy."""
        self.controller.take_checkpoint(spec, inspection, members, start_seq=start_seq, later=later)

    def leave_checkpoint(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> None:
        """Read the controller's record of what is still owed."""
        self.controller.leave_checkpoint(spec, inspection)

    def drop_checkpoint(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> None:
        """Drop the controller's record."""
        self.controller.drop_checkpoint(spec, inspection)

    def started(self, sandbox_id: str) -> None:
        """Forget when the controller was to try it again."""
        self.controller.started(sandbox_id)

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

    def checkpoints_due(self) -> list[str]:
        """Read them from the controller's record of what is still owed."""
        return self.controller.checkpoints_due()

    def retry_checkpoint(
        self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection, retry: RunningRetry
    ) -> None:
        """Let the controller take it with the current policy."""
        self.controller.retry_checkpoint(spec, inspection, retry)

    def checkpoint_not_begun(
        self, spec: ChatSandboxSpec, container_id: str, error_type: str
    ) -> None:
        """Have the controller count it."""
        self.controller.checkpoint_not_begun(spec, container_id, error_type)

    def forget(self, sandbox_id: str) -> None:
        """Drop the controller's owed checkpoint."""
        self.controller.forget_sandbox(sandbox_id)
