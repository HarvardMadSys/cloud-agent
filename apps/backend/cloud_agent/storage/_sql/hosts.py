"""SQL projections for the host pool, and what handing a host's groups on writes."""

from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING

from cloud_agent.domain.host_pool import HOST_DISABLED, SILENT_HOST_HANDOVER_SECONDS
from cloud_agent.domain.sandbox_group import (
    DELETED_GROUP_STATES,
    DeletionState,
    GroupState,
    sql_list,
)
from cloud_agent_shared.interrupted_runs import RUN_INTERRUPTED
from cloud_agent_shared.sandbox_restore import PULLABLE_IMAGE_PATTERN

if TYPE_CHECKING:
    from typing import Any

# Everything a caller may see about a host. ``credential_hash`` is deliberately
# not in it — reading it back out would make the row as good as the credential
# — and is reported only as the boolean ``enrolled``.
HOST_COLUMN_NAMES = (
    "host",
    "compute_node_id",
    "first_seen_at",
    "last_seen_at",
    "status",
    "labels",
    "capabilities",
    "slots_total",
    "slots_used",
    "slots_desired",
    "launch_error",
    "new_sandbox_error",
    "runner_version",
    "sandbox_manager_url",
    "last_heartbeat_at",
    "drain_fence_token",
    "drain_fence_status_before",
    "drain_fence_active",
    "drain_fence_epoch",
    "removal_requested_at",
    "removal_moves_out",
    "removal_leaves_unmoved",
    "sandbox_runtime",
    "sandbox_image_digest",
    "runtime_versions",
    "runtime_versions_available",
    "settings_desired",
    "settings_revision",
    "settings_applied",
    "settings_local",
    "sandbox_archive_settings_applied_revision",
    "config_reports",
)


HOST_COLUMNS = (
    ", ".join(
        "broker_url AS sandbox_manager_url" if column == "sandbox_manager_url" else column
        for column in HOST_COLUMN_NAMES
    )
    + ", (credential_hash IS NOT NULL) AS enrolled"
)


#: Whether host ``h`` takes turns that need a new sandbox: a new chat or a restore.
TAKES_NEW_SANDBOXES_SQL = "COALESCE(h.new_sandbox_error, '') = ''"

# The same list qualified with ``h.``, for a query that joins another table with
# a ``status``.
QUALIFIED_HOST_COLUMNS = (
    ", ".join(
        "h.broker_url AS sandbox_manager_url" if column == "sandbox_manager_url" else f"h.{column}"
        for column in HOST_COLUMN_NAMES
    )
    + ", (h.credential_hash IS NOT NULL) AS enrolled"
)


#: The host holding a job's workspace: its running attempt's host, else its
#: thread's group's durable host, else the host its last attempt ran on.
#: ``{attempt}`` names the job's current attempt and ``{group}`` its thread's
#: group.
#:
#: A finished attempt names where the turn ran, which is not where the group
#: is once a restore has moved it to another host.
JOB_HOST_SQL = (
    "COALESCE(CASE WHEN {attempt}.status = 'running' THEN {attempt}.host_id END, "
    "{group}.host, {attempt}.host_id)"
)


#: The latest host-capacity observation. Not part of ``HOST_COLUMN_NAMES``,
#: which every file read and terminal request resolves a host through: the
#: snapshot is 8 KiB.
CAPACITY_COLUMN_NAMES = (
    "capacity_snapshot",
    "capacity_received_at",
    "capacity_sampled_at",
    "capacity_epoch",
)


HOST_CAPACITY_COLUMNS = ", ".join(CAPACITY_COLUMN_NAMES)


#: Whether the machine an attempt ran on may still speak for it. Binds the
#: attempt as ``a``; the caller supplies that alias.
#:
#: A worker token names no host and carries no expiry, so revoking a host's
#: credential does not by itself stop what that token opens. This predicate
#: does: every write that keeps an attempt going (the lease extension, a
#: residency it establishes, a tool call it relays) asks it in the same
#: statement.
LIVE_ATTEMPT_HOST = """EXISTS (
    SELECT 1 FROM agent_runner_hosts live_host
    WHERE live_host.host = a.host_id
      AND live_host.credential_hash IS NOT NULL
      AND live_host.status <> 'disabled'
)"""


#: Group ``g`` records no container: its first turn ended before there was one, or its last restore
#: failed. ``starting`` too, for a claim given back without a word about the sandbox. A turn that is
#: making the container is the caller's to refuse. The host may still hold one it never reported.
UNCONTAINED_GROUP_SQL = (
    "g.container_id IS NULL AND g.state IN "
    f"{sql_list(GroupState.PROVISIONING, GroupState.STARTING, GroupState.LOST, GroupState.COLD)}"
)

#: Whether host ``{host}`` was removed from the pool (``disabled``) or forgotten. A silent host is
#: neither: it may come back, and with it what it was doing.
REMOVED_HOST_SQL = f"""NOT EXISTS (
    SELECT 1 FROM agent_runner_hosts pooled
    WHERE pooled.host = {{host}} AND pooled.status <> '{HOST_DISABLED}'
)"""

