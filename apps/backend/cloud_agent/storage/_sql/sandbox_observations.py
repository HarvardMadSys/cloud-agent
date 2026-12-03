"""What a host heartbeat's census of its retained groups writes, and what it skips.

A host lists every retained group it holds on every beat, stopped ones until
their chats are deleted. One unlocked read takes every listed group with its
members (:func:`observed_groups`), and an observation that would change
nothing there (:func:`observation_changes_nothing`) takes no lock and writes
nothing. That is safe because the read is a snapshot taken after the host
sampled Docker: an observation found to change nothing is one the fenced
reconcile, run at that moment, would have left alone, and a stop or idle
deadline set after the read is the next beat's to observe, as one set after a
fenced transaction is.

The fenced reconcile of the rest takes its steps from here too, each written
only where it changes the row this transaction has locked. A beat that repeats
what is recorded creates no row version and fires no trigger, so a group's or a
member's ``updated_at`` marks its last change, not its last observation; the
host row keeps when the host last reported.

An idle container's beat reports its deadline as the time the host measured is
left of its idle timeout, counted from the moment the write runs. The host
measures on its own monotonic clock, so that deadline moves from beat to beat
only with the beat's latency. Written every time, it rewrote the row and, being
indexed, every index on it, on every beat. A beat that only moves it a little
while it is far from due leaves it (:data:`IDLE_DEADLINE_DRIFT_S`); near due,
every beat writes the deadline it reports (:data:`IDLE_DEADLINE_EXACT_S`).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.domain.host_pool import HEARTBEAT_INTERVAL_S
from cloud_agent.domain.sandbox_group import DELETED_GROUP_STATES, GroupState
from cloud_agent.logging_utils import get_logger
from cloud_agent_shared.sandbox_resources import parse_sandbox_resource_sample

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Mapping, Sequence

logger = get_logger(__name__)

#: Every listed group, one row per member (one with no member for a group
#: without any), with what deciding whether its observation changes anything
#: needs. ``$1`` is the listed sandbox ids.
_OBSERVED_GROUPS_SQL = """
SELECT g.id, g.origin_thread_id, g.host, g.generation, g.container_id, g.deletion_state,
       g.state, g.idle_deadline, g.stop_requested_at,
       (g.terminal_count IS NULL AND g.terminal_count_observed_at IS NULL
        AND g.resource_snapshot IS NULL AND g.resource_sampled_at IS NULL
        AND g.resource_received_at IS NULL) AS unmeasured,
       m.thread_id AS member_thread_id, m.native_state, m.context_status,
       m.activation_generation, m.process_generation, m.residency_generation,
       m.resident_state
FROM agent_sandboxes g
LEFT JOIN agent_thread_sandbox_memberships m ON m.sandbox_id = g.id
WHERE g.id = ANY($1::text[])
"""

#: Every member of group ``$1``, locked in thread order before its group, with
#: what the fenced reconcile decides on. Held to commit, the rows stay the
#: group's whole membership as they are now: another writer changes a member
#: only under its lock, a Fork adds one only under its source's, a reservation
#: only creates a new group, and no member ever changes group. The reconcile's
#: own writes change only members' process generations and resident states, so
#: whether a member turn runs, and whether every member is lost, is what a read
#: later in the transaction would find.
LOCK_GROUP_MEMBERS_SQL = """
SELECT thread_id, native_state, context_status, activation_generation,
       process_generation, residency_generation, resident_state,
       active_attempt_id IS NOT NULL AS turn_running
FROM agent_thread_sandbox_memberships
WHERE sandbox_id = $1
ORDER BY thread_id
FOR UPDATE
"""

#: The resident state a stopped group leaves its member in.
_STOPPED_RESIDENT_STATE = """CASE
    WHEN native_state = 'lost' OR context_status = 'lost' THEN 'lost'
    ELSE 'stopped'
END"""

#: Every member of stopped group ``$1`` to its stopped resident state, where
#: it is not already in it.
MEMBERS_STOPPED_SQL = f"""
UPDATE agent_thread_sandbox_memberships
SET resident_state = {_STOPPED_RESIDENT_STATE}, updated_at = NOW()
WHERE sandbox_id = $1 AND resident_state IS DISTINCT FROM {_STOPPED_RESIDENT_STATE}
"""

#: What a reported member makes of membership ``m``. A heartbeat may confirm an
#: equal or newer local process state, but cannot move a durable activation
#: fence backwards or overwrite a process belonging to a newer residency.
_REPORTED_PROCESS_GENERATION = """CASE
    WHEN m.native_state = 'lost' OR m.context_status = 'lost' THEN m.process_generation
    ELSE GREATEST(m.process_generation, reported.process_generation)
