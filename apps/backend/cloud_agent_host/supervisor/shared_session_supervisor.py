"""Concurrent member supervisor for one shared retained sandbox workspace.

:class:`SharedChatSessionSupervisor` is the entry point. It owns the background threads and one
:class:`~cloud_agent_host.supervisor.shared_session_state.SharedSessionState`, the groups,
members and metadata lock, which it hands to each of its components. Each public call is the
component's own method.
"""

from __future__ import annotations

import contextlib
import logging
import threading
import time
from functools import partial
from typing import TYPE_CHECKING

from cloud_agent_host.archive.archive_failure_diagnostics import _safe_error_type
from cloud_agent_host.archive.sandbox_archives import ArchiveNoSpace
from cloud_agent_host.loops import HostLoops
from cloud_agent_host.observe.member_resources import (
    MEMBER_WINDOW_SAMPLE_INTERVAL_MS,
    RUNNING_CHECKPOINT_INTERVAL_S,
)
from cloud_agent_host.resident.resident_transport import ResidentTransportFactory
from cloud_agent_host.session_lifecycle import (
    DEFAULT_CHAT_IDLE_TIMEOUT_S,
    DEFAULT_SWEEP_INTERVAL_S,
    SessionBusy,
    SessionLeaseLost,
)
from cloud_agent_host.supervisor.checkpoint_retry_worker import CheckpointRetryWorker
from cloud_agent_host.supervisor.final_archive_worker import (
    FinalArchiveWorker,
    FinalArchiveWorkerUnavailable,
)
from cloud_agent_host.supervisor.group_environment import GroupEnvironmentPreparation
from cloud_agent_host.supervisor.group_lifecycle_controller import GroupLifecycleController
from cloud_agent_host.supervisor.group_reconciliation import GroupReconciler
from cloud_agent_host.supervisor.group_registration import GroupRegistration
from cloud_agent_host.supervisor.initial_archive_capture import InitialArchiveCapture
from cloud_agent_host.supervisor.member_sessions import MemberSessions
from cloud_agent_host.supervisor.member_sign_ins import on_sign_in_end, sign_in_wait
from cloud_agent_host.supervisor.member_window_sampler import WindowSampler
from cloud_agent_host.supervisor.memory_relief import MemoryRelief
from cloud_agent_host.supervisor.native_session_fork import ForkService, NativeForker
from cloud_agent_host.supervisor.run_recorder import RunRecorder
from cloud_agent_host.supervisor.shared_session_state import (
    SharedSessionDescriptor,
    SharedSessionState,
)
from cloud_agent_host.supervisor.turn_leases import TurnLeases
from cloud_agent_host.supervisor.workspace_copy import WorkspaceCopies
from cloud_agent_host.supervisor.workspace_history import WorkspaceHistory
from cloud_agent_host.supervisor.workspace_references import WorkspaceReferences
from cloud_agent_shared.log_context import bind

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec
    from cloud_agent_host.loops import LoopPass
    from cloud_agent_host.memory_room import MemoryProbe
    from cloud_agent_host.supervisor.group_archive_policy import GroupArchivePolicy
    from cloud_agent_host.supervisor.group_lifecycle_controller import StoppedFinal, StopReason

logger = logging.getLogger("cloud_agent_host.shared_session_supervisor")


