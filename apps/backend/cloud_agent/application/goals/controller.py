"""Consumes a goal's durable wakeups: reads the facts, decides, writes the answer.

The decision is written with the wakeup's completion in one transaction, under
the conversation's lock, so a crash leaves either a pending wakeup or a processed
one next to the round it created. That round is an ordinary queued turn.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any

from cloud_agent.application.conversation_access import (
    AGENT_ACCESS_WITHDRAWN,
    AgentAccessUnavailable,
    Denied,
    account_access,
    chat_repository_access,
    require_allowed,
)
from cloud_agent.application.detached_work import start_detached
from cloud_agent.application.goals.decision import GoalContext, decide
from cloud_agent.application.goals.prompts import render_round_prompt
from cloud_agent.application.goals.retry_policy import capped_backoff, is_exhausted, wakeup_backoff
from cloud_agent.application.pending_messages import settle_queue
from cloud_agent.domain.execution import TERMINAL_STATES
from cloud_agent.domain.goals import GOAL_REPORT_RUNTIMES, MAX_REASON_CHARS, GoalAction, GoalReport
from cloud_agent.domain.queued_turns import MAX_QUEUED_TURNS_SETTING, QueuedTurnLimitReached
from cloud_agent.settings import integer_setting
from cloud_agent.source_control.entitlement import (
    RepoAccessUnavailable,
    RepoRenamed,
    RepoWithheld,
)
from cloud_agent.source_control.source_control_runtime import SourceControlUnavailable
from cloud_agent_shared.log_context import bind

if TYPE_CHECKING:
    from datetime import datetime

    from cloud_agent.source_control.source_control_runtime import GitHubAppSource

logger = logging.getLogger(__name__)

#: The one stale reason that leaves the goal owing a decision afterwards.
_OWNER_HAS_SPOKEN = "the owner has spoken since"
#: How many wakeups one pass consumes at most.
WAKEUPS_PER_PASS = 8
#: How often one wakeup is judged again because the turn it was to wait for has ended meanwhile.
_JUDGE_ROUNDS = 3
#: How long setting or resuming a goal waits for its first round. The check of the owner's access
#: to the repository may ask GitHub.
START_WAIT_S = 5.0


def client_request_id_for(*, thread_id: str, goal_id: str, trigger_ref: str) -> str:
    """The idempotency key of a decision's round, named after the event that triggered it.

    Not after a round number, which repeats when a queued round is cancelled.
    """
    return f"goal:{thread_id}:{goal_id}:work:{trigger_ref}"


async def run_goal_wakeups(
    *,
    store: Any,
    github_app: GitHubAppSource | None = None,
    owners: Any | None = None,
    thread_id: str | None = None,
) -> int:
    """Consume a bounded batch of due wakeups, ``thread_id``'s or everyone's; return how many.

    A GitHub App this process cannot load stops the pass before it claims: a
    claim spends one of a wakeup's attempts, and without credentials the
    entitlement check would pause the goal for a deployment fault. A failed
    access lookup gives the attempt back for the same reason.

    Each wakeup is claimed just before it is consumed, so a pass cut short by its
    deadline spends no attempt or lease of one it never reached.
    """
    try:
        app_credentials = github_app.get() if github_app is not None else None
    except SourceControlUnavailable:
        return 0
    began: datetime | None = None
    for consumed in range(WAKEUPS_PER_PASS):
        claimed = await store.goal_wakeups.claim_wakeups(
            thread_id=thread_id,
            max_queued_turns_per_user=integer_setting(MAX_QUEUED_TURNS_SETTING),
            limit=1,
            unchanged_since=began,
        )
        if not claimed:
            return consumed
        # One armed or put back from here on is for the next pass.
        began = began or claimed[0]["updated_at"]
        with bind(thread_id=claimed[0].get("thread_id")):
            await _consume_or_retry(
                store=store, wakeup=claimed[0], app_credentials=app_credentials, owners=owners
            )
    return WAKEUPS_PER_PASS


async def _consume_or_retry(
    *, store: Any, wakeup: dict[str, Any], app_credentials: Any | None, owners: Any | None
) -> None:
    """Consume one claimed wakeup; a failure puts it back for later, or pauses its goal."""
    try:
        await consume_wakeup(
            store=store, wakeup=wakeup, app_credentials=app_credentials, owners=owners
        )
    except RepoAccessUnavailable:
        await _retry_later(store, wakeup, "repository access is temporarily unavailable; retrying")
    except AgentAccessUnavailable:
        _warn("agent_goal_owner_access_unavailable", wakeup)
        await _retry_later(store, wakeup, "Agent access could not be confirmed; retrying")
    except Exception:
        _warn("agent_goal_wakeup_failed", wakeup)
        await _retry_or_pause(store, wakeup)


def _warn(event: str, wakeup: dict[str, Any]) -> None:
    logger.warning(
        event,
        extra={"event": event, "thread_id": wakeup["thread_id"], "wakeup_id": wakeup["id"]},
        exc_info=True,
    )


async def continue_after_finish(
    *,
    store: Any,
    job_id: str,
    thread_id: str | None,
    github_app: GitHubAppSource | None = None,
    owners: Any | None = None,
) -> int:
    """Drain what a finished turn made due, before the runner is acknowledged.

    The owner's page stops polling a conversation that looks finished, so its
    next round cannot wait for the reaper. Other conversations' wakeups can.
    """
    if thread_id is None:
        return 0
    logger.info(
        "agent_goal_finish_drain",
        extra={"event": "agent_goal_finish_drain", "job_id": job_id, "thread_id": thread_id},
    )
    return await run_goal_wakeups(
        store=store, github_app=github_app, owners=owners, thread_id=thread_id
    )


#: The start under way of each chat, so that requests in quick succession do not start one each.
_starts: dict[str, asyncio.Task[None]] = {}
#: The chats whose goal was written since their start last looked for a wakeup.
_written: set[str] = set()


async def start_goal(
    *,
    store: Any,
    thread_id: str,
    github_app: GitHubAppSource | None,
    owners: Any,
) -> None:
    """Consume the wakeup that setting or resuming a goal has just stored.

    Waits up to :data:`START_WAIT_S`, so that the caller's answer finds the round, and goes on
    without the caller after that. The wakeup is durable and leased: a pass at the same moment
    takes it or finds it taken, and one that fails here is left to the pass. A chat has one start
    at a time, which looks again for a write that came meanwhile.
    """

    async def consume() -> None:
        try:
            while thread_id in _written:
                _written.discard(thread_id)
                await run_goal_wakeups(
                    store=store, github_app=github_app, owners=owners, thread_id=thread_id
                )
        except Exception:
            logger.warning(
                "agent_goal_start_failed",
                extra={"event": "agent_goal_start_failed", "thread_id": thread_id},
                exc_info=True,
            )
        finally:
            _written.discard(thread_id)
            del _starts[thread_id]

    _written.add(thread_id)
    if thread_id not in _starts:
        _starts[thread_id] = start_detached(consume())
    await asyncio.wait({_starts[thread_id]}, timeout=START_WAIT_S)


async def consume_wakeup(
    *,
    store: Any,
    wakeup: dict[str, Any],
    app_credentials: Any | None = None,
    owners: Any | None = None,
) -> str:
    """Judge one goal, write what follows atomically, and return the decision's kind."""
    for _ in range(_JUDGE_ROUNDS):
        decided = await _judge(store, wakeup=wakeup, app_credentials=app_credentials, owners=owners)
        if decided is not None:
            return decided
    await _release(store, wakeup, "turns kept ending while it was judged")
    return "wait"


