"""An administrator's changes to a host: status, drain, slots, removal and forgetting."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, override

from cloud_agent.domain.audited_changes import audited_changes
from cloud_agent.domain.compute import RECLAIMED_QUIET_SECONDS
from cloud_agent.domain.host_pool import (
    HOST_DISABLED,
    HOST_DRAINING,
    HOST_ENROLLING,
    HOST_OFFLINE,
    HOST_ONLINE,
    transition_allowed,
)
from cloud_agent.ports.host_pool import HostPoolRepository
from cloud_agent.storage._sql.admin_audit import insert_audit_row
from cloud_agent.storage._sql.compute_admission import (
    host_compute_admission,
    lock_compute_entry,
    lock_compute_topology,
)
from cloud_agent.storage._sql.host_slots import slots_beside_turns
from cloud_agent.storage._sql.hosts import (
    CHANGING_NODE_SQL,
    COVERED_GROUP_SQL,
    HOST_HEARD_AT_SQL,
    HOST_RETAINED_GROUP,
    SILENT_BY_PLAN_SQL,
    cancel_enroll_tokens,
    lock_revocation_rows,
    release_late_covered_sandboxes,
    revoke_host_credentials,
)
from cloud_agent.storage._sql.move_out import (
    CHATS_WAIT_FOR_HOST_SQL,
    MOVABLE_GROUP_SQL,
    UNMOVABLE_GROUP_SQL,
    UNMOVED_GROUP_SQL,
    checkpoints_blocker,
    move_out_blocker,
)
from cloud_agent.storage._sql.rows import load_json
from cloud_agent.storage._sql.runner_policy import lock_runner_policy
from cloud_agent.storage.repositories.host_pool._common import (
    HostPoolBase,
    _changed_settings,
    logger,
)

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping
    from typing import Any

    from cloud_agent.domain.host_pool import ForceReason


#: A removal that moves groups out still waits on host ``h``: for a group that
#: can still move, or for the administrator's word on one that never will.
_REMOVAL_WAITS_SQL = (
    CHANGING_NODE_SQL.format(host="h.host") + " OR (h.removal_moves_out AND ("
    "EXISTS (SELECT 1 FROM agent_sandboxes g WHERE g.host = h.host AND "
    + MOVABLE_GROUP_SQL
    + ") OR (NOT h.removal_leaves_unmoved AND "
    "EXISTS (SELECT 1 FROM agent_sandboxes g WHERE g.host = h.host AND "
    + UNMOVABLE_GROUP_SQL
    + "))))"
)


class HostAdminMixin(HostPoolBase, HostPoolRepository):
    """Change, drain, remove and forget hosts."""

    @override
    async def set_host_status(self, *, host: str, status: str, force: bool = False) -> str:
        async with self._pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                "SELECT status, drain_fence_active, credential_hash, removal_requested_at, "
                f"{CHANGING_NODE_SQL.format(host='$1')} AS changing_node FROM agent_runner_hosts "
                "WHERE host = $1 FOR UPDATE",
                host,
            )
            if row is None:
                return "unknown"
            current = row["status"]
            if row["drain_fence_active"]:
                if current == HOST_DRAINING and status == HOST_DRAINING:
                    return "ok"
                if not force:
                    return "fenced"
            # A forced removal during a move leaves a draining Host without its credential.
            removed = row["credential_hash"] is None and row["removal_requested_at"] is not None
            # In a move, `enrolling` lasts for moments of a Host that is already in service.
            pauses = row["changing_node"] and (current, status) == (HOST_ENROLLING, HOST_DRAINING)
            if not (transition_allowed(current, status) or pauses) or (
                removed and status == HOST_ONLINE
            ):
                return "invalid"
            await conn.execute(
                "UPDATE agent_runner_hosts SET status = $2, drain_fence_token = NULL, "
                "drain_fence_status_before = NULL, drain_fence_active = FALSE, "
                f"removal_requested_at = CASE WHEN $2 = '{HOST_DRAINING}' "
                "THEN removal_requested_at END WHERE host = $1",
                host,
                status,
            )
        return "ok"

    @override
    async def acquire_host_drain_fence(
        self,
        *,
        host: str,
        expected_fence_token: Any | None,
        expected_fence_epoch: Any | None,
        fence_token: Any,
    ) -> tuple[str, str | None, Any | None]:
        expected_token = None if expected_fence_token is None else str(expected_fence_token)
        expected_epoch = None if expected_fence_epoch is None else str(expected_fence_epoch)
        requested = str(fence_token)
        async with self._pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                "SELECT status, drain_fence_token, drain_fence_status_before, "
                "drain_fence_active, drain_fence_epoch "
                "FROM agent_runner_hosts WHERE host = $1 FOR UPDATE",
                host,
            )
            if row is None:
                return "unknown", None, None
            current_token = (
                None if row["drain_fence_token"] is None else str(row["drain_fence_token"])
            )
            current_epoch = row["drain_fence_epoch"]
            if current_token == requested:
                if row["drain_fence_active"] and row["status"] == HOST_DRAINING:
                    return "ok", row["drain_fence_status_before"], current_epoch
                if not row["drain_fence_active"]:
                    return "released", None, current_epoch
                return "invalid", None, current_epoch
            if current_token != expected_token or str(current_epoch) != expected_epoch:
                return "stale", None, current_epoch
            if row["status"] == HOST_DRAINING and not row["drain_fence_active"]:
                return "manual", None, current_epoch
            if row["status"] not in (HOST_ONLINE, HOST_DRAINING):
                return "invalid", None, current_epoch
            status_before = row["status"]
            next_epoch = await conn.fetchval(
                "UPDATE agent_runner_hosts SET status = $2, drain_fence_token = $3::uuid, "
                "drain_fence_status_before = $4, drain_fence_active = TRUE WHERE host = $1 "
                "RETURNING drain_fence_epoch",
                host,
                HOST_DRAINING,
                requested,
                status_before,
            )
        return "ok", status_before, next_epoch

    @override
    async def release_host_drain_fence(
        self, *, host: str, fence_token: Any
    ) -> tuple[str, Any | None]:
        requested = str(fence_token)
        async with self._pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                "SELECT status, drain_fence_token, drain_fence_active, drain_fence_epoch "
                "FROM agent_runner_hosts WHERE host = $1 FOR UPDATE",
                host,
            )
            if row is None:
                return "unknown", None
            current_epoch = row["drain_fence_epoch"]
            current_token = (
                None if row["drain_fence_token"] is None else str(row["drain_fence_token"])
            )
            if current_token != requested:
                return "stale", current_epoch
            if row["drain_fence_active"]:
                if row["status"] != HOST_DRAINING:
                    return "invalid", current_epoch
                next_epoch = await conn.fetchval(
                    "UPDATE agent_runner_hosts SET status = $2, drain_fence_active = FALSE, "
                    "removal_requested_at = NULL WHERE host = $1 RETURNING drain_fence_epoch",
                    host,
                    HOST_ONLINE,
                )
                return "ok", next_epoch
            return "ok", current_epoch

    @override
    async def set_host_slots_desired(
        self, *, host: str, slots: int | None, actor_id: str, admin_ip: str
    ) -> str:
        async with self._pool.acquire() as conn, conn.transaction():
            await lock_compute_entry(conn)
            current = await conn.fetchrow(
                """SELECT h.slots_desired, h.slots_total,
                          EXISTS (
                              SELECT 1 FROM agent_compute_nodes n
                              JOIN agent_cloudlab_autoscaling_members m
                                ON m.allocation_id=n.allocation_id
                              WHERE n.id=h.compute_node_id AND m.state<>'released'
                          ) AS autoscaling_managed
                   FROM agent_runner_hosts h WHERE h.host=$1 FOR UPDATE OF h""",
                host,
            )
            if current is None:
                return "unknown"
            if current["autoscaling_managed"]:
                return "autoscaling_managed"
            changes = audited_changes({"slots": current["slots_desired"]}, {"slots": slots})
            if not changes:
                return "ok"
            revision = await conn.fetchval(
                "UPDATE agent_runner_hosts "
                "SET slots_desired=$2, settings_revision=settings_revision+1 "
                "WHERE host=$1 RETURNING settings_revision",
                host,
                slots,
            )
            await insert_audit_row(
                conn,
                action="agent.runner_host.set_slots",
                actor_id=actor_id,
                admin_ip=admin_ip,
                details={
                    "host": host,
                    "revision": revision,
                    "changes": changes,
                    "reported": current["slots_total"],
                },
            )
        return "ok"

    @override
    async def set_runner_host_settings(
        self, *, host: str, changes: Mapping[str, int | None], actor_id: str, admin_ip: str
    ) -> bool:
        async with self._pool.acquire() as conn, conn.transaction():
            current = await conn.fetchrow(
                "SELECT settings_desired FROM agent_runner_hosts WHERE host = $1 FOR UPDATE",
                host,
            )
            if current is None:
                return False
            previous = dict(load_json(current["settings_desired"]) or {})
            values = _changed_settings(previous, changes)
            changed = audited_changes(previous, values)
            if not changed:
                return True
            revision = await conn.fetchval(
                "UPDATE agent_runner_hosts SET settings_desired = $2::jsonb, "
                "settings_revision = settings_revision + 1, "
                "settings_import_excluded = ARRAY(SELECT DISTINCT key FROM "
                "unnest(settings_import_excluded || $3::text[]) AS touched(key)) "
                "WHERE host = $1 RETURNING settings_revision",
                host,
                json.dumps(values),
                list(changed),
            )
            await insert_audit_row(
                conn,
                action="agent.runner_host.set_settings",
                actor_id=actor_id,
                admin_ip=admin_ip,
                details={"host": host, "revision": revision, "changes": changed},
            )
        return True

    @staticmethod
    async def _remove_now(conn: Any, host: str, *, changing_node: bool) -> None:
        """End the Host's credential, and keep the removal pending while a move needs the Host.

        The move enrolls it once more, on its way out, and the removal is finished after that.
        """
        await revoke_host_credentials(conn, [host])
        if changing_node:
            await conn.execute(
                "UPDATE agent_runner_hosts SET status = $2, removal_requested_at = NOW(), "
                "removal_moves_out = FALSE WHERE host = $1",
                host,
                HOST_DRAINING,
            )

    @staticmethod
    def _refused(row: Any, *, force: bool, reason: ForceReason | None) -> str | None:
        """Why the Host is not removed, or its work not ended now, read under its lock.

        It may have reported again, or its removal may have been cancelled, since the
        administrator looked. A removed Host has no work left, so a repeat is let through.
        """
        if not force:
            return "fenced" if row["drain_fence_active"] else None
        if row["status"] == HOST_DISABLED:
            return None
        pending = row["removal_requested_at"] is not None
        if reason == "deployment":
            return None if row["drain_fence_active"] else "not_held"
        if reason == "now":
            return None if pending else "not_removing"
        # Without a reason either will do, for a page or script of before there was one.
        if row["reporting"] and not (reason is None and pending):
            return "still_reporting"
        return None

    @staticmethod
    def _may_drain(row: Any) -> bool:
        """Whether a removal may wait on this Host: in a move also before its first heartbeat."""
        return (
            row["changing_node"]
            or row["status"] == HOST_DRAINING
            or transition_allowed(row["status"], HOST_DRAINING)
        )

    @staticmethod
    async def _would_strand(conn: Any, host: str, groups: Any, blocker: str | None) -> str | None:
        """Why a removal now would leave chats that cannot go on, or ``None``.

        ``blocker`` is why the groups that have yet to stop cannot move out.
        """
        to_stop = groups["to_stop"]
        if to_stop and blocker == "checkpoints_disabled":
            return "checkpoints_off"
        if to_stop or groups["covered"] or groups["waiting"]:
            # They go on from their checkpoints, which only another host restores.
            missing = await checkpoints_blocker(conn, host)
            if missing == "no_restore_target":
                return "no_move_target"
            # Without archives this host restores the ones that wait no more than any other.
            if missing and (to_stop or groups["covered"]):
                return "checkpoints_off"
        if to_stop and blocker == "archive_settings_not_applied":
            return "settings_not_applied"
        # Groups that have yet to stop cannot while their host is silent.
        return "cannot_move" if groups["unmovable"] or (to_stop and blocker) else None

    @override
    async def remove_host(
        self,
        *,
        host: str,
        force: bool = False,
        reason: ForceReason | None = None,
        allow_unmoved: bool = False,
    ) -> str:
        async with self._pool.acquire() as conn, conn.transaction():
            # Before any row: two hosts removed together cannot each count on the other as a
            # target.
            await lock_compute_entry(conn, exclusive=True)
            # Its running attempts before its row, the order every writer that ends an attempt
            # keeps; the other order deadlocks with one finishing now.
            await conn.execute(
                "SELECT id FROM agent_attempts WHERE host_id = $1 AND status = 'running' "
                "ORDER BY id FOR UPDATE",
                host,
            )
            # Then its groups: a start fenced in between would slip out of the counts below
            # and the revocation.
            await lock_revocation_rows(conn, [host])
            row = await conn.fetchrow(
                "SELECT status, slots_used, drain_fence_active, removal_requested_at, "
                "removal_moves_out, removal_leaves_unmoved, "
                # Without a credential no machine has the name.
                "credential_hash IS NOT NULL "
                f"AND {HOST_HEARD_AT_SQL.format(host='agent_runner_hosts')} "
                ">= NOW() - make_interval(secs => $2) AS reporting, "
                f"{slots_beside_turns('$1')} AS beside_turns, "
                f"{CHANGING_NODE_SQL.format(host='$1')} AS changing_node "
                "FROM agent_runner_hosts WHERE host = $1 FOR UPDATE",
                host,
                RECLAIMED_QUIET_SECONDS,
            )
            if row is None:
                return "unknown"
            if refused := self._refused(row, force=force, reason=reason):
                return refused
            if force:
                await self._remove_now(conn, host, changing_node=row["changing_node"])
                return "ok"
            # Covered stopped groups move on revocation; movable ones must first stop into a
            # checkpoint; unmovable ones would stay here.
            groups = await conn.fetchrow(
                f"""
                SELECT count(*) FILTER (WHERE {MOVABLE_GROUP_SQL} AND NOT {COVERED_GROUP_SQL})
                           AS to_stop,
                       count(*) FILTER (WHERE {COVERED_GROUP_SQL}) AS covered,
                       count(*) FILTER (WHERE {UNMOVABLE_GROUP_SQL}) AS unmovable,
                       {CHATS_WAIT_FOR_HOST_SQL} AS waiting
                FROM agent_sandboxes g WHERE g.host = $1 AND {UNMOVED_GROUP_SQL}
                """,
                host,
            )
            leaves_unmoved = allow_unmoved
            if row["removal_requested_at"] is not None and row["removal_moves_out"]:
                # Already moving out: a repeat may only allow leaving the unmovable ones.
                leaves_unmoved = allow_unmoved or row["removal_leaves_unmoved"]
                if groups["unmovable"] and not leaves_unmoved:
                    return "cannot_move"
                await conn.execute(
                    "UPDATE agent_runner_hosts SET removal_leaves_unmoved = $2 WHERE host = $1",
                    host,
                    leaves_unmoved,
                )
                if not row["changing_node"]:
                    await cancel_enroll_tokens(conn, [host])
                return "moving_out"
            # A running turn may leave a group here that this count did not see: one it is
            # restoring, or a covered one it claimed before. An environment run or a sign-in leaves
            # none, but a covered group should not wait for it. So a host that still runs either moves out
            # whenever it can.
            running = row["slots_used"] or row["beside_turns"]
            blocker = await move_out_blocker(conn, [host], need_target=True)
            moving = bool(groups["to_stop"] or running) and blocker is None
            if not allow_unmoved and (
                refusal := await self._would_strand(conn, host, groups, blocker)
            ):
                return refusal
            # Its node is being replaced: the move needs the credential, and the removal
            # finishes after it.
            after_move = row["changing_node"] and row["status"] != HOST_DISABLED
            if not (running or moving or after_move):
                await revoke_host_credentials(conn, [host])
                return "ok"
            if not self._may_drain(row):
                return "busy"
            await conn.execute(
                "UPDATE agent_runner_hosts SET status = $2, "
                "removal_requested_at = COALESCE(removal_requested_at, NOW()), "
                "removal_moves_out = $3, removal_leaves_unmoved = $4 WHERE host = $1",
                host,
                HOST_DRAINING,
                moving,
                leaves_unmoved,
            )
            if not after_move:  # The token in use then enrolls it as it is here: on its way out.
                await cancel_enroll_tokens(conn, [host])
            return "moving_out" if moving else "draining"

    @override
    async def finish_host_removals(self) -> list[str]:
        removed: list[str] = []
        async with self._pool.acquire() as conn:
            candidates = await conn.fetch(
                "SELECT h.host FROM agent_runner_hosts h "
                "WHERE h.removal_requested_at IS NOT NULL AND h.slots_used = 0 "
                "AND NOT (" + _REMOVAL_WAITS_SQL + ") ORDER BY h.host"
            )
            for candidate in candidates:
                host = candidate["host"]
                # Not in the query above: without a removal this pass, which also recovers
                # attempts, must not wait for the environments' own maintenance.
                if await conn.fetchval(f"SELECT {slots_beside_turns('$1')}", host):
                    continue
                async with conn.transaction():
                    # Before any row: a registration that already checked its token finishes
                    # first, and a later one finds it deleted.
                    await lock_compute_entry(conn, exclusive=True)
                    await conn.execute(
                        "SELECT id FROM agent_attempts WHERE host_id = $1 AND status = 'running' "
                        "ORDER BY id FOR UPDATE",
                        host,
                    )
                    await lock_revocation_rows(conn, [host])
                    row = await conn.fetchrow(
                        "SELECT h.slots_used, h.removal_requested_at, "
                        f"{slots_beside_turns('h.host')} AS beside_turns, "
                        "(" + _REMOVAL_WAITS_SQL + ") AS moving "
                        "FROM agent_runner_hosts h WHERE h.host = $1 FOR UPDATE",
                        host,
                    )
                    if (
                        row is None
                        or row["removal_requested_at"] is None
                        or row["slots_used"]
                        or row["beside_turns"]
                        or row["moving"]
                    ):
                        continue
                    await revoke_host_credentials(conn, [host])
                removed.append(host)
            async with conn.transaction():
                released = await release_late_covered_sandboxes(conn)
        if released:
            logger.info(
                "agent_sandboxes_released_after_revocation",
                extra={
                    "event": "agent_sandboxes_released_after_revocation",
                    "sandbox_ids": released,
                },
            )
        return removed

    @override
    async def reap_offline_hosts(
        self,
        *,
        interval_seconds: float,
        missed_intervals: int,
    ) -> list[str]:
        deadline = interval_seconds * missed_intervals
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"""
                UPDATE agent_runner_hosts
                SET status = '{HOST_OFFLINE}'
                WHERE credential_hash IS NOT NULL
                  AND status IN ('{HOST_ENROLLING}', '{HOST_ONLINE}')
                  AND {HOST_HEARD_AT_SQL.format(host="agent_runner_hosts")}
                      < NOW() - make_interval(secs => $1)
                RETURNING host
                """,
                deadline,
            )
        return [row["host"] for row in rows]

    @override
    async def offline_hosts(self, *, hosts: Collection[str]) -> dict[str, bool]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"SELECT h.host, {SILENT_BY_PLAN_SQL.format(host='h.host')} AS silent_by_plan "
                "FROM agent_runner_hosts h "
                f"WHERE h.host = ANY($1::text[]) AND h.status = '{HOST_OFFLINE}'",
                list(hosts),
            )
        return {row["host"]: row["silent_by_plan"] for row in rows}

    @override
    async def set_active_runner_host(
        self, *, host: str | None, actor_id: str, admin_ip: str
    ) -> bool:
        async with self._pool.acquire() as conn, conn.transaction():
            await lock_runner_policy(conn, exclusive=True)
            previous = await conn.fetchval(
                "SELECT active_host FROM agent_runner_policy WHERE id FOR UPDATE"
            )
            await lock_compute_topology(conn)
            # Locked, or a concurrent removal could leave the queue pinned to a gone host.
            if host is not None:
                known = await conn.fetchval(
                    "SELECT 1 FROM agent_runner_hosts WHERE host = $1 FOR SHARE", host
                )
                if not known:
                    return False
                admitted, _ = await host_compute_admission(conn, host)
                if not admitted:
                    return False
            changes = audited_changes({"active_host": previous}, {"active_host": host})
            if not changes:
                return True
            # An upsert: with the policy row missing, an UPDATE would report success.
            revision = await conn.fetchval(
                """
                INSERT INTO agent_runner_policy (id, active_host, host_settings_revision)
                VALUES (TRUE, $1, 1)
                ON CONFLICT (id) DO UPDATE
                SET active_host = EXCLUDED.active_host,
                    host_settings_revision = agent_runner_policy.host_settings_revision + 1,
                    updated_at = NOW()
                RETURNING host_settings_revision
                """,
                host,
            )
            await insert_audit_row(
                conn,
                action="agent.runner_host.set_active",
                actor_id=actor_id,
                admin_ip=admin_ip,
                details={"new_host": host, "revision": revision, "changes": changes},
            )
            return True

    @override
    async def forget_runner_host(self, *, host: str) -> str:
        async with self._pool.acquire() as conn, conn.transaction():
            await lock_runner_policy(conn, exclusive=True)
            active = await conn.fetchval(
                "SELECT active_host FROM agent_runner_policy WHERE id FOR UPDATE"
            )
            await lock_compute_topology(conn, exclusive=True)
            if active == host:
                return "active"
            retained = await conn.fetchval(
                f"SELECT 1 FROM agent_sandboxes g WHERE g.host=$1 AND {HOST_RETAINED_GROUP} LIMIT 1",
                host,
            )
            if retained:
                return "retained_groups_present"
            host_row = await conn.fetchrow(
                "SELECT compute_node_id,status,drain_fence_active "
                "FROM agent_runner_hosts WHERE host=$1 FOR UPDATE",
                host,
            )
            if host_row is not None and host_row["drain_fence_active"]:
                return "fenced"
            bound = None if host_row is None else host_row["compute_node_id"]
            local_cleanup_allocation = None
            if bound is not None:
                resource = await conn.fetchrow(
                    """SELECT a.id,a.observed_state,a.release_supported
                    FROM agent_compute_allocations a JOIN agent_compute_nodes n ON n.allocation_id=a.id
                    WHERE n.id=$1""",
                    bound,
                )
                if resource is None:
                    return "resource_bound"
                local_cleanup = (
                    not resource["release_supported"] and host_row["status"] == HOST_DISABLED
                )
                if resource["observed_state"] not in ("terminated", "absent") and not local_cleanup:
                    return "resource_bound"
                if await conn.fetchval(
                    """SELECT 1 FROM agent_compute_operations
                    WHERE allocation_id=$1 AND state NOT IN ('succeeded','failed','cancelled') LIMIT 1""",
                    resource["id"],
                ):
                    return "pending_compute_operations"
                if local_cleanup:
                    local_cleanup_allocation = resource["id"]
            running = await conn.fetchval(
                "SELECT 1 FROM agent_attempts WHERE host_id=$1 AND status='running' LIMIT 1", host
            )
            if running:
                return "active_attempts_present"
            deleted = await conn.fetchval(
                "DELETE FROM agent_runner_hosts WHERE host = $1 RETURNING host", host
            )
            if deleted is not None:
                await cancel_enroll_tokens(conn, [host])
            if deleted is not None and local_cleanup_allocation is not None:
                # This is inventory deregistration for an attached machine,
                # never a provider release, shutdown, or filesystem action.
                await conn.execute(
                    """UPDATE agent_compute_allocations a
                    SET observed_state='absent',desired_state='absent',provider_state='deregistered',
                        revision=revision+1,updated_at=NOW()
                    WHERE a.id=$1 AND NOT EXISTS (
                        SELECT 1 FROM agent_runner_hosts h JOIN agent_compute_nodes n ON n.id=h.compute_node_id
                        WHERE n.allocation_id=a.id)
                """,
                    local_cleanup_allocation,
                )
        return "deleted" if deleted is not None else "unknown"
