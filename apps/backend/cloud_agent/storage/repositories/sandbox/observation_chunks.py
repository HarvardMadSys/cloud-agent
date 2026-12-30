"""Reconciling a chunk of groups a beat observes in one fenced transaction.

Reconciled one at a time, each group took about fifteen round trips, so the
beat of a host running a few thousand groups outlasted the host's request
timeout. A chunk of any size, one included, takes a fixed number of statements:

1. every member of the chunk's groups, locked in thread order, then the groups
   that still are what the host reported, locked in id order: the storage
   lock order for several memberships and their groups;
2. each group's decisions, made on those locked rows;
3. each kind of write as one statement over the groups that make it.

The terminal census, the resource samples and the usage days each keep a
savepoint of their own, so none undoes another or the lifecycle
(:func:`_write_batch`).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import asyncpg

from cloud_agent.domain.sandbox_group import DELETED_GROUP_STATES
from cloud_agent.storage._sql.sandbox_observations import (
    ADOPT_CONTAINERS_SQL,
    DROP_RESTORE_POINTS_SQL,
    LOCK_CHUNK_GROUPS_SQL,
    LOCK_CHUNK_MEMBERS_SQL,
    MEMBERS_STOPPED_SQL,
    RECORD_RESOURCE_SAMPLES_SQL,
    RECORD_RUNNING_CONTAINERS_SQL,
    RECORD_TERMINAL_COUNTS_SQL,
    RECORD_USAGE_DAYS_SQL,
    REPORTED_CHUNK_MEMBERS_SQL,
    SUPERSEDE_CHECKPOINTS_SQL,
    members_move,
    only_lost_members,
    record_stopped_container,
    reported_members,
    running_deadline,
    stored_terminal_count,
)
from cloud_agent.storage._sql.sandbox_transitions import (
    CLEAR_RESOURCE_SAMPLE_SQL,
    STOP_LOST_ONLY_GROUP_SQL,
    STOP_ORPHANED_PROVISIONING_GROUP_SQL,
)
from cloud_agent.storage.repositories.sandbox._common import logger
from cloud_agent.usage.owner_usage import measured_interval, utc_day_shares
from cloud_agent_shared.sandbox_resources import parse_sandbox_resource_sample

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Mapping, Sequence

    from cloud_agent_shared.sandbox_resources import SandboxResourceSample

#: How many running groups one transaction reconciles. Enough that a beat's
#: round trips barely grow with its groups, few enough that a chunk holds its
#: locks for milliseconds.
RECONCILE_CHUNK_GROUPS = 128

#: What a batch fails with when one of its rows holds a value the database
#: refuses: a data exception (class 22, also what asyncpg raises for an
#: argument it cannot encode), a constraint violation (class 23), or a group's
#: usage share too large for a float. Any other error (a lost connection, a
#: cancelled statement, a lock not taken in time, a deadlock) is no row's
#: fault: it is raised, and fails the chunk.
_ROW_REFUSALS = (
    asyncpg.DataError,
    asyncpg.IntegrityConstraintViolationError,
    ArithmeticError,
)

#: The event one group's refused write is logged as, by kind.
_UNAVAILABLE = {
    "terminal": "sandbox_terminal_observation_unavailable",
    "resource": "sandbox_resource_snapshot_unavailable",
    "usage_day": "sandbox_usage_day_unavailable",
}


@dataclass(frozen=True)
class _Fenced:
    """One observation of the chunk whose group its fence admitted, and that group's rows.

    Fields only: every class in a repository package is read as a repository,
    and a method here would count as one of its public methods.
    """

    index: int
    observation: Mapping[str, Any]
    group: Mapping[str, Any]
    #: Every membership of the group, by thread.
    members: Mapping[str, Mapping[str, Any]]
    sandbox_id: str
    running: bool


async def reconcile_chunk(
    conn: asyncpg.Connection, host: str, observations: Sequence[Mapping[str, Any]]
) -> list[str | None]:
    """Reconcile ``observations`` of ``host``, each of its own group; each one's answer, in order.

    The caller holds ``conn`` in a transaction. An observation is answered with
    its group's state after it, or ``None`` when it changed no lifecycle.
    """
    sandbox_ids = [str(observation["sandbox_id"]) for observation in observations]
    if len(set(sandbox_ids)) != len(sandbox_ids):
        # One statement writes each kind for the whole chunk: a group listed
        # twice would have one of its rows applied, which one undefined.
        raise ValueError("a chunk lists each group once")
    locked: dict[str, dict[str, Any]] = {}
    for member in await conn.fetch(LOCK_CHUNK_MEMBERS_SQL, sandbox_ids):
        locked.setdefault(str(member["sandbox_id"]), {})[member["thread_id"]] = member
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
            locked.get(sandbox_id, {}),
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
        await _record_terminal_counts(conn, fenced)
        await _record_resource_samples(conn, fenced)
        await _write_reported_members(conn, fenced)
        await _leave_checkpoints(conn, fenced)
        await _record_lifecycles(conn, fenced, answers)
    return answers


def _admitted(observation: Mapping[str, Any], group: Mapping[str, Any]) -> bool:
    """Whether the locked group takes the observation.

    A different container, a group being deleted, and one only a checkpoint
    holds until its restore confirms are each turned away: a host's sample
    predates this transaction, and cannot resurrect what it fenced.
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


