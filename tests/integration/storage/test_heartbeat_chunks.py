"""A beat's running groups, reconciled in chunks, end exactly as one at a time.

A beat reconciles its running groups a chunk at a time, each chunk in one
transaction. Two copies of one randomized population of groups, members and
listings, built from a fixed seed, take the same beat: one copy through the
path every beat took before, an unlocked read and then each group's own
fenced transaction, the other through chunks small enough that the listing
spans several. The answers and every column the reconcile can touch must
agree, timestamps to within the seconds between the two beats.

A chunk's census, samples and usage days are each one statement. One group's
row that the database or asyncpg refuses makes the chunk write that kind
again group by group: the other groups' measurements go in once, the refused
group's is dropped as the single reconcile drops it, and the lifecycle
commits. A writer holding one group's row makes the chunk give up within
50 ms and reconcile its groups one at a time, so only that group waits.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import random
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import asyncpg
import pytest
from tests.support.admin_sandboxes import seed
from tests.support.agent_jobs import create_job as _create_job
from tests.support.attempt_ledger import seed_attempt as _seed_attempt
from tests.support.db import waiting_on as _waiting_on
from tests.support.host_heartbeats import (
    HOST,
    hot as _hot,
    member as _member,
    observed as _observed,
)

from cloud_agent.storage._sql.sandbox_observations import (
    observation_changes_nothing,
    observed_groups,
)
from cloud_agent.storage.repositories.sandbox import observation_chunks

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

SEED = 20261203
GROUPS = 48
#: Small, so that the listing spans many chunks and their edges.
CHUNK = 5
#: How far apart the two copies' timestamps may be: the two beats run seconds apart.
CLOCK_SLACK = timedelta(seconds=5)

_GROUP_COLUMNS = (
    "state",
    "container_id",
    "archived_at",
    "idle_deadline",
    "stop_requested_at",
    "restore_checkpoint_id",
    "terminal_count",
    "terminal_count_observed_at",
    "resource_snapshot",
    "resource_sampled_at",
    "resource_received_at",
    "updated_at",
)
_MEMBER_COLUMNS = (
    "native_state",
    "context_status",
    "activation_generation",
    "process_generation",
    "residency_generation",
    "residency_status",
    "resident_state",
    "updated_at",
)


@dataclass(frozen=True)
class _MemberSpec:
    native_state: str
    context_status: str
    resident_state: str
    activation: int
    process: int
    residency: int
    hot: bool
    turn: bool


@dataclass(frozen=True)
class _GroupSpec:
    state: str
    deletion_state: str
    adopted: bool
    archived: bool
    #: Seconds from the population's base time; ``None`` for no deadline.
    deadline_in: float | None
    stop_requested: bool
    operations: int
    terminal_count: int | None
    #: ``None``, or the age in seconds of the stored sample (negative: in the future).
    sample_age: float | None
    members: tuple[_MemberSpec, ...]
    #: Whether a checkpoint backs the group (its ``restore_checkpoint_id``).
    checkpoint: bool = False


@dataclass(frozen=True)
class _ListingSpec:
    group: int
    running: bool
    own_thread: bool
    own_generation: bool
    own_container: bool
    activity_active: bool | None
    #: For an idle report: seconds relative to the stored deadline, or the
    #: remaining time itself when there is none; ``None`` reports no time.
    idle: float | None
    #: Each member's reported activation, process and residency generations and
    #: resident state, or ``None`` for one the host leaves out.
    reported: tuple[tuple[int, int, int, str] | None, ...]
    unknown_member: bool
    terminal_count: Any
    sample: str | None


@dataclass
class _Built:
    sandbox_id: str
    origin_thread: str
    threads: list[str] = field(default_factory=list)


def _population(rng: random.Random) -> tuple[list[_GroupSpec], list[_ListingSpec]]:
    groups: list[_GroupSpec] = []
    for _ in range(GROUPS):
        members = tuple(
            _MemberSpec(
                native_state=rng.choices(["ready", "lost"], [85, 15])[0],
                context_status=rng.choices(["live", "lost"], [90, 10])[0],
                resident_state=rng.choice(["live", "stopped", "starting", "restarting", "lost"]),
                activation=rng.randint(1, 2),
                process=rng.randint(1, 2),
                residency=rng.randint(1, 2),
                hot=rng.random() < 0.5,
                turn=rng.random() < 0.1,
            )
            for _ in range(rng.randint(1, 3))
        )
        groups.append(
            _GroupSpec(
                state=rng.choices(
                    [
                        "running",
                        "starting",
                        "stopped",
                        "provisioning",
                        "stopping",
                        "lost",
                        "stopped_dirty",
                    ],
                    [50, 6, 12, 8, 10, 7, 7],
                )[0],
                deletion_state=rng.choices(["none", "pending", "failed"], [90, 5, 5])[0],
                adopted=rng.random() < 0.85,
                archived=rng.random() < 0.1,
                deadline_in=rng.choices([None, -30.0, 30.0, 600.0], [30, 15, 15, 40])[0],
                stop_requested=rng.random() < 0.1,
                operations=1 if rng.random() < 0.1 else 0,
                terminal_count=rng.choice([None, None, 1]),
                sample_age=rng.choices([None, 60.0, -120.0], [40, 50, 10])[0],
                members=members,
            )
        )
    listing: list[_ListingSpec] = []
    order = list(range(GROUPS))
    rng.shuffle(order)
    # A few groups are listed a second time, later in the same beat.
    order += rng.sample(range(GROUPS), 4)
    for index in order:
        spec = groups[index]
        activity = rng.choices([True, False, None], [35, 45, 20])[0]
        listing.append(
            _ListingSpec(
                group=index,
                running=rng.random() < 0.85,
                own_thread=rng.random() < 0.92,
                own_generation=rng.random() < 0.92,
                own_container=rng.random() < 0.9,
                activity_active=activity,
                idle=None
                if rng.random() < 0.05
                else (
                    rng.choice([-5.0, -1.0, 1.0, 5.0])
                    if spec.deadline_in is not None
                    else rng.choice([10.0, 600.0])
                ),
                reported=tuple(
                    (
                        member.activation + rng.randint(0, 1),
                        member.process + rng.randint(0, 1),
                        max(0, member.residency + rng.randint(-1, 1)),
                        rng.choice(["live", "stopped", "starting", "restarting", "lost"]),
                    )
                    if rng.random() < 0.8
                    else None
                    for member in spec.members
                ),
                unknown_member=rng.random() < 0.1,
                terminal_count=rng.choices([None, 0, 2, -1, 5000, True], [30, 30, 25, 5, 5, 5])[0],
                sample=rng.choices([None, "new", "old", "invalid"], [25, 60, 5, 10])[0],
            )
        )
    for spec, entry in _edges():
        listing.append(replace(entry, group=len(groups)))
        groups.append(spec)
    return groups, listing


def _edges() -> list[tuple[_GroupSpec, _ListingSpec]]:
    """One group for each way the reconcile can decide, so that no seed leaves one out."""
    live = _MemberSpec("ready", "live", "live", 1, 1, 1, hot=True, turn=False)
    lost = _MemberSpec("lost", "live", "lost", 1, 1, 1, hot=False, turn=False)
    group = _GroupSpec(
        state="running",
        deletion_state="none",
        adopted=True,
        archived=False,
        deadline_in=600.0,
        stop_requested=False,
        operations=0,
        terminal_count=1,
        sample_age=60.0,
        members=(live,),
    )
    seen = _ListingSpec(
        group=-1,
        running=True,
        own_thread=True,
        own_generation=True,
        own_container=True,
        activity_active=False,
        idle=-1.0,
        reported=((1, 1, 1, "live"),),
        unknown_member=False,
        terminal_count=0,
        sample="new",
    )
    return [
        (group, seen),
        (replace(group, deletion_state="pending"), seen),
        (replace(group, deletion_state="failed"), seen),
        (replace(group, adopted=False), seen),
        (replace(group, archived=True), seen),
        (replace(group, stop_requested=True), seen),
        (replace(group, state="provisioning"), seen),
        (replace(group, state="provisioning", members=(replace(live, turn=True),)), seen),
        (replace(group, members=(lost, lost)), replace(seen, reported=(None, None))),
        (replace(group, members=(lost,), operations=1), replace(seen, reported=(None,))),
        (replace(group, state="stopped"), seen),
        (replace(group, state="stopping"), seen),
        (replace(group, state="lost"), seen),
        # Only a checkpoint holds a cold or restoring group; a running one sheds it.
        (replace(group, state="cold", checkpoint=True), seen),
        (replace(group, state="restoring", checkpoint=True), seen),
        (replace(group, checkpoint=True), seen),
        # Near due, every idle beat writes the deadline it reports.
        (replace(group, deadline_in=30.0), replace(seen, idle=1.0)),
        (replace(group, deadline_in=30.0), replace(seen, idle=-1.0)),
        # Far from due, a deadline within the drift stays.
        (group, replace(seen, idle=-5.0)),
        (group, replace(seen, idle=1.0)),
        (group, replace(seen, idle=None)),
        (group, replace(seen, activity_active=True)),
        (group, replace(seen, activity_active=None)),
        (replace(group, deadline_in=None), replace(seen, activity_active=None)),
        (group, replace(seen, reported=((1, 2, 1, "live"),))),
        (group, replace(seen, reported=((2, 1, 1, "stopped"),), unknown_member=True)),
        (replace(group, sample_age=-120.0), seen),
        (replace(group, sample_age=None), seen),
        (group, replace(seen, sample="old")),
        (group, replace(seen, sample="invalid")),
        (group, replace(seen, terminal_count=-1)),
        (replace(group, terminal_count=None), replace(seen, terminal_count=5000)),
        (replace(group, terminal_count=None), replace(seen, terminal_count=None)),
        (group, replace(seen, own_thread=False)),
        (group, replace(seen, own_generation=False)),
        (group, replace(seen, own_container=False)),
    ]


async def _materialize(
    db: Any, store: Storage, prefix: str, groups: list[_GroupSpec], base: datetime
) -> list[_Built]:
    """One copy of the population, every timestamp fixed from ``base``."""
    past = base - timedelta(days=1)
    built: list[_Built] = []
    for index, spec in enumerate(groups):
        sandbox_id = f"asbx_{prefix}_{index:03d}"
        backed = spec.state in {"cold", "restoring"}
        assert spec.checkpoint or not backed, "only a checkpoint holds a cold or restoring group"
        origin = await seed(
            db, store, sandbox_id, state="stopped" if backed else spec.state, host=HOST
        )
        if spec.checkpoint:
            await _checkpoint(db, sandbox_id, spec.state)
        sampled = None if spec.sample_age is None else base - timedelta(seconds=spec.sample_age)
        async with db.acquire() as conn:
            await conn.execute(
                """
                UPDATE agent_sandboxes SET
                    deletion_state = $2, container_id = $3, archived_at = $4,
                    idle_deadline = $5, stop_requested_at = $6, active_operation_count = $7,
                    terminal_count = $8, terminal_count_observed_at = $9,
                    resource_snapshot = $10::jsonb, resource_sampled_at = $11,
                    resource_received_at = $12, updated_at = $13
                WHERE id = $1
                """,
                sandbox_id,
                spec.deletion_state,
                f"container-{sandbox_id}" if spec.adopted else None,
                past if spec.archived else None,
                None if spec.deadline_in is None else base + timedelta(seconds=spec.deadline_in),
                past if spec.stop_requested else None,
                spec.operations,
                spec.terminal_count,
                None if spec.terminal_count is None else past,
                None if sampled is None else json.dumps({"sample_id": "old"}),
                sampled,
                None if sampled is None else past,
                past,
            )
        group = _Built(sandbox_id, origin["thread_id"])
        for slot, member in enumerate(spec.members):
            job = origin if slot == 0 else await _create_job(store)
            attempt = (await _seed_attempt(db, store, job=job))[1] if member.turn else None
            await _member(
                db,
                sandbox_id,
                job,
                slot=slot,
                native_state=member.native_state,
                context_status=member.context_status,
                resident_state=member.resident_state,
                activation_generation=member.activation,
                process_generation=member.process,
                residency_generation=member.residency,
                residency_status="hot" if member.hot else "none",
                residency_lease_expires_at=base + timedelta(hours=1) if member.hot else None,
                active_attempt_id=attempt,
            )
            group.threads.append(job["thread_id"])
        async with db.acquire() as conn:
            await conn.execute(
                "UPDATE agent_thread_sandbox_memberships SET updated_at = $2 WHERE sandbox_id = $1",
                sandbox_id,
                past,
            )
        built.append(group)
    return built


async def _checkpoint(db: Any, sandbox_id: str, state: str) -> None:
    """A checkpoint the group points at, as one it may be restored from, in ``state``."""
    checkpoint_id = hashlib.md5(sandbox_id.encode()).hexdigest()
    async with db.acquire() as conn:
        await conn.execute(
            """INSERT INTO agent_sandbox_checkpoints
               (id, sandbox_id, generation, host, container_id, base_image, runtime_id,
                object_key, sha256, size_bytes, new_layer_bytes, layer_count,
                format_version, captured_at, start_seq)
               VALUES ($1, $2, 1, $3, $4, 'ghcr.io/example/sandbox', 'claude-code',
                       'cloud-agent/sandbox/v2/checkpoint.oci.tar', $5, 4096, 2048, 3, 1,
                       NOW(), 0)""",
            checkpoint_id,
            sandbox_id,
            HOST,
            f"container-{sandbox_id}",
            "e" * 64,
        )
        await conn.execute(
            "UPDATE agent_sandboxes SET state = $2, restore_checkpoint_id = $3 WHERE id = $1",
            sandbox_id,
            state,
            checkpoint_id,
        )


def _listing(
    built: list[_Built], groups: list[_GroupSpec], listing: list[_ListingSpec], base: datetime
) -> list[dict[str, Any]]:
    """The beat's observations of one copy, idle times counted from now."""
    now = datetime.now(UTC)
    observations = []
    for number, entry in enumerate(listing):
        group, spec = built[entry.group], groups[entry.group]
        remaining = None
        if entry.idle is not None:
            if spec.deadline_in is None:
                remaining = entry.idle
            else:
                deadline = base + timedelta(seconds=spec.deadline_in)
                remaining = max(0.0, (deadline - now).total_seconds() + entry.idle)
        members = [
            {
                "thread_id": thread,
                "activation_generation": values[0],
                "process_generation": values[1],
                "residency_generation": values[2],
                "resident_state": values[3],
            }
            for thread, values in zip(group.threads, entry.reported, strict=True)
            if values is not None
        ]
        if entry.unknown_member:
            members.append({"thread_id": "athr_unknown", "resident_state": "live"})
        sample = {
            None: None,
            "new": {
                "sample_id": f"sample-{number}",
                "sample_age_ms": 250.0,
                "cpu_cores": 0.5,
                "cpu_window_seconds": 15.0,
                "memory_bytes": 1 << 30,
            },
            "old": {"sample_id": "old", "sample_age_ms": 250.0},
            "invalid": {"sample_id": ""},
        }[entry.sample]
        observation = {
            "thread_id": group.origin_thread if entry.own_thread else "athr_somebody_else",
            "sandbox_id": group.sandbox_id,
            "container_id": f"container-{group.sandbox_id}"
            if entry.own_container
            else f"container-other-{group.sandbox_id}",
            "sandbox_generation": 1 if entry.own_generation else 2,
            "running": entry.running,
            "activity_active": entry.activity_active,
            "idle_remaining_seconds": remaining,
            "members": members,
            "terminal_count": entry.terminal_count,
        }
        if sample is not None:
            observation["resource_usage"] = sample
        observations.append(observation)
    return observations


