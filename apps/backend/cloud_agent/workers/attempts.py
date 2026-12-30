"""Attempt lease recovery and the maintenance passes beside it."""

from __future__ import annotations

import asyncio
import contextlib
from functools import partial
from typing import TYPE_CHECKING, Any

from cloud_agent.application.send_now import recover_handoffs
from cloud_agent.application.session_fork import end_given_up_forks
from cloud_agent.domain.execution import TERMINAL_STATES
from cloud_agent.domain.host_pool import HEARTBEAT_INTERVAL_S, MISSED_HEARTBEATS_BEFORE_OFFLINE
from cloud_agent.logging_utils import get_logger
from cloud_agent.settings import integer_setting
from cloud_agent.workers.offline_hosts import OfflineHostAlerts
from cloud_agent.workers.periodic import Pass, run_every, run_now_and_every
from cloud_agent.workers.terminal_replay import (
    ReplayCursor,
    _reconcile_settled_terminals,
)
from cloud_agent_shared.log_context import bind

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from cloud_agent.storage.assembly import Storage

logger = get_logger("cloud_agent.app")


REAP_INTERVAL_S = 30.0
#: Longest one pass of the reaper may take. A database connection that stopped answering would
#: otherwise hold every lease's end; what a pass cut off here did not reach is left to the next.
REAP_PASS_DEADLINE_S = 60.0
RESIDENCY_CLEANUP_CONCURRENCY = 16
#: How long to wait for a host to stop one fenced-out member process. The call
#: only makes prompt what the host's next heartbeat would do, and most hosts
#: asked here have gone away: they must not hold up the pass.
RESIDENCY_CLEANUP_TIMEOUT_S = 5.0


async def _reap_offline_hosts(store: Storage, alerts: OfflineHostAlerts) -> None:
    """Move hosts that stopped heartbeating to ``offline``; finish pending removals."""
    from cloud_agent.sandbox_manager.sandbox_manager_routing import (
        retire_sandbox_manager_hosts,
        sweep_sandbox_manager_clients,
    )

    sweep_sandbox_manager_clients()
    offline = await store.host_pool.reap_offline_hosts(
        interval_seconds=HEARTBEAT_INTERVAL_S,
        missed_intervals=MISSED_HEARTBEATS_BEFORE_OFFLINE,
    )
    if offline:
        logger.warning(
            "agent_hosts_offline",
            extra={"event": "agent_hosts_offline", "hosts": offline},
        )
    alerts.pass_ended(offline)
    # After the pass that ended the host's last attempt has given the slot back.
    removed = await store.host_pool.finish_host_removals()
    retire_sandbox_manager_hosts(removed)
    if removed:
        logger.info(
            "agent_hosts_removed",
            extra={"event": "agent_hosts_removed", "hosts": removed},
        )


async def _reap_lapsed_residencies(store: Storage) -> None:
    """Lapse residencies whose lease ran out, so a silent host's members stop."""
    lapsed = await store.residency.reap_expired_residencies()
    if not lapsed:
        return
    logger.info(
        "agent_residencies_lapsed",
        extra={
            "event": "agent_residencies_lapsed",
            "threads": [row["thread_id"] for row in lapsed],
        },
    )


async def _cleanup_reaped_shared_residencies(store: Storage, actions: list[dict[str, Any]]) -> None:
    """Fence exact shared member processes orphaned by attempt expiry."""
    cleanups = [
        (action, cleanup) for action in actions if (cleanup := action.get("cleanup_residency"))
    ]
    if not cleanups:
        return

    from cloud_agent.sandbox_manager.sandbox_manager_routing import sandbox_manager_for_job

    limit = asyncio.Semaphore(RESIDENCY_CLEANUP_CONCURRENCY)

    async def cleanup_one(action: dict[str, Any], cleanup: Any) -> None:
        with bind(
            job_id=action.get("job_id"),
            attempt_id=action.get("attempt_id"),
            thread_id=cleanup.get("thread_id"),
        ):
            async with limit:
                try:
                    async with asyncio.timeout(RESIDENCY_CLEANUP_TIMEOUT_S):
                        sandbox_manager = await sandbox_manager_for_job(
                            store.host_pool, str(action["job_id"])
                        )
                        if sandbox_manager is not None:
                            await sandbox_manager.shared_residency_lost(
                                str(cleanup["thread_id"]),
                                generation=int(cleanup["generation"]),
                            )
                except Exception:
                    # The residency generation is already closed, so the host's next
                    # heartbeat retries this.
                    logger.warning(
                        "agent_reaped_shared_residency_cleanup_failed",
                        extra={
                            "event": "agent_reaped_shared_residency_cleanup_failed",
                            "thread_id": cleanup["thread_id"],
                            "generation": cleanup["generation"],
                        },
                        exc_info=True,
                    )

    await asyncio.gather(*(cleanup_one(action, cleanup) for action, cleanup in cleanups))


