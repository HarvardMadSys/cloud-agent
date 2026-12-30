"""Reconcile the host's shared containers with the supervisor's groups, and observe them.

Each group's slow recovery runs under its own lifecycle reservation, in the
request or queued to :class:`SharedSessionRecovery`. The observations here
inspect Docker without the metadata lock and never replace an observation that
a lifecycle call made meanwhile.
"""

from __future__ import annotations

import contextlib
import logging
from dataclasses import replace
from typing import TYPE_CHECKING

from cloud_agent_host.archive.archive_failure_diagnostics import (
    _safe_error_type,
)
from cloud_agent_host.container.chat_sandbox import (
    ChatSandboxInspection,
    ChatSandboxSpec,
    ChatSandboxStatus,
    RetainedChatLost,
)
from cloud_agent_host.container.chat_sandbox_models import CHAT_SHARED_LABEL
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.session_lifecycle import (
    SessionLeaseLost,
)
from cloud_agent_host.supervisor.group_lifecycle import Operation
from cloud_agent_host.supervisor.group_lifecycle_state import Hold, StopCheckpoint, StopHolder
from cloud_agent_host.supervisor.guarded_workloads import (
    sandbox_spec_from_inspection,
)
from cloud_agent_host.supervisor.shared_session_recovery import SharedSessionRecovery
from cloud_agent_host.supervisor.shared_session_state import (
    Fence,
    SharedSessionDescriptor,
    SharedSessionState,
    _Group,
    _LifecycleCheck,
    _Member,
    container_has_ended,
)

if TYPE_CHECKING:
    import builtins

    from cloud_agent_host.container.chat_sandbox_models import SandboxListing, UnreadableSandbox
    from cloud_agent_host.drivers import DialectRuntime
    from cloud_agent_host.resident.resident_transport import (
        ResidentTransport,
    )
    from cloud_agent_host.supervisor.group_lifecycle_controller import GroupLifecycleController

logger = logging.getLogger("cloud_agent_host.shared_session_supervisor")


