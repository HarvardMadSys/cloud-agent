"""In-memory ownership the supervisor's components share: one lock over every group.

The lock protects in-memory ownership only: Docker, marker and archive I/O run without it, and
their results are revalidated under it.
"""

from __future__ import annotations

import contextlib
import secrets
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Any, Final

from cloud_agent_host.container.chat_sandbox import (
    ChatSandboxInspection,
    ChatSandboxManager,
    ChatSandboxSpec,
    ChatSandboxStatus,
    RetainedChatLost,
)
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.session_lifecycle import (
    ActivationUnknown,
    SessionBusy,
    SessionInTransition,
    SessionLeaseLost,
    conflict_deadline,
)
from cloud_agent_host.supervisor.group_history import GroupHistory
from cloud_agent_host.supervisor.group_lifecycle import GroupLifecycle, Operation
from cloud_agent_host.supervisor.group_lifecycle_state import GroupLifecycleState, RunLabel

if TYPE_CHECKING:
    import builtins
    from collections.abc import Callable, Iterator

    from cloud_agent_host.drivers import DialectRuntime, HarnessTurn, PendingInput
    from cloud_agent_host.observe.guest_observer import GuestObserverCursor
    from cloud_agent_host.observe.member_window_census import MemberWindow
    from cloud_agent_host.observe.tool_windows import ToolMarkReader
    from cloud_agent_host.resident_transport import ResidentTransport
    from cloud_agent_host.supervisor.group_archive_policy import GroupArchivePolicy
    from cloud_agent_host.supervisor.unresumed_writers import UnresumedWriters
    from cloud_agent_host.supervisor.workspace_copy import CopyReceipt
    from cloud_agent_shared.sandbox_manager_wire import ContextStatus, ResidentState


class _SameRun(Enum):
    """A start that finishes one a request already admitted, under its fence."""

    SAME_RUN = "same_run"


_SAME_RUN: Final = _SameRun.SAME_RUN

#: How long a caller that removes a container waits for the retry of its checkpoint to end.
CHECKPOINT_RETRY_END_S: Final = 5.0


def container_has_ended(ran: ChatSandboxInspection, now: ChatSandboxInspection | None) -> bool:
    """Whether the container ``ran`` shows has stopped since, or was stopped and started again.

    Only the same container can tell. One that is missing or replaced is a lost sandbox.
    """
    if now is None or now.container_id != ran.container_id:
        return False
    if now.status in (ChatSandboxStatus.STOPPED, ChatSandboxStatus.DEAD):
        return True
    return now.running and bool(ran.started_at) and now.started_at not in ("", ran.started_at)


@dataclass(frozen=True)
class SharedMemberManifest:
    """Durable fields needed to reconstruct one group membership: the wire's ``SharedMember``."""

    thread_id: str
    native_session_id: str | None = None
    context_status: ContextStatus = "new"
    activation_generation: int = 0
    process_generation: int = 0
    residency_generation: int = 0
    resident_state: ResidentState = "stopped"
    resident_slot_id: int | None = None
    last_settled_job_id: str | None = None


@dataclass(frozen=True)
class SharedSessionLease:
    """Receipt proving one caller owns one member activation, not the group."""

    thread_id: str
    origin_thread_id: str
    sandbox_id: str
    container_id: str
    container_name: str
    token: str
    activation_generation: int
    process_generation: int
    context_status: ContextStatus
    resident_state: ResidentState
    resident_slot_id: int
    #: What this activation did to the container (``SandboxActionFacts.container_action``).
    container_action: str = "unknown"
    #: Sub-stage durations measured in this process, if it is part of an experiment.
    stages: list[dict[str, Any]] = field(default_factory=list)
    #: Which caller call this answers, echoed back.
    profiling_call_id: str | None = None
    #: Whether this process finished collecting for that call, even with nothing to time.
    profiling_recorded: bool = False
    #: Whether that collection was cut short by this process's own deadline.
    profiling_truncated: bool = False
    #: Whether this call proved the group bridge, a proof the turn's commands rely on.
    network_verified: bool = False
    #: The installation snapshot the group's container was created from.
    environment_snapshot_id: str | None = None
    #: Why a snapshot handed for this group was not used: ``unavailable`` or ``invalid``.
    environment_snapshot_failure: str | None = None


