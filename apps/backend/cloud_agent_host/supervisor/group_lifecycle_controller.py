"""Start, stop, network fail-stop and archive deletion of one shared sandbox group.

Each transition reserves the group's lifecycle, runs its Docker, marker and archive I/O without
the metadata lock, and revalidates the reserved group before it accepts a result. A stop may
hand its final archive on (:class:`StoppedFinal`) to the archive worker instead of uploading it
before it returns.
"""

from __future__ import annotations

import contextlib
import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, replace
from functools import partial
from typing import TYPE_CHECKING, Any, Final, Literal, NoReturn

from cloud_agent_host.action_receipts import ActionReceipts
from cloud_agent_host.archive.archive_failure_diagnostics import (
    _archive_failure_diagnostic,
    logged_stopped_archive_failure,
)
from cloud_agent_host.container.chat_sandbox import (
    ChatSandboxInspection,
    ChatSandboxSpec,
    ChatSandboxStatus,
    RetainedChatFailStopped,
    RetainedChatLost,
    SandboxActionFacts,
)
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.session_lifecycle import (
    SessionBusy,
    SessionLeaseLost,
    StaleStartFence,
)
from cloud_agent_host.supervisor.final_archive_worker import FinalArchiveWorkerUnavailable
from cloud_agent_host.supervisor.group_lifecycle import Operation
from cloud_agent_host.supervisor.group_lifecycle_state import Hold, StartOutcome, StopHolder
from cloud_agent_host.supervisor.group_stop import (
    Detached,
    StopPlan,
    StopProgress,
    StopRequest,
    detach_members_locked,
    mark_members_stopped_locked,
    release_detached,
)
from cloud_agent_host.supervisor.guarded_workloads import (
    GuardedInventory,
    GuardedWorkload,
    KnownGuardedGroup,
    exact_stop_unguarded,
    host_rule_failure,
    merge_guarded_inventories,
    retry_unresolved_stops,
    running_guarded_workloads,
    stop_unread,
    workloads_with_known,
)
from cloud_agent_host.supervisor.idle_host_rules import IdleHostRules
from cloud_agent_host.supervisor.shared_session_state import (
    _SAME_RUN,
    SharedSessionDescriptor,
    SharedSessionState,
    _Group,
    _LifecycleCheck,
    _Member,
    _SameRun,
)
from cloud_agent_host.upload_receipts import forget_deleted_container_uploads
from cloud_agent_shared.log_context import bind, carry

if TYPE_CHECKING:
    import builtins
    from collections.abc import Callable

    from cloud_agent_host.member_manifest import SharedMemberManifest
    from cloud_agent_shared.operation_profiling import StageObserver


logger = logging.getLogger("cloud_agent_host.shared_session_supervisor")

StopReason = Literal["idle", "full", "orphaned_attempt", "lost", "unguarded"]
#: What each reason for a stop has to be admitted as; any other is a plain stop.
_STOP_OPERATIONS: Final[dict[StopReason, Operation]] = {
    "idle": Operation.IDLE_STOP,
    "full": Operation.FULL_STOP,
}
#: How many running groups a shutdown stops at once. Each stop waits on Docker, not on uploads.
MAX_SHUTDOWN_STOPS = 8
#: A shutdown's stop that failed within this was refused. One that failed later ran into the
#: timeout of a Docker command, which is 20 s or more.
SHUTDOWN_REFUSAL_S = 10.0


@dataclass(frozen=True, eq=False)
class StoppedFinal:
    """A stopped group whose final archive is still to be uploaded, and the stop that owes it.

    The container is down with its bridge kept, as the durable retry marker for a restart. The
    stop's hold and lifecycle check go with it, so the group stays stopping until
    :meth:`GroupLifecycleController.finish_stopped_final` releases both, exactly once.
    """

    check: _LifecycleCheck
    stop: Hold
    requested: _Member
    reason: StopReason
    inspection: ChatSandboxInspection
    members: tuple[SharedMemberManifest, ...]


@dataclass(frozen=True)
class GuardPass:
    """What one check of the host's rules found and did."""

    #: The groups it stopped whose final archive is complete.
    stopped: list[SharedSessionDescriptor]
    #: What the host could not show: its rules, or with those in place, which sandboxes run.
    unproven: Literal["host_rules", "running_sandboxes"] | None = None


