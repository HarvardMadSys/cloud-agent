"""SQL projections for the retained sandbox read shape, and its start and restore fences."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from cloud_agent.domain.host_pool import HOST_ONLINE
from cloud_agent.domain.sandbox_group import GroupState, sql_list
from cloud_agent.ports.sandbox import TerminalControlRoute
from cloud_agent.storage._sql.hosts import (
    JOB_HOST_SQL,
    REVOKED_HOST_SQL,
    UNDELETED_GROUP_SQL,
    refuse_start_on_revoked_host,
)
from cloud_agent_shared.sandbox_restore import (
    INVALID_REPORTS_COUNT_FOR_S,
    INVALID_REPORTS_OF_ONE_HOST,
    INVALID_REPORTS_WITHOUT_ANOTHER,
    INVALID_REPORTS_WITHOUT_ANOTHER_S,
    RESTORE_OTHER_HOSTS_FIRST_S,
    RESTORE_RETRY_DELAYS_S,
    SECOND_HOST_CONFIRMS_AFTER_S,
)
from cloud_agent_shared.shared_protocol import (
    FORK_HELPER,
    FORK_HELPER_CAPABILITY,
    MID_TURN_INPUT_CAPABILITY_PREFIX,
    SHARED_SANDBOX_CAPABILITY,
    SHARED_SANDBOX_HELPER_PINS,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

SHARED_SANDBOX_CAPABILITY_JSON = json.dumps([SHARED_SANDBOX_CAPABILITY], separators=(",", ":"))
_FORK_HELPER_CAPABILITY_JSON = json.dumps([FORK_HELPER_CAPABILITY], separators=(",", ":"))

# Host ``h`` ships the exact Agent CLI version group ``g``'s container runs.
# Every release rebuilds the image, so asking whether the host still runs the
# group's very image would be false after every deployment.
HOST_SHIPS_GROUP_CLI = "(h.runtime_versions_available -> g.runtime_id) ? g.runtime_version"

# Whether the host holding group ``g`` can fork one of its members at a
# historical anchor: it drives the CLI version the container runs, and either puts
# its own fork helper there first or finds the reviewed pin. A host running the very
# image the group was created from satisfies both.
NATIVE_FORK_CAPABLE = f"""EXISTS (
    SELECT 1 FROM agent_runner_hosts h
    WHERE h.host = g.host
      AND h.status = 'online'
      AND h.capabilities @> '{SHARED_SANDBOX_CAPABILITY_JSON}'::jsonb
      AND (
          h.sandbox_image_digest = g.sandbox_image_digest
          OR (
              {HOST_SHIPS_GROUP_CLI}
              AND (
                  h.capabilities @> '{_FORK_HELPER_CAPABILITY_JSON}'::jsonb
                  OR g.fork_helper_version = '{SHARED_SANDBOX_HELPER_PINS[FORK_HELPER]}'
              )
          )
      )
)"""

# The read shape the worker and owner routes see for a thread's sandbox: its
# group's row, its membership's, and the group's other members.
THREAD_SANDBOX_SOURCE = f"""
(
    SELECT
        m.thread_id, g.id AS sandbox_id, g.generation, g.host, g.container_id,
        g.container_name, g.runtime_id, g.runtime_version,
        g.sandbox_image_digest, g.execution_profile, g.state,
        g.memory_limit, g.cpu_limit, g.disk_limit_mib, g.stop_timeout_seconds,
        m.context_status, m.activation_generation, m.process_generation,
        m.active_attempt_id, m.admitted_job_id, m.admitted_at,
        m.last_settled_job_id, m.native_session_id, g.idle_deadline,
        COALESCE(m.last_error, g.last_error) AS last_error,
        m.created_at, m.updated_at, m.fork_operation_id,
        g.origin_thread_id, m.resident_state,
        m.residency_generation, m.resident_slot_id,
        g.resident_slot_capacity, m.native_state,
        m.forked_from_thread_id, m.fork_anchor_job_id,
        g.last_activity_at AS group_last_activity_at,
        (
            SELECT pr.url
            FROM agent_thread_pull_requests pr
            WHERE pr.thread_id = m.thread_id
            ORDER BY pr.created_at DESC, pr.number DESC
            LIMIT 1
        ) AS workspace_pr_url,
        COALESCE((
            SELECT jsonb_agg(
                jsonb_build_object(
                    'repo', pr.repo,
                    'number', pr.number,
                    'url', pr.url,
                    'head_ref', pr.head_ref,
                    'base_ref', pr.base_ref,
                    'draft', pr.draft
                ) ORDER BY pr.created_at DESC, pr.number DESC
            )
            FROM agent_thread_pull_requests pr
            WHERE pr.thread_id = m.thread_id
        ), '[]'::jsonb) AS workspace_pull_requests,
        g.workspace_epoch,
        {NATIVE_FORK_CAPABLE} AS native_fork_capable,
        -- The host's driver for this runtime can hand a message to a running
        -- turn, and speaks the CLI version this container runs.
        EXISTS (
            SELECT 1 FROM agent_runner_hosts h
            WHERE h.host = g.host
              AND h.status = 'online'
              AND h.capabilities @> jsonb_build_array(
                  '{MID_TURN_INPUT_CAPABILITY_PREFIX}' || g.runtime_id
              )
              AND (
                  h.sandbox_image_digest = g.sandbox_image_digest
                  OR {HOST_SHIPS_GROUP_CLI}
              )
        ) AS mid_turn_input_capable,
        COALESCE((
            SELECT jsonb_agg(
                jsonb_build_object(
                    'thread_id', peer.thread_id,
                    'native_session_id', peer.native_session_id,
                    'native_state', peer.native_state,
                    'context_status', peer.context_status,
                    'activation_generation', peer.activation_generation,
                    'process_generation', peer.process_generation,
                    'residency_generation', peer.residency_generation,
                    'resident_state', peer.resident_state,
                    'resident_slot_id', peer.resident_slot_id,
                    'active_attempt_id', peer.active_attempt_id,
                    'admitted_job_id', peer.admitted_job_id,
                    'admitted_at', peer.admitted_at,
                    'last_settled_job_id', peer.last_settled_job_id,
                    'forked_from_thread_id', peer.forked_from_thread_id,
                    'fork_anchor_job_id', peer.fork_anchor_job_id
                ) ORDER BY peer.created_at, peer.thread_id
            )
            FROM agent_thread_sandbox_memberships peer
            WHERE peer.sandbox_id = g.id
              -- Failed Fork placeholders and stopped deleted chats keep their
              -- rows but release their slots.
              AND peer.resident_slot_id IS NOT NULL
        ), '[]'::jsonb) AS group_members,
        g.start_seq,
        g.restore_attempts,
        -- What the claiming host recreates the group from; every group that is
        -- not restoring has its container or must not be created empty.
        (
            SELECT jsonb_build_object(
                'checkpoint_id', c.id,
                'object_key', c.object_key,
                'version_id', c.object_version_id,
                'sha256', c.sha256,
                'size_bytes', c.size_bytes,
                'base_image', c.base_image,
                'format_version', c.format_version
            )
            FROM agent_sandbox_checkpoints c
            WHERE g.state = {GroupState.RESTORING.sql} AND c.id = g.restore_checkpoint_id
        ) AS restore
    FROM agent_thread_sandbox_memberships m
    JOIN agent_sandboxes g ON g.id = m.sandbox_id
) AS s
"""

# The columns of ``THREAD_SANDBOX_SOURCE`` a claim chooses its turn by. A claim
# walks every queued turn until one is runnable, so it must not pay for the full
# source's projections on each.
THREAD_SANDBOX_CLAIM_SOURCE = """
(
    SELECT
        m.thread_id, g.id AS sandbox_id, g.host, g.container_id, g.state,
        m.fork_operation_id, m.context_status, m.native_state, g.restore_attempts,
        g.last_activity_at AS group_last_activity_at
    FROM agent_thread_sandbox_memberships m
    JOIN agent_sandboxes g ON g.id = m.sandbox_id
) AS s
"""


def member_turn_running(group: str) -> str:
    """SQL: whether a member of ``group`` is running a turn.

    While a member holds its attempt, the group neither idles out nor stops.
    """
    return f"""EXISTS (
        SELECT 1 FROM agent_thread_sandbox_memberships peer
        WHERE peer.sandbox_id = {group}.id AND peer.active_attempt_id IS NOT NULL
    )"""


def group_has_live_peer(group: str, *, excluding: str | None = None) -> str:
    """SQL: whether ``group`` still has a member whose context is not lost.

    ``excluding`` names the member a statement is settling, which does not
    count. A group with no such member has nothing left to run and stops.
    """
    excluded = "" if excluding is None else f" AND peer.thread_id <> {excluding}"
    return f"""EXISTS (
        SELECT 1 FROM agent_thread_sandbox_memberships peer
        WHERE peer.sandbox_id = {group}.id{excluded}
          AND peer.context_status <> 'lost'
          AND peer.native_state <> 'lost'
    )"""


def group_is_quiet(group: str, *, operations: int = 0) -> str:
    """SQL: whether ``group`` has no operation open and no member turn running, in parentheses.

    ``operations`` is the count of open operations that still counts as none:
    a statement that closes one in the same ``SET`` reads the count before it
    drops, so it passes ``1``.
    """
    return f"({group}.active_operation_count = {operations} AND NOT {member_turn_running(group)})"


def quiet_idle_deadline(group: str, timeout: str, *, operations: int = 0) -> str:
    """SQL: ``group``'s idle deadline once quiet, or ``NULL`` while busy.

    A quiet group (:func:`group_is_quiet`) idles out ``timeout`` seconds from
    now; a busy one has no deadline until its last operation or turn ends.
    """
    return f"""CASE
        WHEN {group_is_quiet(group, operations=operations)}
        THEN clock_timestamp() + make_interval(secs => {timeout})
        ELSE NULL
    END"""


# Whether member ``m`` of group ``g`` lets its owner change the files: nothing
# prepares, stops, deletes or forks the group, its container is not lost, and a
# turn in flight has published ``workspace_ready``. The files of a chat whose
# agent session is lost are still its owner's to change.
FILES_READY_SQL = f"""(
    g.state NOT IN (
        {GroupState.PROVISIONING.sql}, {GroupState.STOPPING.sql}, {GroupState.LOST.sql}
    )
    AND g.stop_requested_at IS NULL
    AND {UNDELETED_GROUP_SQL}
    AND m.fork_operation_id IS NULL
    AND (
        m.active_attempt_id IS NULL
        OR EXISTS (
            SELECT 1 FROM agent_attempts active
            WHERE active.id = m.active_attempt_id
              AND active.status = 'running'
              AND active.lease_expires_at > clock_timestamp()
              AND active.terminal_ready = TRUE
        )
    )
)"""

# Whether member ``m`` of group ``g`` lets its owner open and use a terminal:
# as for the files, and its agent session is not lost.
WORKSPACE_READY_SQL = f"""(
    m.context_status <> 'lost'
    AND m.native_state <> 'lost'
    AND {FILES_READY_SQL}
)"""

# SET-clause fragment for ``agent_sandboxes``: count one more start and drop the
# restore point it makes stale. Every path that may start the container takes
# this before it reaches the sandbox manager. A cold or restoring group keeps
# the checkpoint it is recreated from.
FENCE_START_SQL = (
    "start_seq = start_seq + 1, "
    "restore_checkpoint_id = CASE WHEN state IN "
    f"{sql_list(GroupState.COLD, GroupState.RESTORING)} "
    "THEN restore_checkpoint_id ELSE NULL END"
)


async def fence_sandbox_start(
    conn: Any, sandbox_id: str, *, host: str, generation: int
) -> tuple[str, int | None] | None:
    """Fence one group against starts; return its state and the new fence.

    ``host`` and ``generation`` are the caller's: where it is about to send the
    request, and the generation it told that host. Compared under the group's
    lock, they fence only the container that request can start. A group that
    another host has taken since is not fenced, as its restore point and its run
    are the new host's: it reads ``moved``, or its state while it is restored.

    The request that follows must carry the returned ``start_seq``: the manager
    labels the checkpoint of the run's stop with it, and only a receipt naming
    the current fence covers the group. A group bound to a revoked host is not
    fenced: it reads ``host_revoked``, or ``cold`` once a late checkpoint has
    handed it on (:func:`refuse_start_on_revoked_host`).
    """
    group = await conn.fetchrow(
        "SELECT id, state, host, generation FROM agent_sandboxes WHERE id = $1 FOR UPDATE",
        sandbox_id,
    )
    if group is None:
        return None
    refused = await refuse_start_on_revoked_host(conn, group)
    if refused is not None:
        return refused, None
    if (group["host"], group["generation"]) != (host, generation):
        held = group["state"] in (GroupState.COLD, GroupState.RESTORING)
        return (str(group["state"]) if held else "moved"), None
    row = await conn.fetchrow(
        f"""
        UPDATE agent_sandboxes
        SET {FENCE_START_SQL}, updated_at = NOW()
        WHERE id = $1
        RETURNING state, start_seq
        """,
        sandbox_id,
    )
    return str(row["state"]), int(row["start_seq"])


async def lock_memberships(conn: Any, thread_ids: Sequence[str]) -> None:
    """Lock these chats' memberships in thread order, before any of them is written.

    A write that takes them in another order deadlocks with a heartbeat, which
    extends several together.
    """
    if not thread_ids:
        return
    await conn.execute(
        "SELECT thread_id FROM agent_thread_sandbox_memberships "
        "WHERE thread_id = ANY($1::text[]) ORDER BY thread_id FOR UPDATE",
        list(thread_ids),
    )


#: Whether chat ``t`` runs a team's environment whose owner is no longer the
#: member who bound it, as ``_require_team_binding_access`` decides it: no
#: active membership of that active team at the binding's access generation.
TEAM_BINDING_REVOKED_SQL = """EXISTS (
    SELECT 1 FROM agent_environment_bindings b
    WHERE b.id = t.environment_binding_id AND b.team_id IS NOT NULL
      AND NOT EXISTS (
          SELECT 1 FROM agent_teams team
          JOIN agent_team_members member
            ON member.team_id = team.id AND member.user_id = b.user_id
           AND member.state = 'active'
          WHERE team.id = b.team_id AND team.state = 'active'
            AND member.access_generation = b.team_access_generation
      )
)"""


async def read_terminal_control_route(
    conn: Any, *, job_id: str, user_id: str
) -> TerminalControlRoute | None:
    """Read what an attached terminal's input, resize or kill needs, in one statement.

    The browser sends about one per keystroke, so this gives the general
    workspace path's answers from one row and writes nothing. ``None`` when the
    job is not this owner's or its conversation is deleted.
    """
    owner = JOB_HOST_SQL.format(attempt="a", group="g")
    row = await conn.fetchrow(
        f"""
        SELECT j.thread_id, j.terminal_resume_pending, g.state AS group_state,
               m.thread_id IS NOT NULL
                   AND COALESCE({WORKSPACE_READY_SQL}, FALSE) AS workspace_ready,
               {REVOKED_HOST_SQL.format(host="g.host")} AS host_revoked,
               {owner} AS host, h.broker_url AS sandbox_manager_url,
               {TEAM_BINDING_REVOKED_SQL} AS team_access_revoked
        FROM agent_jobs j
        LEFT JOIN agent_threads t ON t.id = j.thread_id
        LEFT JOIN agent_thread_sandbox_memberships m ON m.thread_id = j.thread_id
        LEFT JOIN agent_sandboxes g ON g.id = m.sandbox_id
        LEFT JOIN agent_attempts a ON a.id = j.current_attempt_id
        LEFT JOIN agent_runner_hosts h ON h.host = {owner}
        WHERE j.id = $1 AND j.user_id = $2 AND t.deleted_at IS NULL
        """,
        job_id,
        user_id,
    )
    if row is None:
        return None
    return TerminalControlRoute(
        thread_id=row["thread_id"],
        workspace_ready=bool(row["workspace_ready"]),
        terminal_resume_pending=bool(row["terminal_resume_pending"]),
        group_state=row["group_state"],
        host_revoked=bool(row["host_revoked"]),
        host=(
            None
            if row["host"] is None
            else {"host": row["host"], "sandbox_manager_url": row["sandbox_manager_url"]}
        ),
        team_access_revoked=bool(row["team_access_revoked"]),
    )


def _restore_wait(attempts: str, extra_wait_s: float) -> str:
    delays = ", ".join(repr(delay + extra_wait_s) for delay in RESTORE_RETRY_DELAYS_S)
    return (
        f"make_interval(secs => (ARRAY[{delays}]::double precision[])"
        f"[LEAST({attempts}, {len(RESTORE_RETRY_DELAYS_S)})])"
    )


def restore_due_at(attempts: str, failed_at: str) -> str:
    """SQL: when :func:`restore_claim_due` lets a group be claimed that has failed ``attempts``."""
    return f"({failed_at} + {_restore_wait(attempts, 0)})"


def restore_claim_due(attempts: str, failed_at: str, *, extra_wait_s: float = 0) -> str:
    """SQL: whether a cold group may be claimed for another restore now.

    ``failed_at`` is the time its last restore failed, which every such path
    stamps as ``last_activity_at``. After the n-th failure it waits the n-th of
    ``RESTORE_RETRY_DELAYS_S``, and ``extra_wait_s`` more.
    """
    wait = _restore_wait(attempts, extra_wait_s)
    return f"({attempts} = 0 OR {failed_at} <= clock_timestamp() - {wait})"


def restore_host_due(*, host: str, last_host: str, attempts: str, failed_at: str) -> str:
    """SQL: whether ``host`` may take a cold group that is due, or leaves it to another first.

    The host whose restore failed last, ``last_host``, holds back for
    ``RESTORE_OTHER_HOSTS_FIRST_S``, unless it is the only one online. Whether another can
    restore this group is not asked: one that cannot costs only that wait.
    """
    waited = restore_claim_due(attempts, failed_at, extra_wait_s=RESTORE_OTHER_HOSTS_FIRST_S)
    return f"({last_host} IS DISTINCT FROM {host} OR {waited} OR NOT {_another_host_online(host)})"


#: The clock of ``checkpoint_invalid_reports``, in seconds.
_NOW_EPOCH_SQL = "extract(epoch FROM clock_timestamp())::double precision"


def _another_host_online(host: str) -> str:
    """SQL: whether an enrolled host other than ``host`` reports heartbeats."""
    return f"""EXISTS (
                    SELECT 1 FROM agent_runner_hosts other
                    WHERE other.host <> {host} AND other.status = '{HOST_ONLINE}'
                      AND other.credential_hash IS NOT NULL
                      AND other.last_heartbeat_at >= NOW() - INTERVAL '90 seconds'
                )"""


def _recent_report(report: str) -> str:
    """SQL: whether a host's ``report`` still counts; not for a host without one."""
    return (
        f"COALESCE(({report} ->> 'last')::double precision"
        f" > {_NOW_EPOCH_SQL} - {INVALID_REPORTS_COUNT_FOR_S!r}, FALSE)"
    )