#: Whether group ``g`` still needs the host it names, so that forgetting the
#: host must wait. Binds the group as ``g``; the caller supplies that alias.
#:
#: A deleted group is an audit row, and a ``cold`` one lives in its checkpoint:
#: it keeps naming the host it last ran on, but nothing reads that name.
#: Neither does a group that never recorded a container, once its host was removed from the pool and
#: no turn of it runs there: the host holds nothing the control plane knows of.
HOST_RETAINED_GROUP = f"""(
    g.deletion_state <> {DeletionState.DELETED.sql} AND g.state <> {GroupState.COLD.sql}
    AND NOT (
        {UNCONTAINED_GROUP_SQL} AND {REMOVED_HOST_SQL.format(host="g.host")}
        AND NOT EXISTS (
            SELECT 1 FROM agent_thread_sandbox_memberships running_member
            WHERE running_member.sandbox_id = g.id AND running_member.active_attempt_id IS NOT NULL
        )
    )
)"""

#: :data:`HOST_RETAINED_GROUP` for a host whose machine the provider confirmed
#: gone. Only that machine could have moved a ``lost`` group out of ``lost``.
GONE_MACHINE_RETAINED_GROUP = f"{HOST_RETAINED_GROUP} AND g.state <> {GroupState.LOST.sql}"


#: :data:`~cloud_agent.domain.sandbox_group.DELETED_GROUP_STATES` as an SQL list.
DELETED_GROUP_STATES_SQL = sql_list(*DELETED_GROUP_STATES)

#: Group ``g`` has no deletion in progress or done, as the claim reads it.
UNDELETED_GROUP_SQL = f"g.deletion_state NOT IN {DELETED_GROUP_STATES_SQL}"

#: Whether only the host of group ``g`` can run its turns: no checkpoint of it can be restored
#: elsewhere.
TIED_TO_HOST_SQL = (
    f"(g.state NOT IN {sql_list(GroupState.COLD, GroupState.RESTORING, GroupState.LOST)} "
    f"AND {UNDELETED_GROUP_SQL})"
)

#: Whether a queued turn waits for the host of its chat, which was removed from the pool. No other
#: turn waits for that host, so it says nothing about the pool.
HOST_REMOVED_SQL = (
    f"COALESCE({TIED_TO_HOST_SQL} AND {REMOVED_HOST_SQL.format(host='g.host')}, FALSE)"
)


def host_claim_ceiling(slots_total: int | None, slots_desired: int | None) -> int | None:
    """The concurrency a host may be asked for: the lower of its two numbers.

    ``slots_total`` is the limit the host says it is serving and
    ``slots_desired`` what an operator asked for. The lower one makes a change
    safe both ways: a raise waits for the host to confirm it, and a cut stops
    admitting at once. ``None`` means unmetered.
    """
    bounds = [bound for bound in (slots_total, slots_desired) if bound is not None]
    return min(bounds) if bounds else None


def host_slots_exhausted(row: Any) -> bool:
    """Whether a host row holds every slot its effective ceiling allows."""
    ceiling = host_claim_ceiling(row.get("slots_total"), row.get("slots_desired"))
    return ceiling is not None and row["slots_used"] >= ceiling


async def release_host_slot(conn: Any, host: str | None) -> None:
    """Give one slot back, and never take the count below zero.

    Called once per attempt, in the transaction that moved it out of ``running``.
    """
    if host is None:
        return
    await conn.execute(
        "UPDATE agent_runner_hosts SET slots_used = slots_used - 1 "
        "WHERE host = $1 AND slots_used > 0",
        host,
    )


async def cancel_enroll_tokens(conn: Any, hosts: list[str]) -> None:
    """Delete every enrollment token issued for ``hosts``, spent or not.

    Any left in place would let a removed machine enrol itself again under the
    removed name, or replace a server whose setup has just finished. Spent ones
    go too: registration looks for its spent row again under the compute fence
    (``register_host``), which every caller holds exclusively, so one spent just
    before the caller committed changes nothing.
    A caller that takes the host rows takes them first; the tokens come after.
    """
    await conn.execute(
        "DELETE FROM agent_host_enroll_tokens "
        "WHERE host = ANY($1::text[]) OR consumed_host = ANY($1::text[])",
        hosts,
    )


async def revoke_host_credentials(conn: Any, hosts: list[str]) -> None:
    """Disable execution identities without deleting hosts or provider machines.

    Shared by Host Remove and a committed resource release. Callers own
    admission locks and busy/retention policy, and take the rows this writes
    below the host rows first (:func:`lock_hosts_for_revocation`, or Host
    Remove itself). The machine's enrollment tokens and the leases of the work
    it holds end with its credential.
    """
    await conn.execute(
        "UPDATE agent_runner_hosts "
        "SET status='disabled',credential_hash=NULL,drain_fence_token=NULL,"
        "drain_fence_status_before=NULL,drain_fence_active=FALSE,removal_requested_at=NULL "
        "WHERE host=ANY($1::text[])",
        hosts,
    )
    await cancel_enroll_tokens(conn, hosts)
    await end_host_leases(conn, hosts)
    await release_covered_sandboxes(conn, hosts)


async def end_host_leases(conn: Any, hosts: list[str]) -> None:
    """Bring forward the expiry of every lease the machines named ``hosts`` hold.

    Their running attempts' and their hot residencies', so from this commit on
    no fenced write, heartbeat, renewal or tool call succeeds for them. Nothing
    is superseded or released here; the reaper's next pass does that.
    ``LEAST`` so an already-lapsed lease is never pushed back out. Callers
    hold the rows :func:`lock_hosts_for_revocation` takes, in its order.
    """
    await conn.execute(
        "UPDATE agent_attempts SET lease_expires_at = LEAST(lease_expires_at, NOW()) "
        "WHERE host_id = ANY($1::text[]) AND status = 'running'",
        hosts,
    )
    await conn.execute(
        """
        UPDATE agent_thread_sandbox_memberships m
        SET residency_lease_expires_at = LEAST(m.residency_lease_expires_at, NOW())
        FROM agent_sandboxes g
        WHERE g.id = m.sandbox_id AND g.host = ANY($1::text[])
          AND m.residency_status = 'hot'
        """,
        hosts,
    )


