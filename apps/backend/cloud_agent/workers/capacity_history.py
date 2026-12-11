"""Retention for the host-capacity history the Servers chart reads.

**The points themselves are not written here.** They are written by the
heartbeat that accepts an observation, inside that request's own transaction.
That is not an optimization but the only place the write is correct: the host
row holds one observation and every heartbeat replaces it, so anything that
re-read that row on a clock of its own would see whichever sample happened to
be there at that instant and would never learn about the ones in between.

This module used to be that reader, on a sixty-second pass against a
thirty-second report. The two clocks drifted against each other, and every time
they crossed, a minute went by whose only sample had already been overwritten:
one row missing, for good, since nothing backfills. Measured on staging before
the write moved, that came to 43 of 1439 minutes in a day — three percent of a
chart whose whole purpose is showing when a machine was in trouble, drawn as
gaps that no outage had caused.

What is left is retention, which is a clock's job and nobody else's:

* **It is nobody's critical path.** Its own task, its own errors. A database
  slow to answer a delete must not delay a heartbeat, tilt the lease reaper or
  make a host look offline, so each call is bounded and a failure ends the pass
  rather than propagating.
* **A pass is bounded in time, not to one batch.** Each delete removes one
  bounded batch and commits it, so no lock outlives a batch. A pass deletes
  batch after batch while they come back full, and starts none whose timeout
  would run past the pass's deadline. One batch a pass was 2,000 rows a
  minute: less than the table gains once more than 2,000 hosts report, so past
  that size it grew without bound. A backlog larger than one deadline's worth
  still drains over several passes, and the work it would delay is recovering
  jobs.

Missed minutes are still left missed. There is no catch-up pass and no
interpolation: a gap in the curve is a true statement about what was measured,
and the chart is only useful if that statement survives.
"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING

from cloud_agent.logging_utils import get_logger
from cloud_agent.settings import number_setting

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent.ports import HostCapacityRepository

logger = get_logger(__name__)

#: Delay between passes. A minute is far more often than retention needs — the
#: window is a day — and it keeps the work each pass finds small.
PRUNE_INTERVAL_S = 60.0

#: Rows one delete may remove. Bounded for the same reason the reaper's passes
#: are: after an outage the backlog must drain in batches that do not hold
#: locks long enough to matter.
PRUNE_BATCH_SIZE = 2000

#: A delete that takes longer than this is a database problem, not a slow
#: query, and waiting on it would keep this task alive for no benefit.
PRUNE_TIMEOUT_S = 2.0

#: Longest one pass may keep deleting, batch after batch. A sixth of the
#: interval: a batch takes milliseconds, so keeping up with any pool is one
#: short pass, while a backlog after an outage still leaves the database alone
#: for most of each minute.
PRUNE_PASS_DEADLINE_S = 10.0


async def prune_host_capacity_history(
    store: HostCapacityRepository,
    *,
    interval_seconds: float = PRUNE_INTERVAL_S,
    batch_size: int = PRUNE_BATCH_SIZE,
    timeout_seconds: float = PRUNE_TIMEOUT_S,
    deadline_seconds: float = PRUNE_PASS_DEADLINE_S,
) -> None:
    """Delete expired capacity history in bounded batches, one timed pass at a time, forever.

    Args:
        store: The host-capacity capability.
        interval_seconds: Delay between passes.
        batch_size: Rows one delete may remove.
        timeout_seconds: Ceiling on one database call.
        deadline_seconds: Longest one pass may keep deleting.
    """
    if interval_seconds <= 0:
        raise ValueError("prune interval must be positive")
    while True:
        await _prune(
            store,
            limit=batch_size,
            timeout_seconds=timeout_seconds,
            deadline_seconds=deadline_seconds,
        )
        await asyncio.sleep(interval_seconds)


async def _prune(
    store: HostCapacityRepository,
    *,
    limit: int,
    timeout_seconds: float,
    deadline_seconds: float = PRUNE_PASS_DEADLINE_S,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """Delete expired history batch by batch until it is gone, time is up, or a call fails.

    A batch that comes back short, or empty, means nothing expired is left.
    Another batch starts only if its whole timeout fits before the pass's
    deadline, so a pass never outlasts the deadline (the first batch always
    runs).

    Retention failure is logged at warning level and never raised: a full disk
    or a lock conflict must not stop this task, and an unbounded retry loop
    here would be a worse outage than the growth it is trying to prevent. A
    failure ends the pass; what earlier batches removed stays removed.
    """
    deadline = clock() + deadline_seconds
    removed = 0
    while True:
        batch = await _prune_batch(store, limit=limit, timeout_seconds=timeout_seconds)
        if batch is None:
            break
        removed += batch
        if not batch or batch < limit or clock() + timeout_seconds > deadline:
            break
    if removed:
        logger.info(
            "agent_host_capacity_history_pruned",
            extra={"event": "agent_host_capacity_history_pruned", "rows": removed},
        )


async def _prune_batch(
    store: HostCapacityRepository, *, limit: int, timeout_seconds: float
) -> int | None:
    """Delete one bounded batch, or log why not and answer ``None``."""
    try:
        return await asyncio.wait_for(
            store.prune_capacity_history(
                older_than_seconds=number_setting("capacity_history_retention_s"),
                limit=limit,
            ),
            timeout=timeout_seconds,
        )
    except asyncio.CancelledError:
        # Shutdown, not failure. The next process resumes from whatever the
        # table already holds; nothing here is worth delaying a stop for.
        raise
    except TimeoutError:
        logger.warning(
            "agent_host_capacity_history_prune_timeout",
            extra={"event": "agent_host_capacity_history_prune_timeout"},
        )
        return None
    except Exception:
        logger.warning(
            "agent_host_capacity_history_prune_failed",
            exc_info=True,
            extra={"event": "agent_host_capacity_history_prune_failed"},
        )
        return None
