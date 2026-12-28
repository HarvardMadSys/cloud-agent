"""Reconcile the host's shared containers with the supervisor's groups, and observe them.

Each group's slow recovery runs under its own lifecycle reservation, in the
request or queued to :class:`SharedSessionRecovery`. The observations here
inspect Docker without the metadata lock and never replace an observation that
a lifecycle call made meanwhile.
"""

from __future__ import annotations

import contextlib
import logging
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from cloud_agent_host.archive.archive_failure_diagnostics import (
    _archive_failure_diagnostic,
)
from cloud_agent_host.archive.sandbox_archives import ArchiveNoSpace
from cloud_agent_host.container.chat_sandbox import (
    ChatSandboxInspection,
    ChatSandboxSpec,
    ChatSandboxStatus,
    RetainedChatLost,
)
from cloud_agent_host.container.chat_sandbox_models import CHAT_SHARED_LABEL
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.network.guarded_workloads import (
    sandbox_spec_from_inspection,
)
from cloud_agent_host.session_lifecycle import (
    SessionLeaseLost,
)
from cloud_agent_host.supervisor.group_lifecycle import Operation
from cloud_agent_host.supervisor.group_lifecycle_state import StopHolder
from cloud_agent_host.supervisor.shared_session_recovery import SharedSessionRecovery
from cloud_agent_host.supervisor.shared_session_state import (
    Fence,
    SharedMemberManifest,
    SharedSessionDescriptor,
    SharedSessionState,
    _Group,
    _LifecycleCheck,
    _Member,
)

if TYPE_CHECKING:
    import builtins

    from cloud_agent_host.container.chat_sandbox_listing import SandboxListing, UnreadableSandbox
    from cloud_agent_host.drivers import DialectRuntime
    from cloud_agent_host.resident_transport import (
        ResidentTransport,
    )
    from cloud_agent_host.supervisor.group_lifecycle_controller import GroupLifecycleController
    from cloud_agent_host.supervisor.group_lifecycle_state import Hold

logger = logging.getLogger("cloud_agent_host.shared_session_supervisor")


@dataclass(frozen=True)
class _MarkerRead:
    """A final marker read outside the lock: its bytes, or why it failed."""

    payload: bytes | None = None
    error: BaseException | None = None
    #: A markerless final was prepared for a group that may hold history.
    prepared: bool = False


@dataclass
class _ReconcilePlan:
    """What a reconciliation decided under the lock, carried out after it."""

    finalize: bool = False
    retry: bool = False
    blocked: bool = False
    invalidate_unknown: bool = False
    marker_unreadable: bool = False
    members: tuple[SharedMemberManifest, ...] = ()
    stop: Hold | None = None


def _may_hold_unflushed_history(inspection: ChatSandboxInspection, bridge: str) -> bool:
    """A group past creation that runs or keeps its bridge may hold unflushed history."""
    return inspection.status is not ChatSandboxStatus.CREATED and (
        inspection.running or bridge in inspection.networks
    )


def _has_ended(ran: ChatSandboxInspection, now: ChatSandboxInspection | None) -> bool:
    """Whether the container a turn began in has stopped since, or was stopped and started again.

    Only the same container can tell. One that is missing or replaced is a lost sandbox.
    """
    if now is None or now.container_id != ran.container_id:
        return False
    if now.status in (ChatSandboxStatus.STOPPED, ChatSandboxStatus.DEAD):
        return True
    return now.running and bool(ran.started_at) and now.started_at not in ("", ran.started_at)