END"""
_REPORTED_RESIDENT_STATE = """CASE
    WHEN m.native_state = 'lost' OR m.context_status = 'lost' THEN 'lost'
    WHEN m.residency_generation <= reported.residency_generation
     AND m.process_generation <= reported.process_generation
     AND m.activation_generation <= reported.activation_generation
        THEN reported.resident_state
    ELSE m.resident_state
END"""

#: The members one observation of group ``$1`` reports, in one statement.
#: ``$2``..``$6`` are the thread ids, then their activation, process and
#: residency generations and resident states.
_REPORTED_MEMBERS_SQL = f"""
UPDATE agent_thread_sandbox_memberships m
SET process_generation = {_REPORTED_PROCESS_GENERATION},
    resident_state = {_REPORTED_RESIDENT_STATE},
    updated_at = NOW()
FROM unnest($2::text[], $3::bigint[], $4::bigint[], $5::bigint[], $6::text[])
    AS reported(thread_id, activation_generation, process_generation,
                residency_generation, resident_state)
WHERE m.thread_id = reported.thread_id AND m.sandbox_id = $1
  AND ({_REPORTED_PROCESS_GENERATION} IS DISTINCT FROM m.process_generation
       OR {_REPORTED_RESIDENT_STATE} IS DISTINCT FROM m.resident_state)
"""

#: How much earlier than the stored idle deadline the one an idle beat reports
#: may be, and leave it, while the stored one is far from due. Between beats the
#: reported deadline moves only with the beat's latency and the drift between
#: the host's clock and the database's, normally milliseconds. A deadline that
#: moves later is always written, so the stored one is never earlier than the
#: last one reported, and at most this much later.
IDLE_DEADLINE_DRIFT_S = 2.0

#: How near falling due a stored idle deadline is written exactly as reported
#: on every idle beat: two heartbeat intervals. The idle stop a beat answers is
#: then decided as when every beat wrote the deadline, and so is a stopped
#: container's report at the next beat, unless the gap to that beat exceeds this
#: window less :data:`IDLE_DEADLINE_DRIFT_S`. Such a late beat accepts the
#: report at most the drift later, never earlier.
IDLE_DEADLINE_EXACT_S = 2 * HEARTBEAT_INTERVAL_S


def _reported_deadline_sql(remaining: str) -> str:
    """The idle deadline a beat reports: ``remaining`` seconds from the clock's one reading.

    ``beat.now`` is the statement's one reading of the clock.
    """
    return f"beat.now + make_interval(secs => {remaining})"


def idle_deadline_sql(stored: str, remaining: str) -> str:
    """What an idle beat leaves as deadline ``stored``, reporting ``remaining`` seconds left.

    The stored deadline stays while it is more than
    :data:`IDLE_DEADLINE_EXACT_S` from due and the reported one
    (:func:`_reported_deadline_sql`) is no later and at most
    :data:`IDLE_DEADLINE_DRIFT_S` earlier; otherwise the reported one is
    written.
    """
    reported = _reported_deadline_sql(remaining)
    return f"""CASE
    WHEN {stored} > beat.now + make_interval(secs => {IDLE_DEADLINE_EXACT_S})
     AND {reported} <= {stored}
     AND {reported} >= {stored} - make_interval(secs => {IDLE_DEADLINE_DRIFT_S})
    THEN {stored}
    ELSE {reported}