async def _cleanup_failed_session_fork(store: Storage, operation: dict[str, Any]) -> None:
    """Fence the member processes one failed Fork left behind.

    The store never returns this operation again. A sandbox manager that cannot be
    reached is left to the host's next heartbeat.
    """
    from cloud_agent.sandbox_manager.sandbox_manager_routing import sandbox_manager_for_job

    try:
        sandbox_manager = await sandbox_manager_for_job(store.host_pool, operation["source_job_id"])
    except Exception:
        logger.warning(
            "agent_session_fork_cleanup_sandbox_manager_unavailable",
            extra={
                "event": "agent_session_fork_cleanup_sandbox_manager_unavailable",
                "operation_id": operation.get("id"),
            },
            exc_info=True,
        )
        return
    if sandbox_manager is None:
        return
    for residency in operation.get("cleanup_residencies") or []:
        with contextlib.suppress(Exception):
            async with asyncio.timeout(RESIDENCY_CLEANUP_TIMEOUT_S):
                await sandbox_manager.shared_residency_lost(
                    str(residency["thread_id"]),
                    generation=int(residency["generation"]),
                )


async def _run_attempt_reaper(
    store: Storage,
    *,
    interval_seconds: float = REAP_INTERVAL_S,
    max_attempts: int | None = None,
    chats_due: asyncio.Event | None = None,
) -> None:
    """Recover attempts and related resources whose leases or work stalled.

    Each pass runs alone: one that fails or takes too long is logged and the ones after it still
    run.
    """
    alerts = OfflineHostAlerts(store)
    await run_every(
        interval_seconds,
        # Hosts first, or requeued work goes straight back to the host that lost it.
        _reaper_pass("Host reaper pass", partial(_reap_offline_hosts, store, alerts)),
        # Before attempts: a lapsed sandbox must lose its generation before
        # anything that might route back to it is requeued.
        _reaper_pass("Residency reaper pass", partial(_reap_lapsed_residencies, store)),
        _reaper_pass(
            "Agent attempt reaper pass",
            partial(_reap_expired_attempts, store, max_attempts, chats_due),
        ),
        _reaper_pass("Stalled Fork reaper pass", partial(_reconcile_stalled_session_forks, store)),
        # Abandoned staged uploads count against the staging quota.
        _reaper_pass("Staged upload purge", partial(_purge_stale_staged_uploads, store)),
    )


def _reaper_pass(description: str, operation: Callable[[], Awaitable[None]]) -> Pass:
    return Pass(
        operation,
        deadline_seconds=REAP_PASS_DEADLINE_S,
        description=description,
        event=f"agent_{description.lower().replace(' ', '_')}",
    )


async def _reap_expired_attempts(
    store: Storage, max_attempts: int | None, chats_due: asyncio.Event | None
) -> None:
    """Requeue or end attempts whose leases expired, and clean up their residencies.

    What comes next in a chat whose turn has ended is left to the loop that ``chats_due`` wakes. It
    may have to ask GitHub, and that must not hold up the leases of others.
    """
    actions = await store.attempt_commands.reap_expired(
        max_attempts=max_attempts if max_attempts is not None else integer_setting("max_attempts")
    )
    if chats_due is not None and any(action["action"] in TERMINAL_STATES for action in actions):
        chats_due.set()
    await _cleanup_reaped_shared_residencies(store, actions)
    if actions:
        logger.info(
            "agent_attempts_reaped",
            extra={"event": "agent_attempts_reaped", "count": len(actions)},
        )


