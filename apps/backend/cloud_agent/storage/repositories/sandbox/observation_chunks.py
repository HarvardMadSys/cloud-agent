"""Reconciling a chunk of a beat's running groups in one fenced transaction.

A host lists every group it holds on every beat, and a running one changes
something every time: its terminal census is stamped and its resource sample
stored. Reconciled one at a time, each took about fifteen round trips and a
pool connection, so the beat of a host running a few thousand groups outlasted
the host's request timeout. A chunk takes the same locks and makes the same
decisions with a fixed number of statements:

1. every member of the chunk's groups, locked in thread order, then the groups
   that still are what the host reported, locked in id order: the storage
   lock order for several memberships and their groups;
2. each group's decisions, made on those locked rows as the single
   observation makes them, with the same helpers
   (:mod:`cloud_agent.storage._sql.sandbox_observations`);
3. each kind of write as one statement over the groups that make it, kinds in
   the order a single observation writes them.

The terminal census and the resource samples each keep a savepoint of their
own, so neither undoes the other or the lifecycle. A batch refused for what
one of its rows holds (:data:`_ROW_REFUSALS`) is written again group by group,
each group in its own savepoint, so one group's bad row costs only that
group's measurement, as it did before. Any other error, such as a lost
connection or a cancelled statement, is no row's fault: it is raised, and the
chunk's transaction with it. The rare lifecycle branches, an orphaned
provisioning group and a group of only lost members, send their single
statements.

The chunk waits at most 50 ms for any one lock (:data:`_BOUND_LOCK_WAITS_SQL`).
One it cannot take in time raises :class:`asyncpg.exceptions.LockNotAvailableError`,
and the caller reconciles the chunk's groups one at a time instead.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import asyncpg

from cloud_agent.domain.sandbox_group import DELETED_GROUP_STATES
from cloud_agent.storage._sql.sandbox_observations import (
    ADOPT_CONTAINERS_SQL,
    LOCK_CHUNK_GROUPS_SQL,
    LOCK_CHUNK_MEMBERS_SQL,
    MEMBERS_STOPPED_SQL,
    RECORD_RESOURCE_SAMPLES_SQL,
    RECORD_RUNNING_CONTAINERS_SQL,
    RECORD_TERMINAL_COUNTS_SQL,
    RECORD_USAGE_DAY_SQL,
    RECORD_USAGE_DAYS_SQL,
    REPORTED_CHUNK_MEMBERS_SQL,
    members_move,
    only_lost_members,
    reported_members,
    running_deadline,
    stored_terminal_count,
)
from cloud_agent.storage._sql.sandbox_transitions import (
    STOP_LOST_ONLY_GROUP_SQL,
    STOP_ORPHANED_PROVISIONING_GROUP_SQL,
)
from cloud_agent.storage.repositories.sandbox._common import logger
from cloud_agent.usage.owner_usage import measured_interval, utc_day_shares
from cloud_agent_shared.sandbox_resources import parse_sandbox_resource_sample

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Mapping, Sequence

    from cloud_agent_shared.sandbox_resources import SandboxResourceSample

    #: One group's terminal or resource write: ``(conn, *, sandbox_id, running, ...)``.
    MeasurementWrite = Callable[..., Awaitable[None]]

#: How many running groups one transaction reconciles. Enough that a beat's
#: round trips barely grow with its groups, few enough that a chunk holds its
#: locks for milliseconds, as one group's reconcile did.
RECONCILE_CHUNK_GROUPS = 128

#: The longest the chunk waits for any one lock, for the rest of its
#: transaction. A chunk holds up to 128 groups' rows, so a writer holding one
#: of them must not hold up the rest for longer. In a lock cycle, the chunk
#: gives up first: Postgres looks for one only once a transaction has waited
#: a second (``deadlock_timeout``), and a chunk runs for tens of milliseconds.
_BOUND_LOCK_WAITS_SQL = "SET LOCAL lock_timeout = '50ms'"

#: What a batch fails with when one of its rows holds a value the database
#: refuses: a data exception (class 22, also what asyncpg raises for an
#: argument it cannot encode, before it sends the statement), a constraint
#: violation (class 23), or a group's usage share too large for a float.
#: Written again group by group, only that group's write fails again. Any
#: other error (a lost connection, a cancelled statement, a lock not taken in
#: time, a deadlock) is no row's fault: it is raised, and fails the chunk.
_ROW_REFUSALS = (
    asyncpg.DataError,
    asyncpg.IntegrityConstraintViolationError,
    ArithmeticError,
)


@dataclass(frozen=True)
class _Fenced:
    """One observation of the chunk whose group its fence admitted, and that group's rows.

    Fields only: every class in a repository package is read as a repository,
    and a method here would count as one of its public methods.
    """

    index: int
    observation: Mapping[str, Any]
    group: Mapping[str, Any]
    locked: Sequence[Mapping[str, Any]]
    sandbox_id: str
    running: bool


async def reconcile_running_chunk(
    conn: asyncpg.Connection,
    host: str,
    observations: Sequence[Mapping[str, Any]],
    *,
    terminals: MeasurementWrite,
    resources: MeasurementWrite,
) -> list[str | None]:
    """Reconcile running ``observations`` of ``host``, each of its own group, in one transaction.

    The caller holds ``conn`` in a transaction. Each observation carries the
    arguments of a single observation's reconcile but the host, and its answer
    is that reconcile's, in order. ``terminals`` and ``resources`` write one
    group's terminal census and resource sample; they run, each in its own
    savepoint, for the groups of a batch refused for one of its rows. A lock
    not taken within 50 ms raises
    :class:`asyncpg.exceptions.LockNotAvailableError`, which leaves the
    caller's transaction to roll back.
    """
    if not all(observation["running"] for observation in observations):
        raise ValueError("a chunk reconciles running containers only")
    sandbox_ids = [str(observation["sandbox_id"]) for observation in observations]
    if len(set(sandbox_ids)) != len(sandbox_ids):
        # One statement writes each kind for the whole chunk: a group listed
        # twice would have one of its rows applied, which one undefined.
        raise ValueError("a chunk lists each group once")
    await conn.execute(_BOUND_LOCK_WAITS_SQL)
    locked: dict[str, list[Any]] = {}
    for member in await conn.fetch(LOCK_CHUNK_MEMBERS_SQL, sandbox_ids):
        locked.setdefault(str(member["sandbox_id"]), []).append(member)
    groups = {
        str(group["id"]): group
        for group in await conn.fetch(
            LOCK_CHUNK_GROUPS_SQL,
            sandbox_ids,
            [str(observation["thread_id"]) for observation in observations],
            [int(observation["sandbox_generation"]) for observation in observations],
            host,
        )
    }
    answers: list[str | None] = [None] * len(observations)
    fenced = [
        _Fenced(
            index,
            observation,
            group,
            locked.get(sandbox_id, []),
            sandbox_id,
            bool(observation["running"]),
        )
        for index, (observation, sandbox_id) in enumerate(
            zip(observations, sandbox_ids, strict=True)
        )
        if (group := groups.get(sandbox_id)) is not None and _admitted(observation, group)
    ]
    if fenced:
        await _adopt_containers(conn, fenced)
        await _record_terminal_counts(conn, fenced, terminals)
        await _record_resource_samples(conn, fenced, resources)
        await _write_reported_members(conn, fenced)
        await _record_lifecycles(conn, fenced, answers)
    return answers


def _admitted(observation: Mapping[str, Any], group: Mapping[str, Any]) -> bool:
    """Whether the locked group takes the observation, as the single reconcile decides.

    A different container, a group being deleted, and one only a checkpoint
    holds until its restore confirms are each turned away.
    """
    return (
        group["container_id"] in {None, observation["container_id"]}
        and group["deletion_state"] not in DELETED_GROUP_STATES
        and group["state"] not in {"cold", "restoring"}
    )


async def _adopt_containers(conn: asyncpg.Connection, fenced: Sequence[_Fenced]) -> None:
    """Adopt the observed container where a group records none; unarchive a running one."""
    adopting = [
        item
        for item in fenced
        if item.group["container_id"] is None
        or (item.running and item.group["archived_at"] is not None)
    ]
    if adopting:
        await conn.execute(
            ADOPT_CONTAINERS_SQL,
            [item.sandbox_id for item in adopting],
            [str(item.observation["container_id"]) for item in adopting],
            [item.running for item in adopting],
        )


async def _record_terminal_counts(
    conn: asyncpg.Connection, fenced: Sequence[_Fenced], terminals: MeasurementWrite
) -> None:
    """Stamp each group's terminal census, in a savepoint, where a single reconcile would."""
    writing = [
        (item, count)
        for item in fenced
        if (count := stored_terminal_count(item.running, item.observation.get("terminal_count")))
        is not None
        or item.group["terminal_count"] is not None
        or item.group["terminal_count_observed_at"] is not None
    ]
    if not writing:
        return
    try:
        async with conn.transaction():
            await conn.execute(
                RECORD_TERMINAL_COUNTS_SQL,
                [item.sandbox_id for item, _ in writing],
                [count for _, count in writing],
            )
        return
    except _ROW_REFUSALS:
        _batch_retried("terminal", len(writing))
    for item, _ in writing:
        try:
            async with conn.transaction():
                await terminals(
                    conn,
                    sandbox_id=item.sandbox_id,
                    running=item.running,
                    terminal_count=item.observation.get("terminal_count"),
                )
        except Exception:
            logger.warning("sandbox_terminal_observation_unavailable", exc_info=True)