async def _judge(
    store: Any, *, wakeup: dict[str, Any], app_credentials: Any | None, owners: Any | None
) -> str | None:
    """What one look at the chat decides, or ``None`` if a turn ended during it."""
    thread_id = str(wakeup["thread_id"])
    goal = await store.goals.get_goal(thread_id=thread_id)
    stale = _superseded(goal, wakeup)
    if stale is not None:
        await _finish(store, wakeup, stale)
        return "none"
    stopped = await _stopped_turn(store, wakeup)
    if stopped is not None:
        # Before the queue: a message the owner sent after the Stop does not start the goal again.
        context = _context_for(goal, stopped, owner_triggered=False)
        return await _stop(
            store, wakeup=wakeup, action=decide(context), turn_job_id=context.turn_job_id
        )
    # The owner's waiting message goes before any round the goal would add.
    settled = await settle_queue(
        store, thread_id=thread_id, owners=owners, app_credentials=app_credentials
    )
    if settled.over_limit:
        return await _wait_for_queue_room(store, wakeup)
    if settled.live or settled.job is not None:
        return await _wait_behind_turn(store, wakeup)
    turn = await store.conversation_queries.latest_turn(thread_id=thread_id)
    if turn is not None and turn["state"] not in TERMINAL_STATES:
        return await _wait_behind_turn(store, wakeup)
    context = _context_for(goal, turn, owner_triggered=wakeup["trigger"] == "owner")
    # May reach the network, so it runs before the decision's transaction opens.
    action = await _check_access(store, turn, app_credentials=app_credentials, owners=owners)
    if action is None:
        action = decide(context)
    if action.kind == "none":
        await _finish(store, wakeup, "nothing to do")
        return "none"
    if action.kind == "queue_work_round":
        return await _queue_round(store, wakeup=wakeup, goal=goal, context=context)
    return await _stop(store, wakeup=wakeup, action=action, turn_job_id=context.turn_job_id)


