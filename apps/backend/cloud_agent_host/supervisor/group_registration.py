"""Install the control plane's manifest: create, adopt or restore a group, then its members.

A registration that creates or adopts a container does it without the metadata
lock; the sandbox is listed in :attr:`SharedSessionState.creating` meanwhile,
so only registrations of that sandbox wait for it.
"""

from __future__ import annotations

import contextlib
import logging
import time
from dataclasses import replace
from typing import TYPE_CHECKING

from cloud_agent_host.action_receipts import ActionReceipts
from cloud_agent_host.archive.sandbox_checkpoints import (
    CheckpointArchiveInvalid,
    CheckpointHasNoRoom,
    CheckpointNotLoaded,
    CheckpointRestore,
)
from cloud_agent_host.archive.sandbox_deletion_fence import prove_admin_deletion_target_absent
from cloud_agent_host.container.chat_sandbox import (
    ChatSandboxInspection,
    ChatSandboxSpec,
    RetainedChatLost,
    SandboxActionFacts,
)
from cloud_agent_host.container.chat_sandbox_models import SandboxRestoreFailed
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.session_lifecycle import (
    SessionBusy,
    SessionLeaseLost,
    conflict_deadline,
)
from cloud_agent_host.supervisor.group_lifecycle import Blocker, Operation
from cloud_agent_host.supervisor.shared_session_state import (
    SharedSessionDescriptor,
    SharedSessionState,
    _Group,
    _Member,
)

if TYPE_CHECKING:
    import builtins
    from collections.abc import Callable, Iterator

    from cloud_agent_host.member_manifest import SharedMemberManifest
    from cloud_agent_shared.environment_snapshots import EnvironmentSnapshotRef
    from cloud_agent_shared.operation_profiling import (
        StageObserver,
    )
    from cloud_agent_shared.sandbox_manager_wire import ResidentState

logger = logging.getLogger("cloud_agent_host.shared_session_supervisor")

_OLDER_GENERATION_IN_USE = "an older generation of this shared sandbox is still in use"