async def _one_at_a_time(
    db: Any, store: Storage, observations: list[dict[str, Any]]
) -> list[str | None]:
    """The beat as every beat ran before chunks: one unlocked read, then a group at a time."""
    async with db.acquire() as conn:
        groups, members = await observed_groups(conn, [o["sandbox_id"] for o in observations])
    answers: list[str | None] = []
    fenced: set[str] = set()
    for observation in observations:
        sandbox_id = observation["sandbox_id"]
        if sandbox_id not in fenced and observation_changes_nothing(
            observation,
            host=HOST,
            group=groups.get(sandbox_id),
            members=members.get(sandbox_id, {}),
        ):
            answers.append(None)
            continue
        fenced.add(sandbox_id)
        answers.append(
            await store.sandbox.reconcile_thread_sandbox_observation(host=HOST, **observation)
        )
    return answers


async def _stored(db: Any, built: list[_Built]) -> list[dict[str, Any]]:
    """What the reconcile can have touched, group by group, in population order."""
    stored = []
    async with db.acquire() as conn:
        for group in built:
            row = await conn.fetchrow(
                f"SELECT {', '.join(_GROUP_COLUMNS)} FROM agent_sandboxes WHERE id = $1",
                group.sandbox_id,
            )
            members = await conn.fetch(
                f"SELECT {', '.join(_MEMBER_COLUMNS)} FROM agent_thread_sandbox_memberships "
                "WHERE sandbox_id = $1 ORDER BY resident_slot_id",
                group.sandbox_id,
            )
            days = await conn.fetch(
                "SELECT day, measured_seconds, cpu_core_seconds, memory_byte_seconds "
                "FROM agent_sandbox_usage_days WHERE sandbox_id = $1 ORDER BY day",
                group.sandbox_id,
            )
            values = dict(row)
            # Each copy's container is named after its own group.
            if values["container_id"] is not None:
                values["container_id"] = values["container_id"].replace(group.sandbox_id, "<id>")
            if values["restore_checkpoint_id"] is not None:
                values["restore_checkpoint_id"] = "<checkpoint>"
            stored.append(
                {
                    "group": values,
                    "members": [dict(member) for member in members],
                    "days": [dict(day) for day in days],
                }
            )
    return stored


