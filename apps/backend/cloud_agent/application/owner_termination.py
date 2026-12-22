"""Ending an owner's work when their Agent access ends, and keeping it ended.

The administrator's transaction has already committed the denial and an open
*termination record*; from then on nothing new starts. This stops what was under
way: queued and running turns, waiting messages, goals and environment runs end, and
every residency is released, in one transaction; the released processes are closed;
and in each sandbox group that is all this owner's, the terminals are killed.

The record stays open, blocking re-approval, until every step is acknowledged and no
turn still runs; the enforcement pass retries it. So a retry never touches work
started under a newer approval. See ``docs/developer/local-accounts.md``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.application.residency import close_released_residencies
from cloud_agent.domain.accounts import permissions_for
from cloud_agent.logging_utils import get_logger

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

logger = get_logger(__name__)

ENFORCEMENT_INTERVAL_S = 30.0
ENFORCEMENT_BATCH = 50


async def _end_group_terminals(storage: Storage, group: dict[str, Any], token: str) -> bool:
    """Freeze, kill and release one group's terminals; whether it was acknowledged."""
    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
    from cloud_agent.sandbox_manager.sandbox_manager_routing import sandbox_manager_for_host

    host = await storage.host_pool.get_host(host=str(group["host"]))
    manager = sandbox_manager_for_host(host) if host is not None else None
    if manager is None:
        # The host left the pool: nothing of the group is reachable to stop.
        return True
    workspace = str(group["workspace_id"])
    try:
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
            },
        )
        return False
    return True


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
            observed = await storage.local_accounts.termination_revision(
                account_id=user_id, generation=generation
            )
        record = (generation, observed)
        account = await storage.local_accounts.get_account(user_id)
        if account is not None and permissions_for(account):
            # Access was granted again: nothing here may touch what that allows.
            await _record(storage, user_id, record, complete=True, outcome="superseded")
            return True
        return await _stop_work(storage, user_id, record)


async def _stop_work(storage: Storage, user_id: str, record: tuple[int | None, int | None]) -> bool:
    generation = record[0]
    result = await storage.owner_work.end_owner_work(user_id)
    await close_released_residencies(storage.host_pool, result.get("released_residencies") or [])
    token = f"account-access:{user_id}:{generation or 0}"
    groups_done = True
    for group in result.get("groups") or []:
        groups_done = await _end_group_terminals(storage, group, token) and groups_done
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
    """Count the attempt; whether the record is now closed."""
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


async def enforce_ended_access(storage: Storage) -> int:
    """One pass: retry every open termination, then sweep residual work; how many accounts."""
    targets: list[tuple[str, int | None]] = list(
        await storage.local_accounts.open_terminations(limit=ENFORCEMENT_BATCH)
    )
    recorded = {user_id for user_id, _generation in targets}
    targets.extend(
        (user_id, None)
        for user_id in await storage.local_accounts.accounts_with_ended_access(
            limit=ENFORCEMENT_BATCH
        )
        if user_id not in recorded
    )
    handled = 0
    for user_id, generation in targets:
        try:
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