async def _write_batch[T](
    conn: asyncpg.Connection,
    kind: str,
    items: Sequence[T],
    write: Callable[[Sequence[T]], Awaitable[None]],
) -> None:
    """``write`` every group's item in one savepoint; refused for a row, each in its own.

    One group's bad row then costs only that group's measurement.
    """
    if len(items) > 1:
        try:
            async with conn.transaction():
                await write(items)
            return
        except _ROW_REFUSALS:
            logger.warning(
                "sandbox_observation_batch_retried",
                exc_info=True,
                extra={
                    "event": "sandbox_observation_batch_retried",
                    "kind": kind,
                    "rows": len(items),
                },
            )
    for item in items:
        try:
            async with conn.transaction():
                await write([item])
        except Exception:
            logger.warning(_UNAVAILABLE[kind], exc_info=True)


async def _record_terminal_counts(conn: asyncpg.Connection, fenced: Sequence[_Fenced]) -> None:
    """Stamp each group's terminal census: an administrator's stop needs it fresh."""

    async def write(counts: Sequence[tuple[str, int | None]]) -> None:
        await conn.execute(
            RECORD_TERMINAL_COUNTS_SQL, *(list(column) for column in zip(*counts, strict=True))
        )

    await _write_batch(
        conn,
        "terminal",
        [
            (item.sandbox_id, count)
            for item in fenced
            if (
                count := stored_terminal_count(item.running, item.observation.get("terminal_count"))
            )
            is not None
            or item.group["terminal_count"] is not None
            or item.group["terminal_count_observed_at"] is not None
        ],
        write,
    )


async def _record_resource_samples(conn: asyncpg.Connection, fenced: Sequence[_Fenced]) -> None:
    """Store each running container's new sample and its owner's usage; clear a stopped one's.

    A running container's sample the host could not take keeps the last one.
    """

    async def store(samples: Sequence[tuple[str, SandboxResourceSample]]) -> None:
        accepted = await conn.fetch(
            RECORD_RESOURCE_SAMPLES_SQL,
            [sandbox_id for sandbox_id, _ in samples],
            [json.dumps(sample.model_dump(mode="json")) for _, sample in samples],
            [sample.sample_age_ms / 1000.0 for _, sample in samples],
            [sample.sample_id for _, sample in samples],
        )
        by_group = dict(samples)
        await _record_usage_days(
            conn, [_usage_day_rows(row, by_group[str(row["id"])]) for row in accepted]
        )

    async def clear(sandbox_ids: Sequence[str]) -> None:
        await conn.execute(CLEAR_RESOURCE_SAMPLE_SQL, list(sandbox_ids))

    await _write_batch(
        conn,
        "resource",
        [
            (item.sandbox_id, sample)
            for item in fenced
            if item.running
            and (sample := parse_sandbox_resource_sample(item.observation.get("resource_usage")))
            is not None
        ],
        store,
    )
    await _write_batch(
        conn,
        "resource",
        [
            item.sandbox_id
            for item in fenced
            if not item.running
            and any(
                item.group[column] is not None
                for column in ("resource_snapshot", "resource_sampled_at", "resource_received_at")
            )
        ],
        clear,
    )