def _differences(path: str, one: Any, chunked: Any) -> list[str]:
    """Where two stored values disagree; timestamps and usage within the beats' gap."""
    if isinstance(one, dict) and isinstance(chunked, dict):
        if one.keys() != chunked.keys():
            return [f"{path}: {sorted(one)} != {sorted(chunked)}"]
        return [
            difference
            for key in one
            for difference in _differences(f"{path}.{key}", one[key], chunked[key])
        ]
    if isinstance(one, list) and isinstance(chunked, list):
        if len(one) != len(chunked):
            return [f"{path}: {len(one)} rows != {len(chunked)} rows"]
        return [
            difference
            for index, (left, right) in enumerate(zip(one, chunked, strict=True))
            for difference in _differences(f"{path}[{index}]", left, right)
        ]
    if isinstance(one, datetime) and isinstance(chunked, datetime):
        return [] if abs(one - chunked) <= CLOCK_SLACK else [f"{path}: {one} != {chunked}"]
    if isinstance(one, float) and isinstance(chunked, float):
        # Usage covers the time between samples, which moves with the beat.
        slack = CLOCK_SLACK.total_seconds() * max(1.0, abs(one) / 15.0)
        return [] if abs(one - chunked) <= slack else [f"{path}: {one} != {chunked}"]
    return [] if one == chunked else [f"{path}: {one!r} != {chunked!r}"]