async def _stopped_turn(store: Any, wakeup: dict[str, Any]) -> dict[str, Any] | None:
    """The turn a ``finish`` wakeup is about, if its owner stopped it and it has ended."""
    job_id = _completed_by(wakeup)
    turn = None if job_id is None else await store.conversation_queries.get_job(job_id)
    if turn is None or not turn["cancel_requested"] or turn["state"] not in TERMINAL_STATES:
        return None
    return turn


async def _finish(store: Any, wakeup: dict[str, Any], detail: str, conn: Any = None) -> None:
    await store.goal_wakeups.finish_wakeup(
        wakeup_id=wakeup["id"], detail=detail, lease_owner=wakeup["lease_owner"], conn=conn
    )


async def _release(store: Any, wakeup: dict[str, Any], detail: str, **options: Any) -> None:
    await store.goal_wakeups.release_wakeup(
        wakeup_id=wakeup["id"], detail=detail, lease_owner=wakeup["lease_owner"], **options
    )


async def _retry_later(
    store: Any, wakeup: dict[str, Any], detail: str, conn: Any | None = None
) -> None:
    """Back off without spending an attempt: this is no failure of the goal's."""
    await _release(
        store,
        wakeup,
        detail,
        retry_in_seconds=capped_backoff(30.0),
        restore_attempt=True,
        conn=conn,
    )


async def _wait_for_queue_room(store: Any, wakeup: dict[str, Any], conn: Any | None = None) -> str:
    await _retry_later(
        store,
        wakeup,
        "the owner has as many turns waiting to start as allowed; retrying",
        conn=conn,
    )
    return "wait"


async def _wait_behind_turn(store: Any, wakeup: dict[str, Any]) -> str | None:
    """Park behind the turn that is queued or running; ``None`` if there is none any more.

    Under the chat's lock, which the end of a turn takes too. That end frees the wakeups that
    wait behind the turn, so one parked after it would wait for an end that has been. The chat is
    looked at again instead, from the start: a message may wait that goes before the goal.
    """
    thread_id = wakeup["thread_id"]
    async with store.goal_wakeups.transaction() as conn:
        await store.goals.lock_goal_state(thread_id=thread_id, conn=conn)
        live = await store.goals.live_turn_id(thread_id=thread_id, conn=conn)
        if live is None:
            return None
        await _release(
            store,
            wakeup,
            "waiting for the turn already in this conversation",
            waiting_job_id=live,
            conn=conn,
        )
    return "wait"


def _context_for(
    goal: dict[str, Any], turn: dict[str, Any] | None, *, owner_triggered: bool
) -> GoalContext:
    """The decision's facts, from the goal and the turn it judges.

    An owner's write authorizes the next round itself, so the last turn's result
    is not judged: a resume would otherwise read the round its pause cancelled
    and pause straight back. Nor is which goal it worked on, or a new objective
    would never get its first round. A person's turn never carries a report.
    """
    if turn is None:
        return GoalContext(
            state=goal["state"],
            goal_id=goal["goal_id"],
            max_rounds=goal["max_rounds"],
            rounds_used=goal["rounds_used"],
        )
    is_goal_round = turn["goal_round_kind"] is not None and not owner_triggered
    report_parse = turn["goal_report_parse"] if is_goal_round else None
    report = None
    if report_parse == "valid":
        report = GoalReport(
            outcome=turn["goal_report_outcome"], reason=turn["goal_report_reason"] or ""
        )
    return GoalContext(
        state=goal["state"],
        goal_id=goal["goal_id"],
        max_rounds=goal["max_rounds"],
        rounds_used=goal["rounds_used"],
        turn_job_id=turn["id"],
        turn_goal_id=None if owner_triggered else turn["goal_id"],
        turn_state="succeeded" if owner_triggered else turn["state"],
        turn_stopped=turn["cancel_requested"] and not owner_triggered,
        report_parse=report_parse,
        report=report,
        report_detail=turn["goal_report_detail"],
        turn_detail=turn["detail"],
        thread_has_newer_input=_has_newer_input(turn) and not owner_triggered,
        runtime_supported=turn["runtime"] in GOAL_REPORT_RUNTIMES,
    )


