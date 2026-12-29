"""Per-attempt thread-stats rollups: reuse a cached one, advance a stale one.

A rollup is one attempt's tool, timing and runtime-reported token facts, cached
against the attempt's newest event sequence. Each row also keeps the
reduction's state (:mod:`cloud_agent.domain.attempt_rollup_state`), stamped with
the sequence it reached: a stale attempt resumes from it and reads only the
events after it, or is reduced from its first event when the state is unusable.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from cloud_agent.domain.attempt_rollup_state import RollupRebuildRequired
from cloud_agent.domain.thread_stats import (
    ATTEMPT_ROLLUP_VERSION,
    AttemptStatsAccumulator,
    AttemptStatsRollup,
    attempt_rollup_from_payload,
    attempt_rollup_payload,
)
from cloud_agent.logging_utils import get_logger
from cloud_agent.storage._sql.ledger import USAGE_EVENT_PAYLOAD_SQL
from cloud_agent.storage._sql.rows import load_json
from cloud_agent_shared.step_usage import stored_step_usage

logger = get_logger(__name__)

THREAD_STATS_EVENT_PAGE_SIZE = 1_000

#: How many events a state must spare a later read before it is written. The
#: state keeps a fingerprint of every model call it folded, so it is written once
#: per this many events rather than on every read, and short attempts store none.
STATE_REWRITE_EVENTS = 256

#: The stored state, for a stale attempt only: ``rollup`` is the cache row and
#: ``latest`` the attempt's newest event.
STALE_STATE_SQL = (
    "CASE WHEN rollup.event_seq IS DISTINCT FROM latest.event_seq THEN rollup.state END AS state"
)

#: One job's attempts, each with its newest event, its cached rollup and, when
#: that is stale, the state to resume it from.
_JOB_ROLLUPS_SQL = f"""
    /* job_usage_rollups */
    SELECT a.job_id,
           a.id AS attempt_id,
           latest.event_seq,
           rollup.event_seq AS rollup_event_seq,
           rollup.reducer_version,
           rollup.rollup,
           {STALE_STATE_SQL}
    FROM agent_attempts a
    LEFT JOIN LATERAL (
        SELECT e.seq AS event_seq
        FROM agent_job_events e
        WHERE e.attempt_id = a.id
        ORDER BY e.seq DESC
        LIMIT 1
    ) latest ON TRUE
    LEFT JOIN agent_attempt_thread_stats rollup ON rollup.attempt_id = a.id
    WHERE a.job_id = $1
    ORDER BY a.id
"""


def stored_step_sql(job_id: str) -> str:
    """The raw line that may hold OpenCode's or Kilo's usage, for :func:`usage_event`.

    Chats from before the host counted it hold it so. ``job_id`` names no column of the
    event, so the runtime is looked up once and no other agent's raw records are read.
    """
    return f"""CASE WHEN e.event_type = 'raw'
                 AND (SELECT j.runtime IN ('opencode', 'kilo')
                      FROM agent_jobs j WHERE j.id = {job_id})
                 AND e.payload->>'text' LIKE '%"step-finish"%'
                THEN e.payload->>'text' END"""


def usage_event(row: Mapping[str, Any]) -> dict[str, Any]:
    """The event of ``row`` as the usage reducer reads it, a stored step as its usage."""
    step = stored_step_usage(row["step_line"]) if row["step_line"] else None
    return {
        "job_id": row["job_id"],
        "attempt_id": row["attempt_id"],
        "seq": row["seq"],
        "event_type": row["event_type"] if step is None else "usage",
        "created_at": row["created_at"],
        "payload": load_json(row["payload"]) if step is None else step,
    }


_STALE_EVENTS_SQL = f"""
    /* thread_stats_stale_events */
    SELECT e.job_id,
           e.attempt_id,
           e.seq,
           e.event_type,
           e.created_at,
           {USAGE_EVENT_PAYLOAD_SQL} AS payload,
           {stored_step_sql("(SELECT job_id FROM agent_attempts WHERE id = $1)")} AS step_line
    FROM agent_job_events e
    WHERE e.attempt_id = $1
      AND e.seq >= COALESCE($2::integer, -2147483648)
      AND ($2::integer IS NULL OR e.seq > $2)
      AND e.seq <= $3
    ORDER BY e.seq
    LIMIT $4
