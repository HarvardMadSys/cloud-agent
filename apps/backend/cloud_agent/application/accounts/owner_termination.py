"""Ending an owner's work when their Agent access ends, and keeping it ended.

The administrator's transaction has already committed the denial and an open
*termination record*; from then on nothing new starts. This stops what was under
way: queued and running turns, waiting messages, goals and environment runs end, and
every residency is released, in one transaction; that of a running turn ends with it, or
after a short time. The released processes are closed, the running turns interrupted, and
in each sandbox group that is all this owner's, the terminals are killed.

The record stays open, blocking re-approval, until every step is acknowledged and no
turn still runs. So a retry of the enforcement pass never touches work started under a
newer approval. The operator is alerted when a record stays open. See
``docs/developer/local-accounts.md``.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from cloud_agent.application.detached_work import start_detached
from cloud_agent.application.residency import close_released_residencies
from cloud_agent.domain.accounts import permissions_for
from cloud_agent.domain.host_pool import HOST_DISABLED
from cloud_agent.logging_utils import get_logger
from cloud_agent.providers.alert_webhook import deliver_event
from cloud_agent_shared.contract.call import NoFields, Unread
from cloud_agent_shared.contract.manager_terminals import (
    CLOSE_TERMINAL,
    LIST_TERMINALS,
    RESUME_TERMINALS,
    SUSPEND_TERMINALS,
    TerminalCoordinationRequest,
    TerminalIds,
)
from cloud_agent_shared.log_context import bind

if TYPE_CHECKING:
    from cloud_agent.domain.account_records import TerminationAttempt
    from cloud_agent.storage.assembly import Storage

logger = get_logger("cloud_agent.application.owner_termination")

ENFORCEMENT_INTERVAL_S = 30.0
ENFORCEMENT_BATCH = 50
#: A pass begins with no further account after this long; the next pass takes the ones left first.
ACCOUNTS_START_FOR_S = 15.0
#: Longest one account may take, most of it waiting for hosts that do not answer.
ACCOUNT_DEADLINE_S = 40.0
#: Longest one pass may take. Accounts whose hosts stay away use up no pass, since the limits above
#: end it first; this is for a database that does not answer.
ENFORCEMENT_DEADLINE_S = 60.0
#: How long one attempt waits for a host to clean up one sandbox group; the next retries it.
HOST_TIMEOUT_S = 10.0
GROUP_CLEANUP_CONCURRENCY = 16
#: How long a cleanup may stay open before the operator is told, and told again.
ALERT_AFTER = timedelta(minutes=10)
ALERT_AGAIN_AFTER = timedelta(days=1)
#: How long a server that was removed and does not answer is still asked.
REMOVED_HOST_WAIT = timedelta(hours=1)
STALLED_EVENT = "account_access_cleanup_stalled"


def _is_silent(exc: Exception) -> bool:
    """Whether the server gave no answer at all, rather than one that refuses."""
    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError

    return isinstance(exc, TimeoutError) or (
        isinstance(exc, SandboxManagerError) and not exc.answered
    )


async def _end_group_terminals(
    storage: Storage, group: dict[str, Any], token: str, open_for: timedelta
) -> bool:
    """Freeze, kill and release one group's terminals; whether nothing is left to wait for."""
    from cloud_agent.sandbox_manager.sandbox_manager_client import (
        SandboxManagerError,
    )
    from cloud_agent.sandbox_manager.sandbox_manager_routing import (
        sandbox_manager_configuration_error,
        sandbox_manager_for_host,
    )

    host = await storage.host_pool.get_host(host=str(group["host"]))
    manager = sandbox_manager_for_host(host) if host is not None else None
    if manager is None:
        if (
            host is None
            or host["status"] == HOST_DISABLED
            or not (host["sandbox_manager_url"] or "").strip()
        ):
            # The host left the pool, or says that it serves no terminals: none can be reached.
            return True
        # Its address is refused or its credential missing for now, and its terminals may still run.
        logger.warning(
            "agent_owner_terminal_cleanup_failed",
            extra={
                "event": "agent_owner_terminal_cleanup_failed",
                "sandbox_id": group["sandbox_id"],
                "host": group["host"],
                "reason": sandbox_manager_configuration_error(host),
            },
        )
        return False
    workspace = str(group["workspace_id"])
    try:
        async with asyncio.timeout(HOST_TIMEOUT_S):
            turn = TerminalCoordinationRequest.model_construct(job_id=token)
            await manager.send(SUSPEND_TERMINALS, turn, reading=Unread, workspace_id=workspace)
            listing = await manager.send(
                LIST_TERMINALS, NoFields(), reading=TerminalIds, workspace_id=workspace
            )
            for terminal in listing.terminals:
                try:
                    await manager.send(
                        CLOSE_TERMINAL,
                        NoFields(),
                        reading=Unread,
                        workspace_id=workspace,
                        terminal_id=terminal.id,
                    )
                except SandboxManagerError as exc:
                    if exc.status_code != 404:
                        raise
            await manager.send(RESUME_TERMINALS, turn, reading=Unread, workspace_id=workspace)
    except Exception as exc:
        if isinstance(exc, SandboxManagerError) and exc.status_code == 404:
            # No such workspace any more: its processes went with it.
            return True
        # An administrator took the server away, and it is gone.
        given_up = (
            open_for >= REMOVED_HOST_WAIT
            and host is not None
            and host["status"] == HOST_DISABLED
            and _is_silent(exc)
        )
        event = (
            "agent_owner_terminal_cleanup_given_up"
            if given_up
            else "agent_owner_terminal_cleanup_failed"
        )
        logger.warning(
            event,
            exc_info=True,
            extra={"event": event, "sandbox_id": group["sandbox_id"], "host": group["host"]},
        )
        return given_up
    return True


