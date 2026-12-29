"""Port: retained sandbox groups and the members that live in them.

Reservation, admission, settlement, and the fencing a terminal workspace
needs. The most stateful surface in the control plane.

Declared here, beside the code that calls it, so a caller depends on the
operations it needs rather than on the whole persistence surface.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from cloud_agent_shared.host_settings import (
    DEFAULT_RESIDENT_SLOTS,
    DEFAULT_SANDBOX_CPU_LIMIT,
    DEFAULT_SANDBOX_DISK_MIB,
    DEFAULT_SANDBOX_MEMORY_LIMIT,
    DEFAULT_SANDBOX_STOP_TIMEOUT_S,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import datetime

    from cloud_agent.domain.sandbox_group import ThreadSandboxRow
    from cloud_agent.domain.turn_endings import SettledOutcome


@dataclass(frozen=True, slots=True)
class LostRestorePoint:
    """The checkpoint a lost sandbox would be restored from, as its receipt records it."""

    checkpoint_id: str
    object_key: str
    version_id: str
    size_bytes: int


@dataclass(frozen=True, slots=True)
class DeletionFailureDecision:
    """Database-authoritative result of a fenced deletion failure transition."""

    recorded: bool
    retry_scheduled: bool
    retry_at: datetime | None
    terminal_reason: str | None

    def __bool__(self) -> bool:
        """Keep existing truth tests aligned with whether the fence was recorded."""
        return self.recorded


@dataclass(frozen=True, slots=True)
class TerminalControlRoute:
    """What an attached terminal's input, resize or kill needs, read at once.

    The answers of three reads for the job's owner: the job itself,
    :meth:`SandboxRepository.thread_workspace_ready`, and the host
    ``host_for_job`` names. Every other workspace request takes its group's
    state and host from here too, before it reaches the host.
    """

    thread_id: str | None
    #: Whether the chat's group lets its owner change the workspace now.
    workspace_ready: bool
    #: A settled turn's terminals still wait for the manager to resume them.
    terminal_resume_pending: bool
    #: The state of the chat's group; ``None`` when the chat has none.
    group_state: str | None
    #: Whether the group's host was removed from the pool.
    host_revoked: bool
    #: ``host`` and ``sandbox_manager_url``, as ``host_for_job`` returns them,
    #: or ``None`` when the job names no host.
    host: dict[str, Any] | None
    #: Whether the chat runs a team's environment whose owner is no longer the
    #: member who bound it: they left, or left and rejoined, or the team is gone.
    team_access_revoked: bool = False


class SandboxRepository(Protocol):
    """Port: retained sandbox groups and the members that live in them."""

    async def request_admin_delete(
        self,
        *,
        sandbox_id: str,
        generation: int,
        container_id: str | None,
        last_activity_at: datetime,
        actor_id: str,
        admin_ip: str,
        sandbox_manager_confirmed_stopped: bool = False,
        confirmed_docker_status: str | None = None,
        discard: bool = False,
        source: str = "admin",
    ) -> str:
        """Fence an idle stopped sandbox for deletion.

        A durable request closes admission before the host removes Docker. The
        default path exports and verifies an S3 archive first. ``discard``
        removes the exact stopped or dead container without uploading it. No native
        state or ledger row is removed until the host confirms that removal.
        An admin recovery may also repair a stale RUNNING row, but only after
        the API independently proves the exact host container is stopped or dead, and idle.
        ``source`` is ``system`` when it removes the sandbox of deleted chats.

        A ``cold`` group lives only in its checkpoint, so there is nothing to
        archive (``checkpoint_only``). Once the host it names is gone (removed,
        forgotten, or silent for ``SILENT_HOST_HANDOVER_SECONDS``), ``discard``
        deletes it at once without any host; until then it answers
        ``host_present``, and ``claimed`` when a host is claiming one of its
        turns to restore it.

        A group that records no container (its first turn failed before there was one, or
        its last restore failed) is deleted only by ``discard``, or without it while it has no
        checkpoint. Its host first proves that it holds none, and refuses to create one later.
        A host removed from the pool is not asked. ``container_id`` is then ``None``; any other
        deletion without one answers ``no_container``. While a chat that is not deleted waits for
        such a group, it answers ``restore_awaited`` (a checkpoint can be tried again) or
        ``turn_awaited`` (a queued message would run in it).

        ``discard`` also takes over a pending request whose archive is not stored yet, and
        answers ``archiving`` while a worker has that request. A request for an archive answers
        ``discarding`` while a discard is under way. Other results:
        ``accepted``, ``not_found``, ``stale``, ``busy`` and ``not_stopped``.
        """
        ...

    async def claim_due_admin_sandbox_deletion(
        self, *, ttl_seconds: float, packing: bool | None = None
    ) -> dict[str, Any] | None:
        """Lease one pending or archive-verified deletion, within its persisted retry budget.

        ``packing`` leases only one whose sandbox its host has yet to pack and send, which may take
        hours, or only one that needs neither.
        """
        ...

    async def update_admin_sandbox_deletion_attempt_stage(
        self,
        *,
        correlation_id: str,
        stage: str,
        sandbox_manager_status: int | None = None,
        cleanup_outcome: str | None = None,
    ) -> bool:
        """Record best-effort diagnostics without changing deletion fencing."""
        ...

    async def finish_admin_sandbox_deletion_attempt(
        self,
        *,
        correlation_id: str,
        failure_code: str,
        sandbox_manager_status: int | None,
        retry_class: str,
        cleanup_outcome: str,
    ) -> bool:
        """Settle an attempt whose claim was lost as ``lease_expired``, with sanitized details."""
        ...

    async def record_admin_sandbox_archive(
        self,
        *,
        sandbox_id: str,
        request_id: str,
        claim_token: str,
        generation: int,
        container_id: str,
        archive_key: str,
        sha256: str,
        size_bytes: int,
        archive_version_id: str | None = None,
        composite_sha256: str | None = None,
    ) -> bool:
        """Checkpoint an independently verified S3 receipt under the live worker lease.

        ``composite_sha256`` is S3's checksum of an archive stored in parts.
        """
        ...

    async def complete_admin_sandbox_deletion(
        self,
        *,
        sandbox_id: str,
        request_id: str,
        claim_token: str,
        generation: int,
        container_id: str,
        attempt_correlation_id: str | None = None,
    ) -> bool:
        """Retain the archive and ledger after an exact host deletion acknowledgement."""
        ...

    async def complete_admin_sandbox_discard(
        self,
        *,
        sandbox_id: str,
        request_id: str,
        claim_token: str,
        generation: int,
        container_id: str | None,
        attempt_correlation_id: str | None = None,
        reclaimed_quiet_seconds: float | None = None,
    ) -> bool:
        """Mark native context lost after the host removes a container with no archive.

        With ``reclaimed_quiet_seconds`` the discard finishes without that
        host, which can never confirm it: only when its provider confirmed the
        machine it ran on terminated and it has been silent that long
        (``RECLAIMED_HOST_SQL``). The container went with the machine.
        Otherwise this returns ``False`` and changes nothing. The optional
        attempt id closes the external attempt in the same fenced transition.
        """
        ...

    async def recover_reclaimed_admin_sandbox_discard(
        self, *, reclaimed_quiet_seconds: float
    ) -> bool:
        """Finish one discard whose host is gone, without spending another attempt.

        The host's machine is one its provider confirmed gone, or the group records no container
        and its host was removed from the pool.

        The provider state and quiet-host interval are checked again under the
        sandbox row lock. This recovery remains available after automatic
        retries stop, whether the bounded budget is exhausted or the failure
        requires operator action. No retry counter is consumed.
        """
        ...

    async def fail_admin_sandbox_deletion(
        self,
        *,
        sandbox_id: str,
        request_id: str,
        claim_token: str,
        generation: int,
        container_id: str | None,
        error: str,
        retain_pending: bool = False,
        attempt_correlation_id: str | None = None,
        failure_code: str | None = None,
        sandbox_manager_status: int | None = None,
        retry_class: str | None = None,
        cleanup_outcome: str = "not_required",
    ) -> DeletionFailureDecision:
        """Apply a fenced failure transition and return its persisted retry decision."""
        ...

    async def renew_admin_sandbox_deletion_claim(
        self,
        *,
        sandbox_id: str,
        request_id: str,
        claim_token: str,
        generation: int,
        container_id: str | None,
        ttl_seconds: float = 300,
        for_cleanup: bool = False,
        cleanup_archive_key: str | None = None,
        cleanup_status: int | None = None,
    ) -> bool:
        """Extend an unexpired exact worker claim before bounded host cleanup.

        ``cleanup_status`` is the host's answer that the first cleanup of a request follows. It is
        kept in the sandbox's events.
        """
        ...

    async def set_admin_archived(
        self,
        *,
        sandbox_id: str,
        generation: int,
        container_id: str | None,
        last_activity_at: datetime,
        archived: bool,
        actor_id: str,
        admin_ip: str,
        allow_stale_host: bool = False,
    ) -> str:
        """Audit a reviewed inventory removal or restore without deleting state.

        Stopped, quiescent groups may be hidden. An explicit stale-host
        removal also permits quiescent groups whose host has no fresh
        heartbeat, without changing their lifecycle or native state. A new
        turn or running host observation makes a removed group visible again
        automatically. Containers, native sessions and ledger rows survive.
        """
        ...

    async def lost_restore_point(self, *, sandbox_id: str) -> LostRestorePoint | None:
        """The checkpoint of a lost sandbox that a host could restore it from, if it has one."""
        ...

    async def return_lost_to_checkpoint(
        self,
        *,
        sandbox_id: str,
        checkpoint_id: str,
        generation: int,
        container_id: str | None,
        last_activity_at: datetime,
        actor_id: str,
        admin_ip: str,
    ) -> str:
        """Have a lost sandbox wait in ``checkpoint_id`` again, and audit it.

        The next message to one of its chats restores it, as after its host was
        removed. Refused for any sandbox that is not lost, is being or has been
        deleted, changed since it was reviewed, or has no chat left to resume.
        """
        ...

    async def record_terminal_observation(
        self,
        *,
        sandbox_id: str,
        host: str,
        generation: int,
        container_id: str,
        terminal_count: int,
    ) -> bool:
        """Refresh terminal activity only for the exact running container."""
        ...

    async def request_admin_stop(
        self,
        *,
        sandbox_id: str,
        generation: int,
        container_id: str,
        last_activity_at: datetime,
        actor_id: str,
        admin_ip: str,
    ) -> str:
        """Queue a reviewed, quiescent container stop under its admission fence.

        The host still checks its local terminals and operations before acting.
        The database marker survives observations and excludes new admission
        until Docker confirms the stop. No container or workspace is deleted.
        """
        ...

    async def sandboxes_of_deleted_sessions(
        self, *, archives_enabled: bool, limit: int = 20
    ) -> list[dict[str, Any]]:
        """List live sandboxes on online hosts whose every chat was deleted.

        Also those that never recorded a container, once unchanged for a while: their
        ``container_id`` is ``None``.

        One whose archive its host refused for a full disk is listed again later, but only with
        ``archives_enabled``: it must be archived, never deleted without that.

        Read without locks. The stop and deletion requests that act on a row
        lock the group and check its own fence again.
        """
        ...

    async def request_deleted_sessions_stop(
        self, *, sandbox_id: str, generation: int, container_id: str, actor_id: str
    ) -> str:
        """Ask the host to stop a running sandbox whose every chat was deleted.

        The same durable marker an administrator's stop writes, so admission
        stays closed and the host's next heartbeat receives the stop. The host
        still refuses while a terminal or operation is open there, and the
        heartbeat retries. Nothing is deleted here: once the stop is observed,
        the sandbox deletion request takes over.
        """
        ...

    async def sandboxes_moving_out(self, *, limit: int = 50) -> list[dict[str, Any]]:
        """List running groups on Hosts moving out, oldest activity first.

        Read without locks: :meth:`request_move_out_stop` locks the group and
        checks every fence again.
        """
        ...

    async def request_move_out_stop(
        self, *, sandbox_id: str, generation: int, container_id: str, actor_id: str
    ) -> str:
        """Ask a Host moving out to stop one idle group so its checkpoint can move it.

        The durable marker the other stops write, so the Host's next heartbeat
        receives it. A turn, operation or snapshot still running leaves the
        group to a later pass; nothing running is ever interrupted, and the
        Host refuses while a terminal is open there.
        """
        ...

    async def release_moving_out_groups(self) -> list[str]:
        """Hand every covered stopped group on a Host moving out to another Host."""
        ...

    async def thread_workspace_ready(self, *, thread_id: str) -> bool:
        """Return whether a retained thread permits its owner a terminal.

        The sandbox manager's in-memory suspension is the immediate barrier. This
        durable copy closes sandbox-manager-restart and old-turn-URL gaps: an active
        attempt must have published ``workspace_ready``.
        """
        ...

    async def thread_files_ready(self, *, thread_id: str) -> bool:
        """As :meth:`thread_workspace_ready` for file saves and restores.

        They need no agent session, so a chat that lost its own still permits them.
        """
        ...

    async def host_advertises(self, *, host: str, capability: str) -> bool:
        """Whether ``host`` named this capability when it last reported."""
        ...

    async def terminal_control_route(
        self, *, job_id: str, user_id: str
    ) -> TerminalControlRoute | None:
        """Read what an attached terminal's control call needs, in one statement.

        ``None`` unless the job is this owner's and its conversation is not
        deleted, as ``owns_job`` answers it. A read only: input, a resize and
        a kill cannot start the container, so none of them takes the start
        fence.
        """
        ...

    async def fence_terminal_workspace(self, *, attempt_id: int, lease_generation: int) -> bool:
        """Revoke readiness only for the still-live fenced attempt."""
        ...

    async def mark_terminal_resume_complete(self, *, job_id: str) -> bool:
        """Clear durable recovery state after the sandbox manager confirms a resume."""
        ...

    async def terminal_resume_page(
        self, *, after: tuple[datetime, str] | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        """Page pending jobs' current routing and shared manifest after a stable cursor.

        No job prompt, detail or metadata is read.
        """
        ...

    async def reserve_thread_sandbox(
        self,
        *,
        thread_id: str,
        attempt_id: int,
        lease_generation: int,
        host: str,
        sandbox_id: str,
        container_name: str,
        runtime_id: str,
        runtime_version: str | None,
        sandbox_image_digest: str | None,
        execution_profile: str,
        resident_slot_capacity: int = DEFAULT_RESIDENT_SLOTS,
        memory_limit: str = DEFAULT_SANDBOX_MEMORY_LIMIT,
        cpu_limit: str = DEFAULT_SANDBOX_CPU_LIMIT,
        disk_limit_mib: int = DEFAULT_SANDBOX_DISK_MIB,
        stop_timeout_seconds: int = DEFAULT_SANDBOX_STOP_TIMEOUT_S,
        fork_helper_version: str | None = None,
    ) -> ThreadSandboxRow | None:
        """Reserve/start one thread's durable sandbox under its attempt fence.

        Unlike HOT residency this mapping is never taken over by another host:
        before persistent storage, the retained container's writable layer is
        the only copy. A different host must leave the turn queued rather than
        create an empty replacement and call it continuity.

        ``fork_helper_version`` is the image's ``claude-session-fork`` version;
        it is recorded with a new group and ignored for one that already exists.

        Returns ``None`` when the attempt lost its lease, or its chat's sandbox can take no
        turn. Raises :class:`~cloud_agent.domain.reservation_refusals.ReservationDeferred`
        for a refusal that will pass, after which the caller hands the turn back to the
        queue, and ``ValueError`` for one that will not.
        """
        ...

    async def mark_thread_sandbox_running(
        self,
        *,
        thread_id: str,
        attempt_id: int,
        lease_generation: int,
        sandbox_generation: int,
        activation_generation: int,
        container_id: str,
        context_status: str,
    ) -> ThreadSandboxRow | None:
        """Confirm Docker start under both attempt and sandbox generations.

        The answer's ``residency_generation`` is 0 once the chat's residency was released or
        has expired. The runner uses it to take on the chat's live process, and a turn on a
        process whose residency has ended is refused.
        """
        ...

    async def record_thread_sandbox_process(
        self,
        *,
        thread_id: str,
        attempt_id: int,
        lease_generation: int,
        sandbox_generation: int,
        activation_generation: int,
        residency_generation: int,
        process_generation: int,
    ) -> bool:
        """Record a nondecreasing supervisor CLI process generation.

        Equal reports are idempotent while the process is starting or live,
        but cannot undo a later STOPPED/LOST observation. A delayed report
        older than the durable generation is rejected so it cannot authorize
        a stale stopped-process observation to release the newer process's
        residency.
        """
        ...

    async def record_shared_thread_residency(
        self,
        *,
        thread_id: str,
        attempt_id: int,
        lease_generation: int,
        sandbox_id: str,
        residency_generation: int,
    ) -> bool:
        """Bind a residency and its immutable attribution before CLI startup."""
        ...

    async def admit_thread_sandbox_turn(
        self,
        *,
        thread_id: str,
        job_id: str,
        attempt_id: int,
        lease_generation: int,
        sandbox_generation: int,
        activation_generation: int,
        residency_generation: int,
        files_point: str | None = None,
        files_point_reason: str | None = None,
    ) -> bool:
        """Reserve one prompt delivery durably before Agent CLI stdin.

        ``files_point`` is the restore point of the files before the turn, and
        ``files_point_reason`` why it has none. The first admission's stays: a
        later attempt's point already holds what the first one changed.

        The update is idempotent for the same job/attempt, but a different job
        cannot replace an unresolved admission.  A control-plane reservation
        followed by a runner crash is intentionally conservative: the reaper
        records LOST instead of sending the same user message a second time.
        """
        ...

    async def settle_thread_sandbox(
        self,
        *,
        thread_id: str,
        attempt_id: int,
        lease_generation: int,
        sandbox_generation: int,
        activation_generation: int,
        residency_generation: int,
        job_id: str,
        context_status: str,
        native_session_id: str | None,
        idle_timeout_seconds: float,
        base_sha: str | None = None,
        prompt_lost: bool = False,
        outcome: SettledOutcome | None = None,
    ) -> ThreadSandboxRow | None:
        """Close one turn boundary and arm deactivation without deleting state.

        A turn whose prompt the CLI did not keep gets no native number: a Fork counts the
        turns in the CLI's own history by them. ``outcome`` is how the turn ends if its lease
        expires before its finish. One that cannot be stored is left out.
        """
        ...

    async def reconcile_thread_sandbox_observation(
        self, *, host: str, **observation: Any
    ) -> str | None:
        """Reconcile one authenticated shared-group Docker observation."""
        ...

    async def reconcile_thread_sandbox_observations(
        self, *, host: str, observations: Sequence[Mapping[str, Any]]
    ) -> list[str | None]:
        """Reconcile every group one heartbeat reports, writing only what changed.

        Each observation carries the arguments of
        :meth:`reconcile_thread_sandbox_observation` but the host, and gets its
        answer, in order. One that changes nothing, as one unlocked read finds
        the groups, takes no lock and is answered ``None``
        (:mod:`cloud_agent.storage._sql.sandbox_observations`). A running
        container's group changes something on every beat; those groups are
        reconciled a chunk at a time, each chunk in one fenced transaction
        that decides each group as its own would
        (:mod:`~cloud_agent.storage.repositories.sandbox.observation_chunks`).
        A stopped container's group is reconciled in a fenced transaction of
        its own, and so is any later sighting of a group in the same beat,
        which the read no longer describes, once the group's earlier sighting
        is written. A group the host did not report is not read.
        """
        ...

    async def recorded_sandbox_checkpoints(
        self, *, checkpoint_ids: Sequence[str]
    ) -> dict[str, str]:
        """Return the host each of these checkpoint receipts is recorded from.

        A recorded receipt is left out while its group should have it as its
        restore point and has none: the stop it ended was not recorded yet when
        it came. :meth:`record_sandbox_checkpoint` then sets the restore point.

        Read without locks. Hosts repeat their latest receipt until a beat's
        answer says it is held, and on every full beat, and
        :meth:`record_sandbox_checkpoint` takes the compute fence and the
        group's lock only to find a recorded id changes nothing. A receipt is
        never removed but with its group, and its host never changes, so what
        this read finds stays true. A restore point missed after it is set by
        the next full beat.
        """
        ...

    async def record_sandbox_checkpoint(
        self,
        *,
        host: str,
        thread_id: str,
        checkpoint: dict[str, Any],
    ) -> bool:
        """Record one host-reported checkpoint receipt for its current group.

        The receipt must name the group's current host, generation and exact
        container; anything else is a stale or foreign report and is ignored.
        Hosts repeat the latest receipt on every beat, so an existing id is a
        no-op, unless it sets a missing restore point. Returns whether the
        receipt was stored or became the restore point.

        A receipt becomes the group's restore point only if nothing could
        have started the container since it was captured: the group is still
        stopped and its ``start_seq`` is the one the receipt carries. Every
        path that may start the container advances the sequence and clears the
        restore point first, so a receipt repeated by a later beat, or first
        delivered after such a start, never covers the group again. A receipt
        without a sequence, from a run that a request without a fence joined,
        never covers it. Nor does one the host still repeats while it reports
        the container running, under the same sequence: the container has
        started since, whatever started it. The object is not verified here: the restoring host
        checks size and digest against this receipt. Its key is: a restore is
        signed a read of exactly the recorded key, so a receipt naming any key
        but the one this sandbox, generation and checkpoint id name (another
        sandbox's checkpoint, say) is refused, as is one without the version
        S3 committed, which the read is signed for.
        """
        ...

    async def fence_workspace_start(
        self, *, thread_id: str, host: str, generation: int
    ) -> tuple[str, int | None] | None:
        """Count a start a workspace request may cause; return state and fence.

        Opening a file, a terminal or a Git view of a stopped group starts its
        container through the sandbox manager, which records nothing here. The
        fence is taken before the request is forwarded, so the checkpoint of
        the last stop stops covering the group from that moment on, and the
        request carries the new ``start_seq`` so the next one does. A request
        that cannot start the container must not take it: the manager would
        never hear of the count, and no later checkpoint would name it.

        ``host`` is the host the request goes to, and ``generation`` the group's
        when the caller read it. If another host has taken the group since,
        nothing is counted: the state is ``moved``, or the group's own while a
        checkpoint still holds it. ``None`` when the chat has no group, and
        ``host_revoked`` with no fence when its host has left the pool: nothing
        may start it there.
        """
        ...

    async def due_thread_sandbox_stops(
        self, *, host: str, observations: Sequence[Mapping[str, Any]]
    ) -> list[dict[str, Any] | None]:
        """Return the exact shared-group fence of each listed group whose stop is due.

        Each observation names a group as ``host`` lists it (``thread_id``,
        ``sandbox_id``, ``container_id`` and ``sandbox_generation``) and gets
        its answer, in order: the fence for its due retained stop, or ``None``.
        One statement checks them all, each against exactly the conditions it
        would meet alone, so a host beat listing thousands of groups costs one
        round trip rather than one per group.
        """
        ...

    async def abandon_thread_sandbox(
        self,
        *,
        thread_id: str,
        attempt_id: int,
        lease_generation: int,
        sandbox_generation: int,
        activation_generation: int,
        lost: bool,
        detail: str | None,
        idle_timeout_seconds: float,
        unused_start_seq: int | None = None,
        checkpoint_valid: bool | None = None,
        interrupted: bool = False,
        native_session_id: str | None = None,
    ) -> ThreadSandboxRow | None:
        """Release a failed shared-member activation without replaying it.

        ``interrupted``, with ``lost``, is the host's word that the agent can go on from its saved
        session. The chat then keeps its context if the attempt still holds its lease and that
        session is known: an earlier turn settled in this container, or ``native_session_id``
        names the one a first turn saved its prompt in. The turn counts as settled, so nothing
        ever sends its prompt again. Otherwise the chat is lost.

        ``interrupted`` without ``lost`` is for a runner that sent no prompt, because it never heard
        whether the turn was admitted. An admitted turn ends as above, and the chat of any other is
        released as it was.

        ``checkpoint_valid`` is what a failed restore found out about the stored checkpoint:
        whether it is what its record says, or ``None`` when it did not get that far.

        ``unused_start_seq`` is the reservation's ``start_seq`` when its host's sandbox manager
        was never asked to start anything under it. The count is taken back, unless another request
        counted a start since: otherwise no checkpoint would ever name it, and the chat could not
        leave its host.
        """
        ...

    async def forget_unused_sandbox(
        self,
        *,
        thread_id: str,
        attempt_id: int,
        lease_generation: int,
        sandbox_id: str,
        sandbox_generation: int,
        activation_generation: int,
    ) -> bool | None:
        """Remove the group of a chat that never got its sandbox, so any host may take the chat.

        The running attempt has released its activation, and its host says that it has no container
        of the sandbox and makes none. ``True`` once the chat has no group, so asking again is safe. ``False`` leaves
        a group that has anything on record as it is. ``None``: the attempt's lease is over.
        """
        ...

    async def thread_sandbox(self, *, thread_id: str) -> ThreadSandboxRow | None:
        """Return the durable local sandbox mapping, including STOPPED/LOST."""
        ...
