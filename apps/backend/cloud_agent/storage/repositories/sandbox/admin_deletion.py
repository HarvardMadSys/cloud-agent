"""Admin archive and deletion of a sandbox group."""

from __future__ import annotations

import asyncio
import re
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from cloud_agent.domain.sandbox_deletion import (
    DELETION_RETRY_MAX_ATTEMPTS,
    DELETION_RETRY_WINDOW_SECONDS,
    DeletionFailure,
    DeletionFailureDecision,
    decide_deletion_failure,
)
from cloud_agent.domain.sandbox_group import (
    DeletionState,
    GroupState,
)
from cloud_agent.schemas.capacity_protocol import FRESH_AFTER_SECONDS
from cloud_agent.storage._sql.admin_audit import insert_audit_row, report_final_outcome
from cloud_agent.storage._sql.hosts import (
    AWAITED_GROUP_SQL,
    DELETED_WITHOUT_HOST_SQL,
    RECLAIMED_HOST_SQL,
    UNCONTAINED_GROUP_SQL,
)
from cloud_agent.storage._sql.jobs import try_lock_queued_turns
from cloud_agent.storage._sql.sandbox_transitions import (
    CLAIM_DUE_DELETION_SQL,
    COMPLETE_ADMIN_DELETION_SQL,
    EXHAUST_SPENT_DELETIONS_SQL,
    FAIL_ADMIN_SANDBOX_DELETION_GROUP_SQL,
    LOSE_GROUP_MEMBERS_SQL,
    MEMBERS_CONFIRMED_STOPPED_SQL,
    RECORD_ADMIN_SANDBOX_ARCHIVE_GROUP_SQL,
    RENEW_ADMIN_SANDBOX_DELETION_CLAIM_GROUP_SQL,
    REQUEST_ADMIN_DELETION_SQL,
    RESUME_ADMIN_DELETION_SQL,
    SET_ADMIN_ARCHIVED_GROUP_SQL,
)
from cloud_agent.storage._sql.turn_ledger import ContextLost, end_turns
from cloud_agent.storage.repositories.sandbox._common import (
    _GROUP_WORK_PENDING_SQL,
    SandboxRepositoryBase,
    logger,
)

if TYPE_CHECKING:
    from datetime import datetime

    import asyncpg

    from cloud_agent.domain.audit import FinalOutcome

#: The rows a deletion's final result is reported against, the newest one: a resumed request keeps
#: the failure that stopped it, and the resumption gets its own result.
_DELETION_REQUESTS = ("agent.sandbox.delete.requested", "agent.sandbox.delete.retry_resumed")
_DELETION_WORKER = "sandbox-deletion-worker"
#: What the chats' queued turns and goals say of it.
_DELETED_CAUSE = "an administrator deleted this conversation's sandbox"
_DELETION_ATTEMPT_TELEMETRY_TIMEOUT_SECONDS = 0.25
_DELETION_RETRY_EXHAUSTION_BATCH = 50

#: Retire a deleted group's checkpoint receipts. Their objects stay in S3, under the bucket's
#: lifecycle rules.
_RETIRE_CHECKPOINTS_SQL = """
    UPDATE agent_sandbox_checkpoints SET state = 'superseded'
    WHERE sandbox_id = $1 AND state IN ('reported', 'verified')
    RETURNING id
"""

#: The requests for a group that recorded no container, and has one or another activity since. No
#: attempt may act on them: the administrator reviewed something else.
_CHANGED_UNCONTAINED_REQUESTS_SQL = f"""
    SELECT * FROM agent_sandboxes
    WHERE deletion_state = {DeletionState.PENDING.sql} AND deletion_container_id IS NULL
      AND (container_id IS NOT NULL
           OR generation IS DISTINCT FROM deletion_generation
           OR last_activity_at IS DISTINCT FROM deletion_last_activity_at)
      AND (deletion_claim_expires_at IS NULL OR deletion_claim_expires_at <= clock_timestamp())
    ORDER BY deletion_requested_at, id
    FOR UPDATE SKIP LOCKED LIMIT $1
"""
_CHANGED_SANDBOX_ERROR = (
    "The sandbox changed after its deletion was requested, and nothing was deleted. "
    "Refresh its details before deleting it."
)

#: Whether group ``$1``'s deletion can end without its host: the provider confirmed the host's
#: machine gone, or the host is one such a group is not asked for.
_WITHOUT_HOST_SQL = f"""
    SELECT g.deletion_retry_exhausted_at IS NOT NULL
               AND {RECLAIMED_HOST_SQL.format(host="g.host", quiet="$2")} AS reclaimed,
           g.deletion_container_id IS NULL AND {DELETED_WITHOUT_HOST_SQL} AS uncontained
    FROM agent_sandboxes g WHERE g.id = $1
"""


async def _lock_members(conn: Any, sandbox_id: str) -> list[Any]:
    """Lock a group's memberships, which every writer takes before the group."""
    return await conn.fetch(
        "SELECT thread_id FROM agent_thread_sandbox_memberships "
        "WHERE sandbox_id = $1 ORDER BY thread_id FOR UPDATE",
        sandbox_id,
    )


async def _lock_threads_and_members(conn: Any, sandbox_id: str) -> list[Any]:
    """Lock a group's conversations, then its memberships.

    Failing the queued turns writes a conversation's jobs, which a submitter holds between the two.
    """
    await conn.fetch(
        "SELECT t.id FROM agent_threads t "
        "JOIN agent_thread_sandbox_memberships m ON m.thread_id = t.id "
        "WHERE m.sandbox_id = $1 ORDER BY t.id FOR NO KEY UPDATE OF t",
        sandbox_id,
    )
    return await _lock_members(conn, sandbox_id)