async def lock_revocation_rows(conn: Any, hosts: list[str]) -> None:
    """Lock what revoking ``hosts`` reads and writes below their host rows.

    Taken before the host rows: the hot memberships whose residency leases the
    revocation ends, then every undeleted group the hosts hold. A removal's
    decision and its hand-over then see the same groups: a workspace request
    that fenced a covered group between the two would leave it on the revoked
    host with no checkpoint to move it.
    """
    await conn.execute(
        """
        SELECT m.thread_id FROM agent_thread_sandbox_memberships m
        JOIN agent_sandboxes g ON g.id = m.sandbox_id
        WHERE g.host = ANY($1::text[]) AND m.residency_status = 'hot'
        ORDER BY m.thread_id
        FOR UPDATE OF m
        """,
        hosts,
    )
    await conn.execute(
        "SELECT g.id FROM agent_sandboxes g WHERE g.host = ANY($1::text[]) "
        f"AND {UNDELETED_GROUP_SQL} ORDER BY g.id FOR UPDATE",
        hosts,
    )


async def lock_hosts_for_revocation(conn: Any, hosts: list[str]) -> None:
    """Lock what revoking ``hosts`` writes, the host rows last.

    Their running attempts, then their memberships and groups
    (:func:`lock_revocation_rows`), then the host rows: the order of every
    writer that ends an attempt, which gives its slot back on the host row last.
    """
    await conn.execute(
        "SELECT id FROM agent_attempts WHERE host_id = ANY($1::text[]) AND status = 'running' "
        "ORDER BY id FOR UPDATE",
        hosts,
    )
    await lock_revocation_rows(conn, hosts)
    await conn.execute(
        "SELECT host FROM agent_runner_hosts WHERE host = ANY($1::text[]) ORDER BY host FOR UPDATE",
        hosts,
    )


#: Whether checkpoint ``c`` records that chat ``m`` had run no turn since the Fork
#: that made it. The host learns the turn such a chat was copied up to only with its
#: next manifest, so a stop before that records the chat without a settled turn. The
#: Fork must be of the checkpoint's own container, or have made it, and ``m`` still at the turn it copied.
_UNTOUCHED_FORK_SQL = """(
    c.members @> jsonb_build_array(
        jsonb_build_object(
            'thread_id', m.thread_id,
            'native_session_id', m.native_session_id,
            'last_settled_job_id', NULL
        )
    )
    AND EXISTS (
        SELECT 1 FROM agent_session_forks f
        WHERE f.target_thread_id = m.thread_id
          AND f.target_anchor_job_id = m.last_settled_job_id
          AND (
              (f.sandbox_id = c.sandbox_id AND f.sandbox_generation = c.generation
               AND f.container_id = c.container_id)
              -- Or of the sandbox the Fork made for the chat.
              OR (f.host_receipt #>> '{copy,sandbox_id}' = c.sandbox_id AND c.generation = 1
                  AND f.host_receipt #>> '{copy,container_id}' = c.container_id)
          )
    )
)"""

#: Whether the turn of job ``j`` was cut short: its ``stop_reason`` says so whoever ends it.
INTERRUPTED_JOB_SQL = f"COALESCE(POSITION('{RUN_INTERRUPTED}' IN j.stop_reason), 0) > 0"

#: Whether checkpoint ``c`` records chat ``m``, whose last run was cut short, as it was before that
#: run. A sandbox manager that ended with the run was never told of it, so the next one names the
#: run before, or none. The checkpoint still holds what the run left: the caller has seen that it
#: was taken of the stopped container under the start fence of the last request that may have
#: started one, and the run's own reservation raised that fence. The session to go on from is the
#: one this database recorded with the interruption.
_CUT_SHORT_SQL = f"""(
    c.members @> jsonb_build_array(jsonb_build_object('thread_id', m.thread_id))
    AND EXISTS (
        SELECT 1 FROM agent_jobs j
        WHERE j.id = m.last_settled_job_id AND {INTERRUPTED_JOB_SQL}
    )
)"""

#: Whether stopped group ``g`` moves through its checkpoint: the restore point
#: of exactly this container, generation and start, taken from an image another
#: host can pull, recording every member's last settled turn (or that it is an
#: ``_UNTOUCHED_FORK_SQL`` or ``_CUT_SHORT_SQL``), with no fork or turn in flight. A lost chat has no
#: context left to move, and the host can name the turn that lost it as settled: it
#: hears of an interrupted run before this database gives the chat up. Every hand-over,
#: and every count of what a hand-over would leave behind, uses this one condition.
COVERED_GROUP_SQL = f"""(
    g.state = {GroupState.STOPPED.sql}
    AND {UNDELETED_GROUP_SQL}
    AND g.stop_requested_at IS NULL
    AND EXISTS (
        SELECT 1 FROM agent_sandbox_checkpoints c
        WHERE c.id = g.restore_checkpoint_id
          AND c.sandbox_id = g.id AND c.host = g.host
          AND c.generation = g.generation AND c.container_id = g.container_id
          AND c.start_seq = g.start_seq
          AND c.base_image = g.sandbox_image_digest
          AND c.base_image ~ '{PULLABLE_IMAGE_PATTERN}'
          AND NOT EXISTS (
              SELECT 1 FROM agent_thread_sandbox_memberships m
              WHERE m.sandbox_id = g.id
                AND (
                    m.fork_operation_id IS NOT NULL
                    OR m.active_attempt_id IS NOT NULL
                    OR (
                        m.native_session_id IS NOT NULL
                        AND m.resident_slot_id IS NOT NULL
                        AND m.context_status <> 'lost'
                        AND NOT c.members @> jsonb_build_array(
                            jsonb_build_object(
                                'thread_id', m.thread_id,
                                'last_settled_job_id', m.last_settled_job_id
                            )
                        )
                        AND NOT {_UNTOUCHED_FORK_SQL}
                        AND NOT {_CUT_SHORT_SQL}
                    )
                )
          )
    )
)"""

