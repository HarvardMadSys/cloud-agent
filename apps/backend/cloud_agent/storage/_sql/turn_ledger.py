"""The turn ledger: how a running turn ends, or goes back to the queue, with all that follows.

A *cause* says what ended the turn's attempt, which turn it is and what its caller has locked:

============  =====================================  =============================================
Cause         The turn                               Its chat is lost if
============  =====================================  =============================================
Finished      What was reported                      Its membership names the turn or its attempt,
                                                     the turn never settled, and its prompt was
                                                     admitted or no container exists
HandedBack    Queued. Cancelled if a Stop waits.     Its checkpoint is given up
              Failed if the checkpoint is given up
LeaseExpired  Queued, or failed after the last try,  Its membership names the turn or its attempt,
              if at most a restore had begun.        the turn never settled, and more than a
              Failed if more had.                    restore had begun
              Cancelled if a Stop waits
============  =====================================  =============================================

An attempt that was restoring a sandbox gives it back to its checkpoint first, which takes the
attempt off the membership: that never loses the chat, unless the checkpoint is given up.
A turn whose prompt was admitted never goes back to the queue.

Both functions run in their caller's transaction and write the turn, its attempt, its chat's
membership and group, the goal, the turns queued behind it, the messages sent into it, the host's
slot and the event of an attempt that did not finish. The caller keeps the fence, the first locks
and waking the turn's readers after the commit. The locks follow the order in
:mod:`cloud_agent.storage`.

The three causes differ in three ways that nobody chose. Each is kept as it was:

- A finish closes the attempt and gives back the slot in the middle, the others first and last.
- A turn that goes back to the queue forgets its attempt when it is handed back, and names it still
  when the lease expired.
- The reaper decides by a membership that it read without a lock, and looks again when its write
  finds nothing.

Turns that end in the queue are written elsewhere: ``tests/unit/test_job_state_transitions.py``
lists every statement that writes a turn's state.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, overload

import asyncpg

from cloud_agent.domain.conversation_refusals import TurnNotSettled
from cloud_agent.domain.execution import (
    ATTEMPT_ABORTED,
    CANCELLED,
    EVENT_ATTEMPT_ABORTED,
    EVENT_ATTEMPT_SUPERSEDED,
    FAILED,
    QUEUED,
    TERMINAL_STATES,
    ReportedEvent,
)
from cloud_agent.storage._sql.events import insert_events
from cloud_agent.storage._sql.fences import leased_attempt_sql
from cloud_agent.storage._sql.goals import arm_finish_wakeup, goal_after_terminal
from cloud_agent.storage._sql.hosts import release_host_slot
from cloud_agent.storage._sql.jobs import (
    ChangedTurn,
    fail_discontinuous_follow_ups,
    fail_unrunnable_follow_ups,
    lock_conversation_by_job,
)
from cloud_agent.storage._sql.pending_messages import HAND_OVER_AGAIN_SQL
from cloud_agent.storage._sql.residency_ends import (
    ended_detail,
    release_due_residencies,
    say_chat_lost,
)
from cloud_agent.storage._sql.sandbox import release_restore
from cloud_agent.storage._sql.sandbox_transitions import (
    REAP_ATTEMPT_GROUP_SQL,
    REAP_ATTEMPT_MEMBERS_SQL,
    REAP_SETTLED_ATTEMPT_MEMBERS_SQL,
    RELEASE_CLAIM_MEMBERS_SQL,
    RELEASE_RESIDENCY_MEMBERS_SQL,
    TRANSITION_GROUP_SQL,
    TRANSITION_MEMBERS_SQL,
)
from cloud_agent.storage._sql.trajectory_events import record_end
from cloud_agent_shared.sandbox_restore import (
    CHECKPOINT_INVALID_RELEASE_REASON,
    RESTORE_FAILED_RELEASE_REASON,
)

if TYPE_CHECKING:
    from cloud_agent.domain.goals import GoalReportEnvelope


@dataclass(frozen=True, slots=True)
class Finished:
    """The host says how the turn ended, or the control plane refuses it as it is claimed.

    Its caller has locked the attempt under its lease, then the conversation.
    """

    job_id: str
    attempt_id: int
    #: The lease, asked again by the statement that ends the turn.
    lease_generation: int
    from_states: tuple[str, ...]
    #: One of ``TERMINAL_STATES``.
    state: str
    detail: str | None = None
    #: The commit the host resolved, kept only if the turn has none.
    base_sha: str | None = None
    goal_report: GoalReportEnvelope | None = None
    #: The turn's terminals could not be resumed: the terminal replay does it later.
    terminals_left: bool = False


@dataclass(frozen=True, slots=True)
class HandedBack:
    """The host or the control plane gives the claim back, for ``reason``, before the prompt.

    Its caller has locked the attempt under its lease. The conversation is locked here, once the
    attempt is known to have admitted no prompt.
    """

    attempt_id: int
    reason: str
    retry_after_seconds: float = 0


@dataclass(frozen=True, slots=True)
class LeaseExpired:
    """The attempt's lease ended, and nobody has said how its turn went.

    Its caller has locked the attempt, the turn and the conversation. What the membership named
    was read without its lock.
    """

    job_id: str
    attempt_id: int
    thread_id: str
    host_id: str | None
    #: How many attempts may run before the turn fails.
    max_attempts: int
    state: str
    cancel_requested: bool
    #: Another one once the turn has moved on.
    current_attempt_id: int | None
    sandbox_id: str | None = None
    member_attempt_id: int | None = None
    admitted_job_id: str | None = None
    last_settled_job_id: str | None = None


@dataclass(frozen=True, slots=True)
class Ended:
    """What a call wrote."""

    #: The turn whose attempt ended.
    job_id: str
    #: Every turn whose state the call changed: that one, unless it had moved on or ended before,
    #: and those that failed behind it.
    turns: tuple[ChangedTurn, ...]
    #: The residency whose process its host still has to end, if any.
    cleanup_residency: dict[str, Any] | None = None

    @property
    def state(self) -> str | None:
        """What became of the turn whose attempt ended. ``None`` if the call left it as it was."""
        return next((turn.state for turn in self.turns if turn.job_id == self.job_id), None)


async def end_turns(conn: Any, cause: Finished) -> Ended | None:
    """End the turns that ``cause`` says have ended.

    ``None``, with nothing written, when the turn no longer runs under the attempt's lease. Raises
    :class:`~cloud_agent.domain.conversation_refusals.TurnNotSettled` for a success that never
    settled.
    """
    job_id, attempt_id, detail = cause.job_id, cause.attempt_id, cause.detail
    # A success without the native turn ordinal settlement assigns is a protocol violation, which
    # the schema refuses.
    try:
        ended = await _write_finished_turn(conn, cause)
    except asyncpg.CheckViolationError as exc:
        if "native_turn" not in str(exc):
            raise
        raise TurnNotSettled from exc
    if ended is None:
        return None
    if cause.goal_report is not None:
        # One commit, or the goal decision would judge the turn without its report.
        await conn.execute(
            """
            UPDATE agent_jobs
            SET goal_report_parse = $2, goal_report_outcome = $3,
                goal_report_reason = $4, goal_report_detail = $5,
                updated_at = NOW()
            WHERE id = $1
            """,
            job_id,
            cause.goal_report.parse_result,
            cause.goal_report.outcome,
            cause.goal_report.reason,
            cause.goal_report.detail,
        )
    # A turn that ends while its attempt was recreating the group admitted nothing: hand the group
    # back to its checkpoint first, so the backstop below does not read the missing container as
    # lost context.
    thread_id = ended["thread_id"]
    await release_restore(conn, attempt_id, detail or "turn ended during sandbox restore")
    # Close the retained-sandbox turn boundary in the job outcome's transaction. Finishing before
    # settlement is either an admitted, ambiguous turn (LOST) or a pre-admission failure, which
    # leaves the chat its context. Also the crash backstop: the reaper no longer visits a terminal
    # job's ``active_attempt_id``.
    member = await conn.fetchrow(TRANSITION_MEMBERS_SQL, job_id, attempt_id, thread_id, detail)
    context_lost = member is not None and member["context_status"] == "lost"
    if member is not None:
        await conn.execute(
            TRANSITION_GROUP_SQL,
            member["sandbox_id"],
            bool(member["settled"]),
            context_lost,
            thread_id,
        )
    # Before the chat's next turn can be claimed, which must not borrow the process.
    await release_due_residencies(conn, thread_id)
    if context_lost:
        await _lose_attempt_context(conn, attempt_id)
        await say_chat_lost(conn, job_id)
        failed = await fail_unrunnable_follow_ups(conn, thread_id=thread_id)
    finished = await conn.fetchrow(
        "UPDATE agent_attempts SET status = 'finished', finished_at = NOW() "
        "WHERE id = $1 AND status = 'running' RETURNING host_id",
        attempt_id,
    )
    # Only the call that closed the attempt gives its slot back.
    if finished is not None:
        await _attempt_ended(conn, attempt_id, host_id=finished["host_id"])
    await conn.execute(
        "UPDATE agent_jobs SET terminal_resume_pending = $2 WHERE id = $1",
        job_id,
        cause.terminals_left,
    )
    if not context_lost:
        failed = await fail_discontinuous_follow_ups(conn, parent_job_id=job_id)
    await arm_finish_wakeup(conn, ended, job_id=job_id)
    return Ended(job_id, (ChangedTurn(job_id, thread_id, cause.state), *failed))


@overload
async def end_attempt(conn: Any, cause: HandedBack) -> Ended | None: ...
@overload
async def end_attempt(conn: Any, cause: LeaseExpired) -> Ended: ...
async def end_attempt(conn: Any, cause: HandedBack | LeaseExpired) -> Ended | None:
    """End an attempt that did not say how its turn ended, and put the turn back in the queue.

    The turn ends too if it may not run again. ``None``, with nothing written, when a claim is
    handed back whose prompt was admitted.
    """
    if isinstance(cause, HandedBack):
        return await _hand_back(conn, cause)
    return await _expire(conn, cause)


async def _write_finished_turn(conn: Any, cause: Finished) -> Any:
    """The turn's fenced UPDATE; ``None`` when fenced out."""
    return await conn.fetchrow(
        f"""
        UPDATE agent_jobs j
        SET state = $4,
            detail = {ended_detail("$4", "$5")},
            base_sha = COALESCE(j.base_sha, $7),
            updated_at = NOW()
        WHERE j.id = $1
          AND j.state = ANY($3::text[])
          AND j.current_attempt_id = $2
          AND EXISTS (
                SELECT 1 FROM agent_attempts a
                WHERE {leased_attempt_sql("$2", "$6")}
          )
        RETURNING j.id, j.thread_id, j.goal_id, j.goal_revision,
                  j.turn_source, j.parent_job_id
        """,
        cause.job_id,
        cause.attempt_id,
        list(cause.from_states),
        cause.state,
        cause.detail,
        cause.lease_generation,
        cause.base_sha,
    )