async def _record_resource_samples(
    conn: asyncpg.Connection, fenced: Sequence[_Fenced], resources: MeasurementWrite
) -> None:
    """Store each running container's new resource sample, and its owner's usage, in a savepoint.

    A running container's sample the host could not take keeps the last one.
    """
    samples = [
        (item, sample)
        for item in fenced
        if item.running
        and (sample := parse_sandbox_resource_sample(item.observation.get("resource_usage")))
        is not None
    ]
    if not samples:
        return
    try:
        async with conn.transaction():
            accepted = await conn.fetch(
                RECORD_RESOURCE_SAMPLES_SQL,
                [item.sandbox_id for item, _ in samples],
                [json.dumps(sample.model_dump(mode="json")) for _, sample in samples],
                [sample.sample_age_ms / 1000.0 for _, sample in samples],
                [sample.sample_id for _, sample in samples],
            )
            by_group = {item.sandbox_id: sample for item, sample in samples}
            await _record_usage_days(
                conn, [usage_day_rows(row, by_group[str(row["id"])]) for row in accepted]
            )
        return
    except _ROW_REFUSALS:
        _batch_retried("resource", len(samples))
    for item, _ in samples:
        try:
            async with conn.transaction():
                await resources(
                    conn,
                    sandbox_id=item.sandbox_id,
                    running=item.running,
                    resource_usage=item.observation.get("resource_usage"),
                )
        except Exception:
            logger.warning("sandbox_resource_snapshot_unavailable", exc_info=True)


