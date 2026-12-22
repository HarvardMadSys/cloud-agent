"""Reaping attempts whose lease lapsed."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

import asyncpg

from cloud_agent.domain.execution import (
    ATTEMPT_ABORTED,
    CANCELLED,
    EVENT_ATTEMPT_SUPERSEDED,
    FAILED,
    QUEUED,
    TERMINAL_STATES,
)
from cloud_agent.storage._sql.events import insert_event
from cloud_agent.storage._sql.goals import goal_after_terminal
from cloud_agent.storage._sql.hosts import release_host_slot
from cloud_agent.storage._sql.jobs import fail_discontinuous_follow_ups, fail_unrunnable_follow_ups
from cloud_agent.storage._sql.sandbox import release_restore
from cloud_agent.storage._sql.sandbox_transitions import (
    REAP_ATTEMPT_GROUP_SQL,
    REAP_ATTEMPT_MEMBERS_2_SQL,
    REAP_ATTEMPT_MEMBERS_3_SQL,
    REAP_ATTEMPT_MEMBERS_SQL,
)
from cloud_agent.storage.repositories.attempt_commands._common import AttemptCommandsBase, logger
from cloud_agent_shared.sandbox_restore import MAX_RESTORE_ATTEMPTS

#: The action of an attempt whose turn had already moved on.
_CLOSED_STALE = "closed_stale"


@dataclass(frozen=True, slots=True)
class _LapsedTurn:
    """What an expired attempt left behind in its chat's membership."""

    #: The prompt was admitted and its turn never settled.
    admitted: bool
    #: The CLI may have run, or a container may exist, with nobody to say so:
    #: the chat's context is lost.
    indeterminate: bool
    #: The turn settled; only its job's final transition is missing.
    settled: bool
    #: The attempt was the last restore its group may try.
    restore_lost: bool = False


@dataclass(frozen=True, slots=True)
class _Outcome:
    """What becomes of the turn; ``detail`` is ``None`` to leave the turn's own."""

    action: str
    detail: str | None = None


async def _lock_expired_attempt(conn: Any, attempt_id: int) -> Any | None:
    """Lock the attempt, its job and its conversation, if it is still expired."""
    return await conn.fetchrow(
        """
        SELECT a.id AS attempt_id, a.job_id, j.thread_id, a.attempt_no, a.host_id,
               j.state, j.cancel_requested, j.current_attempt_id,
               member.thread_id AS sandbox_thread_id,
               member.sandbox_id,
               member.active_attempt_id AS sandbox_active_attempt_id,
               member.admitted_job_id AS sandbox_admitted_job_id,
               member.last_settled_job_id AS sandbox_last_settled_job_id,
               member.residency_generation
        FROM agent_attempts a
        JOIN agent_jobs j ON j.id = a.job_id
        JOIN agent_threads t ON t.id = j.thread_id
        LEFT JOIN (
            agent_thread_sandbox_memberships member
            JOIN agent_sandboxes sandbox
              ON sandbox.id = member.sandbox_id
        ) ON member.thread_id = j.thread_id
        WHERE a.id = $1 AND a.status = 'running' AND a.lease_expires_at < clock_timestamp()
        -- The conversation is locked here, with the attempt and the
        -- job, rather than reached for later when this pass pauses a
        -- goal: taken in one statement it is covered by SKIP LOCKED,
        -- so a conversation somebody is already pausing is left for
        -- the next pass instead of waiting on a row that is waiting
        -- on this one.
        FOR UPDATE OF a, j, t SKIP LOCKED
        """,
        attempt_id,
    )


def _lapsed_turn(row: Any) -> _LapsedTurn:
    """Read off the locked row how far the attempt's turn got."""
    job_id = row["job_id"]
    settled = row["sandbox_last_settled_job_id"] == job_id
    names_job = row["sandbox_admitted_job_id"] == job_id
    active = row["sandbox_active_attempt_id"] == row["attempt_id"]
    return _LapsedTurn(
        admitted=names_job and not settled,
        indeterminate=(names_job or active) and not settled,
        settled=settled and names_job,
    )


async def _end_lapsed_restore(conn: Any, row: Any, lapsed: _LapsedTurn) -> _LapsedTurn:
    """Give back the group the attempt was restoring, if it was restoring one."""
    # An attempt that died while recreating a cold group from its
    # checkpoint admitted nothing: admission waits for the recreated
    # container. The group goes back to its checkpoint and the turn back
    # to the queue, until the restore attempts run out. One that died
    # before its host reserved the group never began the restore, and
    # spends none of them.
    restored_state = await release_restore(conn, row["attempt_id"], "sandbox restore lease expired")
    if restored_state is None:
        return lapsed
    restore_lost = restored_state == "lost"
    if restore_lost:
        await fail_unrunnable_follow_ups(conn, thread_id=row["sandbox_thread_id"])
    return replace(lapsed, indeterminate=False, restore_lost=restore_lost)