def _first_running(observations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each running group's first sighting, in listing order: what a beat puts in its chunks."""
    seen: set[str] = set()
    firsts = []
    for observation in observations:
        if observation["running"] and observation["sandbox_id"] not in seen:
            firsts.append(observation)
        seen.add(observation["sandbox_id"])
    return firsts


async def test_chunks_store_what_one_group_at_a_time_stores(ledger_db, ledger_store, monkeypatch):
    groups, listing = _population(random.Random(SEED))
    base = datetime.now(UTC)
    one = await _materialize(ledger_db, ledger_store, "one", groups, base)
    chunked = await _materialize(ledger_db, ledger_store, "chunked", groups, base)

    answers_one = await _one_at_a_time(
        ledger_db, ledger_store, _listing(one, groups, listing, base)
    )
    monkeypatch.setattr(observation_chunks, "RECONCILE_CHUNK_GROUPS", CHUNK)
    answers_chunked = await ledger_store.sandbox.reconcile_thread_sandbox_observations(
        host=HOST, observations=_listing(chunked, groups, listing, base)
    )

    assert answers_chunked == answers_one
    differences = _differences(
        "groups", await _stored(ledger_db, one), await _stored(ledger_db, chunked)
    )
    assert differences == []
    # The population reaches what the reconcile decides between.
    assert {"running", "stopping", None} <= set(answers_one)
    assert sum(entry.running for entry in listing) > 2 * CHUNK


async def test_a_chunk_refuses_and_writes_exactly_what_each_fenced_reconcile_does(
    ledger_db, ledger_store
):
    """Past the unlocked read, which turns most refused observations away first.

    A group's fence can change between that read and the lock, so the chunk
    checks every fence again on its locked rows. Sent straight to the fence,
    each running group's first sighting must get the single reconcile's answer
    and leave its store.
    """
    groups, listing = _population(random.Random(SEED))
    base = datetime.now(UTC)
    one = await _materialize(ledger_db, ledger_store, "fenced_one", groups, base)
    chunked = await _materialize(ledger_db, ledger_store, "fenced_chunk", groups, base)

    answers_one = [
        await ledger_store.sandbox.reconcile_thread_sandbox_observation(host=HOST, **observation)
        for observation in _first_running(_listing(one, groups, listing, base))
    ]
    firsts = _first_running(_listing(chunked, groups, listing, base))
    answers_chunked: list[str | None] = []
    for start in range(0, len(firsts), CHUNK):
        answers_chunked += await ledger_store.sandbox._reconcile_running_chunk(
            host=HOST, observations=firsts[start : start + CHUNK]
        )

    assert answers_chunked == answers_one
    differences = _differences(
        "groups", await _stored(ledger_db, one), await _stored(ledger_db, chunked)
    )
    assert differences == []
    assert None in answers_one


async def test_a_running_group_listed_twice_is_written_again_after_its_chunk(
    ledger_db, ledger_store
):
    """A later sighting runs after the chunk holding the group's first one has committed."""
    job = await seed(ledger_db, ledger_store, "asbx_twice_running", host=HOST)
    await _member(ledger_db, "asbx_twice_running", job, **_hot())
    first = _observed(job, "asbx_twice_running", running=True, terminal_count=1)

    answers = await ledger_store.sandbox.reconcile_thread_sandbox_observations(
        host=HOST, observations=[first, {**first, "terminal_count": 3}]
    )

    assert answers == ["running", "running"]
    async with ledger_db.acquire() as conn:
        count = await conn.fetchval(
            "SELECT terminal_count FROM agent_sandboxes WHERE id = 'asbx_twice_running'"
        )
    assert count == 3


async def test_a_chunk_takes_one_running_sighting_of_each_group(ledger_db, ledger_store):
    """A stopped container's group keeps its own transaction, and a chunk lists a group once."""
    job = await seed(ledger_db, ledger_store, "asbx_chunk_rows", host=HOST)
    running = _observed(job, "asbx_chunk_rows", running=True)

    with pytest.raises(ValueError, match="running containers only"):
        await ledger_store.sandbox._reconcile_running_chunk(
            host=HOST, observations=[{**running, "running": False}]
        )
    with pytest.raises(ValueError, match="each group once"):
        await ledger_store.sandbox._reconcile_running_chunk(
            host=HOST, observations=[running, running]
        )


#: Where the sandbox repositories log, the chunk and the single reconcile alike.
_SANDBOX_LOGGER = "cloud_agent.storage.repositories.sandbox"


@dataclass(frozen=True)
class _Starting:
    """A starting group a beat reports running, and when its stored sample was taken."""

    sandbox_id: str
    job: dict[str, Any]
    sampled_at: datetime


async def _starting(db: Any, store: Storage, prefix: str, count: int = 4) -> list[_Starting]:
    """``count`` starting groups, each with one live member and a sample a minute old."""
    sampled_at = datetime.now(UTC) - timedelta(minutes=1)
    groups = []
    for index in range(count):
        sandbox_id = f"asbx_{prefix}_{index}"
        job = await seed(db, store, sandbox_id, state="starting", host=HOST)
        await _member(db, sandbox_id, job, **_hot())
        async with db.acquire() as conn:
            await conn.execute(
                """
                UPDATE agent_sandboxes
                SET resource_snapshot = '{"sample_id": "old"}'::jsonb,
                    resource_sampled_at = $2, resource_received_at = $2
                WHERE id = $1
                """,
                sandbox_id,
                sampled_at,
            )
        groups.append(_Starting(sandbox_id, job, sampled_at))
    return groups


def _running(group: _Starting, number: int, **sample: Any) -> dict[str, Any]:
    """The beat's sighting of ``group`` running: terminal count 2 and a new sample."""
    return _observed(
        group.job,
        group.sandbox_id,
        running=True,
        terminal_count=2,
        resource_usage={
            "sample_id": f"new-{number}",
            "sample_age_ms": 250.0,
            "cpu_cores": 0.5,
            "cpu_window_seconds": 15.0,
            "memory_bytes": 1 << 30,
            **sample,
        },
    )


async def _measured(db: Any, group: _Starting) -> dict[str, Any]:
    """What a beat stored for ``group``: its state, census, sample and usage days."""
    async with db.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT state, terminal_count, terminal_count_observed_at, "
            "resource_snapshot->>'sample_id' AS sample_id, resource_sampled_at "
            "FROM agent_sandboxes WHERE id = $1",
            group.sandbox_id,
        )
        days = await conn.fetch(
            "SELECT day, measured_seconds, cpu_core_seconds, memory_byte_seconds "
            "FROM agent_sandbox_usage_days WHERE sandbox_id = $1 ORDER BY day",
            group.sandbox_id,
        )
    return {**dict(row), "days": [dict(day) for day in days]}


