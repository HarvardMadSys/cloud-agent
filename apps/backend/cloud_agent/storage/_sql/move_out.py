"""Whether a leaving Host's groups can move out through their checkpoints.

Shared by the lease-driven move-out hold and an administrator's removal. Both
call it inside a transaction that holds the exclusive compute topology fence,
so two Hosts leaving together cannot each count on the other as a target.
"""

from __future__ import annotations

import json
from typing import Any

from cloud_agent.domain.execution_profiles import KATA_RUNTIME, ExecutionProfile
from cloud_agent.domain.sandbox_group import GroupState, sql_list
from cloud_agent.sandbox_archive.sandbox_archive_credentials import stored_archive_policy
from cloud_agent.storage._sql.compute_admission import host_compute_admission
from cloud_agent.storage._sql.hosts import COVERED_GROUP_SQL, UNDELETED_GROUP_SQL
from cloud_agent.storage._sql.sandbox import member_turn_running
from cloud_agent_shared.sandbox_restore import PULLABLE_IMAGE_PATTERN
from cloud_agent_shared.shared_protocol import (
    SHARED_SANDBOX_CAPABILITY,
    SHARED_SANDBOX_RUNTIME_PINS,
)

#: A leaving Host must have beaten this recently to stop and capture its groups, and another to
#: take them.
_LIVE_HEARTBEAT_SECONDS = 120


async def move_out_possible(conn: Any, leaving: list[str], *, need_target: bool) -> bool:
    """Whether ``leaving`` can stop its groups into checkpoints another Host restores."""
    return await move_out_blocker(conn, leaving, need_target=need_target) is None


async def move_out_blocker(conn: Any, leaving: list[str], *, need_target: bool) -> str | None:
    """Why ``leaving`` cannot stop its groups into checkpoints another Host restores.

    ``None`` means it can. Archives and checkpoints must be on, and every
    leaving Host alive and capturing on the current archive revision. With
    ``need_target``, another Host must also pass the claim's own admission for
    new groups now, and run the Kata runtime when an ``untrusted-kata-v1``
    group would move. The reason is a fixed code an operator alert can name,
    never remote output.
    """
    if not leaving:
        return "no_host"
    policy = await conn.fetchrow(
        "SELECT sandbox_archive_settings, sandbox_archive_revision FROM agent_runner_policy WHERE id"
    )
    if policy is None:
        return "archives_disabled"
    try:
        archive = stored_archive_policy(policy)
    except ValueError:
        return "archives_disabled"
    if not archive.enabled:
        return "archives_disabled"
    if not archive.checkpoints_enabled:
        return "checkpoints_disabled"
    hosts = await conn.fetch(
        """SELECT sandbox_archive_settings_applied_revision,
                  credential_hash IS NOT NULL AS enrolled,
                  last_heartbeat_at > NOW() - make_interval(secs => $2) AS alive
           FROM agent_runner_hosts WHERE host = ANY($1::text[])""",
        leaving,
        _LIVE_HEARTBEAT_SECONDS,
    )
    if len(hosts) != len(set(leaving)) or any(
        not host["enrolled"] or not host["alive"] for host in hosts
    ):
        return "host_offline"
    if any(host["sandbox_archive_settings_applied_revision"] != archive.revision for host in hosts):
        return "archive_settings_not_applied"
    if need_target and not await _restore_target(conn, leaving, archive.revision):
        return "no_restore_target"
    return None


async def checkpoints_can_leave(conn: Any, leaving: list[str]) -> bool:
    """Whether another Host now restores the groups of ``leaving`` a checkpoint covers.

    They need nothing of a leaving Host, which may be offline.
    """
    policy = await conn.fetchrow(
        "SELECT sandbox_archive_settings, sandbox_archive_revision FROM agent_runner_policy WHERE id"
    )
    try:
        archive = stored_archive_policy(policy)
    except ValueError:
        return False
    return archive.enabled and await _restore_target(conn, leaving, archive.revision)


async def _restore_target(conn: Any, leaving: list[str], revision: int) -> bool:
    """Whether a Host outside ``leaving`` may take their movable groups now.

    It beats, takes turns, and passes what its row can show of the claim's own checks: the
    archive revision, the runtime of the sandboxes and the versions of the Agent CLIs. No Host
    reports its processor architecture.
    """
    untrusted = await conn.fetchval(
        f"""SELECT EXISTS (
               SELECT 1 FROM agent_sandboxes g
               WHERE g.host = ANY($1::text[]) AND {MOVABLE_GROUP_SQL}
                 AND g.execution_profile = $2
           )""",
        leaving,
        ExecutionProfile.UNTRUSTED_KATA_V1.value,
    )
    candidates = await conn.fetch(
        """SELECT host FROM agent_runner_hosts
           WHERE status = 'online' AND credential_hash IS NOT NULL
             AND capabilities @> $2::jsonb
             AND sandbox_archive_settings_applied_revision = $3
             AND NOT host = ANY($1::text[])
             AND (NOT $4::boolean OR sandbox_runtime = $5)
             AND last_heartbeat_at > NOW() - make_interval(secs => $6)
             AND (runtime_versions IS NULL OR runtime_versions @> $7::jsonb)
           ORDER BY host""",
        leaving,
        json.dumps([SHARED_SANDBOX_CAPABILITY]),
        revision,
        untrusted,
        KATA_RUNTIME,
        _LIVE_HEARTBEAT_SECONDS,
        json.dumps(dict(SHARED_SANDBOX_RUNTIME_PINS)),
    )
    for candidate in candidates:
        may_create, may_claim = await host_compute_admission(conn, candidate["host"])
        if may_create and may_claim:
            return True
    return False


#: Groups still held only by a Host: not yet handed over, lost or deleted.
UNMOVED_GROUP_SQL = (
    f"{UNDELETED_GROUP_SQL} "
    f"AND g.state NOT IN {sql_list(GroupState.COLD, GroupState.RESTORING, GroupState.LOST)}"
)

#: An unmoved group a leaving Host can still move: its checkpoint covers it
#: now, or it has not stopped yet and its stop will record a checkpoint of an
#: image another Host can pull. No checkpoint is ever taken of a group already
#: stopped, nor of one whose container was never created, which has nothing to
#: stop until a turn of its own creates it.
MOVABLE_GROUP_SQL = f"""({UNMOVED_GROUP_SQL} AND (
    {COVERED_GROUP_SQL}
    OR (
        g.state IN (
            {GroupState.PROVISIONING.sql}, {GroupState.STARTING.sql},
            {GroupState.RUNNING.sql}, {GroupState.STOPPING.sql}
        )
        AND g.sandbox_image_digest ~ '{PULLABLE_IMAGE_PATTERN}'
        AND (
            g.container_id IS NOT NULL
            OR {member_turn_running("g")}
        )
    )
))"""

#: An unmoved group that can never move: it stays bound to its Host.
UNMOVABLE_GROUP_SQL = f"""({UNMOVED_GROUP_SQL} AND NOT {MOVABLE_GROUP_SQL})"""