async def _reconcile_stalled_session_forks(store: Storage) -> None:
    """Finalize or clean up each Fork that stalled, each on its own."""
    stalled = await store.session_fork.reap_stalled_session_forks()
    if not stalled:
        return
    recovered: list[str] = []
    cleaned: list[str] = []
    for operation in stalled:
        with bind(
            job_id=operation.get("source_job_id"), thread_id=operation.get("source_thread_id")
        ):
            operation_id = str(operation["id"])
            # A failed operation is never returned again, so one's error must not
            # leave the processes of the ones after it running.
            try:
                if operation.get("recovery_action") == "finalize":
                    if await store.session_fork.finalize_session_fork(operation_id=operation_id):
                        recovered.append(operation_id)
                    continue
                await _cleanup_failed_session_fork(store, operation)
            except Exception:
                logger.warning(
                    "agent_session_fork_reconcile_failed",
                    extra={
                        "event": "agent_session_fork_reconcile_failed",
                        "operation_id": operation_id,
                    },
                    exc_info=True,
                )
                continue
            cleaned.append(operation_id)
    logger.warning(
        "agent_session_forks_reconciled",
        extra={
            "event": "agent_session_forks_reconciled",
            "recovered_operation_ids": recovered,
            "cleaned_operation_ids": cleaned,
        },
    )


async def _purge_stale_staged_uploads(store: Storage) -> None:
    """Collect staged uploads nobody claimed within the retention."""
    await store.attachments.purge_stale_staged(
        older_than_hours=integer_setting("attachments.staged_retention_hours")
    )


async def _recover_send_now_handoffs(
    store: Storage, *, interval_seconds: float, chats_due: asyncio.Event | None = None
) -> None:
    """Recover durable handoffs without delaying attempt safety passes."""

    async def recover() -> None:
        recovered = await recover_handoffs(store)
        if chats_due is not None and recovered["requeued"]:
            chats_due.set()

    await run_now_and_every(
        interval_seconds,
        recover,
        lambda _exc: logger.warning("Send-now handoff recovery pass failed", exc_info=True),
    )


async def _replay_settled_terminals(store: Storage, *, interval_seconds: float) -> None:
    """Replay settled-terminal markers; the cursor advances across timed-out passes."""
    await run_now_and_every(
        interval_seconds,
        partial(_reconcile_settled_terminals, store, cursor=ReplayCursor()),
        lambda _exc: logger.warning("Settled terminal reconciliation pass failed", exc_info=True),
    )


async def _end_given_up_forks(store: Storage, *, interval_seconds: float) -> None:
    """Have hosts end the Forks they had not confirmed the end of; see `end_given_up_forks`."""
    await run_now_and_every(
        interval_seconds,
        partial(end_given_up_forks, store),
        lambda _exc: logger.warning("Given-up Fork pass failed", exc_info=True),
    )


async def reap_expired_attempts(
    store: Storage,
    *,
    interval_seconds: float = REAP_INTERVAL_S,
    max_attempts: int | None = None,
    chats_due: asyncio.Event | None = None,
) -> None:
    """Run attempt maintenance, and beside it what asks hosts for something.

    It sets ``chats_due`` when it has ended a turn or given a message back to its queue.

    Handoff recovery, terminal replay and the end of given-up Forks run in tasks of their own, so
    a slow host cannot hold up reaping.
    """
    # Created first, so a restarted control plane replays settled terminals at once.
    terminals = asyncio.create_task(
        _replay_settled_terminals(store, interval_seconds=interval_seconds),
        name="agent-settled-terminal-replay",
    )
    recovery = asyncio.create_task(
        _recover_send_now_handoffs(store, interval_seconds=interval_seconds, chats_due=chats_due),
        name="agent-send-now-recovery",
    )
    forks = asyncio.create_task(
        _end_given_up_forks(store, interval_seconds=interval_seconds),
        name="agent-given-up-forks",
    )
    try:
        await _run_attempt_reaper(
            store,
            interval_seconds=interval_seconds,
            max_attempts=max_attempts,
            chats_due=chats_due,
        )
    finally:
        tasks = [recovery, terminals, forks]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
