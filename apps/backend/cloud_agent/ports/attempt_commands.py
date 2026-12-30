"""Port: the attempt lifecycle -- claim, heartbeat, transition, retire.

Where the lease and its fencing generation live. Every write here is fenced
or idempotent, because a superseded attempt must not publish anything.

Declared here, beside the code that calls it, so a caller depends on the
operations it needs rather than on the whole persistence surface.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, Protocol

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cloud_agent.domain.execution import ClaimRow, ReportedEvent
    from cloud_agent.domain.goals import GoalReportEnvelope
    from cloud_agent.domain.record_uploads import RecordUpload

#: Every outcome of :meth:`AttemptCommands.record_attempt_turn_summary`.
#: ``stored`` and ``duplicate`` are success -- a retried post is the same
#: snapshot said twice. ``conflict`` is a protocol violation that retrying
#: cannot fix, and ``lease_lost`` is the fence every worker write shares: stop
#: immediately.
TurnSummaryWrite = Literal["stored", "duplicate", "conflict", "lease_lost"]


@dataclass(frozen=True)
class AppendedEvents:
    """What :meth:`AttemptCommands.append_events` stored, and whether to stop.

    ``event_ids`` are the stored events' ids in the order given.
    ``cancel_requested`` is the job's flag as the append's own transaction
    read it: a runner uploads its events every few hundred milliseconds
    while a turn's output flows, so the answer brings an owner's Stop well
    before the next heartbeat does.
    """

    event_ids: list[int]
    cancel_requested: bool


class AttemptCommands(Protocol):
    """Port: the attempt lifecycle -- claim, heartbeat, transition, retire."""

    async def notify_question_change(
        self, *, job_id: str, attempt_id: int, lease_generation: int
    ) -> bool:
        """Wake a thread reader only while this attempt holds its live fence."""

    async def claim_job(
        self,
        *,
        worker_id: str,
        lease_ttl_seconds: float,
        host: str,
        host_credential_hash: str,
        claim_attestation: dict[str, Any] | None = None,
        expected_deployment_sha: str | None = None,
        max_running_turns_per_user: int = 0,
        running_turn_exceptions: bool = False,
        writes_records: bool = False,
    ) -> ClaimRow | None:
        """Claim the oldest queued job, creating a new fenced attempt.

        Returns the job extended with its new attempt, or ``None`` when the queue
        is empty. Concurrent workers are safe via ``FOR UPDATE SKIP LOCKED``. A turn whose
        conversation stays busy is passed over for the next eligible one, at
        most ``CLAIM_CANDIDATES`` in one call.

        A queued follow-up becomes eligible only after every earlier turn in
        its thread is terminal. Checking all unfinished earlier turns also
        prevents a cancelled intermediate turn from letting its descendants
        overtake an active ancestor. The indexed eligibility check precedes
        the limit, so a blocked thread cannot hide runnable work behind it.

        The caller is always an enrolled host whose exact credential hash is
        re-checked while its capacity slot is taken. An operator pin chooses
        the host for chats that do not have a sandbox yet. A retained chat is
        instead hard-pinned to the host that owns its Docker writable layer;
        without portable storage, sending that follow-up to the newly selected
        host would be data loss disguised as failover.

        The policy lock is the first statement of the *claiming* transaction
        and is held shared to its end, so the policy read after it cannot be
        overtaken by a switch committing between the check and the dequeue. The
        same query uses that decision to exclude new chats from the old host
        while still admitting only retained groups whose immutable ``host`` is
        that old host.

        **The pool gate sits after the pin and answers the same way.**
        A reported host must be ``online`` and have a free slot under the lower
        of its reported executor count and the size an operator asked for. Both
        refusals return ``None`` — the same "nothing for you" a drained or
        unpinned runner already gets — because a runner has no useful different
        behaviour for "the queue is empty" and "the queue has work you cannot
        run". Capacity and capability are operator-visible on the admin
        surface, which is where the question is answerable.

        Every profile requires a shared-live capability attestation from the
        exact claiming replica. New groups require the completed target
        deployment; a replica of the previous generation may claim only an
        existing group on its owning host. ``untrusted-kata-v1`` additionally
        requires the Kata runtime plus unequal host/guest kernels. The mutable
        heartbeat row is not evidence for a particular replica during a
        rolling deploy.

        ``max_running_turns_per_user`` is how many turns of one owner may run
        at once, ``0`` for no limit; the caller reads it from the
        ``turns.max_running_per_user`` setting. An account's own cap replaces
        it (:mod:`cloud_agent.storage._sql.turn_caps`).
        ``running_turn_exceptions`` says whether any account may have one:
        while it is false and the deployment has no cap, the claim looks at no
        cap at all. The turns of an owner at the cap are skipped and stay
        queued until one of the owner's running turns ends. The cap is only
        read here, so lowering it stops nothing.

        ``writes_records`` says that the host tells of the turn in records
        (:meth:`store_upload`), and otherwise it does so in events.
        """
        ...

    async def release_claim(
        self,
        *,
        job_id: str,
        attempt_id: int,
        lease_generation: int | None = None,
        reason: str = "credential_unavailable",
        retry_after_seconds: float | None = None,
    ) -> bool:
        """Hand a just-claimed job back to the queue without spending a retry.

        For the case where the claim was made and the turn then provably never
        began — the platform could not mint the repository credential, or the
        host could not start the process that would have run it. The job never
        got its turn, so making it pay for the attempt is wrong twice over: it
        waits out a lease it will never use, and after ``max_attempts`` such
        failures the reaper fails it outright. A brief GitHub outage would
        terminally fail every queued private-repo job without an agent ever
        starting.

        **Only before execution, and the database is what decides that.** A
        turn whose prompt reached the CLI is not releasable here at any
        caller's request: an admitted turn that is replayed is a second
        execution of the same instruction, which is the outcome the retained
        session rules exist to prevent. The membership's ``admitted_job_id`` is
        that proof, checked in the statement rather than by the caller, so a
        host that is wrong about what its child did cannot requeue work that
        ran. A caller whose turn has been admitted gets ``False`` and the lease
        decides, exactly as it would have.

        The attempt row stays, marked ``aborted`` with the reason, and a control
        event gives it too: history is append-only, and "this one never started"
        is exactly the kind of thing an operator later needs to see. It simply
        does not count — see the retry budget in :meth:`reap_expired`.

        No host claims the job for as long as
        :func:`~cloud_agent.domain.turn_endings.wait_before_retry` says for ``reason``, so later
        queued jobs run while this job's dependency recovers. ``retry_after_seconds`` is what a
        host of an earlier release asks for instead. Raises ``ValueError`` when it is not finite
        and nonnegative.
        """
        ...

    async def heartbeat(
        self, *, attempt_id: int, lease_generation: int, lease_ttl_seconds: float
    ) -> dict[str, Any]:
        """Extend a live lease and report cancellation, fenced by generation.

        Returns ``{"ok": False}`` when the attempt is no longer the owner
        (superseded, finished, or generation mismatch) — the worker must stop
        immediately. On success also returns ``cancel_requested`` so workers
        learn about cancellation without extra polling.

        The machine the attempt runs on must also still be enrolled. The
        worker token proves only the fence, and outlives the host credential
        it was issued under; without this predicate a removed host could keep
        its leases — and with them everything they renew — alive forever.
        """
        ...

    async def transition(
        self,
        *,
        job_id: str,
        attempt_id: int,
        lease_generation: int,
        to_state: str,
        detail: str | None = None,
        base_sha: str | None = None,
        uploads: int | None = None,
        goal_envelope: GoalReportEnvelope | None = None,
        terminals_left: bool = False,
    ) -> bool:
        """End a job and close its attempt (``finished``), fenced by its live lease.

        ``to_state`` is terminal, or this raises ``ValueError``. Returns False
        when the caller lost the lease or the job no longer runs under it —
        the caller must stop.

        ``goal_envelope`` is how the turn's final message read, and it is
        stored with the terminal state *and* the scheduling obligation it
        implies, in one transaction: either the turn ended and the goal was told
        to look at itself, or neither happened and the finish is retried.

        ``uploads`` is the number of the host's last upload of records: the log
        says so if that one never came.

        ``terminals_left`` says that the turn's terminals could not be resumed:
        the terminal replay does it later.

        ``base_sha`` fills in the commit the worker resolved, and only when the
        job does not already have one: an owner who pinned a commit must get a
        patch against *that* commit, so a worker may report the base it used
        but never overwrite the base it was given.

        Raises :class:`~cloud_agent.domain.conversation_refusals.TurnNotSettled`
        for a ``succeeded`` transition on a turn that never settled its native
        context: the schema refuses the row, and nothing is written.
        """
        ...

    async def request_cancel(self, *, job_id: str, user_id: str | None = None) -> str | None:
        """Request cancellation; returns the job's resulting state.

        Queued jobs cancel immediately. Running jobs get the flag
        set — the worker observes it on its next event upload or heartbeat,
        whichever answers first, and performs the fenced transition. Terminal
        jobs are a no-op. ``user_id`` scopes the cancel to the owner. Returns
        ``None`` for an unknown job.

        Cancelling a queued or running turn also pauses the conversation's
        pending messages, if it has any, with the reason ``stopped``. An active
        goal pauses once the turn has ended, unless its owner writes or resumes
        it after this call.
        """
        ...

    async def reap_expired(self, *, max_attempts: int = 3) -> list[dict[str, Any]]:
        """Close expired attempts and requeue (or fail) their jobs.

        For each expired ``running`` attempt: mark it ``superseded``, append an
        ``attempt_superseded`` control event, then decide the job's fate —
        requeue while attempts remain, ``cancelled`` if cancellation was
        pending, ``failed`` once ``max_attempts`` is exhausted. A job that
        settled never runs again: it ends as its host had decided, or fails if
        the host did not say. Returns a summary per reaped attempt.

        Each attempt is reaped in a transaction of its own. One the database
        refuses -- a deadlock against a live writer -- stays expired for the
        next pass, instead of taking back every attempt this pass closed. The
        jobs of those that committed have their streams woken to read the
        control event, once the pass has given its connection back.
        """
        ...

    async def store_upload(
        self, *, attempt_id: int, lease_generation: int, upload: RecordUpload
    ) -> bool | None:
        """Store the records a host sent of its turn, and act on what else it says, once.

        Returns whether the turn's owner asked it to stop, or ``None`` when the caller lost the
        lease, or claimed the turn as one that it tells of in events. The stop is the job's flag as
        this transaction read it: a runner sends an upload every few hundred milliseconds while a
        turn's output flows, so the answer brings an owner's Stop well before the next heartbeat
        does. An upload whose number was stored already changes nothing and answers the same.
        """
        ...

    async def set_workspace_ready(
        self, *, attempt_id: int, lease_generation: int, ready: bool
    ) -> bool:
        """Say whether the turn's workspace may be written to beside the agent, and log it.

        False when the caller lost the lease.
        """
        ...

    async def append_event(
        self,
        *,
        attempt_id: int,
        lease_generation: int,
        event_type: str,
        payload: dict[str, Any] | None = None,
        event_seq: int | None = None,
    ) -> int | None:
        """Append one event that happens now, fenced by the live lease.

        Returns the global event id, or ``None`` when the caller lost the lease.
        The row lock on the attempt serializes ``seq`` assignment for the single
        legitimate writer.

        An append the database aborted as a deadlock's victim is tried again:
        its runner takes a refused append as a lost turn, and marks the chat's
        retained context lost.
        """
        ...

    async def append_events(
        self,
        *,
        attempt_id: int,
        lease_generation: int,
        events: Sequence[ReportedEvent],
    ) -> AppendedEvents | None:
        """Append a runner's batch of events in order, in one transaction.

        One fence check and one commit, so one wake-up, for the whole batch,
        where each event used to cost all three. Each event is stored as
        :meth:`append_event` stores it, replays and side effects included, so a
        batch is retried whole: the events it already stored answer with their
        ids. Returns the ids in the order given, with whether the job has been
        asked to stop, or ``None`` when the caller lost the lease. A deadlock's
        victim is tried again, as a single append is.
        """
        ...

    async def record_continuity_mode(
        self,
        *,
        attempt_id: int,
        lease_generation: int,
        mode: str | None,
        context_status: str | None = None,
    ) -> bool:
        """Stamp the diagnostic rung and optional product context semantic."""
        ...

    async def record_attempt_turn_summary(
        self,
        *,
        attempt_id: int,
        lease_generation: int,
        measurement_id: str,
        report_seq: int,
        state: str,
        summary: dict[str, Any],
    ) -> TurnSummaryWrite:
        """Store one cumulative ``member_execution_window`` snapshot per attempt.

        Fenced like every other worker write: a superseded attempt must not be
        able to relabel what the live one consumed. The fence predicate is
        evaluated against the locked attempt row and the database clock, so a
        lease that expired a microsecond ago cannot write even if the reaper
        has not noticed it yet.

        Unlike :meth:`record_attempt_resources`, this body is a cumulative
        snapshot rather than a closed window. The runner posts checkpoints
        while the turn runs and a final one when it ends, and a delivery can be
        duplicated, reordered, or replayed after a retry. ``report_seq`` is
        therefore the ordering key and ``turn_summary_seq`` is what it was
        accepted at: a lower or equal-and-different sequence must never win,
        because that would let a stale checkpoint roll a measured window
        backwards. Equal sequences with a byte-identical payload are the same
        snapshot arriving twice, which is what a retry of an acknowledged post
        looks like.

        The first accepted snapshot fixes the attempt's ``measurement_id``.
        A later report naming a different measurement is not an update to the
        same window — it is a different window claiming the same attempt, and
        accepting it would silently splice two measurements together.

        This never touches the attempt's sampler totals or the tool-call and
        process child rows. Those describe what the container sampler and the
        process observer saw, which is independent evidence; this snapshot
        describes the member's own window. Neither replaces the other, so a
        turn may have either, both, or neither.

        When this runs first it inserts the attempt's base resource row — the
        same "no container totals were attributed to this member" statement
        ``shared-member-v1`` already makes, never a fabricated measurement.

        Args:
            attempt_id: The attempt the snapshot describes.
            lease_generation: The caller's fencing generation for that attempt.
            measurement_id: The window identity fixed at the first accepted report.
            report_seq: Strictly monotonic per ``measurement_id``.
            state: ``collecting`` or ``final`` as the guest reported it.
            summary: The canonical snake_case snapshot to store.

        Returns:
            ``stored`` when this call accepted the snapshot, ``duplicate`` when
            the identical snapshot was already stored, ``conflict`` when the
            ordering rules refuse it, and ``lease_lost`` when the attempt is
            not running under this lease. Only ``stored`` and ``duplicate`` are
            success for the caller; the other two are not retryable.
        """

    async def record_attempt_resources(
        self, *, attempt_id: int, lease_generation: int, rollup: dict[str, Any]
    ) -> bool:
        """Store one attempt's resource rollup, lease-fenced and idempotent.

        Fenced like every other worker write: a superseded attempt must not be
        able to overwrite what the live one consumed. Idempotent because the
        runner may retry the post — a rollup describes a closed window, so a
        repeat is the same window said twice, never a second window to add.

        Absent counters stay NULL. Current shared-member writers intentionally
        cannot assign whole-container totals to one member; historical sampler
        failures likewise must not be reported as a machine that used nothing.

        The per-call rows ride the same fence and the same transaction: they
        describe spans inside this window, so a caller that could not write
        the window must not be able to write its parts. They are replaced
        rather than merged, because the list is one statement about the whole
        attempt — a retry reporting fewer calls than a previous post means
        fewer calls, not a set to union with.
        """
        ...

    async def sweep_queued_follow_ups(self) -> None:
        """Fail queued follow-ups whose chat lost its sandbox.

        Claiming already excludes these rows. This periodic safety net gives
        them a terminal answer using the partial queued indexes, without a
        cleanup scan on every claim poll: the turns a Fork sibling had queued
        when a writer for another chat lost the group they share.
        """
        ...