def _has_newer_input(turn: dict[str, Any]) -> bool:
    """Whether a person has spoken since this turn was created.

    Only a person's message advances the thread's counter; every turn stamps the
    value it saw.
    """
    return bool(turn["thread_user_input_seq"] > turn["input_seq_at_create"])


async def _check_access(
    store: Any,
    turn: dict[str, Any] | None,
    *,
    app_credentials: Any | None = None,
    owners: Any | None = None,
) -> GoalAction | None:
    """Why this conversation may not continue, asking before any transaction opens.

    An automatic round has no request of the owner's to admit it, so the owner's
    Agent access is asked here. When nobody can tell, the reason is raised, which
    the consumer turns into a retry.
    """
    if turn is None:
        return None
    if turn.get("archived_at") is not None:
        return GoalAction(
            kind="pause",
            reason="archived",
            message="the conversation was archived; resume the goal to continue it",
        )
    retained = turn.get("thread_sandbox")
    if isinstance(retained, dict) and (
        retained.get("context_status") == "lost" or retained.get("state") == "lost"
    ):
        return GoalAction(
            kind="pause",
            reason="context_lost",
            message="the conversation's session is gone; it cannot be resumed from a transcript",
        )
    account = await account_access(owners, str(turn["user_id"]))
    if isinstance(account, Denied):
        logger.warning(
            "agent_goal_owner_access_withdrawn",
            extra={
                "event": "agent_goal_owner_access_withdrawn",
                "thread_id": turn["thread_id"],
                "job_id": turn["id"],
            },
        )
        return GoalAction(
            kind="pause",
            reason="access_denied",
            message=AGENT_ACCESS_WITHDRAWN + " Resume the goal once access is restored.",
        )
    require_allowed(account)
    repositories = await chat_repository_access(
        turn,
        turn["user_id"],
        store=store,
        app_credentials=app_credentials,
    )
    if isinstance(repositories, Denied):
        logger.warning(
            "agent_goal_repo_not_allowed",
            extra={
                "event": "agent_goal_repo_not_allowed",
                "thread_id": turn["thread_id"],
                "job_id": turn["id"],
                "detail": str(repositories.reason),
            },
        )
        return GoalAction(
            kind="pause",
            reason="access_denied",
            message=(
                str(repositories.reason)
                if isinstance(repositories.reason, RepoRenamed | RepoWithheld)
                else "this conversation no longer has access to its repository"
            ),
        )
    require_allowed(repositories)
    return None


async def _stop(
    store: Any, *, wakeup: dict[str, Any], action: GoalAction, turn_job_id: str | None = None
) -> str:
    """Pause or complete the goal, and finish the wakeup in the same commit.

    What the decision read outside this transaction is checked again inside it,
    against the wakeup's own identity and revision: the retry handler may hold a
    newer goal, which must not be paused for the old wakeup's failure.
    """
    thread_id = wakeup["thread_id"]
    async with store.goal_wakeups.transaction() as conn:
        stale = _superseded(
            await store.goals.lock_goal_state(thread_id=thread_id, conn=conn), wakeup
        )
        if not await _lock(store, wakeup, conn):
            return "none"
        if stale is None and action.kind == "complete":
            stale = await _completion_superseded(
                store, conn=conn, thread_id=thread_id, job_id=turn_job_id
            )
            if stale == _OWNER_HAS_SPOKEN:
                # The message armed no wakeup while this one was pending, so
                # finishing this one would leave an active goal nothing looks at.
                await _release(
                    store,
                    wakeup,
                    stale,
                    waiting_job_id=await store.goals.live_turn_id(thread_id=thread_id, conn=conn),
                    conn=conn,
                )
                return "wait"
        if stale is None:
            written = await store.goals.apply_action(
                thread_id=thread_id,
                revision=wakeup["revision"],
                action=action,
                pause_reason=action.reason,
                pause_detail=(action.message or "")[:MAX_REASON_CHARS] or None,
                completed_by_job_id=_completed_by(wakeup),
                conn=conn,
            )
            stale = "superseded" if written is None else None
        await _finish(store, wakeup, stale or action.kind, conn)
        if stale is not None:
            return "none"
    event = f"agent_goal_{action.kind}"
    logger.info(
        event,
        extra={
            "event": event,
            "thread_id": thread_id,
            "reason": action.reason or action.completion_basis,
        },
    )
    return action.kind


async def _lock(store: Any, wakeup: dict[str, Any], conn: Any) -> bool:
    return bool(
        await store.goal_wakeups.lock_wakeup(
            wakeup_id=wakeup["id"], lease_owner=wakeup["lease_owner"], conn=conn
        )
    )