"""


@dataclass
class RefreshedRollups:
    """The stale attempts one read refreshed on its way, to store once it is over."""

    targets: list[dict[str, Any]] = field(default_factory=list)
    rollups: list[AttemptStatsRollup] = field(default_factory=list)

    def add(self, stale: list[dict[str, Any]], rollups: list[AttemptStatsRollup]) -> None:
        """Keep the ``stale`` attempts and, of ``rollups``, those that are theirs."""
        ids = {target["attempt_id"] for target in stale}
        self.targets.extend(stale)
        self.rollups.extend(rollup for rollup in rollups if rollup.attempt_id in ids)


def partition_attempt_rollups(
    rows: list[Any],
) -> tuple[list[AttemptStatsRollup], list[dict[str, Any]]]:
    """Separate reusable cache rows from attempts whose sequence changed.

    A stale attempt carries the state its row stored, to resume from.
    """
    cached: list[AttemptStatsRollup] = []
    stale: list[dict[str, Any]] = []
    for row in rows:
        attempt_id = row["attempt_id"]
        event_seq = row["event_seq"]
        if attempt_id is None or event_seq is None:
            continue
        target: dict[str, Any] = {
            "attempt_id": int(attempt_id),
            "job_id": str(row["job_id"]),
            "event_seq": int(event_seq),
            "resume": load_json(row["state"]),
        }
        rollup = _current_rollup(row, target)
        if rollup is None:
            stale.append(target)
        else:
            cached.append(rollup)
    return cached, stale


def _current_rollup(row: Any, target: dict[str, Any]) -> AttemptStatsRollup | None:
    """The row's rollup when it covers the attempt's newest event, by this reducer."""
    if (
        row["rollup_event_seq"] != target["event_seq"]
        or row["reducer_version"] != ATTEMPT_ROLLUP_VERSION
    ):
        return None
    payload = load_json(row["rollup"])
    if not isinstance(payload, Mapping):
        return None
    try:
        return attempt_rollup_from_payload(
            attempt_id=target["attempt_id"], job_id=target["job_id"], payload=payload
        )
    except (KeyError, TypeError, ValueError):
        return None


async def read_job_rollups(
    conn: Any, job_id: str
) -> tuple[list[AttemptStatsRollup], list[dict[str, Any]], list[AttemptStatsRollup]]:
    """One job's attempt rollups, read in the caller's transaction.

    Returns every attempt's rollup, then the stale attempts and the rollups
    advanced for them, which :func:`store_attempt_rollups` keeps. An attempt
    without events has no rollup: it reported nothing.
    """
    rows = await conn.fetch(_JOB_ROLLUPS_SQL, job_id)
    rollups, stale = partition_attempt_rollups(rows)
    refreshed = await refresh_attempt_rollups(conn, stale) if stale else []
    return [*rollups, *refreshed], stale, refreshed


async def refresh_attempt_rollups(
    conn: Any, stale: list[dict[str, Any]]
) -> list[AttemptStatsRollup]:
    """Advance stale attempts from fixed-sequence, bounded ordered pages.

    Each target is left holding the ``state`` that :func:`store_attempt_rollups`
    writes, or ``None`` to keep the stored one, and ``replace_state``: whether
    the stored state is replaced even by ``None``, because this refresh could
    not resume it to the end.
    """
    rollups: list[AttemptStatsRollup] = []
    for target in stale:
        accumulator, after_seq = await _resumed(conn, target)
        if accumulator is None:
            accumulator = AttemptStatsAccumulator(
                attempt_id=target["attempt_id"], job_id=target["job_id"]
            )
            await _reduce_pages(conn, accumulator, target, after_seq=None)
        rollups.append(accumulator.finish())
        target["state"] = (
            accumulator.state(event_seq=target["event_seq"])
            if target["event_seq"] - (after_seq or 0) >= STATE_REWRITE_EVENTS
            else None
        )
        # Kept, a state that failed would send every later read the same way:
        # resume, meet the same event, and reduce from the first event again.
        target["replace_state"] = after_seq is None and target["resume"] is not None
    return rollups


async def _resumed(
    conn: Any, target: dict[str, Any]
) -> tuple[AttemptStatsAccumulator | None, int | None]:
    """The stored reduction advanced through the target, with the sequence it resumed at.

    ``(None, None)`` when the attempt must be reduced from its first event.
    """
    resumed = _resume(target)
    if resumed is None:
        return None, None
    accumulator, after_seq = resumed
    try:
        await _reduce_pages(conn, accumulator, target, after_seq=after_seq)
    except RollupRebuildRequired as exc:
        _log_rebuild(target, cause=exc.cause, state_seq=after_seq)
        return None, None
    return accumulator, after_seq


def _resume(target: dict[str, Any]) -> tuple[AttemptStatsAccumulator, int] | None:
    """The stored reduction to continue, with the sequence it reached; ``None`` if unusable."""
    state = target["resume"]
    if state is None:
        return None
    if not isinstance(state, Mapping):
        _log_rebuild(target, cause="state_malformed")
        return None
    if state.get("reducer_version") != ATTEMPT_ROLLUP_VERSION:
        _log_rebuild(target, cause="state_reducer_version")
        return None
    try:
        accumulator, event_seq = AttemptStatsAccumulator.resume(
            attempt_id=target["attempt_id"], job_id=target["job_id"], state=state
        )
    except (KeyError, TypeError, ValueError):
        _log_rebuild(target, cause="state_malformed")
        return None
    if event_seq > target["event_seq"]:
        _log_rebuild(target, cause="state_ahead", state_seq=event_seq)
        return None
    return accumulator, event_seq


def _log_rebuild(target: dict[str, Any], *, cause: str, state_seq: int | None = None) -> None:
    """Note an attempt reduced from its first event although it had a stored state."""
    logger.debug(
        "agent_thread_stats_rollup_rebuilt",
        extra={
            "attempt_id": target["attempt_id"],
            "job_id": target["job_id"],
            "cause": cause,
            "state_seq": state_seq,
            "event_seq": target["event_seq"],
        },
    )


def _fold(accumulator: AttemptStatsAccumulator, events: list[Any]) -> None:
    accumulator.extend(usage_event(row) for row in events)


async def _reduce_pages(
    conn: Any,
    accumulator: AttemptStatsAccumulator,
    target: dict[str, Any],
    *,
    after_seq: int | None,
) -> None:
    """Fold the attempt's events after ``after_seq``, through its target sequence."""
    while True:
        events = await conn.fetch(
            _STALE_EVENTS_SQL,
            target["attempt_id"],
            after_seq,
            target["event_seq"],
            THREAD_STATS_EVENT_PAGE_SIZE,
        )
        if not events:
            break
        # On a thread: a long turn's pages would hold up every other request.
        await asyncio.to_thread(_fold, accumulator, events)
        page_end = int(events[-1]["seq"])
        if after_seq is not None and page_end <= after_seq:
            raise RuntimeError("thread stats event cursor did not advance")
        after_seq = page_end
        if len(events) < THREAD_STATS_EVENT_PAGE_SIZE or page_end >= target["event_seq"]:
            break