def usage_day_rows(
    accepted: Mapping[str, Any], sample: SandboxResourceSample
) -> list[tuple[Any, ...]]:
    """What one stored sample adds to its owner's usage history, a row per UTC day.

    ``accepted`` is the stored sample's group (``id``), owner, time and the
    time of the sample it replaced. The time a sample stands for can begin
    before midnight, so each UTC day it covers gets its own share, earliest
    day first. A sample without CPU or memory, or that covers no time, adds
    nothing.
    """
    if sample.cpu_cores is None or sample.memory_bytes is None:
        return []
    seconds = measured_interval(
        sampled_at=accepted["resource_sampled_at"],
        previous_sampled_at=accepted["previous_sampled_at"],
        cpu_window_seconds=sample.cpu_window_seconds,
    )
    if seconds <= 0:
        return []
    return [
        (
            str(accepted["id"]),
            accepted["user_id"],
            day,
            share,
            sample.cpu_cores * share,
            float(sample.memory_bytes) * share,
        )
        for day, share in utc_day_shares(ended_at=accepted["resource_sampled_at"], seconds=seconds)
    ]


async def _record_usage_days(
    conn: asyncpg.Connection, per_group: Sequence[Sequence[tuple[Any, ...]]]
) -> None:
    """Add each group's usage-day rows, in a savepoint of their own.

    The owner's history is optional: losing a day's addition must not lose
    the sample the admin inventory shows.
    """
    rows = [row for group_rows in per_group for row in group_rows]
    if not rows:
        return
    try:
        async with conn.transaction():
            await conn.execute(
                RECORD_USAGE_DAYS_SQL, *(list(column) for column in zip(*rows, strict=True))
            )
        return
    except _ROW_REFUSALS:
        _batch_retried("usage_day", len(rows))
    for group_rows in per_group:
        if not group_rows:
            continue
        try:
            async with conn.transaction():
                for row in group_rows:
                    await conn.execute(RECORD_USAGE_DAY_SQL, *row)
        except Exception:
            logger.warning("sandbox_usage_day_unavailable", exc_info=True)


