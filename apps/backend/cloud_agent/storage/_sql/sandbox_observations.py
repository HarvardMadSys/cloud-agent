"""What a host heartbeat's census of its retained groups writes, and what it skips.

A host lists every retained group it holds on every beat. One unlocked read
takes every listed group with its members (:func:`observed_groups`), and an
observation that would change nothing there (:func:`observation_changes_nothing`)
takes no lock and writes nothing. That is safe because the read is a snapshot
taken after the host sampled Docker: a stop or idle deadline set after it is the
next beat's to observe.

The rest are reconciled in fenced transactions
(``repositories/sandbox/observation_chunks.py``), each write only where it
changes the row, so ``updated_at`` marks a row's last change. The statements
here take a chunk of groups, one array per argument, and list a group once.

An idle container's beat reports its deadline as the time left, so the deadline
moves with the beat's latency. Written every time, it rewrote the row and every
index on it. A beat that only moves it a little while it is far from due leaves
it (:data:`IDLE_DEADLINE_DRIFT_S`, :data:`IDLE_DEADLINE_EXACT_S`).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.domain.host_pool import HEARTBEAT_INTERVAL_S
from cloud_agent.domain.sandbox_group import DELETED_GROUP_STATES, GroupState

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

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

#: Every member of the chunk's groups ``$1``, locked in thread order before any
#: group. Held to commit, the rows stay each group's whole membership: another
#: writer changes a member only under its lock, a Fork adds one only under its
#: source's, and no member ever changes group.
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
#: order: each listed group ``$1`` with its origin ``$2`` and generation ``$3``.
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

#: The members the host reports, ``$1`` each one's group, then its thread,
#: activation, process and residency generations and resident state.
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

#: How much earlier than the stored idle deadline the one an idle beat reports
#: may be, and leave it, while the stored one is far from due. A later deadline is
#: always written, so the stored one is at most this much later than reported.
IDLE_DEADLINE_DRIFT_S = 2.0

#: How near falling due a stored idle deadline is written exactly as reported on
#: every idle beat, so that the idle stop a beat answers is decided on it.
IDLE_DEADLINE_EXACT_S = 2 * HEARTBEAT_INTERVAL_S


def idle_deadline_sql(stored: str, remaining: str) -> str:
    """What an idle beat leaves as deadline ``stored``, reporting ``remaining`` seconds left.

    ``beat.now`` is the statement's one reading of the clock. The stored
    deadline stays while it is more than :data:`IDLE_DEADLINE_EXACT_S` from due
    and the reported one is no later and at most :data:`IDLE_DEADLINE_DRIFT_S`
    earlier.
    """
    reported = f"beat.now + make_interval(secs => {remaining})"
    return f"""CASE
    WHEN {stored} > beat.now + make_interval(secs => {IDLE_DEADLINE_EXACT_S})
     AND {reported} <= {stored}
     AND {reported} >= {stored} - make_interval(secs => {IDLE_DEADLINE_DRIFT_S})
    THEN {stored}
    ELSE {reported}
END"""


_RESIDENT_STATES = frozenset({"stopped", "starting", "live", "restarting", "lost"})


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

    Each is its activation, process and residency generations and its resident
    state. Only the first 128 entries count; one with no thread or an unknown
    state is ignored, and a thread reported twice keeps its last report.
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

    Exactly when :data:`REPORTED_CHUNK_MEMBERS_SQL` would write it. Every column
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

    Two kinds qualify: one the fence refuses, and a stopped container the group
    already records, with nothing left to clear or move. Every running
    container takes the fenced path: each refreshes its terminal census.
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
    return not members_move(members, observation.get("members") or [])


def members_move(
    members: Mapping[str, Mapping[str, Any]], reported: Sequence[Mapping[str, Any]]
) -> bool:
    """Whether what a host reports would change any of a group's ``members``, by thread."""
    return any(
        thread_id in members and _member_moves(members[thread_id], values)
        for thread_id, values in reported_members(reported).items()
    )


def only_lost_members(members: Sequence[Mapping[str, Any]]) -> bool:
    """Whether a group has members and every one of them is lost: it has nothing left to run."""
    return bool(members) and all(_member_lost(member) for member in members)


def running_deadline(
    *, activity_active: bool | None, idle_remaining_seconds: float | None, durable_activity: bool
) -> tuple[str, float | None]:
    """How a running container's beat moves its idle deadline, and the remaining time it reports.

    ``clear`` while the host reports activity, or the database holds a member
    turn or an operation open (``durable_activity``), under which no stale host
    sample may re-arm a deadline; ``idle`` with the remaining seconds an idle
    beat reports; ``recover`` for a container nothing holds and the host has no
    deadline for, which keeps the group's deadline or gets one window of its
    idle timeout. A restarted sandbox manager, which has lost its monotonic
    clock, reports such a container, and so does one that started it for a
    request that then failed.
    """
    if activity_active is True or durable_activity:
        return "clear", None
    if activity_active is False and idle_remaining_seconds is not None:
        return "idle", idle_remaining_seconds
    return "recover", None


#: How long a group recorded as running, whose container is reported stopped, must
#: have gone unchanged to be recorded stopped. Every request that may start the
#: container changes the row first, so a report received this long after the last
#: change was not sampled before a start. Between one beat and two: it is the third
#: report in a row that stops the group, whatever the beats' jitter.
STOPPED_REPORTS_SETTLE_S = 1.5 * HEARTBEAT_INTERVAL_S

#: Marks the first stopped report of group ``$1`` with its change time, and gives a
#: group without an idle deadline one window of its idle timeout, from now.
_NOTE_STOPPED_REPORT_SQL = """
UPDATE agent_sandboxes
SET idle_deadline = COALESCE(
        idle_deadline, clock_timestamp() + make_interval(secs => idle_timeout_seconds)),
    updated_at = NOW()
WHERE id = $1
"""