def checkpoint_given_up(group: str) -> str:
    """SQL: whether ``group``, whose host just reported its checkpoint invalid, is lost.

    Read before that report is added to ``checkpoint_invalid_reports``. The fault may be the
    host's own, such as a bad disk, or the store's for a while, so one of these has to hold:

    - another host reported the same at least ``SECOND_HOST_CONFIRMS_AFTER_S`` ago;
    - no other host is online, and this one reported it ``INVALID_REPORTS_OF_ONE_HOST`` times;
    - this one reported it ``INVALID_REPORTS_WITHOUT_ANOTHER`` times over at least
      ``INVALID_REPORTS_WITHOUT_ANOTHER_S``: the others that are online cannot take the group.

    A host's reports count only until ``INVALID_REPORTS_COUNT_FOR_S`` after its last one.
    """
    own = f"{group}.checkpoint_invalid_reports -> {group}.host"
    recent = _recent_report(f"({own})")
    count = f"(CASE WHEN {recent} THEN ({own} ->> 'count')::int ELSE 0 END + 1)"
    return f"""(EXISTS (
                    SELECT 1 FROM jsonb_each({group}.checkpoint_invalid_reports) reported
                    WHERE reported.key <> {group}.host AND {_recent_report("reported.value")}
                      AND (reported.value ->> 'first')::double precision
                          <= {_NOW_EPOCH_SQL} - {SECOND_HOST_CONFIRMS_AFTER_S!r}
                ) OR (
                    {count} >= {INVALID_REPORTS_OF_ONE_HOST}
                    AND NOT {_another_host_online(f"{group}.host")}
                ) OR (
                    {count} >= {INVALID_REPORTS_WITHOUT_ANOTHER}
                    AND ({own} ->> 'first')::double precision
                        <= {_NOW_EPOCH_SQL} - {INVALID_REPORTS_WITHOUT_ANOTHER_S!r}
                ))"""