async def _end_member_turn(
    conn: Any, row: Any, lapsed: _LapsedTurn
) -> tuple[_LapsedTurn, dict[str, Any] | None]:
    """Take the turn off its chat's membership, losing the context it left unknown.

    Returns what the membership then says of the turn, and the residency whose
    process the host still has to clean up, if there is one.
    """
    if lapsed.indeterminate:
        # The admission receipt identifies a definitely ambiguous
        # prompt. Even before admission, an expired runner may
        # have created a container without returning its identity
        # to the control plane. The preview therefore fails all
        # expired retained activations closed instead of guessing
        # that a retry is safe; ordinary CLI/process replacement
        # at a clean turn boundary remains supported.
        lost_member = await conn.fetchrow(
            REAP_ATTEMPT_MEMBERS_SQL,
            row["job_id"],
            row["attempt_id"],
            row["sandbox_thread_id"],
            row["sandbox_id"],
        )
        if lost_member is None:
            # The locking read does not lock the membership: a writer that
            # does not take the attempt can still release the activation
            # between that read and this write. Nothing was marked lost,
            # so nothing below treats the context as lost, and the turn
            # ends as any expired turn does.
            return replace(lapsed, indeterminate=False), None
        return lapsed, await _lose_member_context(
            conn, row, residency_generation=int(lost_member["residency_generation"] or 0)
        )
    if lapsed.settled:
        # The native context boundary is durable; only the final
        # job transition was lost. Never replay this prompt and
        # never relabel its usable context LOST. Close admission,
        # preserve the settled idle deadline, and fail the job for
        # explicit operator/user review.
        await conn.execute(
            REAP_ATTEMPT_MEMBERS_3_SQL,
            row["job_id"],
            row["attempt_id"],
            row["sandbox_thread_id"],
        )
    return lapsed, None


async def _lose_member_context(
    conn: Any, row: Any, *, residency_generation: int
) -> dict[str, Any] | None:
    """Carry a member just marked lost to its group, residency, attempt and follow-ups."""
    cleanup_residency: dict[str, Any] | None = None
    await conn.execute(REAP_ATTEMPT_GROUP_SQL, row["sandbox_id"])
    if residency_generation > 0:
        released = await conn.fetchrow(
            REAP_ATTEMPT_MEMBERS_2_SQL,
            row["sandbox_thread_id"],
            residency_generation,
        )
        if released is not None:
            cleanup_residency = dict(released)
    await conn.execute(
        "UPDATE agent_attempts SET context_status = 'lost' WHERE id = $1",
        row["attempt_id"],
    )
    await fail_unrunnable_follow_ups(conn, thread_id=row["sandbox_thread_id"])
    return cleanup_residency


def _reap_outcome(row: Any, lapsed: _LapsedTurn) -> _Outcome | None:
    """Decide what becomes of the turn; ``None`` leaves it to the retry budget."""
    if row["current_attempt_id"] != row["attempt_id"] or row["state"] in TERMINAL_STATES:
        # Stale attempt of an already-moved-on job: closing it is enough.
        return _Outcome(_CLOSED_STALE)
    cancelled = row["cancel_requested"]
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
    if lapsed.restore_lost:
        return _Outcome(
            FAILED, f"the sandbox could not be restored after {MAX_RESTORE_ATTEMPTS} attempts"
        )
    return None


def _retry_outcome(spent: int, max_attempts: int) -> _Outcome:
    """Queue the turn again while attempts remain."""
    if spent >= max_attempts:
        return _Outcome(FAILED, f"exhausted {max_attempts} attempts (lease expired)")
    return _Outcome(QUEUED)


async def _write_outcome(conn: Any, job_id: str, outcome: _Outcome) -> None:
    """Write the turn's new state; a turn that already moved on is not written."""
    if outcome.action in TERMINAL_STATES:
        await conn.execute(
            """
            UPDATE agent_jobs
            SET state = $2,
                detail = COALESCE($3, detail),
                terminal_resume_pending = TRUE,
                updated_at = NOW()
            WHERE id = $1
            """,
            job_id,
            outcome.action,
            outcome.detail,
        )
    elif outcome.action == QUEUED:
        # The next attempt answers for itself. A report the
        # abandoned attempt left behind is not evidence about the
        # retry: inheriting a `complete` from a turn that never
        # finished would complete the goal on the strength of a
        # claim whose work was thrown away.
        await conn.execute(
            "UPDATE agent_jobs SET state = 'queued', "
            "goal_report_parse = NULL, goal_report_outcome = NULL, "
            "goal_report_reason = NULL, goal_report_detail = NULL, "
            "goal_report_evidence = NULL, "
            "goal_report_digest = NULL, updated_at = NOW() "
            "WHERE id = $1",
            job_id,
        )