class GroupRegistration:
    """Register groups and their members from the control plane's manifests."""

    def __init__(self, state: SharedSessionState) -> None:
        self._state = state
        self._manager = state.manager
        self._archive = state.archive
        self._deleted: Callable[[str, int], bool] = lambda _sandbox_id, _generation: False

    def refuse_deleted(self, deleted: Callable[[str, int], bool]) -> None:
        """Never create the container of a sandbox and generation ``deleted`` says yes to."""
        self._deleted = deleted

    def register_manifest(
        self,
        spec: ChatSandboxSpec,
        members: builtins.list[SharedMemberManifest],
        *,
        expected_container_id: str | None = None,
        facts: SandboxActionFacts | None = None,
        observer: StageObserver | None = None,
        restore: CheckpointRestore | None = None,
        environment_snapshot: EnvironmentSnapshotRef | None = None,
        wait_until: float | None = None,
    ) -> builtins.list[SharedSessionDescriptor]:
        """Install the control plane's authoritative member aliases.

        A moved group (one the control plane rehomed under a later generation) is
        created only from ``restore``, its checkpoint, and never empty. A sandbox whose
        deletion found no container here gets none of that generation any more. A creation or
        lifecycle check in progress is waited for until ``wait_until``.
        """
        slots = self._validated_slots(spec, members)
        for member, slot_id in zip(members, slots, strict=True):
            if member.thread_id == spec.thread_id:
                # A container made here, a restored one too, tells a restarted host.
                spec = replace(spec, origin_slot_id=slot_id)
        with self._state.lock:
            deadline = conflict_deadline(wait_until)
            group = self._current_group_locked(spec, deadline)
            if group is not None:
                while group.life.check is not None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise SessionBusy("shared sandbox lifecycle check is in progress")
                    self._state.condition.wait(timeout=min(remaining, 0.5))
                    if self._state.groups.get(spec.sandbox_id) is not group:
                        raise SessionLeaseLost(
                            "shared sandbox lifecycle changed during manifest admission"
                        )
                return self._install_manifest_locked(
                    group,
                    spec,
                    members,
                    slots,
                    expected_container_id=expected_container_id,
                )
            # Read under the lock, after any creation or deletion of this sandbox has ended.
            if self._deleted(spec.sandbox_id, spec.generation):
                raise RetainedChatLost("this shared sandbox was deleted")
            if not expected_container_id and restore is None and spec.generation > 1:
                raise SandboxError(
                    "a moved shared sandbox can only be recreated from its checkpoint"
                )
            self._state.creating.add(spec.sandbox_id)
        # This can take minutes, so only registrations of this sandbox wait for it.
        try:
            created, snapshot_failure = self._create_group_container(
                spec,
                expected_container_id=expected_container_id,
                restore=restore,
                environment_snapshot=environment_snapshot,
                facts=facts,
                observer=observer,
            )
        except BaseException:
            with self._state.lock:
                self._state.creating.discard(spec.sandbox_id)
                self._state.condition.notify_all()
            raise
        with self._state.lock:
            self._state.creating.discard(spec.sandbox_id)
            self._state.condition.notify_all()
            group = self._state.groups.get(spec.sandbox_id)
            if group is None:
                group = _Group(
                    spec=spec,
                    inspection=created,
                    life=self._state.new_lifecycle(
                        sealed_seq=self._archive.checkpoint_seq(spec, created)
                    ),
                    environment_snapshot_failure=snapshot_failure,
                )
                self._state.groups[spec.sandbox_id] = group
            return self._install_manifest_locked(
                group,
                spec,
                members,
                slots,
                expected_container_id=expected_container_id,
            )

    @staticmethod
    def _validated_slots(
        spec: ChatSandboxSpec, members: builtins.list[SharedMemberManifest]
    ) -> builtins.list[int]:
        """Each manifest member's resident slot, refusing an invalid manifest."""
        if not members:
            raise ValueError("a shared sandbox manifest cannot be empty")
        slots: builtins.list[int] = []
        for manifest in members:
            if manifest.resident_slot_id is None:
                raise ValueError("every ready shared member needs a resident slot")
            if not 0 <= manifest.resident_slot_id < spec.resident_slot_capacity:
                raise ValueError("member resident slot is outside sandbox capacity")
            if manifest.resident_slot_id in slots:
                raise ValueError("two shared members cannot own one resident slot")
            slots.append(manifest.resident_slot_id)
        return slots

    def _create_group_container(
        self,
        spec: ChatSandboxSpec,
        *,
        expected_container_id: str | None,
        restore: CheckpointRestore | None,
        environment_snapshot: EnvironmentSnapshotRef | None,
        facts: SandboxActionFacts | None,
        observer: StageObserver | None,
    ) -> tuple[ChatSandboxInspection, str | None]:
        """Adopt, restore or create the group's container, and why a snapshot went unused."""
        if expected_container_id:
            return self._manager.require_existing(spec, container_id=expected_container_id), None
        if restore is not None:
            return self._restore_group(spec, restore, facts=facts, observer=observer), None
        if environment_snapshot is not None:
            return self._create_from_snapshot(
                spec, environment_snapshot, facts=facts, observer=observer
            )
        with self._manager.network.prepared_beside(spec, observer=observer):
            return self._manager.create(spec, facts=facts, observer=observer), None

    def _restore_group(
        self,
        spec: ChatSandboxSpec,
        restore: CheckpointRestore,
        *,
        facts: SandboxActionFacts | None,
        observer: StageObserver | None,
    ) -> ChatSandboxInspection:
        """Recreate a moved group's container from its checkpoint, stopped.

        Any failure is a :class:`SandboxRestoreFailed`, which hands the turn back
        rather than marking the chat lost: the checkpoint is unchanged. The image
        this restore loaded is removed, since any host may claim the next try.

        An older generation's container here may hold the only good copy of the
        files, so it stays until the checkpoint is loaded, or was checked and has
        no room in Docker beside it.
        """
        valid: bool | None = None
        loaded = False
        try:
            image = self._load_checkpoint(spec, restore)
            valid = loaded = True
            self._remove_superseded(spec, restore)
            with self._manager.network.prepared_beside(spec, observer=observer):
                return self._manager.create(
                    spec,
                    image=image,
                    checkpoint_id=restore.checkpoint_id,
                    facts=facts,
                    observer=observer,
                )
        except SandboxRestoreFailed:
            raise
        except Exception as exc:
            logger.warning(
                "sandbox checkpoint restore failed",
                extra={
                    "event": "sandbox_restore_failed",
                    "sandbox_id": spec.sandbox_id,
                    "generation": spec.generation,
                    "checkpoint_id": restore.checkpoint_id,
                    "error_type": type(exc).__name__,
                },
            )
            if isinstance(exc, (CheckpointArchiveInvalid, CheckpointNotLoaded)):
                valid = isinstance(exc, CheckpointNotLoaded)
            if loaded:
                with contextlib.suppress(Exception):
                    self._manager.remove_superseded(spec)
            with contextlib.suppress(Exception):
                self._manager.remove_checkpoint_image(spec, restore.checkpoint_id)
            raise SandboxRestoreFailed(
                f"sandbox checkpoint could not be restored: {exc}",
                checkpoint_valid=valid,
            ) from exc

    def _load_checkpoint(self, spec: ChatSandboxSpec, restore: CheckpointRestore) -> str:
        """Load a checkpoint beside an older container, or in its place if Docker is full.

        Docker is given a checkpoint only once all of its content was checked.
        """
        try:
            return self._archive.restore_checkpoint(spec.sandbox_id, restore)
        except CheckpointHasNoRoom:
            if not self._remove_superseded(spec, restore):
                raise
        return self._archive.restore_checkpoint(spec.sandbox_id, restore)

    def _remove_superseded(self, spec: ChatSandboxSpec, restore: CheckpointRestore) -> bool:
        """Remove an older generation's container and what this host kept to upload for it."""
        removed = self._manager.remove_superseded(spec, keep_checkpoint=restore.checkpoint_id)
        self._archive.forget(spec.sandbox_id, before=spec.generation)
        return removed

    def _create_from_snapshot(
        self,
        spec: ChatSandboxSpec,
        snapshot: EnvironmentSnapshotRef,
        *,
        facts: SandboxActionFacts | None,
        observer: StageObserver | None,
    ) -> tuple[ChatSandboxInspection, str | None]:
        """Create a new group from an installation snapshot, or from the image if it fails.

        The returned reason tells the control plane whether the snapshot itself is
        at fault (``invalid``) or only could not be used here (``unavailable``).
        """
        failure = "unavailable"
        try:
            image = self._archive.environment_snapshot(snapshot)
            with self._manager.network.prepared_beside(spec, observer=observer):
                created = self._manager.create(
                    spec,
                    image=image,
                    environment_snapshot=(snapshot.owner, snapshot.snapshot_id),
                    facts=facts,
                    observer=observer,
                )
            return created, None
        except CheckpointArchiveInvalid:
            failure = "invalid"
        except Exception as exc:
            logger.warning(
                "environment snapshot unavailable; creating from the sandbox image",
                extra={
                    "event": "environment_snapshot_unavailable",
                    "sandbox_id": spec.sandbox_id,
                    "snapshot_id": snapshot.snapshot_id,
                    "error_type": type(exc).__name__,
                },
            )
        with self._manager.network.prepared_beside(spec, observer=observer):
            return self._manager.create(spec, facts=facts, observer=observer), failure

    def _current_group_locked(self, spec: ChatSandboxSpec, deadline: float) -> _Group | None:
        """The sandbox's group once no creation of it is in progress, never an older generation.

        The creation waited for may be an older generation's: a restore goes on after the
        request that asked for it has ended. An older generation's exclusive hold is waited for
        too: a preparation releases it shortly after its container has stopped. So is a retry of
        its checkpoint, which is told to stop.
        """
        groups, creating = self._state.groups, self._state.creating

        def busy() -> str | None:
            group = groups.get(spec.sandbox_id)
            if group is None:
                creation = spec.sandbox_id in creating
                return "shared workspace creation is in progress" if creation else None
            if group.spec.generation >= spec.generation:
                return None
            # The restore removes the container, which a commit may still read.
            group.life.abandon_checkpoint_retry_locked()
            held = group.life.checkpoint_retry or group.lifecycle.holds(Blocker.SNAPSHOTTING)
            return _OLDER_GENERATION_IN_USE if held else None

        self._state.wait_while_locked(busy, deadline=deadline)
        group = groups.get(spec.sandbox_id)
        if group is None or group.spec.generation >= spec.generation:
            return group
        self._forget_superseded_locked(group)
        return None

    def _forget_superseded_locked(self, group: _Group) -> None:
        """Drop an older generation of a group, whose container the restore then removes.

        Only the claim of a ``cold`` group advances the generation. Such a group's files are in
        its checkpoint: its container stopped cleanly and no start was admitted since, or the
        control plane never confirmed the restored container, and the runner writes nothing
        there before that. A lease alone therefore does not keep the group. It is what a restore
        leaves when its caller has gone, and nobody would release it.

        Anything that can write to the workspace contradicts the control plane, so it refuses.
        """
        if group.lifecycle.holds(Blocker.OPEN_MUTATIONS) or any(
            member.current_turn is not None or member.transport is not None
            for member in group.members.values()
        ):
            raise SessionBusy(_OLDER_GENERATION_IN_USE)
        self._state.groups.pop(group.spec.sandbox_id, None)
        for thread_id in list(group.members):
            if self._state.members.get(thread_id) is group:
                self._state.members.pop(thread_id, None)
        self._state.condition.notify_all()

    def _install_manifest_locked(
        self,
        group: _Group,
        spec: ChatSandboxSpec,
        members: builtins.list[SharedMemberManifest],
        slots: builtins.list[int],
        *,
        expected_container_id: str | None,
    ) -> builtins.list[SharedSessionDescriptor]:
        """Apply one validated manifest to its registered group, under the lock."""
        if group.spec != spec:
            raise SandboxError("shared sandbox immutable identity/configuration changed")
        if expected_container_id and group.inspection.container_id != expected_container_id:
            raise RetainedChatLost("shared sandbox container identity changed")
        group.lifecycle.admit(Operation.MANIFEST)

        wanted = {item.thread_id for item in members}
        for manifest, resident_slot_id in zip(members, slots, strict=True):
            other_group = self._state.members.get(manifest.thread_id)
            if other_group is not None and other_group is not group:
                raise SandboxError("chat membership points at two sandbox groups")
            if manifest.thread_id != spec.thread_id and manifest.native_session_id is None:
                # Fork reserves a database membership before creating its native
                # child; installed here, it would make fork_native find its own
                # target occupied. A stale pending manifest must also not replace
                # a child this host has created and the database has not finalized.
                continue
            member = group.members.get(manifest.thread_id)
            if member is None:
                member = self._new_member(manifest, resident_slot_id)
                group.members[manifest.thread_id] = member
                self._state.members[manifest.thread_id] = group
            else:
                if member.resident_slot_id != resident_slot_id:
                    raise SandboxError("member resident slot changed in place")
                if manifest.context_status == "lost":
                    self._release_unused_lease_locked(group, member)
                if member.lease_token is None and member.current_turn is None:
                    self._refresh_idle_member_locked(member, manifest)
        # A stale manifest never tears down an active process.
        for thread_id, member in list(group.members.items()):
            if thread_id in wanted or member.lease_token or member.transport:
                continue
            group.members.pop(thread_id, None)
            self._state.members.pop(thread_id, None)
            group.history.closed(thread_id)
        return self._state.descriptors(group)

    @staticmethod
    def _new_member(manifest: SharedMemberManifest, resident_slot_id: int) -> _Member:
        """Build the local record of a manifest member this host has not seen."""
        # This process has no pipes to a process an earlier sandbox manager owned:
        # it must resume the session before claiming a HOT hit.
        resident_state: ResidentState = manifest.resident_state
        if resident_state == "live":
            resident_state = "restarting" if manifest.native_session_id else "stopped"
        return _Member(
            thread_id=manifest.thread_id,
            native_session_id=manifest.native_session_id,
            context_status=manifest.context_status,
            activation_generation=manifest.activation_generation,
            process_generation=manifest.process_generation,
            residency_generation=manifest.residency_generation,
            resident_state=resident_state,
            resident_slot_id=resident_slot_id,
            last_settled_job_id=manifest.last_settled_job_id,
        )

    def _release_unused_lease_locked(self, group: _Group, member: _Member) -> None:
        """Release the lease of a run that the control plane gave up before its CLI had started.

        No residency names such a run, so nothing else tells this host of its end, and the lease
        would keep the group busy while another chat uses it. A lost chat gets no later run. What
        is still at work under the lease keeps it, as in ``_end_superseded_lease_locked``.
        """
        residency = member.lease_residency
        if (
            member.lease_token is None
            or (residency is not None and residency[0] == member.lease_token)
            or member.current_turn is not None
            or member.turn_lock.locked()
            or member.thread_id in group.operation_tokens.values()
            or group.life.exclusive is not None
            or group.life.start is not None
        ):
            return
        member.lease_token = None
        # The run may have changed the workspace while it was prepared.
        group.history.use()
        member.lease_owner = None
        self._state.arm_idle_if_quiescent(group)

    @staticmethod
    def _refresh_idle_member_locked(member: _Member, manifest: SharedMemberManifest) -> None:
        """Bring an unleased, idle member up to its durable manifest; the caller holds the lock."""
        member.native_session_id = manifest.native_session_id
        member.context_status = (
            "lost"
            if member.context_status == "lost" or manifest.context_status == "lost"
            else manifest.context_status
        )
        member.activation_generation = max(
            member.activation_generation,
            manifest.activation_generation,
        )
        member.process_generation = max(
            member.process_generation,
            manifest.process_generation,
        )
        # With a live transport, the old value makes ``ensure_transport`` restart
        # it with the new generation's secret.
        if member.transport is None:
            member.residency_generation = max(
                member.residency_generation,
                manifest.residency_generation,
            )
        member.last_settled_job_id = manifest.last_settled_job_id
        if member.transport is None:
            member.resident_state = (
                "lost" if member.context_status == "lost" else manifest.resident_state
            )
            if member.resident_state == "live":
                member.resident_state = "restarting" if member.native_session_id else "stopped"

    def owns(self, thread_id: str) -> bool:
        """Whether this supervisor currently knows the membership alias."""
        with self._state.lock:
            return thread_id in self._state.members

    @contextlib.contextmanager
    def holding(self, origin_thread_id: str) -> Iterator[bool]:
        """Whether this supervisor holds that chat's sandbox, whose deletion waits meanwhile."""
        with self._state.lock:
            groups = self._state.groups.values()
            yield any(group.spec.thread_id == origin_thread_id for group in groups)

    def admin_deletion_target_absent(
        self,
        thread_id: str,
        *,
        sandbox_id: str,
        container_id: str | None,
        on_absent: Callable[[str], None] | None = None,
    ) -> bool:
        """Prove a stale sandbox absent, optionally fencing an absence callback.

        ``container_id`` is ``None`` for one that never recorded a container.
        """

        def forget(container_name: str) -> None:
            assert on_absent is not None
            on_absent(container_name)
            ActionReceipts().forget(thread_id)
            self._archive.forget(sandbox_id)

        return prove_admin_deletion_target_absent(
            manager=self._manager,
            condition=self._state.condition,
            members=self._state.members,
            groups=self._state.groups,
            creating=self._state.creating,
            thread_id=thread_id,
            sandbox_id=sandbox_id,
            container_id=container_id,
            on_absent=None if on_absent is None else forget,
        )