class GroupReconciler:
    """Discover, recover and observe groups, each under its own reservation."""

    def __init__(self, state: SharedSessionState, *, lifecycle: GroupLifecycleController) -> None:
        self._state = state
        self._manager = state.manager
        self._archive = state.archive
        self._lifecycle = lifecycle
        #: What the last reconciliation could not read.
        self._unreadable: tuple[UnreadableSandbox, ...] = ()
        self.recovery = SharedSessionRecovery(state, self.reconcile_checked_group)

    def reconcile(
        self, *, background_recovery: bool = False
    ) -> builtins.list[SharedSessionDescriptor]:
        """Discover containers, fencing each group's slow recovery independently.

        A container that exists but cannot be read is not missing. Its known group keeps its last
        observation, an unknown one is adopted once it can be read, and neither loses its bridge.
        """
        with self._state.lock:
            before = {
                key: (group, group.life.generation, group.inspection)
                for key, group in self._state.groups.items()
            }
        found: builtins.list[SharedSessionDescriptor] = []
        specs: builtins.list[ChatSandboxSpec] = []
        listed = self._manager.list()
        for inspection in listed.readable:
            if inspection.labels.get(CHAT_SHARED_LABEL) != "true":
                continue
            spec = sandbox_spec_from_inspection(inspection)
            specs.append(spec)
            with self._state.lock:
                group = self._state.groups.get(spec.sandbox_id)
                previous = before.get(spec.sandbox_id)
                if group is not None and (
                    (
                        previous is None
                        or previous[0] is not group
                        or previous[1] != group.life.generation
                        # A start that ended during the listing leaves the generation as it was.
                        or previous[2] != group.inspection
                    )
                    or group.life.check is not None
                    or group.life.start is not None
                    or group.life.stop is not None
                ):
                    found.extend(self._state.descriptors(group))
                    continue
                if group is None and spec.sandbox_id in self._state.creating:
                    continue
                discovered = group is None
                if group is None:
                    group = _Group(
                        spec=spec,
                        inspection=inspection,
                        life=self._state.new_lifecycle(
                            sealed_seq=self._archive.checkpoint_seq(spec, inspection)
                        ),
                    )
                    origin = _Member(thread_id=spec.thread_id, resident_slot_id=spec.origin_slot_id)
                    group.members[origin.thread_id] = origin
                    self._state.groups[spec.sandbox_id] = group
                    self._state.members[origin.thread_id] = group
                else:
                    try:
                        if group.spec != spec:
                            raise SandboxError("shared sandbox immutable labels changed")
                        self._state.accept_inspection_locked(group, inspection)
                    except SandboxError as exc:
                        # One changed group must not cost every other group its listing.
                        logger.warning(
                            "shared sandbox group was not reconciled",
                            extra={
                                "event": "shared_sandbox_reconcile_group_failed",
                                "sandbox_id": spec.sandbox_id,
                                "generation": spec.generation,
                                "detail": str(exc)[:300],
                            },
                        )
                        found.extend(self._state.descriptors(group))
                        continue
                if group.life.unfinished_stop is None and not self._found_ended(
                    group, inspection, discovered=discovered
                ):
                    found.extend(self._state.descriptors(group))
                    continue
                check = self._state.begin_lifecycle_check_locked(group)
            reconciled = self.recovery.reconcile(
                check,
                inspection,
                discovered=discovered,
                background=background_recovery,
            )
            with self._state.lock:
                if reconciled is None:
                    if self._state.groups.get(spec.sandbox_id) is group:
                        found.extend(self._state.descriptors(group))
                    continue
                found.extend(
                    replace(item, group_busy=not group.lifecycle.is_quiescent())
                    for item in reconciled
                )
        self._note_unreadable(listed)
        self._manager.network.prune_orphan_networks(specs, listed)
        return found

    def _note_unreadable(self, listed: SandboxListing) -> None:
        """Keep what a listing could not read, once each container it could read is a group.

        Noted earlier, one that is read again would for a moment be neither.
        """
        with self._state.lock:
            self._unreadable = listed.unreadable

    def _found_ended(
        self, group: _Group, inspection: ChatSandboxInspection, *, discovered: bool
    ) -> bool:
        """Whether a run of the group ended, or has to end, that this manager did not stop.

        It is one that an earlier manager left, running or not, or a container that ended by itself
        and so still has its bridge. A container that never started has no run.
        """
        if inspection.status is ChatSandboxStatus.CREATED:
            return False
        return discovered or (
            not inspection.running
            and self._has_bridge(group, inspection)
            and group.lifecycle.is_quiescent(allow_lifecycle_check=True)
        )

    def _has_bridge(self, group: _Group, inspection: ChatSandboxInspection) -> bool:
        return self._manager.network.network_for(group.spec) in inspection.networks

    def reconcile_checked_group(
        self, check: _LifecycleCheck, inspection: ChatSandboxInspection, *, discovered: bool
    ) -> builtins.list[SharedSessionDescriptor]:
        """Finish the stop that the reserved exact group is in, or needs.

        A running container of an earlier manager is stopped: nothing here holds its chats' CLIs. Its
        checkpoint, or that of a container that ended by itself, is taken from what is on record.
        """
        group, spec = check.group, check.spec
        with self._state.lock:
            self._state.require_lifecycle_check_locked(check)
            if group.spec != spec:
                raise SandboxError("shared sandbox immutable labels changed")
            self._state.accept_inspection_locked(group, inspection)
            unfinished = group.life.unfinished_stop is not None
            if not unfinished and not self._found_ended(group, inspection, discovered=discovered):
                return self._state.descriptors(group)
            stop: Hold | None = None
            if unfinished or inspection.running or self._has_bridge(group, inspection):
                group.life.owe_stop_locked(StopCheckpoint.LEAVE)
                group.lifecycle.admit(Operation.TAKE_STOP)
                stop = group.life.begin_stop_locked(StopHolder.FINALIZE, check=check)
        if stop is None:
            # An earlier manager finished the stop, and may have left the checkpoint.
            self._archive.leave_checkpoint(spec, inspection)
            with self._state.lock:
                return self._state.descriptors(group)
        try:
            self._lifecycle.resume_stop(group, checkpoint_later=True)
        except Exception as exc:
            # Later groups still get their turn, and the next reconciliation resumes this one.
            logger.error(
                "shared sandbox stop remains unfinished: sandbox_id=%s generation=%s error=%s",
                spec.sandbox_id,
                spec.generation,
                _safe_error_type(exc),
                extra={
                    "event": "sandbox_stop_unfinished",
                    "sandbox_id": spec.sandbox_id,
                    "generation": spec.generation,
                    "error_type": _safe_error_type(exc),
                },
            )
        finally:
            with self._state.lock:
                group.life.end_stop_locked(stop)
        with self._state.lock:
            return self._state.descriptors(group)

    def status(self, thread_id: str) -> SharedSessionDescriptor:
        """Return fresh Docker and member process state.

        Docker is asked outside the metadata lock, which every terminal request needs.
        """
        with self._state.lock:
            fence = Fence.of(*self._state.member(thread_id))
        current = self._manager.inspect(fence.group.spec.container_name)
        with self._state.lock:
            self._state.accept_observation_locked(fence, current)
            stale_transport = self._detach_dead_transport(fence.member)
            descriptor = self._state.descriptor(fence.group, fence.member)
        self._close(stale_transport)
        return descriptor

    def list(self, *, background_recovery: bool = False) -> builtins.list[SharedSessionDescriptor]:
        """Observe memberships; HTTP readers queue slow lifecycle recovery."""
        return self.inventory(background_recovery=background_recovery)[0]

    def inventory(
        self, *, background_recovery: bool = False
    ) -> tuple[builtins.list[SharedSessionDescriptor], tuple[UnreadableSandbox, ...]]:
        """As :meth:`list`, with the containers that could not be read.

        Whoever takes the memberships for all the host holds has to add these.
        """
        self.reconcile(background_recovery=background_recovery)
        self._end_turns_of_ended_containers()
        with self._state.lock:
            stale = [
                self._detach_dead_transport(member)
                for group in self._state.groups.values()
                for member in group.members.values()
            ]
            descriptors = [
                descriptor
                for group in self._state.groups.values()
                for descriptor in self._state.descriptors(group)
            ]
            unreadable = self._unreadable
        self._close(*stale)
        return descriptors, unreadable

    def _end_turns_of_ended_containers(self) -> None:
        """Close the CLI of each running turn whose container has ended under it.

        Under Kata a ``docker exec`` client goes on waiting after its container was killed, so the
        turn would run until its time limit. Closing the client ends the turn as a CLI that died.
        """
        with self._state.lock:
            suspects = [
                (group, member, member.current_turn, member.turn_container)
                for group in self._state.groups.values()
                if group.life.start is None and group.life.stop is None
                for member in group.members.values()
                if member.turn_container is not None
                and container_has_ended(member.turn_container, group.inspection)
            ]
        for group, member, turn, ran in suspects:
            # The listing may be older than the turn. This look is not: the turn is running already.
            try:
                now = self._manager.inspect(group.spec.container_name)
            except SandboxError:
                continue
            with self._state.lock:
                if (
                    ran is None
                    or member.current_turn is not turn
                    or not container_has_ended(ran, now)
                ):
                    continue
                transport = member.transport
            logger.warning(
                "shared_member_container_ended: thread_id=%s sandbox_id=%s",
                member.thread_id,
                group.spec.sandbox_id,
                extra={
                    "event": "shared_member_container_ended",
                    "thread_id": member.thread_id,
                    "sandbox_id": group.spec.sandbox_id,
                },
            )
            self._close(transport)

    def list_for_thread(self, thread_id: str) -> builtins.list[SharedSessionDescriptor]:
        """Observe one known group without running host-wide reconciliation."""
        with self._state.lock:
            fence = Fence.of(*self._state.member(thread_id))
            group = fence.group
            spec = group.spec

        current = self._manager.inspect(spec.container_name)
        with self._state.lock:
            # A concurrent start can refresh inspection without advancing the
            # lifecycle generation. Never overwrite its accepted Docker state.
            if (
                self._state.groups.get(spec.sandbox_id) is not group
                or not self._state.fenced_locked(fence)
                or group.spec != spec
                or group.inspection != fence.inspection
            ):
                raise SessionLeaseLost("shared sandbox lifecycle changed during observation")
            if current is None:
                self._state.mark_container_lost_locked(group)
                raise RetainedChatLost("shared sandbox container is missing")
            if current.container_id != fence.inspection.container_id:
                self._state.mark_container_lost_locked(group)
                raise RetainedChatLost("shared sandbox container identity changed")
            if sandbox_spec_from_inspection(current) != spec:
                raise SandboxError("shared sandbox immutable labels changed")
            self._state.accept_inspection_locked(group, current)
            stale = [self._detach_dead_transport(item) for item in group.members.values()]
            descriptors = self._state.descriptors(group)
        self._close(*stale)
        return descriptors

    @staticmethod
    def _close(*transports: ResidentTransport[DialectRuntime] | None) -> None:
        for transport in transports:
            if transport is not None:
                with contextlib.suppress(Exception):
                    transport.close()

    @staticmethod
    def _detach_dead_transport(member: _Member) -> ResidentTransport[DialectRuntime] | None:
        # A native fork closes its source's transport while copying private
        # state, then resumes it; the turn lock keeps a concurrent status read
        # from detaching it. Real residency loss has its own invalidation path.
        if member.turn_lock.locked():
            return None
        transport = member.transport
        if transport is None or transport.alive:
            return None
        member.transport = None
        member.resident_state = "restarting" if member.native_session_id else "stopped"
        return transport