def _assert_measured_once(
    group: _Starting, stored: dict[str, Any], number: int, *, terminal_count: int = 2
) -> None:
    """``group`` is running, stamped, and has its new sample's usage, counted once."""
    assert stored["state"] == "running"
    assert stored["terminal_count"] == terminal_count
    assert stored["terminal_count_observed_at"] is not None
    assert stored["sample_id"] == f"new-{number}"
    seconds = (stored["resource_sampled_at"] - group.sampled_at).total_seconds()
    assert 0 < seconds < 120
    days = stored["days"]
    assert sum(day["measured_seconds"] for day in days) == pytest.approx(seconds)
    assert sum(day["cpu_core_seconds"] for day in days) == pytest.approx(0.5 * seconds)
    assert sum(day["memory_byte_seconds"] for day in days) == pytest.approx((1 << 30) * seconds)


def _logged(caplog: pytest.LogCaptureFixture, message: str) -> list[logging.LogRecord]:
    return [record for record in caplog.records if record.getMessage() == message]


@pytest.mark.parametrize("refused_by", ["postgres", "asyncpg"])
async def test_a_refused_census_batch_stamps_every_group_one_at_a_time(
    ledger_db, ledger_store, caplog, monkeypatch, refused_by
):
    """No census row can be refused for what a host reports: each is a count of 0 to 4096.

    So the batch is made to refuse the third group's row, either in Postgres
    (it divides that count by zero) or in asyncpg (that count reaches it too
    large for an integer). Every group's census is then stamped by the single
    reconcile's writer, the third group's real count included.
    """
    groups = await _starting(ledger_db, ledger_store, f"census_{refused_by}")
    refused = groups[2]
    if refused_by == "postgres":
        dividing = observation_chunks.RECORD_TERMINAL_COUNTS_SQL.replace(
            "SET terminal_count = observed.terminal_count,",
            "SET terminal_count = observed.terminal_count"
            f" / (observed.id <> '{refused.sandbox_id}')::integer,",
        )
        assert dividing != observation_chunks.RECORD_TERMINAL_COUNTS_SQL
        monkeypatch.setattr(observation_chunks, "RECORD_TERMINAL_COUNTS_SQL", dividing)
    else:
        stored = observation_chunks.stored_terminal_count
        monkeypatch.setattr(
            observation_chunks,
            "stored_terminal_count",
            lambda running, count: 2**31 if count == 7 else stored(running, count),
        )
    observations = [_running(group, number) for number, group in enumerate(groups)]
    observations[2]["terminal_count"] = 7
    caplog.set_level(logging.WARNING, logger=_SANDBOX_LOGGER)

    answers = await ledger_store.sandbox.reconcile_thread_sandbox_observations(
        host=HOST, observations=observations
    )

    assert answers == ["running"] * 4
    for number, group in enumerate(groups):
        count = 7 if group is refused else 2
        _assert_measured_once(
            group, await _measured(ledger_db, group), number, terminal_count=count
        )
    [retried] = _logged(caplog, "sandbox_observation_batch_retried")
    assert (vars(retried)["kind"], vars(retried)["rows"]) == ("terminal", 4)
    assert _logged(caplog, "sandbox_terminal_observation_unavailable") == []