@dataclass(frozen=True)
class SharedSessionDescriptor:
    """Docker group plus one member's independently fenced process state."""

    thread_id: str
    origin_thread_id: str
    sandbox_id: str
    generation: int
    container_id: str
    container_name: str
    docker_status: str
    running: bool
    group_busy: bool
    busy: bool
    terminal_count: int
    operation_count: int
    snapshotting: bool
    activation_generation: int
    process_generation: int
    residency_generation: int
    resident_state: ResidentState
    resident_slot_id: int
    last_settled_job_id: str | None
    native_session_id: str | None
    idle_deadline_monotonic: float | None
    context_status: ContextStatus
    #: What the resident call did to the member's CLI process: ``reuse``, ``resume`` or ``new``.
    resident_action: str = "unknown"
    stages: list[dict[str, Any]] = field(default_factory=list)
    #: See :class:`SharedSessionLease`.
    profiling_call_id: str | None = None
    profiling_recorded: bool = False
    profiling_truncated: bool = False
    #: A lifecycle check or final archive is queued, running, or needs retry.
    lifecycle_pending: bool = False
    #: The archive or deletion request that holds the stopped group, and makes it busy.
    archive_request_id: str | None = None


@dataclass(frozen=True, eq=False)
class _LostTurn:
    """A running turn whose process a residency loss closed.

    ``residency`` is the lease and the generation the loss named.
    """

    turn: HarnessTurn[DialectRuntime]
    residency: tuple[str, int]
    lost_at: float


@dataclass
class _Member:
    thread_id: str
    native_session_id: str | None = None
    context_status: ContextStatus = "new"
    activation_generation: int = 0
    process_generation: int = 0
    residency_generation: int = 0
    resident_state: ResidentState = "stopped"
    resident_slot_id: int = 0
    last_settled_job_id: str | None = None
    lease_token: str | None = None
    lease_owner: str | None = None
    #: The lease whose activation took on the member's process, and that process's residency
    #: generation. Losing that residency ends the activation.
    lease_residency: tuple[str, int] | None = None
    #: The lease under which a prompt was last handed to the CLI.
    prompted_lease: str | None = None
    #: The lease whose run was told its restore point, and may change the workspace since.
    history_lease: str | None = None
    #: The running turn whose process a residency loss closed; its activation ends with it.
    lost_turn: _LostTurn | None = field(default=None, repr=False)
    #: How many calls are closing the process of a run that was given up. It may change the
    #: workspace until the last of them is done.
    lost_run_closes: int = 0
    #: Whether nothing is left of the runs of this lost member. A lost member gets no other.
    lost_runs_ended: bool = False
    # Only the last completed activation can replay its acknowledgement.
    settlement_receipt: tuple[str, SharedSessionDescriptor] | None = field(default=None, repr=False)
    transport: ResidentTransport[DialectRuntime] | None = None
    #: The container ``transport`` was opened in, as it was then, or ``None`` if Docker did not say.
    cli_container: ChatSandboxInspection | None = None
    current_turn: HarnessTurn[DialectRuntime] | None = None
    #: The container the running turn began in, as it was then.
    turn_container: ChatSandboxInspection | None = None
    activation_processes: tuple[tuple[int, int], ...] | None = None
    observer_cursor: GuestObserverCursor | None = None
    tool_mark_reader: ToolMarkReader | None = None
    #: Belongs to exactly one activation, as the cursor does.
    window: MemberWindow | None = None
    turn_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    #: Held while the CLI starts, and while a new sign-in is copied out.
    login_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    #: How many sign-ins the member's terminals finished (``member_sign_ins``).
    sign_ins: int = 0
    #: How many of those its current CLI process started after.
    cli_sign_ins: int = 0
    #: The kept sign-in its current CLI process was last compared with, by SHA-256.
    cli_compared: str = ""
    #: When, on the monotonic clock, a comparison that failed may be tried again.
    cli_compare_after: float = 0.0
    #: How many sign-ins are open in the member's terminals.
    open_sign_ins: int = 0
    #: The lease owner whose attempt its owner stopped before it ran a turn here.
    stopped_owner: str | None = None

    def clear_turn(self) -> None:
        """Forget the turn, its fences and its measurement window."""
        self.current_turn = None
        self.turn_container = None
        self.activation_processes = None
        self.observer_cursor = None
        self.tool_mark_reader = None
        self.window = None

    def lose(self) -> None:
        """Mark the member's context and process lost for good."""
        self.context_status = "lost"
        self.resident_state = "lost"