END"""


def recovery_deadline_sql(stored: str, timeout: str) -> str:
    """The deadline a container reconstructed without its monotonic clock keeps, or gets.

    One already armed stays; one that was cleared gets one bounded recovery
    window of the group's idle timeout, ``timeout``.
    """
    return f"COALESCE({stored}, beat.now + make_interval(secs => {timeout}))"


#: The idle deadline one observation reports, ``$2`` seconds left, and the one
#: its running write leaves.
_REPORTED_DEADLINE = _reported_deadline_sql("$2")
_IDLE_DEADLINE = idle_deadline_sql("idle_deadline", "$2")

#: One UTC day's share of a container's measured usage, added to its row.
RECORD_USAGE_DAY_SQL = """
INSERT INTO agent_sandbox_usage_days AS d (
    sandbox_id, user_id, day,
    measured_seconds, cpu_core_seconds, memory_byte_seconds
)
VALUES ($1, $2, $3, $4, $5, $6)
ON CONFLICT (sandbox_id, day) DO UPDATE SET
    measured_seconds = d.measured_seconds + EXCLUDED.measured_seconds,
    cpu_core_seconds = d.cpu_core_seconds + EXCLUDED.cpu_core_seconds,
    memory_byte_seconds = d.memory_byte_seconds + EXCLUDED.memory_byte_seconds,
    updated_at = NOW()
"""

_RESIDENT_STATES = frozenset({"stopped", "starting", "live", "restarting", "lost"})

_RESOURCE_COLUMNS = ("resource_snapshot", "resource_sampled_at", "resource_received_at")


async def observed_groups(
    conn: Any, sandbox_ids: Sequence[str]
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """Read every listed group, and each one's members by thread, in one statement."""
    groups: dict[str, Any] = {}
    members: dict[str, dict[str, Any]] = {}
    for row in await conn.fetch(_OBSERVED_GROUPS_SQL, sorted(set(sandbox_ids))):
        groups[row["id"]] = row
        if row["member_thread_id"] is not None:
            members.setdefault(row["id"], {})[row["member_thread_id"]] = row
    return groups, members


def reported_members(members: Sequence[Mapping[str, Any]]) -> dict[str, tuple[int, int, int, str]]:
    """The members an observation reports, by thread.

    Each is its activation, process and residency generations and its
    resident state. Only the first 128 entries count, and one with no thread
    or with a state no member can be in is ignored. A thread reported twice
    keeps its last report: one statement applies the members, and it would
    apply only one of two rows for the same membership, whichever it met
    first.
    """
    reported: dict[str, tuple[int, int, int, str]] = {}
    for member in members[:128]:
        thread_id = str(member.get("thread_id") or "")
        resident_state = str(member.get("resident_state") or "stopped")
        if not thread_id or resident_state not in _RESIDENT_STATES:
            continue
        reported[thread_id] = (
            int(member.get("activation_generation") or 0),
            int(member.get("process_generation") or 0),
            int(member.get("residency_generation") or 0),
            resident_state,
        )
    return reported


def stored_terminal_count(running: bool, terminal_count: int | None) -> int | None:
    """The terminal count an observation stores: a running container's, when valid."""
    count = terminal_count if running else None
    if count is not None and (
        isinstance(count, bool) or not isinstance(count, int) or not 0 <= count <= 4096
    ):
        return None
    return count


def _fence_refuses(observation: Mapping[str, Any], host: str, group: Mapping[str, Any]) -> bool:
    """Whether the fenced reconcile turns ``observation`` away before writing anything."""
    return (
        group["origin_thread_id"] != observation["thread_id"]
        or group["host"] != host
        or group["generation"] != observation["sandbox_generation"]
        or group["container_id"] not in {None, observation["container_id"]}
        # Being deleted, or held only by its checkpoint until a restore confirms.
        or group["deletion_state"] in DELETED_GROUP_STATES
        or group["state"] in {"cold", "restoring"}
    )


def _member_lost(member: Mapping[str, Any]) -> bool:
    """Whether membership ``member`` lost its native session or its context."""
    return bool(member["native_state"] == "lost" or member["context_status"] == "lost")


def _member_moves(member: Mapping[str, Any], reported: tuple[int, int, int, str]) -> bool:
    """Whether a reported member would change membership ``member``.

    Exactly when :data:`_REPORTED_MEMBERS_SQL` would write it. Every column
    read is ``NOT NULL``, so comparing here is comparing there.
    """
    if _member_lost(member):
        return bool(member["resident_state"] != "lost")
    activation, process, residency, resident_state = reported
    if process > member["process_generation"]:
        return True
    return (
        member["residency_generation"] <= residency
        and member["process_generation"] <= process
        and member["activation_generation"] <= activation
        and member["resident_state"] != resident_state
    )