@pytest.mark.parametrize(
    ("refusal", "sample"),
    [
        # Postgres refuses a NUL in text, so the statement stores nothing.
        ("nul", {"sample_id": "new-1\x00"}),
        # Postgres stores every sample; this one's memory share then overflows
        # a float, after the statement, and its savepoint undoes all four.
        ("overflow", {"memory_bytes": 10**400}),
    ],
    ids=["nul", "overflow"],
)
async def test_a_refused_sample_batch_stores_every_other_groups_sample_and_usage_once(
    ledger_db, ledger_store, caplog, refusal, sample
):
    """The refused group keeps its last sample, as its single reconcile leaves it."""
    groups = await _starting(ledger_db, ledger_store, f"sample_{refusal}")
    refused = groups[1]
    observations = [
        _running(group, number, **(sample if group is refused else {}))
        for number, group in enumerate(groups)
    ]
    caplog.set_level(logging.WARNING, logger=_SANDBOX_LOGGER)

    answers = await ledger_store.sandbox.reconcile_thread_sandbox_observations(
        host=HOST, observations=observations
    )

    assert answers == ["running"] * 4
    for number, group in enumerate(groups):
        stored = await _measured(ledger_db, group)
        if group is not refused:
            _assert_measured_once(group, stored, number)
            continue
        assert stored["state"] == "running"
        assert stored["terminal_count"] == 2
        assert stored["sample_id"] == "old"
        assert stored["resource_sampled_at"] == group.sampled_at
        assert stored["days"] == []
    [retried] = _logged(caplog, "sandbox_observation_batch_retried")
    assert (vars(retried)["kind"], vars(retried)["rows"]) == ("resource", 4)
    assert len(_logged(caplog, "sandbox_resource_snapshot_unavailable")) == 1


