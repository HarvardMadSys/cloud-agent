"""Start, stop, network fail-stop and deletion of one shared sandbox group.

Each transition reserves the group's lifecycle, runs its Docker and archive I/O without
the metadata lock, and revalidates the reserved group before it accepts a result. A stop may
hand the rest of its work on (:class:`HandedOffStop`) to the worker that takes the checkpoint.
"""

from __future__ import annotations

import contextlib
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, replace
from functools import partial
from typing import TYPE_CHECKING, Any, Final, Literal

from cloud_agent_host.action_receipts import ActionReceipts
from cloud_agent_host.archive.archive_failure_diagnostics import (
    _safe_error_type,
    logged_network_release_failure,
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
from cloud_agent_host.supervisor.group_lifecycle import Operation
from cloud_agent_host.supervisor.group_lifecycle_state import (
    Hold,
    StartOutcome,
    StopCheckpoint,
    StopHolder,
)
from cloud_agent_host.supervisor.group_stop import (
    Detached,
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
from cloud_agent_host.supervisor.stop_checkpoint_worker import StopCheckpointWorkerUnavailable
from cloud_agent_host.upload_receipts import forget_deleted_container_uploads
from cloud_agent_shared.log_context import bind, carry

if TYPE_CHECKING:
    import builtins
    from collections.abc import Callable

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
class HandedOffStop:
    """A stopped group whose checkpoint is still to be taken, and the stop that owes it.

    The container is down with its bridge kept. The stop's hold and lifecycle check go with it, so
    the group stays stopping until :meth:`GroupLifecycleController.finish_handed_off_stop` releases
    both, exactly once.
    """

    check: _LifecycleCheck
    stop: Hold
    requested: _Member
    reason: StopReason
    inspection: ChatSandboxInspection


@dataclass(frozen=True)
class GuardPass:
    """What one check of the host's rules found and did."""

    #: The groups whose stop it finished.
    stopped: list[SharedSessionDescriptor]
    #: What the host could not show: its rules, or with those in place, which sandboxes run.
    unproven: Literal["host_rules", "running_sandboxes"] | None = None


class GroupLifecycleController:
    """Own the start and stop of each group, one transition at a time."""

    def __init__(self, state: SharedSessionState) -> None:
        self._state = state
        self._manager = state.manager
        self._archive = state.archive
        self._idle_host_rules = IdleHostRules(state.manager)
        #: What the guard last found when Docker listed the host's containers. Its thread's own.
        self._guarded = GuardedInventory()
        #: The stops that a shutdown began and has not finished.
        self._shutdown_stops: builtins.list[HandedOffStop] = []
        #: Called before a stopped sandbox starts, to free memory for it (``MemoryRelief``).
        self.make_room: Callable[[float | None], None] = lambda _wait_until: None

    @property
    def state(self) -> SharedSessionState:
        """The ownership this controller's admissions and proofs run under."""
        return self._state

    def stop_running_for_shutdown(self) -> None:
        """Cleanly stop the running groups, several at once, finishing none of the stops.

        A group whose stop is refused is tried once more. :meth:`stop_all_for_shutdown` finishes
        the stops and takes the groups that still run.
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
                    hand_off=self._shutdown_stops.append,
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
        """Finish every stop that sandbox manager shutdown still owes.

        It runs after :meth:`stop_running_for_shutdown` and ``quiesce``. A stop that fails is
        reported once the other groups have had a chance to stop. What still runs comes first and an
        earlier stop last: a deadline that ends this leaves a stopped group as it was, and the next
        manager finishes its stop.
        """
        with self._state.lock:
            stops, self._shutdown_stops = self._shutdown_stops, []
            handed = {stop.check.spec.sandbox_id for stop in stops}
            owing = [
                (next(iter(group.members)), group)
                for group in self._state.groups.values()
                if group.members and group.spec.sandbox_id not in handed and _may_run_locked(group)
            ]
        running: builtins.list[tuple[str, _Group]] = []
        stopped: builtins.list[tuple[str, _Group]] = []
        for item in owing:
            (running if self._runs(item[1]) else stopped).append(item)
        steps: builtins.list[Callable[[], object]] = [
            *(partial(self._shut_down_group, *item) for item in running),
            *(partial(self.finish_handed_off_stop, stop) for stop in stops),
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
                f"{len(failures)} shared sandbox shutdown stop operation(s) failed"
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
        """Stop one group, or finish a stop that began earlier."""
        with self._state.lock:
            generation = group.spec.generation
            hold: Hold | None = None
            if group.life.unfinished_stop is not None:
                group.lifecycle.admit(Operation.SHUTDOWN_TAKE_STOP)
                hold = group.life.begin_stop_locked(StopHolder.SHUTDOWN_RETRY)
        if hold is None:
            self.stop_if_idle(thread_id, generation=generation, reason="orphaned_attempt")
            return
        try:
            self.resume_stop(group)
        finally:
            with self._state.lock:
                group.life.end_stop_locked(hold)

    def shutdown_candidate_count(self) -> int:
        """Return how many groups shutdown must stop, or whose stop it must finish."""
        with self._state.lock:
            return sum(_may_run_locked(group) for group in self._state.groups.values())

    def _owe_checkpoint(self, group: _Group, inspection: ChatSandboxInspection) -> None:
        """Record what the checkpoint of the group's coming stop covers."""
        with self._state.lock:
            members = self._state.archive_members_locked(group)
            start_seq = group.life.run.checkpoint_seq
        self._archive.owe_checkpoint(group.spec, inspection, members, start_seq=start_seq)

    def finish_stop(
        self, group: _Group, inspection: ChatSandboxInspection, *, checkpoint_later: bool = False
    ) -> ChatSandboxInspection:
        """Take a stopped group's checkpoint if its stop owes one, then release its bridge.

        The checkpoint fails no stop. A bridge that cannot be released does, and the stop stays
        unfinished until somebody resumes it. ``checkpoint_later`` leaves the checkpoint to a retry,
        which does not hold the group.
        """
        if inspection.running:
            raise SandboxError("refusing to finish the stop of a running shared sandbox")
        with self._state.lock:
            self._state.accept_inspection_locked(group, inspection)
            group.life.owe_stop_locked(StopCheckpoint.TAKE)
            checkpoint = group.life.unfinished_stop
            members = self._state.archive_members_locked(group)
            start_seq = group.life.run.checkpoint_seq
        if checkpoint is StopCheckpoint.TAKE:
            self._archive.take_checkpoint(
                group.spec, inspection, members, start_seq=start_seq, later=checkpoint_later
            )
        elif checkpoint is StopCheckpoint.LEAVE:
            self._archive.leave_checkpoint(group.spec, inspection)
        with self._state.lock:
            group.life.checkpoint_settled_locked()
        with logged_network_release_failure(group.spec, inspection.container_id):
            released = self._manager.stop(
                group.spec, expected_container_id=inspection.container_id, release_networks=True
            )
        with self._state.lock:
            self._state.accept_inspection_locked(group, released)
            group.life.finish_stop_locked()
        return released

    def resume_stop(
        self, group: _Group, *, finish: bool = True, checkpoint_later: bool = False
    ) -> None:
        """Go on with an unfinished stop, unless ``finish`` is false only until the container is down."""
        with self._state.lock:
            checkpoint = group.life.unfinished_stop
        if checkpoint is None:
            return
        inspection = self._state.require_current_inspection(group)
        if inspection.running:
            if checkpoint is StopCheckpoint.TAKE:
                self._owe_checkpoint(group, inspection)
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
        if finish:
            self.finish_stop(group, inspection, checkpoint_later=checkpoint_later)

    def start_group(
        self,
        group: _Group,
        *,
        start_seq: int | _SameRun | None = _SAME_RUN,
        facts: SandboxActionFacts | None = None,
        observer: StageObserver | None = None,
        activation_owner: str | None = None,
        wait_until: float | None = None,
    ) -> ChatSandboxInspection:
        """Start a group, or reuse its running container, with its network proved.

        ``start_seq`` is the fence of the request the start is for; a fence already sealed is
        refused (``GroupLifecycleState.begin_run_locked``). A container that a failed start may have
        left running is stopped, and that stop is finished like any other.

        A request in the run it was admitted to (``_SAME_RUN``) begins no new run, so the group
        is started only while a member still holds ``activation_owner``'s lease: one a stop
        cleared would restart the group under the label that stop's checkpoint names.
        """
        if not group.inspection.running:
            self.make_room(wait_until)
        with self._state.lock:
            self._state.wait_for_start_locked(group, retry_failed=True, wait_until=wait_until)
            hold, expected_container_id = self._admit_start_locked(
                group, activation_owner=activation_owner if start_seq is _SAME_RUN else None
            )
        may_have_started = False
        outcome = StartOutcome.FAILED

        def before_stopped_start(current: ChatSandboxInspection) -> None:
            nonlocal may_have_started
            # Docker has just proved this exact container stopped: a new run begins here.
            with self._state.lock:
                if start_seq is not _SAME_RUN:
                    group.life.begin_run_locked(start_seq)
                self._state.accept_inspection_locked(group, current)
                may_have_started = True

        try:
            inspection = self._manager.start(
                group.spec,
                facts=facts,
                observer=observer,
                expected_container_id=expected_container_id,
                defer_network_release_on_fail_stop=True,
                before_stopped_start=before_stopped_start,
            )
        except StaleStartFence:
            outcome = StartOutcome.REFUSED
            raise
        except RetainedChatLost:
            with self._state.lock:
                self._state.mark_container_lost_locked(group)
            raise
        except RetainedChatFailStopped as exc:
            self.finish_stop(group, exc.inspection)
            raise
        except BaseException:
            if may_have_started:
                self._stop_uncertain_start(group)
            raise
        else:
            if may_have_started:
                self._archive.started(group.spec.sandbox_id)
            with self._state.lock:
                self._state.accept_inspection_locked(group, inspection)
            outcome = StartOutcome.COMPLETED
            return inspection
        finally:
            with self._state.lock:
                group.life.end_start_locked(hold, outcome)

    def _admit_start_locked(
        self, group: _Group, *, activation_owner: str | None
    ) -> tuple[Hold, str]:
        """Admit a start and mark the group starting; the start's hold and the container.

        The lease is checked in the same hold of the lock that marks the group starting, and no
        stop, which is what clears leases and seals the run's label, begins while a start is in
        progress.
        """
        group.lifecycle.admit(Operation.START)
        if activation_owner is not None and all(
            member.lease_token != activation_owner for member in group.members.values()
        ):
            raise SessionLeaseLost("Environment preparation lease was lost")
        return group.life.begin_start_locked(), group.inspection.container_id

    def _stop_uncertain_start(self, group: _Group) -> None:
        """Stop the container of a start that failed, which Docker may have started before.

        Its state is never reused. If stopping it fails, the stop stays unfinished.
        """
        with self._state.lock:
            group.life.owe_stop_locked(StopCheckpoint.TAKE)
        self.resume_stop(group)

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
        only_stop: bool = False,
        hand_off: Callable[[HandedOffStop], None] | None = None,
        leave_owed: bool = False,
    ) -> SharedSessionDescriptor:
        """Close all member transports, then stop the group exactly once.

        ``stopping`` is an admission barrier across the blocking transport and Docker calls: a
        new activation could otherwise start the container just before the stale stop does.
        ``require_expired_deadline``: activity may have refreshed the deadline since the sweep
        selected its candidates. ``idle_deadline``: the one the caller saw, before it elapsed;
        a group used since then has another. A group to which a request is being admitted is not
        idle.

        With ``hand_off``, a clean stop of a running group gives it the rest of the stop as a
        :class:`HandedOffStop` still holding this one. Raising
        :class:`StopCheckpointWorkerUnavailable`, it has not taken it, and the stop is finished
        here; any other error means it took it, and goes on to the caller.

        With ``only_stop`` the container is stopped and the stop stays unfinished. ``leave_owed``
        does the same for a group whose stop had begun before.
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
                only_stop=only_stop,
                hand_off=hand_off is not None,
                leave_owed=leave_owed,
            )
        except BaseException:
            with self._state.lock:
                self._state.end_lifecycle_check_locked(check)
            raise
        if isinstance(stopped, HandedOffStop):
            assert hand_off is not None
            with self._state.lock:
                result = self._state.descriptor(group, requested)
            if self._handed_off(stopped, hand_off):
                return result
            # Not taken: the stop and check it holds are still this call's.
            return self.finish_handed_off_stop(stopped)
        with self._state.lock:
            self._state.end_lifecycle_check_locked(check)
            return replace(stopped, group_busy=not group.lifecycle.is_quiescent())

    def _handed_off(self, stop: HandedOffStop, hand_off: Callable[[HandedOffStop], None]) -> bool:
        """Give ``stop`` to ``hand_off``; whether it took it."""
        try:
            hand_off(stop)
        except StopCheckpointWorkerUnavailable:
            return False
        # Any other error leaves this stop untouched: the receiver took it, and finishing it here
        # again would end its hold and check a second time.
        return True

    def _stop_checked_group(
        self,
        check: _LifecycleCheck,
        requested: _Member,
        *,
        reason: StopReason,
        only_stop: bool,
        hand_off: bool,
        leave_owed: bool,
    ) -> SharedSessionDescriptor | HandedOffStop:
        """Inspect a reserved group, then stop it or finish the stop it is in."""
        group = check.group
        current = self._manager.inspect(check.spec.container_name)
        with self._state.lock:
            self._state.require_lifecycle_check_locked(check)
            if current is None:
                self._state.mark_container_lost_locked(group)
                raise RetainedChatLost("shared sandbox container is missing")
            self._state.accept_inspection_locked(group, current)
            if not current.running and current.status is not ChatSandboxStatus.CREATED:
                # Unless this manager stopped it, only what is on record says what it holds.
                group.life.owe_stop_locked(StopCheckpoint.LEAVE)
            resumes = group.life.unfinished_stop is not None
            detached: Detached | None = None
            if (
                not resumes
                and not current.running
                and self._manager.network.network_for(group.spec) not in current.networks
            ):
                mark_members_stopped_locked(group, reason)
                return self._state.descriptor(group, requested)
            stop = group.life.begin_stop_locked(StopHolder.STOP, check=check)
            group.idle_deadline = None
            if not resumes:
                detached = detach_members_locked(group, reason)
        if detached is None:
            try:
                self.resume_stop(group, finish=not (only_stop or leave_owed))
            finally:
                with self._state.lock:
                    group.life.end_stop_locked(stop)
            with self._state.lock:
                return self._state.descriptor(group, requested)
        return self._stop_detached_group(
            check,
            current,
            StopRequest(requested, reason, only_stop=only_stop, hand_off=hand_off),
            stop,
            detached,
        )

    def _stop_detached_group(
        self,
        check: _LifecycleCheck,
        current: ChatSandboxInspection,
        request: StopRequest,
        stop: Hold,
        detached: Detached,
    ) -> SharedSessionDescriptor | HandedOffStop:
        """Flush a clean stop's members, exact-stop the container and finish or hand on the stop."""
        group = check.group
        inspection: ChatSandboxInspection | None = None
        try:
            flushed = release_detached(self._manager, group, detached)
            if not current.running:
                # A start cancelled before Docker was asked: there is no run to checkpoint.
                inspection = self._manager.stop(
                    group.spec,
                    expected_container_id=detached.expected_container_id,
                    release_networks=True,
                )
            else:
                with self._state.lock:
                    group.life.owe_stop_locked(
                        StopCheckpoint.TAKE if flushed else StopCheckpoint.DONE
                    )
                if flushed:
                    self._owe_checkpoint(group, current)
                else:
                    self._archive.drop_checkpoint(group.spec, current)
                inspection = self._manager.stop(
                    group.spec,
                    expected_container_id=detached.expected_container_id,
                    release_networks=False,
                )
                if not (request.hand_off or request.only_stop):
                    inspection = self.finish_stop(group, inspection)
        except BaseException:
            self._settle_failed_stop(group, inspection, stop, request.reason)
            raise
        with self._state.lock:
            self._stopped_locked(group, inspection, request.reason)
            if request.hand_off and current.running:
                return HandedOffStop(check, stop, request.requested, request.reason, inspection)
            group.life.end_stop_locked(stop)
            return self._state.descriptor(group, request.requested)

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

    def finish_handed_off_stop(self, stop: HandedOffStop) -> SharedSessionDescriptor:
        """Finish a handed-off stop, then end its hold and its check.

        A failure raises and leaves the stop unfinished, for reconciliation to resume.
        """
        group = stop.check.group
        inspection = stop.inspection
        try:
            inspection = self.finish_stop(group, inspection)
        finally:
            with self._state.lock:
                try:
                    # Idempotent; after a failure it accepts the stopped inspection again.
                    self._stopped_locked(group, inspection, stop.reason)
                finally:
                    group.life.end_stop_locked(stop.stop)
                    self._state.end_lifecycle_check_locked(stop.check)
        with self._state.lock:
            return self._state.descriptor(group, stop.requested)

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
        inspection = self.start_group(group, start_seq=start_seq, activation_owner=activation_owner)
        with self._state.lock:
            group.inspection = inspection

    def _exact_stop_unguarded(self, workload: GuardedWorkload) -> bool:
        """Stop one discovered container by exact id, keeping a chat group's bridge."""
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

        # These stop before any retained group spends time flushing its chats' history.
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
                        only_stop=True,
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

        # Every exact Docker stop completes before any checkpoint is taken.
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
                        "unguarded shared sandbox stop was not finished",
                        extra={
                            "event": "shared_chat_network_stop_unfinished",
                            "thread_id": thread_id,
                            "generation": generation,
                            "error_type": _safe_error_type(exc),
                        },
                    )
        return GuardPass(stopped, "host_rules")


def _may_run_locked(group: _Group) -> bool:
    """Whether the group's container runs, or may run or keep its bridge after an unfinished stop."""
    return group.inspection.running or group.life.unfinished_stop is not None
