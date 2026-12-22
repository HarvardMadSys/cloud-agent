"""Port: which host holds a sandbox group resident.

Establishment, heartbeat, release, and the reaper that expires what stopped
heartbeating.

Declared here, beside the code that calls it, so a caller depends on the
operations it needs rather than on the whole persistence surface.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from collections.abc import Sequence


class ResidencyRepository(Protocol):
    """Port: which host holds a sandbox group resident."""

    async def establish_residency(
        self,
        *,
        thread_id: str,
        attempt_id: int,
        lease_generation: int,
        host: str,
        runtime_id: str,
        runtime_version: str | None,
        ttl_seconds: float,
        sandbox_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Take (or rotate) a chat's residency; ``None`` = not earned.

        Residency is something the exact worker attempt earns by *currently*
        running the thread's turn on this host, while that host is still
        enrolled and nobody has stopped the turn. Attempt id, lease
        generation, current-job ownership, membership ownership, status, lease
        expiry, the job's state and Stop, and the host's enrollment are
        checked in the same transaction as rotation, so a delayed request from
        a superseded attempt cannot take over its successor's residency, and a
        removed machine's saved worker token cannot open a new one. The
        membership generation only ever increments, so every credential handed
        out for an earlier generation stops being accepted.

        Stop is read from the job, as every relay reads it
        (:data:`~cloud_agent.storage._sql.fences.LIVE_ATTEMPT`). The lease
        says nothing about it: a stopped turn's heartbeat still renews the
        lease, under which its host releases the activation and finishes the
        turn. Without the job's flag, that host could open a residency after
        the Stop, and be handed the owner's current key with it.

        ``runtime_id`` and ``runtime_version`` are accepted for the worker
        contract and not stored: the sandbox the membership belongs to is the
        authority on what runs in it.
        """
        ...

    async def heartbeat_residencies(
        self,
        *,
        residencies: Sequence[tuple[str, int]],
        ttl_seconds: float,
        host: str | None = None,
    ) -> set[tuple[str, int]]:
        """Extend several residencies' leases at once.

        Returns the ``(thread_id, generation)`` of every residency extended;
        one missing from the answer was not extended. Only the generation that
        holds a residency extends it. ``host`` narrows the write to the machine
        the row names: a beat is a holder's statement, and a guessed (thread,
        generation) from anywhere else must extend nothing. Expiry is equally
        final: a hot row waiting for the reaper cannot use a late beat to
        regain authority.

        The rows are locked in thread order, and the beat runs again if
        Postgres picks it as a deadlock's victim. Any other failure is raised,
        never answered as "not extended": a host tears a sandbox down on that
        answer.
        """
        ...

    async def release_residency(
        self, *, thread_id: str, generation: int, host: str | None = None
    ) -> bool:
        """End a residency (teardown/eviction) — only its own generation.

        Returns whether this released it.
        """
        ...

    async def release_shared_residency_if_quiescent(
        self,
        *,
        thread_id: str,
        generation: int,
        process_generation: int,
        host: str,
        sandbox_id: str,
    ) -> bool:
        """Release a stopped shared member unless a durable transition owns it.

        A host observation is sampled before its heartbeat transaction. Native
        Fork can rotate and mint a new residency after that sample but before
        the heartbeat reaches this method. The group's durable operation fence,
        member attempt, and observed process generation therefore participate
        in the same UPDATE that releases the residency. The membership must also
        have accepted the stopped/lost observation; checking any of these in
        Python would recreate the revoke-after-mint race this method exists to
        prevent. Returns whether this released it.
        """
        ...

    async def open_shared_residencies(
        self, *, residencies: Sequence[tuple[str, str, int]]
    ) -> set[tuple[str, str, int]]:
        """Return which ``(sandbox_id, thread_id, generation)`` residencies are still open.

        Open is the generation its member still holds, not yet released. Read
        without locks, and enough to rule a release out: a member never
        changes group, its generation only grows, and a released generation
        is never held again, so one this read finds closed stays closed.
        Whether an open one may be released is
        :meth:`release_shared_residency_if_quiescent`'s to decide.
        """
        ...

    async def reap_expired_residencies(self, *, limit: int = 200) -> list[dict[str, Any]]:
        """Mark a bounded page of expired hot residencies as ``none``.

        The control plane's unilateral half of the fence: the host may still
        be running the sandbox, but its generation no longer opens anything —
        not heartbeats, not credentials — and the next turn goes COLD.
        """
        ...
