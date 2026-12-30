"""An administrator's changes to a host: status, drain, slots, removal and forgetting."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.domain.compute import RECLAIMED_QUIET_SECONDS
from cloud_agent.domain.configuration import Edit, SettingsRefused
from cloud_agent.domain.host_pool import (
    HOST_DISABLED,
    HOST_DRAINING,
    HOST_ENROLLING,
    HOST_OFFLINE,
    HOST_ONLINE,
    transition_allowed,
)
from cloud_agent.storage._sql.compute_admission import lock_compute_entry, lock_compute_topology
from cloud_agent.storage._sql.configuration import save_documents
from cloud_agent.storage._sql.documents import ACTIVE_HOST, SLOTS, ServerDocument, ServersDocument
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
from cloud_agent.storage._sql.runner_policy import lock_runner_policy
from cloud_agent.storage.repositories.host_pool._common import HostPoolBase, logger

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping
    from typing import Any
    from uuid import UUID

    from cloud_agent.domain.configuration import RefusalReason
    from cloud_agent.domain.host_pool import ForceReason
    from cloud_agent.storage._sql.configuration import Document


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


class HostAdminMixin(HostPoolBase):
    """Change, drain, remove and forget hosts."""

    async def set_host_status(self, *, host: str, status: str, force: bool = False) -> str:
        """Move a host to ``status``, refusing transitions the table forbids.

        Returns ``"ok"``, ``"unknown"``, ``"invalid"`` or ``"fenced"``. The table is consulted
        inside the transaction that writes, on a locked row: checking it in the
        caller means an admin draining a host and the reaper marking it offline
        can both read ``online`` and both write, and the loser's decision is the
        one that sticks.

        Leaving ``draining`` cancels a pending removal: putting a host back to
        work is the operator taking that request back.
        """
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

    async def acquire_host_drain_fence(
        self,
        *,
        host: str,
        expected_fence_token: UUID | None,
        expected_fence_epoch: UUID | None,
        fence_token: UUID,
    ) -> tuple[str, str | None, UUID | None]:
        """CAS an expected deployment-drain owner and epoch to ``fence_token``.

        Exact requested-token retries are resolved before the expected owner
        and epoch are compared. The row lock covers observation and mutation.
        ``status_before`` is returned only for ``"ok"``; other outcomes
        are ``"unknown"``, ``"invalid"``, ``"manual"``, ``"stale"``
        and ``"released"``. The epoch is absent only for an unknown host.
        """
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

    async def release_host_drain_fence(
        self, *, host: str, fence_token: UUID
    ) -> tuple[str, UUID | None]:
        """Put the exact active drain owner online, retaining its receipt.

        Returns the outcome and current post-update epoch. Outcomes are
        ``"ok"``, ``"unknown"``, ``"invalid"`` or ``"stale"``.
        """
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

    async def set_host_slots_desired(
        self, *, host: str, slots: int | None, actor_id: str, admin_ip: str
    ) -> str:
        """Ask a host to run ``slots`` turns at once, or with ``None`` its default; record it.

        Returns ``"ok"``, ``"unknown"`` or ``"autoscaling_managed"``. Nothing
        here starts or stops anything: the host reads the value off its next heartbeat answer,
        serves it as its limit, and reports it back as ``slots_total``. The
        claim honours the lower of the two from the next poll on, so a number
        the host has not confirmed admits nothing extra and a lowered one takes
        effect at once. Turns already running are never touched.

        The value survives heartbeats and re-enrollment on purpose. It is a
        decision about the named machine, and neither the heartbeat's
        ``COALESCE`` nor the registration upsert names this column. Bounds are
        the request schema's business; the column refuses only a non-positive
        size, which is not a size.
        """
        document = ServerDocument(Edit("server", {SLOTS: slots}, host))
        reason = await self._save(document, actor_id, admin_ip)
        if reason == "unknown_server":
            return "unknown"
        return "ok" if reason is None else "autoscaling_managed"

    async def set_runner_host_settings(
        self, *, host: str, changes: Mapping[str, int | None], actor_id: str, admin_ip: str
    ) -> bool:
        """Set or clear runtime settings for one server, over the global values.

        ``changes`` names only the settings to change, and ``None`` clears one
        so the global value, or the built-in default, applies again. Settings it does
        not name keep their values. The host applies the result from its next
        heartbeat answer.

        Like ``slots_desired``, the values survive heartbeats and
        re-enrollment: they are a decision about the named machine. Validation
        is the caller's (``cloud_agent_shared.host_settings``). The row is
        locked for the read-modify-write, so two admins changing different
        settings on the same server both land. A change is recorded in the
        same transaction, with the values it replaced.

        Returns ``False`` for an unknown host.
        """
        document = ServerDocument(Edit("server", changes, host))
        return await self._save(document, actor_id, admin_ip) is None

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

    async def remove_host(
        self,
        *,
        host: str,
        force: bool = False,
        reason: ForceReason | None = None,
        allow_unmoved: bool = False,
    ) -> str:
        """Take a host out of the pool, moving its groups out first when they can.

        Returns ``"ok"``, ``"unknown"``, ``"fenced"``, ``"moving_out"``,
        ``"draining"``, ``"no_move_target"``, ``"checkpoints_off"``,
        ``"settings_not_applied"``, ``"cannot_move"``, ``"busy"``, or for a refused
        ``force`` ``"still_reporting"``, ``"not_removing"`` or ``"not_held"``.

        A stopped group its checkpoint covers moves on revocation. When other
        groups can move -- checkpoints work, another host would restore them,
        and each can still stop into a checkpoint (``MOVABLE_GROUP_SQL``) --
        the host moves to ``draining`` and moves out (``"moving_out"``): it
        claims nothing, its idle groups stop into checkpoints and are handed
        over one at a time, and :meth:`finish_host_removals` revokes it once
        none is left and its last turn and environment run have ended. Nothing
        running is interrupted. A host that still runs either moves out whenever it can,
        even with no group to stop yet: a turn restoring a group, or one that
        claimed a covered group before the removal, leaves that group running
        here once it ends, and a covered group is handed over without waiting
        for an environment run.

        A removal that would leave groups bound to the host needs
        ``allow_unmoved``: ``"no_move_target"`` when groups could move but no
        other host is there to take them, also when their checkpoints cover them
        already (no host restores a group it still has the container of, so
        enrolling this one again is no help) or when they left another host and
        this is the last that could restore them; ``"checkpoints_off"`` when
        archives or checkpoints are; ``"settings_not_applied"`` while this host
        still works with older archive settings; ``"cannot_move"`` when some
        never can (``UNMOVABLE_GROUP_SQL``: a stopped group whose checkpoint
        failed, say) or cannot stop now, as on a silent host. With it, whatever
        can move still moves first; then a host still running turns or
        environment runs drains (``"draining"``) and is revoked once they end,
        and an idle one is revoked now. A group that
        stops moving during the move, as when its checkpoint fails, holds the
        removal until the administrator repeats it with ``allow_unmoved``.
        ``"busy"`` is left for the busy host that cannot drain at all.

        ``force`` ends that work now instead of waiting for it — lease expiry
        *is* the recovery path, and the revocation brings it forward to now
        (see ``revoke_host_credentials``): the attempts' worker tokens name no
        host, so a lease left to run would let the removed machine keep
        renewing it. A retained activation cannot be replayed safely after its
        host disappears, so its expiry marks that chat LOST and fails
        already-queued descendants instead. An environment run fails once its
        lease lapses, which only its host's credential renews. Covered stopped
        groups still move.

        ``reason`` says why, and is checked under the host's lock, since the host may
        have changed after the administrator looked: ``"gone"`` needs a host that has
        not reported for ``RECLAIMED_QUIET_SECONDS``, ``"now"`` a removal under way and
        ``"deployment"`` an active drain fence. Without one, either of the first two.

        A removal deletes the enrollment tokens issued for the host's name
        (``cancel_enroll_tokens``), when it is requested and again when the
        host is revoked. Registering upserts and clears a pending removal, so
        a token left over from before would otherwise cancel a waiting
        removal, or enrol a removed machine again. A token issued while the
        removal waits enrols the machine until the removal completes; after
        that, enrolling it again takes a new one.

        Disabling rather than deleting. The row is what
        ``agent_attempts.host_id`` points at, and what an operator reads when
        asking where a job ran; #1158's ``forget`` is still there for the
        machine that is genuinely gone. Removing or forgetting the host row is
        administrative bookkeeping; it is not by itself proof that a retained
        Docker writable layer was deleted.
        """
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

    async def finish_host_removals(self) -> list[str]:
        """Revoke every host whose requested removal has no running work left.

        The second half of a deferred :meth:`remove_host`. Each host is
        decided in its own transaction, with the locks taken in the order
        ``remove_host`` takes them, and its count read again under the row
        lock: an attempt the reaper is ending at this moment must either be
        finished first or keep the host for the next pass.

        Each pass then hands on any group of an already revoked host whose
        checkpoint arrived with a beat still in flight at the revocation
        (``release_late_covered_sandboxes``).

        Returns the hosts it revoked.
        """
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

    async def reap_offline_hosts(
        self,
        *,
        interval_seconds: float,
        missed_intervals: int,
    ) -> list[str]:
        """Mark enrolled hosts that stopped heartbeating as ``offline``.

        Only *enrolled* hosts — ones holding a credential — are candidates.
        A compute node's placeholder row has none until its machine enrolls:
        it is waiting for a machine, not missing heartbeats.

        Silence counts from the last heartbeat or, without one, from the last
        registration, so a machine that registered and then never came up ages
        out of ``enrolling`` too, instead of sitting there looking like it is
        mid-setup forever.

        **``draining`` is not a candidate, and that is the point.** Were it
        one, an operator's drain would undo itself: this pass would move
        ``draining → offline``, and the next heartbeat ``offline → online``,
        because a machine returning from a partition is supposed to come back
        without an operator. A drained host that goes quiet and
        returns would silently rejoin the claim pool — quietly taking work the
        operator had just decided it must not take. Drain is an instruction,
        not an observation, so nothing here overwrites it; ``remove`` is what
        ends a drained host's life.
        A released drain receipt survives too: the next rollout finds its
        predecessor by that token, and the status change rotates the epoch.

        Returns the hosts it changed.
        """
        deadline = interval_seconds * missed_intervals
        async with self._pool.acquire() as conn:
            # In the order in which a save of several servers locks them.
            rows = await conn.fetch(
                f"""
                WITH silent AS (
                    SELECT host FROM agent_runner_hosts
                    WHERE credential_hash IS NOT NULL
                      AND status IN ('{HOST_ENROLLING}', '{HOST_ONLINE}')
                      AND {HOST_HEARD_AT_SQL.format(host="agent_runner_hosts")}
                          < NOW() - make_interval(secs => $1)
                    ORDER BY host FOR NO KEY UPDATE
                )
                UPDATE agent_runner_hosts h
                SET status = '{HOST_OFFLINE}'
                FROM silent WHERE h.host = silent.host
                RETURNING h.host
                """,
                deadline,
            )
        return [row["host"] for row in rows]

    async def offline_hosts(self, *, hosts: Collection[str]) -> dict[str, bool]:
        """Those of ``hosts`` that are ``offline`` now, and whether each is silent by plan.

        It is while a move has stopped it to start it on another server, once the provider has
        ended a server that is being released, and once the lease of a server of the auto-scaling
        pool has ended.
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"SELECT h.host, {SILENT_BY_PLAN_SQL.format(host='h.host')} AS silent_by_plan "
                "FROM agent_runner_hosts h "
                f"WHERE h.host = ANY($1::text[]) AND h.status = '{HOST_OFFLINE}'",
                list(hosts),
            )
        return {row["host"]: row["silent_by_plan"] for row in rows}

    async def set_active_runner_host(
        self, *, host: str | None, actor_id: str, admin_ip: str
    ) -> bool:
        """Pin new-chat placement to one host, or unpin with ``None``, and record it.

        Returns ``False`` when ``host`` names a machine the pool does not know,
        or one compute admission does not admit — pinning to one would park
        every chat without a sandbox on a host that may not exist. Existing
        groups remain on their owning hosts.

        Takes the policy lock exclusively *first*, with the policy row, then the
        host row it is about to point at. Every writer here uses that order, and
        the claim holds the policy lock shared, so the paths serialize with no
        cycle to deadlock on:
        a claim past its own read finishes before this commits, one that has
        not reached it waits and then sees this value, and a concurrent removal
        of the host being pinned cannot slip in between the check and the write.
        """
        document = ServersDocument(Edit("servers", {ACTIVE_HOST: host}))
        return await self._save(document, actor_id, admin_ip) is None

    async def _save(self, document: Document, actor_id: str, admin_ip: str) -> RefusalReason | None:
        """Save a value whatever it was; why it was refused, if it was."""
        try:
            async with self._pool.acquire() as conn, conn.transaction():
                await save_documents(conn, [document], actor_id=actor_id, admin_ip=admin_ip)
        except SettingsRefused as exc:
            return exc.refusals[0].reason
        return None

    async def forget_runner_host(self, *, host: str) -> str:
        """Drop a host and its enrollment tokens from the pool.

        The removed credential and old enrollment tokens cannot restore it;
        registering it again requires a freshly issued admin enrollment token.

        Returns ``"deleted"`` or ``"unknown"``; refuses ``"active"``,
        ``"fenced"``,
        ``"retained_groups_present"``, ``"resource_bound"``,
        ``"active_attempts_present"`` and ``"pending_compute_operations"``.
        A sandbox whose deletion has completed is an audit row: it keeps the
        host name and does not block forgetting. Nor does a ``cold`` group,
        which any restore-capable host may claim; it keeps naming this host as
        the last it ran on until a claim moves it (``HOST_RETAINED_GROUP``).
        A live or stopped group, or one whose deletion failed or is still in
        progress, does block. A disabled attached machine without external
        release capability may be deregistered after dependency checks; this
        never shuts it down.

        The active-host refusal lives here rather than in the caller because
        checking there is a read the switch can outrun: the endpoint sees the
        host idle, an admin pins it, and the delete then removes the row the
        new-chat placement gate is pointing at — silently unpinning that
        policy. Same policy row, same order as the switch, so the two serialize.
        """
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
