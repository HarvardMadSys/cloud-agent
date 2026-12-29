"""The turn ledger: how a turn ends, or goes back to the queue, with all that follows.

A *cause* says which turn it is about and what its caller has locked. Three causes end the attempt
of a running turn, and :func:`end_turns` or :func:`end_attempt` takes them:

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
              Failed if more had. As its host had    restore had begun
              decided if it settled and said so.
              Cancelled if a Stop waits
============  =====================================  =============================================

An attempt that was restoring a sandbox gives it back to its checkpoint first, which takes the
attempt off the membership: that never loses the chat, unless the checkpoint is given up.
A turn whose prompt was admitted, or that settled, never goes back to the queue. The rules are
functions in :mod:`cloud_agent.domain.turn_endings`. What a membership or a group becomes stays with
the statements of :mod:`cloud_agent.storage._sql.sandbox_transitions`.

The other causes end turns that wait in the queue. They have no attempt and are often several.
:func:`end_turns` takes them too:

================  =========  ================================
Cause             The turns  The goal
================  =========  ================================
StoppedInQueue    Cancelled  Pauses if the turn was its round
ChatsDeleted      Cancelled  Its caller pauses it
AccessEnded       Cancelled  Its caller pauses it
RoundsWithdrawn   Cancelled  Its caller writes it
ContextLost       Failed     Pauses if a turn failed
ContextFoundLost  Failed     Pauses if a turn failed
================  =========  ================================

Both functions run in their caller's transaction and write the turn, its attempt, its chat's
membership and group, the goal, the turns queued behind it, the messages sent into it, the host's
slot and the event of an attempt that did not finish. The caller keeps the fence, the first locks
and waking the turn's readers after the commit. The locks follow the order in
:mod:`cloud_agent.storage`.

The ends of a running turn differ in three ways that nobody chose. Each is kept as it was:

- A finish closes the attempt and gives back the slot in the middle, the others first and last.
- A turn that goes back to the queue forgets its attempt when it is handed back, and names it still
  when the lease expired.
- The reaper decides by a membership that it read without a lock, and looks again when its write
  finds nothing.

Nothing else ends a turn: ``tests/unit/test_job_state_transitions.py`` lists every statement that
writes a turn's state.
"""

from __future__ import annotations