class SharedChatSessionSupervisor:
    """Own one live process per member and one Docker lifecycle per group."""

    def __init__(
        self,
        manager: ChatSandboxManager,
        *,
        archive_policy: GroupArchivePolicy,
        idle_timeout_s: float = DEFAULT_CHAT_IDLE_TIMEOUT_S,
        sweep_interval_s: float = DEFAULT_SWEEP_INTERVAL_S,
        clock: Callable[[], float] = time.monotonic,
        transport_factory: ResidentTransportFactory | None = None,
        native_forker: NativeForker | None = None,
        checkpoint_interval_s: float = RUNNING_CHECKPOINT_INTERVAL_S,
        window_sample_interval_s: float = MEMBER_WINDOW_SAMPLE_INTERVAL_MS / 1000,
        memory: MemoryProbe | None = None,
        loops: HostLoops | None = None,
    ) -> None:
        if idle_timeout_s <= 0 or sweep_interval_s <= 0:
            raise ValueError("shared sandbox timeout values must be positive")
        sample_interval_s = window_sample_interval_s if window_sample_interval_s > 0 else 1.0
        self._sample_tick_s = min(0.25, sample_interval_s / 4)
        self._sampler_thread: threading.Thread | None = None
        self._manager = manager
        self._loops = loops or HostLoops()
        self._sweep_interval_s = sweep_interval_s
        transport_factory = transport_factory or ResidentTransportFactory(manager)
        # Fixed for the supervisor's lifetime.
        self._archive = archive_policy
        self._state = SharedSessionState(
            manager, archive=self._archive, clock=clock, idle_timeout_s=idle_timeout_s
        )
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._guard_thread: threading.Thread | None = None
        self._lifecycle = GroupLifecycleController(self._state)
        self._finals = FinalArchiveWorker(
            self._finish_final, on_work=lambda: self._checkpoints.give_way()
        )
        self._checkpoints = CheckpointRetryWorker(
            self._state, busy=self._finals.busy, loops=self._loops
        )
        self._memory = MemoryRelief(
            self._state, lifecycle=self._lifecycle, probe=memory, hand_off=self._hand_off_final
        )
        self._lifecycle.make_room = self._memory.before_start
        self._runs = RunRecorder(self._state, loops=self._loops)
        self._registration = GroupRegistration(self._state)
        self._reconciler = GroupReconciler(self._state, lifecycle=self._lifecycle)
        self._recovery = self._reconciler.recovery
        self._sessions = MemberSessions(
            self._state,
            lifecycle=self._lifecycle,
            registration=self._registration,
            transport_factory=transport_factory,
            sample_interval_s=sample_interval_s,
            checkpoint_interval_s=max(0.0, checkpoint_interval_s),
        )
        self._forks = ForkService(
            self._state,
            lifecycle=self._lifecycle,
            sessions=self._sessions,
            transport_factory=transport_factory,
            native_forker=native_forker or transport_factory.fork_native,
            copies=WorkspaceCopies(
                self._state, lifecycle=self._lifecycle, registration=self._registration
            ),
        )
        self._environment = GroupEnvironmentPreparation(self._state, lifecycle=self._lifecycle)
        self._initial_archive = InitialArchiveCapture(self._state, lifecycle=self._lifecycle)
        self._windows = WindowSampler(self._state)
        self._references = WorkspaceReferences(self._state, lifecycle=self._lifecycle)
        self._history = WorkspaceHistory(self._state, lifecycle=self._lifecycle)
        self.sign_in_wait = partial(sign_in_wait, self._state)
        self.on_sign_in_end = partial(on_sign_in_end, self._state)
        self.turn_leases = TurnLeases(self._state)
        self._bind_public_calls()

    def _bind_public_calls(self) -> None:
        self.reconcile = self._reconciler.reconcile
        self.status = self._reconciler.status
        self.list = self._reconciler.list
        self.inventory = self._reconciler.inventory
        self.list_for_thread = self._reconciler.list_for_thread

        self.register_manifest = self._registration.register_manifest
        self.refuse_deleted = self._registration.refuse_deleted
        self.owns = self._registration.owns
        self.holding = self._registration.holding
        self.admin_deletion_target_absent = self._registration.admin_deletion_target_absent

        self.stop_if_idle = self._lifecycle.stop_if_idle
        self.stop_all_for_shutdown = self._lifecycle.stop_all_for_shutdown
        self.shutdown_archive_candidate_count = self._lifecycle.shutdown_archive_candidate_count
        self.begin_archive = self._lifecycle.begin_archive
        self.abort_archive = self._lifecycle.abort_archive
        self.commit_archive = self._lifecycle.commit_archive
        self.guard_network = self._lifecycle.guard_network

        self.acquire = self._sessions.acquire
        self.release_unanswered = self._sessions.release_unanswered
        self.ensure_resident = self._sessions.ensure_resident
        self.borrowed_secrets = self._sessions.borrowed_secrets
        self.start_turn = self._sessions.start_turn
        self.complete_turn = self._sessions.complete_turn
        self.abort_turn = self._sessions.abort_turn
        self.interrupt = self._sessions.interrupt
        self.stop_turn = self._sessions.stop_turn
        self.inject_input = self._sessions.inject_input
        self.pending_questions = self._sessions.pending_questions
        self.answer_question = self._sessions.answer_question
        self.kept_login = self._sessions.kept_login
        self.new_sign_in = self._sessions.new_sign_in
        self.native_memories = self._sessions.native_memories
        self.settle = partial(self._history.settle, self._sessions.settle)
        self.abandon = self._sessions.abandon
        self.residency_lost = self._sessions.residency_lost
        self.close_lost_turns = self._sessions.close_lost_turns

        self.fork_native = self._forks.fork_native
        self.end_fork = self._forks.end
        self.prepare_environment = self._environment.prepare_environment
        self.forget_installation = self._environment.forget_installation
        self.cancel_environment = self._environment.cancel_environment
        self.capture_initial_archive = self._initial_archive.capture_initial_archive

        self.sample_open_windows = self._windows.sample_open_windows
        self.take_reported_checkpoint = self._windows.take_reported_checkpoint

        self.operation_opened = self._references.operation_opened
        self.operation_closed = self._references.operation_closed
        self.terminal_opened = self._references.terminal_opened
        self.terminal_closed = self._references.terminal_closed
        self.backend = self._references.backend

    @property
    def history(self) -> WorkspaceHistory:
        """The restore points of every group's workspace."""
        return self._history

    @property
    def state(self) -> SharedSessionState:
        """The groups, the members and the one metadata lock every component shares."""
        return self._state

    @property
    def idle_timeout_s(self) -> float:
        """Return the one group inactivity timeout."""
        return self._state.idle_timeout_s

    def set_idle_timeout_s(self, idle_timeout_s: float) -> None:
        """Change the inactivity timeout at runtime; deadlines already armed keep theirs."""
        if idle_timeout_s <= 0:
            raise ValueError("shared sandbox timeout values must be positive")
        with self._state.lock:
            self._state.idle_timeout_s = idle_timeout_s

    @property
    def archive_policy(self) -> GroupArchivePolicy:
        """The archive policy this supervisor was constructed with."""
        return self._archive

    def start(self) -> None:
        """Reconstruct shared containers and start the idle sweep and the network guard."""
        with self._state.lock:
            if self._thread is not None and self._thread.is_alive():
                return
        # Reconciliation may upload a final archive, so it runs without the metadata lock.
        self._recovery.start()
        self._finals.start()
        self.reconcile(background_finals=True)
        with self._state.lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._sweep_loop,
                daemon=True,
                name="shared-chat-sandbox-idle-sweep",
            )
            self._thread.start()
            # Its own thread, so no sweep, stop or upload delays its pass.
            self._guard_thread = threading.Thread(
                target=self._guard_loop,
                daemon=True,
                name="shared-chat-sandbox-network-guard",
            )
            self._guard_thread.start()
            self._checkpoints.start()
            self._runs.start()
            if self._sampler_thread is None or not self._sampler_thread.is_alive():
                self._sampler_thread = threading.Thread(
                    target=self._sample_loop,
                    daemon=True,
                    name="shared-member-window-sampler",
                )
                self._sampler_thread.start()

    def _end_background_threads(self) -> None:
        """End the sweep, the network guard and the sampler, and wait for what they are doing.

        A checkpoint's retry is only told to stop. :meth:`quiesce` waits for it.
        """
        self._stop.set()
        self._checkpoints.abandon()
        threads = (self._thread, self._guard_thread, self._sampler_thread)
        current_thread = threading.current_thread()
        if any(thread is current_thread for thread in threads):
            raise RuntimeError("cannot close the supervisor from its background thread")
        for thread in threads:
            if thread is not None:
                thread.join()
        self._windows.quiesce()
        self._runs.quiesce()
        with self._state.lock:
            self._thread = None
            self._guard_thread = None
            self._sampler_thread = None

    def stop_running_for_shutdown(self) -> None:
        """End the background threads, then stop every running group and upload nothing.

        A sandbox manager that ends does this before :meth:`quiesce`, whose uploads can outlast
        the time it has. A stopped group's archive survives that; a running group's does not.
        """
        self._end_background_threads()
        self._lifecycle.stop_running_for_shutdown()

    def quiesce(self) -> None:
        """Stop background admission without detaching live native transports."""
        # Each upload is bounded by the archive service's own deadline, so wait for all of them
        # instead of closing the service underneath one: the threads first, as the sweep may
        # still hand the worker a final.
        self._end_background_threads()
        self._finals.quiesce()
        self._recovery.quiesce()
        self._checkpoints.quiesce()

    def close(self) -> None:
        """Stop the supervisor process; leave Docker-owned state intact."""
        self.quiesce()
        # A replacement supervisor cannot reattach pipes; it resumes the native locators.
        with self._state.lock:
            transports = [
                member.transport
                for group in self._state.groups.values()
                for member in group.members.values()
                if member.transport is not None
            ]
            observations = [
                (group.spec, member.observer_cursor)
                for group in self._state.groups.values()
                for member in group.members.values()
                if member.observer_cursor is not None
            ]
            turn_locks = [
                member.turn_lock
                for group in self._state.groups.values()
                for member in group.members.values()
                # Only a detached admitted turn loses its ``complete_turn`` release below.
                if member.current_turn is not None and member.turn_lock.locked()
            ]
            for group in self._state.groups.values():
                for member in group.members.values():
                    member.transport = None
                    member.clear_turn()
                    if member.resident_state == "live":
                        member.resident_state = "restarting"
        for transport in transports:
            with contextlib.suppress(Exception):
                transport.close()
        # Afterwards, so the manager also releases its per-container active-cursor fence, which
        # would otherwise suppress journal rotation for the container's lifetime.
        for spec, cursor in observations:
            with contextlib.suppress(Exception):
                self._manager.finish_guest_observation(spec, cursor)
        for turn_lock in turn_locks:
            with contextlib.suppress(RuntimeError):
                turn_lock.release()

    def sweep(
        self, *, background: bool = False, this_pass: LoopPass | None = None
    ) -> list[SharedSessionDescriptor]:
        """Stop groups whose single refreshed inactivity deadline elapsed.

        When none did and the server's memory is short, stop one that is idle.

        The background sweep hands each stop's final archive to the archive worker, so it
        never waits for an upload; a final the worker cannot take, its stop uploads itself. That
        can take minutes, so each group it is done with counts as a success of ``this_pass``.
        """
        now = self._state.clock()
        with self._state.lock:
            candidates = [
                (group.spec.sandbox_id, next(iter(group.members)), group.spec.generation)
                for group in self._state.groups.values()
                if group.inspection.running
                and group.idle_deadline is not None
                and group.idle_deadline <= now
                and group.lifecycle.is_quiescent()
            ]
        hand_off = self._hand_off_final if background else None
        stopped: list[SharedSessionDescriptor] = []
        for sandbox_id, thread_id, generation in candidates:
            with bind(sandbox_id=sandbox_id):
                try:
                    with contextlib.suppress(SessionBusy, SessionLeaseLost):
                        stopped.append(
                            self.stop_if_idle(
                                thread_id,
                                generation=generation,
                                require_expired_deadline=True,
                                hand_off=hand_off,
                            )
                        )
                except Exception as exc:
                    # One group that cannot be stopped must not keep the groups after it running.
                    _log_idle_stop_failure(thread_id, generation, exc)
            if this_pass is not None:
                this_pass.succeeded()
        if not stopped and (relieved := self._memory.sweep(hand_off)) is not None:
            stopped.append(relieved)
        return stopped

    def stop_in_turn(
        self,
        thread_id: str,
        *,
        generation: int,
        activation_generation: int,
        reason: StopReason,
        member_activation_generations: dict[str, int] | None,
    ) -> SharedSessionDescriptor:
        """Stop a group the control plane named, once its final archive can be uploaded at once.

        Until then its container stays up and the chat takes messages: one that arrives refuses
        the stop by its fence. The archive worker uploads the final.
        """
        with self._finals.turn():
            return self.stop_if_idle(
                thread_id,
                generation=generation,
                activation_generation=activation_generation,
                reason=reason,
                member_activation_generations=member_activation_generations,
                hand_off=self._hand_off_final,
            )

    def refuse_waiting_stops(self) -> None:
        """End every :meth:`stop_in_turn` that still waits; a shutdown first waits for them all."""
        self._finals.refuse_turns()

    def _hand_off_final(self, final: StoppedFinal) -> None:
        """Give the archive worker one final a stop owes.

        Only a worker thread that could not start is logged here, under its own event: the
        stop then uploads the final itself.
        """
        try:
            self._finals.hand_off(final)
        except FinalArchiveWorkerUnavailable as exc:
            _log_final_worker_start_failure(
                final.requested.thread_id, final.check.spec.generation, exc
            )
            raise

    def _finish_final(self, final: StoppedFinal) -> None:
        """Upload one final a stop handed on, on the archive worker's thread."""
        with bind(sandbox_id=final.check.spec.sandbox_id):
            try:
                self._lifecycle.finish_stopped_final(final)
            except Exception as exc:
                _log_idle_stop_failure(final.requested.thread_id, final.check.spec.generation, exc)

    def _sample_loop(self) -> None:
        """Census every open window once a second until the supervisor stops."""
        while not self._stop.wait(self._sample_tick_s):
            with self._loops.run("member_samples") as this_pass:
                self.sample_open_windows()
                if self._windows.samples_nothing:
                    this_pass.failed("nothing_sampled")

    def _guard_loop(self) -> None:
        """Check the host rules, then lost turns and messages, whatever the sweep is doing."""
        while not self._stop.wait(self._sweep_interval_s):
            with self._loops.run("network_guard") as this_pass:
                if unproven := self.guard_network().unproven:
                    this_pass.failed(unproven)
            with self._loops.run("lost_turns"):
                self._sessions.drop_expired_inputs()
                self.close_lost_turns()

    def _sweep_loop(self) -> None:
        while not self._stop.wait(self._sweep_interval_s):
            with self._loops.run("idle_sweep") as this_pass:
                self.sweep(background=True, this_pass=this_pass)

    def workspace_held(self, thread_id: str) -> bool:
        """Whether a preparation or a snapshot holds the workspace of this member's group now."""
        with self._state.lock:
            group, _ = self._state.member(thread_id)
            return group.life.exclusive is not None

    def running_group(self, sandbox_id: str) -> tuple[ChatSandboxSpec, str] | None:
        """A running group's spec and container id, for a bounded host read; else ``None``."""
        with self._state.lock:
            group = self._state.groups.get(sandbox_id)
            if group is None or group.life.stop is not None or not group.inspection.running:
                return None
            return group.spec, group.inspection.container_id


def _log_idle_stop_failure(thread_id: str, generation: int, exc: Exception) -> None:
    """Log a failed idle stop, or the final it handed on, by its error type only.

    An archive provider's message can carry what a log must not. A full disk was logged by the
    archive that found it.
    """
    if isinstance(exc, ArchiveNoSpace):
        return
    logger.error(
        "idle shared sandbox could not be stopped",
        extra={
            "event": "shared_chat_idle_stop_failed",
            "thread_id": thread_id,
            "generation": generation,
            "error_type": _safe_error_type(exc),
        },
    )


def _log_final_worker_start_failure(
    thread_id: str, generation: int, exc: FinalArchiveWorkerUnavailable
) -> None:
    """Log an archive worker whose thread could not start for an idle stop's final."""
    logger.error(
        "final archive worker could not start; the idle stop uploads its final itself",
        extra={
            "event": "shared_chat_final_archive_worker_start_failed",
            "thread_id": thread_id,
            "generation": generation,
            "error_type": exc.error_type,
        },
    )
