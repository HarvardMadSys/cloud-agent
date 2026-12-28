"""One member's activation: its lease, its resident CLI process and its turns.

A member's own turn lock serializes its process launch and its running turn; the metadata lock
guards only the bookkeeping around them, which is rechecked after every call made without it.
"""

from __future__ import annotations

import contextlib
import logging
import secrets
import time
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, NoReturn

from cloud_agent_host.archive.archive_failure_diagnostics import _safe_error_type
from cloud_agent_host.container.chat_sandbox import (
    MEMBER_UID_BASE,
    ChatSandboxSpec,
    RetainedChatLost,
    SandboxActionFacts,
)
from cloud_agent_host.container.sandbox import KATA_RUNTIME, SandboxError
from cloud_agent_host.drivers import (
    CommandsLeft,
    DialectRuntime,
    HarnessTurn,
    InputOutcome,
    PendingInput,
)
from cloud_agent_host.kept_logins import (
    KeptLoginCopy,
    leased_kept_login,
    take_new_sign_in,
)
from cloud_agent_host.native_memories import leased_member_notes
from cloud_agent_host.observe.guest_observer import (
    GUEST_OBSERVER_SOURCE,
    GuestObservation,
    GuestObserverCursor,
)
from cloud_agent_host.resident_probe import borrowed_secrets, probe_refusal_message
from cloud_agent_host.session_lifecycle import (
    CONTAINER_ACTION_NONE,
    SessionBusy,
    SessionChanged,
    SessionLeaseLost,
    conflict_deadline,
    resident_start_deadline,
)
from cloud_agent_host.supervisor.group_lifecycle import Operation
from cloud_agent_host.supervisor.member_sign_ins import remember_stop, starting_cli
from cloud_agent_host.supervisor.shared_session_state import (
    Fence,
    SharedMemberManifest,
    SharedSessionDescriptor,
    SharedSessionLease,
    SharedSessionState,
    _Group,
    _HeldInput,
    _LostTurn,
    _Member,
    container_has_ended,
)
from cloud_agent_host.supervisor.turn_arming import TurnFences, arm_turn
from cloud_agent_host.supervisor.unresumed_writers import finish_thaw
from cloud_agent_shared.environment_snapshots import SNAPSHOT_LABEL, EnvironmentSnapshotRef
from cloud_agent_shared.operation_profiling import (
    StageRecorder,
    context_call_id,
    start_stage_recording,
    substage,
)
from cloud_agent_shared.shared_protocol import INPUT_TURN_ENDED

if TYPE_CHECKING:
    import builtins
    from collections.abc import Callable, Iterator

    from cloud_agent_host.archive.sandbox_checkpoints import CheckpointRestore
    from cloud_agent_host.container.chat_sandbox import ChatSandboxInspection
    from cloud_agent_host.observe.member_window_census import MemberWindow
    from cloud_agent_host.observe.tool_windows import ToolMark
    from cloud_agent_host.resident_transport import (
        ResidentLaunch,
        ResidentTransport,
        ResidentTransportFactory,
    )
    from cloud_agent_host.supervisor.group_lifecycle_controller import GroupLifecycleController
    from cloud_agent_host.supervisor.group_registration import GroupRegistration
    from cloud_agent_shared.native_memories import NativeMemoryNote
    from cloud_agent_shared.sandbox_manager_wire import ContextStatus

logger = logging.getLogger("cloud_agent_host.shared_session_supervisor")


@dataclass(frozen=True)
class SharedTurnTelemetry:
    """Kernel process events and exact hook marks closed at one turn boundary."""

    observation: GuestObservation
    tool_marks: tuple[ToolMark, ...] = ()
    #: The whole-turn member execution window; None is "not measured here", never a zero.
    turn_resources: dict[str, Any] | None = None


def _known_to_have_ended(transport: ResidentTransport[DialectRuntime] | None) -> bool:
    """Whether a turn's CLI has ended for certain.

    Without a transport nothing is known: its residency was lost, and a newer CLI may run.
    """
    with contextlib.suppress(Exception):
        return transport is not None and not transport.alive
    return False


class SharedTurnBoundaryError(SandboxError):
    """A failed activation boundary that still carries its closed telemetry."""

    def __init__(self, detail: str, telemetry: SharedTurnTelemetry) -> None:
        super().__init__(detail)
        self.telemetry = telemetry


#: How long a message is kept for a turn that has not started here: past any wait for a sign-in.
HELD_INPUT_TTL_S = 45 * 60.0
#: How long a turn whose process a residency loss closed is left to its stream before the sweep
#: closes it: a stream whose runner stopped reading never reaches its end.
LOST_TURN_GRACE_S = 60.0


