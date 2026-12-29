"""Durable delivery of a waiting message into one exact running turn.

The database row is the work queue: every candidate is claimed by revision under a
reclaimable lease, and the attempt reaper retries abandoned claims. The host
deduplicates ``message_id``, so replaying after an unacknowledged acceptance is safe.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from cloud_agent.application.detached_work import finishes_at_shutdown, under_way
from cloud_agent.domain.execution import RUNNING, TERMINAL_STATES
from cloud_agent.logging_utils import get_logger
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent.sandbox_manager.sandbox_manager_routing import sandbox_manager_for_attempt
from cloud_agent_shared.log_context import bind
from cloud_agent_shared.shared_protocol import (
    INPUT_PROCESS_GONE,
    INPUT_REFUSALS,
    INPUT_REFUSED,
    INPUT_TURN_ENDED,
    INPUT_UNREACHABLE,
    INPUT_UNSUPPORTED,
)

if TYPE_CHECKING:
    from collections.abc import Coroutine

    from cloud_agent.ports import ConversationQueries, HostPoolRepository, PendingMessageRepository

logger = get_logger(__name__)

#: Longer than a sandbox manager request (30 s), so a second process never replays while
#: the host can still accept the first.
HAND_OVER_LEASE_S = 60.0
#: How long a queued turn gets to acquire a host before the message returns to its queue.
HAND_OVER_WAIT_S = 600.0
#: How long a message stays with a queued turn that one host after another gives back.
HAND_OVER_LONGEST_WAIT_S = 3600.0
HAND_OVER_POLL_S = 0.5
HAND_OVER_IDLE_S = 5.0
_RECOVERY_BATCH = 50
#: Each recovery pass is bounded, so shutdown and the next pass stay prompt.
HAND_OVER_RECOVERY_CONCURRENCY = 8
HAND_OVER_RECOVERY_DEADLINE_S = 35.0

TARGET_ENDED = "target_ended"
CLAIM_TIMEOUT = "claim_timeout"
GIVEN_BACK = "given_back"


class SendNowStorage(Protocol):
    """Capabilities used by both the request and recovery paths."""

    conversation_queries: ConversationQueries
    host_pool: HostPoolRepository
    pending_messages: PendingMessageRepository


@dataclass(frozen=True)
class HandoffOutcome:
    """What one fenced delivery attempt changed."""

    claimed: bool = False
    accepted: bool = False
    requeued: bool = False
    reason: str | None = None


_FAILURES = {
    TARGET_ENDED: (
        "The target turn ended before it was known whether it took the message sent now."
    ),
    CLAIM_TIMEOUT: (
        "Send now was not delivered because the target turn did not acquire "
        "a host within ten minutes."
    ),
    GIVEN_BACK: "Send now was not delivered because no host kept the target turn for an hour.",
    INPUT_TURN_ENDED: (
        "Send now was not delivered because the target turn ended before taking the message."
    ),
    INPUT_UNREACHABLE: (
        "Send now was not delivered because the target turn's host was unreachable."
    ),
    INPUT_PROCESS_GONE: (
        "Send now was not delivered because the target turn's agent process stopped."
    ),
    INPUT_UNSUPPORTED: (
        "Send now was not delivered because the target turn cannot accept mid-turn input."
    ),
    INPUT_REFUSED: "Send now was refused by the target turn.",
}


def failure_status(reason: str) -> str:
    """Human-readable durable status for a handoff that returned to the queue."""
    return _FAILURES.get(reason, _FAILURES[INPUT_REFUSED])


async def hand_over(
    store: SendNowStorage, *, thread_id: str, attempt_id: int, message: dict[str, Any]
) -> str | None:
    """Give the exact attempt's host the message, or return its refusal word."""
    sandbox_manager = await sandbox_manager_for_attempt(store.host_pool, attempt_id)
    if sandbox_manager is None:
        return INPUT_UNREACHABLE
    try:
        answer = await sandbox_manager.inject_shared_input(
            thread_id,
            owner=f"attempt:{attempt_id}",
            message_id=str(message["id"]),
            text=str(message["prompt"]),
        )
    except SandboxManagerError:
        logger.warning(
            "agent_send_now_outcome_uncertain",
            extra={"event": "agent_send_now_outcome_uncertain", "thread_id": thread_id},
            exc_info=True,
        )
        # The host may have accepted before its response was lost, and requeueing would send
        # the message again as a later turn. Recovery replays the ID instead.
        raise
    if answer.get("accepted") is True:
        return None
    refused = answer.get("reason")
    if answer.get("accepted") is False and refused in INPUT_REFUSALS:
        return str(refused)
    raise SandboxManagerError(502, "The shared chat supervisor returned invalid input status.")