def checkpoint_invalid_reports(group: str, *, valid: str) -> str:
    """SQL: ``group``'s reports of an invalid checkpoint after a restore that failed.

    ``valid`` is what its host says of the checkpoint: false adds a report, true (it was read
    whole, and something else failed) empties them, and null, not known, leaves them. Each host
    keeps ``first`` and ``last``, when it reported (seconds since 1970), and ``count``; its
    reports begin again once the last one no longer counts.
    """
    own = f"{group}.checkpoint_invalid_reports -> {group}.host"
    recent = _recent_report(f"({own})")
    return f"""CASE
                    WHEN {valid} THEN '{{}}'::jsonb
                    WHEN NOT {valid} THEN {group}.checkpoint_invalid_reports || jsonb_build_object(
                        {group}.host, jsonb_build_object(
                            'first', CASE WHEN {recent} THEN ({own} ->> 'first')::double precision
                                          ELSE {_NOW_EPOCH_SQL} END,
                            'last', {_NOW_EPOCH_SQL},
                            'count', CASE WHEN {recent} THEN ({own} ->> 'count')::int
                                          ELSE 0 END + 1
                        )
                    )
                    ELSE {group}.checkpoint_invalid_reports
                END"""


def restore_failures(group: str) -> str:
    """SQL: how many restores of ``group`` have failed since it last ran."""
    return (
        f"({group}.restore_attempts"
        f" - CASE WHEN {group}.state = {GroupState.RESTORING.sql} THEN 1 ELSE 0 END)"
    )


