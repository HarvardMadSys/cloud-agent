"""PostgreSQL implementation of the change wakes port: notify at once, after the commit.

The lifespan hands the store it builds its process's notifier
(``cloud_agent.workers.change_wakes``), which wakes the process's own streams at
once and sends the other processes one coalesced notification per window. A
store built anywhere else (a command-line tool's, a test's) uses this instead:
the same channels and payloads, notified at once after each commit, in a small
transaction of its own.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.logging_utils import get_logger
from cloud_agent.ports.change_wakes import (
    JOB_EVENTS_CHANNEL,
    NOTIFY_SQL,
    OWNER_CHANGES_CHANNEL,
    WORK_CHANNEL,
    environment_run_payload,
)

if TYPE_CHECKING:
    from collections.abc import Iterable

    import asyncpg

    from cloud_agent.ports.change_wakes import OwnerChange

logger = get_logger(__name__)


def notifications(
    job_events: Iterable[str],
    owner_changes: Iterable[OwnerChange],
    environment_runs: Iterable[str] = (),
) -> tuple[list[str], list[str]]:
    """The channels and payloads that announce these changes, once each, in order."""
    found = dict.fromkeys(
        [(JOB_EVENTS_CHANNEL, job_id) for job_id in job_events]
        + [(OWNER_CHANGES_CHANNEL, change.payload()) for change in owner_changes]
        + [(WORK_CHANNEL, environment_run_payload(run_id)) for run_id in environment_runs]
    )
    return [channel for channel, _ in found], [payload for _, payload in found]


class PostgresChangeWakes:
    """Notify every listener of a committed change at once, through the store's own pool."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Notify through the store's own pool."""
        self._pool = pool

    async def committed(
        self,
        *,
        job_events: Iterable[str] = (),
        owner_changes: Iterable[OwnerChange] = (),
        environment_runs: Iterable[str] = (),
    ) -> None:
        """Notify every listener of these changes now; a failure is logged, never raised."""
        channels, payloads = notifications(job_events, owner_changes, environment_runs)
        if not payloads:
            return
        try:
            async with self._pool.acquire() as conn:
                await conn.execute(NOTIFY_SQL, channels, payloads)
        except Exception as exc:
            # The change is stored; its readers read on their backstop clocks.
            logger.warning(
                "agent_change_notify_failed",
                extra={"event": "agent_change_notify_failed", "error_type": type(exc).__name__},
            )