async def deliver_handoff(
    store: SendNowStorage, *, message_id: str, revision: int
) -> HandoffOutcome:
    """Claim and deliver one handoff under its revision lease.

    The host call happens outside the transaction: a later owner increments ``revision``,
    so an expired one can no longer acknowledge or requeue. If the target attempt's own
    lease expired meanwhile, neither answer counts, and the turn's end decides what becomes of
    the message.
    """
    claimed = await store.pending_messages.claim_send_now_handoff(
        message_id=message_id,
        revision=revision,
        lease_seconds=HAND_OVER_LEASE_S,
    )
    if claimed is None:
        return HandoffOutcome()
    message = claimed["message"]
    attempt_id = int(claimed["attempt_id"])
    thread_id = str(message["thread_id"])
    with bind(thread_id=thread_id, attempt_id=attempt_id):
        reason = await hand_over(store, thread_id=thread_id, attempt_id=attempt_id, message=message)
    claimed_revision = int(message["revision"])
    if reason is None:
        marked = await store.pending_messages.mark_send_now_handoff_accepted(
            message_id=message_id,
            revision=claimed_revision,
            attempt_id=attempt_id,
        )
        return HandoffOutcome(claimed=True, accepted=marked)
    current = await store.pending_messages.return_to_queue(
        message_id=message_id,
        revision=claimed_revision,
        last_error=failure_status(reason),
        attempt_id=attempt_id,
    )
    requeued = current is not None and current.get("state") == "queued"
    # Still sending: this owner lost its fence, so its answer is no durable refusal.
    durable_reason = None if current is not None and current.get("state") == "sending" else reason
    return HandoffOutcome(
        claimed=True,
        requeued=requeued,
        reason=durable_reason,
    )


async def deliver_waiting(
    store: SendNowStorage, *, job_id: str, outcomes: list[HandoffOutcome]
) -> None:
    """Deliver what waits to go into a turn one after another, in the order it was sent.

    A lost answer raises, and ends it: a later message may not overtake that one. ``outcomes``
    keeps what was done until then.
    """
    while waiting := await store.pending_messages.recoverable_send_now_handoffs(
        lease_seconds=HAND_OVER_LEASE_S, limit=1, job_id=job_id
    ):
        outcome = await deliver_handoff(
            store,
            message_id=str(waiting[0]["message_id"]),
            revision=int(waiting[0]["revision"]),
        )
        outcomes.append(outcome)
        if not outcome.claimed:
            return


async def wait_for_handoff(
    store: SendNowStorage,
    *,
    job_id: str,
    message: dict[str, Any],
    signal: Any | None = None,
) -> HandoffOutcome:
    """Wait for the target to acquire a host, then enter the durable claim path."""
    deadline = time.monotonic() + HAND_OVER_WAIT_S
    subscription = signal.subscribe(job_id) if signal is not None else contextlib.nullcontext()
    with subscription as woken:
        while time.monotonic() < deadline:
            job = await store.conversation_queries.get_job(job_id)
            if job is None or job.get("state") in TERMINAL_STATES or job.get("cancel_requested"):
                current = await store.pending_messages.return_to_queue(
                    message_id=str(message["id"]),
                    revision=int(message["revision"]),
                    last_error=failure_status(TARGET_ENDED),
                )
                return HandoffOutcome(
                    requeued=current is not None and current.get("state") == "queued",
                    reason=TARGET_ENDED,
                )
            if job.get("state") == RUNNING and job.get("current_attempt_id") is not None:
                # Cut off once it is claimed, the message would wait until the lease is over.
                with finishes_at_shutdown():
                    return await deliver_handoff(
                        store,
                        message_id=str(message["id"]),
                        revision=int(message["revision"]),
                    )
            if signal is None or woken is None:
                await asyncio.sleep(HAND_OVER_POLL_S)
            else:
                await signal.wait(
                    woken,
                    HAND_OVER_IDLE_S if signal.listening else HAND_OVER_POLL_S,
                )
    current = await store.pending_messages.return_to_queue(
        message_id=str(message["id"]),
        revision=int(message["revision"]),
        last_error=failure_status(CLAIM_TIMEOUT),
    )
    return HandoffOutcome(
        requeued=current is not None and current.get("state") == "queued",
        reason=CLAIM_TIMEOUT,
    )