#: When the machine of host row ``{host}`` last reported or, since registering clears its heartbeat,
#: last registered. A row no machine registered for has the time it was made.
HOST_HEARD_AT_SQL = "COALESCE({host}.last_heartbeat_at, {host}.last_seen_at)"


#: A chat of group ``g`` has a turn running: a live Host may have claimed it
#: before its hold began, and that turn reserves the group only after the claim.
GROUP_TURN_CLAIMED_SQL = """EXISTS (
    SELECT 1 FROM agent_thread_sandbox_memberships claimed
    JOIN agent_jobs j ON j.thread_id = claimed.thread_id
    WHERE claimed.sandbox_id = g.id AND j.state = 'running'
)"""

#: A stopped group ``g`` of a Host silent that long, which another Host may take
#: at its claim: its checkpoint covers it, and no turn of its chats is running.
#: Nothing changes until such a claim, so a Host that returns first, or is the
#: only one, simply continues with its own container.
SILENT_HOST_GROUP_SQL = f"""(
    {COVERED_GROUP_SQL}
    AND NOT {GROUP_TURN_CLAIMED_SQL}
    AND EXISTS (
        SELECT 1 FROM agent_runner_hosts silent
        WHERE silent.host = g.host
          AND {HOST_HEARD_AT_SQL.format(host="silent")}
              < NOW() - make_interval(secs => {SILENT_HOST_HANDOVER_SECONDS})
    )
)"""


async def take_silent_host_group(conn: Any, *, sandbox_id: str, claimant: str) -> bool:
    """Hand one stopped group of a long-silent Host to the Host claiming it.

    The group becomes ``cold`` inside the claim that restores it, so it moves
    only when another Host actually takes it (``SILENT_HOST_GROUP_SQL``). The
    silent Host keeps its credential: it may only be partitioned, and an
    administrator decides whether it is gone. If it returns, the group is no
    longer its own. The caller holds the group row.
    """
    taken = await conn.fetchval(
        f"""
        UPDATE agent_sandboxes g
        SET state = {GroupState.COLD.sql}, restore_attempts = 0, restore_attempt_id = NULL,
            checkpoint_invalid_reports = '{{}}', idle_deadline = NULL, updated_at = NOW()
        WHERE g.id = $1 AND g.host IS DISTINCT FROM $2 AND {SILENT_HOST_GROUP_SQL}
        RETURNING TRUE
        """,
        sandbox_id,
        claimant,
    )
    return bool(taken)


async def release_covered_sandboxes(
    conn: Any,
    hosts: list[str],
    *,
    sandbox_ids: list[str] | None = None,
    live_host: bool = False,
) -> list[str]:
    """Hand every stopped group a checkpoint covers to whichever host claims it.

    Such a group (``COVERED_GROUP_SQL``) becomes ``cold``: the next turn of any
    of its chats is claimed by a restore-capable host and recreated there.
    Everything else stays bound to its host.

    ``sandbox_ids`` limits the hand-over to those groups. ``live_host`` is for a
    Host that still runs, as one moving out does: it may have claimed a chat's
    next turn before its hold began, and that turn reserves the group only
    after the claim, so such a group is not handed over. Callers lock the
    candidate groups first, so this statement's snapshot sees every claim a
    group's row lock waited for.
    """
    rows = await conn.fetch(
        f"""
        UPDATE agent_sandboxes g
        SET state = {GroupState.COLD.sql}, restore_attempts = 0, restore_attempt_id = NULL,
            checkpoint_invalid_reports = '{{}}', idle_deadline = NULL, updated_at = NOW()
        WHERE g.host = ANY($1::text[])
          AND ($2::text[] IS NULL OR g.id = ANY($2::text[]))
          AND {COVERED_GROUP_SQL}
          AND (NOT $3::boolean OR NOT {GROUP_TURN_CLAIMED_SQL})
        RETURNING g.id
        """,
        hosts,
        sandbox_ids,
        live_host,
    )
    return [str(row["id"]) for row in rows]


async def lock_and_release_covered_sandboxes(conn: Any, hosts: list[str]) -> list[str]:
    """Take the groups that :func:`release_covered_sandboxes` hands on in id order, then do so.

    The update alone locks them in the order of its plan. The caller holds none of the hosts'
    groups yet, or every undeleted one (:func:`lock_revocation_rows`).
    """
    covered = await conn.fetch(
        f"SELECT g.id FROM agent_sandboxes g WHERE g.host = ANY($1::text[]) "
        f"AND {COVERED_GROUP_SQL} ORDER BY g.id FOR NO KEY UPDATE OF g",
        hosts,
    )
    if not covered:
        return []
    return await release_covered_sandboxes(
        conn, hosts, sandbox_ids=[str(row["id"]) for row in covered]
    )