def observation_changes_nothing(
    observation: Mapping[str, Any],
    *,
    host: str,
    group: Mapping[str, Any] | None,
    members: Mapping[str, Mapping[str, Any]],
) -> bool:
    """Whether reconciling ``observation`` against this group would write nothing.

    ``group`` and ``members`` are the listed group and its memberships as
    :func:`observed_groups` found them. Two kinds of observation qualify: one
    the fence refuses, and a stopped container the group already records. That
    is a group stopped, with no idle deadline, stop request or container
    measurement left, every member in the resident state a stop leaves it in,
    and nothing the host reports of a member that would move its process or
    its state. Every running container takes the fenced path: each refreshes
    its terminal census, may move its idle deadline, or both.
    """
    if group is None or _fence_refuses(observation, host, group):
        return True
    if (
        observation["running"]
        or group["container_id"] is None
        or not group["unmeasured"]
        or group["state"] != "stopped"
        or group["idle_deadline"] is not None
        or group["stop_requested_at"] is not None
    ):
        return False
    for member in members.values():
        if member["resident_state"] != ("lost" if _member_lost(member) else "stopped"):
            return False
    return not _members_move(members, observation.get("members") or [])


def _members_move(
    members: Mapping[str, Mapping[str, Any]], reported: Sequence[Mapping[str, Any]]
) -> bool:
    """Whether what a host reports of its members would change any of ``members``.

    ``members`` are a group's memberships by thread. A reported thread that is
    not among them changes nothing, as in :data:`_REPORTED_MEMBERS_SQL`.
    """
    return any(
        thread_id in members and _member_moves(members[thread_id], values)
        for thread_id, values in reported_members(reported).items()
    )


def members_move(
    locked: Sequence[Mapping[str, Any]], reported: Sequence[Mapping[str, Any]]
) -> bool:
    """Whether what a host reports of a group's members would change any of them.

    ``locked`` is every membership of the group as a transaction locked it
    (:data:`LOCK_GROUP_MEMBERS_SQL`, :data:`LOCK_CHUNK_MEMBERS_SQL`).
    """
    return _members_move({member["thread_id"]: member for member in locked}, reported)


def only_lost_members(members: Sequence[Mapping[str, Any]]) -> bool:
    """Whether a group has members and every one of them is lost.

    ``members`` are every membership of the group. A runner may have died after
    each of them became lost while its sandbox manager still holds a lease;
    such a group has nothing left to run and stops.
    """
    return bool(members) and all(_member_lost(member) for member in members)


async def write_observed_container(
    conn: Any, group: Mapping[str, Any], *, container_id: str, running: bool
) -> None:
    """Adopt the observed container where the group records none; unarchive a running one."""
    if group["container_id"] is not None and not (running and group["archived_at"] is not None):
        return
    await conn.execute(
        """
        UPDATE agent_sandboxes
        SET container_id = COALESCE(container_id, $2),
            archived_at = CASE WHEN $3 THEN NULL ELSE archived_at END,
            updated_at = NOW()
        WHERE id = $1
        """,
        group["id"],
        container_id,
        running,
    )


async def record_observed_measurements(
    conn: Any,
    group: Mapping[str, Any],
    *,
    running: bool,
    terminal_count: int | None,
    resource_usage: dict[str, Any] | None,
    terminals: Callable[..., Awaitable[None]],
    resources: Callable[..., Awaitable[None]],
) -> None:
    """Store a container's terminal census and resource sample, each in a savepoint.

    Terminal observations fence administrator stops independently of optional
    monitoring. Resource failures must not roll back a fresh terminal count,
    and neither savepoint can lose lifecycle progress. A count is stamped on
    every beat that carries one, since an administrator's stop needs it fresh;
    clearing what is already clear takes no savepoint. ``terminals`` and
    ``resources`` are the writes, given the connection and the observation.
    """
    if (
        stored_terminal_count(running, terminal_count) is not None
        or group["terminal_count"] is not None
        or group["terminal_count_observed_at"] is not None
    ):
        try:
            async with conn.transaction():
                await terminals(
                    conn, sandbox_id=group["id"], running=running, terminal_count=terminal_count
                )
        except Exception:
            logger.warning("sandbox_terminal_observation_unavailable", exc_info=True)
    # A running container's sample the host could not take keeps the last one.
    if (
        parse_sandbox_resource_sample(resource_usage) is not None
        if running
        else any(group[column] is not None for column in _RESOURCE_COLUMNS)
    ):
        try:
            async with conn.transaction():
                await resources(
                    conn, sandbox_id=group["id"], running=running, resource_usage=resource_usage
                )
        except Exception:
            logger.warning("sandbox_resource_snapshot_unavailable", exc_info=True)