#: Hand-overs waiting for a host, kept so they are not collected mid-wait.
_hand_overs: set[asyncio.Task[None]] = set()


def stop_waiting_handovers() -> None:
    """Cancel the handoffs whose turn has no host yet: nothing has claimed their message."""
    for task in _hand_overs - under_way:
        task.cancel()


async def close_send_now_handovers() -> None:
    """Cancel and join request-spawned handoffs before app resources close."""
    tasks = tuple(_hand_overs)
    for task in tasks:
        task.cancel()
    if tasks:
        joined = asyncio.gather(*tasks, return_exceptions=True)
        try:
            await asyncio.shield(joined)
        except asyncio.CancelledError:
            # The store and broker clients may close only after task cleanup.
            await joined
            raise


def start_send_now_handover(handover: Coroutine[Any, Any, None]) -> None:
    """Retain a request's eager handoff until it finishes or shutdown joins it."""
    task = asyncio.create_task(handover)
    _hand_overs.add(task)
    task.add_done_callback(_hand_overs.discard)


async def recover_handoffs(store: SendNowStorage) -> dict[str, int]:
    """Replay abandoned handoffs and return stale unclaimed work to its queue."""
    outcomes: list[HandoffOutcome] = []
    candidates = await store.pending_messages.recoverable_send_now_handoffs(
        lease_seconds=HAND_OVER_LEASE_S,
        limit=_RECOVERY_BATCH,
    )
    concurrency = asyncio.Semaphore(HAND_OVER_RECOVERY_CONCURRENCY)

    async def recover_turn(job_id: str) -> None:
        with bind(job_id=job_id):
            try:
                async with concurrency:
                    await deliver_waiting(store, job_id=job_id, outcomes=outcomes)
            except Exception:
                logger.warning(
                    "agent_send_now_recovery_failed",
                    extra={"event": "agent_send_now_recovery_failed", "job_id": job_id},
                    exc_info=True,
                )

    tasks = [
        asyncio.create_task(recover_turn(str(candidate["job_id"]))) for candidate in candidates
    ]
    done: set[asyncio.Task[None]] = set()
    pending: set[asyncio.Task[None]] = set()
    if tasks:
        try:
            done, pending = await asyncio.wait(
                tasks,
                timeout=HAND_OVER_RECOVERY_DEADLINE_S,
            )
        except BaseException:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise
    for task in pending:
        # One cancelled after its claim leaves the lease, reclaimable later.
        task.cancel()
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)
        logger.warning(
            "agent_send_now_recovery_timed_out",
            extra={
                "event": "agent_send_now_recovery_timed_out",
                "completed": len(done),
                "outstanding": len(pending),
                "deadline_seconds": HAND_OVER_RECOVERY_DEADLINE_S,
            },
        )
    recovered = sum(outcome.claimed for outcome in outcomes)
    accepted = sum(outcome.accepted for outcome in outcomes)
    requeued = sum(outcome.requeued for outcome in outcomes)

    expired = await store.pending_messages.expired_send_now_handoffs(
        wait_seconds=HAND_OVER_WAIT_S,
        longest_wait_seconds=HAND_OVER_LONGEST_WAIT_S,
        lease_seconds=HAND_OVER_LEASE_S,
        limit=_RECOVERY_BATCH,
    )
    for candidate in expired:
        with bind(thread_id=candidate.get("thread_id")):
            try:
                current = await store.pending_messages.return_to_queue(
                    message_id=str(candidate["message_id"]),
                    revision=int(candidate["revision"]),
                    last_error=failure_status(str(candidate["reason"])),
                )
            except Exception:
                logger.warning(
                    "agent_send_now_requeue_failed",
                    extra={
                        "event": "agent_send_now_requeue_failed",
                        "message_id": candidate["message_id"],
                    },
                    exc_info=True,
                )
                continue
            requeued += int(current is not None and current.get("state") == "queued")
    if recovered or requeued:
        logger.info(
            "agent_send_now_handoffs_recovered",
            extra={
                "event": "agent_send_now_handoffs_recovered",
                "claimed": recovered,
                "accepted": accepted,
                "requeued": requeued,
            },
        )
    return {"claimed": recovered, "accepted": accepted, "requeued": requeued}