async def store_attempt_rollups(
    conn: Any,
    stale: list[dict[str, Any]],
    rollups: list[AttemptStatsRollup],
) -> None:
    """Persist refreshed attempts in one statement without regressing a newer cache.

    A row keeps its stored state unless the refresh left one to write or could
    not resume it to the end; then it is replaced, with ``NULL`` if need be.
    """
    targets = {target["attempt_id"]: target for target in stale}
    replaced = [
        rollup.attempt_id for rollup in rollups if targets[rollup.attempt_id].get("replace_state")
    ]
    records = [
        {
            "attempt_id": rollup.attempt_id,
            "event_seq": targets[rollup.attempt_id]["event_seq"],
            "reducer_version": ATTEMPT_ROLLUP_VERSION,
            "rollup": attempt_rollup_payload(rollup),
            "state": targets[rollup.attempt_id].get("state"),
        }
        for rollup in rollups
    ]
    await conn.execute(
        """
        /* thread_stats_store_rollups */
        INSERT INTO agent_attempt_thread_stats
            (attempt_id, event_seq, reducer_version, rollup, state)
        SELECT attempt_id, event_seq, reducer_version, rollup, state
        FROM jsonb_to_recordset($1::jsonb)
             AS refreshed(
                 attempt_id bigint,
                 event_seq integer,
                 reducer_version integer,
                 rollup jsonb,
                 state jsonb
             )
        -- One order for every read that stores the same attempts, or two of them deadlock.
        ORDER BY attempt_id
        ON CONFLICT (attempt_id) DO UPDATE
        SET event_seq = EXCLUDED.event_seq,
            reducer_version = EXCLUDED.reducer_version,
            rollup = EXCLUDED.rollup,
            state = CASE
                WHEN EXCLUDED.attempt_id = ANY($2::bigint[]) THEN EXCLUDED.state
                ELSE COALESCE(EXCLUDED.state, agent_attempt_thread_stats.state)
            END,
            updated_at = NOW()
        WHERE agent_attempt_thread_stats.event_seq <= EXCLUDED.event_seq
        """,
        json.dumps(records),
        replaced,
    )
