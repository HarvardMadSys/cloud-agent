"""Port: forking a native session into a new chat, beside its source or in a sandbox of its own.

A fork is a multi-step operation with its own claim, materialization record,
and failure cleanup; each step is exposed so the caller can be resumed at any
point without forking twice.

Declared here, beside the code that calls it, so a caller depends on the
operations it needs rather than on the whole persistence surface.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal, Protocol

if TYPE_CHECKING:
    from cloud_agent.domain.execution import JobRow

#: Why the store refused to start a Fork. ``prepare_session_fork`` raises
#: :class:`ForkRefused` with one of these; the caller words it for the owner.
ForkRefusalCode = Literal[
    "anchor_not_settled",
    "fork_given_up",
    "fork_in_progress",
    "host_removed",
    "idempotency_conflict",
    "native_context_unavailable",
    "native_fork_unavailable",
    "no_sandbox_group",
    "resident_capacity_exhausted",
    "resource_admission_blocked",
    "runtime_mismatch",
    "sandbox_not_ready",
    "session_archived",
    "source_busy",
    "workspace_busy",
    "workspace_copy_unavailable",
]


class ForkRefused(ValueError):
    """The store refused to start a Fork; ``code`` says why."""

    code: ForkRefusalCode

    def __init__(self, code: ForkRefusalCode) -> None:
        self.code = code
        super().__init__(code)


class SessionForkRepository(Protocol):
    """Port: forking a native session into a new chat."""

    async def prepare_session_fork(
        self,
        *,
        source_job_id: str,
        user_id: str,
        idempotency_key: str,
        side_chat: bool = False,
        rewind: bool = False,
        own_workspace: bool = False,
    ) -> dict[str, Any] | None:
        """Fence a settled native boundary and reserve an invisible child.

        ``side_chat`` marks the child as a side chat of the source's
        conversation (``agent_threads.side_chat_of``), which the owner's lists
        leave out. A side chat of a side chat belongs to the same conversation.
        ``rewind`` titles the child as an Edit & rewind rather than a Fork.
        With ``own_workspace`` the child gets a sandbox of its own, for a copy of the files;
        without it the child joins the source's. The sandbox of a Fork that fails goes the way of
        any whose chats were all deleted.
        A replay keeps the child its key made, marked and titled as it was.
        Returns None when the owner has no such turn.

        Raises:
            ForkRefused: the turn, its conversation or its sandbox cannot be
                forked now, or the key was used for another source turn.
        """
        ...

    async def establish_session_fork_residencies(
        self, *, operation_id: str, coordinator_token: str, ttl_seconds: float
    ) -> dict[str, Any] | None:
        """Create/recover the two independent process credentials for a fork."""
        ...

    async def claim_session_fork_materialization(
        self,
        *,
        operation_id: str,
        coordinator_token: str,
        lease_seconds: float,
        ending: bool = False,
    ) -> bool:
        """Lease the one external native mutation for a PREPARING saga.

        Idempotency-key insertion is serialized in :meth:`prepare_session_fork`,
        but its HTTP handler necessarily leaves that transaction before minting
        credentials and calling the host. This second durable fence prevents
        two workers handling the same request from rotating both member
        residencies and invoking the native fork concurrently. An abandoned
        coordinator can be taken over after the bounded lease. A given-up Fork is
        leased only with ``ending``, to a request that ends it on its host.
        """
        ...

    async def release_session_fork_materialization(
        self, *, operation_id: str, coordinator_token: str
    ) -> bool:
        """Release a coordinator that failed before any host mutation began."""
        ...

    async def fail_unstarted_session_fork(self, *, operation_id: str, error: str) -> bool:
        """Fail a PREPARING Fork that has minted no residency, and free its source chat.

        The host is asked to fork only under both residencies, so without them it has nothing
        to recover and no process to stop. Its hidden child is deleted, and a replay reads
        ``error``. Returns False, and changes nothing, when residencies were ever minted, when
        another coordinator holds the Fork, and when it is not PREPARING.
        """
        ...

    async def fail_ended_session_fork(
        self, *, operation_id: str, coordinator_token: str, error: str
    ) -> bool:
        """Fail a PREPARING Fork that its host has ended, and free its source chat.

        For the coordinator that holds it, once the host has answered that nothing of the Fork
        runs there or will. Both residencies are taken back, so the host's next heartbeat stops
        a process that still holds one. Otherwise as `fail_unstarted_session_fork`. Returns
        False, and changes nothing, when another coordinator has taken the Fork over.
        """
        ...

    async def note_session_fork_failure(
        self, *, operation_id: str, coordinator_token: str, error: str
    ) -> bool:
        """Keep why a Fork failed that its host may still be making, or may have ended unheard.

        The Fork is given up: it stays PREPARING, a replay reads ``error`` as its ``last_error``,
        and no request can claim it but to end it. The first call sets when
        `reap_stalled_session_forks` fails it, and nothing moves that time. Returns False, and
        changes nothing, when another coordinator has taken the Fork over.
        """
        ...

    async def given_up_session_forks(self) -> list[dict[str, Any]]:
        """Forks `note_session_fork_failure` left PREPARING that no request holds.

        Only those whose host is online, and that `reap_stalled_session_forks` does not fail yet.
        """
        ...

    async def record_session_fork_materialized(
        self, *, operation_id: str, coordinator_token: str, receipt: dict[str, Any]
    ) -> dict[str, Any] | None:
        """Persist a validated host receipt before exposing the child chat."""
        ...

    async def finalize_session_fork(self, *, operation_id: str) -> JobRow | None:
        """Atomically create the visible child history and membership."""
        ...

    async def reap_stalled_session_forks(
        self, *, stall_seconds: float = 900.0
    ) -> list[dict[str, Any]]:
        """Recover durable native-fork receipts or fail an ambiguous attempt.

        ``materialized`` has a validated host receipt and is safe to finalize.
        A stale ``preparing`` operation has no receipt the control plane can
        trust, so it is failed without exposing its hidden target. Its exact
        source/target residency generations are lapsed for member-scoped host
        cleanup; siblings are never touched. A given-up Fork is failed at the time
        `note_session_fork_failure` set, whoever holds its lease then.
        """
        ...
