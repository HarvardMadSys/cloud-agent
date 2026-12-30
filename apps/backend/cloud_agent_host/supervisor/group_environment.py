"""Prepare a group's bound environment while the workspace's other writers are held off."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any

from cloud_agent_host.container.retained_backend import RetainedChatBackend
from cloud_agent_host.environment.environment_preparation import prepared_in, runs_no_script
from cloud_agent_host.session_lifecycle import (
    SessionBusy,
    SessionLeaseLost,
)
from cloud_agent_host.supervisor.environment_ready_boot import ready_boot
from cloud_agent_host.supervisor.group_history import SERVICES
from cloud_agent_host.supervisor.group_lifecycle import Operation
from cloud_agent_host.supervisor.group_lifecycle_state import ExclusiveHolder
from cloud_agent_host.supervisor.shared_session_state import (
    _SAME_RUN,
    Fence,
    SharedSessionState,
    _Group,
    _Member,
    _SameRun,
)
from cloud_agent_host.supervisor.turn_leases import wait_for_resume_locked
from cloud_agent_host.supervisor.unresumed_writers import (
    finish_thaw,
    freeze_writers,
    thaw_writers,
)
from cloud_agent_shared.log_context import carry

if TYPE_CHECKING:
    from cloud_agent_host.supervisor.group_lifecycle_controller import GroupLifecycleController
    from cloud_agent_host.supervisor.group_lifecycle_state import Hold


class GroupEnvironmentPreparation:
    """Serialize one group's environment preparation with its writers."""

    def __init__(self, state: SharedSessionState, *, lifecycle: GroupLifecycleController) -> None:
        self._state = state
        self._manager = state.manager
        self._lifecycle = lifecycle

    def prepare_environment(
        self,
        thread_id: str,
        environment: Any,
        preparer: Any,
        *,
        activation_owner: str | None = None,
        start_seq: int | _SameRun | None = _SAME_RUN,
    ) -> dict[str, Any]:
        """Serialize preparation with writers, preserving this activation's lease.

        Docker and the preparation receipt are read outside the metadata lock,
        and an observation a lifecycle call superseded never replaces that call's
        own. ``start_seq`` is the fence of an owner's request; a turn's own
        preparation runs under the fence its activation took.
        """
        if start_seq is None and activation_owner is not None:
            start_seq = _SAME_RUN
        with self._state.lock:
            group, _member = self._state.member(thread_id)
        with self._state.admitting(group.spec.sandbox_id):
            receipt = self._prepare(
                thread_id,
                environment,
                preparer,
                activation_owner=activation_owner,
                start_seq=start_seq,
            )
            with self._state.lock:
                # What the owner asked for this for, such as a terminal, comes next.
                self._state.arm_idle_if_quiescent(group)
        return receipt

    def _prepare(
        self,
        thread_id: str,
        environment: Any,
        preparer: Any,
        *,
        activation_owner: str | None,
        start_seq: int | _SameRun | None,
    ) -> dict[str, Any]:
        with self._state.lock:
            group, _member = self._state.member(thread_id)
            # Also for a boot that is ready: an earlier process of this host may have prepared it.
            _note_services_locked(group, environment)
        finish_thaw(self._state, group)
        ready = ready_boot(self._state, thread_id, environment, preparer, activation_owner)
        if ready is not None:
            return ready
        with self._state.lock:
            group, member = self._state.member(thread_id)
            # A turn that lost its lease must not start a stopped container: it
            # carries no fence, so the run would keep the label the stop's
            # checkpoint names. ``start_group`` rechecks this under the lock.
            _require_activation_lease(member, activation_owner)
        self._lifecycle.ensure_running(
            group, start_seq=start_seq, activation_owner=activation_owner
        )
        with self._state.lock:
            fence = Fence.of(*self._state.member(thread_id))
        group, member = fence.group, fence.member
        backend = RetainedChatBackend(self._manager, group.spec)
        current = self._manager.inspect(group.spec.container_name)
        receipt = preparer.status(backend, environment.binding_id)
        with self._state.lock:
            if not (receipt.get("ready") and current is not None and prepared_in(receipt, current)):
                wait_for_resume_locked(self._state, group)
            self._state.accept_observation_locked(fence, current)
            if receipt.get("ready") and prepared_in(receipt, group.inspection):
                return receipt
            hold, cancelled, generation, expected, slots = self._reserve_preparation_locked(
                group, member, activation_owner=activation_owner, start_seq=start_seq
            )
        monitor_stop = threading.Event()
        monitor_thread: threading.Thread | None = None
        manifest = None
        try:
            # A thread the host cannot start must still end the hold.
            monitor_thread = self._start_lease_fence(
                group,
                member,
                generation=generation,
                activation_owner=activation_owner,
                cancelled=cancelled,
                monitor_stop=monitor_stop,
            )
            # A boot that runs no script only makes the tool home and records the start.
            manifest = (
                None
                if runs_no_script(receipt, environment, expected)
                else freeze_writers(
                    self._state,
                    group,
                    group.spec,
                    slots=slots,
                    expected_container_id=expected,
                )
            )
            with self._state.lock:
                # Again: a stop since the first note cleared it.
                _note_services_locked(group, environment)
            result = preparer.prepare(backend, environment, cancel=cancelled)
            self._state.require_current_inspection(group)
            if cancelled.is_set():
                raise SessionLeaseLost("Environment preparation lease was lost")
            return result
        finally:
            monitor_stop.set()
            if monitor_thread is not None:
                monitor_thread.join(timeout=1)
            try:
                if manifest is not None:
                    # The only intentional new writers are registered environment services.
                    thaw_writers(
                        self._state,
                        group,
                        slots=slots,
                        manifest=manifest,
                        require_exact_census=False,
                        expected_container_id=expected,
                    )
            finally:
                with self._state.lock:
                    group.life.end_exclusive_locked(hold)
                    group.environment_cancel = None
                    group.environment_owner = None
                    self._state.arm_idle_if_quiescent(group)

    def _reserve_preparation_locked(
        self,
        group: _Group,
        member: _Member,
        *,
        activation_owner: str | None,
        start_seq: int | _SameRun | None,
    ) -> tuple[Hold, threading.Event, int, str, list[int]]:
        """Take the group's exclusive-workspace barrier for this preparation.

        Returns the barrier's hold, the preparation's cancel event, the lifecycle
        generation and container it is fenced to, and the slots it may freeze.
        """
        group.lifecycle.admit(Operation.MUTATION)
        _require_activation_lease(member, activation_owner)
        if group.operation_tokens or any(
            m.current_turn is not None
            or (m.lease_token is not None and m.lease_token != activation_owner)
            for m in group.members.values()
        ):
            raise SessionBusy("Environment preparation waits for active workspace operations")
        self._state.join_run_locked(group, start_seq)
        group.history.use()
        cancelled = threading.Event()
        group.environment_cancel = cancelled
        group.environment_owner = activation_owner
        hold = group.life.begin_exclusive_locked(ExclusiveHolder.ENVIRONMENT)
        generation = group.life.generation
        expected = group.inspection.container_id
        slots = [m.resident_slot_id for m in group.members.values()]
        return hold, cancelled, generation, expected, slots

    def _start_lease_fence(
        self,
        group: _Group,
        member: _Member,
        *,
        generation: int,
        activation_owner: str | None,
        cancelled: threading.Event,
        monitor_stop: threading.Event,
    ) -> threading.Thread:
        """Start the thread that cancels preparation once its lease or lifecycle moves on."""

        def monitor() -> None:
            while not monitor_stop.wait(0.5):
                with self._state.lock:
                    if group.life.generation != generation or (
                        activation_owner is not None and member.lease_token != activation_owner
                    ):
                        cancelled.set()
                        return

        monitor_thread = threading.Thread(
            target=carry(monitor), daemon=True, name="environment-lease-fence"
        )
        monitor_thread.start()
        return monitor_thread

    def forget_installation(self, thread_id: str, preparer: Any, *, activation_owner: str) -> None:
        """Drop the records of the install script, for a turn that empties the workspace next.

        Counted as an operation: no preparation of a turn that takes over meanwhile overlaps it.
        """
        with self._state.lock:
            group, _ = self._state.leased_member(thread_id, activation_owner)
            group.operation_tokens[activation_owner] = thread_id
            container_id = group.inspection.container_id
        try:
            preparer.forget_installation(
                RetainedChatBackend(self._manager, group.spec), container_id
            )
        finally:
            with self._state.lock:
                group.operation_tokens.pop(activation_owner, None)
                self._state.arm_idle_if_quiescent(group)

    def cancel_environment(self, thread_id: str, activation_owner: str) -> None:
        """Only the preparing activation may revoke its long-running setup."""
        with self._state.lock:
            group, _ = self._state.member(thread_id)
            if group.environment_owner == activation_owner and group.environment_cancel:
                group.environment_cancel.set()


def _note_services_locked(group: _Group, environment: Any) -> None:
    """Tell the group's history that the start script's services may write from now on."""
    if environment.start_script.strip() and not environment.skip_start:
        group.history.opened(SERVICES)


def _require_activation_lease(member: _Member, activation_owner: str | None) -> None:
    """Refuse a turn's preparation whose member no longer holds its activation lease."""
    if activation_owner is not None and member.lease_token != activation_owner:
        raise SessionLeaseLost("Environment preparation lease was lost")