class GroupLifecycleController:
    """Own the start, stop and final archive of each group, one transition at a time."""

    def __init__(self, state: SharedSessionState) -> None:
        self._state = state
        self._manager = state.manager
        self._archive = state.archive
        self._idle_host_rules = IdleHostRules(state.manager)
        #: What the guard last found when Docker listed the host's containers. Its thread's own.
        self._guarded = GuardedInventory()
        #: The finals of the groups a shutdown stopped, not uploaded yet.
        self._shutdown_finals: builtins.list[StoppedFinal] = []
        #: Called before a stopped sandbox starts, to free memory for it (``MemoryRelief``).
        self.make_room: Callable[[float | None], None] = lambda _wait_until: None

    @property
    def state(self) -> SharedSessionState:
        """The ownership this controller's admissions and proofs run under."""
        return self._state

    def prepare_markerless_final(
        self,
        spec: ChatSandboxSpec,
        inspection: ChatSandboxInspection,
    ) -> bool:
        """Ask the archive policy to durably authorize a markerless group's cleanup."""
        try:
            return self._archive.markerless_final(spec, inspection)
        except Exception:
            logger.exception(
                "markerless sandbox policy fence could not be prepared",
                extra={
                    "event": "sandbox_markerless_final_prepare_failed",
                    "sandbox_id": spec.sandbox_id,
                    "generation": spec.generation,
                },
            )
            return False

    def stop_running_for_shutdown(self) -> None:
        """Cleanly stop the running groups, several at once, uploading none of their archives.

        A group whose stop is refused is tried once more. :meth:`stop_all_for_shutdown` uploads
        the final archives and takes the groups that still run.
        """
        with self._state.lock:
            running = [
                (next(iter(group.members)), group.spec.generation)
                for group in self._state.groups.values()
                if group.members and _may_run_locked(group)
            ]
        self._stop_at_once(self._stop_at_once(running))

    def _stop_at_once(
        self, groups: builtins.list[tuple[str, int]]
    ) -> builtins.list[tuple[str, int]]:
        """Stop the groups on threads of their own, and return those worth another try.

        One that failed only after a long wait is not: Docker does not answer, and another try
        would wait as long again.
        """
        refused: builtins.list[tuple[str, int]] = []
        if not groups:
            return refused

        def stop(thread_id: str, generation: int) -> None:
            began = time.monotonic()
            try:
                self.stop_if_idle(
                    thread_id,
                    generation=generation,
                    reason="orphaned_attempt",
                    hand_off=self._shutdown_finals.append,
                    leave_owed=True,
                )
            except Exception:
                # ``stop_all_for_shutdown`` tries it a last time, and reports what fails then.
                if time.monotonic() - began < SHUTDOWN_REFUSAL_S:
                    refused.append((thread_id, generation))

        with ThreadPoolExecutor(
            max_workers=MAX_SHUTDOWN_STOPS, thread_name_prefix="shared-sandbox-shutdown-stop"
        ) as stops:
            for thread_id, generation in groups:
                stops.submit(carry(stop), thread_id, generation)
        return refused

    def stop_all_for_shutdown(self) -> None:
        """Finish every stop and final archive that sandbox manager shutdown still owes.

        It runs after :meth:`stop_running_for_shutdown` and ``quiesce``. A failed archive stays
        pending and is reported once the other groups have had a chance to stop. What still runs
        comes first and an earlier stop's archive last: a deadline that ends this leaves a stopped
        group as it was, and the next manager finishes its archive.
        """
        with self._state.lock:
            finals, self._shutdown_finals = self._shutdown_finals, []
            handed = {final.check.spec.sandbox_id for final in finals}
            owing = [
                (next(iter(group.members)), group)
                for group in self._state.groups.values()
                if group.members
                and group.spec.sandbox_id not in handed
                and (group.inspection.running or _owes_archive_locked(group))
            ]
        running: builtins.list[tuple[str, _Group]] = []
        stopped: builtins.list[tuple[str, _Group]] = []
        for item in owing:
            (running if self._runs(item[1]) else stopped).append(item)
        steps: builtins.list[Callable[[], object]] = [
            *(partial(self._shut_down_group, *item) for item in running),
            *(partial(self.finish_stopped_final, final) for final in finals),
            *(partial(self._shut_down_group, *item) for item in stopped),
        ]
        failures: builtins.list[Exception] = []
        for step in steps:
            try:
                step()
            except Exception as exc:
                failures.append(exc)
        if failures:
            raise SandboxError(
                f"{len(failures)} shared sandbox shutdown stop/archive operation(s) failed"
            ) from failures[0]

    def _runs(self, group: _Group) -> bool:
        """Whether the group's container runs, asking Docker when the last inspection may be old."""
        with self._state.lock:
            if group.inspection.running or not _may_run_locked(group):
                return group.inspection.running
        try:
            current = self._manager.inspect(group.spec.container_name)
        except Exception:
            # Docker did not say. It is tried with those that run, so that none runs on.
            return True
        return current is not None and current.running

    def _shut_down_group(self, thread_id: str, group: _Group) -> None:
        """Stop and archive one group, or finish the final archive an earlier stop owes."""
        with self._state.lock:
            generation = group.spec.generation
            blocked = group.life.final_archive_blocked
            hold: Hold | None = None
            if group.life.final_archive_pending:
                group.lifecycle.admit(Operation.SHUTDOWN_TAKE_STOP)
                hold = group.life.begin_stop_locked(StopHolder.SHUTDOWN_RETRY)
        if hold is None:
            self.stop_if_idle(thread_id, generation=generation, reason="orphaned_attempt")
            return
        try:
            if not blocked:
                self.retry_stopped_archive(group)
                return
            self.stop_blocked_group(group)
            with self._state.lock:
                still_blocked = group.life.final_archive_blocked
            if still_blocked:
                raise SandboxError("shared sandbox final archive skip could not be persisted")
        finally:
            with self._state.lock:
                group.life.end_stop_locked(hold)

    def shutdown_archive_candidate_count(self) -> int:
        """Return how many groups shutdown must stop or finish archiving."""
        with self._state.lock:
            return sum(
                group.inspection.running or _owes_archive_locked(group)
                for group in self._state.groups.values()
            )

    def read_final_marker(
        self, spec: ChatSandboxSpec, inspection: ChatSandboxInspection
    ) -> bytes | None:
        """Read the exact object's marker with no supervisor metadata lock held.

        A marker carried in with a restored checkpoint reads as absent.
        """
        if inspection.running:
            return self._manager.markers.read_running_final_archive_marker(
                spec,
                expected_container_id=inspection.container_id,
            )
        payload = self._manager.markers.read_stopped_final_archive_marker_optional(
            spec,
            expected_container_id=inspection.container_id,
        )
        if payload is not None and _carried_final_marker(payload, spec):
            logger.info(
                "sandbox final archive marker of generation below %s came with its "
                "checkpoint; it is not this container's: sandbox_id=%s",
                spec.generation,
                spec.sandbox_id,
                extra={
                    "event": "sandbox_carried_final_marker_ignored",
                    "sandbox_id": spec.sandbox_id,
                    "generation": spec.generation,
                },
            )
            return None
        return payload

    @staticmethod
    def marker_result(payload: bytes | None, error: BaseException | None) -> bytes | None:
        """Apply an out-of-lock marker read inside its original failure handling."""
        if error is not None:
            raise error
        return payload

    def _prepare_final(
        self,
        group: _Group,
        inspection: ChatSandboxInspection,
        members: tuple[SharedMemberManifest, ...],
    ) -> None:
        """Bind the group's coming stop to the archive policy, with the run it ends."""
        with self._state.lock:
            start_seq = group.life.run.checkpoint_seq
        self._archive.prepare_final(group.spec, inspection, members, start_seq=start_seq)

    def persist_stopped_archive(
        self,
        group: _Group,
        inspection: ChatSandboxInspection,
        members: tuple[SharedMemberManifest, ...],
        *,
        checkpoint_later: bool = False,
    ) -> ChatSandboxInspection:
        """Persist one clean stop, then release its durable retry marker.

        ``checkpoint_later`` leaves its checkpoint to a retry, which does not hold the group.
        """
        if inspection.running:
            raise SandboxError("refusing to archive a running shared sandbox as stopped")
        with self._state.lock:
            self._state.accept_inspection_locked(group, inspection)
            group.life.owe_final_locked(members)
            start_seq = group.life.run.checkpoint_seq
        with logged_stopped_archive_failure("final_archive", group.spec, inspection.container_id):
            self._archive.stopped(
                group.spec,
                inspection,
                members,
                start_seq=start_seq,
                checkpoint_later=checkpoint_later,
            )
        # The owned bridge is the durable marker that the final archive is not complete, so it
        # is released only after the upload; a cleanup failure leaves both for a retry.
        with logged_stopped_archive_failure("network_release", group.spec, inspection.container_id):
            released = self._manager.stop(
                group.spec, expected_container_id=inspection.container_id, release_networks=True
            )
        with self._state.lock:
            self._state.accept_inspection_locked(group, released)
            group.life.settle_archive_locked()
        return released

    def retry_stopped_archive(
        self,
        group: _Group,
        *,
        persist: bool = True,
        fail_stop: bool = False,
        checkpoint_later: bool = False,
    ) -> None:
        """Finish a prepared stop, and upload its archive unless ``persist`` is false.

        ``fail_stop`` stops the group even when its marker cannot be written, without an archive.
        """
        with self._state.lock:
            members = group.life.final_archive_members
        if members is None:
            return
        inspection = self._state.require_current_inspection(group)
        if inspection.running:
            try:
                self._prepare_final(group, inspection, members)
            except Exception:
                if fail_stop:
                    # A network fail-stop cannot leave a group running merely because its
                    # marker is unusable. It must never upload unproven history either.
                    with self._state.lock:
                        group.life.owe_final_locked(members, blocked=True)
                    self.stop_blocked_group(group, inspection)
                    with self._state.lock:
                        if not group.life.final_archive_blocked:
                            return
                raise
            inspection = self._manager.stop(
                group.spec,
                expected_container_id=inspection.container_id,
                release_networks=False,
            )
            with self._state.lock:
                self._state.accept_inspection_locked(group, inspection)
        with self._state.lock:
            for member in group.members.values():
                member.resident_state = (
                    "lost"
                    if member.resident_state == "lost" or member.context_status == "lost"
                    else "stopped"
                )
            members = self._state.archive_members_locked(group)
            group.life.refresh_final_members_locked(members)
        if not persist:
            return
        self.persist_stopped_archive(group, inspection, members, checkpoint_later=checkpoint_later)

    def stop_blocked_group(
        self,
        group: _Group,
        inspection: ChatSandboxInspection | None = None,
    ) -> ChatSandboxInspection:
        """Exact-stop a group whose native history is unproven, then finish without upload.

        Once the policy durably records a skipped final, the group finishes like any clean stop
        and can start again. Until then it stays fenced with its bridge, for reconciliation.
        """
        current = inspection or self._state.require_current_inspection(group)
        marker_persisted = False
        try:
            self._archive.invalidate_final(group.spec, current)
            marker_persisted = True
        except Exception:
            logger.exception(
                "blocked sandbox marker retry failed",
                extra={
                    "event": "sandbox_archive_block_marker_retry_failed",
                    "sandbox_id": group.spec.sandbox_id,
                    "generation": group.spec.generation,
                },
            )
        if current.running:
            current = self._manager.stop(
                group.spec,
                expected_container_id=current.container_id,
                release_networks=False,
            )
            with self._state.lock:
                self._state.accept_inspection_locked(group, current)
        if not marker_persisted:
            try:
                self._archive.invalidate_final(group.spec, current)
                marker_persisted = True
            except Exception:
                logger.exception(
                    "stopped sandbox block marker retry failed",
                    extra={
                        "event": "sandbox_archive_stopped_block_marker_retry_failed",
                        "sandbox_id": group.spec.sandbox_id,
                        "generation": group.spec.generation,
                    },
                )
        if not marker_persisted:
            return current
        with self._state.lock:
            members = group.life.final_archive_members or self._state.archive_members_locked(group)
        # The skipped marker makes the final hook a no-op: this only releases the bridge.
        return self.persist_stopped_archive(group, current, members)

    def start_group(
        self,
        group: _Group,
        *,
        start_seq: int | _SameRun | None = _SAME_RUN,
        facts: SandboxActionFacts | None = None,
        observer: StageObserver | None = None,
        activation_owner: str | None = None,
        wait_until: float | None = None,
    ) -> tuple[ChatSandboxInspection, bool]:
        """Start a group and archive a guest-network fail-stop exactly once.

        ``start_seq`` is the fence of the request the start is for; a fence already sealed is
        refused (``GroupLifecycleState.begin_run_locked``). A running container is reused. The
        flag says whether ``start`` proved the network here.

        A request in the run it was admitted to (``_SAME_RUN``) begins no new run, so the group
        is started only while a member still holds ``activation_owner``'s lease: one a stop
        cleared would restart the group under the label that stop's checkpoint names.
        """
        if not group.inspection.running:
            self.make_room(wait_until)
        with self._state.lock:
            self._state.wait_for_start_locked(group, retry_failed=True, wait_until=wait_until)
            hold, members, expected_container_id = self._admit_start_locked(
                group, activation_owner=activation_owner if start_seq is _SAME_RUN else None
            )
        start_fence_prepared = False
        start_completed = False
        refused = False

        def prepare_stopped_start(current: ChatSandboxInspection) -> None:
            nonlocal start_fence_prepared
            # Docker has just proved this exact container stopped: a new run begins here.
            if start_seq is not _SAME_RUN:
                with self._state.lock:
                    group.life.begin_run_locked(start_seq)
            self._archive.prepare_start(group.spec, current)
            with self._state.lock:
                self._state.accept_inspection_locked(group, current)
                group.life.owe_start_completion_locked()
                start_fence_prepared = True

        try:
            retried = self._retry_start_completion(group)
            if retried is not None:
                start_completed = True
                return retried, False
            inspection = self._manager.start(
                group.spec,
                facts=facts,
                observer=observer,
                expected_container_id=expected_container_id,
                defer_network_release_on_fail_stop=True,
                before_stopped_start=prepare_stopped_start,
            )
        except StaleStartFence:
            refused = True
            raise
        except RetainedChatLost:
            with self._state.lock:
                self._state.mark_container_lost_locked(group)
            raise
        except RetainedChatFailStopped as exc:
            self._archive_fail_stopped_start(group, exc.inspection, members)
            raise
        except BaseException:
            if not start_fence_prepared:
                raise
            self._fail_stop_uncertain_start(group, members, expected_container_id)
            raise
        else:
            self._complete_start(group, inspection, start_fence_prepared=start_fence_prepared)
            start_completed = True
            return inspection, True
        finally:
            with self._state.lock:
                group.life.end_start_locked(
                    hold,
                    StartOutcome.REFUSED
                    if refused
                    else StartOutcome.COMPLETED
                    if start_completed
                    else StartOutcome.FAILED,
                )

    def _admit_start_locked(
        self, group: _Group, *, activation_owner: str | None
    ) -> tuple[Hold, tuple[SharedMemberManifest, ...], str]:
        """Admit a start and mark the group starting.

        Returns the start's hold, the final-archive membership and the container. The lease is
        checked in the same hold of the lock that marks the group starting, and no stop, which
        is what clears leases and seals the run's label, begins while a start is in progress.
        """
        group.lifecycle.admit(Operation.START)
        if activation_owner is not None and all(
            member.lease_token != activation_owner for member in group.members.values()
        ):
            raise SessionLeaseLost("Environment preparation lease was lost")
        hold = group.life.begin_start_locked()
        members = self._state.archive_members_locked(group)
        return hold, members, group.inspection.container_id

    def _retry_start_completion(self, group: _Group) -> ChatSandboxInspection | None:
        """Finish a running group's pending start archive completion, if it has one."""
        with self._state.lock:
            completion_pending = group.life.start_completion_pending
        if completion_pending:
            current = self._state.require_current_inspection(group)
            if current.running:
                # The container started and proved its network; only the marker completion
                # failed. A cold stop here would add a markerless crash window.
                self._archive.started(group.spec, current)
                with self._state.lock:
                    self._state.accept_inspection_locked(group, current)
                    group.life.settle_start_completion_locked()
                return current
        return None

    def _archive_fail_stopped_start(
        self,
        group: _Group,
        inspection: ChatSandboxInspection,
        members: tuple[SharedMemberManifest, ...],
    ) -> None:
        """Accept the stopped inspection a guest-network fail-stop left, then archive it."""
        with self._state.lock:
            self._state.accept_inspection_locked(group, inspection)
        self.persist_stopped_archive(group, inspection, members)

    def _fail_stop_uncertain_start(
        self,
        group: _Group,
        members: tuple[SharedMemberManifest, ...],
        expected_container_id: str,
    ) -> None:
        """Exact-stop a start that failed after its durable fence, then archive it.

        Docker may have started the container before network synchronization or proof failed,
        so that state is never reused. If stopping fails, the pending barrier remains.
        """
        with self._state.lock:
            group.life.owe_final_locked(members)
        uncertain = self._state.require_current_inspection(group)
        if uncertain.running:
            uncertain = self._manager.stop(
                group.spec,
                expected_container_id=expected_container_id,
                release_networks=False,
            )
        self.persist_stopped_archive(group, uncertain, members)

    def _complete_start(
        self, group: _Group, inspection: ChatSandboxInspection, *, start_fence_prepared: bool
    ) -> None:
        """Clear the start archive fence of a proven start and accept its inspection."""
        with self._state.lock:
            completion_pending = group.life.start_completion_pending
        if start_fence_prepared or completion_pending:
            self._archive.started(group.spec, inspection)
        with self._state.lock:
            self._state.accept_inspection_locked(group, inspection)
            if start_fence_prepared or completion_pending:
                group.life.settle_start_completion_locked()

    def stop_if_idle(
        self,
        thread_id: str,
        *,
        generation: int,
        activation_generation: int | None = None,
        reason: StopReason = "idle",
        member_activation_generations: dict[str, int] | None = None,
        require_expired_deadline: bool = False,
        idle_deadline: float | None = None,
        defer_archive: bool = False,
        hand_off: Callable[[StoppedFinal], None] | None = None,
        leave_owed: bool = False,
    ) -> SharedSessionDescriptor:
        """Close all member transports, then stop the group exactly once.

        ``stopping`` is an admission barrier across the blocking transport and Docker calls: a
        new activation could otherwise start the container just before the stale stop does.
        ``require_expired_deadline``: activity may have refreshed the deadline since the sweep
        selected its candidates. ``idle_deadline``: the one the caller saw, before it elapsed;
        a group used since then has another. A group to which a request is being admitted is not
        idle.

        With ``hand_off``, a clean stop of a running group gives it the final archive as a
        :class:`StoppedFinal` still holding this stop. Raising
        :class:`FinalArchiveWorkerUnavailable`, it has not taken the final, which is uploaded
        here; any other error means it took it, and goes on to the caller.

        A group that owed an archive before gets it uploaded here. With ``leave_owed`` it is only
        stopped, and goes on owing it.
        """
        with self._state.lock:
            group, requested = self._state.member(thread_id)
            if group.life.container_lost:
                raise RetainedChatLost("shared sandbox container identity was lost")
            if group.spec.generation != generation:
                raise SessionLeaseLost("shared sandbox generation is stale")
            if activation_generation == 0 and (
                reason not in {"orphaned_attempt", "lost"} or member_activation_generations is None
            ):
                raise SessionLeaseLost("group-level stop is missing its durable member fence")
            if activation_generation not in (None, 0) and (
                requested.activation_generation != activation_generation
            ):
                raise SessionLeaseLost("shared member activation generation is stale")
            if member_activation_generations is not None and any(
                member_activation_generations.get(member.thread_id) != member.activation_generation
                for member in group.members.values()
            ):
                raise SessionLeaseLost(
                    "shared sandbox member activation changed after stop request"
                )
            group.lifecycle.admit(_STOP_OPERATIONS.get(reason, Operation.STOP))
            if (
                reason == "idle"
                and require_expired_deadline
                and (group.idle_deadline is None or group.idle_deadline > self._state.clock())
            ):
                raise SessionBusy("shared sandbox group inactivity deadline has not elapsed")
            if reason == "idle" and self._state.is_admitting_locked(group):
                raise SessionBusy("a request is being admitted to the shared sandbox group")
            if idle_deadline is not None and (
                group.idle_deadline != idle_deadline or group.history.running
            ):
                raise SessionBusy("shared sandbox group was used since it was found idle")
            check = self._state.begin_lifecycle_check_locked(group)
        try:
            stopped = self._stop_checked_group(
                check,
                requested,
                reason=reason,
                defer_archive=defer_archive,
                hand_off=hand_off is not None,
                leave_owed=leave_owed,
            )
        except BaseException:
            with self._state.lock:
                self._state.end_lifecycle_check_locked(check)
            raise
        if isinstance(stopped, StoppedFinal):
            assert hand_off is not None
            with self._state.lock:
                result = self._state.descriptor(group, requested)
            if self._handed_off(stopped, hand_off):
                return result
            # Not taken: the final, and the stop and check it holds, are still this call's.
            return self.finish_stopped_final(stopped)
        with self._state.lock:
            self._state.end_lifecycle_check_locked(check)
            return replace(stopped, group_busy=not group.lifecycle.is_quiescent())

    def _handed_off(self, final: StoppedFinal, hand_off: Callable[[StoppedFinal], None]) -> bool:
        """Give ``final`` to ``hand_off``; whether it took it."""
        try:
            hand_off(final)
        except FinalArchiveWorkerUnavailable:
            return False
        # Any other error leaves this stop untouched: the receiver took ``final``, and uploading
        # it here again would end its stop and check a second time.
        return True

    def _stop_checked_group(
        self,
        check: _LifecycleCheck,
        requested: _Member,
        *,
        reason: StopReason,
        defer_archive: bool,
        hand_off: bool,
        leave_owed: bool,
    ) -> SharedSessionDescriptor | StoppedFinal:
        """Inspect and classify a reserved group, then stop it as its state asks."""
        group = check.group
        current = self._manager.inspect(check.spec.container_name)
        with self._state.lock:
            self._state.require_lifecycle_check_locked(check)
            if current is None:
                self._state.mark_container_lost_locked(group)
                raise RetainedChatLost("shared sandbox container is missing")
            self._state.accept_inspection_locked(group, current)
            read_marker = (
                not current.running
                and not group.life.final_archive_blocked
                and not group.life.final_archive_pending
            )
        marker_payload, marker_prepared = (
            self._read_stop_marker(check, current) if read_marker else (None, False)
        )
        detached: Detached | None = None
        with self._state.lock:
            self._state.require_lifecycle_check_locked(check)
            owned_bridge = self._manager.network.network_for(group.spec)
            plan = self._classify_stop_locked(group, current, marker_payload, marker_prepared)
            if plan.quarantine_unreadable or plan.blocked:
                plan.stop = group.life.begin_stop_locked(StopHolder.STOP, check=check)
                group.idle_deadline = None
            elif (
                not current.running
                and owned_bridge not in current.networks
                and not plan.retry_pending
            ):
                mark_members_stopped_locked(group, reason)
                return self._state.descriptor(group, requested)
            elif plan.retry_pending and not plan.created_cleanup:
                plan.stop = group.life.begin_stop_locked(StopHolder.STOP, check=check)
                group.idle_deadline = None
            else:
                plan.stop = group.life.begin_stop_locked(StopHolder.STOP, check=check)
                detached = detach_members_locked(group, reason)

        if plan.quarantine_unreadable:
            self._quarantine_unreadable(group, current, plan.stop)
        if plan.blocked:
            return self._finish_blocked_stop(group, current, plan.stop, requested)
        if plan.retry_pending:
            return self._finish_retried_stop(
                group,
                plan.stop,
                requested,
                persist=not (defer_archive or leave_owed),
                fail_stop=defer_archive,
            )
        assert detached is not None
        return self._stop_detached_group(
            check,
            current,
            StopRequest(requested, reason, defer_archive, hand_off),
            plan,
            detached,
        )

    def _read_stop_marker(
        self, check: _LifecycleCheck, current: ChatSandboxInspection
    ) -> tuple[bytes | None, bool]:
        """Read a stopped group's final marker, or prepare a markerless final."""
        try:
            payload = self.read_final_marker(check.spec, current)
            if payload is None and current.status is not ChatSandboxStatus.CREATED:
                return payload, self.prepare_markerless_final(check.spec, current)
        except BaseException:
            with self._state.lock:
                self._state.require_lifecycle_check_locked(check)
                check.group.life.owe_orphan_locked(marker_unreadable=True)
            raise
        return payload, False

    def _classify_stop_locked(
        self,
        group: _Group,
        current: ChatSandboxInspection,
        marker_payload: bytes | None,
        marker_prepared: bool,
    ) -> StopPlan:
        """Decide whether a stop is blocked, retries an owed final, or stops clean."""
        plan = StopPlan(
            blocked=group.life.final_archive_blocked,
            retry_pending=(
                group.life.final_archive_pending
                or group.life.orphan is not None
                or group.life.start_completion_pending
            ),
            quarantine_unreadable=current.running and group.life.orphan_marker_unreadable,
        )
        if not current.running and not plan.blocked and not group.life.final_archive_pending:
            self._classify_stopped_marker_locked(
                group, current, marker_payload, marker_prepared, plan
            )
        if (
            plan.retry_pending
            and not group.life.final_archive_pending
            and not plan.quarantine_unreadable
        ):
            group.life.owe_final_locked(self._state.archive_members_locked(group))
            plan.retry_pending = group.life.final_archive_pending
        return plan

    def _classify_stopped_marker_locked(
        self,
        group: _Group,
        current: ChatSandboxInspection,
        marker_payload: bytes | None,
        marker_prepared: bool,
        plan: StopPlan,
    ) -> None:
        """Classify a stopped group by the final marker read for this stop."""
        group.life.marker_read_locked()
        if marker_payload is not None:
            plan.retry_pending = True
        elif (
            current.status is ChatSandboxStatus.CREATED
            and not group.life.final_archive_pending
            and not group.life.start_completion_pending
        ):
            # A cancelled pre-start activation has no native history to archive.
            plan.created_cleanup = True
            group.life.settle_orphan_locked()
            plan.retry_pending = False
        elif marker_prepared:
            # The policy durably recorded a skip: finish through the normal retry path.
            plan.retry_pending = True
        else:
            # Unclassified native history stays fenced with its bridge.
            plan.blocked = True
            group.life.owe_final_locked(self._state.archive_members_locked(group), blocked=True)
            plan.retry_pending = True

    def _end_stop(self, group: _Group, stop: Hold | None) -> None:
        with self._state.lock:
            group.life.end_stop_locked(stop)

    def _quarantine_unreadable(
        self, group: _Group, current: ChatSandboxInspection, stop: Hold | None
    ) -> NoReturn:
        """Stop a running group whose marker is unreadable, keeping its bridge, and refuse."""
        try:
            quarantined = self._manager.stop(
                group.spec,
                expected_container_id=current.container_id,
                release_networks=False,
            )
            with self._state.lock:
                self._state.accept_inspection_locked(group, quarantined)
                for member in group.members.values():
                    member.resident_state = "stopped"
                group.idle_deadline = None
        finally:
            self._end_stop(group, stop)
        raise SandboxError("shared sandbox final archive marker remains unreadable")

    def _finish_blocked_stop(
        self,
        group: _Group,
        current: ChatSandboxInspection,
        stop: Hold | None,
        requested: _Member,
    ) -> SharedSessionDescriptor:
        """Stop a group whose final is blocked, persisting the skip, then end the stop."""
        try:
            self.stop_blocked_group(group, current)
        finally:
            self._end_stop(group, stop)
        with self._state.lock:
            if group.life.final_archive_blocked:
                raise SandboxError("shared sandbox final archive skip could not be persisted")
            return self._state.descriptor(group, requested)

    def _finish_retried_stop(
        self,
        group: _Group,
        stop: Hold | None,
        requested: _Member,
        *,
        persist: bool,
        fail_stop: bool,
    ) -> SharedSessionDescriptor:
        """Retry an owed final archive under this stop, then end the stop."""
        try:
            self.retry_stopped_archive(group, persist=persist, fail_stop=fail_stop)
        finally:
            self._end_stop(group, stop)
        with self._state.lock:
            return self._state.descriptor(group, requested)

    def _stop_detached_group(
        self,
        check: _LifecycleCheck,
        current: ChatSandboxInspection,
        request: StopRequest,
        plan: StopPlan,
        detached: Detached,
    ) -> SharedSessionDescriptor | StoppedFinal:
        """Flush a clean stop's members, exact-stop the container and archive its final."""
        group = check.group
        progress = StopProgress()
        try:
            flush_error = release_detached(self._manager, group, detached)
            if flush_error is not None:
                self._skip_unflushed_final(group, current, detached, flush_error, progress)
            elif plan.created_cleanup:
                progress.inspection = self._manager.stop(
                    group.spec,
                    expected_container_id=detached.expected_container_id,
                    release_networks=True,
                )
            else:
                self._stop_and_archive_final(check, current, request, plan, detached, progress)
        except BaseException:
            self._settle_failed_stop(group, progress.inspection, plan.stop, request.reason)
            raise
        assert progress.inspection is not None
        with self._state.lock:
            self._stopped_locked(group, progress.inspection, request.reason)
            if progress.final is not None:
                return progress.final
            group.life.end_stop_locked(plan.stop)
            return self._state.descriptor(group, request.requested)

    def _skip_unflushed_final(
        self,
        group: _Group,
        current: ChatSandboxInspection,
        detached: Detached,
        flush_error: Exception,
        progress: StopProgress,
    ) -> None:
        """Record a skipped final for history that may not have flushed, and exact-stop."""
        with self._state.lock:
            group.life.owe_final_locked(detached.archive_members, blocked=True)
        progress.inspection = self.stop_blocked_group(group, current)
        with self._state.lock:
            skip_persisted = not group.life.final_archive_blocked
        if not skip_persisted:
            raise SandboxError(
                "native flush failure archive skip could not be persisted"
            ) from flush_error

    def _stop_and_archive_final(
        self,
        check: _LifecycleCheck,
        current: ChatSandboxInspection,
        request: StopRequest,
        plan: StopPlan,
        detached: Detached,
        progress: StopProgress,
    ) -> None:
        """Prepare, exact-stop and archive the final, or hand it off still owed."""
        group = check.group
        members = detached.archive_members
        with self._state.lock:
            group.life.owe_final_locked(members)
        try:
            self._prepare_final(group, current, members)
        except Exception:
            if not request.defer_archive:
                raise
            # Network proof is lost: a failed preparation cannot leave this group running, so
            # skip its final archive and finish the exact stop without upload.
            with self._state.lock:
                group.life.owe_final_locked(members, blocked=True)
            progress.inspection = self.stop_blocked_group(group, current)
            with self._state.lock:
                skip_persisted = not group.life.final_archive_blocked
            if not skip_persisted:
                raise
        if progress.inspection is not None:
            return
        progress.inspection = self._manager.stop(
            group.spec,
            expected_container_id=detached.expected_container_id,
            release_networks=False,
        )
        # Fail-closed from here: the stopped container and its network are the retry marker.
        if request.hand_off:
            assert plan.stop is not None
            progress.final = StoppedFinal(
                check, plan.stop, request.requested, request.reason, progress.inspection, members
            )
        elif not request.defer_archive:
            progress.inspection = self.persist_stopped_archive(group, progress.inspection, members)

    def _settle_failed_stop(
        self,
        group: _Group,
        inspection: ChatSandboxInspection | None,
        stop: Hold | None,
        reason: StopReason,
    ) -> None:
        """Record what a failed clean stop left behind, then end the stop."""
        failed_inspection: ChatSandboxInspection | None = None
        inspected = False
        with contextlib.suppress(Exception):
            failed_inspection = self._manager.inspect(group.spec.container_name)
            inspected = True
        with self._state.lock:
            if inspection is not None:
                self._stopped_locked(group, inspection, reason)
            elif not inspected:
                # A daemon that cannot answer proves nothing: only Docker's "no such container"
                # does. Keep the last accepted observation.
                if not group.life.container_lost:
                    for member in group.members.values():
                        member.resident_state = (
                            "restarting" if member.native_session_id else "stopped"
                        )
            elif failed_inspection is None:
                self._state.mark_container_lost_locked(group)
            else:
                try:
                    self._state.accept_inspection_locked(group, failed_inspection)
                except RetainedChatLost:
                    pass
                else:
                    for member in group.members.values():
                        member.resident_state = (
                            "restarting" if member.native_session_id else "stopped"
                        )
            group.life.end_stop_locked(stop)

    def _stopped_locked(
        self, group: _Group, inspection: ChatSandboxInspection, reason: StopReason
    ) -> None:
        """Accept a stop's stopped inspection and mark every member stopped, or lost."""
        self._state.accept_inspection_locked(group, inspection)
        mark_members_stopped_locked(group, reason)

    def finish_stopped_final(self, final: StoppedFinal) -> SharedSessionDescriptor:
        """Upload a handed-off final archive, then end the stop that owed it and its check.

        A failed upload raises and leaves the final owed, for reconciliation to retry.
        """
        group = final.check.group
        inspection = final.inspection
        try:
            inspection = self.persist_stopped_archive(group, inspection, final.members)
        finally:
            with self._state.lock:
                try:
                    # Idempotent; after a failed upload it re-accepts the stopped inspection.
                    self._stopped_locked(group, inspection, final.reason)
                finally:
                    group.life.end_stop_locked(final.stop)
                    self._state.end_lifecycle_check_locked(final.check)
        with self._state.lock:
            return self._state.descriptor(group, final.requested)

    def begin_archive(
        self,
        thread_id: str,
        *,
        request_id: str,
        generation: int,
        container_id: str,
    ) -> tuple[ChatSandboxSpec, dict[str, Any]]:
        """Hold a stopped group's admission barrier across S3 verification."""
        with self._state.lock:
            self._state.end_checkpoint_retry_locked(self._state.member(thread_id)[0])
            group, _ = self._state.member(thread_id)
            if group.spec.generation != generation:
                raise SessionLeaseLost("sandbox archive generation is stale")
            if group.life.archive_request_id not in (None, request_id):
                raise SessionBusy("another sandbox archive is in progress")
            group.lifecycle.admit(
                Operation.ARCHIVE if group.life.archive_request_id is None else Operation.DELETION
            )
            check = self._state.begin_lifecycle_check_locked(group)
        try:
            current = self._manager.require_stopped_archive(check.spec, container_id=container_id)
            with self._state.lock:
                self._state.require_lifecycle_check_locked(check)
                self._state.accept_inspection_locked(group, current)
                if group.life.hold_archive_locked(request_id):
                    group.life.advance_generation_locked()
                group.idle_deadline = None
                return group.spec, {
                    "spec": asdict(group.spec),
                    "inspection": asdict(current),
                    "members": [asdict(item) for item in self._state.descriptors(group)],
                }
        finally:
            with self._state.lock:
                self._state.end_lifecycle_check_locked(check)

    def abort_archive(self, spec: ChatSandboxSpec, *, request_id: str, container_id: str) -> None:
        """Release only the caller's archival barrier after a failed operation."""
        with self._state.lock:
            group = self._state.groups.get(spec.sandbox_id)
            if group is None:
                return
            if group.spec != spec or group.inspection.container_id != container_id:
                raise SessionLeaseLost("sandbox archive identity changed")
            if group.life.archive_request_id not in (None, request_id):
                raise SessionLeaseLost("sandbox archive request is stale")
            group.lifecycle.admit(Operation.LIFECYCLE_CHECK)
            if group.life.archive_request_id == request_id:
                group.life.release_archive_locked(request_id)
                self._state.arm_idle_if_quiescent(group)

    def commit_archive(self, spec: ChatSandboxSpec, *, request_id: str, container_id: str) -> None:
        """Remove a stopped group after durable authorization; cleanup is replayable."""
        with self._state.lock:
            if (known := self._state.groups.get(spec.sandbox_id)) is not None:
                self._state.end_checkpoint_retry_locked(known)
            group = self._state.groups.get(spec.sandbox_id)
            check = self._begin_commit_locked(
                spec, group, request_id=request_id, container_id=container_id
            )
        try:
            current = self._manager.inspect(spec.container_name)
            with self._state.lock:
                if check is not None:
                    self._state.require_lifecycle_check_locked(check)
                if current is not None and group is not None:
                    group.lifecycle.admit(
                        Operation.IDLE_DELETION
                        if group.life.archive_request_id is None
                        else Operation.DELETION,
                        allow_lifecycle_check=True,
                    )
                    self._state.accept_inspection_locked(group, current)
                    group.life.hold_archive_locked(request_id)
                    group.idle_deadline = None
            if current is not None:
                self._manager.remove_stopped_archived(spec, container_id=container_id)
            # A renamed original or stable-name replacement cannot prove deletion.
            original = self._manager.inspect(container_id)
            replacement = self._manager.inspect(spec.container_name)
            with self._state.lock:
                if check is not None:
                    self._state.require_lifecycle_check_locked(check)
                    if (
                        group is not None
                        and group.life.archive_request_id != request_id
                        and current is not None
                    ):
                        raise SessionLeaseLost("sandbox archive request is stale")
                if original is not None or replacement is not None:
                    raise RetainedChatLost("archived sandbox identity changed during deletion")
            forget_deleted_container_uploads(spec.container_name)
            self._archive.forget(spec.sandbox_id)
            with self._state.lock:
                if check is not None:
                    self._state.require_lifecycle_check_locked(check)
                # Together with the group, so that a late terminal DELETE adds none in between.
                ActionReceipts().forget(spec.thread_id)
                if group is not None:
                    self._forget_deleted_group_locked(spec, group)
                self._state.condition.notify_all()
        finally:
            with self._state.lock:
                if check is not None:
                    self._state.end_lifecycle_check_locked(check)
                else:
                    self._state.creating.discard(spec.sandbox_id)
                    self._state.condition.notify_all()

    def _begin_commit_locked(
        self,
        spec: ChatSandboxSpec,
        group: _Group | None,
        *,
        request_id: str,
        container_id: str,
    ) -> _LifecycleCheck | None:
        """Fence an archive commit to its group, or reserve the sandbox id without one."""
        if group is not None:
            if group.spec != spec or group.inspection.container_id != container_id:
                raise SessionLeaseLost("sandbox archive identity changed")
            if group.life.archive_request_id not in (None, request_id):
                raise SessionLeaseLost("sandbox archive request is stale")
            if group.life.archive_request_id is None and not group.life.container_lost:
                # A refused deletion must not invalidate an active native fork.
                group.lifecycle.admit(Operation.IDLE_DELETION)
            return self._state.begin_lifecycle_check_locked(group)
        if spec.sandbox_id in self._state.creating:
            raise SessionBusy("shared workspace creation is in progress")
        self._state.creating.add(spec.sandbox_id)
        return None

    def _forget_deleted_group_locked(self, spec: ChatSandboxSpec, group: _Group) -> None:
        """Mark a deleted group's members lost and drop it from the registry."""
        for member in group.members.values():
            member.lose()
            self._state.members.pop(member.thread_id, None)
        self._state.groups.pop(spec.sandbox_id, None)

    def start_and_prove(
        self,
        group: _Group,
        *,
        start_seq: int | _SameRun | None = _SAME_RUN,
        facts: SandboxActionFacts | None = None,
        observer: StageObserver | None = None,
        activation_owner: str | None = None,
        wait_until: float | None = None,
    ) -> ChatSandboxInspection:
        """Start the group if it is stopped, and prove its network once for one request.

        A retried archive completion starts nothing, so the network is proved here instead.
        """
        inspection, proved = self.start_group(
            group,
            start_seq=start_seq,
            facts=facts,
            observer=observer,
            activation_owner=activation_owner,
            wait_until=wait_until,
        )
        if not proved:
            self._manager.require_network(group.spec, observer=observer)
        return inspection

    def ensure_running(
        self,
        group: _Group,
        *,
        start_seq: int | _SameRun | None = _SAME_RUN,
        activation_owner: str | None = None,
    ) -> None:
        """Start the group if it is stopped, and prove its network for this request.

        ``activation_owner`` is the lease a turn's own request runs under; a
        stopped container is started for it only while a member still holds it.
        """
        if self._manager.inspect(group.spec.container_name) is None:
            raise RetainedChatLost("shared sandbox container is missing")
        with self._state.lock:
            group.lifecycle.admit(Operation.RUN)
        inspection = self.start_and_prove(
            group, start_seq=start_seq, activation_owner=activation_owner
        )
        with self._state.lock:
            group.inspection = inspection

    def recover_start_archive_completion(self, group: _Group) -> None:
        """Retry an idempotent post-start marker completion before admission."""
        with self._state.lock:
            pending = group.life.start_completion_pending
        if pending:
            self.start_group(group)

    def _exact_stop_unguarded(self, workload: GuardedWorkload) -> bool:
        """Stop one discovered container by exact id, retaining archive state when needed."""
        with bind(sandbox_id=workload.spec.sandbox_id):
            return exact_stop_unguarded(
                self._manager, workload, release_networks=workload.environment_run
            )

    def _known_groups_locked(self) -> builtins.list[KnownGuardedGroup]:
        """Every group's exact identity, and whether it is starting or stopping."""
        return [
            KnownGuardedGroup(
                group.spec,
                group.inspection,
                transitioning=group.life.start is not None or group.life.stop is not None,
            )
            for group in self._state.groups.values()
        ]

    def _discover_guarded(self) -> GuardedInventory:
        """Find what runs now, and keep it for the next discovery if Docker could list it."""
        inventory = running_guarded_workloads(self._manager, self._guarded)
        if inventory.complete:
            self._guarded = inventory
        return inventory

    def guard_network(self) -> GuardPass:
        """Fail-stop every running workload when the host cannot prove its rules.

        Discovery is host-wide, including environment runs and groups not yet reconciled.
        """
        inventory = self._discover_guarded()
        with self._state.lock:
            workloads = workloads_with_known(inventory, self._known_groups_locked())
        if not workloads and inventory.complete and not inventory.unresolved_container_ids:
            return GuardPass([], None if self._idle_host_rules.renew() else "host_rules")
        failure = host_rule_failure(self._manager, workloads)
        if failure is None:
            return GuardPass([], None if inventory.complete else "running_sandboxes")
        stop_unread(self._manager, inventory)
        inventory = merge_guarded_inventories(inventory, self._discover_guarded())
        with self._state.lock:
            workloads = workloads_with_known(inventory, self._known_groups_locked())
        retry_unresolved_stops(self._manager, inventory)
        logger.error(
            "shared_chat_network_unguarded",
            extra={
                "event": "shared_chat_network_unguarded",
                "groups": len(workloads),
                "inventory_complete": inventory.complete,
                "unidentified": len(inventory.unresolved_container_ids),
                "detail": failure,
            },
        )

        managed: builtins.list[tuple[str, int, GuardedWorkload]] = []
        direct: builtins.list[GuardedWorkload] = []
        with self._state.lock:
            for workload in workloads:
                group = self._state.groups.get(workload.spec.sandbox_id)
                if (
                    workload.environment_run
                    or group is None
                    or group.spec != workload.spec
                    or group.inspection.container_id != workload.inspection.container_id
                    or group.life.stop is not None
                    or group.life.start is not None
                    or not group.members
                ):
                    direct.append(workload)
                else:
                    managed.append((next(iter(group.members)), workload.spec.generation, workload))

        # These stop before any retained group spends time flushing or preparing an archive.
        for workload in direct:
            self._exact_stop_unguarded(workload)

        staged: builtins.list[tuple[str, int, str]] = []
        for thread_id, generation, workload in managed:
            sandbox_id = workload.spec.sandbox_id
            with bind(sandbox_id=sandbox_id):
                try:
                    self.stop_if_idle(
                        thread_id,
                        generation=generation,
                        reason="unguarded",
                        defer_archive=True,
                    )
                except Exception:
                    logger.exception(
                        "unguarded shared sandbox lifecycle stop failed",
                        extra={
                            "event": "shared_chat_network_fail_stop_failed",
                            "thread_id": thread_id,
                            "generation": generation,
                        },
                    )
                    # A concurrent stop may hold it; the container must not keep running unguarded.
                    self._exact_stop_unguarded(workload)
                else:
                    staged.append((thread_id, generation, sandbox_id))

        # Every exact Docker stop completes before compression or upload starts.
        stopped: builtins.list[SharedSessionDescriptor] = []
        for thread_id, generation, sandbox_id in staged:
            with bind(sandbox_id=sandbox_id):
                try:
                    stopped.append(
                        self.stop_if_idle(
                            thread_id,
                            generation=generation,
                            reason="unguarded",
                        )
                    )
                except Exception as exc:
                    logger.error(
                        "unguarded shared sandbox final archive did not complete",
                        extra={
                            "event": "shared_chat_network_final_archive_failed",
                            "thread_id": thread_id,
                            "generation": generation,
                            "detail": _archive_failure_diagnostic("fail_stop_final", exc).render(),
                        },
                    )
        return GuardPass(stopped, "host_rules")


def _may_run_locked(group: _Group) -> bool:
    """Whether the group's container runs, or was started and its start was never accepted."""
    return group.inspection.running or group.life.start_completion_pending


def _owes_archive_locked(group: _Group) -> bool:
    """Whether an earlier stop or start of the group still owes an archive step."""
    return (
        group.life.final_archive_pending
        or group.life.orphan is not None
        or group.life.start_completion_pending
    )


def _carried_final_marker(payload: bytes, spec: ChatSandboxSpec) -> bool:
    """Whether a final marker is an earlier generation's, restored with its checkpoint.

    Taken for its own, it would owe a final archive the upload refuses on every pass.
    """
    try:
        named = json.loads(payload)
    except ValueError:
        return False
    if not isinstance(named, dict):
        return False
    sandbox_id, generation = named.get("sandbox_id"), named.get("generation")
    if not isinstance(sandbox_id, str) or type(generation) is not int:
        return False
    return sandbox_id == spec.sandbox_id and generation < spec.generation
