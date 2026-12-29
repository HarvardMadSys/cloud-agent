"""Reaping attempts whose lease lapsed."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, override

import asyncpg

from cloud_agent.domain.execution import (
    ATTEMPT_ABORTED,
    CANCELLED,
    EVENT_ATTEMPT_SUPERSEDED,
    FAILED,
    QUEUED,
    TERMINAL_STATES,
    ReportedEvent,
)
from cloud_agent.ports.attempt_commands import AttemptCommands
from cloud_agent.storage._sql.events import insert_events
from cloud_agent.storage._sql.goals import goal_after_terminal
from cloud_agent.storage._sql.hosts import release_host_slot
from cloud_agent.storage._sql.jobs import fail_discontinuous_follow_ups, fail_unrunnable_follow_ups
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
    RELEASE_RESIDENCY_MEMBERS_SQL,
)
from cloud_agent.storage.repositories.attempt_commands._common import AttemptCommandsBase, logger
from cloud_agent_shared.log_context import bind

#: The action of an attempt whose turn had already moved on.
_CLOSED_STALE = "closed_stale"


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
        -- All in one statement, so SKIP LOCKED leaves a conversation somebody is pausing
        -- for the next pass instead of waiting on a row that waits on this one.
        FOR UPDATE OF a SKIP LOCKED
        FOR NO KEY UPDATE OF j, t SKIP LOCKED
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
    # It admitted nothing: admission waits for the recreated container. The group goes back to
    # its checkpoint and the turn to the queue: an expired lease says nothing of the checkpoint.
    restored_state = await release_restore(conn, row["attempt_id"], "sandbox restore lease expired")
    return lapsed if restored_state is None else replace(lapsed, indeterminate=False)


async def _end_member_turn(
    conn: Any, row: Any, lapsed: _LapsedTurn
) -> tuple[_LapsedTurn, dict[str, Any] | None]:
    """Take the turn off its chat's membership, losing the context it left unknown.

    Returns what the membership then says of the turn, and the residency whose process the
    host still has to clean up, if any.
    """
    if lapsed.indeterminate:
        # Even before admission, an expired runner may have created a container without
        # reporting it, so every expired retained activation fails closed.
        lost_member = await conn.fetchrow(
            REAP_ATTEMPT_MEMBERS_SQL,
            row["job_id"],
            row["attempt_id"],
            row["sandbox_thread_id"],
            row["sandbox_id"],
        )
        if lost_member is None:
            # A writer that does not take the attempt released the activation since the
            # locking read: nothing was marked lost, so the turn ends as any expired one.
            return replace(lapsed, indeterminate=False), None
        return lapsed, await _lose_member_context(
            conn, row, residency_generation=int(lost_member["residency_generation"] or 0)
        )
    if lapsed.settled:
        # Only the final job transition was lost: never replay this prompt, nor relabel its
        # usable context lost. The job fails for its owner to review.
        await conn.execute(
            REAP_SETTLED_ATTEMPT_MEMBERS_SQL,
            row["job_id"],
            row["attempt_id"],
            row["sandbox_thread_id"],
        )
        await release_due_residencies(conn, row["sandbox_thread_id"])
    return lapsed, None


async def _lose_member_context(
    conn: Any, row: Any, *, residency_generation: int
) -> dict[str, Any] | None:
    """Carry a member just marked lost to its group, residency, attempt and follow-ups."""
    cleanup_residency: dict[str, Any] | None = None
    await conn.execute(REAP_ATTEMPT_GROUP_SQL, row["sandbox_id"])
    if residency_generation > 0:
        released = await conn.fetchrow(
            RELEASE_RESIDENCY_MEMBERS_SQL,
            row["sandbox_thread_id"],
            residency_generation,
            None,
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
    return None


async def _write_outcome(conn: Any, job_id: str, outcome: _Outcome) -> None:
    """Write the turn's new state; a turn that already moved on is not written."""
    if outcome.action in TERMINAL_STATES:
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
            outcome.action,
            outcome.detail,
        )
    elif outcome.action == QUEUED:
        # The next attempt answers for itself: an abandoned attempt's report is no evidence
        # about the retry.
        await conn.execute(
            "UPDATE agent_jobs SET state = 'queued', "
            "goal_report_parse = NULL, goal_report_outcome = NULL, "
            "goal_report_reason = NULL, goal_report_detail = NULL, "
            "updated_at = NOW() "
            "WHERE id = $1",
            job_id,
        )
        await conn.execute(HAND_OVER_AGAIN_SQL, job_id)


class ReaperMixin(AttemptCommandsBase, AttemptCommands):
    """Close attempts whose lease expired."""

    @override
    async def reap_expired(self, *, max_attempts: int = 3) -> list[dict[str, Any]]:
        actions: list[dict[str, Any]] = []
        try:
            async with self._pool.acquire() as conn:
                expired = await conn.fetch(
                    "SELECT id FROM agent_attempts "
                    "WHERE status = 'running' AND lease_expires_at < clock_timestamp() ORDER BY id"
                )
                for candidate in expired:
                    with bind(attempt_id=candidate["id"]):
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
        # The batch insert (``_sql/events.py``) relies on the attempt's row being locked.
        superseded = {"attempt_no": row["attempt_no"], "reason": "lease_expired"}
        await insert_events(
            conn,
            job_id=job_id,
            attempt_id=attempt_id,
            events=[ReportedEvent.now(EVENT_ATTEMPT_SUPERSEDED, superseded)],
        )
        lapsed = await _end_lapsed_restore(conn, row, _lapsed_turn(row))
        lapsed, cleanup_residency = await _end_member_turn(conn, row, lapsed)
        outcome = _reap_outcome(row, lapsed)
        if outcome is None:
            # Only attempts that ran spend the budget: one the platform aborted before the agent
            # started is free.
            spent = await conn.fetchval(
                "SELECT count(*) FROM agent_attempts WHERE job_id = $1 AND status <> $2",
                job_id,
                ATTEMPT_ABORTED,
            )
            outcome = (
                _Outcome(QUEUED)
                if spent < max_attempts
                else _Outcome(FAILED, f"exhausted {max_attempts} attempts (lease expired)")
            )
        await _write_outcome(conn, job_id, outcome)
        if outcome.action in TERMINAL_STATES:
            # A reaped turn never reaches ``arm_finish_wakeup``, so its goal stops here.
            await goal_after_terminal(
                conn, job_id=job_id, thread_id=row["thread_id"], state=outcome.action
            )
            if lapsed.indeterminate:
                await say_chat_lost(conn, job_id)
            else:
                # Ending an indeterminate turn has already failed every unrunnable descendant.
                await fail_discontinuous_follow_ups(conn, parent_job_id=job_id)
        # The slot last: claiming or finishing a sibling takes the group before the host row.
        await release_host_slot(conn, row["host_id"])
        action: dict[str, Any] = {
            "job_id": job_id,
            "attempt_id": attempt_id,
            "action": outcome.action,
        }
        if cleanup_residency is not None:
            action["cleanup_residency"] = cleanup_residency
        return action