def _superseded(goal: dict[str, Any] | None, wakeup: dict[str, Any]) -> str | None:
    """Why the goal is no longer the one this wakeup is about, or ``None``."""
    if goal is None:
        return "no goal"
    if goal["goal_id"] != wakeup["goal_id"]:
        return "superseded goal"
    if goal["revision"] != wakeup["revision"]:
        return "superseded revision"
    if goal["state"] != "active":
        return f"goal {goal['state']}"
    return None


async def _completion_superseded(
    store: Any, *, conn: Any, thread_id: str, job_id: str | None
) -> str | None:
    """Why the round's completion no longer stands, or ``None``.

    A person's message does not move the goal's revision, so it is looked for here.
    """
    turn = await store.conversation_queries.get_job_for_update(conn=conn, job_id=job_id)
    if turn is None:
        return "the round is gone"
    if turn["state"] != "succeeded":
        return f"the round ended {turn['state']}"
    if turn["goal_report_outcome"] != "complete":
        return "the round no longer reports completion"
    if _has_newer_input(turn):
        return _OWNER_HAS_SPOKEN
    if await store.goals.has_pending_turn(thread_id=thread_id, conn=conn):
        return "a turn is waiting"
    return None


def _completed_by(wakeup: dict[str, Any]) -> str | None:
    """The turn a *finish* wakeup is about; an owner's write completes nothing."""
    if wakeup["trigger"] != "finish":
        return None
    return str(wakeup["trigger_ref"]).removeprefix("job:")


async def _queue_round(
    store: Any, *, wakeup: dict[str, Any], goal: dict[str, Any], context: GoalContext
) -> str:
    """Create the next automatic round inside the wakeup's own transaction."""
    thread_id = wakeup["thread_id"]
    goal_id, revision = goal["goal_id"], goal["revision"]
    round_number = context.rounds_used + 1
    async with store.goal_wakeups.transaction() as conn:
        stale = _superseded(
            await store.goals.lock_goal_state(thread_id=thread_id, conn=conn), wakeup
        )
        if not await _lock(store, wakeup, conn):
            return "none"
        if stale is not None:
            await _finish(store, wakeup, stale, conn)
            return "none"
        if await store.goals.has_pending_turn(thread_id=thread_id, conn=conn):
            await _release(
                store,
                wakeup,
                "a person's turn arrived first",
                waiting_job_id=await store.goals.live_turn_id(thread_id=thread_id, conn=conn),
                conn=conn,
            )
            return "wait"
        try:
            created = await store.conversation_commands.create_goal_round(
                conn=conn,
                thread_id=thread_id,
                goal_id=goal_id,
                revision=revision,
                round_number=round_number,
                prompt=render_round_prompt(
                    objective=goal["objective"],
                    round_number=round_number,
                    max_rounds=goal["max_rounds"],
                    previous=context.turn_detail
                    or (context.report.reason if context.report else None),
                ),
                client_request_id=client_request_id_for(
                    thread_id=thread_id, goal_id=goal_id, trigger_ref=wakeup["trigger_ref"]
                ),
                client_request_fingerprint=f"goal-round:work:{round_number}",
                wakeup_id=wakeup["id"],
                max_queued_turns_per_user=integer_setting(MAX_QUEUED_TURNS_SETTING),
            )
        except QueuedTurnLimitReached:
            # Raised before anything was written, so the transaction is still usable.
            return await _wait_for_queue_room(store, wakeup, conn)
    if created is None:
        logger.info(
            "agent_goal_round_replayed",
            extra={"event": "agent_goal_round_replayed", "thread_id": thread_id},
        )
        return "none"
    logger.info(
        "agent_goal_round_queued",
        extra={
            "event": "agent_goal_round_queued",
            "thread_id": thread_id,
            "job_id": created["id"],
            "goal_id": goal_id,
            "goal_revision": revision,
            "round_kind": "work",
        },
    )
    return "queue_work_round"


async def _retry_or_pause(store: Any, wakeup: dict[str, Any]) -> None:
    """After a scheduling failure: back off, or stop the goal and tell its owner."""
    attempts = wakeup["attempts"]
    if not is_exhausted(attempts):
        await _release(
            store,
            wakeup,
            "scheduling failed; retrying",
            retry_in_seconds=wakeup_backoff(attempts),
        )
        return
    await _stop(
        store,
        wakeup=wakeup,
        action=GoalAction(
            kind="pause",
            reason="scheduling_failed",
            message="the platform could not schedule the next round; resume to try again",
        ),
    )


__all__ = [
    "client_request_id_for",
    "consume_wakeup",
    "continue_after_finish",
    "run_goal_wakeups",
    "start_goal",
]