class MemberSessions:
    """Lease members, run their turns and settle or abandon each one."""

    def __init__(
        self,
        state: SharedSessionState,
        *,
        lifecycle: GroupLifecycleController,
        registration: GroupRegistration,
        transport_factory: ResidentTransportFactory,
        sample_interval_s: float,
        checkpoint_interval_s: float,
    ) -> None:
        self._state = state
        self._manager = state.manager
        self._lifecycle = lifecycle
        self._registration = registration
        self._transport_factory = transport_factory
        self._sample_interval_s = sample_interval_s
        self._checkpoint_interval_s = checkpoint_interval_s

    def acquire(
        self,
        spec: ChatSandboxSpec,
        *,
        thread_id: str,
        owner: str,
        activation_generation: int,
        has_settled_context: bool,
        manifest: builtins.list[SharedMemberManifest],
        expected_container_id: str | None = None,
        profiling: dict[str, Any] | None = None,
        start_seq: int | None = None,
        restore: CheckpointRestore | None = None,
        environment_snapshot: EnvironmentSnapshotRef | None = None,
        wait_until: float | None = None,
    ) -> SharedSessionLease:
        """Start one group if needed and lease only the addressed member.

        ``wait_until`` is when every conflict wait gives up, on the monotonic clock; without
        it, each waits :data:`CONFLICT_WAIT_S`. A refused conflict says what this request had
        done to the container by then: a repeat would report only ``reuse``. It also says when
        the group waits for the disk to have room.
        """
        facts = SandboxActionFacts()
        try:
            return self._acquire(
                spec,
                thread_id=thread_id,
                owner=owner,
                activation_generation=activation_generation,
                has_settled_context=has_settled_context,
                manifest=manifest,
                facts=facts,
                expected_container_id=expected_container_id,
                profiling=profiling,
                start_seq=start_seq,
                restore=restore,
                environment_snapshot=environment_snapshot,
                wait_until=wait_until,
            )
        except (SessionBusy, SessionLeaseLost) as exc:
            exc.container_action = (
                CONTAINER_ACTION_NONE
                if facts.container_action == "unknown"
                else facts.container_action
            )
            if isinstance(exc, SessionBusy):
                exc.disk_full = self._waits_for_space(spec.sandbox_id)
            raise

    def _waits_for_space(self, sandbox_id: str) -> bool:
        with self._state.lock:
            group = self._state.groups.get(sandbox_id)
            container_id = None if group is None else group.inspection.container_id
        return container_id is not None and self._state.archive.final_waits_for_space(container_id)

    def _acquire(
        self,
        spec: ChatSandboxSpec,
        *,
        thread_id: str,
        owner: str,
        activation_generation: int,
        has_settled_context: bool,
        manifest: builtins.list[SharedMemberManifest],
        facts: SandboxActionFacts,
        expected_container_id: str | None,
        profiling: dict[str, Any] | None,
        start_seq: int | None,
        restore: CheckpointRestore | None,
        environment_snapshot: EnvironmentSnapshotRef | None,
        wait_until: float | None,
    ) -> SharedSessionLease:
        recorder = start_stage_recording(profiling)
        call_id = context_call_id(profiling)
        # Before the manifest, which brings only an unleased member up to date.
        self._end_superseded_lease(spec, thread_id, owner, activation_generation)
        self._registration.register_manifest(
            spec,
            manifest,
            expected_container_id=expected_container_id,
            facts=facts,
            observer=recorder,
            restore=restore,
            environment_snapshot=environment_snapshot,
            wait_until=wait_until,
        )
        with self._closing_ended() as ended, self._state.lock:
            group, member = self._state.member(thread_id)
            if group.spec != spec:
                raise SessionLeaseLost("a newer generation replaced this shared sandbox")
            self._state.wait_while_locked(
                lambda: group.lifecycle.busy_reason(Operation.ACTIVATION_WAIT),
                deadline=conflict_deadline(wait_until),
            )
            group.lifecycle.admit(Operation.RUN)
            if member.context_status == "lost":
                raise RetainedChatLost("shared member context was lost")
            existing = self._owner_lease_locked(
                thread_id,
                group,
                member,
                ended,
                owner=owner,
                activation_generation=activation_generation,
                facts=facts,
                recorder=recorder,
                call_id=call_id,
            )
            if existing is not None:
                return existing
            # Fence stale attempt owners before doing anything observable: an old lease must
            # not wake a stopped workspace only to be rejected after ``docker start``.
            if activation_generation < member.activation_generation:
                raise SessionLeaseLost("member activation generation is stale")
            lifecycle_generation = group.life.generation
        # The start below and the admission after it recheck everything observed here.
        current = self._manager.inspect(group.spec.container_name)
        if current is None or (
            expected_container_id and current.container_id != expected_container_id
        ):
            self._lose_missing_container(thread_id, group, member, missing=current is None)

        inspection = self._lifecycle.start_and_prove(
            group,
            start_seq=start_seq,
            facts=facts,
            observer=recorder,
            wait_until=wait_until,
        )
        if facts.container_action in ("create", "start"):
            # This activation booted the guest: warm its observer, and what its first agent
            # launch needs, beside the preparation.
            self._manager.warm_guest_observer(group.spec, inspection.container_id)
            self._manager.warm_first_launch(group.spec, inspection.container_id)
        finish_thaw(self._state, group, until=conflict_deadline(wait_until))
        with self._closing_ended() as ended, self._state.lock:
            if not self._state.holds_locked(group, member):
                raise SessionLeaseLost("shared sandbox lifecycle changed during activation")
            if group.life.generation != lifecycle_generation:
                self._refuse_moved_on_locked(
                    group, member, activation_generation=activation_generation
                )
            group.lifecycle.admit(Operation.MUTATION)
            existing = self._owner_lease_locked(
                thread_id,
                group,
                member,
                ended,
                owner=owner,
                activation_generation=activation_generation,
                facts=facts,
                recorder=recorder,
                call_id=call_id,
            )
            if existing is not None:
                return existing
            if activation_generation < member.activation_generation:
                raise SessionLeaseLost("member activation generation is stale")
            if expected_container_id and inspection.container_id != expected_container_id:
                member.lose()
                raise RetainedChatLost("shared sandbox container identity changed")
            group.inspection = inspection
            self._state.join_run_locked(group, start_seq)
            member.activation_generation = activation_generation
            member.settlement_receipt = None
            member.lease_token = secrets.token_urlsafe(32)
            member.lease_owner = owner
            hot_transport = member.transport is not None and member.transport.alive
            member.context_status = (
                "live"
                if has_settled_context and hot_transport
                else ("restored" if has_settled_context else "new")
            )
            group.idle_deadline = None
            return self._lease(
                group,
                member,
                facts=facts,
                recorder=recorder,
                call_id=call_id,
                network_verified=True,
            )

    def release_unanswered(self, thread_id: str, token: str) -> None:
        """Release a lease whose token was never handed over, because its caller had gone.

        Nothing has used it, so the member's process stays, as after a settlement.
        """
        with self._state.lock:
            group, member = self._state.leased_member(thread_id, token)
            member.lease_token = None
            member.lease_owner = None
            self._state.arm_idle_if_quiescent(group)

    @staticmethod
    @contextlib.contextmanager
    def _closing_ended() -> Iterator[builtins.list[ResidentTransport[DialectRuntime]]]:
        """Collect transports under the state's lock, to close them once it is released."""
        ended: builtins.list[ResidentTransport[DialectRuntime]] = []
        try:
            yield ended
        finally:
            for transport in ended:
                with contextlib.suppress(Exception):
                    transport.close()

    def _end_superseded_lease(
        self, spec: ChatSandboxSpec, thread_id: str, owner: str, activation_generation: int
    ) -> None:
        """Release a lease that an older activation of the member left behind, if there is one.

        A lease in an older generation of the group is left alone: registration replaces that
        group only when nothing can write to it.
        """
        with self._closing_ended() as ended, self._state.lock:
            group = self._state.members.get(thread_id)
            member = None if group is None else group.members.get(thread_id)
            if group is None or member is None or group.spec.generation != spec.generation:
                return
            self._end_superseded_lease_locked(
                thread_id,
                group,
                member,
                ended,
                owner=owner,
                activation_generation=activation_generation,
            )

    def _end_superseded_lease_locked(
        self,
        thread_id: str,
        group: _Group,
        member: _Member,
        ended: builtins.list[ResidentTransport[DialectRuntime]],
        *,
        owner: str,
        activation_generation: int,
    ) -> None:
        """Release an older activation's lease on ``member``, and add its process to ``ended``.

        An acquire whose answer was lost leaves a lease whose token nobody has, and
        :meth:`release_unanswered` does not see every such loss. The control plane gives out a
        newer generation only once the older attempt gave the chat up, ended, or let its own
        lease expire, after which its runner stops too.

        From here on the sandbox manager refuses the older token for every request, and checks a
        turn it is about to send again before the prompt is written. That holds for requests to
        the sandbox manager only. A turn's process also writes to the workspace through Docker
        itself, and an import of the checkout that has begun is not cancelled.

        A lease that is still doing something is left alone, and the newer activation is refused
        as busy.
        """
        if (
            member.lease_token is None
            or member.lease_owner == owner
            or activation_generation <= member.activation_generation
            # Held through a turn, and while a process or a turn is being started.
            or member.current_turn is not None
            or member.turn_lock.locked()
            # A request on the chat's workspace that was already running.
            or thread_id in group.operation_tokens.values()
            # Held through an Environment preparation, an initial archive and a start.
            or group.life.exclusive is not None
            or group.life.start is not None
        ):
            return
        # A process that activation took on is ended as `abandon` ends it, with the commands
        # it left in the background. One that only an earlier, settled activation used is
        # left to its residency, which the control plane ends when a turn gives the chat up.
        residency = member.lease_residency
        if residency is not None and residency[0] == member.lease_token:
            if member.transport is not None:
                ended.append(member.transport)
            member.transport = None
            member.resident_state = "restarting" if member.native_session_id else "stopped"
        logger.warning(
            "released the lease an older activation of a shared member left behind",
            extra={
                "event": "shared_member_superseded_lease_released",
                "thread_id": thread_id,
                "activation_generation": member.activation_generation,
                "next_activation_generation": activation_generation,
            },
        )
        member.lease_token = None
        group.history.use()
        member.lease_owner = None
        member.settlement_receipt = None
        member.lost_turn = None
        self._state.arm_idle_if_quiescent(group)

    @staticmethod
    def _refuse_moved_on_locked(
        group: _Group, member: _Member, *, activation_generation: int
    ) -> NoReturn:
        """Refuse an activation whose group moved on while it worked outside the lock.

        Only :class:`SessionChanged` says that asking again may help.
        """
        if group.life.container_lost:
            raise RetainedChatLost("shared sandbox container identity was lost")
        if member.context_status == "lost":
            raise RetainedChatLost("shared member context was lost")
        if activation_generation < member.activation_generation:
            raise SessionLeaseLost("member activation generation is stale")
        raise SessionChanged("shared sandbox lifecycle changed during activation")

    def _owner_lease_locked(
        self,
        thread_id: str,
        group: _Group,
        member: _Member,
        ended: builtins.list[ResidentTransport[DialectRuntime]],
        *,
        owner: str,
        activation_generation: int,
        facts: SandboxActionFacts,
        recorder: StageRecorder | None,
        call_id: str | None,
    ) -> SharedSessionLease | None:
        """Return the owner's existing lease, refuse a busy member, else None.

        An older activation that was still creating or starting the container took its lease
        after this one asked, so it is looked for here too.
        """
        self._end_superseded_lease_locked(
            thread_id,
            group,
            member,
            ended,
            owner=owner,
            activation_generation=activation_generation,
        )
        if member.lease_token is not None:
            if member.lease_owner == owner:
                return self._lease(group, member, facts=facts, recorder=recorder, call_id=call_id)
            raise SessionBusy(f"chat {thread_id!r} already has an active turn")
        if member.current_turn is not None:
            raise SessionBusy(f"chat {thread_id!r} already has a running turn")
        return None

    def _lose_missing_container(
        self, thread_id: str, group: _Group, member: _Member, *, missing: bool
    ) -> NoReturn:
        """Mark a still-current member lost and refuse its missing or replaced container."""
        with self._state.lock:
            if self._state.holds_locked(group, member):
                member.lose()
        if missing:
            raise RetainedChatLost("shared sandbox container is missing")
        raise RetainedChatLost("shared sandbox container identity changed")

    def ensure_resident(
        self,
        thread_id: str,
        token: str,
        launch: ResidentLaunch,
        profiling: dict[str, Any] | None = None,
        *,
        borrow_only: bool = False,
    ) -> SharedSessionDescriptor:
        """Open, or with ``borrow_only`` only reuse, the member's transport.

        Given up before the runner stops waiting: neither a turn lock another call holds nor
        a CLI that never answers may keep this thread.
        """
        deadline = resident_start_deadline(plugins=bool(launch.plugins))
        recorder = start_stage_recording(profiling)
        call_id = context_call_id(profiling)
        with self._state.lock:
            group, member = self._state.leased_member(thread_id, token)
            self._state.wait_for_start_locked(group)
            group, member = self._state.leased_member(thread_id, token)
            group.lifecycle.admit(Operation.MUTATION)
        # The member lock, not the group's, leaves siblings able to initialize and run
        # meanwhile. The lease is checked again around the launch.
        if not member.turn_lock.acquire(timeout=max(0.0, deadline - time.monotonic())):
            raise SessionBusy(f"chat {thread_id!r} is still busy with its last turn or start")
        try:
            with starting_cli(self._state, group, member, launch, borrow_only=borrow_only):
                resident_action = self.ensure_transport(
                    group,
                    member,
                    launch,
                    observer=recorder,
                    lease_token=token,
                    borrow_only=borrow_only,
                    deadline=deadline,
                )
        finally:
            member.turn_lock.release()
        with self._state.lock:
            return self._state.descriptor(
                group,
                member,
                resident_action=resident_action,
                stages=recorder.stages if recorder is not None else [],
                call_id=call_id,
                recorded=recorder is not None,
                truncated=recorder is not None and recorder.stopped_early(),
            )

    def borrowed_secrets(self, thread_id: str, token: str) -> dict[str, str]:
        """The values, by name, that a turn masks for the live process it borrows."""
        return borrowed_secrets(self._state, thread_id, token)

    def start_turn(
        self,
        thread_id: str,
        token: str,
        *,
        prompt: str,
        prompt_lead: tuple[int, int] = (0, 0),
        model: str,
        reasoning_effort: str | None,
    ) -> HarnessTurn[DialectRuntime]:
        """Send a prompt to one member without taking a group-wide turn lock."""
        with self._state.lock:
            group, member = self._state.leased_member(thread_id, token)
            self._state.wait_for_start_locked(group)
            group, member = self._state.leased_member(thread_id, token)
            group.lifecycle.admit(Operation.MUTATION)
            if member.current_turn is not None:
                raise SessionBusy(f"chat {thread_id!r} already has a running turn")
            transport = member.transport
            if transport is None or not transport.alive:
                member.resident_state = "restarting"
                raise SandboxError("member resident transport is not live")
            fence = Fence.of(group, member)
            group.idle_deadline = None
        if not member.turn_lock.acquire(blocking=False):
            raise SessionBusy(f"chat {thread_id!r} already has a running turn")
        fences: TurnFences | None = None
        try:
            # Every fence completes before admission is rechecked and the prompt is written.
            fences = arm_turn(
                self._manager,
                group.spec,
                slot_id=member.resident_slot_id,
                runtime_id=transport.launch.runtime_id,
                sample_interval_s=self._sample_interval_s,
            )
            if transport.resident_processes is None:
                transport.resident_processes = fences.activation_processes
            fences.resident_processes = transport.resident_processes
            with self._state.lock:
                self._state.wait_for_start_locked(group)
                group.lifecycle.admit(Operation.MUTATION)
                if not self._turn_admissible_locked(fence, token, transport):
                    raise SessionLeaseLost("shared sandbox lifecycle changed before turn admission")
                member.prompted_lease = token
            turn = transport.start_turn(
                prompt=prompt,
                prompt_lead=prompt_lead,
                model=model,
                reasoning_effort=reasoning_effort,
            )
        except Exception:
            if fences is not None:
                fences.close_unadmitted(self._manager, group.spec)
            member.turn_lock.release()
            raise
        turn_container = self._state.container_now(group)
        held_inputs: list[PendingInput] = []
        with self._state.lock:
            admitted = self._turn_admissible_locked(fence, token, transport)
            if admitted:
                member.current_turn = turn
                member.turn_container = turn_container
                held_inputs = self._take_held_inputs(thread_id, member.lease_owner)
                member.activation_processes = fences.activation_processes
                member.observer_cursor = fences.observer_cursor
                member.tool_mark_reader = fences.tool_mark_reader
                member.window = fences.member_window(
                    checkpoint_interval_s=self._checkpoint_interval_s
                )
        if not admitted:
            self._unwind_unadmitted_turn(group, member, turn, fences)
            raise SessionLeaseLost("shared sandbox lifecycle changed during turn admission")
        for pending in held_inputs:
            # The caller reads the turn's stream only once this returns.
            turn.inject_before_stream(pending.text, message_id=pending.message_id)
        return turn

    def _turn_admissible_locked(
        self, fence: Fence, token: str, transport: ResidentTransport[DialectRuntime]
    ) -> bool:
        """Whether a turn armed under ``fence`` may still start on the member's ``transport``."""
        member = fence.member
        return (
            self._state.fenced_locked(fence)
            and fence.group.life.stop is None
            and member.lease_token == token
            and member.transport is transport
        )

    def _unwind_unadmitted_turn(
        self,
        group: _Group,
        member: _Member,
        turn: HarnessTurn[DialectRuntime],
        fences: TurnFences,
    ) -> None:
        """Stop a started turn admission refused, then release its member lock."""
        with contextlib.suppress(Exception):
            turn.interrupt()
        fences.close_unadmitted(self._manager, group.spec)
        with contextlib.suppress(Exception):
            self._manager.reap_member_processes_except(
                group.spec,
                slot_id=member.resident_slot_id,
                user_uid=MEMBER_UID_BASE + member.resident_slot_id,
                user_gid=self._manager.backend.gid,
                baseline=fences.activation_processes,
                resident=fences.resident_processes,
            )
        member.turn_lock.release()

    def _take_held_inputs(self, thread_id: str, owner: str | None) -> list[PendingInput]:
        """Remove and return what was held for ``owner``'s turn; drop the rest."""
        now = self._state.clock()
        return [
            held.pending
            for held in self._state.held_inputs.pop(thread_id, [])
            if held.owner == owner and now - held.held_at < HELD_INPUT_TTL_S
        ]

    def complete_turn(
        self,
        thread_id: str,
        token: str,
        turn: HarnessTurn[DialectRuntime],
    ) -> SharedTurnTelemetry:
        """Close observation, then enforce and release the activation boundary.

        A turn whose process a residency loss closed takes its activation with it.
        """
        with self._state.lock:
            group, member = self._state.leased_member(thread_id, token)
            if member.current_turn is not turn:
                raise SessionLeaseLost("member turn generation is stale")
            slot_id = member.resident_slot_id
            activation_processes = member.activation_processes
            observer_cursor = member.observer_cursor
            tool_mark_reader = member.tool_mark_reader
            window = member.window
            running_on = member.transport
            resident_processes = None if running_on is None else running_on.resident_processes
            closing_census = window.number_closing_census() if window is not None else 0
        # The closing census must land inside the journal slice the observation freezes.
        if window is not None:
            window.sampler.sample(window.handle, closing_census)
        # Closed before the reaper and permission normalizer below: those platform processes
        # must not be billed to the tool call they clean up after.
        observation = self._finish_guest_observation(group, observer_cursor)
        turn_resources = self._freeze_turn_window(thread_id, token, window, observation)
        telemetry = SharedTurnTelemetry(
            observation=observation,
            tool_marks=(
                tuple(tool_mark_reader.read() if tool_mark_reader is not None else ())
                + observation.tool_marks
            ),
            turn_resources=turn_resources,
        )
        commands_left = turn.commands_left()
        boundary_error = self._enforce_activation_boundary(
            group,
            thread_id,
            slot_id=slot_id,
            activation_processes=activation_processes,
            resident_processes=resident_processes,
            commands_left=commands_left,
            cli_ended=_known_to_have_ended(running_on),
        )
        detached = False
        lost_turn: _LostTurn | None = None
        try:
            with self._state.lock:
                _, member = self._state.leased_member(thread_id, token)
                if member.current_turn is not turn:
                    raise SessionLeaseLost("member turn generation is stale")
                if commands_left is not CommandsLeft.NONE:
                    # They end with the CLI at the latest, and until then nothing says when.
                    group.history.opened(thread_id)
                # From here this call owns the member lock's release.
                member.clear_turn()
                detached = True
                if member.lost_turn is not None and member.lost_turn.turn is turn:
                    lost_turn = member.lost_turn
                    member.lost_turn = None
                transport = member.transport
                self._record_boundary_state_locked(
                    member,
                    boundary_error,
                    thread_id=thread_id,
                    slot_id=slot_id,
                    activation_processes=activation_processes,
                )
        finally:
            if detached:
                member.turn_lock.release()
        if boundary_error is not None and transport is not None:
            with contextlib.suppress(Exception):
                transport.close()
        if lost_turn is not None:
            # A lease that took on a newer process since keeps it.
            with contextlib.suppress(SessionLeaseLost):
                self.abandon(thread_id, token, lost=True, residency=lost_turn.residency)
        if boundary_error is not None:
            raise SharedTurnBoundaryError(
                f"shared member activation boundary failed: {boundary_error}",
                telemetry,
            ) from boundary_error
        return telemetry

    def _freeze_turn_window(
        self,
        thread_id: str,
        token: str,
        window: MemberWindow | None,
        observation: GuestObservation,
    ) -> dict[str, Any] | None:
        """Close the member window, if this turn opened one, at its last report."""
        if window is None:
            return None
        with self._state.lock:
            self._state.leased_member(thread_id, token)
            window.report_seq += 1
            final_sequence = window.report_seq
        return window.freeze(observation, final_sequence)

    @staticmethod
    def _record_boundary_state_locked(
        member: _Member,
        boundary_error: Exception | None,
        *,
        thread_id: str,
        slot_id: int,
        activation_processes: tuple[tuple[int, int], ...] | None,
    ) -> None:
        """Set the member's resident state after its activation boundary."""
        transport = member.transport
        if boundary_error is not None:
            member.transport = None
            member.resident_state = "restarting"
        elif transport is None or not transport.alive:
            member.resident_state = "restarting"
            logger.warning(
                "shared member resident transport exited across activation boundary",
                extra={
                    "event": "shared_member_transport_exited",
                    "thread_id": thread_id,
                    "resident_slot_id": slot_id,
                    "activation_processes": activation_processes,
                },
            )
        else:
            member.resident_state = "live"

    def _finish_guest_observation(
        self, group: _Group, observer_cursor: GuestObserverCursor | None
    ) -> GuestObservation:
        """Close the turn's guest process observation, or say why there is none."""
        if self._manager.backend.runtime != KATA_RUNTIME:
            return GuestObservation.unavailable("sandbox is not a Kata guest")
        try:
            observation = self._manager.finish_guest_observation(group.spec, observer_cursor)
        except Exception as exc:
            observation = GuestObservation.unavailable(str(exc))
        return replace(observation, source=observation.source or GUEST_OBSERVER_SOURCE)

    def _enforce_activation_boundary(
        self,
        group: _Group,
        thread_id: str,
        *,
        slot_id: int,
        activation_processes: tuple[tuple[int, int], ...] | None,
        resident_processes: tuple[tuple[int, int], ...] | None,
        commands_left: CommandsLeft,
        cli_ended: bool,
    ) -> Exception | None:
        """Reap the member's leftover processes and normalize its files.

        Commands the turn says it left in the background and an open sign-in keep running. Once the
        CLI has ended no command does, those of earlier turns included: spared by the census alone,
        one that starts processes of its own would hold up the reaper until it gives up. Returns
        the failure: the caller must still detach the turn before it fails closed.
        """
        try:
            if activation_processes is None:
                raise SandboxError("member activation process baseline is missing")
            if cli_ended:
                self._manager.reap_member_processes_except(
                    group.spec,
                    slot_id=slot_id,
                    user_uid=MEMBER_UID_BASE + slot_id,
                    user_gid=self._manager.backend.gid,
                    baseline=(),
                    # A sign-in in the Terminal stays, also one from before the first prompt, which
                    # the census names beside the CLI. The CLI itself has ended.
                    resident=(),
                )
            elif commands_left is CommandsLeft.NONE or resident_processes is None:
                self._manager.reap_member_processes_except(
                    group.spec,
                    slot_id=slot_id,
                    user_uid=MEMBER_UID_BASE + slot_id,
                    user_gid=self._manager.backend.gid,
                    baseline=activation_processes,
                    resident=resident_processes,
                )
            else:
                self._manager.reap_member_processes_leaving_commands(
                    group.spec,
                    slot_id=slot_id,
                    user_uid=MEMBER_UID_BASE + slot_id,
                    user_gid=self._manager.backend.gid,
                    resident=resident_processes,
                    baseline=activation_processes,
                    started_too=commands_left is CommandsLeft.ALL,
                )
            self._manager.normalize_member_files(
                group.spec,
                slot_id=slot_id,
                user_uid=MEMBER_UID_BASE + slot_id,
                user_gid=self._manager.backend.gid,
            )
        except Exception as exc:
            logger.warning(
                "shared member activation boundary failed for %s: %s",
                thread_id,
                exc,
                extra={
                    "event": "shared_member_activation_boundary_failed",
                    "thread_id": thread_id,
                    "resident_slot_id": slot_id,
                },
                exc_info=True,
            )
            return exc
        return None

    def interrupt(self, thread_id: str, token: str) -> None:
        """Interrupt the exact member activation, leaving siblings untouched."""
        with self._state.lock:
            _, member = self._state.leased_member(thread_id, token)
            turn = member.current_turn
        if turn is not None:
            turn.interrupt()

    def stop_turn(self, thread_id: str, *, owner: str) -> bool:
        """Interrupt the running turn of the attempt ``owner``; False when there is none."""
        with self._state.lock:
            turn = self._question_turn(thread_id, owner)
        if turn is None:
            remember_stop(self._state, thread_id, owner)
            return False
        turn.interrupt()
        return True

    def inject_input(
        self, thread_id: str, *, owner: str, message_id: str, text: str
    ) -> InputOutcome:
        """Hand the owner's message to this member's turn, running or about to.

        ``owner`` (``attempt:<id>``) is the fence: a message meant for one attempt never
        reaches a later one. A turn that has not started here gets it when it starts; one that
        never does leaves it to the control plane.
        """
        with self._state.lock:
            group = self._state.members.get(thread_id)
            member = group.members.get(thread_id) if group is not None else None
            turn = (
                member.current_turn if member is not None and member.lease_owner == owner else None
            )
            if turn is None:
                now = self._state.clock()
                held = [
                    entry
                    for entry in self._state.held_inputs.get(thread_id, [])
                    if now - entry.held_at < HELD_INPUT_TTL_S
                ]
                # An earlier attempt's copy is not this one's: that attempt may have ended.
                if all(
                    (entry.owner, entry.pending.message_id) != (owner, message_id) for entry in held
                ):
                    held.append(_HeldInput(owner, PendingInput(message_id, text), now))
                self._state.held_inputs[thread_id] = held
                return InputOutcome(True)
        return turn.inject(text, message_id=message_id)

    def _question_turn(self, thread_id: str, owner: str) -> HarnessTurn[DialectRuntime] | None:
        """Find the owner's active turn while the lifecycle lock is held."""
        group = self._state.members.get(thread_id)
        member = group.members.get(thread_id) if group is not None else None
        if (
            group is None
            or group.life.stop is not None
            or member is None
            or not member.lease_token
            or member.lease_owner != owner
            or not owner.startswith("attempt:")
            or not owner.removeprefix("attempt:")
            or member.transport is None
            or not member.transport.alive
        ):
            return None
        return member.current_turn

    def pending_questions(self, thread_id: str, *, owner: str) -> builtins.list[dict[str, Any]]:
        """Read only questions belonging to the control plane's active attempt."""
        with self._state.lock:
            turn = self._question_turn(thread_id, owner)
            return [] if turn is None else turn.pending_questions()

    def answer_question(
        self,
        thread_id: str,
        *,
        owner: str,
        request_id: str,
        answers: dict[str, builtins.list[str]],
        reject: bool = False,
    ) -> InputOutcome:
        """Answer the owner's current turn; never retain replies for another turn.

        The claim consumes the request under the lifecycle lock, fencing duplicates while the
        native transport's I/O, made without the lock, is blocked.
        """
        with self._state.lock:
            turn = self._question_turn(thread_id, owner)
            if turn is None:
                return InputOutcome(False, INPUT_TURN_ENDED)
            claim = turn.claim_question_answer(request_id, answers, reject=reject)
            if isinstance(claim, InputOutcome):
                return claim
        return turn.deliver_question_answer(claim)

    def abort_turn(
        self,
        thread_id: str,
        token: str,
        turn: HarnessTurn[DialectRuntime],
    ) -> SharedTurnTelemetry:
        """Fence a turn whose sandbox manager stream disappeared before its result.

        The member's transport is closed as the hard boundary: the native turn and the member
        lock would otherwise stay alive forever.
        """
        with self._state.lock:
            _, member = self._state.leased_member(thread_id, token)
            if member.current_turn is not turn:
                raise SessionLeaseLost("member turn generation is stale")
            transport = member.transport
        with contextlib.suppress(Exception):
            turn.interrupt()
        if transport is not None:
            with contextlib.suppress(Exception):
                transport.close()
        return self.complete_turn(thread_id, token, turn)

    def _replayed_settlement(
        self,
        member: _Member,
        token: str,
        *,
        job_id: str,
        context_status: ContextStatus,
    ) -> SharedSessionDescriptor | None:
        """Return the last acknowledged boundary when this exact request is replayed.

        Every field the caller fenced on must still match, and no successor may own the member.
        """
        receipt = member.settlement_receipt
        if (
            receipt is None
            or not secrets.compare_digest(receipt[0], token)
            or receipt[1].last_settled_job_id != job_id
            or receipt[1].context_status != context_status
            or member.lease_token is not None
            or member.current_turn is not None
            or member.context_status == "lost"
            or member.last_settled_job_id != job_id
            or member.activation_generation != receipt[1].activation_generation
            or member.native_session_id != receipt[1].native_session_id
        ):
            return None
        return receipt[1]

    def kept_login(
        self, thread_id: str, token: str, *, mark: str | None = None, over: str = ""
    ) -> KeptLoginCopy | None:
        """A leased member's changed login, or none (:func:`.kept_logins.leased_kept_login`)."""
        return leased_kept_login(self._state, self._manager, thread_id, token, mark=mark, over=over)

    def new_sign_in(self, thread_id: str, *, runtime_id: str, slot_id: int) -> KeptLoginCopy | None:
        """Take the sign-in the owner just made in a member's Terminal."""
        return take_new_sign_in(
            self._state,
            self._manager,
            thread_id,
            runtime_id=runtime_id,
            slot_id=slot_id,
        )

    def native_memories(self, thread_id: str, token: str) -> builtins.list[NativeMemoryNote]:
        """The notes a leased member's CLI keeps in the sandbox, read between its turns."""
        return leased_member_notes(self._state, self._manager, thread_id, token)

    def settle(
        self,
        thread_id: str,
        token: str,
        *,
        job_id: str,
        context_status: ContextStatus,
    ) -> SharedSessionDescriptor:
        """Settle one member while retaining its healthy live process."""
        with self._state.lock:
            group, member = self._state.member(thread_id)
            replay = self._replayed_settlement(
                member, token, job_id=job_id, context_status=context_status
            )
            if replay is not None:
                return replay
            group, member = self._state.leased_member(thread_id, token)
            if member.current_turn is not None:
                raise SessionBusy("cannot settle a member while its turn is running")
            if member.transport is None or not member.transport.alive:
                self._log_unavailable_transport_locked(thread_id, member)
                raise SandboxError("cannot settle without a live resident transport")
            member.native_session_id = self._settled_session_id(member, member.transport)
            member.last_settled_job_id = job_id
            member.context_status = context_status
            # The native locator is recorded before a retry-affected CLI is retired.
            retiring = member.transport if member.transport.retire_after_turn else None
            retire_later: ResidentTransport[DialectRuntime] | None = None
            retire_key = f"retire:{thread_id}"
            if retiring is None:
                member.resident_state = "live"
            else:
                member.transport = None
                member.resident_state = "restarting"
                # Retiring waits for the CLI to flush, so it runs outside this lock. Meanwhile
                # the member lock keeps the next process from resuming that history, and the
                # group stays busy so no capture freezes the CLI mid-flush. Whoever holds the
                # member lock already waits for this one, so then the CLI retires here, and only
                # its commands end outside: that spares a CLI the holder has started since.
                if member.turn_lock.acquire(blocking=False):
                    retire_later = retiring
                    group.operation_tokens[retire_key] = thread_id
                else:
                    self._retire(retiring.close_cli, thread_id)
            member.lease_token = None
            group.history.use()
            member.lease_owner = None
            self._state.arm_idle_if_quiescent(group)
            descriptor = self._state.descriptor(group, member)
            member.settlement_receipt = (token, descriptor)
        if retire_later is not None:
            try:
                self._retire(retire_later.close, thread_id)
            finally:
                with self._state.lock:
                    group.operation_tokens.pop(retire_key, None)
                    self._state.arm_idle_if_quiescent(group)
                member.turn_lock.release()
        elif retiring is not None:
            retiring.end_left_commands()
        return descriptor

    @staticmethod
    def _log_unavailable_transport_locked(thread_id: str, member: _Member) -> None:
        """Log why the member has no live transport to settle with."""
        diagnostic = "" if member.transport is None else member.transport.stderr_text()
        exit_code = None if member.transport is None else member.transport.exit_code
        logger.warning(
            "shared member resident transport is unavailable before settlement (exit_code=%s)",
            exit_code,
            extra={
                "event": "shared_member_transport_unavailable_before_settlement",
                "thread_id": thread_id,
                "resident_slot_id": member.resident_slot_id,
            },
        )
        if diagnostic:
            logger.warning(
                "shared member resident transport exited before settlement: %s",
                diagnostic,
                extra={
                    "event": "shared_member_transport_exited_before_settlement",
                    "thread_id": thread_id,
                    "resident_slot_id": member.resident_slot_id,
                },
            )

    @staticmethod
    def _settled_session_id(member: _Member, transport: ResidentTransport[DialectRuntime]) -> str:
        """Return the native session the live transport settles, refusing any mismatch."""
        settled_session_id = transport.native_session_id
        if not settled_session_id:
            raise SandboxError("resident transport did not report a native session id")
        if member.native_session_id and settled_session_id != member.native_session_id:
            raise SandboxError("resident transport settled a different native session")
        return settled_session_id

    @staticmethod
    def _retire(close: Callable[[], None], thread_id: str) -> None:
        """Close a settled member's CLI; the settlement stands whatever the close says.

        A process whose exit is unconfirmed is left to the member's next launch, which reaps.
        """
        try:
            close()
        except Exception as exc:
            logger.warning(
                "retiring shared member CLI did not confirm its exit",
                extra={
                    "event": "shared_member_retire_close_failed",
                    "thread_id": thread_id,
                    "error_type": _safe_error_type(exc),
                },
            )

    def abandon(
        self,
        thread_id: str,
        token: str,
        *,
        lost: bool,
        residency: tuple[str, int] | None = None,
    ) -> SharedSessionDescriptor:
        """Release one failed member; restart/lose it without killing siblings.

        ``residency`` releases the lease only while it still names that residency.
        """
        with self._state.lock:
            group, member = self._state.leased_member(thread_id, token)
            if residency is not None and member.lease_residency != residency:
                return self._state.descriptor(group, member)
            turn = member.current_turn
            # This teardown ends the activation itself; the turn's close must not.
            member.lost_turn = None
        if turn is not None:
            with contextlib.suppress(Exception):
                turn.interrupt()
            with contextlib.suppress(Exception):
                self.complete_turn(thread_id, token, turn)
        with self._state.lock:
            group, member = self._state.leased_member(thread_id, token)
            if residency is not None and member.lease_residency != residency:
                return self._state.descriptor(group, member)
            transport = member.transport
            observer_cursor = member.observer_cursor
            # Only an admitted turn's acquisition is this teardown's to release: a resident
            # start, a turn in admission and a fork each release their own, and releasing
            # theirs would let a second launch or turn run beside it.
            release_turn_lock = member.current_turn is not None
            member.transport = None
            member.clear_turn()
            member.lease_token = None
            group.history.use()
            member.lease_owner = None
            # A stale acknowledgement must not replay against what the restart leaves behind.
            member.settlement_receipt = None
            if lost:
                member.lose()
            else:
                member.resident_state = "restarting" if member.native_session_id else "stopped"
            self._state.arm_idle_if_quiescent(group)
            descriptor = self._state.descriptor(group, member)
        if transport is not None:
            with contextlib.suppress(Exception):
                transport.close()
        if observer_cursor is not None:
            with contextlib.suppress(Exception):
                self._manager.finish_guest_observation(group.spec, observer_cursor)
        if release_turn_lock:
            with contextlib.suppress(RuntimeError):
                member.turn_lock.release()
        return descriptor

    def residency_lost(
        self,
        thread_id: str,
        *,
        generation: int,
    ) -> SharedSessionDescriptor:
        """Close only the process whose renewable grant fence was rejected.

        The activation that took that process on ends with it: nothing else may be left to
        settle it, and its lease would keep the group busy for good. The context is lost only if
        that activation prompted the CLI. A running turn stays with its stream, and the
        activation ends once that turn is closed, by the sweep if need be.
        An activation that is replacing the process under a newer residency keeps its lease.
        """
        with self._state.lock:
            group, member = self._state.member(thread_id)
            if member.residency_generation != generation:
                return self._state.descriptor(group, member)
            turn = member.current_turn
            transport = member.transport
            lease_token = member.lease_token
            # The lease whose activation took this process on, if any.
            taken_by = (
                lease_token
                if lease_token is not None and member.lease_residency == (lease_token, generation)
                else None
            )
            ended_lease = taken_by if turn is None else None
            if taken_by is not None and turn is not None:
                member.lost_turn = _LostTurn(turn, (taken_by, generation), self._state.clock())
            # An active observation belongs to the turn, whose events must still reach the
            # caller: drain only a cursor with no turn left to own it.
            orphaned_observer_cursor = None
            orphaned_window = None
            if turn is None:
                orphaned_observer_cursor = member.observer_cursor
                member.observer_cursor = None
                member.tool_mark_reader = None
                # Nothing else is left to close the window, which would go on measuring.
                orphaned_window = member.window
                member.window = None
            member.transport = None
            member.residency_generation = 0
            member.resident_state = "restarting" if member.native_session_id else "stopped"
        if turn is not None:
            with contextlib.suppress(Exception):
                turn.interrupt()
        if transport is not None:
            with contextlib.suppress(Exception):
                transport.close()
        if orphaned_window is not None:
            orphaned_window.close()
        if orphaned_observer_cursor is not None:
            with contextlib.suppress(Exception):
                self._manager.finish_guest_observation(group.spec, orphaned_observer_cursor)
        if ended_lease is not None:
            # A settlement or abandon that released the lease meanwhile ended it already.
            ended, lost = (ended_lease, generation), member.prompted_lease == ended_lease
            with contextlib.suppress(SessionLeaseLost):
                return self.abandon(thread_id, ended_lease, lost=lost, residency=ended)
        with self._state.lock:
            return self._state.descriptor(group, member)

    def close_lost_turns(self) -> None:
        """End each activation whose lost turn its stream has not closed in time."""
        now = self._state.clock()
        due: builtins.list[tuple[str, tuple[str, int]]] = []
        with self._state.lock:
            for group in self._state.groups.values():
                for member in group.members.values():
                    lost = member.lost_turn
                    if lost is None:
                        continue
                    if (
                        member.current_turn is not lost.turn
                        or member.lease_token != lost.residency[0]
                    ):
                        member.lost_turn = None
                    elif now - lost.lost_at >= LOST_TURN_GRACE_S:
                        due.append((member.thread_id, lost.residency))
        for thread_id, residency in due:
            try:
                self.abandon(thread_id, residency[0], lost=True, residency=residency)
            except SandboxError:
                # The activation ended some other way meanwhile.
                continue
            except Exception as exc:
                logger.error(
                    "lost shared member turn could not be closed",
                    extra={
                        "event": "shared_member_lost_turn_close_failed",
                        "thread_id": thread_id,
                        "error_type": _safe_error_type(exc),
                    },
                )

    def _cli_container_ended(self, group: _Group, member: _Member) -> ChatSandboxInspection | None:
        """What ``member.cli_container`` was, if the member's CLI ended with that container's run.

        Under Kata a ``docker exec`` client goes on waiting after its container was killed or
        stopped, so the transport reads as alive in a container that was started again since.
        """
        with self._state.lock:
            ran, known = member.cli_container, group.inspection
        if ran is None or not container_has_ended(ran, known):
            return None
        return ran if container_has_ended(ran, self._state.container_now(group)) else None

    def ensure_transport(
        self,
        group: _Group,
        member: _Member,
        launch: ResidentLaunch,
        *,
        observer: StageRecorder | None = None,
        lease_token: str | None = None,
        borrow_only: bool = False,
        deadline: float | None = None,
    ) -> str:
        """Open or reuse this member's transport, reporting which one it was.

        ``lease_token`` names the activation a leased caller opens it for; a fork opens its
        unleased source and target without one. ``borrow_only`` marks a probe, which carries
        none of the residency's credentials: a process it opened would run without them.
        ``deadline`` is when an unanswering CLI is given up (:meth:`ResidentTransportFactory.open`).
        """
        ended_in = self._cli_container_ended(group, member)
        with self._state.lock:
            current_group, current_member = self._state.member(member.thread_id)
            if current_group is not group or current_member is not member:
                raise SessionLeaseLost("member identity changed before process launch")
            if lease_token is not None and member.lease_token != lease_token:
                raise SessionLeaseLost("shared member activation lease is stale")
            group.lifecycle.admit(Operation.MUTATION)
            # An omitted locator must not turn a restart into a fresh chat.
            if member.native_session_id:
                if (
                    launch.native_session_id
                    and launch.native_session_id != member.native_session_id
                ):
                    raise SandboxError("activation requested a different native session")
                launch = replace(launch, native_session_id=member.native_session_id)
            fence = Fence.of(group, member)
            current = member.transport
            ended = ended_in is not None and member.cli_container is ended_in
            same_residency = (
                current is not None
                and current.launch.residency_generation == launch.residency_generation
            )
            if (
                current is not None
                and not ended
                and current.alive
                and current.compatible_with(launch)
                and same_residency
                and current.reserve()
            ):
                if launch.residency_generation:
                    member.residency_generation = launch.residency_generation
                member.resident_state = "live"
                if lease_token is not None:
                    member.lease_residency = (lease_token, member.residency_generation)
                return "reuse"
            self._refuse_unearned_replacement(
                None if ended else current,
                launch,
                same_residency=same_residency,
                borrow_only=borrow_only,
            )
            member.transport = None
            member.resident_state = "restarting" if member.native_session_id else "starting"
        if current is not None:
            with contextlib.suppress(Exception):
                current.close()
        container = self._state.container_now(group)
        with substage(observer, "cli_spawn"):
            transport = self._transport_factory.open(
                group.spec, launch, deadline=deadline, sign_in_open=member.open_sign_ins > 0
            )
        self._refuse_unfenced_process(transport, launch)
        with self._state.lock:
            launch_invalid = (
                not self._state.fenced_locked(fence)
                or group.life.stop is not None
                or (lease_token is not None and member.lease_token != lease_token)
            )
            if not launch_invalid:
                self._install_transport_locked(member, transport, launch, lease_token)
                member.cli_container = container
                group.history.closed(member.thread_id)
        if launch_invalid:
            with contextlib.suppress(Exception):
                transport.close()
            raise SessionLeaseLost("shared sandbox lifecycle changed during process launch")
        return "resume" if launch.native_session_id else "new"

    @staticmethod
    def _refuse_unearned_replacement(
        current: ResidentTransport[DialectRuntime] | None,
        launch: ResidentLaunch,
        *,
        same_residency: bool,
        borrow_only: bool,
    ) -> None:
        """Refuse a launch that may not open a process in place of the member's.

        A probe borrows the live process or nothing, so a HOT hit never rotates the residency
        grant. A launch with neither a key nor its owner's own sign-in cannot open a process,
        so it is refused before the live one is closed. Messages name what differs, never its
        value.
        """
        if current is None or not current.alive:
            if borrow_only:
                raise SandboxError("no live resident process to borrow")
            return
        if borrow_only or not (launch.credential or launch.inference_subscription):
            raise SandboxError(probe_refusal_message(current, launch, same_residency))

    @staticmethod
    def _refuse_unfenced_process(
        transport: ResidentTransport[DialectRuntime], launch: ResidentLaunch
    ) -> None:
        """Close and refuse a new process that resumed another session or has no fence."""
        observed = transport.native_session_id
        if launch.native_session_id and observed and observed != launch.native_session_id:
            with contextlib.suppress(Exception):
                transport.close()
            raise SandboxError("resident transport resumed a different native session")
        if launch.residency_generation <= 0:
            with contextlib.suppress(Exception):
                transport.close()
            raise SandboxError("a new resident process needs a residency generation fence")

    @staticmethod
    def _install_transport_locked(
        member: _Member,
        transport: ResidentTransport[DialectRuntime],
        launch: ResidentLaunch,
        lease_token: str | None,
    ) -> None:
        """Make a freshly opened process the member's live transport."""
        member.transport = transport
        member.process_generation += 1
        member.residency_generation = launch.residency_generation
        if lease_token is not None:
            member.lease_residency = (lease_token, launch.residency_generation)
        member.native_session_id = transport.native_session_id or member.native_session_id
        # Only a process that accepts another turn is "live"; this one just opened.
        member.context_status = "restored" if launch.native_session_id else "new"
        member.resident_state = "live"

    @staticmethod
    def _lease(
        group: _Group,
        member: _Member,
        *,
        facts: SandboxActionFacts,
        recorder: StageRecorder | None,
        call_id: str | None,
        network_verified: bool = False,
    ) -> SharedSessionLease:
        """Build the caller's receipt, including what this call did to the container."""
        assert member.lease_token is not None
        return SharedSessionLease(
            thread_id=member.thread_id,
            origin_thread_id=group.spec.thread_id,
            sandbox_id=group.spec.sandbox_id,
            container_id=group.inspection.container_id,
            container_name=group.inspection.name,
            token=member.lease_token,
            activation_generation=member.activation_generation,
            process_generation=member.process_generation,
            context_status=member.context_status,
            resident_state=member.resident_state,
            resident_slot_id=member.resident_slot_id,
            container_action=facts.container_action,
            stages=list(recorder.stages) if recorder is not None else [],
            profiling_call_id=call_id,
            profiling_recorded=recorder is not None,
            profiling_truncated=recorder is not None and recorder.stopped_early(),
            network_verified=network_verified,
            environment_snapshot_id=(
                group.inspection.labels.get(SNAPSHOT_LABEL, "").partition(":")[2] or None
            ),
            environment_snapshot_failure=group.environment_snapshot_failure,
        )