import json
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
from cloud_agent.domain.goals import GoalReportEnvelope
from cloud_agent.domain.pending_messages import QUEUE_PAUSED_FAILED
from cloud_agent.domain.sandbox_group import GroupState
from cloud_agent.domain.turn_endings import (
    CONTEXT_LOST,
    Ending,
    Goal,
    Reached,
    RunningTurn,
    SettledOutcome,
    finished,
    handed_back,
    how_far,
    lease_expired,
    not_run_because,
    wait_before_retry,
)
from cloud_agent.logging_utils import get_logger
from cloud_agent.storage._sql.events import insert_events
from cloud_agent.storage._sql.fences import leased_attempt_sql
from cloud_agent.storage._sql.goals import (
    PAUSE_GOALS_SQL,
    arm_finish_wakeup,
    free_parked_wakeups,
    goal_after_terminal,
)
from cloud_agent.storage._sql.hosts import release_host_slot
from cloud_agent.storage._sql.jobs import lock_conversation_by_job
from cloud_agent.storage._sql.pending_messages import HAND_OVER_AGAIN_SQL, PAUSE_QUEUE_SQL
from cloud_agent.storage._sql.residency_ends import release_due_residencies
from cloud_agent.storage._sql.rows import load_json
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
from cloud_agent.storage._sql.turn_tries import read_tries
from cloud_agent_shared.sandbox_restore import (
    CHECKPOINT_INVALID_RELEASE_REASON,
    RESTORE_FAILED_RELEASE_REASON,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class Finished:
    """The host says how the turn ended, or the control plane refuses it as it is claimed.

    Its caller has locked the attempt under its lease, then the conversation.
    """

    job_id: str
    attempt_id: int
    #: The lease, asked again by the statement that ends the turn.
    lease_generation: int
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
    #: How long no host claims the turn again. ``None``: as the rules say for the reason.
    retry_after_seconds: float | None = None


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
    #: How many attempts of the turn ran, this one included, and how many may before it fails.
    attempts: int
    max_attempts: int
    state: str
    turn: RunningTurn
    #: Another one once the turn has moved on.
    current_attempt_id: int | None
    sandbox_id: str | None = None
    member_attempt_id: int | None = None
    admitted_job_id: str | None = None
    last_settled_job_id: str | None = None


@dataclass(frozen=True, slots=True)
class StoppedInQueue:
    """The owner stops a turn that waits in the queue.

    Its caller has locked the conversation and then the turn, and has seen that it is queued.
    """

    job_id: str
    thread_id: str


@dataclass(frozen=True, slots=True)
class ChatsDeleted:
    """The owner deletes these chats. Their running turns are only asked to stop, by the caller.

    It has locked the conversations, in id order.
    """

    thread_ids: Sequence[str]


@dataclass(frozen=True, slots=True)
class AccessEnded:
    """This owner may not use Agent any more. Their running turns are asked to stop by the caller.

    It has locked all the owner's conversations, in id order.
    """

    user_id: str


@dataclass(frozen=True, slots=True)
class RoundsWithdrawn:
    """The goals of these chats stopped, were replaced or were cleared: no queued round may run.

    Its caller has locked the conversations, and writes the goals.
    """

    thread_ids: Sequence[str]


@dataclass(frozen=True, slots=True)
class ContextLost:
    """This chat's context was just lost: no claim ever takes its queued turns.

    Every transition to LOST ends them so in the transaction that fences the sandbox row, and has
    locked the conversation.
    """

    thread_id: str
    #: What lost it, as the end of a sentence.
    why: str = CONTEXT_LOST


@dataclass(frozen=True, slots=True)
class ContextFoundLost:
    """Chats may have lost their context or their group without an end of their queued turns.

    Failing a turn writes its conversation's activity time, so the conversations are locked here
    first, in id order and ``SKIP LOCKED``. A caller that ends a turn has locked its own already, and
    one that somebody else holds is left to the next sweep.
    """

    #: Only the chat whose queued turn follows this one. ``None`` for the sweep, which finds the
    #: rest, such as a Fork sibling's queued turns.
    parent_job_id: str | None = None


#: Why turns end that wait in the queue.
type QueuedCause = (
    StoppedInQueue | ChatsDeleted | AccessEnded | RoundsWithdrawn | ContextLost | ContextFoundLost
)


@dataclass(frozen=True, slots=True)
class ChangedTurn:
    """A turn whose state a call wrote."""

    job_id: str
    thread_id: str
    state: str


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


@overload
async def end_turns(conn: Any, cause: Finished) -> Ended | None: ...
@overload
async def end_turns(conn: Any, cause: QueuedCause) -> list[ChangedTurn]: ...
async def end_turns(conn: Any, cause: Finished | QueuedCause) -> Ended | list[ChangedTurn] | None:
    """End the turns that ``cause`` is about.

    A finish returns ``None``, with nothing written, when the turn no longer runs under the
    attempt's lease. It raises :class:`~cloud_agent.domain.conversation_refusals.TurnNotSettled` for
    a success that never settled. For turns that wait in the queue, returns each that ended.
    """
    match cause:
        case Finished():
            return await _finish(conn, cause)
        case StoppedInQueue():
            return await _stop_in_queue(conn, cause)
        case ChatsDeleted():
            return await _cancel_with_chats(conn, cause)
        case AccessEnded():
            return await _cancel_with_access(conn, cause)
        case RoundsWithdrawn():
            return await _withdraw_rounds(conn, cause)
        case ContextLost():
            return await _fail_without_context(conn, cause)
        case ContextFoundLost():
            return await _fail_discontinuous(conn, cause)


@overload
async def end_attempt(conn: Any, cause: HandedBack) -> Ended | None: ...
@overload
async def end_attempt(conn: Any, cause: LeaseExpired) -> Ended: ...
async def end_attempt(conn: Any, cause: HandedBack | LeaseExpired) -> Ended | None:
    """End an attempt that did not say how its turn ended, and put the turn back in the queue.

    The turn ends too if it may not run again. ``None``, with nothing written, when a claim is
    handed back whose prompt was admitted, or that settled.
    """
    if isinstance(cause, HandedBack):
        return await _hand_back(conn, cause)
    return await _expire(conn, cause)


# -- what every cause shares --------------------------------------------------


#: The columns of a turn ``j`` that :func:`running_turn` reads.
RUNNING_TURN_SQL = "j.cancel_requested, j.stop_reason, j.detail, j.settled_outcome"


def running_turn(row: Any) -> RunningTurn:
    """What the rules know of a turn, from its row."""
    return RunningTurn(
        cancel_requested=row["cancel_requested"],
        stop_reason=row["stop_reason"],
        detail=row["detail"],
        outcome=_outcome_of(load_json(row["settled_outcome"])),
    )


def _outcome_of(stored: Any) -> SettledOutcome | None:
    """The outcome in the form :func:`store_outcome` writes. ``None`` for any other form.

    A later release may have written it before this one was started again.
    """
    if not isinstance(stored, dict) or stored.get("state") not in TERMINAL_STATES:
        return None
    detail = stored.get("detail")
    return SettledOutcome(stored["state"], detail if isinstance(detail, str) else None)


async def store_outcome(conn: Any, job_id: str, outcome: SettledOutcome) -> None:
    """Keep how the host decided that the turn ends, in the transaction that settles it.

    The caller holds the turn's lock. An outcome that the database refuses is left out: without
    it an expired lease fails the turn, but without the settlement the chat would lose its context.
    """
    try:
        async with conn.transaction():
            await conn.execute(
                "UPDATE agent_jobs SET settled_outcome = $2::jsonb WHERE id = $1",
                job_id,
                json.dumps({"state": outcome.state, "detail": outcome.detail}),
            )
    except asyncpg.PostgresError:
        logger.warning(
            "agent_settled_outcome_not_stored",
            exc_info=True,
            extra={"event": "agent_settled_outcome_not_stored", "job_id": job_id},
        )


@dataclass(frozen=True, slots=True)
class _Facts:
    turn: RunningTurn
    #: The attempt holds a group that it was to restore.
    restoring: bool


async def _read_facts(conn: Any, *, job_id: str, attempt_id: int) -> _Facts | None:
    """The turn as its conversation's lock, which the caller holds, keeps it.

    A Stop, a deletion and a report of a cut-short run all write it under that lock. Only the claim
    that made the attempt gives it a group to restore.
    """
    row = await conn.fetchrow(
        f"""
        SELECT {RUNNING_TURN_SQL},
               EXISTS (SELECT 1 FROM agent_sandboxes WHERE restore_attempt_id = $2) AS restoring
        FROM agent_jobs j WHERE j.id = $1
        """,
        job_id,
        attempt_id,
    )
    return None if row is None else _Facts(running_turn(row), restoring=row["restoring"])


async def _fail_turns_behind(
    conn: Any, ending: Ending, *, job_id: str, thread_id: str
) -> list[ChangedTurn]:
    """Fail the turns behind an ended one that can never run."""
    if ending.chat_ends is not None:
        return await _fail_without_context(conn, ContextLost(thread_id, ending.chat_ends))
    return await _fail_discontinuous(conn, ContextFoundLost(job_id))


async def _tell_goal(
    conn: Any, ending: Ending, *, job_id: str, thread_id: str, round_: Any = None
) -> None:
    """Free the wakeups that wait for an ended turn, then have its goal judge the round or pause.

    ``round_`` is the turn's row, which a cause has to read if its goal may have to judge it.
    """
    if ending.goal is Goal.JUDGES:
        assert round_ is not None, "a goal judges a turn by its row"
        await arm_finish_wakeup(conn, round_, job_id=job_id)
    elif ending.goal is Goal.PAUSES:
        await free_parked_wakeups(conn, job_id=job_id)
        await goal_after_terminal(
            conn,
            job_id=job_id,
            thread_id=thread_id,
            state=ending.state,
            detail=ending.goal_detail,
        )


async def _write_goal_report(conn: Any, job_id: str, report: GoalReportEnvelope) -> None:
    await conn.execute(
        """
        UPDATE agent_jobs
        SET goal_report_parse = $2, goal_report_outcome = $3,
            goal_report_reason = $4, goal_report_detail = $5,
            updated_at = NOW()
        WHERE id = $1
        """,
        job_id,
        report.parse_result,
        report.outcome,
        report.reason,
        report.detail,
    )


async def _write_detail(conn: Any, job_id: str, ending: Ending) -> None:
    await conn.execute(
        "UPDATE agent_jobs SET detail = $2, updated_at = NOW() WHERE id = $1",
        job_id,
        ending.detail,
    )


async def _lose_attempt_context(conn: Any, attempt_id: int) -> None:
    await conn.execute(
        "UPDATE agent_attempts SET context_status = 'lost' WHERE id = $1", attempt_id
    )


# -- an end that was reported --------------------------------------------------


async def _finish(conn: Any, cause: Finished) -> Ended | None:
    job_id, attempt_id = cause.job_id, cause.attempt_id
    facts = await _read_facts(conn, job_id=job_id, attempt_id=attempt_id)
    if facts is None:
        return None

    def decide(*, chat_lost: bool) -> Ending:
        return finished(
            facts.turn,
            cause.state,
            cause.detail,
            terminals_left=cause.terminals_left,
            chat_lost=chat_lost,
        )

    ending = decide(chat_lost=False)
    # A success without the native turn ordinal settlement assigns is a protocol violation, which
    # the schema refuses.
    try:
        ended = await _write_finished_turn(conn, cause, ending)
    except asyncpg.CheckViolationError as exc:
        if "native_turn" not in str(exc):
            raise
        raise TurnNotSettled from exc
    if ended is None:
        return None
    if cause.goal_report is not None:
        # One commit, or the goal decision would judge the turn without its report.
        await _write_goal_report(conn, job_id, cause.goal_report)
    thread_id = ended["thread_id"]
    if facts.restoring:
        # The turn admitted nothing: hand the group back to its checkpoint first, so the backstop
        # below does not read the missing container as lost context.
        await release_restore(conn, attempt_id, cause.detail or "turn ended during sandbox restore")
    # Close the retained-sandbox turn boundary in the job outcome's transaction. Finishing before
    # settlement is either an admitted, ambiguous turn (LOST) or a pre-admission failure, which
    # leaves the chat its context. Also the crash backstop: the reaper no longer visits a terminal
    # job's ``active_attempt_id``.
    member = await conn.fetchrow(
        TRANSITION_MEMBERS_SQL, job_id, attempt_id, thread_id, cause.detail
    )
    chat_lost = member is not None and member["context_status"] == "lost"
    if member is not None:
        await conn.execute(
            TRANSITION_GROUP_SQL,
            member["sandbox_id"],
            bool(member["settled"]),
            chat_lost,
            thread_id,
        )
    # Before the chat's next turn can be claimed, which must not borrow the process.
    await release_due_residencies(conn, thread_id)
    if chat_lost:
        known, ending = ending, decide(chat_lost=True)
        await _lose_attempt_context(conn, attempt_id)
        if ending.detail != known.detail:
            await _write_detail(conn, job_id, ending)
        failed = await _fail_turns_behind(conn, ending, job_id=job_id, thread_id=thread_id)
    closed = await conn.fetchrow(
        "UPDATE agent_attempts SET status = 'finished', finished_at = NOW() "
        "WHERE id = $1 AND status = 'running' RETURNING host_id",
        attempt_id,
    )
    # Only the call that closed the attempt gives its slot back.
    if closed is not None:
        await _attempt_ended(conn, attempt_id, host_id=closed["host_id"])
    await conn.execute(
        "UPDATE agent_jobs SET terminal_resume_pending = $2 WHERE id = $1",
        job_id,
        ending.terminals_left,
    )
    if not chat_lost:
        failed = await _fail_turns_behind(conn, ending, job_id=job_id, thread_id=thread_id)
    await _tell_goal(conn, ending, job_id=job_id, thread_id=thread_id, round_=ended)
    return Ended(job_id, (ChangedTurn(job_id, thread_id, ending.state), *failed))


async def _write_finished_turn(conn: Any, cause: Finished, ending: Ending) -> Any:
    """The turn's fenced UPDATE; ``None`` when fenced out."""
    return await conn.fetchrow(
        f"""
        UPDATE agent_jobs j
        SET state = $4, detail = $5,
            base_sha = COALESCE(j.base_sha, $6),
            updated_at = NOW()
        WHERE j.id = $1
          AND j.state = 'running'
          AND j.current_attempt_id = $2
          AND EXISTS (
                SELECT 1 FROM agent_attempts a
                WHERE {leased_attempt_sql("$2", "$3")}
          )
        RETURNING j.id, j.thread_id, j.goal_id, j.goal_revision,
                  j.turn_source, j.parent_job_id
        """,
        cause.job_id,
        cause.attempt_id,
        cause.lease_generation,
        ending.state,
        ending.detail,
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
                WHERE m.thread_id = agent_attempts.thread_id
                  AND agent_attempts.job_id IN (m.admitted_job_id, m.last_settled_job_id)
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
    facts = await _read_facts(conn, job_id=job_id, attempt_id=attempt_id)
    assert facts is not None, "an attempt has a turn"
    # Only a restore whose host found the checkpoint invalid can have it given up, which decides
    # what becomes of the turn.
    undecided = facts.restoring and reason == CHECKPOINT_INVALID_RELEASE_REASON
    checkpoint_lost = False
    if undecided:
        # The turn is locked before its sandbox, as always, and written once after it.
        await conn.execute("SELECT 1 FROM agent_jobs WHERE id = $1 FOR NO KEY UPDATE", job_id)
        checkpoint_lost = await _give_sandbox_back(conn, cause, facts, thread_id=thread_id)
    ending = handed_back(facts.turn, checkpoint_lost=checkpoint_lost)
    wait_s = cause.retry_after_seconds
    if wait_s is None:
        tries = await read_tries(conn, "a.id = $1", attempt_id)
        assert tries is not None, "the attempt was just written"
        wait_s = wait_before_retry(reason, tries)
    # Fenced on this attempt still being current.
    current = await conn.fetchval(
        """
        UPDATE agent_jobs
        SET state = $3, detail = $4, terminal_resume_pending = $5,
            current_attempt_id = NULL,
            claim_retry_at = CASE WHEN $3 <> 'queued' OR $6::double precision = 0 THEN NULL
                                 ELSE clock_timestamp() + make_interval(secs => $6) END,
            updated_at = NOW()
        WHERE id = $1 AND current_attempt_id = $2 AND state = 'running'
        RETURNING TRUE
        """,
        job_id,
        attempt_id,
        ending.state,
        ending.detail,
        ending.terminals_left,
        wait_s,
    )
    if current and ending.state == QUEUED:
        await conn.execute(HAND_OVER_AGAIN_SQL, job_id)
    if not undecided:
        await _give_sandbox_back(conn, cause, facts, thread_id=thread_id)
    failed: list[ChangedTurn] = []
    if ending.chat_ends is not None:
        this_failed = current and ending.state == FAILED
        if this_failed:
            # First, so that a goal whose own round this was says which round it is.
            await _tell_goal(conn, ending, job_id=job_id, thread_id=thread_id)
        failed = await _fail_turns_behind(conn, ending, job_id=job_id, thread_id=thread_id)
        if this_failed and not failed:
            # An owner's message stops the goal too, as one that failed behind it would have.
            await _pause_goal_without_context(conn, ContextLost(thread_id, ending.chat_ends))
    if current and ending.state == CANCELLED:
        await _tell_goal(conn, ending, job_id=job_id, thread_id=thread_id)
        if ending.chat_ends is None:
            failed = await _fail_turns_behind(conn, ending, job_id=job_id, thread_id=thread_id)
    # The slot last, as in :func:`_expire`: the host row comes after the group, which the restore
    # above may take. Hung off the guarded attempt UPDATE, so it runs once even when the job UPDATE
    # changed no row.
    await _attempt_ended(conn, attempt_id, host_id=aborted["host_id"])
    if current:
        failed.insert(0, ChangedTurn(job_id, thread_id, ending.state))
    return Ended(job_id, tuple(failed))


async def _give_sandbox_back(
    conn: Any, cause: HandedBack, facts: _Facts, *, thread_id: str
) -> bool:
    """Take the attempt off its chat's sandbox. Returns whether the checkpoint is given up."""
    # A member still naming the attempt would refuse every later reservation. The restore release
    # below reads a restoring group's reservation, so that one stays.
    await conn.execute(RELEASE_CLAIM_MEMBERS_SQL, cause.attempt_id, thread_id)
    if not facts.restoring:
        return False
    # Spends one of the group's restore attempts only if the restore may have begun: its host
    # reserved the group, or says the restore failed.
    invalid = cause.reason == CHECKPOINT_INVALID_RELEASE_REASON
    restored_state = await release_restore(
        conn,
        cause.attempt_id,
        f"sandbox restore released: {cause.reason}",
        reported_failed=invalid or cause.reason == RESTORE_FAILED_RELEASE_REASON,
        checkpoint_valid=False if invalid else None,
    )
    return restored_state == "lost"


# -- a lease that expired -----------------------------------------------------

#: What the goal of a round says whose last events may be missing.
_REPORT_UNREAD = "the end of the round did not arrive, so its report was not read"


async def _expire(conn: Any, cause: LeaseExpired) -> Ended:
    job_id, attempt_id = cause.job_id, cause.attempt_id
    attempt_no = await conn.fetchval(
        "UPDATE agent_attempts SET status = 'superseded', finished_at = NOW() WHERE id = $1 "
        "RETURNING attempt_no",
        attempt_id,
    )
    superseded = {"attempt_no": attempt_no, "reason": "lease_expired"}
    await _store_event(conn, job_id, attempt_id, EVENT_ATTEMPT_SUPERSEDED, superseded)
    got = how_far(
        job_id=job_id,
        attempt_id=attempt_id,
        admitted_job_id=cause.admitted_job_id,
        last_settled_job_id=cause.last_settled_job_id,
        active_attempt_id=cause.member_attempt_id,
    )
    # A turn whose attempt was restoring a group admitted nothing: admission waits for the
    # recreated container. The group goes back to its checkpoint and the turn to the queue: an
    # expired lease says nothing of the checkpoint.
    restored = await release_restore(conn, attempt_id, "sandbox restore lease expired")
    if restored is not None and got.loses_chat:
        got = Reached.NOTHING
    changed: list[ChangedTurn] = []
    got, cleanup_residency = await _end_member_turn(conn, cause, got, failed=changed)
    # Closing a stale attempt of an already-moved-on job is enough.
    if cause.current_attempt_id == attempt_id and cause.state not in TERMINAL_STATES:
        changed = [*await _end_expired_turn(conn, cause, got), *changed]
    # The slot last: claiming or finishing a sibling takes the group before the host row.
    await _attempt_ended(conn, attempt_id, host_id=cause.host_id)
    return Ended(job_id, tuple(changed), cleanup_residency)


#: Errors that the next pass may not meet, so it ends the attempt instead.
_MAY_PASS = (
    asyncpg.TransactionRollbackError,
    asyncpg.LockNotAvailableError,
    asyncpg.QueryCanceledError,
)


async def _end_expired_turn(conn: Any, cause: LeaseExpired, got: Reached) -> list[ChangedTurn]:
    """Write what becomes of the turn, and of what waits for it.

    An outcome that the database refuses, such as the success of a turn without a native number,
    counts as none: the attempt has to close.
    """

    def decide(turn: RunningTurn) -> Ending:
        return lease_expired(turn, got, attempts=cause.attempts, max_attempts=cause.max_attempts)

    if cause.turn.outcome is not None:
        try:
            async with conn.transaction():
                return await _write_expired_turn(conn, cause, decide(cause.turn))
        except asyncpg.PostgresError as exc:
            if isinstance(exc, _MAY_PASS):
                raise
            logger.warning(
                "agent_settled_outcome_refused",
                exc_info=True,
                extra={"event": "agent_settled_outcome_refused", "job_id": cause.job_id},
            )
    return await _write_expired_turn(conn, cause, decide(replace(cause.turn, outcome=None)))


async def _write_expired_turn(conn: Any, cause: LeaseExpired, ending: Ending) -> list[ChangedTurn]:
    job_id, thread_id = cause.job_id, cause.thread_id
    ended = await conn.fetchrow(
        """
        UPDATE agent_jobs
        SET state = $2, detail = $3,
            terminal_resume_pending = terminal_resume_pending OR $4,
            updated_at = NOW()
        WHERE id = $1
        RETURNING thread_id, turn_source, goal_id, goal_revision
        """,
        job_id,
        ending.state,
        ending.detail,
        ending.terminals_left,
    )
    changed = [ChangedTurn(job_id, thread_id, ending.state)]
    if ending.state == QUEUED:
        await conn.execute(HAND_OVER_AGAIN_SQL, job_id)
        return changed
    if ending.events_missing:
        await _allow_for_missing_events(conn, ended, job_id=job_id)
    await _tell_goal(conn, ending, job_id=job_id, thread_id=thread_id, round_=ended)
    # Those of a chat that was lost have failed already.
    if ending.chat_ends is None:
        changed += await _fail_turns_behind(conn, ending, job_id=job_id, thread_id=thread_id)
    return changed


async def _allow_for_missing_events(conn: Any, turn: Any, *, job_id: str) -> None:
    """Keep what the turn's missing events would have said from being taken for granted."""
    if turn["turn_source"] == "goal" and turn["goal_id"] is not None:
        report = GoalReportEnvelope("unavailable", detail=_REPORT_UNREAD)
        await _write_goal_report(conn, job_id, report)
    # The message goes back in line, and only the owner knows whether to send it again.
    await conn.execute(
        PAUSE_QUEUE_SQL + " AND EXISTS (SELECT 1 FROM agent_pending_messages s "
        "WHERE s.send_now_job_id = $3 AND s.state = 'sending')",
        [turn["thread_id"]],
        QUEUE_PAUSED_FAILED,
        job_id,
    )


async def _end_member_turn(
    conn: Any, cause: LeaseExpired, got: Reached, *, failed: list[ChangedTurn]
) -> tuple[Reached, dict[str, Any] | None]:
    """Take the turn off its chat's membership, losing the context it left unknown.

    Returns how far the turn got by what the membership then says, and the residency whose process
    the host still has to clean up, if any. Adds the turns that fail with the context to ``failed``.
    """
    if got.loses_chat:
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
            return Reached.NOTHING, None
        return got, await _lose_member_context(
            conn,
            cause,
            residency_generation=int(lost_member["residency_generation"] or 0),
            failed=failed,
        )
    if got is Reached.SETTLED:
        # Only the final job transition was lost: never replay this prompt, nor relabel its
        # usable context lost. The job fails for its owner to review.
        await conn.execute(
            REAP_SETTLED_ATTEMPT_MEMBERS_SQL, cause.job_id, cause.attempt_id, cause.thread_id
        )
        await release_due_residencies(conn, cause.thread_id)
    return got, None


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
    failed += await _fail_without_context(conn, ContextLost(cause.thread_id))
    return cleanup_residency


# -- turns that wait in the queue ---------------------------------------------


async def _stop_in_queue(conn: Any, cause: StoppedInQueue) -> list[ChangedTurn]:
    job_id, thread_id = cause.job_id, cause.thread_id
    await conn.execute(
        "UPDATE agent_jobs SET state = 'cancelled', cancel_requested = TRUE, "
        "terminal_resume_pending = TRUE, updated_at = NOW() WHERE id = $1",
        job_id,
    )
    # An automatic round's goal stops in the same transaction.
    await goal_after_terminal(
        conn,
        job_id=job_id,
        thread_id=thread_id,
        state=CANCELLED,
        detail="the automatic round was cancelled before it ran",
    )
    failed = await _fail_discontinuous(conn, ContextFoundLost(job_id))
    return [ChangedTurn(job_id, thread_id, CANCELLED), *failed]


async def _cancel_with_chats(conn: Any, cause: ChatsDeleted) -> list[ChangedTurn]:
    # Claims read the tombstone only for an automatic round, so any other queued turn
    # is cancelled here.
    rows = await conn.fetch(
        "UPDATE agent_jobs SET state = 'cancelled', cancel_requested = TRUE, "
        "terminal_resume_pending = TRUE, updated_at = NOW() "
        "WHERE thread_id = ANY($1::text[]) AND state = 'queued' RETURNING id, thread_id",
        cause.thread_ids,
    )
    return [ChangedTurn(row["id"], row["thread_id"], CANCELLED) for row in rows]


async def _cancel_with_access(conn: Any, cause: AccessEnded) -> list[ChangedTurn]:
    rows = await conn.fetch(
        "UPDATE agent_jobs SET state = 'cancelled', cancel_requested = TRUE, "
        "terminal_resume_pending = TRUE, updated_at = NOW() "
        "WHERE user_id = $1 AND state = 'queued' RETURNING id, thread_id",
        cause.user_id,
    )
    return [ChangedTurn(row["id"], row["thread_id"], CANCELLED) for row in rows]


async def _withdraw_rounds(conn: Any, cause: RoundsWithdrawn) -> list[ChangedTurn]:
    """Cancel the queued automatic rounds of the chats.

    Withdrawing a round is not the owner's Stop. A settlement reads a newest turn that ended
    ``cancelled`` as one, and pauses a waiting queue for it, so the withdrawn round's ending is
    recorded here as already acted on.
    """
    rows = await conn.fetch(
        """
        WITH withdrawn AS (
            UPDATE agent_jobs
            SET state = 'cancelled', cancel_requested = TRUE,
                terminal_resume_pending = TRUE, updated_at = NOW()
            WHERE thread_id = ANY($1::text[]) AND state = 'queued' AND turn_source = 'goal'
            RETURNING id, thread_id, turn_no
        ), acted_on AS (
            UPDATE agent_threads t
            SET queue_settled_job_id = withdrawn.id
            FROM withdrawn
            WHERE t.id = withdrawn.thread_id
              AND NOT EXISTS (
                    SELECT 1 FROM agent_jobs newer
                    WHERE newer.thread_id = withdrawn.thread_id
                      AND newer.turn_no > withdrawn.turn_no
              )
        )
        SELECT id, thread_id FROM withdrawn
        """,
        cause.thread_ids,
    )
    return [ChangedTurn(row["id"], row["thread_id"], CANCELLED) for row in rows]


async def _fail_without_context(conn: Any, cause: ContextLost) -> list[ChangedTurn]:
    """Fail the chat's queued turns, and pause its active goal with them.

    A round that failed in the queue asks for no other, so the goal would stay active with nothing
    to run.
    """
    failed = await conn.fetch(
        """
        UPDATE agent_jobs
        SET state = 'failed', detail = $2, updated_at = NOW()
        WHERE thread_id = $1 AND state = 'queued'
        RETURNING id
        """,
        cause.thread_id,
        not_run_because(cause.why),
    )
    if failed:
        await _pause_goal_without_context(conn, cause)
    return [ChangedTurn(row["id"], cause.thread_id, FAILED) for row in failed]


async def _pause_goal_without_context(conn: Any, cause: ContextLost) -> None:
    await conn.execute(
        PAUSE_GOALS_SQL,
        [cause.thread_id],
        "context_lost",
        f"no round can run because {cause.why}",
    )


#: The conversations with a queued turn that cannot keep its native session:
#: the chat's context or its group is lost. ``$1`` narrows it to the children
#: of one turn.
_DISCONTINUOUS_THREADS_SQL = f"""
    SELECT DISTINCT child.thread_id
    FROM agent_jobs child
    JOIN agent_jobs parent ON parent.id = child.parent_job_id
    JOIN agent_thread_sandbox_memberships m ON m.thread_id = child.thread_id
    JOIN agent_sandboxes g ON g.id = m.sandbox_id
    WHERE child.state = 'queued'
      AND ($1::text IS NULL OR parent.id = $1)
      AND (
            m.context_status = 'lost' OR m.native_state = 'lost'
            OR g.state = {GroupState.LOST.sql}
      )
"""


async def _fail_discontinuous(conn: Any, cause: ContextFoundLost) -> list[ChangedTurn]:
    """Fail queued turns that cannot preserve native continuity.

    A chat whose own context or whose group is lost is never claimed again.
    """
    candidates = await conn.fetch(_DISCONTINUOUS_THREADS_SQL, cause.parent_job_id)
    if not candidates:
        return []
    held = await conn.fetch(
        "SELECT id FROM agent_threads WHERE id = ANY($1::text[]) "
        "ORDER BY id FOR NO KEY UPDATE SKIP LOCKED",
        [row["thread_id"] for row in candidates],
    )
    if not held:
        return []
    invalid = await conn.fetch(
        f"""
            WITH invalid_threads AS ({_DISCONTINUOUS_THREADS_SQL})
            UPDATE agent_jobs pending
            SET state = 'failed',
                detail = 'not run because the chat''s sandbox was lost',
                updated_at = NOW()
            FROM invalid_threads invalid
            WHERE pending.thread_id = invalid.thread_id
              AND pending.thread_id = ANY($2::text[])
              AND pending.state = 'queued'
            RETURNING pending.id, pending.thread_id
            """,
        cause.parent_job_id,
        [row["id"] for row in held],
    )
    failed_threads = sorted({str(row["thread_id"]) for row in invalid})
    if failed_threads:
        await conn.execute(
            PAUSE_GOALS_SQL,
            failed_threads,
            "context_lost",
            "the conversation's session is gone; it cannot be resumed from a transcript",
        )
    return [ChangedTurn(row["id"], row["thread_id"], FAILED) for row in invalid]