async def release_late_covered_sandboxes(conn: Any) -> list[str]:
    """Hand on the covered groups of hosts that were already revoked.

    A heartbeat authenticated just before its host was revoked can still be
    writing when the revocation commits. A checkpoint it carries then lands
    after :func:`release_covered_sandboxes` looked, and covers a stopped group
    bound to a host that will never beat again.
    """
    hosts = [
        str(row["host"])
        for row in await conn.fetch(
            f"""
            SELECT h.host FROM agent_runner_hosts h
            WHERE h.credential_hash IS NULL AND h.status = 'disabled'
              AND EXISTS (
                  SELECT 1 FROM agent_sandboxes g
                  WHERE g.host = h.host AND g.state = {GroupState.STOPPED.sql}
                    AND g.restore_checkpoint_id IS NOT NULL
              )
            ORDER BY h.host
            """
        )
    ]
    return await lock_and_release_covered_sandboxes(conn, hosts) if hosts else []


#: Whether group ``g`` has a recorded checkpoint to be restored from, which
#: ``COVERED_GROUP_SQL`` checked when it handed the group over.
RESTORE_POINT_SQL = """EXISTS (
    SELECT 1 FROM agent_sandbox_checkpoints c
    WHERE c.id = g.restore_checkpoint_id AND c.sandbox_id = g.id
      AND c.state IN ('reported', 'verified')
)"""

#: Whether a claim can restore group ``g`` from its checkpoint: not while archives are off.
_CAN_RESTORE_SQL = f"""({RESTORE_POINT_SQL} AND EXISTS (
    SELECT 1 FROM agent_runner_policy archives
    WHERE (archives.sandbox_archive_settings->>'enabled')::boolean
))"""

#: Whether membership ``awaiting_member`` kept the context that a restore brings back.
_KEPT_CONTEXT_SQL = (
    "(awaiting_member.context_status <> 'lost' AND awaiting_member.native_state <> 'lost')"
)

#: Whether chat ``awaiting`` still has an owner: neither it nor its owner's account is deleted.
_OWNED_CHAT_SQL = """(awaiting.deleted_at IS NULL AND NOT EXISTS (
    SELECT 1 FROM agent_local_accounts closed
    WHERE closed.id = awaiting.user_id AND closed.status = 'deleted'
))"""

#: Whether a message could still continue a chat of group ``g`` once the group is restored.
CONTINUABLE_GROUP_SQL = f"""EXISTS (
    SELECT 1 FROM agent_thread_sandbox_memberships awaiting_member
    JOIN agent_threads awaiting ON awaiting.id = awaiting_member.thread_id
    WHERE awaiting_member.sandbox_id = g.id AND {_OWNED_CHAT_SQL} AND {_KEPT_CONTEXT_SQL}
)"""

#: What a chat still waits for from group ``g``, which records no container, or NULL. ``restore``:
#: another try to restore it from its checkpoint. ``turn``: a queued message, which runs once the
#: group is restored or its host makes the first container. An administrator may not delete the group
#: meanwhile. A lost group is tried no more, and a removed host makes no container.
#:
#: A deleted chat waits for nothing. Neither does one of a deleted account, whose erasure needs its
#: sandboxes gone, nor one that lost its context, which no claim takes. A lost group lost every
#: chat's context, so there a queued message alone counts.
AWAITED_GROUP_SQL = f"""CASE WHEN {UNCONTAINED_GROUP_SQL} THEN (
    SELECT CASE
        WHEN g.state = {GroupState.COLD.sql} THEN CASE WHEN {_CAN_RESTORE_SQL} THEN 'restore' END
        WHEN bool_or(EXISTS (
            SELECT 1 FROM agent_jobs waiting
            WHERE waiting.thread_id = awaiting.id AND waiting.state = 'queued'
        )) AND (
            {_CAN_RESTORE_SQL}
            OR (g.state <> {GroupState.LOST.sql} AND NOT {REMOVED_HOST_SQL.format(host="g.host")})
        ) THEN 'turn'
    END
    FROM agent_thread_sandbox_memberships awaiting_member
    JOIN agent_threads awaiting ON awaiting.id = awaiting_member.thread_id
    WHERE awaiting_member.sandbox_id = g.id AND {_OWNED_CHAT_SQL}
      AND (g.state = {GroupState.LOST.sql} OR {_KEPT_CONTEXT_SQL})
    HAVING COUNT(*) > 0
) END"""

#: Whether group ``g`` was handed over and lives in its checkpoint.
HANDED_OVER_GROUP_SQL = f"(g.state = {GroupState.COLD.sql} AND {RESTORE_POINT_SQL})"

#: Whether the host that group ``g`` names still holds it: not deleted, nor handed over,
#: which leaves the name of the host it last ran on.
RETAINED_GROUP_SQL = (
    f"(g.deletion_state <> {DeletionState.DELETED.sql} AND NOT {HANDED_OVER_GROUP_SQL})"
)