async def _write_attempt_result(
    conn: Any,
    *,
    correlation_id: str,
    outcome: str,
    failure_code: str | None = None,
    sandbox_manager_status: int | None = None,
    retry_class: str | None = None,
    retry_scheduled: bool | None = None,
    cleanup_outcome: str = "not_required",
) -> bool:
    """Settle one running deletion attempt's telemetry; whether it was still running."""
    if outcome == "retrying":
        retry_scheduled = True
    elif outcome in {"succeeded", "failed"}:
        retry_scheduled = False
    result = await conn.execute(
        """
        UPDATE agent_sandbox_deletion_attempts
        SET outcome=$2, failure_code=$3,
            sandbox_manager_status=COALESCE($4, sandbox_manager_status),
            retry_class=$5, retry_scheduled=$6, cleanup_outcome=$7,
            finished_at=NOW(), updated_at=NOW()
        WHERE correlation_id=$1 AND outcome='running'
        """,
        correlation_id,
        outcome,
        failure_code,
        sandbox_manager_status,
        retry_class,
        retry_scheduled,
        cleanup_outcome,
    )
    return result.endswith(" 1")


class AdminDeletionMixin(SandboxRepositoryBase):
    """Archive, delete and discard a sandbox group for an admin."""

    async def set_admin_archived(
        self,
        *,
        sandbox_id: str,
        generation: int,
        container_id: str | None,
        last_activity_at: datetime,
        archived: bool,
        actor_id: str,
        admin_ip: str,
        allow_stale_host: bool = False,
    ) -> str:
        """Audit a reviewed inventory removal or restore without deleting state.

        Stopped, quiescent groups may be hidden. An explicit stale-host
        removal also permits quiescent groups whose host has no fresh
        heartbeat, without changing their lifecycle or native state. A new
        turn or running host observation makes a removed group visible again
        automatically. Containers, native sessions and ledger rows survive.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute("SET LOCAL statement_timeout = '5s'")
            await _lock_members(conn, sandbox_id)
            group = await conn.fetchrow(
                "SELECT id, user_id, host, generation, container_id, last_activity_at, "
                "state, archived_at, deletion_state, active_operation_count "
                "FROM agent_sandboxes WHERE id = $1 FOR UPDATE",
                sandbox_id,
            )
            if group is None:
                return "not_found"
            if (
                group["generation"] != generation
                or group["container_id"] != container_id
                or group["last_activity_at"] != last_activity_at
            ):
                return "stale"
            if (group["archived_at"] is not None) == archived:
                return "accepted"
            if group["deletion_state"] in {"pending", "archived"}:
                return "busy"
            stale_host_removal = archived and allow_stale_host
            if archived:
                if stale_host_removal:
                    # Without a host row lock: the change is reversible, and a running
                    # observation restores visibility if the host returns.
                    host_online = await conn.fetchval(
                        """
                        SELECT EXISTS (
                            SELECT 1 FROM agent_runner_hosts
                            WHERE host = $1
                              AND last_heartbeat_at >= clock_timestamp()
                                  - make_interval(secs => $2)
                        )
                        """,
                        group["host"],
                        FRESH_AFTER_SECONDS,
                    )
                    if host_online:
                        return "host_online"
                elif group["state"] != "stopped" and group["deletion_state"] != "deleted":
                    return "not_stopped"
                busy = await conn.fetchval(_GROUP_WORK_PENDING_SQL, sandbox_id)
                if busy or group["active_operation_count"]:
                    return "busy"
            await self._record_history_event(
                conn,
                group=group,
                event_type="admin_inventory_archived" if archived else "admin_inventory_restored",
                source="admin",
                actor_id=actor_id,
                from_state="visible" if archived else "archived",
                to_state="archived" if archived else "visible",
                details={"container_present": container_id is not None}
                | ({"stale_host_removal": True} if stale_host_removal else {}),
            )
            await conn.execute(
                SET_ADMIN_ARCHIVED_GROUP_SQL,
                sandbox_id,
                archived,
            )
            await insert_audit_row(
                conn,
                action="agent.sandbox.archive" if archived else "agent.sandbox.restore",
                actor_id=actor_id,
                admin_ip=admin_ip,
                target_user_id=group["user_id"],
                details={
                    "sandbox_id": sandbox_id,
                    "host": group["host"],
                    "generation": generation,
                    "container_id": container_id,
                }
                | ({"stale_host_removal": True} if stale_host_removal else {}),
            )
        return "accepted"

    async def request_admin_delete(
        self,
        *,
        sandbox_id: str,
        generation: int,
        container_id: str | None,
        last_activity_at: datetime,
        actor_id: str,
        admin_ip: str,
        sandbox_manager_confirmed_stopped: bool = False,
        confirmed_docker_status: str | None = None,
        discard: bool = False,
        source: str = "admin",
    ) -> str:
        """Fence an idle stopped sandbox for deletion.

        A durable request closes admission before the host removes Docker. The
        default path exports and verifies an S3 archive first. ``discard``
        removes the exact stopped or dead container without uploading it. No native
        state or ledger row is removed until the host confirms that removal.
        An admin recovery may also repair a stale RUNNING row, but only after
        the API independently proves the exact host container is stopped or dead, and idle.
        ``source`` is ``system`` when it removes the sandbox of deleted chats.

        A ``cold`` group lives only in its checkpoint, so there is nothing to
        archive (``checkpoint_only``). Once the host it names is gone (removed,
        forgotten, or silent for ``SILENT_HOST_HANDOVER_SECONDS``), ``discard``
        deletes it at once without any host; until then it answers
        ``host_present``, and ``claimed`` when a host is claiming one of its
        turns to restore it.

        A group that records no container (its first turn failed before there was one, or
        its last restore failed) is deleted only by ``discard``, or without it while it has no
        checkpoint. Its host first proves that it holds none, and refuses to create one later.
        A host removed from the pool is not asked. ``container_id`` is then ``None``; any other
        deletion without one answers ``no_container``. While a chat that is not deleted waits for
        such a group, it answers ``restore_awaited`` (a checkpoint can be tried again) or
        ``turn_awaited`` (a queued message would run in it).

        ``discard`` also takes over a pending request whose archive is not stored yet, and
        answers ``archiving`` while a worker has that request. A request for an archive answers
        ``discarding`` while a discard is under way. Other results:
        ``accepted``, ``not_found``, ``stale``, ``busy`` and ``not_stopped``.
        """
        async with self._pool.acquire() as conn:
            # Without a lock, only to choose the path: each checks again under its own.
            without_container = await conn.fetchval(
                f"SELECT g.state = {GroupState.COLD.sql} OR {UNCONTAINED_GROUP_SQL} "
                "FROM agent_sandboxes g WHERE g.id = $1",
                sandbox_id,
            )
        if without_container:
            return await self._discard_without_container(
                sandbox_id=sandbox_id,
                generation=generation,
                container_id=container_id,
                last_activity_at=last_activity_at,
                actor_id=actor_id,
                admin_ip=admin_ip,
                source=source,
                discard=discard,
            )
        if container_id is None:
            return "no_container"
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute("SET LOCAL statement_timeout = '5s'")
            await _lock_members(conn, sandbox_id)
            group = await conn.fetchrow(
                "SELECT * FROM agent_sandboxes WHERE id = $1 FOR UPDATE", sandbox_id
            )
            if group is None:
                return "not_found"
            if (
                group["generation"] != generation
                or group["container_id"] != container_id
                or group["last_activity_at"] != last_activity_at
                # Handed over to its checkpoint since: reviewed again, as a cold sandbox.
                or group["state"] == GroupState.COLD
            ):
                return "stale"
            if group["deletion_state"] in {"pending", "archived"}:
                return await self._request_open_deletion(
                    conn,
                    group=group,
                    discard=discard,
                    actor_id=actor_id,
                    admin_ip=admin_ip,
                    source=source,
                )
            if group["deletion_state"] == "deleted":
                return "accepted"
            forced_stopped_recovery = (
                group["state"] == "running"
                and sandbox_manager_confirmed_stopped
                and confirmed_docker_status in {"stopped", "dead"}
            )
            if group["state"] != "stopped" and not forced_stopped_recovery:
                return "not_stopped"
            busy = await conn.fetchval(_GROUP_WORK_PENDING_SQL, sandbox_id)
            if busy or group["active_operation_count"]:
                return "busy"
            if forced_stopped_recovery:
                await conn.execute(
                    MEMBERS_CONFIRMED_STOPPED_SQL,
                    sandbox_id,
                )
            request_id = str(uuid4())
            await self._record_history_event(
                conn,
                group=group,
                event_type="admin_delete_requested",
                source=source,
                actor_id=actor_id,
                from_state=str(group["deletion_state"]),
                to_state="pending",
                details={"request_id": request_id, "discard": discard},
            )
            await conn.execute(
                REQUEST_ADMIN_DELETION_SQL,
                sandbox_id,
                request_id,
                forced_stopped_recovery,
                discard,
            )
            await self._audit_admin_deletion(
                conn,
                group=group,
                request_id=request_id,
                action="agent.sandbox.delete.requested",
                actor_id=actor_id,
                admin_ip=admin_ip,
                sandbox_manager_confirmed_stopped=forced_stopped_recovery,
                confirmed_docker_status=confirmed_docker_status,
            )
        return "accepted"

    async def _request_open_deletion(
        self,
        conn: asyncpg.Connection,
        *,
        group: Any,
        discard: bool,
        actor_id: str,
        admin_ip: str,
        source: str,
    ) -> str:
        """Resume a request whose retries stopped, or give up the archive it has yet to store.

        A discard keeps the request's id, under which the host holds the sandbox and what it packed.
        """
        state = str(group["deletion_state"])
        request_id = str(group["deletion_request_id"])
        exhausted = group["deletion_retry_exhausted_at"] is not None
        if group["deletion_discard"] and not discard and not exhausted:
            return "discarding"
        gives_up_archive = discard and state == "pending" and not group["deletion_discard"]
        if not gives_up_archive and not exhausted:
            return "accepted"
        if gives_up_archive:
            if await conn.fetchval(
                "SELECT $1::timestamptz > clock_timestamp()", group["deletion_claim_expires_at"]
            ):
                return "archiving"
            if not exhausted:
                await self._report_deletion_result(
                    conn, request_id=request_id, outcome="cancelled", reported_by=actor_id
                )
        await self._record_history_event(
            conn,
            group=group,
            event_type="admin_delete_requested" if gives_up_archive else "deletion_retry_resumed",
            source=source,
            actor_id=actor_id,
            from_state=state,
            to_state=state,
            details={"request_id": request_id} | ({"discard": True} if gives_up_archive else {}),
        )
        await conn.execute(RESUME_ADMIN_DELETION_SQL, group["id"], gives_up_archive)
        await self._audit_admin_deletion(
            conn,
            group=group,
            request_id=request_id,
            action=(
                "agent.sandbox.delete.requested"
                if gives_up_archive
                else "agent.sandbox.delete.retry_resumed"
            ),
            actor_id=actor_id,
            admin_ip=admin_ip,
            archive_key=group["deletion_archive_key"],
        )
        return "accepted"

    async def _discard_without_container(
        self,
        *,
        sandbox_id: str,
        generation: int,
        container_id: str | None,
        last_activity_at: datetime,
        actor_id: str,
        admin_ip: str,
        source: str,
        discard: bool,
    ) -> str:
        """Delete a ``cold`` group, or one that records no container.

        No host has to remove anything. One that records no container may still have one its host
        never reported, or that a frozen runner is about to create. So the request waits for the
        host, which proves that it holds none and refuses to create one later. A host that is gone
        (``DELETED_WITHOUT_HOST_SQL``) is not asked: the request and its completion commit
        together. Checkpoint objects stay in S3.

        A claim locks the queued turn it hands out before the group. One that committed first has a
        running turn (``busy``) or advanced the generation (``stale``), one still waiting for this
        group holds its turn and wins (``claimed``), and a later one finds the group in deletion.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute("SET LOCAL statement_timeout = '5s'")
            members = await _lock_threads_and_members(conn, sandbox_id)
            group = await conn.fetchrow(
                "SELECT * FROM agent_sandboxes WHERE id = $1 FOR UPDATE", sandbox_id
            )
            if group is None:
                return "not_found"
            if (
                group["generation"] != generation
                or group["container_id"] != container_id
                or group["last_activity_at"] != last_activity_at
            ):
                return "stale"
            if group["deletion_state"] == "deleted":
                return "accepted"
            facts = await conn.fetchrow(
                f"""
                SELECT g.state = {GroupState.COLD.sql} AS cold,
                       {UNCONTAINED_GROUP_SQL} AS uncontained,
                       {DELETED_WITHOUT_HOST_SQL} AS without_host,
                       {AWAITED_GROUP_SQL} AS awaited,
                       EXISTS (
                           SELECT 1 FROM agent_sandbox_checkpoints c
                           WHERE c.sandbox_id = g.id AND c.state IN ('reported', 'verified')
                       ) AS checkpointed
                FROM agent_sandboxes g WHERE g.id = $1
                """,
                sandbox_id,
            )
            if not (facts["cold"] or facts["uncontained"]):
                return "stale"
            if not discard and (facts["cold"] or facts["checkpointed"]):
                return "checkpoint_only"
            if group["deletion_state"] in {"pending", "archived"}:
                return await self._request_open_deletion(
                    conn,
                    group=group,
                    discard=True,
                    actor_id=actor_id,
                    admin_ip=admin_ip,
                    source=source,
                )
            if not (facts["uncontained"] or facts["without_host"]):
                return "host_present"
            busy = await conn.fetchval(_GROUP_WORK_PENDING_SQL, sandbox_id)
            if busy or group["active_operation_count"]:
                return "busy"
            if not await try_lock_queued_turns(conn, [member["thread_id"] for member in members]):
                return "claimed"
            if facts["awaited"]:
                return f"{facts['awaited']}_awaited"
            request_id = str(uuid4())
            evidence = {"checkpoint_only" if facts["cold"] else "never_created": True}
            await self._record_history_event(
                conn,
                group=group,
                event_type="admin_delete_requested",
                source=source,
                actor_id=actor_id,
                from_state=str(group["deletion_state"]),
                to_state="pending",
                details={"request_id": request_id, "discard": True} | evidence,
            )
            await conn.execute(REQUEST_ADMIN_DELETION_SQL, sandbox_id, request_id, False, True)
            await self._audit_admin_deletion(
                conn,
                group=group,
                request_id=request_id,
                action="agent.sandbox.delete.requested",
                actor_id=actor_id,
                admin_ip=admin_ip,
            )
            if facts["without_host"]:
                await self._complete_admin_sandbox_discard_in_transaction(
                    conn,
                    group=dict(group) | {"deletion_request_id": request_id},
                    members=members,
                    attempt_correlation_id=None,
                    evidence=evidence,
                    actor_id=actor_id,
                    source=source,
                )
        return "accepted"

    async def _end_changed_requests(self, conn: asyncpg.Connection) -> None:
        """Fail each request whose sandbox recorded no container and has changed since."""
        for group in await conn.fetch(
            _CHANGED_UNCONTAINED_REQUESTS_SQL, _DELETION_RETRY_EXHAUSTION_BATCH
        ):
            request_id = str(group["deletion_request_id"])
            await self._record_history_event(
                conn,
                group=group,
                event_type="deletion_failed",
                source="system",
                actor_id=_DELETION_WORKER,
                from_state="pending",
                to_state="failed",
                details={"request_id": request_id, "error": _CHANGED_SANDBOX_ERROR},
            )
            await conn.execute(
                FAIL_ADMIN_SANDBOX_DELETION_GROUP_SQL,
                group["id"],
                False,
                _CHANGED_SANDBOX_ERROR,
                None,
                False,
            )
            await self._fail_running_attempts(conn, [request_id], "reviewed_sandbox_changed")
            await self._report_deletion_result(conn, request_id=request_id, outcome="failed")

    @staticmethod
    async def _fail_running_attempts(
        conn: asyncpg.Connection, request_ids: list[str], failure_code: str
    ) -> None:
        """Settle what a worker left running of requests that end without it.

        In a savepoint: the attempt history is diagnostic and must not undo their end.
        """
        try:
            async with asyncio.timeout(_DELETION_ATTEMPT_TELEMETRY_TIMEOUT_SECONDS):
                async with conn.transaction():
                    await conn.execute(
                        """
                        UPDATE agent_sandbox_deletion_attempts
                        SET outcome='failed', failure_code=$2,
                            retry_class='operator_action', retry_scheduled=FALSE,
                            finished_at=NOW(), updated_at=NOW()
                        WHERE request_id = ANY($1::text[]) AND outcome='running'
                        """,
                        request_ids,
                        failure_code,
                    )
        except Exception:
            logger.warning(
                "Sandbox deletion exhaustion telemetry update failed",
                extra={"request_count": len(request_ids)},
            )

    async def claim_due_admin_sandbox_deletion(
        self, *, ttl_seconds: float, packing: bool | None = None
    ) -> dict[str, Any] | None:
        """Lease one pending or archive-verified deletion, within its persisted retry budget.

        ``packing`` leases only one whose sandbox its host has yet to pack and send, which may take
        hours, or only one that needs neither.
        """
        if ttl_seconds <= 0:
            raise ValueError("deletion claim TTL must be positive")
        async with self._pool.acquire() as conn, conn.transaction():
            await self._end_changed_requests(conn)
            exhausted = await conn.fetch(
                EXHAUST_SPENT_DELETIONS_SQL,
                DELETION_RETRY_MAX_ATTEMPTS,
                DELETION_RETRY_WINDOW_SECONDS,
                _DELETION_RETRY_EXHAUSTION_BATCH,
            )
            if exhausted:
                await self._fail_running_attempts(
                    conn,
                    [str(group["deletion_request_id"]) for group in exhausted],
                    "retry_budget_exhausted",
                )
            for group in exhausted:
                state = str(group["deletion_state"])
                request_id = str(group["deletion_request_id"])
                await self._record_history_event(
                    conn,
                    group=group,
                    event_type="deletion_retry_budget_exhausted",
                    source="system",
                    actor_id="sandbox-deletion-worker",
                    from_state=state,
                    to_state=state,
                    details={"request_id": request_id},
                )
                await self._report_deletion_result(conn, request_id=request_id, outcome="failed")

            row = await conn.fetchrow(
                CLAIM_DUE_DELETION_SQL,
                str(uuid4()),
                ttl_seconds,
                DELETION_RETRY_MAX_ATTEMPTS,
                DELETION_RETRY_WINDOW_SECONDS,
                packing,
            )
            if row is None:
                return None
            correlation_id: str | None = None
            attempt_number: int | None = None
            try:
                async with asyncio.timeout(_DELETION_ATTEMPT_TELEMETRY_TIMEOUT_SECONDS):
                    # In a savepoint: a failed diagnostic must not undo the claim.
                    async with conn.transaction():
                        correlation_id = str(uuid4())
                        attempt_number = int(
                            await conn.fetchval(
                                """
                                SELECT COALESCE(MAX(attempt_number), 0) + 1
                                FROM agent_sandbox_deletion_attempts WHERE request_id=$1
                                """,
                                row["deletion_request_id"],
                            )
                        )
                        await conn.execute(
                            """
                            UPDATE agent_sandbox_deletion_attempts
                            SET outcome='lease_expired', failure_code='claim_lease_expired',
                                retry_class='transient', retry_scheduled=TRUE,
                                finished_at=NOW(), updated_at=NOW()
                            WHERE request_id=$1 AND outcome='running'
                            """,
                            row["deletion_request_id"],
                        )
                        await conn.execute(
                            """
                            INSERT INTO agent_sandbox_deletion_attempts
                                (correlation_id, sandbox_id, request_id, host_id, attempt_number,
                                 stage, outcome)
                            VALUES ($1, $2, $3, $4, $5, 'sandbox_manager_resolution', 'running')
                            """,
                            correlation_id,
                            row["id"],
                            row["deletion_request_id"],
                            row["host"],
                            attempt_number,
                        )
            except Exception:
                logger.warning(
                    "Sandbox deletion attempt telemetry insert failed",
                    extra={"request_id": row["deletion_request_id"]},
                )
                # Neither value describes a persisted attempt after savepoint rollback.
                correlation_id = None
                attempt_number = None
        return {
            **dict(row),
            "deletion_attempt_correlation_id": correlation_id,
            "deletion_attempt_number": attempt_number,
        }

    async def update_admin_sandbox_deletion_attempt_stage(
        self,
        *,
        correlation_id: str,
        stage: str,
        sandbox_manager_status: int | None = None,
        cleanup_outcome: str | None = None,
    ) -> bool:
        """Record best-effort diagnostics without changing deletion fencing."""
        allowed_stages = {
            "sandbox_manager_resolution",
            "stop_verification",
            "archive_prepare",
            "upload_authorization",
            "archive_upload",
            "archive_verification",
            "durable_receipt",
            "container_removal",
            "database_finalization",
            "discard_container_removal",
            "discard_receipt_validation",
            "cleanup_abort",
        }
        allowed_cleanup = {None, "not_required", "pending", "acknowledged", "unconfirmed"}
        if stage not in allowed_stages or cleanup_outcome not in allowed_cleanup:
            return False
        if sandbox_manager_status is not None and not 100 <= sandbox_manager_status <= 599:
            sandbox_manager_status = None
        try:
            async with self._pool.acquire() as conn, conn.transaction():
                result = await conn.execute(
                    """
                    UPDATE agent_sandbox_deletion_attempts
                    SET stage=$2,
                        sandbox_manager_status=COALESCE($3, sandbox_manager_status),
                        cleanup_outcome=COALESCE($4, cleanup_outcome),
                        updated_at=NOW()
                    WHERE correlation_id=$1 AND outcome='running'
                    """,
                    correlation_id,
                    stage,
                    sandbox_manager_status,
                    cleanup_outcome,
                )
            return result.endswith(" 1")
        except Exception:
            logger.warning(
                "Sandbox deletion attempt telemetry update failed",
                extra={"correlation_id": correlation_id},
            )
            return False

    async def finish_admin_sandbox_deletion_attempt(
        self,
        *,
        correlation_id: str,
        failure_code: str,
        sandbox_manager_status: int | None,
        retry_class: str,
        cleanup_outcome: str,
    ) -> bool:
        """Settle an attempt whose claim was lost as ``lease_expired``, with sanitized details."""
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", failure_code):
            return False
        if retry_class not in {"transient", "permanent", "operator_action"}:
            return False
        if sandbox_manager_status is not None and not 100 <= sandbox_manager_status <= 599:
            sandbox_manager_status = None
        if cleanup_outcome not in {"not_required", "pending", "acknowledged", "unconfirmed"}:
            cleanup_outcome = "unconfirmed"
        try:
            async with self._pool.acquire() as conn, conn.transaction():
                return await _write_attempt_result(
                    conn,
                    correlation_id=correlation_id,
                    outcome="lease_expired",
                    failure_code=failure_code,
                    sandbox_manager_status=sandbox_manager_status,
                    retry_class=retry_class,
                    cleanup_outcome=cleanup_outcome,
                )
        except Exception:
            logger.warning(
                "Sandbox deletion attempt result could not be recorded",
                extra={"correlation_id": correlation_id},
            )
            return False

    async def record_admin_sandbox_archive(
        self,
        *,
        sandbox_id: str,
        request_id: str,
        claim_token: str,
        generation: int,
        container_id: str,
        archive_key: str,
        sha256: str,
        size_bytes: int,
        archive_version_id: str | None = None,
        composite_sha256: str | None = None,
    ) -> bool:
        """Checkpoint an independently verified S3 receipt under the live worker lease.

        ``composite_sha256`` is S3's checksum of an archive stored in parts.
        """
        if not archive_key.startswith("s3://") or not re.fullmatch(r"[0-9a-f]{64}", sha256):
            raise ValueError("verified archive requires an S3 location and SHA256 digest")
        if size_bytes <= 0:
            raise ValueError("verified archive must contain data")
        async with self._pool.acquire() as conn, conn.transaction():
            group = await self._locked_admin_deletion(
                conn, sandbox_id, request_id, claim_token, generation, container_id
            )
            if group is None:
                return False
            if group["deletion_cleanup_required"]:
                return False
            if group["deletion_state"] == "archived":
                return (
                    group["deletion_archive_key"] == archive_key
                    and group["deletion_sha256"] == sha256
                    and group["deletion_size_bytes"] == size_bytes
                    and group["deletion_archive_version_id"] == archive_version_id
                    and group["deletion_composite_sha256"] == composite_sha256
                )
            if group["deletion_state"] != "pending":
                return False
            await self._record_history_event(
                conn,
                group=group,
                event_type="deletion_archive_verified",
                source="system",
                actor_id="sandbox-deletion-worker",
                from_state="pending",
                to_state="archived",
                details={
                    "request_id": request_id,
                    "archive_key": archive_key,
                    "archive_version_id": archive_version_id,
                    "sha256": sha256,
                    "size_bytes": size_bytes,
                },
            )
            await conn.execute(
                RECORD_ADMIN_SANDBOX_ARCHIVE_GROUP_SQL,
                sandbox_id,
                archive_key,
                sha256,
                size_bytes,
                archive_version_id,
                composite_sha256,
            )
        return True

    async def renew_admin_sandbox_deletion_claim(
        self,
        *,
        sandbox_id: str,
        request_id: str,
        claim_token: str,
        generation: int,
        container_id: str | None,
        ttl_seconds: float = 300,
        for_cleanup: bool = False,
        cleanup_archive_key: str | None = None,
        cleanup_status: int | None = None,
    ) -> bool:
        """Extend an unexpired exact worker claim before bounded host cleanup.

        ``cleanup_status`` is the host's answer that the first cleanup of a request follows. It is
        kept in the sandbox's events.
        """
        if ttl_seconds <= 0:
            raise ValueError("deletion claim TTL must be positive")
        if for_cleanup and not cleanup_archive_key:
            raise ValueError("archive cleanup requires the original object key")
        async with self._pool.acquire() as conn, conn.transaction():
            group = await self._locked_admin_deletion(
                conn, sandbox_id, request_id, claim_token, generation, container_id
            )
            if group is None or group["deletion_state"] not in {"pending", "archived"}:
                return False
            if for_cleanup and (
                group["deletion_state"] != "pending"
                or (
                    group["deletion_cleanup_required"]
                    and group["deletion_cleanup_archive_key"] != cleanup_archive_key
                )
            ):
                return False
            if for_cleanup and not group["deletion_cleanup_required"]:
                # The worker may end before it records the failure, and later attempts only clean up.
                await self._record_history_event(
                    conn,
                    group=group,
                    event_type="deletion_cleanup_started",
                    source="system",
                    actor_id=_DELETION_WORKER,
                    from_state="pending",
                    to_state="pending",
                    details={"request_id": request_id, "sandbox_manager_status": cleanup_status},
                )
            await conn.execute(
                RENEW_ADMIN_SANDBOX_DELETION_CLAIM_GROUP_SQL,
                sandbox_id,
                ttl_seconds,
                for_cleanup,
                cleanup_archive_key,
            )
        return True

    @staticmethod
    async def _finish_deletion_attempt_in_transaction(
        conn: asyncpg.Connection, *, correlation_id: str, **result: Any
    ) -> None:
        """Record a worker's terminal outcome with its fenced state transition.

        In a savepoint: a failed diagnostic must not undo the transition.
        """
        try:
            async with asyncio.timeout(_DELETION_ATTEMPT_TELEMETRY_TIMEOUT_SECONDS):
                async with conn.transaction():
                    if not await _write_attempt_result(
                        conn, correlation_id=correlation_id, **result
                    ):
                        raise RuntimeError(
                            "sandbox deletion attempt outcome lost its transaction fence"
                        )
        except Exception:
            logger.warning(
                "Sandbox deletion attempt outcome write failed",
                extra={"correlation_id": correlation_id},
            )

    async def complete_admin_sandbox_deletion(
        self,
        *,
        sandbox_id: str,
        request_id: str,
        claim_token: str,
        generation: int,
        container_id: str,
        attempt_correlation_id: str | None = None,
    ) -> bool:
        """Retain the archive and ledger after an exact host deletion acknowledgement."""
        async with self._pool.acquire() as conn, conn.transaction():
            members = await _lock_threads_and_members(conn, sandbox_id)
            group = await self._locked_admin_deletion(
                conn, sandbox_id, request_id, claim_token, generation, container_id
            )
            if group is None:
                return False
            if group["deletion_state"] == "deleted":
                return True
            if group["deletion_state"] != "archived":
                return False
            await self._record_history_event(
                conn,
                group=group,
                event_type="deletion_completed",
                source="system",
                actor_id="sandbox-deletion-worker",
                from_state="archived",
                to_state="deleted",
                details={
                    "request_id": request_id,
                    "archive_key": group["deletion_archive_key"],
                    "archive_version_id": group["deletion_archive_version_id"],
                    "sha256": group["deletion_sha256"],
                    "size_bytes": group["deletion_size_bytes"],
                },
            )
            await conn.execute(
                COMPLETE_ADMIN_DELETION_SQL,
                sandbox_id,
            )
            if attempt_correlation_id is not None:
                await self._finish_deletion_attempt_in_transaction(
                    conn,
                    correlation_id=attempt_correlation_id,
                    outcome="succeeded",
                )
            await conn.execute(
                LOSE_GROUP_MEMBERS_SQL,
                sandbox_id,
            )
            for member in members:
                await end_turns(conn, ContextLost(member["thread_id"], _DELETED_CAUSE))
            await self._report_deletion_result(
                conn,
                request_id=request_id,
                outcome="applied",
                details={
                    "archive_key": group["deletion_archive_key"],
                    "sha256": group["deletion_sha256"],
                    "size_bytes": group["deletion_size_bytes"],
                },
            )
        return True

    async def complete_admin_sandbox_discard(
        self,
        *,
        sandbox_id: str,
        request_id: str,
        claim_token: str,
        generation: int,
        container_id: str | None,
        attempt_correlation_id: str | None = None,
        reclaimed_quiet_seconds: float | None = None,
    ) -> bool:
        """Mark native context lost after the host removes a container with no archive.

        With ``reclaimed_quiet_seconds`` the discard finishes without that
        host, which can never confirm it: only when its provider confirmed the
        machine it ran on terminated and it has been silent that long
        (``RECLAIMED_HOST_SQL``). The container went with the machine.
        Otherwise this returns ``False`` and changes nothing. The optional
        attempt id closes the external attempt in the same fenced transition.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            members = await _lock_threads_and_members(conn, sandbox_id)
            group = await self._locked_admin_deletion(
                conn, sandbox_id, request_id, claim_token, generation, container_id
            )
            if group is None:
                return False
            if group["deletion_state"] == "deleted":
                return bool(group["deletion_discard"])
            if group["deletion_state"] != "pending" or not group["deletion_discard"]:
                return False
            host_reclaimed = reclaimed_quiet_seconds is not None
            if host_reclaimed and not await conn.fetchval(
                "SELECT " + RECLAIMED_HOST_SQL.format(host="$1", quiet="$2"),
                group["host"],
                reclaimed_quiet_seconds,
            ):
                return False
            await self._complete_admin_sandbox_discard_in_transaction(
                conn,
                group=group,
                members=members,
                attempt_correlation_id=attempt_correlation_id,
                evidence=(
                    {"host_reclaimed": True}
                    if host_reclaimed
                    else {"container_absent": True}
                    if container_id is None
                    else {}
                ),
            )
        return True

    async def recover_reclaimed_admin_sandbox_discard(
        self, *, reclaimed_quiet_seconds: float
    ) -> bool:
        """Finish one discard whose host is gone, without spending another attempt.

        The host's machine is one its provider confirmed gone, or the group records no container
        and its host was removed from the pool.

        The provider state and quiet-host interval are checked again under the
        sandbox row lock. This recovery remains available after automatic
        retries stop, whether the bounded budget is exhausted or the failure
        requires operator action. No retry counter is consumed.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            candidate = await conn.fetchrow(
                f"""
                SELECT g.id, g.deletion_request_id, g.generation, g.container_id
                FROM agent_sandboxes g
                WHERE g.deletion_state = {DeletionState.PENDING.sql} AND g.deletion_discard
                  AND g.deletion_request_id IS NOT NULL
                  AND g.generation = g.deletion_generation
                  AND g.container_id IS NOT DISTINCT FROM g.deletion_container_id
                  AND g.last_activity_at = g.deletion_last_activity_at
                  AND (g.deletion_claim_expires_at IS NULL
                       OR g.deletion_claim_expires_at <= clock_timestamp())
                  AND (
                      (g.deletion_retry_exhausted_at IS NOT NULL
                       AND {RECLAIMED_HOST_SQL.format(host="g.host", quiet="$1")})
                      OR (g.deletion_container_id IS NULL AND {DELETED_WITHOUT_HOST_SQL})
                  )
                """
                " ORDER BY g.deletion_requested_at, g.id LIMIT 1",
                reclaimed_quiet_seconds,
            )
            if candidate is None:
                return False

            sandbox_id = str(candidate["id"])
            members = await _lock_threads_and_members(conn, sandbox_id)
            group = await conn.fetchrow(
                f"""
                SELECT * FROM agent_sandboxes
                WHERE id = $1 AND deletion_request_id = $2
                  AND generation = $3 AND container_id IS NOT DISTINCT FROM $4
                  AND deletion_state = {DeletionState.PENDING.sql} AND deletion_discard
                  AND generation = deletion_generation
                  AND container_id IS NOT DISTINCT FROM deletion_container_id
                  AND last_activity_at = deletion_last_activity_at
                  AND (deletion_claim_expires_at IS NULL
                       OR deletion_claim_expires_at <= clock_timestamp())
                FOR UPDATE
                """,
                sandbox_id,
                candidate["deletion_request_id"],
                candidate["generation"],
                candidate["container_id"],
            )
            if group is None:
                return False
            gone = await conn.fetchrow(_WITHOUT_HOST_SQL, sandbox_id, reclaimed_quiet_seconds)
            if not (gone["reclaimed"] or gone["uncontained"]):
                return False

            await self._complete_admin_sandbox_discard_in_transaction(
                conn,
                group=group,
                members=members,
                attempt_correlation_id=None,
                evidence={"host_reclaimed" if gone["reclaimed"] else "host_gone": True},
            )
            running_attempts = await conn.fetch(
                "SELECT correlation_id FROM agent_sandbox_deletion_attempts "
                "WHERE request_id = $1 AND sandbox_id = $2 AND outcome = 'running' "
                "ORDER BY attempt_number",
                candidate["deletion_request_id"],
                sandbox_id,
            )
            for attempt in running_attempts:
                await self._finish_deletion_attempt_in_transaction(
                    conn,
                    correlation_id=str(attempt["correlation_id"]),
                    outcome="succeeded",
                )
        return True

    async def _complete_admin_sandbox_discard_in_transaction(
        self,
        conn: asyncpg.Connection,
        *,
        group: Any,
        members: Any,
        attempt_correlation_id: str | None,
        evidence: dict[str, Any],
        actor_id: str = _DELETION_WORKER,
        source: str = "system",
    ) -> None:
        """Apply one locked discard finalization and its durable audit trail.

        ``evidence`` is what shows that no container is left, when no host removed one. The
        checkpoint receipts of a ``cold`` group, and of one without a container, are retired.
        """
        request_id = str(group["deletion_request_id"])
        sandbox_id = str(group["id"])
        if group["state"] == GroupState.COLD or group["container_id"] is None:
            retired = await conn.fetch(_RETIRE_CHECKPOINTS_SQL, sandbox_id)
            evidence = evidence | {"retired_checkpoints": len(retired)}
        await self._record_history_event(
            conn,
            group=group,
            event_type="deletion_completed",
            source=source,
            actor_id=actor_id,
            from_state="pending",
            to_state="deleted",
            details={"request_id": request_id, "discard": True} | evidence,
        )
        await conn.execute(
            COMPLETE_ADMIN_DELETION_SQL,
            sandbox_id,
        )
        if attempt_correlation_id is not None:
            await self._finish_deletion_attempt_in_transaction(
                conn,
                correlation_id=attempt_correlation_id,
                outcome="succeeded",
            )
        await conn.execute(
            LOSE_GROUP_MEMBERS_SQL,
            sandbox_id,
        )
        for member in members:
            await end_turns(conn, ContextLost(member["thread_id"], _DELETED_CAUSE))
        await self._report_deletion_result(
            conn,
            request_id=request_id,
            outcome="applied",
            details={"discarded": True} | evidence,
            reported_by=actor_id,
        )

    async def fail_admin_sandbox_deletion(
        self,
        *,
        sandbox_id: str,
        request_id: str,
        claim_token: str,
        generation: int,
        container_id: str | None,
        error: str,
        retain_pending: bool = False,
        attempt_correlation_id: str | None = None,
        failure_code: str | None = None,
        sandbox_manager_status: int | None = None,
        retry_class: str | None = None,
        cleanup_outcome: str = "not_required",
    ) -> DeletionFailureDecision:
        """Apply a fenced failure transition and return its persisted retry decision."""
        async with self._pool.acquire() as conn, conn.transaction():
            group = await self._locked_admin_deletion(
                conn, sandbox_id, request_id, claim_token, generation, container_id
            )
            if group is None or group["deletion_state"] not in {"pending", "archived"}:
                return DeletionFailureDecision(
                    recorded=False,
                    retry_scheduled=False,
                    retry_at=None,
                    terminal_reason="fence_lost",
                )
            window_open = bool(
                await conn.fetchval(
                    "SELECT $1::timestamptz > clock_timestamp() - make_interval(secs => $2)",
                    group["deletion_retry_started_at"],
                    DELETION_RETRY_WINDOW_SECONDS,
                )
            )
            decision = decide_deletion_failure(
                DeletionFailure(
                    deletion_state=str(group["deletion_state"]),
                    retry_count=int(group["deletion_retry_count"]),
                    window_open=window_open,
                    retain_pending=retain_pending,
                    retry_class=retry_class,
                    error=error,
                )
            )
            state = str(group["deletion_state"])
            await self._record_history_event(
                conn,
                group=group,
                event_type="deletion_failed",
                source="system",
                actor_id="sandbox-deletion-worker",
                from_state=state,
                to_state=state if decision.retry_stopped else "failed",
                details={
                    "request_id": request_id,
                    "retry_scheduled": decision.retry_scheduled,
                    "retry_exhausted": decision.retry_exhausted,
                    "retry_stopped": decision.retry_stopped,
                    "retry_class": decision.retry_class,
                    "sandbox_manager_status": sandbox_manager_status,
                    "error": decision.error[:500],
                },
            )
            updated = await conn.fetchrow(
                FAIL_ADMIN_SANDBOX_DELETION_GROUP_SQL,
                sandbox_id,
                decision.retry_scheduled,
                decision.error,
                decision.delay_seconds,
                decision.retry_stopped,
            )
            if attempt_correlation_id is not None:
                await self._finish_deletion_attempt_in_transaction(
                    conn,
                    correlation_id=attempt_correlation_id,
                    outcome="retrying" if decision.retry_scheduled else "failed",
                    failure_code=(
                        "retry_budget_exhausted" if decision.retry_exhausted else failure_code
                    ),
                    sandbox_manager_status=sandbox_manager_status,
                    retry_class=decision.retry_class,
                    retry_scheduled=decision.retry_scheduled,
                    cleanup_outcome=cleanup_outcome,
                )
            if not decision.retry_scheduled:
                await self._report_deletion_result(conn, request_id=request_id, outcome="failed")
            if updated is None:
                raise RuntimeError("sandbox deletion failure transition lost its row")
            return DeletionFailureDecision(
                recorded=True,
                retry_scheduled=decision.retry_scheduled,
                retry_at=updated["deletion_retry_at"],
                terminal_reason=decision.terminal_reason,
            )

    @staticmethod
    async def _locked_admin_deletion(
        conn: asyncpg.Connection,
        sandbox_id: str,
        request_id: str,
        claim_token: str,
        generation: int,
        container_id: str | None,
    ) -> Any:
        """Reject stale workers, changed reviewed identity and expired claims."""
        group = await conn.fetchrow(
            f"""
            SELECT * FROM agent_sandboxes g
            WHERE id = $1 AND deletion_request_id = $2 AND deletion_claim_token = $3
              AND generation = $4 AND container_id IS NOT DISTINCT FROM $5
              AND generation = deletion_generation
              AND container_id IS NOT DISTINCT FROM deletion_container_id
              AND last_activity_at = deletion_last_activity_at
              AND (g.state = {GroupState.STOPPED.sql} OR {UNCONTAINED_GROUP_SQL}
                   OR deletion_state = {DeletionState.DELETED.sql})
            FOR UPDATE
            """,
            sandbox_id,
            request_id,
            claim_token,
            generation,
            container_id,
        )
        if group is None or group["deletion_state"] == "deleted":
            return group
        return (
            group
            if await conn.fetchval(
                "SELECT deletion_claim_expires_at > clock_timestamp() "
                "FROM agent_sandboxes WHERE id = $1",
                sandbox_id,
            )
            else None
        )

    @staticmethod
    async def _audit_admin_deletion(
        conn: asyncpg.Connection,
        *,
        group: Any,
        request_id: str,
        action: str,
        actor_id: str,
        admin_ip: str,
        archive_key: str | None = None,
        sandbox_manager_confirmed_stopped: bool = False,
        confirmed_docker_status: str | None = None,
    ) -> None:
        """Record a deletion request, or its resumption, with its transition.

        With its result it is what remains of the deletion once the account is erased, and a
        server is only released when its receipts match (``recorded_host_state``).
        """
        await insert_audit_row(
            conn,
            action=action,
            actor_id=actor_id,
            admin_ip=admin_ip,
            target_user_id=group["user_id"],
            details={
                "sandbox_id": group["id"],
                "thread_id": group["origin_thread_id"],
                "request_id": request_id,
                "host": group["host"],
                "generation": group["generation"],
                "container_id": group["container_id"],
                "archive_key": archive_key,
            }
            | (
                {
                    "force": True,
                    "sandbox_manager_confirmed_stopped": True,
                    "docker_status": confirmed_docker_status,
                }
                if sandbox_manager_confirmed_stopped
                else {}
            ),
        )

    @staticmethod
    async def _report_deletion_result(
        conn: asyncpg.Connection,
        *,
        request_id: str,
        outcome: FinalOutcome,
        details: dict[str, Any] | None = None,
        reported_by: str = _DELETION_WORKER,
    ) -> None:
        """The deletion request's final result; the worker's steps stay in the history."""
        await report_final_outcome(
            conn,
            requested_actions=_DELETION_REQUESTS,
            correlation_id=request_id,
            outcome=outcome,
            reported_by=reported_by,
            details=details,
        )
