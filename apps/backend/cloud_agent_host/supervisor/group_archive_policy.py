"""What a shared group's lifecycle asks of the archive that keeps its history."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from cloud_agent_host.container.chat_sandbox_models import SandboxRestoreFailed

if TYPE_CHECKING:
    from collections.abc import Collection

    from cloud_agent_host.archive.sandbox_archive_runtime import SandboxArchiveController
    from cloud_agent_host.archive.sandbox_checkpoints import CheckpointRestore
    from cloud_agent_host.container.chat_sandbox import ChatSandboxInspection, ChatSandboxSpec
    from cloud_agent_host.supervisor.shared_session_state import SharedMemberManifest
    from cloud_agent_shared.environment_snapshots import EnvironmentSnapshotRef


class GroupArchivePolicy(Protocol):
    """The archive transitions that bracket one group's start and stop."""

    @property
    def archives_finals(self) -> bool:
        """Whether a clean stop is archived; without it stops release their bridge at once."""
        ...

    @property
    def restores_checkpoints(self) -> bool:
        """Whether a moved group can be recreated here from its checkpoint."""
        ...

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
    ) -> None:
        """Archive one clean stop; ``start_seq`` labels the run the stop ended."""
        ...

    def invalidate_final(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> bool:
        """Durably skip this lifecycle's archive; ``False`` when no skip can be recorded."""
        ...

    def markerless_final(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> bool:
        """Fence a recovered markerless lifecycle; ``True`` once a marker authorizes it."""
        ...

    def prepare_start(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> bool:
        """Arm the start fail-stop fence; ``True`` when one was armed and must be completed."""
        ...

    def started(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> None:
        """Clear the start fence once the container is safely running."""
        ...

    def restore_checkpoint(self, sandbox_id: str, restore: CheckpointRestore) -> str:
        """Load a moved group's checkpoint and name its local image."""
        ...

    def environment_snapshot(self, snapshot: EnvironmentSnapshotRef) -> str | None:
        """Load an installation snapshot's image; ``None`` when snapshots are not loaded here."""
        ...

    def checkpoint_seq(
        self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection
    ) -> int | None:
        """The start fence of this exact container's last run that has or owes a checkpoint."""
        ...

    def owes_checkpoint(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> bool:
        """Whether an earlier manager was killed before it took this container's checkpoint."""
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
class NullArchivePolicy:
    """No archive: stops release their bridge, and nothing is restored or fenced."""

    @property
    def archives_finals(self) -> bool:
        """No final archive."""
        return False

    @property
    def restores_checkpoints(self) -> bool:
        """No checkpoints to restore."""
        return False

    def prepare_final(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        members: tuple[SharedMemberManifest, ...],
        *,
        start_seq: int | None,
    ) -> None:
        """Nothing to bind."""

    def stopped(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        members: tuple[SharedMemberManifest, ...],
        *,
        start_seq: int | None,
    ) -> None:
        """Nothing to archive."""

    def invalidate_final(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> bool:
        """No skip can be recorded."""
        return False

    def markerless_final(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> bool:
        """No authority to fence a markerless lifecycle."""
        return False

    def prepare_start(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> bool:
        """No start fence to arm."""
        return False

    def started(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> None:
        """No start fence to clear."""

    def restore_checkpoint(self, sandbox_id: str, restore: CheckpointRestore) -> str:
        """Refuse: nothing here can restore a checkpoint."""
        raise SandboxRestoreFailed("this sandbox manager cannot restore checkpoints")

    def environment_snapshot(self, snapshot: EnvironmentSnapshotRef) -> str | None:
        """Snapshots are not loaded here."""
        return None

    def checkpoint_seq(
        self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection
    ) -> int | None:
        """No checkpoint is kept here."""
        return None

    def owes_checkpoint(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> bool:
        """No checkpoint is taken here."""
        return False

    def finals_waiting_for_space(self, container_ids: Collection[str]) -> frozenset[str]:
        """No final needs space."""
        return frozenset()

    def final_waits_for_space(self, container_id: str) -> bool:
        """No final needs space."""
        return False

    def forget(self, sandbox_id: str, *, before: int | None = None) -> None:
        """Nothing is kept."""


@dataclass(frozen=True)
class ControllerArchivePolicy:
    """The dynamic archive controller, which owns every marker transition and checkpoint."""

    controller: SandboxArchiveController

    @property
    def archives_finals(self) -> bool:
        """Clean stops are archived."""
        return True

    @property
    def restores_checkpoints(self) -> bool:
        """The controller restores with its current policy."""
        return True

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
    ) -> None:
        """Archive the clean stop, and checkpoint it under ``start_seq``."""
        self.controller.queue_final(spec, inspection, members, start_seq=start_seq)

    def invalidate_final(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> bool:
        """Write the skipped-final marker."""
        self.controller.invalidate_final(spec, inspection)
        return True

    def markerless_final(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> bool:
        """Let the controller fence the markerless lifecycle."""
        return self.controller.prepare_markerless_final(spec, inspection)

    def prepare_start(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> bool:
        """Write the start fail-stop fence."""
        self.controller.prepare_start(spec, inspection)
        return True

    def started(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> None:
        """Clear the start fail-stop fence."""
        self.controller.complete_start(spec, inspection)

    def restore_checkpoint(self, sandbox_id: str, restore: CheckpointRestore) -> str:
        """Load the checkpoint image with the current policy."""
        return self.controller.restore_checkpoint(sandbox_id, restore)

    def environment_snapshot(self, snapshot: EnvironmentSnapshotRef) -> str | None:
        """Load the snapshot image with the current policy."""
        return self.controller.load_environment_snapshot(snapshot)

    def checkpoint_seq(
        self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection
    ) -> int | None:
        """Read the controller's checkpoint receipts and what is still owed."""
        return self.controller.checkpoint_start_seq(spec, inspection)

    def owes_checkpoint(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> bool:
        """Read the controller's record of what is still owed."""
        return self.controller.owes_checkpoint(spec, inspection)

    def finals_waiting_for_space(self, container_ids: Collection[str]) -> frozenset[str]:
        """Read, and give the next turn to one of, the finals the controller found no room for."""
        return self.controller.finals_waiting_for_space(container_ids)

    def final_waits_for_space(self, container_id: str) -> bool:
        """Read it from the finals the controller found no room for."""
        return self.controller.final_waits_for_space(container_id)

    def forget(self, sandbox_id: str, *, before: int | None = None) -> None:
        """Drop the controller's owed checkpoint and waiting initial archives."""
        self.controller.forget_sandbox(sandbox_id, before=before)