#: Whether the container that host ``$1`` holds for group ``g`` under
#: generation ``x.generation`` and Docker id ``x.container_id`` may be removed
#: now: nothing will ever start it again, and the group's data no longer
#: depends on it.
#:
#: It never starts again once the group is past its generation (generations
#: only grow, and every start is fenced by one), or is ``cold`` here under that
#: generation and names that container or none: a ``cold`` group is refused
#: every start, and the claim that ends it raises the generation.
#:
#: The data lives elsewhere once a newer generation has a container, or while
#: the group waits for a restore from a recorded checkpoint. That can end: a
#: group whose last restore fails becomes ``lost``, and a ``lost`` group is
#: never matched, since the container may be the only good copy. So a removal
#: acts only on what :func:`authorize_superseded_removals` recorded, under the
#: group's row lock, before the group became ``lost``. A group being deleted
#: belongs to its deletion.
SUPERSEDED_CONTAINER_SQL = f"""(
    g.deletion_state = {DeletionState.DELETED.sql}
    OR (
        g.state <> {GroupState.LOST.sql}
        AND g.deletion_state NOT IN {sql_list(DeletionState.PENDING, DeletionState.ARCHIVED)}
        AND (
            g.generation > x.generation
            OR (
                g.state = {GroupState.COLD.sql} AND g.host = $1 AND g.generation = x.generation
                AND (g.container_id IS NULL OR g.container_id = x.container_id)
            )
        )
        AND (
            (
                g.state NOT IN {sql_list(GroupState.COLD, GroupState.RESTORING)}
                AND g.container_id IS NOT NULL
            )
            OR (
                g.state IN {sql_list(GroupState.COLD, GroupState.RESTORING)}
                AND {RESTORE_POINT_SQL}
            )
        )
    )
)"""


def superseded_removal_request_id(host: str, container: dict[str, Any]) -> str:
    """The one request id a removal of ``container`` from ``host`` is ever sent under."""
    identity = [host, container["sandbox_id"], container["generation"], container["container_id"]]
    return "superseded-" + hashlib.sha256(json.dumps(identity).encode()).hexdigest()


#: Container ``x`` on host ``$1`` belongs to sandbox ``g`` of a closed account, and the sandbox is
#: deleted, or lives on another host. Nobody can continue from it, so the last good copy goes too.
ERASED_COPY_SQL = f"""(
    EXISTS (SELECT 1 FROM agent_local_accounts closed
            WHERE closed.id = g.user_id AND closed.status = 'deleted')
    AND (g.deletion_state = {DeletionState.DELETED.sql} OR g.host <> $1)
)"""


async def superseded_containers(
    conn: Any, host: str, containers: list[dict[str, Any]], rule: str = SUPERSEDED_CONTAINER_SQL
) -> list[dict[str, Any]]:
    """Of the chat containers ``host`` reports, those ``rule`` matches.

    ``containers`` carries each container's ``sandbox_id``, ``generation``,
    ``container_id`` and ``origin_thread_id`` as the host's Sandbox Manager
    reported them; the group's own origin thread must be the one reported.
    A read only: a removal acts on :func:`authorize_superseded_removals`.
    """
    if not containers:
        return []
    rows = await conn.fetch(
        f"""
        SELECT x.sandbox_id, x.generation, x.container_id, x.origin_thread_id
        FROM unnest($2::text[], $3::bigint[], $4::text[], $5::text[])
            AS x(sandbox_id, generation, container_id, origin_thread_id)
        JOIN agent_sandboxes g
            ON g.id = x.sandbox_id AND g.origin_thread_id = x.origin_thread_id
        WHERE {rule}
        ORDER BY x.sandbox_id, x.container_id
        """,
        host,
        [str(item["sandbox_id"]) for item in containers],
        [int(item["generation"]) for item in containers],
        [str(item["container_id"]) for item in containers],
        [str(item["origin_thread_id"]) for item in containers],
    )
    return [
        {
            "sandbox_id": str(row["sandbox_id"]),
            "generation": int(row["generation"]),
            "container_id": str(row["container_id"]),
            "origin_thread_id": str(row["origin_thread_id"]),
        }
        for row in rows
    ]


async def authorize_superseded_removals(
    conn: Any,
    host: str,
    containers: list[dict[str, Any]],
    operation_id: str | None,
    rule: str = SUPERSEDED_CONTAINER_SQL,
) -> list[dict[str, Any]]:
    """Record which of the containers ``host`` reports may be removed; return what to remove.

    Each is decided under its group's row lock, which every transition to
    ``lost`` also takes: either the group became ``lost`` first and nothing is
    authorized, or the authorization is recorded first and stands, since the
    removal may already have run. Also returned are the containers authorized
    before that the host still reports, and every removal on ``host`` not yet
    confirmed: one the host carried out whose answer was lost no longer shows,
    and only its receipt completes it. The caller holds a transaction.
    """
    if not containers:
        return await _authorized_removals(conn, host, [])
    await conn.execute(
        "SELECT id FROM agent_sandboxes WHERE id = ANY($1::text[]) ORDER BY id FOR SHARE",
        sorted({str(item["sandbox_id"]) for item in containers}),
    )
    eligible = await superseded_containers(conn, host, containers, rule)
    if eligible:
        await conn.execute(
            """
            INSERT INTO agent_superseded_container_removals
                (request_id, host, sandbox_id, origin_thread_id, generation, container_id,
                 operation_id)
            SELECT x.request_id, $1, x.sandbox_id, x.origin_thread_id, x.generation,
                   x.container_id, $7
            FROM unnest($2::text[], $3::text[], $4::text[], $5::bigint[], $6::text[])
                AS x(request_id, sandbox_id, origin_thread_id, generation, container_id)
            ON CONFLICT DO NOTHING
            """,
            host,
            [superseded_removal_request_id(host, item) for item in eligible],
            [item["sandbox_id"] for item in eligible],
            [item["origin_thread_id"] for item in eligible],
            [item["generation"] for item in eligible],
            [item["container_id"] for item in eligible],
            operation_id,
        )
    return await _authorized_removals(conn, host, containers)