async def _attempt_ended(conn: Any, attempt_id: int, *, host_id: str | None) -> None:
    """Every attempt passes here once, whoever ended it, after its row and its group are written.

    The host's row is the last in the lock order, so nothing here may lock one that comes before.
    """
    await record_end(conn, attempt_id)
    await release_host_slot(conn, host_id)


async def _store_event(
    conn: Any, job_id: str, attempt_id: int, event_type: str, payload: dict[str, Any]
) -> None:
    # The batch insert (``_sql/events.py``) relies on the attempt's row being locked.
    await insert_events(
        conn,
        job_id=job_id,
        attempt_id=attempt_id,
        events=[ReportedEvent.now(event_type, payload)],
    )


async def _lose_attempt_context(conn: Any, attempt_id: int) -> None:
    await conn.execute(
        "UPDATE agent_attempts SET context_status = 'lost' WHERE id = $1", attempt_id
    )


# -- a claim that is handed back ----------------------------------------------


async def _hand_back(conn: Any, cause: HandedBack) -> Ended | None:
    attempt_id, reason = cause.attempt_id, cause.reason
    aborted = await conn.fetchrow(
        """
        UPDATE agent_attempts
        SET status = $2, release_reason = $3, finished_at = NOW()
        WHERE id = $1
          AND NOT EXISTS (
                SELECT 1 FROM agent_thread_sandbox_memberships m
                WHERE m.admitted_job_id = agent_attempts.job_id
          )
        RETURNING job_id, host_id, thread_id
        """,
        attempt_id,
        ATTEMPT_ABORTED,
        reason,
    )
    if aborted is None:
        return None
    job_id, thread_id = aborted["job_id"], aborted["thread_id"]
    # Attempt, conversation, job. A release that lands on ``cancelled`` pauses an automatic
    # round's goal, which writes the conversation.
    await lock_conversation_by_job(conn, job_id=job_id)
    # The store's own job id, not the caller's: `agent_job_events.job_id` has no foreign key, so a
    # mismatched pair would write into another tenant's stream.
    await _store_event(conn, job_id, attempt_id, EVENT_ATTEMPT_ABORTED, {"reason": reason})
    # Fenced on this attempt still being current. A cancelled owner gets `cancelled`: nothing
    # would ever move a `queued` row with `cancel_requested` again.
    state = await conn.fetchval(
        """
        UPDATE agent_jobs
        SET state = CASE WHEN cancel_requested THEN 'cancelled' ELSE 'queued' END,
            terminal_resume_pending = cancel_requested,
            detail = CASE WHEN cancel_requested THEN COALESCE(stop_reason, detail)
                          ELSE detail END,
            current_attempt_id = NULL,
            claim_retry_at = CASE WHEN cancel_requested OR $3::double precision = 0 THEN NULL
                                 ELSE clock_timestamp() + make_interval(secs => $3) END,
            updated_at = NOW()
        WHERE id = $1 AND current_attempt_id = $2 AND state = 'running'
        RETURNING state
        """,
        job_id,
        attempt_id,
        cause.retry_after_seconds,
    )
    if state == QUEUED:
        await conn.execute(HAND_OVER_AGAIN_SQL, job_id)
    # A member still naming the attempt would refuse every later reservation. The restore release
    # below reads a restoring group's reservation, so that one stays.
    await conn.execute(RELEASE_CLAIM_MEMBERS_SQL, attempt_id, thread_id)
    # Spends one of the group's restore attempts only if the restore may have begun: its host
    # reserved the group, or says the restore failed.
    restored_state = await release_restore(
        conn,
        attempt_id,
        f"sandbox restore released: {reason}",
        reported_failed=reason
        in (RESTORE_FAILED_RELEASE_REASON, CHECKPOINT_INVALID_RELEASE_REASON),
        checkpoint_valid=False if reason == CHECKPOINT_INVALID_RELEASE_REASON else None,
    )
    failed: list[ChangedTurn] = []
    if restored_state == "lost":
        # Its checkpoint is invalid: this turn and those behind it can never run.
        if state == QUEUED:
            # First, so that a goal whose own round this was says which round it is.
            await goal_after_terminal(
                conn,
                job_id=job_id,
                thread_id=thread_id,
                state=FAILED,
                detail="the automatic round could not run: its sandbox could not be restored",
            )
        failed = await fail_unrunnable_follow_ups(
            conn, thread_id=thread_id, cause="the sandbox could not be restored"
        )
    if state == CANCELLED:
        # As a cancel in the queue: an automatic round stops its goal with it, or the scheduling
        # sweep would arm the goal again.
        await goal_after_terminal(
            conn,
            job_id=job_id,
            thread_id=thread_id,
            state=CANCELLED,
            detail="the automatic round was cancelled before it ran",
        )
        failed += await fail_discontinuous_follow_ups(conn, parent_job_id=job_id)
    # The slot last, as in :func:`_expire`: the host row comes after the group, which the restore
    # above may take. Hung off the guarded attempt UPDATE, so it runs once even when the job UPDATE
    # changed no row.
    await _attempt_ended(conn, attempt_id, host_id=aborted["host_id"])
    # The turn itself is among those that failed, if it was in the queue again.
    if state is not None and all(turn.job_id != job_id for turn in failed):
        failed.insert(0, ChangedTurn(job_id, thread_id, state))
    return Ended(job_id, tuple(failed))