def _log_finalization_pending(spec: ChatSandboxSpec, exc: Exception) -> None:
    """Log an archive that is still owed, unless the archive itself logged the full disk."""
    if isinstance(exc, ArchiveNoSpace):
        return
    detail = _archive_failure_diagnostic("fail_stop_final", exc).render()
    logger.error(
        "shared sandbox archive finalization remains pending: sandbox_id=%s generation=%s %s",
        spec.sandbox_id,
        spec.generation,
        detail,
        extra={
            "event": "sandbox_archive_finalization_pending",
            "sandbox_id": spec.sandbox_id,
            "generation": spec.generation,
            "detail": detail,
        },
    )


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
        self, *, background_recovery: bool = False, background_finals: bool = False
    ) -> builtins.list[SharedSessionDescriptor]:
        """Discover containers, fencing each group's slow recovery independently.

        ``background_finals`` queues only the finals an earlier manager left of stopped groups.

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
        waiting = self._archive.finals_waiting_for_space(listed.container_ids)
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
                read_marker = (
                    discovered
                    or group.life.orphan_marker_unreadable
                    or (
                        not inspection.running
                        and inspection.status is not ChatSandboxStatus.CREATED
                        and self._manager.network.network_for(spec) in inspection.networks
                        and group.lifecycle.is_quiescent()
                        and not group.life.final_archive_blocked
                        and group.life.orphan is None
                        and not group.life.final_archive_pending
                    )
                )
                waits = inspection.container_id in waiting and not inspection.running
                if waits or not (
                    read_marker
                    or group.life.final_archive_blocked
                    or group.life.orphan is not None
                    or group.life.final_archive_pending
                ):
                    found.extend(self._state.descriptors(group))
                    continue
                check = self._state.begin_lifecycle_check_locked(group)
            reconciled = self.recovery.reconcile(
                check,
                inspection,
                discovered=discovered,
                read_marker=read_marker,
                # Startup reconciles before the manager serves anything, and an owed archive takes
                # as long as its container is large.
                background=background_recovery
                or (discovered and background_finals and self._owes_final(spec, inspection)),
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

    def _owes_final(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> bool:
        """Whether a stopped group keeps its bridge, which its stop's archive releases.

        A group that still runs is left out: behind other groups' archives it would go on running,
        and its chats would wait, for as long as those uploads take. So is one that owes only its
        checkpoint: a retry takes that, and nobody waits for it.
        """
        if inspection.running or not _may_hold_unflushed_history(
            inspection, self._manager.network.network_for(spec)
        ):
            return False
        try:
            return not self._archive.owes_only_checkpoint(spec, inspection)
        except Exception:
            # The recovery reads the marker again, and says what is wrong with it.
            return True

    def reconcile_checked_group(
        self,
        check: _LifecycleCheck,
        inspection: ChatSandboxInspection,
        *,
        discovered: bool,
        read_marker: bool,
    ) -> builtins.list[SharedSessionDescriptor]:
        """Classify and recover the reserved exact group.

        The marker is read first, outside the lock; what to do is decided under
        it; and the stop, the marker write and the archive run after it.
        """
        group, spec = check.group, check.spec
        bridge = self._manager.network.network_for(spec)
        marker = self._read_marker(spec, inspection, bridge) if read_marker else _MarkerRead()
        with self._state.lock:
            self._state.require_lifecycle_check_locked(check)
            if discovered:
                plan = self._plan_discovered_locked(check, inspection, marker, bridge)
            else:
                plan = self._plan_known_locked(check, inspection, marker, bridge)

        if plan.marker_unreadable:
            self._quarantine_unreadable(group, spec, inspection)
        elif plan.blocked:
            return self._stop_blocked(group, spec, inspection, plan)
        elif plan.retry or plan.finalize:
            self._finish_final_archive(group, spec, inspection, plan)
        with self._state.lock:
            return [*self._state.descriptors(group)]

    def _read_marker(
        self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection, bridge: str
    ) -> _MarkerRead:
        """Read the final marker, or prepare one for a markerless final, keeping any error."""
        payload = None
        prepared = False
        try:
            payload = self._lifecycle.read_final_marker(spec, inspection)
            if payload is None and _may_hold_unflushed_history(inspection, bridge):
                prepared = self._lifecycle.prepare_markerless_final(spec, inspection)
        except BaseException as exc:
            return _MarkerRead(payload=payload, error=exc)
        return _MarkerRead(payload=payload, prepared=prepared)

    def _marker_payload_locked(
        self, group: _Group, marker: _MarkerRead, plan: _ReconcilePlan
    ) -> bytes | None:
        """The marker's bytes; an unreadable marker keeps the group fenced instead."""
        try:
            return self._lifecycle.marker_result(marker.payload, marker.error)
        except BaseException:
            # A marker read is an authority check, but one damaged orphan must
            # not keep healthy groups from the network guard.
            group.life.owe_orphan_locked(marker_unreadable=True)
            plan.marker_unreadable = True
            logger.exception(
                "sandbox final archive marker could not be classified",
                extra={
                    "event": "sandbox_archive_marker_unreadable",
                    "sandbox_id": group.spec.sandbox_id,
                    "generation": group.spec.generation,
                },
            )
            return None

    def _classify_marker(
        self,
        payload: bytes | None,
        marker: _MarkerRead,
        inspection: ChatSandboxInspection,
        bridge: str,
    ) -> tuple[bool, bool]:
        """Whether a final marker stands, and whether unflushed history is unknown."""
        live = _may_hold_unflushed_history(inspection, bridge)
        present = payload is not None or (live and marker.prepared)
        return present, not present and live

    def _plan_discovered_locked(
        self,
        check: _LifecycleCheck,
        inspection: ChatSandboxInspection,
        marker: _MarkerRead,
        bridge: str,
    ) -> _ReconcilePlan:
        """Decide what to do with a group this runner has just adopted."""
        group = check.group
        plan = _ReconcilePlan()
        payload = self._marker_payload_locked(group, marker, plan)
        if plan.marker_unreadable:
            return plan
        present, unknown_unflushed = self._classify_marker(payload, marker, inspection, bridge)
        if unknown_unflushed:
            plan.members = self._state.archive_members_locked(group)
            group.life.owe_final_locked(plan.members, blocked=True)
            if inspection.running:
                plan.stop = group.life.begin_stop_locked(StopHolder.FINALIZE, check=check)
                plan.invalidate_unknown = True
            plan.blocked = True
            return plan
        # With a marker, its original policy and phase are authoritative even
        # if an external actor removed the bridge.
        plan.finalize = present
        if plan.finalize:
            group.life.owe_orphan_locked()
            plan.stop = group.life.begin_stop_locked(StopHolder.FINALIZE, check=check)
            plan.members = self._state.archive_members_locked(group)
        return plan

    def _plan_known_locked(
        self,
        check: _LifecycleCheck,
        inspection: ChatSandboxInspection,
        marker: _MarkerRead,
        bridge: str,
    ) -> _ReconcilePlan:
        """Decide what a group this runner already holds still owes."""
        group, spec = check.group, check.spec
        if group.spec != spec:
            raise SandboxError("shared sandbox immutable labels changed")
        self._state.accept_inspection_locked(group, inspection)
        plan = _ReconcilePlan()
        if group.life.orphan_marker_unreadable:
            return self._plan_unreadable_orphan_locked(check, inspection, marker, bridge)
        if group.life.final_archive_blocked:
            if inspection.running:
                plan.stop = group.life.begin_stop_locked(StopHolder.FINALIZE, check=check)
            plan.blocked = True
        elif group.life.orphan is not None:
            group.lifecycle.admit(Operation.ORPHAN_FINALIZATION)
            plan.stop = group.life.begin_stop_locked(StopHolder.FINALIZE, check=check)
            plan.finalize = True
            plan.members = self._state.archive_members_locked(group)
        elif group.life.final_archive_pending:
            group.lifecycle.admit(Operation.TAKE_STOP)
            plan.stop = group.life.begin_stop_locked(StopHolder.FINALIZE, check=check)
            plan.retry = True
        elif (
            not inspection.running
            and inspection.status is not ChatSandboxStatus.CREATED
            and bridge in inspection.networks
            and group.lifecycle.is_quiescent(allow_lifecycle_check=True)
        ):
            return self._plan_stopped_with_bridge_locked(check, inspection, marker, bridge)
        return plan

    def _plan_unreadable_orphan_locked(
        self,
        check: _LifecycleCheck,
        inspection: ChatSandboxInspection,
        marker: _MarkerRead,
        bridge: str,
    ) -> _ReconcilePlan:
        """Classify again an orphan whose marker could not be read before."""
        group = check.group
        plan = _ReconcilePlan()
        payload = self._marker_payload_locked(group, marker, plan)
        if plan.marker_unreadable:
            return plan
        group.life.marker_read_locked()
        present, unknown_unflushed = self._classify_marker(payload, marker, inspection, bridge)
        if unknown_unflushed:
            plan.members = self._state.archive_members_locked(group)
            group.life.owe_final_locked(plan.members, blocked=True)
            group.life.settle_orphan_locked()
            if inspection.running:
                plan.stop = group.life.begin_stop_locked(StopHolder.FINALIZE, check=check)
                plan.invalidate_unknown = True
            plan.blocked = True
        elif present:
            plan.stop = group.life.begin_stop_locked(StopHolder.FINALIZE, check=check)
            plan.finalize = True
            plan.members = self._state.archive_members_locked(group)
        else:
            group.life.settle_orphan_locked()
        return plan

    def _plan_stopped_with_bridge_locked(
        self,
        check: _LifecycleCheck,
        inspection: ChatSandboxInspection,
        marker: _MarkerRead,
        bridge: str,
    ) -> _ReconcilePlan:
        """Decide for a stopped, quiescent group that still holds its bridge.

        Bridge presence alone is not authority to invent a clean final archive:
        without a marker, native history is unknown and must remain blocked.
        """
        group = check.group
        plan = _ReconcilePlan()
        payload = self._marker_payload_locked(group, marker, plan)
        if plan.marker_unreadable:
            return plan
        plan.members = self._state.archive_members_locked(group)
        _present, unknown_unflushed = self._classify_marker(payload, marker, inspection, bridge)
        if unknown_unflushed:
            group.life.owe_final_locked(plan.members, blocked=True)
            plan.blocked = True
        else:
            group.lifecycle.admit(Operation.TAKE_STOP)
            plan.stop = group.life.begin_stop_locked(StopHolder.FINALIZE, check=check)
            plan.finalize = True
        return plan

    def _quarantine_unreadable(
        self, group: _Group, spec: ChatSandboxSpec, inspection: ChatSandboxInspection
    ) -> None:
        """Stop a group whose marker is unreadable, keeping its bridge and its fence."""
        if not inspection.running:
            return
        try:
            inspection = self._manager.stop(
                spec,
                expected_container_id=inspection.container_id,
                release_networks=False,
            )
        except Exception:
            logger.exception(
                "unreadable-marker sandbox could not be exact-stopped",
                extra={
                    "event": "sandbox_archive_marker_quarantine_stop_failed",
                    "sandbox_id": spec.sandbox_id,
                    "generation": spec.generation,
                },
            )
        else:
            with self._state.lock:
                self._state.accept_inspection_locked(group, inspection)

    def _invalidate_unknown(self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> None:
        """Persist the block on a running orphan whose history is unknown."""
        try:
            self._archive.invalidate_final(spec, inspection)
        except Exception:
            logger.exception(
                "unknown running orphan block marker could not be persisted",
                extra={
                    "event": "sandbox_orphan_block_marker_failed",
                    "sandbox_id": spec.sandbox_id,
                    "generation": spec.generation,
                },
            )

    def _stop_blocked(
        self,
        group: _Group,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        plan: _ReconcilePlan,
    ) -> builtins.list[SharedSessionDescriptor]:
        """Block a running orphan's unknown history, stop the group, then end the stop."""
        try:
            if plan.invalidate_unknown:
                self._invalidate_unknown(spec, inspection)
            self._lifecycle.stop_blocked_group(group, inspection)
        except Exception:
            logger.exception(
                "blocked shared sandbox could not be stopped",
                extra={
                    "event": "sandbox_archive_blocked_stop_failed",
                    "sandbox_id": spec.sandbox_id,
                    "generation": spec.generation,
                },
            )
        finally:
            with self._state.lock:
                group.life.end_stop_locked(plan.stop)
                found = [*self._state.descriptors(group)]
        return found

    def _finish_final_archive(
        self,
        group: _Group,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
        plan: _ReconcilePlan,
    ) -> None:
        """Retry a stopped group's archive, or stop and archive it now, then end the stop."""
        members = plan.members
        try:
            if plan.retry:
                self._lifecycle.retry_stopped_archive(group, checkpoint_later=True)
            else:
                if inspection.running:
                    # The manager that began this stop recorded the run it ends.
                    self._archive.prepare_final(spec, inspection, members, start_seq=None)
                inspection = self._manager.stop(
                    spec,
                    expected_container_id=inspection.container_id,
                    release_networks=False,
                )
                inspection = self._lifecycle.persist_stopped_archive(
                    group, inspection, members, checkpoint_later=True
                )
                with self._state.lock:
                    group.life.settle_orphan_locked()
        except Exception as exc:
            # The orphan stays fenced and is reclassified from its marker on the
            # next reconciliation; later groups still get theirs.
            with self._state.lock:
                group.life.owe_orphan_locked(marker_unreadable=True)
            if inspection.running:
                try:
                    inspection = self._manager.stop(
                        spec,
                        expected_container_id=inspection.container_id,
                        release_networks=False,
                    )
                except Exception:
                    logger.exception(
                        "failed-finalization sandbox could not be exact-stopped",
                        extra={
                            "event": "sandbox_archive_finalization_stop_failed",
                            "sandbox_id": spec.sandbox_id,
                            "generation": spec.generation,
                        },
                    )
                else:
                    with self._state.lock:
                        self._state.accept_inspection_locked(group, inspection)
            _log_finalization_pending(spec, exc)
        finally:
            with self._state.lock:
                group.life.end_stop_locked(plan.stop)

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
                and _has_ended(member.turn_container, group.inspection)
            ]
        for group, member, turn, ran in suspects:
            # The listing may be older than the turn. This look is not: the turn is running already.
            try:
                now = self._manager.inspect(group.spec.container_name)
            except SandboxError:
                continue
            with self._state.lock:
                if ran is None or member.current_turn is not turn or not _has_ended(ran, now):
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
