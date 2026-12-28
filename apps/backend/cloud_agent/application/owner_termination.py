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
from typing import TYPE_CHECKING, Any

from cloud_agent.application.detached_work import start_detached
from cloud_agent.application.residency import close_released_residencies
from cloud_agent.domain.accounts import permissions_for
from cloud_agent.domain.host_pool import HOST_DISABLED
from cloud_agent.logging_utils import get_logger

if TYPE_CHECKING:
    from cloud_agent.ports.accounts import TerminationAttempt
    from cloud_agent.storage.assembly import Storage

logger = get_logger(__name__)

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
#: The attempt at which a cleanup that is still open is reported: ten minutes of passes.
ALERT_AT_ATTEMPT = 20
#: And how many attempts later it is reported again: a day of passes.
ALERT_AGAIN_AFTER = 2880
STALLED_EVENT = "account_access_cleanup_stalled"


async def _end_group_terminals(storage: Storage, group: dict[str, Any], token: str) -> bool:
    """Freeze, kill and release one group's terminals; whether it was acknowledged."""
    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
    from cloud_agent.sandbox_manager.sandbox_manager_routing import (
        sandbox_manager_configuration_error,
        sandbox_manager_for_host,
    )

    host = await storage.host_pool.get_host(host=str(group["host"]))
    manager = sandbox_manager_for_host(host) if host is not None else None
    if manager is None:
        if host is None or host["status"] == HOST_DISABLED:
            # The host left the pool: nothing of the group is reachable to stop.
            return True
        # Its address or credential is missing for now, and its terminals may still run.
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
            await manager.suspend_terminals(workspace, job_id=token)
            listing = await manager.list_terminals(workspace)
            for terminal in listing.get("terminals") or []:
                try:
                    await manager.delete_terminal(workspace, str(terminal["id"]))
                except SandboxManagerError as exc:
                    if exc.status_code != 404:
                        raise
            await manager.resume_terminals(workspace, job_id=token)
    except SandboxManagerError as exc:
        # No such workspace any more: its processes went with it.
        return exc.status_code == 404
    except Exception:
        logger.warning(
            "agent_owner_terminal_cleanup_failed",
            exc_info=True,
            extra={
                "event": "agent_owner_terminal_cleanup_failed",
                "sandbox_id": group["sandbox_id"],
                "host": group["host"],
            },
        )
        return False
    return True


async def _end_terminals(storage: Storage, groups: list[dict[str, Any]], token: str) -> bool:
    """End every group's terminals, a bounded few at a time; whether all acknowledged it."""
    cleaning = asyncio.Semaphore(GROUP_CLEANUP_CONCURRENCY)

    async def end_one(group: dict[str, Any]) -> bool:
        async with cleaning:
            return await _end_group_terminals(storage, group, token)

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
        if generation is not None:
            attempt = await storage.local_accounts.begin_termination_attempt(
                account_id=user_id, generation=generation
            )
            if attempt is not None:
                observed = attempt.revision
                _alert_when_stalled(user_id, attempt)
        record = (generation, observed)
        account = await storage.local_accounts.get_account(user_id)
        if account is not None and permissions_for(account):
            # Access was granted again: nothing here may touch what that allows.
            await _record(storage, user_id, record, complete=True, outcome="superseded")
            return True
        return await _stop_work(storage, user_id, record)


def _alert_when_stalled(user_id: str, attempt: TerminationAttempt) -> None:
    """Tell the operator of a cleanup that stays open: a host may never answer again.

    Decided by the count the database keeps, so one of several control planes says it, and
    before the attempt, so one that is cut off each time is reported too.
    """
    late = attempt.number - ALERT_AT_ATTEMPT
    if late < 0 or late % ALERT_AGAIN_AFTER:
        return
    details = {
        "account": user_id,
        "attempts": str(attempt.number - 1),
        "last_outcome": attempt.last_outcome or "unfinished",
    }
    logger.error(STALLED_EVENT, extra={"event": STALLED_EVENT, **details})
    start_detached(_deliver_stalled(details))


async def _deliver_stalled(details: dict[str, str]) -> None:
    from cloud_agent.deployment.operational_health import deliver_event

    try:
        await deliver_event(STALLED_EVENT, details)
    except Exception as exc:
        # A webhook URL often holds a credential: never log the client's message.
        logger.warning(
            "agent_owner_access_alert_failed",
            extra={"event": "agent_owner_access_alert_failed", "error_type": type(exc).__name__},
        )


async def _stop_work(storage: Storage, user_id: str, record: tuple[int | None, int | None]) -> bool:
    generation = record[0]
    result = await storage.owner_work.end_owner_work(user_id)
    await close_released_residencies(
        storage.host_pool,
        result.get("released_residencies") or [],
        result.get("stopping_turns") or [],
    )
    token = f"account-access:{user_id}:{generation or 0}"
    groups_done = await _end_terminals(storage, result.get("groups") or [], token)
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