# -- a lease that expired -----------------------------------------------------


@dataclass(frozen=True, slots=True)
class _LapsedTurn:
    """What an expired attempt left behind in its chat's membership."""

    #: The prompt was admitted and its turn never settled.
    admitted: bool
    #: The CLI may have run, or a container may exist, with nobody to say so.
    indeterminate: bool
    #: The turn settled; only its job's final transition is missing.
    settled: bool


@dataclass(frozen=True, slots=True)
class _Outcome:
    """What the turn becomes; ``detail`` is ``None`` to leave the turn's own."""

    state: str
    detail: str | None = None


async def _expire(conn: Any, cause: LeaseExpired) -> Ended:
    job_id, attempt_id = cause.job_id, cause.attempt_id
    changed: list[ChangedTurn] = []
    attempt_no = await conn.fetchval(
        "UPDATE agent_attempts SET status = 'superseded', finished_at = NOW() WHERE id = $1 "
        "RETURNING attempt_no",
        attempt_id,
    )
    superseded = {"attempt_no": attempt_no, "reason": "lease_expired"}
    await _store_event(conn, job_id, attempt_id, EVENT_ATTEMPT_SUPERSEDED, superseded)
    lapsed = await _end_lapsed_restore(conn, cause, _lapsed_turn(cause))
    lapsed, cleanup_residency = await _end_member_turn(conn, cause, lapsed, failed=changed)
    state: str | None = None
    # Closing a stale attempt of an already-moved-on job is enough.
    if cause.current_attempt_id == attempt_id and cause.state not in TERMINAL_STATES:
        outcome = _final_outcome(cause, lapsed) or await _retry_outcome(conn, cause)
        await _write_outcome(conn, job_id, outcome)
        state = outcome.state
        changed.insert(0, ChangedTurn(job_id, cause.thread_id, state))
    if state in TERMINAL_STATES:
        # A reaped turn never reaches ``arm_finish_wakeup``, so its goal stops here.
        await goal_after_terminal(conn, job_id=job_id, thread_id=cause.thread_id, state=state)
        if lapsed.indeterminate:
            await say_chat_lost(conn, job_id)
        else:
            # Ending an indeterminate turn has already failed every unrunnable descendant.
            changed += await fail_discontinuous_follow_ups(conn, parent_job_id=job_id)
    # The slot last: claiming or finishing a sibling takes the group before the host row.
    await _attempt_ended(conn, attempt_id, host_id=cause.host_id)
    return Ended(job_id, tuple(changed), cleanup_residency)