async def write_reported_members(
    conn: Any,
    sandbox_id: str,
    members: Sequence[Mapping[str, Any]],
    locked: Sequence[Mapping[str, Any]],
) -> None:
    """Apply what the host reports of each member, in one statement, where it changes it.

    ``locked`` is every membership of the group as this transaction locked it
    (:data:`LOCK_GROUP_MEMBERS_SQL`), which nothing else can change before it
    commits. A report that would change none of them sends nothing.
    """
    reported = reported_members(members)
    if not reported or not members_move(locked, members):
        return
    activations, processes, residencies, states = zip(*reported.values(), strict=True)
    await conn.execute(
        _REPORTED_MEMBERS_SQL,
        sandbox_id,
        list(reported),
        list(activations),
        list(processes),
        list(residencies),
        list(states),
    )


def running_deadline(
    *, activity_active: bool | None, idle_remaining_seconds: float | None, durable_activity: bool
) -> tuple[str, float | None]:
    """How a running container's beat moves its idle deadline, and the remaining time it reports.

    ``clear`` while the host reports activity, or the database holds a member
    turn, an operation or a capture open (``durable_activity``), which no stale
    host sample may re-arm a deadline under; ``idle`` with the remaining
    seconds an idle beat reports (:func:`idle_deadline_sql`); ``recover`` for
    a container a sandbox manager reconstructed without its old monotonic
    clock (:func:`recovery_deadline_sql`), whose window is given once and not
    refreshed on every beat: once a real terminal or operation closes, the
    sandbox manager reports its concrete decreasing remainder as ``idle``;
    ``keep`` leaves the deadline as it is.
    """
    if activity_active is True or durable_activity:
        return "clear", None
    if activity_active is False and idle_remaining_seconds is not None:
        return "idle", idle_remaining_seconds
    if activity_active is None:
        return "recover", None
    return "keep", None


async def record_running_container(
    conn: Any,
    group: Mapping[str, Any],
    *,
    activity_active: bool | None,
    idle_remaining_seconds: float | None,
    durable_activity: bool,
) -> str:
    """Record that the group's container runs, idling out as its activity says.

    The deadline moves as :func:`running_deadline` decides. The answer is the
    group's state.
    """
    if group["stop_requested_at"] is not None:
        # A heartbeat is an observation of a still-running container, not
        # cancellation of an administrator's request. Keep admission closed and
        # retry the safe host-side idle check on every subsequent heartbeat.
        return "stopping"
    mode, deadline_arg = running_deadline(
        activity_active=activity_active,
        idle_remaining_seconds=idle_remaining_seconds,
        durable_activity=durable_activity,
    )
    deadline_sql = {
        "clear": "NULL",
        "idle": _IDLE_DEADLINE,
        "recover": recovery_deadline_sql("idle_deadline", "idle_timeout_seconds"),
        "keep": "idle_deadline",
    }[mode]
    # A running container has moved past any checkpoint of its last stop. Paths
    # that start it fence first; this catches one that did not. The condition
    # and the write read the clock once, so they agree on the deadline.
    row = await conn.fetchrow(
        f"""
        WITH beat AS MATERIALIZED (SELECT clock_timestamp() AS now)
        UPDATE agent_sandboxes
        SET state = {GroupState.RUNNING.sql}, idle_deadline = {deadline_sql},
            restore_checkpoint_id = NULL, updated_at = NOW()
        FROM beat
        WHERE id = $1
          AND (state <> {GroupState.RUNNING.sql}
               OR idle_deadline IS DISTINCT FROM {deadline_sql}
               OR restore_checkpoint_id IS NOT NULL)
        RETURNING state
        """,
        *((group["id"], deadline_arg) if deadline_arg is not None else (group["id"],)),
    )
    # Unwritten, the group is already running as reported.
    return "running" if row is None else str(row["state"])