class ReaperMixin(AttemptCommandsBase):
    """Close attempts whose lease expired."""

    async def reap_expired(self, *, max_attempts: int = 3) -> list[dict[str, Any]]:
        """Close expired attempts and requeue (or fail) their jobs.

        For each expired ``running`` attempt: mark it ``superseded``, append an
        ``attempt_superseded`` control event, then decide the job's fate —
        requeue while attempts remain, ``cancelled`` if cancellation was
        pending, ``failed`` once ``max_attempts`` is exhausted. Returns a
        summary per reaped attempt.

        Each attempt is reaped in a transaction of its own. One the database
        refuses -- a deadlock against a live writer -- stays expired for the
        next pass, instead of taking back every attempt this pass closed. The
        jobs of those that committed have their streams woken to read the
        control event, once the pass has given its connection back.
        """
        actions: list[dict[str, Any]] = []
        try:
            async with self._pool.acquire() as conn:
                expired = await conn.fetch(
                    "SELECT id FROM agent_attempts "
                    "WHERE status = 'running' AND lease_expires_at < clock_timestamp() ORDER BY id"
                )
                for candidate in expired:
                    try:
                        async with conn.transaction():
                            action = await self._reap_attempt(
                                conn, attempt_id=candidate["id"], max_attempts=max_attempts
                            )
                    except asyncpg.PostgresError:
                        logger.warning(
                            "agent_attempt_reap_failed",
                            exc_info=True,
                            extra={
                                "event": "agent_attempt_reap_failed",
                                "attempt_id": candidate["id"],
                            },
                        )
                        continue
                    if action is not None:
                        actions.append(action)
        finally:
            if actions:
                await self._wakes.committed(job_events=[action["job_id"] for action in actions])
        return actions

    async def _reap_attempt(
        self, conn: Any, *, attempt_id: int, max_attempts: int
    ) -> dict[str, Any] | None:
        """Reap one expired attempt inside the caller's transaction.

        ``None`` when it is no longer expired and running, or a writer holds
        its attempt, job or conversation: the next pass looks again.
        """
        row = await _lock_expired_attempt(conn, attempt_id)
        if row is None:
            return None
        job_id = row["job_id"]
        await conn.execute(
            "UPDATE agent_attempts SET status = 'superseded', finished_at = NOW() WHERE id = $1",
            attempt_id,
        )
        # The attempt's row is locked above, as every writer of its events
        # locks it first: the batch insert (``_sql/events.py``) relies on that.
        await insert_event(
            conn,
            job_id=job_id,
            attempt_id=attempt_id,
            event_type=EVENT_ATTEMPT_SUPERSEDED,
            payload={"attempt_no": row["attempt_no"], "reason": "lease_expired"},
        )
        lapsed = await _end_lapsed_restore(conn, row, _lapsed_turn(row))
        lapsed, cleanup_residency = await _end_member_turn(conn, row, lapsed)
        outcome = _reap_outcome(row, lapsed)
        if outcome is None:
            outcome = _retry_outcome(await self._attempts_spent(conn, job_id), max_attempts)
        await _write_outcome(conn, job_id, outcome)
        if outcome.action in TERMINAL_STATES:
            # Every terminal reaper outcome is a turn that did not end
            # workably from the goal's point of view. The ordinary
            # finish path arms the goal's next step in
            # ``arm_finish_wakeup``; a reaped turn never reaches it,
            # so it is decided here — and the only safe decision is
            # to stop and wait for the owner.
            await goal_after_terminal(
                conn, job_id=job_id, thread_id=row["thread_id"], state=outcome.action
            )
            if not lapsed.indeterminate:
                # A terminal reaper outcome is semantically the same turn
                # boundary as ``transition``. Keep the linear chat moving
                # when the context is usable; ending an indeterminate turn
                # has already failed every unrunnable descendant instead.
                await fail_discontinuous_follow_ups(conn, parent_job_id=job_id)
        # The slot last, after the membership and the group: claiming or
        # finishing a sibling on this host takes the group before the host
        # row. The SELECT took this row ``FOR UPDATE`` while it was still
        # ``running``, so this runs once per attempt however many reaper
        # passes overlap — which is what makes the slot release safe here
        # without a second predicate.
        await release_host_slot(conn, row["host_id"])
        action_result: dict[str, Any] = {
            "job_id": job_id,
            "attempt_id": attempt_id,
            "action": outcome.action,
        }
        if cleanup_residency is not None:
            action_result["cleanup_residency"] = cleanup_residency
        return action_result

    @staticmethod
    async def _attempts_spent(conn: Any, job_id: str) -> int:
        """Count attempts that actually got their turn.

        The retry budget used to be read off ``attempt_no``, which numbers
        every claim including ones the platform abandoned before the agent
        started. Counting instead means an aborted claim is free: numbers still
        advance (they are referenced by events, and gaps are informative), but
        only attempts that ran spend the budget.
        """
        return await conn.fetchval(
            "SELECT count(*) FROM agent_attempts WHERE job_id = $1 AND status <> $2",
            job_id,
            ATTEMPT_ABORTED,
        )