def _lapsed_turn(cause: LeaseExpired) -> _LapsedTurn:
    """How far the attempt's turn got, by what the membership named."""
    settled = cause.last_settled_job_id == cause.job_id
    names_job = cause.admitted_job_id == cause.job_id
    active = cause.member_attempt_id == cause.attempt_id
    return _LapsedTurn(
        admitted=names_job and not settled,
        indeterminate=(names_job or active) and not settled,
        settled=settled and names_job,
    )


async def _end_lapsed_restore(conn: Any, cause: LeaseExpired, lapsed: _LapsedTurn) -> _LapsedTurn:
    """Give back the group the attempt was restoring, if it was restoring one."""
    # It admitted nothing: admission waits for the recreated container. The group goes back to
    # its checkpoint and the turn to the queue: an expired lease says nothing of the checkpoint.
    restored_state = await release_restore(conn, cause.attempt_id, "sandbox restore lease expired")
    return lapsed if restored_state is None else replace(lapsed, indeterminate=False)


async def _end_member_turn(
    conn: Any, cause: LeaseExpired, lapsed: _LapsedTurn, *, failed: list[ChangedTurn]
) -> tuple[_LapsedTurn, dict[str, Any] | None]:
    """Take the turn off its chat's membership, losing the context it left unknown.

    Returns what the membership then says of the turn, and the residency whose process the
    host still has to clean up, if any. Adds the turns that fail with the context to ``failed``.
    """
    if lapsed.indeterminate:
        # Even before admission, an expired runner may have created a container without
        # reporting it, so every expired retained activation fails closed.
        lost_member = await conn.fetchrow(
            REAP_ATTEMPT_MEMBERS_SQL,
            cause.job_id,
            cause.attempt_id,
            cause.thread_id,
            cause.sandbox_id,
        )
        if lost_member is None:
            # A writer that does not take the attempt released the activation since the
            # locking read: nothing was marked lost, so the turn ends as any expired one.
            return replace(lapsed, indeterminate=False), None
        return lapsed, await _lose_member_context(
            conn,
            cause,
            residency_generation=int(lost_member["residency_generation"] or 0),
            failed=failed,
        )
    if lapsed.settled:
        # Only the final job transition was lost: never replay this prompt, nor relabel its
        # usable context lost. The job fails for its owner to review.
        await conn.execute(
            REAP_SETTLED_ATTEMPT_MEMBERS_SQL, cause.job_id, cause.attempt_id, cause.thread_id
        )
        await release_due_residencies(conn, cause.thread_id)
    return lapsed, None