async def record_stopped_container(conn: Any, group: Mapping[str, Any]) -> str | None:
    """Record that the group's container stopped, and every member with it.

    A repeated stopped observation may still repair stale member state, but it
    does not ask the host to perform another stop: the answer is the state a
    stop that this observation completed reached, else ``None``.
    """
    if (
        group["state"] == "stopped"
        and group["idle_deadline"] is None
        and group["stop_requested_at"] is None
    ):
        await conn.execute(MEMBERS_STOPPED_SQL, group["id"])
        return None
    row = await conn.fetchrow(
        f"""
        UPDATE agent_sandboxes
        SET state = {GroupState.STOPPED.sql}, idle_deadline = NULL,
            stop_requested_at = NULL, updated_at = NOW()
        WHERE id = $1 AND (
            state IN (
                {GroupState.STOPPED.sql}, {GroupState.STOPPING.sql},
                {GroupState.STOPPED_DIRTY.sql}, {GroupState.LOST.sql}
            )
            OR (state = {GroupState.RUNNING.sql} AND idle_deadline IS NOT NULL
                AND idle_deadline <= clock_timestamp())
        )
        RETURNING state
        """,
        group["id"],
    )
    if row is None:
        return None
    await conn.execute(MEMBERS_STOPPED_SQL, group["id"])
    return None if group["state"] == "stopped" else str(row["state"])


# -- a chunk of running groups ------------------------------------------------
#
# A beat's running groups are reconciled a chunk at a time, each chunk in one
# transaction (``repositories/sandbox/observation_chunks.py``). These are the
# per-group statements above over every group of a chunk, one row per group:
# the same conditions and the same values, with each group's arguments in
# arrays. A chunk lists a group once.

#: Every member of the chunk's groups ``$1``, locked in thread order, as the
#: storage lock order takes several memberships, before any group; each with
#: its group and what :data:`LOCK_GROUP_MEMBERS_SQL` returns.
LOCK_CHUNK_MEMBERS_SQL = """
SELECT sandbox_id, thread_id, native_state, context_status, activation_generation,
       process_generation, residency_generation, resident_state,
       active_attempt_id IS NOT NULL AS turn_running
FROM agent_thread_sandbox_memberships
WHERE sandbox_id = ANY($1::text[])
ORDER BY thread_id
FOR UPDATE
"""

#: The chunk's groups that still are what host ``$4`` reported, locked in id
#: order: each listed group ``$1`` with its origin ``$2`` and generation ``$3``,
#: the fence the single observation's lock reads.
LOCK_CHUNK_GROUPS_SQL = """
SELECT g.*
FROM agent_sandboxes g
JOIN unnest($1::text[], $2::text[], $3::bigint[]) AS observed(id, origin_thread_id, generation)
  ON observed.id = g.id
 AND observed.origin_thread_id = g.origin_thread_id
 AND observed.generation = g.generation
WHERE g.host = $4
ORDER BY g.id
FOR UPDATE OF g
"""

#: :func:`write_observed_container` over groups ``$1``, their observed
#: containers ``$2`` and whether each runs, ``$3``.
ADOPT_CONTAINERS_SQL = """
UPDATE agent_sandboxes AS g
SET container_id = COALESCE(g.container_id, observed.container_id),
    archived_at = CASE WHEN observed.running THEN NULL ELSE g.archived_at END,
    updated_at = NOW()
FROM unnest($1::text[], $2::text[], $3::boolean[]) AS observed(id, container_id, running)
WHERE g.id = observed.id
"""

#: The terminal census of groups ``$1``, each with the count it stores, ``$2``.
RECORD_TERMINAL_COUNTS_SQL = """
UPDATE agent_sandboxes AS g
SET terminal_count = observed.terminal_count,
    terminal_count_observed_at = CASE
        WHEN observed.terminal_count IS NULL THEN NULL ELSE NOW()
    END
FROM unnest($1::text[], $2::integer[]) AS observed(id, terminal_count)
WHERE g.id = observed.id
"""