#: How the token of a Fork's request begins, among a group's ``operation_tokens``.
FORK_TOKEN = "fork:"


@dataclass
class _Group:
    spec: ChatSandboxSpec
    inspection: ChatSandboxInspection
    #: Only its own ``*_locked`` transitions change it.
    life: GroupLifecycleState
    members: dict[str, _Member] = field(default_factory=dict)
    terminal_tokens: dict[str, str] = field(default_factory=dict)
    operation_tokens: dict[str, str] = field(default_factory=dict)
    #: Why the installation snapshot handed at creation was not used.
    environment_snapshot_failure: str | None = None
    environment_cancel: threading.Event | None = field(default=None, repr=False)
    environment_owner: str | None = field(default=None, repr=False)
    #: The lifecycle generation of the last admission proof, and when it began.
    network_proof: tuple[int, float] | None = None
    idle_deadline: float | None = None
    #: The last activity ``idle_deadline`` was armed from.
    idle_since: float = 0.0
    #: What a freeze stopped and nothing has resumed yet; settled before anything else runs here.
    unresumed_writers: UnresumedWriters | None = None
    fork_mutex: threading.Lock = field(default_factory=threading.Lock, repr=False)
    history: GroupHistory = field(default_factory=GroupHistory)
    #: For a sandbox this host made for a fork, what it answered once that was complete.
    copy: CopyReceipt | None = None

    @property
    def lifecycle(self) -> GroupLifecycle:
        """The admission decisions over this group's lifecycle state."""
        return GroupLifecycle(self)


@dataclass(frozen=True, eq=False)
class _LifecycleCheck:
    """Authority reserved while Docker or a durable marker is read without the lock."""

    group: _Group
    spec: ChatSandboxSpec
    container_id: str
    generation: int
    members: tuple[tuple[str, _Member], ...]


@dataclass(frozen=True, eq=False)
class Fence:
    """A member, its group and what the lock showed of them when unlocked I/O began.

    Take it under the lock before the I/O; under the lock again after it,
    :meth:`SharedSessionState.fenced_locked` says whether the I/O's result still applies.
    """

    group: _Group
    member: _Member
    generation: int
    inspection: ChatSandboxInspection

    @classmethod
    def of(cls, group: _Group, member: _Member) -> Fence:
        """Fence ``member`` of ``group`` at the group's current lifecycle; the lock is held."""
        return cls(group, member, group.life.generation, group.inspection)


@dataclass(frozen=True)
class _HeldInput:
    """A message for an owner's turn that has not started here yet."""

    owner: str
    pending: PendingInput
    held_at: float