async def _authorized_removals(
    conn: Any, host: str, containers: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The recorded removals on ``host`` of ``containers``, and those not yet confirmed."""
    rows = await conn.fetch(
        """
        SELECT r.request_id, r.sandbox_id, r.generation, r.container_id, r.origin_thread_id
        FROM agent_superseded_container_removals r
        WHERE r.host = $1 AND (
            r.removed_at IS NULL
            OR EXISTS (
                SELECT 1
                FROM unnest($2::text[], $3::bigint[], $4::text[], $5::text[])
                    AS x(sandbox_id, generation, container_id, origin_thread_id)
                WHERE r.sandbox_id = x.sandbox_id AND r.generation = x.generation
                  AND r.container_id = x.container_id
                  AND r.origin_thread_id = x.origin_thread_id
            )
        )
        ORDER BY r.sandbox_id, r.container_id
        """,
        host,
        [str(item["sandbox_id"]) for item in containers],
        [int(item["generation"]) for item in containers],
        [str(item["container_id"]) for item in containers],
        [str(item["origin_thread_id"]) for item in containers],
    )
    return [
        {
            "request_id": str(row["request_id"]),
            "sandbox_id": str(row["sandbox_id"]),
            "generation": int(row["generation"]),
            "container_id": str(row["container_id"]),
            "origin_thread_id": str(row["origin_thread_id"]),
        }
        for row in rows
    ]


#: Whether host ``{host}`` has been revoked (:func:`revoke_host_credentials`)
#: and not enrolled again. ``{host}`` names the host column or parameter.
REVOKED_HOST_SQL = """EXISTS (
    SELECT 1 FROM agent_runner_hosts revoked
    WHERE revoked.host = {host}
      AND revoked.credential_hash IS NULL AND revoked.status = 'disabled'
)"""


# A Host whose server is being replaced: it stops on one node and enrolls again on another.
# ``{host}`` names the Host column.
CHANGING_NODE_SQL = """EXISTS (
    SELECT 1 FROM agent_host_admission_holds node_move
    WHERE node_move.host = {host} AND node_move.purpose = 'rotation'
)"""


_SERVER_ENDED = "observed_state IN ('terminated','absent')"


# A Host that is silent by plan: its provider ended the server that is being released, a move
# stopped the Host to start it on another server, or its server belongs to the auto-scaling pool
# and reached the end of its lease. A release that still waits is no such plan: until then the
# server runs, and may hold the only copy of a workspace. ``{host}`` names the Host column.
SILENT_BY_PLAN_SQL = f"""(EXISTS (
    SELECT 1 FROM agent_host_admission_holds ending
    LEFT JOIN agent_compute_allocations released ON released.id = ending.allocation_id
    LEFT JOIN agent_compute_operations move ON move.id = ending.source_id
    WHERE ending.host = {{host}} AND (
        (ending.purpose = 'retirement' AND released.{_SERVER_ENDED})
        OR (ending.purpose = 'rotation'
            AND 'true' IN (move.result->>'source_stopping', move.result->>'source_stopped'))
    )
) OR EXISTS (
    SELECT 1 FROM agent_runner_hosts pooled
    JOIN agent_compute_nodes pooled_node ON pooled_node.id = pooled.compute_node_id
    JOIN agent_cloudlab_autoscaling_members member
        ON member.allocation_id = pooled_node.allocation_id
    JOIN agent_compute_allocations server ON server.id = member.allocation_id
    WHERE pooled.host = {{host}} AND server.expires_at <= NOW()
))"""


#: Marks the acquisition of a replacement that its Host moved to: what it has is no copy any more.
#: Kept there because the move's own record goes with the old server's.
HOST_MOVED_IN = "host_moved_in"
#: The servers that a move of a ``host`` left with a copy of its files, and that have not ended:
#: a replacement that got a copy, also one that was given up or kept as a server of its own, and an
#: old server that was not wiped. The host is not on them. What was deleted ``since`` the move
#: began may be in the copy.
COPIED_SERVERS_SQL = f"""(
    SELECT copied.* FROM (
        SELECT server.slot_host AS host, server.id, server.name, acquired.created_at AS since
        FROM agent_compute_allocations server
        JOIN agent_compute_operations acquired
            ON acquired.allocation_id = server.id AND acquired.kind = 'acquire'
        WHERE NOT server.{_SERVER_ENDED} AND acquired.result->>'copy_started' = 'true'
          AND acquired.result->>'{HOST_MOVED_IN}' IS DISTINCT FROM 'true'
          AND NOT EXISTS (
              SELECT 1 FROM agent_compute_operations left_by
              WHERE left_by.allocation_id = server.id AND left_by.kind = 'rotate'
                AND left_by.result->>'source_wiped' = 'true'
          )
        UNION ALL
        SELECT moved.result->'slot'->>'host', server.id, server.name, moved.created_at
        FROM agent_compute_allocations server
        JOIN agent_compute_operations moved
            ON moved.allocation_id = server.id AND moved.kind = 'rotate'
        WHERE NOT server.{_SERVER_ENDED} AND moved.result->>'rebound' = 'true'
          AND moved.result->>'source_wiped' IS DISTINCT FROM 'true'
    ) copied
    WHERE NOT EXISTS (
        SELECT 1 FROM agent_runner_hosts there
        JOIN agent_compute_nodes there_node ON there_node.id = there.compute_node_id
        WHERE there.host = copied.host AND there_node.allocation_id = copied.id
    )
)"""
#: Whether a move of host ``{host}`` may have its containers on a server other than its own. It no
#: longer does once the old server and every replacement have ended, also while the move still waits
#: for an administrator and holds the host.
MOVE_KEEPS_FILES_SQL = f"""(EXISTS (
    SELECT 1 FROM {COPIED_SERVERS_SQL} elsewhere WHERE elsewhere.host = {{host}}
) OR EXISTS (
    SELECT 1 FROM agent_host_admission_holds node_move
    WHERE node_move.host = {{host}} AND node_move.purpose = 'rotation'
      AND NOT EXISTS (
          SELECT 1 FROM agent_compute_operations move
          JOIN agent_compute_allocations old ON old.id = move.allocation_id
          WHERE move.id = node_move.source_id AND old.{_SERVER_ENDED}
            AND NOT EXISTS (
                SELECT 1 FROM agent_compute_allocations replacement
                WHERE (replacement.predecessor_id = old.id
                       OR replacement.id = move.result->'candidate'->>'id')
                  AND NOT replacement.{_SERVER_ENDED}
            )
      )
))"""


#: Whether host ``{host}`` runs on a machine its provider confirmed
#: ``terminated`` and has been silent for ``{quiet}`` seconds. While the host changes servers this
#: is false: the server it moves to may hold copies of its containers already.
RECLAIMED_HOST_SQL = f"""(NOT {MOVE_KEEPS_FILES_SQL} AND EXISTS (
    SELECT 1 FROM agent_runner_hosts reclaimed
    JOIN agent_compute_nodes reclaimed_node ON reclaimed_node.id = reclaimed.compute_node_id
    JOIN agent_compute_allocations reclaimed_machine
        ON reclaimed_machine.id = reclaimed_node.allocation_id
    WHERE reclaimed.host = {{host}}
      AND reclaimed_machine.observed_state = 'terminated'
      AND (reclaimed.last_heartbeat_at IS NULL
           OR reclaimed.last_heartbeat_at < NOW() - make_interval(secs => {{quiet}}))
))"""


#: Whether host ``{host}`` is gone: no longer registered (forgotten), removed
#: from the pool (``disabled``, a sink: its credential was revoked), or silent
#: for :data:`SILENT_HOST_HANDOVER_SECONDS`. ``{host}`` names the host column
#: or parameter.
#:
#: An administrator may delete a ``cold`` group that still names such a host
#: without asking it anything. That is a rule for when to stop waiting for the
#: host, not a fence: nothing starts a ``cold`` group on that host.
GONE_HOST_SQL = f"""NOT EXISTS (
    SELECT 1 FROM agent_runner_hosts present
    WHERE present.host = {{host}} AND present.status <> '{HOST_DISABLED}'
      AND {HOST_HEARD_AT_SQL.format(host="present")}
          >= NOW() - make_interval(secs => {SILENT_HOST_HANDOVER_SECONDS})
)"""


#: Whether group ``g``, which only its checkpoint holds or which records no container, is deleted
#: without asking the host it names.
DELETED_WITHOUT_HOST_SQL = (
    f"(({UNCONTAINED_GROUP_SQL} AND {REMOVED_HOST_SQL.format(host='g.host')}) "
    f"OR (g.state = {GroupState.COLD.sql} AND {GONE_HOST_SQL.format(host='g.host')}))"
)


async def refuse_start_on_revoked_host(conn: Any, group: Any) -> str | None:
    """Refuse to start ``group`` on a revoked host; ``None`` lets the start go ahead.

    For a caller about to start a stopped container, which holds the group's
    row lock and passes its ``id``, ``state`` and ``host``. Read after that
    lock, the host's revocation is the one any handover of the group saw.

    A revoked host never reports a stop again, so a start there would end the
    cover of the checkpoint that moves the group, for good. A group one already
    covers is handed on now (``"cold"``); any other stays unstarted, so that a
    checkpoint still in flight covers it when it lands (``"host_revoked"``).
    """
    if group["state"] in ("cold", "restoring") or not await conn.fetchval(
        "SELECT " + REVOKED_HOST_SQL.format(host="$1"), group["host"]
    ):
        return None
    if await release_covered_sandboxes(conn, [str(group["host"])], sandbox_ids=[str(group["id"])]):
        return "cold"
    return "host_revoked"


# A Host moving out, in its lease window or because an administrator removes
# it: no claims, and each group stopped and handed to another Host through its
# checkpoint. ``{host}`` names the Host column.
MOVING_OUT_HOST_SQL = """(EXISTS (
    SELECT 1 FROM agent_host_admission_holds move_out
    WHERE move_out.host = {host} AND move_out.purpose = 'move_out'
) OR EXISTS (
    SELECT 1 FROM agent_runner_hosts removing
    WHERE removing.host = {host} AND removing.removal_requested_at IS NOT NULL
      AND removing.removal_moves_out
))"""


async def moving_out_hosts(conn: Any) -> list[str]:
    """Every enrolled Host now moving its groups out."""
    rows = await conn.fetch(
        "SELECT h.host FROM agent_runner_hosts h "
        "WHERE h.credential_hash IS NOT NULL AND "
        + MOVING_OUT_HOST_SQL.format(host="h.host")
        + " ORDER BY h.host"
    )
    return [str(row["host"]) for row in rows]