async def _write_reported_members(conn: asyncpg.Connection, fenced: Sequence[_Fenced]) -> None:
    """Apply what the host reports of the members, in one statement, where it moves them."""
    rows: list[tuple[Any, ...]] = []
    for item in fenced:
        members = item.observation.get("members") or []
        reported = reported_members(members)
        if reported and members_move(item.locked, members):
            rows.extend((item.sandbox_id, thread, *values) for thread, values in reported.items())
    if rows:
        await conn.execute(
            REPORTED_CHUNK_MEMBERS_SQL, *(list(column) for column in zip(*rows, strict=True))
        )


async def _record_lifecycles(
    conn: asyncpg.Connection, fenced: Sequence[_Fenced], answers: list[str | None]
) -> None:
    """Decide each group's lifecycle on its locked rows and write it; put each answer in place."""
    running: list[tuple[str, str, float | None]] = []
    for item in fenced:
        group = item.group
        # A member turn, an operation or a capture the database holds open:
        # no host sample taken before this transaction re-arms a deadline under it.
        durable_activity = (
            any(member["turn_running"] for member in item.locked)
            or int(group["active_operation_count"]) > 0
        )
        if group["state"] == "provisioning" and not durable_activity:
            # Docker reports the exact container of an abandoned provisioning:
            # an orphan to stop, not a fresh group to adopt.
            recovered = await conn.fetchval(
                STOP_ORPHANED_PROVISIONING_GROUP_SQL, item.sandbox_id, item.running
            )
            if recovered == "stopped":
                await conn.execute(MEMBERS_STOPPED_SQL, item.sandbox_id)
            answers[item.index] = None if recovered is None else str(recovered)
            continue
        if item.running and not durable_activity and only_lost_members(item.locked):
            # Every member lost: a stale sandbox-manager lease keeps nothing running.
            row = await conn.fetchrow(STOP_LOST_ONLY_GROUP_SQL, item.sandbox_id)
            answers[item.index] = str(group["state"] if row is None else row["state"])
            continue
        if group["stop_requested_at"] is not None:
            # An administrator's stop stays requested; the host retries its idle check.
            answers[item.index] = "stopping"
            continue
        deadline, remaining = running_deadline(
            activity_active=item.observation.get("activity_active"),
            idle_remaining_seconds=item.observation.get("idle_remaining_seconds"),
            durable_activity=durable_activity,
        )
        running.append((item.sandbox_id, deadline, remaining))
        answers[item.index] = "running"
    if running:
        await conn.execute(
            RECORD_RUNNING_CONTAINERS_SQL,
            [sandbox_id for sandbox_id, _, _ in running],
            [deadline for _, deadline, _ in running],
            [remaining for _, _, remaining in running],
        )


def _batch_retried(kind: str, rows: int) -> None:
    """Log a batch refused for one of its rows, which is now written again group by group."""
    logger.warning(
        "sandbox_observation_batch_retried",
        exc_info=True,
        extra={"event": "sandbox_observation_batch_retried", "kind": kind, "rows": rows},
    )


__all__ = ["RECONCILE_CHUNK_GROUPS", "reconcile_running_chunk", "usage_day_rows"]