async def _end_terminals(
    storage: Storage, groups: list[dict[str, Any]], token: str, open_for: timedelta
) -> bool:
    """End every group's terminals, a bounded few at a time; whether none is left to wait for."""
    cleaning = asyncio.Semaphore(GROUP_CLEANUP_CONCURRENCY)

    async def end_one(group: dict[str, Any]) -> bool:
        with bind(sandbox_id=group.get("sandbox_id")):
            async with cleaning:
                return await _end_group_terminals(storage, group, token, open_for)

    # A task group, so no cleanup outlives the attempt and its termination lock.
    async with asyncio.TaskGroup() as tasks:
        ended = [tasks.create_task(end_one(group)) for group in groups]
    return all(task.result() for task in ended)


async def terminate_owner_access(
    storage: Storage, user_id: str, generation: int | None = None
) -> bool:
    """Stop one owner's work; whether every step is now acknowledged.

    Approval needs the termination lock too, so no grant commits while a pass, in
    any process, can still stop work. The pass closes the record only at the revision
    read under the lock: a late terminal bumps it, and the next pass kills that too.
    ``generation`` is the record's account version, or ``None`` for residual work
    with no record behind it.
    """
    async with storage.local_accounts.termination_lock(user_id) as held:
        if not held:
            return False
        observed = None
        open_for = timedelta(0)
        if generation is not None:
            attempt = await storage.local_accounts.begin_termination_attempt(
                account_id=user_id, generation=generation
            )
            if attempt is not None:
                observed, open_for = attempt.revision, attempt.open_for
                _alert_when_stalled(storage, user_id, generation, attempt)
        record = (generation, observed)
        account = await storage.local_accounts.get_account(user_id)
        if account is not None and permissions_for(account):
            # Access was granted again: nothing here may touch what that allows.
            await _record(storage, user_id, record, complete=True, outcome="superseded")
            return True
        return await _stop_work(storage, user_id, record, open_for)


async def terminate_or_defer(storage: Storage, user_id: str, generation: int) -> None:
    """:func:`terminate_owner_access` after an answer; the enforcement pass retries a failure."""
    try:
        await terminate_owner_access(storage, user_id, generation=generation)
    except Exception:
        logger.warning(
            "agent_owner_access_termination_deferred",
            exc_info=True,
            extra={"event": "agent_owner_access_termination_deferred", "user_id": user_id},
        )