def _usage_day_rows(
    accepted: Mapping[str, Any], sample: SandboxResourceSample
) -> list[tuple[Any, ...]]:
    """What one stored sample adds to its owner's usage history, a row per UTC day.

    ``accepted`` is the stored sample's group (``id``), owner, time and the
    time of the sample it replaced. A sample without CPU or memory, or that
    covers no time, adds nothing.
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
    """Add each group's usage-day rows; losing a day's must not lose the sample."""

    async def write(groups: Sequence[Sequence[tuple[Any, ...]]]) -> None:
        rows = [row for group_rows in groups for row in group_rows]
        await conn.execute(
            RECORD_USAGE_DAYS_SQL, *(list(column) for column in zip(*rows, strict=True))
        )

    await _write_batch(conn, "usage_day", [rows for rows in per_group if rows], write)


async def _write_reported_members(conn: asyncpg.Connection, fenced: Sequence[_Fenced]) -> None:
    """Apply what the host reports of the members, where it moves them."""
    rows: list[tuple[Any, ...]] = []
    for item in fenced:
        members = item.observation.get("members") or []
        if members_move(item.members, members):
            rows.extend(
                (item.sandbox_id, thread, *values)
                for thread, values in reported_members(members).items()
            )
    if rows:
        await conn.execute(
            REPORTED_CHUNK_MEMBERS_SQL, *(list(column) for column in zip(*rows, strict=True))
        )


async def _leave_checkpoints(conn: asyncpg.Connection, fenced: Sequence[_Fenced]) -> None:
    """Drop every running group's restore point, and retire the checkpoint it may come back from.

    Whatever the group's lifecycle makes of the report: one with a stop
    requested stays ``stopping``, and its container runs all the same.

    A checkpoint of the group's current start fence is retired. A start normally
    advances the fence, and the older checkpoint then no longer matches it. This
    one began without a new fence, so only the beat shows it. The receipt a beat
    brings for the first time is recorded after this, and stays: the host may
    have taken it after it sampled the container.
    """
    restorable = [
        item.sandbox_id
        for item in fenced
        if item.running and item.group["restore_checkpoint_id"] is not None
    ]
    if restorable:
        await conn.execute(DROP_RESTORE_POINTS_SQL, restorable)
    superseded = [
        (item.sandbox_id, str(item.observation["checkpoint_id"]))
        for item in fenced
        if item.running
        and item.observation.get("checkpoint_start_seq") is not None
        and item.observation["checkpoint_start_seq"] == item.group["start_seq"]
    ]
    if superseded:
        await conn.execute(
            SUPERSEDE_CHECKPOINTS_SQL, *(list(column) for column in zip(*superseded, strict=True))
        )


async def _record_lifecycles(
    conn: asyncpg.Connection, fenced: Sequence[_Fenced], answers: list[str | None]
) -> None:
    """Decide each group's lifecycle on its locked rows and write it; put each answer in place."""
    running: list[tuple[str, str, float | None]] = []
    for item in fenced:
        group = item.group
        members = list(item.members.values())
        # A member turn or an operation the database holds open: no host sample
        # taken before this transaction re-arms a deadline under it.
        turn_running = any(member["turn_running"] for member in members)
        durable_activity = turn_running or int(group["active_operation_count"]) > 0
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
        if not item.running:
            if not turn_running:
                answers[item.index] = await record_stopped_container(
                    conn,
                    group,
                    checkpoint_start_seq=item.observation.get("checkpoint_start_seq"),
                    host_active=item.observation.get("activity_active") is True,
                )
            continue
        if not durable_activity and only_lost_members(members):
            # A stale sandbox-manager lease keeps nothing running.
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
            RECORD_RUNNING_CONTAINERS_SQL, *(list(column) for column in zip(*running, strict=True))
        )