async def release_restore(
    conn: Any,
    attempt_id: int,
    detail: str,
    *,
    reported_failed: bool = False,
    checkpoint_valid: bool | None = None,
) -> str | None:
    """Return a group this attempt was restoring to its checkpoint, however it ended.

    A restore counts as failed only once it may have begun: its host reserved
    the group, or reports the restore failed (``reported_failed``). An attempt
    that ends sooner gives the group its attempt back. Returns the group's new
    state, or ``None`` when the attempt restored nothing: ``lost`` only when the
    host says that the checkpoint itself is invalid (``checkpoint_valid`` false).
    """
    if not reported_failed and await release_unstarted_restore(conn, attempt_id):
        return "cold"
    return await release_failed_restore(conn, attempt_id, detail, checkpoint_valid=checkpoint_valid)


async def release_failed_restore(
    conn: Any, attempt_id: int, detail: str, *, checkpoint_valid: bool | None
) -> str | None:
    """Return a group this attempt was recreating to its checkpoint.

    Nothing was admitted and the checkpoint is untouched, so the group goes
    back to ``cold`` for another claim; a container the attempt may have left is
    fenced by the generation the next claim advances. A checkpoint found invalid
    often enough (:func:`checkpoint_given_up`) makes it ``lost``. Callers go
    through :func:`release_restore`.
    """
    # Memberships before their group, the order every writer keeps.
    await conn.execute(
        f"""
        UPDATE agent_thread_sandbox_memberships
        SET active_attempt_id = NULL, updated_at = NOW()
        WHERE active_attempt_id = $1
          AND sandbox_id IN (
              SELECT id FROM agent_sandboxes
              WHERE restore_attempt_id = $1 AND state = {GroupState.RESTORING.sql}
          )
        """,
        attempt_id,
    )
    return await conn.fetchval(
        f"""
        UPDATE agent_sandboxes g
        SET state = CASE
                WHEN NOT $3::boolean AND {checkpoint_given_up("g")} THEN {GroupState.LOST.sql}
                ELSE {GroupState.COLD.sql}
            END,
            checkpoint_invalid_reports = {checkpoint_invalid_reports("g", valid="$3::boolean")},
            container_id = NULL, restore_attempt_id = NULL,
            last_error = $2, last_activity_at = NOW(), updated_at = NOW()
        WHERE restore_attempt_id = $1 AND state = {GroupState.RESTORING.sql}
        RETURNING state
        """,
        attempt_id,
        detail,
        checkpoint_valid,
    )


async def release_unstarted_restore(conn: Any, attempt_id: int) -> bool:
    """Return a group this attempt never began to restore, uncounted.

    Its last failure's time stays, so the next claim waits only as long as a
    real failure asks (:func:`restore_claim_due`). Returns whether the attempt
    held such a group; one its host reserved is left to
    :func:`release_failed_restore`.
    """
    return (
        await conn.fetchval(
            f"""
            UPDATE agent_sandboxes g
            SET state = {GroupState.COLD.sql}, restore_attempt_id = NULL,
                restore_attempts = g.restore_attempts - 1, updated_at = NOW()
            WHERE g.restore_attempt_id = $1 AND g.state = {GroupState.RESTORING.sql}
              AND NOT EXISTS (
                  SELECT 1 FROM agent_thread_sandbox_memberships m
                  WHERE m.sandbox_id = g.id AND m.active_attempt_id = $1
              )
            RETURNING g.id
            """,
            attempt_id,
        )
        is not None
    )