def _alert_when_stalled(
    storage: Storage, user_id: str, generation: int, attempt: TerminationAttempt
) -> None:
    """Tell the operator of a cleanup that stays open: a server may never answer again.

    Asked before the attempt, so one that is cut off each time is reported too. Only a delivered
    alert is noted on the record, so the next attempt sends one that failed, from any control plane.
    """
    if attempt.open_for < ALERT_AFTER or (
        attempt.reported_for is not None and attempt.reported_for < ALERT_AGAIN_AFTER
    ):
        return
    details = {
        "account": user_id,
        "open_minutes": str(int(attempt.open_for.total_seconds() // 60)),
        "last_outcome": attempt.last_outcome or "unfinished",
    }
    logger.error(STALLED_EVENT, extra={"event": STALLED_EVENT, **details})
    start_detached(_deliver_stalled(storage, user_id, generation, details))


async def _deliver_stalled(
    storage: Storage, user_id: str, generation: int, details: dict[str, str]
) -> None:
    try:
        await deliver_event(STALLED_EVENT, details)
        await storage.local_accounts.note_termination_reported(
            account_id=user_id, generation=generation
        )
    except Exception as exc:
        # A webhook URL often holds a credential: never log the client's message.
        logger.warning(
            "agent_owner_access_alert_failed",
            extra={"event": "agent_owner_access_alert_failed", "error_type": type(exc).__name__},
        )


async def _stop_work(
    storage: Storage, user_id: str, record: tuple[int | None, int | None], open_for: timedelta
) -> bool:
    generation = record[0]
    result = await storage.owner_work.end_owner_work(user_id)
    await close_released_residencies(
        storage,
        result.get("released_residencies") or [],
        result.get("stopping_turns") or [],
    )
    token = f"account-access:{user_id}:{generation or 0}"
    groups_done = await _end_terminals(storage, result.get("groups") or [], token, open_for)
    running = int(result.get("running") or 0)
    complete = groups_done and running == 0
    outcome = "complete" if complete else ("turns_stopping" if groups_done else "terminals_pending")
    closed = await _record(storage, user_id, record, complete=complete, outcome=outcome)
    if complete and not closed and generation is not None:
        outcome = "reopened"
    logger.info(
        "agent_owner_access_terminated",
        extra={
            "event": "agent_owner_access_terminated",
            "user_id": user_id,
            "generation": generation,
            "cancelled": int(result.get("cancelled") or 0),
            "stopping": int(result.get("stopping") or 0),
            "running": running,
            "released": len(result.get("released_residencies") or []),
            "outcome": outcome,
        },
    )
    return complete if generation is None else closed


async def _record(
    storage: Storage,
    user_id: str,
    record: tuple[int | None, int | None],
    *,
    complete: bool,
    outcome: str,
) -> bool:
    """Record how the attempt ended; whether the record is now closed."""
    generation, revision = record
    if generation is None or revision is None:
        return False
    return await storage.local_accounts.record_termination_attempt(
        account_id=user_id,
        generation=generation,
        revision=revision,
        complete=complete,
        outcome=outcome,
    )


async def _terminate_each(storage: Storage, targets: list[tuple[str, int | None]]) -> int:
    """Terminate the accounts in turn while there is time; how many went without an error."""
    clock = asyncio.get_running_loop().time
    last_start = clock() + ACCOUNTS_START_FOR_S
    handled = 0
    for user_id, generation in targets:
        if clock() > last_start:
            break
        try:
            async with asyncio.timeout(ACCOUNT_DEADLINE_S):
                await terminate_owner_access(storage, user_id, generation)
        except Exception:
            logger.warning(
                "agent_owner_access_termination_failed",
                exc_info=True,
                extra={"event": "agent_owner_access_termination_failed", "user_id": user_id},
            )
            continue
        handled += 1
    return handled


async def enforce_ended_access(storage: Storage) -> int:
    """One pass: retry open terminations and sweep residual work; how many accounts.

    The two run side by side, so records that take the whole pass never keep it
    from the residual work.
    """
    records: list[tuple[str, int | None]] = list(
        await storage.local_accounts.open_terminations(limit=ENFORCEMENT_BATCH)
    )
    recorded = {user_id for user_id, _generation in records}
    residual: list[tuple[str, int | None]] = [
        (user_id, None)
        for user_id in await storage.local_accounts.accounts_with_ended_access(
            limit=ENFORCEMENT_BATCH
        )
        if user_id not in recorded
    ]
    return sum(
        await asyncio.gather(_terminate_each(storage, records), _terminate_each(storage, residual))
    )