#: What only a running container's beat leaves on its group; a stopped one's clears it.
_MEASURED_COLUMNS = (
    "terminal_count",
    "terminal_count_observed_at",
    "resource_snapshot",
    "resource_sampled_at",
    "resource_received_at",
)


async def record_stopped_container(
    conn: Any,
    group: Mapping[str, Any],
    *,
    checkpoint_start_seq: int | None = None,
    host_active: bool = False,
) -> str | None:
    """Record that the group's container stopped, and every member with it.

    ``group`` is its row from before this observation wrote anything.

    ``checkpoint_start_seq`` is the start fence of the run that the checkpoint
    the host reports for this container ended. While it is still the group's
    fence, that run is over and no request has asked for another, so a group
    recorded as running stops whatever is left of its idle deadline. An open
    operation keeps it running, and the caller has seen that no turn runs.

    A repeated stopped observation may still repair stale member state. The
    answer is the state a stop that this observation completed reached, else
    ``None``.

    One observation does not stop a group recorded as running, since the host
    may have sampled it just before a start. It stops once its deadline has
    passed, or once an earlier one reported its container stopped and it has not
    changed for :data:`STOPPED_REPORTS_SETTLE_S`. The first report after a running
    one counts as a change, and so does each that comes with activity on the
    host (``host_active``), as one taken during a start does. An open operation
    keeps the group running, and the caller has seen that no member turn runs.

    Activity takes the deadline off, and a sandbox manager that stops the
    container under it, as its restart does, leaves none to pass. The first
    report then gives the group one.
    """
    if (
        group["state"] == "stopped"
        and group["idle_deadline"] is None
        and group["stop_requested_at"] is None
    ):
        await conn.execute(MEMBERS_STOPPED_SQL, group["id"])
        return None
    first_report = (
        host_active
        or group["idle_deadline"] is None
        or any(group[column] is not None for column in _MEASURED_COLUMNS)
    )
    row = await conn.fetchrow(
        f"""
        UPDATE agent_sandboxes
        SET state = {GroupState.STOPPED.sql}, idle_deadline = NULL,
            stop_requested_at = NULL, updated_at = NOW()
        WHERE id = $1 AND (
            state IN (
                {GroupState.STOPPED.sql}, {GroupState.STOPPING.sql}, {GroupState.LOST.sql}
            )
            OR (state = {GroupState.RUNNING.sql} AND idle_deadline IS NOT NULL
                AND idle_deadline <= clock_timestamp())
            OR (state = {GroupState.RUNNING.sql} AND start_seq = $2::bigint
                AND active_operation_count = 0)
            OR (state = {GroupState.RUNNING.sql} AND NOT $3::boolean
                AND active_operation_count = 0
                AND updated_at <= clock_timestamp()
                    - make_interval(secs => {STOPPED_REPORTS_SETTLE_S}))
        )
        RETURNING state
        """,
        group["id"],
        checkpoint_start_seq,
        first_report,
    )
    if row is None:
        if first_report and group["state"] == "running" and not group["active_operation_count"]:
            await conn.execute(_NOTE_STOPPED_REPORT_SQL, group["id"])
        return None
    await conn.execute(MEMBERS_STOPPED_SQL, group["id"])
    return None if group["state"] == "stopped" else str(row["state"])


#: Adopts the observed containers ``$2`` where groups ``$1`` record none, and
#: unarchives each that runs, ``$3``.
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

#: Each group's share of measured usage in one UTC day, at most one row per group and day.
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

#: Drops the restore point of groups ``$1``, whose containers run: each has moved
#: past the checkpoint of its last stop.
DROP_RESTORE_POINTS_SQL = """
UPDATE agent_sandboxes SET restore_checkpoint_id = NULL, updated_at = NOW()
WHERE id = ANY($1::text[])
"""

#: Retires the recorded checkpoint ``$2`` of each group ``$1`` that a beat carried
#: for a container it reports running. The host had taken it before it sampled
#: the container, so the container started again after it.
SUPERSEDE_CHECKPOINTS_SQL = """
UPDATE agent_sandbox_checkpoints AS c
SET state = 'superseded'
FROM unnest($1::text[], $2::text[]) AS carried(sandbox_id, id)
WHERE c.id = carried.id AND c.sandbox_id = carried.sandbox_id
  AND c.state IN ('reported', 'verified')
"""

#: ``deadline`` is :func:`running_deadline`'s mode and ``remaining`` an idle beat's
#: time left.
_CHUNK_RUNNING_DEADLINE = f"""CASE observed.deadline
    WHEN 'clear' THEN NULL
    WHEN 'idle' THEN {idle_deadline_sql("g.idle_deadline", "observed.remaining")}
    WHEN 'recover' THEN COALESCE(
        g.idle_deadline, beat.now + make_interval(secs => g.idle_timeout_seconds))
END"""

#: Groups ``$1`` run, each with its deadline mode ``$2`` and remaining idle
#: seconds ``$3``. One reading of the clock serves the condition and the write.
RECORD_RUNNING_CONTAINERS_SQL = f"""
WITH beat AS MATERIALIZED (SELECT clock_timestamp() AS now)
UPDATE agent_sandboxes AS g
SET state = {GroupState.RUNNING.sql}, idle_deadline = {_CHUNK_RUNNING_DEADLINE},
    updated_at = NOW()
FROM beat, unnest($1::text[], $2::text[], $3::float8[]) AS observed(id, deadline, remaining)
WHERE g.id = observed.id
  AND (g.state <> {GroupState.RUNNING.sql}
       OR g.idle_deadline IS DISTINCT FROM {_CHUNK_RUNNING_DEADLINE})
"""