async def test_a_refused_usage_day_batch_adds_every_other_groups_usage_once(
    ledger_db, ledger_store, caplog
):
    """The samples the batch before it stored stay, the refused group's too.

    The last group's days already hold nearly as much as a float can: adding
    its new share overflows, and Postgres refuses that row. A day either side
    of today is filled the same way, for a beat that straddles midnight.
    """
    groups = await _starting(ledger_db, ledger_store, "usage_day")
    refused = groups[3]
    today = datetime.now(UTC).date()
    full = [(today + timedelta(days=offset), 1.0, 1.0, 1.7e308) for offset in (-1, 0, 1)]
    async with ledger_db.acquire() as conn:
        await conn.executemany(
            "INSERT INTO agent_sandbox_usage_days (sandbox_id, user_id, day, "
            "measured_seconds, cpu_core_seconds, memory_byte_seconds) "
            "VALUES ($1, $2, $3, $4, $5, $6)",
            [(refused.sandbox_id, refused.job["user_id"], *day) for day in full],
        )
    observations = [
        _running(group, number, **({"memory_bytes": 10**306} if group is refused else {}))
        for number, group in enumerate(groups)
    ]
    caplog.set_level(logging.WARNING, logger=_SANDBOX_LOGGER)

    answers = await ledger_store.sandbox.reconcile_thread_sandbox_observations(
        host=HOST, observations=observations
    )

    assert answers == ["running"] * 4
    for number, group in enumerate(groups[:3]):
        _assert_measured_once(group, await _measured(ledger_db, group), number)
    stored = await _measured(ledger_db, refused)
    assert (stored["state"], stored["terminal_count"], stored["sample_id"]) == (
        "running",
        2,
        "new-3",
    )
    assert [tuple(day.values()) for day in stored["days"]] == full
    [retried] = _logged(caplog, "sandbox_observation_batch_retried")
    assert vars(retried)["kind"] == "usage_day"
    assert len(_logged(caplog, "sandbox_usage_day_unavailable")) == 1