class SharedSessionState:
    """The groups and members of one supervisor, and the one lock over them."""

    def __init__(
        self,
        manager: ChatSandboxManager,
        *,
        archive: GroupArchivePolicy,
        clock: Callable[[], float],
        idle_timeout_s: float,
    ) -> None:
        self.manager = manager
        self.archive = archive
        self.clock = clock
        #: The one group inactivity timeout, changed only under :attr:`lock`.
        self.idle_timeout_s = idle_timeout_s
        self.groups: dict[str, _Group] = {}
        self.members: dict[str, _Group] = {}
        #: Sandboxes a registration is creating outside the lock: their admission barrier.
        self.creating: set[str] = set()
        #: How many requests are being admitted to each sandbox (:meth:`admitting`).
        self._admissions: Counter[str] = Counter()
        self.held_inputs: dict[str, list[_HeldInput]] = {}
        self.lock = threading.RLock()
        self.condition = threading.Condition(self.lock)
        #: How the activation leases given out by this process begin.
        self._lease_prefix = f"{secrets.token_hex(8)}."

    def new_lease_token(self) -> str:
        """The token of a new activation lease."""
        return self._lease_prefix + secrets.token_urlsafe(32)

    def new_lifecycle(self, *, sealed_seq: int | None) -> GroupLifecycleState:
        """The lifecycle of a group this supervisor starts tracking, sealed at ``sealed_seq``."""
        return GroupLifecycleState(self.condition, run=RunLabel(sealed_seq=sealed_seq))

    @contextlib.contextmanager
    def admitting(self, sandbox_id: str) -> Iterator[None]:
        """Keep a sandbox from being stopped as idle while a request is admitted to it.

        The request starts and proves the sandbox without the lock, and only then takes what
        holds the group: its lease, its token or the exclusive workspace.
        """
        with self.lock:
            self._admissions[sandbox_id] += 1
        try:
            yield
        finally:
            with self.lock:
                self._admissions[sandbox_id] -= 1
                if not self._admissions[sandbox_id]:
                    del self._admissions[sandbox_id]

    def is_admitting_locked(self, group: _Group) -> bool:
        """Whether a request is being admitted to ``group``."""
        return group.spec.sandbox_id in self._admissions

    def holds_locked(self, group: _Group, member: _Member) -> bool:
        """Whether ``member`` is still exactly the one its thread has in ``group``."""
        return (
            self.members.get(member.thread_id) is group
            and group.members.get(member.thread_id) is member
        )

    def fenced_locked(self, fence: Fence) -> bool:
        """Whether ``fence``'s member is still its group's and no transition superseded it."""
        return (
            self.holds_locked(fence.group, fence.member)
            and fence.group.life.generation == fence.generation
        )

    def accept_observation_locked(
        self, fence: Fence, current: ChatSandboxInspection | None
    ) -> None:
        """Record ``current``, read without the lock, unless a lifecycle call superseded it.

        The member must still be its thread's; a superseded observation is dropped, unless
        the group was lost meanwhile.
        """
        group = fence.group
        current_group, current_member = self.member(fence.member.thread_id)
        if current_group is not group or current_member is not fence.member:
            raise SessionLeaseLost("shared sandbox membership changed during observation")
        if group.inspection == fence.inspection and group.life.generation == fence.generation:
            if current is None:
                self.mark_container_lost_locked(group)
                raise RetainedChatLost("shared sandbox container is missing")
            self.accept_inspection_locked(group, current)
        elif group.life.container_lost:
            raise RetainedChatLost("shared sandbox container identity was lost")

    @staticmethod
    def archive_members_locked(group: _Group) -> tuple[SharedMemberManifest, ...]:
        """Snapshot final-archive membership while the supervisor lock is held."""
        return tuple(
            SharedMemberManifest(
                thread_id=member.thread_id,
                native_session_id=member.native_session_id,
                context_status=member.context_status,
                activation_generation=member.activation_generation,
                process_generation=member.process_generation,
                residency_generation=member.residency_generation,
                resident_state=member.resident_state,
                resident_slot_id=member.resident_slot_id,
                last_settled_job_id=member.last_settled_job_id,
            )
            for member in sorted(group.members.values(), key=lambda item: item.thread_id)
        )

    @staticmethod
    def mark_container_lost_locked(group: _Group) -> None:
        """Make a same-name replacement permanently inadmissible to this group."""
        group.life.mark_lost_locked()
        group.idle_deadline = None
        for member in group.members.values():
            member.lose()

    def container_now(self, group: _Group) -> ChatSandboxInspection | None:
        """The group's container as Docker has it now, or ``None`` if Docker does not say.

        ``group.inspection`` may be older than the container's last start.
        """
        try:
            return self.manager.inspect(group.spec.container_name)
        except Exception:
            # Only tells whether a CLI's container has ended since; its stream says so too.
            return None

    def accept_inspection_locked(
        self,
        group: _Group,
        inspection: ChatSandboxInspection,
    ) -> ChatSandboxInspection:
        """Refresh status only for the immutable Docker object first adopted.

        Docker names and labels are reusable, so the container ID of the group's first
        inspection is its lifetime fence.
        """
        if inspection.container_id != group.inspection.container_id:
            self.mark_container_lost_locked(group)
            raise RetainedChatLost("shared sandbox container identity changed")
        if group.life.container_lost:
            raise RetainedChatLost("shared sandbox container identity was lost")
        group.inspection = inspection
        if not inspection.running:
            group.life.accepted_stopped_locked()
        return inspection

    def begin_lifecycle_check_locked(self, group: _Group) -> _LifecycleCheck:
        """Reserve this group, leaving the metadata lock free during external I/O."""
        group.lifecycle.admit(Operation.LIFECYCLE_CHECK)
        check = _LifecycleCheck(
            group,
            group.spec,
            group.inspection.container_id,
            group.life.advance_generation_locked(),
            tuple(group.members.items()),
        )
        group.life.begin_check_locked(check)
        return check

    def require_lifecycle_check_locked(self, check: _LifecycleCheck) -> None:
        """Reject results whose group, members or lifecycle authority was superseded."""
        group = check.group
        if (
            self.groups.get(check.spec.sandbox_id) is not group
            or group.spec != check.spec
            or group.inspection.container_id != check.container_id
            or group.life.generation != check.generation
            or group.life.check is not check
            or len(group.members) != len(check.members)
            or any(
                group.members.get(thread_id) is not member
                or self.members.get(thread_id) is not group
                for thread_id, member in check.members
            )
        ):
            raise SessionLeaseLost("shared sandbox lifecycle changed during observation")

    def end_lifecycle_check_locked(self, check: _LifecycleCheck) -> None:
        """Release only this operation's reservation, including on failure."""
        check.group.life.end_check_locked(check)

    def require_current_inspection(self, group: _Group) -> ChatSandboxInspection:
        """Inspect and accept only the exact Docker object owned by ``group``."""
        current = self.manager.inspect(group.spec.container_name)
        with self.lock:
            if current is None:
                self.mark_container_lost_locked(group)
                raise RetainedChatLost("shared sandbox container is missing")
            return self.accept_inspection_locked(group, current)

    def wait_while_locked(self, busy: Callable[[], str | None], *, deadline: float) -> None:
        """Wait on the condition while ``busy`` names a transition still in progress.

        Gives up with that name at ``deadline``. The lock is released while waiting, so the
        caller rechecks anything it read before.
        """
        while (reason := busy()) is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise SessionBusy(reason)
            self.condition.wait(timeout=min(remaining, 0.5))

    def end_checkpoint_retry_locked(self, group: _Group) -> None:
        """End a running retry of the group's checkpoint, for a caller that removes its container.

        Docker may still read the container for a commit, so this waits a little for the retry to
        end, and then refuses: the caller may ask again. The caller rechecks what it read before.
        """
        group.life.abandon_checkpoint_retry_locked()
        until = time.monotonic() + CHECKPOINT_RETRY_END_S
        while group.life.checkpoint_retry is not None:
            if (left := until - time.monotonic()) <= 0:
                raise SessionInTransition("a checkpoint of the sandbox is still ending")
            self.condition.wait(timeout=left)

    def wait_for_start_locked(
        self, group: _Group, *, retry_failed: bool = False, wait_until: float | None = None
    ) -> None:
        """Wait for a start in progress; the caller rechecks what it read before."""
        self.wait_while_locked(
            lambda: group.lifecycle.busy_reason(Operation.START_WAIT),
            deadline=conflict_deadline(wait_until),
        )
        if group.life.container_lost:
            raise RetainedChatLost("shared sandbox container identity was lost")
        if group.life.last_start_failed and not retry_failed:
            raise SandboxError("shared workspace start verification failed")

    @staticmethod
    def join_run_locked(group: _Group, start_seq: int | _SameRun | None) -> None:
        """Count a request admitted while the group runs in that run's label.

        A request without a fence leaves the run unlabelled, so its checkpoint covers nothing.
        A run with no label yet takes the request's.
        """
        if start_seq is _SAME_RUN:
            return
        group.lifecycle.admit(Operation.JOIN_RUN)
        group.life.join_run_locked(start_seq)

    def arm_idle_if_quiescent(self, group: _Group, *, last_activity: float | None = None) -> None:
        """Arm the idle deadline from ``last_activity``, or from now, if nothing holds it off.

        A lost group may still read as running; armed, the sweep would pick it on every pass.
        """
        if (
            group.lifecycle.is_quiescent()
            and group.inspection.running
            and not group.life.container_lost
            and not group.life.final_archive_pending
            and not group.life.final_archive_blocked
            and group.life.orphan is None
            and not group.life.start_completion_pending
        ):
            idle_from = self.clock() if last_activity is None else last_activity
            group.idle_since = idle_from
            group.idle_deadline = idle_from + self.idle_timeout_s
        else:
            group.idle_deadline = None

    def member(self, thread_id: str) -> tuple[_Group, _Member]:
        """The group a thread is a member of, and its member; the caller holds the lock."""
        group = self.members.get(thread_id)
        if group is None:
            raise SandboxError(f"chat {thread_id!r} has no shared sandbox membership")
        return group, group.members[thread_id]

    def leased_member(self, thread_id: str, token: str) -> tuple[_Group, _Member]:
        """As :meth:`member`, only while ``token`` is the member's activation lease."""
        group = self.members.get(thread_id)
        if group is None or not token or group.members[thread_id].lease_token != token:
            if token.startswith(self._lease_prefix):
                raise SessionLeaseLost("shared member activation lease is stale")
            # A chat whose container was not found after a restart is no member any more either.
            raise ActivationUnknown
        return group, group.members[thread_id]

    def descriptors(self, group: _Group) -> builtins.list[SharedSessionDescriptor]:
        """Describe every member of ``group``; the caller holds the lock."""
        return [self.descriptor(group, member) for member in group.members.values()]

    @staticmethod
    def descriptor(
        group: _Group,
        member: _Member,
        *,
        resident_action: str = "unknown",
        stages: builtins.list[dict[str, Any]] | None = None,
        call_id: str | None = None,
        recorded: bool = False,
        truncated: bool = False,
    ) -> SharedSessionDescriptor:
        """Describe one member with its group's Docker and lifecycle state."""
        return SharedSessionDescriptor(
            thread_id=member.thread_id,
            origin_thread_id=group.spec.thread_id,
            sandbox_id=group.spec.sandbox_id,
            generation=group.spec.generation,
            container_id=group.inspection.container_id,
            container_name=group.inspection.name,
            docker_status=group.inspection.status.value,
            running=group.inspection.running,
            group_busy=not group.lifecycle.is_quiescent(),
            lifecycle_pending=(
                group.life.check is not None
                or group.life.stop is not None
                or group.life.final_archive_pending
                or group.life.orphan is not None
            ),
            busy=member.lease_token is not None or member.current_turn is not None,
            terminal_count=sum(
                1 for owner in group.terminal_tokens.values() if owner == member.thread_id
            ),
            operation_count=sum(
                1 for owner in group.operation_tokens.values() if owner == member.thread_id
            ),
            snapshotting=group.life.exclusive is not None,
            archive_request_id=group.life.archive_request_id,
            activation_generation=member.activation_generation,
            process_generation=member.process_generation,
            residency_generation=member.residency_generation,
            resident_state=member.resident_state,
            resident_slot_id=member.resident_slot_id,
            last_settled_job_id=member.last_settled_job_id,
            native_session_id=member.native_session_id,
            idle_deadline_monotonic=group.idle_deadline,
            context_status=member.context_status,
            resident_action=resident_action,
            stages=list(stages) if stages else [],
            profiling_call_id=call_id,
            profiling_recorded=recorded,
            profiling_truncated=truncated,
        )