#: The resource sample of groups ``$1``: each sample's JSON ``$2``, its age in
#: seconds ``$3`` and its id ``$4``. Only a new, later sample is stored; each
#: stored one comes back with the time of the sample it replaced.
RECORD_RESOURCE_SAMPLES_SQL = """
WITH sample AS (
    SELECT * FROM unnest($1::text[], $2::text[], $3::float8[], $4::text[])
        AS sample(id, snapshot, age_s, sample_id)
), previous AS (
    SELECT g.id, g.resource_sampled_at FROM agent_sandboxes g JOIN sample ON sample.id = g.id
)
UPDATE agent_sandboxes AS g
SET resource_snapshot = sample.snapshot::jsonb,
    resource_sampled_at = NOW() - make_interval(secs => sample.age_s),
    resource_received_at = NOW()
FROM sample JOIN previous ON previous.id = sample.id
WHERE g.id = sample.id
  AND g.resource_snapshot->>'sample_id' IS DISTINCT FROM sample.sample_id
  AND (g.resource_sampled_at IS NULL
       OR g.resource_sampled_at < NOW() - make_interval(secs => sample.age_s))
RETURNING g.id, g.user_id, g.resource_sampled_at,
          previous.resource_sampled_at AS previous_sampled_at
"""

#: :data:`RECORD_USAGE_DAY_SQL` over several rows, at most one per group and day.
RECORD_USAGE_DAYS_SQL = """
INSERT INTO agent_sandbox_usage_days AS d (
    sandbox_id, user_id, day,
    measured_seconds, cpu_core_seconds, memory_byte_seconds
)
SELECT * FROM unnest($1::text[], $2::text[], $3::date[], $4::float8[], $5::float8[], $6::float8[])
ON CONFLICT (sandbox_id, day) DO UPDATE SET
    measured_seconds = d.measured_seconds + EXCLUDED.measured_seconds,
    cpu_core_seconds = d.cpu_core_seconds + EXCLUDED.cpu_core_seconds,
    memory_byte_seconds = d.memory_byte_seconds + EXCLUDED.memory_byte_seconds,
    updated_at = NOW()
"""

#: :data:`_REPORTED_MEMBERS_SQL` over several groups: ``$1`` is each reported
#: member's group, then its thread, generations and resident state.
REPORTED_CHUNK_MEMBERS_SQL = f"""
UPDATE agent_thread_sandbox_memberships m
SET process_generation = {_REPORTED_PROCESS_GENERATION},
    resident_state = {_REPORTED_RESIDENT_STATE},
    updated_at = NOW()
FROM unnest($1::text[], $2::text[], $3::bigint[], $4::bigint[], $5::bigint[], $6::text[])
    AS reported(sandbox_id, thread_id, activation_generation, process_generation,
                residency_generation, resident_state)
WHERE m.thread_id = reported.thread_id AND m.sandbox_id = reported.sandbox_id
  AND ({_REPORTED_PROCESS_GENERATION} IS DISTINCT FROM m.process_generation
       OR {_REPORTED_RESIDENT_STATE} IS DISTINCT FROM m.resident_state)
"""

#: The deadline :func:`record_running_container` writes, per row: ``deadline``
#: is :func:`running_deadline`'s mode and ``remaining`` an idle beat's time left.
_CHUNK_RUNNING_DEADLINE = f"""CASE observed.deadline
    WHEN 'clear' THEN NULL
    WHEN 'idle' THEN {idle_deadline_sql("g.idle_deadline", "observed.remaining")}
    WHEN 'recover' THEN {recovery_deadline_sql("g.idle_deadline", "g.idle_timeout_seconds")}
    ELSE g.idle_deadline
END"""

#: :func:`record_running_container` over groups ``$1``, each with its
#: deadline mode ``$2`` and remaining idle seconds ``$3``. One reading of the
#: clock serves the condition and the write of every row.
RECORD_RUNNING_CONTAINERS_SQL = f"""
WITH beat AS MATERIALIZED (SELECT clock_timestamp() AS now)
UPDATE agent_sandboxes AS g
SET state = {GroupState.RUNNING.sql}, idle_deadline = {_CHUNK_RUNNING_DEADLINE},
    restore_checkpoint_id = NULL, updated_at = NOW()
FROM beat, unnest($1::text[], $2::text[], $3::float8[]) AS observed(id, deadline, remaining)
WHERE g.id = observed.id
  AND (g.state <> {GroupState.RUNNING.sql}
       OR g.idle_deadline IS DISTINCT FROM {_CHUNK_RUNNING_DEADLINE}
       OR g.restore_checkpoint_id IS NOT NULL)
"""