async def _given_up_and_waiting(db: Any, caplog: pytest.LogCaptureFixture, holder: int) -> None:
    """Once the chunk has rolled back and a group's own reconcile waits on ``holder``."""
    async with asyncio.timeout(10):
        while not _logged(caplog, "sandbox_observation_chunk_contended"):
            await asyncio.sleep(0.01)
    await _waiting_on(db, holder)


@pytest.mark.parametrize("held", ["member", "group"])
async def test_a_chunk_that_cannot_take_a_lock_in_time_reconciles_its_groups_one_at_a_time(
    ledger_db, ledger_store, caplog, held
):
    """A writer holding one group's row holds up that group, not the chunk's others.

    The chunk waits 50 ms for the row and rolls back. Its groups are then
    reconciled one at a time, in order: the first three commit while the row
    is still held, and the last, whose row it is, once the writer lets go.
    """
    groups = await _starting(ledger_db, ledger_store, f"contended_{held}")
    contended = groups[-1]
    lock = {
        "member": (
            "SELECT 1 FROM agent_thread_sandbox_memberships WHERE thread_id = $1 FOR UPDATE",
            contended.job["thread_id"],
        ),
        "group": ("SELECT 1 FROM agent_sandboxes WHERE id = $1 FOR UPDATE", contended.sandbox_id),
    }[held]
    observations = [_running(group, number) for number, group in enumerate(groups)]
    caplog.set_level(logging.WARNING, logger=_SANDBOX_LOGGER)

    async with ledger_db.acquire() as holder:
        transaction = holder.transaction()
        await transaction.start()
        await holder.execute(*lock)
        beat = asyncio.create_task(
            ledger_store.sandbox.reconcile_thread_sandbox_observations(
                host=HOST, observations=observations
            )
        )
        try:
            await _given_up_and_waiting(ledger_db, caplog, holder.get_server_pid())
            while_held = [await _measured(ledger_db, group) for group in groups]
        finally:
            await transaction.rollback()
            answers = await asyncio.wait_for(beat, timeout=30)

    for number, group in enumerate(groups[:3]):
        _assert_measured_once(group, while_held[number], number)
    assert (while_held[3]["state"], while_held[3]["sample_id"]) == ("starting", "old")
    assert answers == ["running"] * 4
    _assert_measured_once(contended, await _measured(ledger_db, contended), 3)
    [contention] = _logged(caplog, "sandbox_observation_chunk_contended")
    assert vars(contention)["groups"] == 4
    assert isinstance(contention.exc_info[1], asyncpg.exceptions.LockNotAvailableError)