async def _lose_member_context(
    conn: Any, cause: LeaseExpired, *, residency_generation: int, failed: list[ChangedTurn]
) -> dict[str, Any] | None:
    """Carry a member just marked lost to its group, residency, attempt and follow-ups."""
    cleanup_residency: dict[str, Any] | None = None
    await conn.execute(REAP_ATTEMPT_GROUP_SQL, cause.sandbox_id)
    if residency_generation > 0:
        released = await conn.fetchrow(
            RELEASE_RESIDENCY_MEMBERS_SQL, cause.thread_id, residency_generation, None
        )
        if released is not None:
            cleanup_residency = dict(released)
    await _lose_attempt_context(conn, cause.attempt_id)
    failed += await fail_unrunnable_follow_ups(conn, thread_id=cause.thread_id)
    return cleanup_residency


def _final_outcome(cause: LeaseExpired, lapsed: _LapsedTurn) -> _Outcome | None:
    """How the turn ends if it may not run again; ``None`` leaves it to the retry budget."""
    cancelled = cause.cancel_requested
    if lapsed.indeterminate:
        if cancelled:
            return _Outcome(CANCELLED, "cancelled after an indeterminate retained Agent CLI turn")
        if lapsed.admitted:
            return _Outcome(
                FAILED, "retained Agent CLI turn became indeterminate after prompt admission"
            )
        return _Outcome(FAILED, "retained sandbox activation lease expired; context marked lost")
    if lapsed.settled:
        if cancelled:
            return _Outcome(CANCELLED, "cancelled after the Agent CLI turn settled")
        return _Outcome(
            FAILED,
            "Agent CLI context settled, but job finalization expired; the prompt was not replayed",
        )
    if cancelled:
        return _Outcome(CANCELLED)
    return None


async def _retry_outcome(conn: Any, cause: LeaseExpired) -> _Outcome:
    """The queue while the turn has a try left."""
    # Only attempts that ran spend the budget: one the platform aborted before the agent started
    # is free.
    spent = await conn.fetchval(
        "SELECT count(*) FROM agent_attempts WHERE job_id = $1 AND status <> $2",
        cause.job_id,
        ATTEMPT_ABORTED,
    )
    if spent < cause.max_attempts:
        return _Outcome(QUEUED)
    return _Outcome(FAILED, f"exhausted {cause.max_attempts} attempts (lease expired)")


async def _write_outcome(conn: Any, job_id: str, outcome: _Outcome) -> None:
    if outcome.state in TERMINAL_STATES:
        await conn.execute(
            f"""
            UPDATE agent_jobs j
            SET state = $2,
                detail = {ended_detail("$2", "$3")},
                terminal_resume_pending = TRUE,
                updated_at = NOW()
            WHERE j.id = $1
            """,
            job_id,
            outcome.state,
            outcome.detail,
        )
        return
    await conn.execute(
        "UPDATE agent_jobs SET state = 'queued', updated_at = NOW() WHERE id = $1", job_id
    )
    await conn.execute(HAND_OVER_AGAIN_SQL, job_id)
