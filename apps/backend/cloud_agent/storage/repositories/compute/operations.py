"""Compute operations: intents, worker leases, cancellation and retry."""

from __future__ import annotations

from typing import Any

import asyncpg

from cloud_agent.domain.admin_tokens import is_administrator
from cloud_agent.domain.compute import (
    ENDING_A_COPY,
    acquisition_absence_confirmable,
    autoscaling_acquire_can_cancel,
    autoscaling_operation_is_terminal,
    autoscaling_retirement_needs_settlement,
    discard_request_id,
    fingerprint as operation_fingerprint,
    last_copy_reason,
    retirement_cancellable,
    rotation_kept_last_copy,
    rotation_needs_source,
    rotation_outlived_source,
    rotation_stuck,
    rotation_switching,
)
from cloud_agent.domain.metrics import BackgroundQueue
from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.storage._sql.compute_admission import lock_compute_entry
from cloud_agent.storage._sql.compute_inventory import load_taken_as_gone
from cloud_agent.storage._sql.compute_observation import TERMINAL_STATES
from cloud_agent.storage._sql.hosts import cancel_enroll_tokens
from cloud_agent.storage._sql.queue_figures import queue_figures_sql
from cloud_agent.storage._sql.rows import load_json
from cloud_agent.storage.repositories.compute._common import (
    ComputeRepositoryBase,
    _json,
    _lock_dispatch,
    _optional_row,
    _row,
)

#: How long a worker's lease on an operation lasts, in seconds.
_LEASE_SECONDS = 120.0

#: Of an operation ``o``: its next look has come, or the worker that held it is gone.
_LOOKED_AT_NOW_SQL = """((o.state IN ('pending','waiting') AND o.next_attempt_at<=clock_timestamp())
                       OR (o.state='running' AND o.lease_expires_at<=clock_timestamp()))"""

#: Of an operation ``o`` and its server ``a``: it is still wanted once the server's release is
#: committed.
_STILL_WANTED_SQL = """(a.release_committed_at IS NULL OR o.kind IN ('retire','inspect','discard')
                       -- Its Host runs on the replacement: only the cleanup is left.
                       OR (o.kind='rotate' AND o.result->>'verified'='true'))"""

#: Of an operation ``o`` and any other, ``busy``: it waits for that one, which holds its server.
_WAITS_FOR_SQL = """busy.allocation_id=o.allocation_id AND busy.id<>o.id
                      AND (busy.state='running' OR busy.state='unknown' OR (busy.state='waiting' AND busy.result->>'external_pending'='true'))
                      AND NOT (o.kind='rotate' AND busy.kind='extend'
                               AND busy.state='waiting')
                      -- It asks for another resource than the one that is waited for.
                      AND NOT (o.parameters ? 'looks_for_gone' AND busy.state<>'running')
                      AND NOT (busy.state='running' AND busy.lease_expires_at<=clock_timestamp()
                               AND o.state='running' AND o.created_at<busy.created_at)"""

_CLAIM_SQL = f"""SELECT o.* FROM agent_compute_operations o
                LEFT JOIN agent_compute_allocations a ON a.id=o.allocation_id
                WHERE {_LOOKED_AT_NOW_SQL}
                  AND ($1::text[] IS NULL OR o.kind=ANY($1::text[]))
                  AND {_STILL_WANTED_SQL}
                  -- OFFSET 0 has each operation read the rows of its own server alone. Until a
                  -- backlog is in the statistics, PostgreSQL would read all open ones each time.
                  AND NOT EXISTS (SELECT 1 FROM (
                      SELECT * FROM agent_compute_operations
                      WHERE allocation_id=o.allocation_id OFFSET 0) busy
                    WHERE {_WAITS_FOR_SQL})
                ORDER BY (o.state='running') DESC,o.created_at LIMIT 1 FOR UPDATE OF o SKIP LOCKED"""

#: Given up are the states :meth:`OperationsMixin.retry_operation` starts from, and what a
#: committed release left open. Each open operation carries ``beside``, the ones of its server that
#: can hold it, collected in one pass over the open ones. A subquery or a join over them would read
#: them all once for each open operation: the planner expects few until a backlog is in the
#: statistics.
OPERATION_FIGURES_SQL = queue_figures_sql(
    BackgroundQueue.COMPUTE_OPERATIONS,
    f"""
    WITH unfinished AS (
        SELECT o FROM agent_compute_operations o WHERE state IN ('pending', 'running', 'waiting')
        UNION ALL
        SELECT o FROM agent_compute_operations o WHERE state = 'unknown'
    ), by_server AS (
        SELECT (o).*, array_agg(o)
                   FILTER (WHERE (o).allocation_id IS NOT NULL AND (o).state <> 'pending')
                   OVER (PARTITION BY (o).allocation_id) AS beside
        FROM unfinished
    )
    SELECT CASE WHEN {_LOOKED_AT_NOW_SQL}
                 AND NOT EXISTS (SELECT 1 FROM unnest(o.beside) busy WHERE {_WAITS_FOR_SQL})
                THEN CASE o.state WHEN 'running' THEN o.lease_expires_at ELSE o.next_attempt_at END
           END AS due_since,
           {_STILL_WANTED_SQL} IS NOT TRUE AS given_up
    FROM by_server o
    LEFT JOIN agent_compute_allocations a ON a.id = o.allocation_id
    WHERE o.state <> 'unknown'
      AND NOT (o.state = 'running' AND o.lease_expires_at > clock_timestamp())
    UNION ALL
    SELECT NULL, TRUE FROM agent_compute_operations
    WHERE state IN ('blocked', 'failed', 'unknown')
    """,
)

#: What a cancelled move says when its old server is released and its replacement stays.
_REPLACEMENT_KEPT = (
    "The move was cancelled after its old server was released. Its replacement stays as a server "
    "of its own. Unless renewal is on, its lease ends and the files on it end with it. The key the "
    "old server copied with may still be authorized on it: remove the ca-transfer line from "
    "~/.ssh/authorized_keys there."
)
_COPY_KEPT = (
    f"{_REPLACEMENT_KEPT} Deletions of the Host's chats and erasures of their accounts wait until "
    f"it has ended. {ENDING_A_COPY}"
)


#: The replacement of move ``$1`` that may hold files of its Host, unless its release is queued.
_COPIED_REPLACEMENT_SQL = """
    SELECT a.id FROM agent_compute_operations o
    JOIN agent_compute_allocations a ON a.id=o.allocation_id
    WHERE o.kind='acquire' AND o.parameters->>'rotation_operation_id'=$1
      AND o.result->>'copy_started'='true' AND a.release_committed_at IS NULL
      AND a.observed_state NOT IN ('terminated','absent')
      AND NOT EXISTS (
          SELECT 1 FROM agent_compute_operations d WHERE d.request_id='discard:' || a.id)
    LIMIT 1"""


async def _lock_operation(conn: Any, operation_id: str) -> Any:
    """Lock one operation against its removal, its claim and its worker."""
    await lock_compute_entry(conn, exclusive=True)
    await _lock_dispatch(conn)
    row = await conn.fetchrow(
        "SELECT * FROM agent_compute_operations WHERE id=$1 FOR UPDATE", operation_id
    )
    if row is None:
        raise StorageConflict(ConflictCode.OPERATION_NOT_FOUND)
    return row


class OperationsMixin(ComputeRepositoryBase):
    """Operation intents, their worker leases, and how they end."""

    async def create_operation(
        self,
        *,
        request_id: str,
        fingerprint: str,
        kind: str,
        allocation_id: str | None,
        parameters: dict[str, Any],
        requested_by: str | None,
    ) -> dict[str, Any]:
        """Persist an idempotent operation with immutable execution parameters."""
        async with self._pool.acquire() as conn, conn.transaction():
            existing = await self._existing_request(conn, request_id, fingerprint)
            if existing is not None:
                return existing
            if allocation_id:
                allocation = await conn.fetchrow(
                    "SELECT * FROM agent_compute_allocations WHERE id=$1 FOR UPDATE", allocation_id
                )
                if allocation is None:
                    raise StorageConflict(ConflictCode.ALLOCATION_NOT_FOUND)
                expected_revision = parameters.get("expected_revision")
                if (
                    kind == "retire"
                    and expected_revision is not None
                    and allocation["revision"] != expected_revision
                ):
                    raise StorageConflict(ConflictCode.REVISION_CONFLICT)
                if allocation["release_committed_at"] is not None and kind != "inspect":
                    raise StorageConflict(ConflictCode.RELEASE_COMMITTED)
                if kind == "rotate" and await self._release_requested(conn, allocation):
                    # The move could not begin, and would keep the server's records.
                    raise StorageConflict(ConflictCode.RESOURCE_RETIRING)
                if kind == "retire":
                    existing = await self._existing_request(conn, request_id, fingerprint)
                    if existing is not None:
                        return existing
                    await self._require_no_move(conn, allocation, requested_by)
                    if await conn.fetchval(
                        """SELECT 1 FROM agent_compute_operations
                           WHERE allocation_id=$1 AND kind='retire'
                             AND state IN ('pending','running','waiting','blocked','unknown')
                           LIMIT 1""",
                        allocation_id,
                    ):
                        raise StorageConflict(ConflictCode.OPERATION_IN_FLIGHT)
                if kind == "inspect":
                    await self._forget_ended_inspections(conn, allocation_id)
            try:
                async with conn.transaction():
                    return await self._insert_operation(
                        conn,
                        request_id=request_id,
                        fingerprint=fingerprint,
                        kind=kind,
                        allocation_id=allocation_id,
                        parameters=parameters,
                        requested_by=requested_by,
                    )
            except asyncpg.UniqueViolationError as exc:
                if exc.constraint_name == "idx_compute_one_active_rotation":
                    raise StorageConflict(ConflictCode.ROTATION_IN_PROGRESS) from None
                raise

    @staticmethod
    async def _forget_ended_inspections(conn: Any, allocation_id: str) -> None:
        """Keep one day of a server's ended reads: each one's outcome is on the server's own row.

        A read that an administrator retried or stopped stays: the audit log takes the result of
        that request from it. So does a look that learned something about a server taken as gone.
        The open states are named, because a refused read ends ``blocked``.
        """
        await conn.execute(
            """DELETE FROM agent_compute_operations WHERE id IN (
                   SELECT o.id FROM agent_compute_operations o
                   WHERE o.allocation_id=$1 AND o.kind='inspect'
                     AND o.state NOT IN ('pending','running','waiting','unknown')
                     AND o.created_at<NOW()-INTERVAL '1 day'
                     AND NOT o.result ? 'taken_as_gone'
                     AND NOT EXISTS (SELECT 1 FROM agent_admin_audit_log l
                                     WHERE l.correlation_id=o.id)
                   FOR UPDATE OF o SKIP LOCKED)""",
            allocation_id,
        )

    @staticmethod
    async def _release_requested(conn: Any, allocation: Any) -> bool:
        """Whether a release is open, also one that has not run and marked the server yet."""
        return allocation["desired_state"] != "present" or bool(
            await conn.fetchval(
                """SELECT 1 FROM agent_compute_operations
                   WHERE allocation_id=$1 AND kind='retire'
                     AND state NOT IN ('succeeded','failed','cancelled') LIMIT 1""",
                allocation["id"],
            )
        )

    @staticmethod
    async def _require_no_move(conn: Any, allocation: Any, requested_by: str | None) -> None:
        """Refuse to release a server that an open move still needs.

        Only an administrator may release one whose move is stuck: it would otherwise stay rented
        for as long as every retry of the move fails.
        """
        found = await conn.fetchrow(
            """SELECT state,result FROM agent_compute_operations
               WHERE allocation_id=$1 AND kind='rotate'
                 AND state NOT IN ('succeeded','failed','cancelled')""",
            allocation["id"],
        )
        if found is None:
            return
        move = _row(found)
        if rotation_needs_source(move, allocation) and not (
            rotation_stuck(move) and is_administrator(requested_by)
        ):
            raise StorageConflict(
                ConflictCode.ROTATION_SWITCHING
                if rotation_switching(move["result"])
                else ConflictCode.ROTATION_IN_PROGRESS
            )

    async def get_operation(self, operation_id: str) -> dict[str, Any] | None:
        """Read the durable state and recovery receipt of one operation."""
        async with self._pool.acquire() as conn:
            return _optional_row(
                await conn.fetchrow(
                    "SELECT * FROM agent_compute_operations WHERE id=$1", operation_id
                )
            )

    async def taken_as_gone(self, allocation_id: str) -> list[dict[str, Any]]:
        """What this server's operations took as gone without proof and still look for.

        One row, or none: ``entries`` is the newest record of each resource, and ``looking`` says whether a look
        for them has not ended.
        """
        async with self._pool.acquire() as conn:
            return await load_taken_as_gone(conn, allocation_id)

    async def list_operations(
        self,
        *,
        allocation_id: str | None = None,
        request_id: str | None = None,
        kinds: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Find recent operation state, including recovery by request ID.

        Newest first: the 200 newest matches, every match not yet settled
        however old, every failed or blocked acquisition of a server not
        confirmed gone, the newest renewal of each such server whatever came of
        it, and what failed or was blocked last of each other kind on it, except
        an inspection, until an update or a replacement of it succeeds later. A
        renewal that stopped before such a success is listed with that success,
        which says that nobody has to act on it.

        Each live server is inspected every few minutes, so newer rows soon push
        an acquisition out of the window. One whose outcome is unknown holds its
        server until an administrator adopts or retries it, and one that stopped
        past its first step holds it until a retry or "Nothing was created"
        settles it; the Servers page reaches either only through this listing. A
        renewal that was refused leaves the server to end with its lease, and
        the server's page says when its lease was last asked for. A server has
        one acquisition and a few kinds of operation, so this stays small,
        unlike its stream of inspections.
        """
        async with self._pool.acquire() as conn:
            return [
                _row(r)
                for r in await conn.fetch(
                    """WITH newest AS (
                    -- Of each kind on each live server but the inspections, which are nearly all
                    -- rows and never far back. A request is looked up without them.
                    SELECT DISTINCT ON (o.allocation_id,o.kind)
                           o.id,o.allocation_id,o.kind,o.state,o.created_at
                    FROM agent_compute_operations o
                    JOIN agent_compute_allocations a ON a.id=o.allocation_id
                    WHERE o.kind <> 'inspect'
                      AND $2::text IS NULL AND ($1::text IS NULL OR o.allocation_id=$1)
                      AND a.observed_state NOT IN ('terminated','absent')
                    ORDER BY o.allocation_id,o.kind,o.created_at DESC),
                judged AS (
                    -- What stopped is over once the server was updated or replaced after it.
                    SELECT newest.id,newest.kind,
                           newest.state IN ('failed','blocked') AS stopped,
                           CASE WHEN newest.state IN ('failed','blocked') THEN (
                               SELECT later.id FROM agent_compute_operations later
                               WHERE later.allocation_id=newest.allocation_id
                                 AND later.created_at>newest.created_at
                                 AND later.kind IN ('rotate','upgrade') AND later.state='succeeded'
                               ORDER BY later.created_at DESC LIMIT 1) END AS made_up_by
                    FROM newest)
                SELECT * FROM agent_compute_operations
                WHERE ($1::text IS NULL OR allocation_id=$1) AND ($2::text IS NULL OR request_id=$2)
                  AND ($3::text[] IS NULL OR kind=ANY($3::text[]))
                  AND (state IN ('pending','running','waiting','unknown')
                       OR (state IN ('failed','blocked') AND kind IN ('acquire','import')
                           AND allocation_id IN (
                               SELECT id FROM agent_compute_allocations
                               WHERE observed_state NOT IN ('terminated','absent')))
                       OR id IN (
                      SELECT id FROM judged
                      WHERE kind='extend' OR (stopped AND made_up_by IS NULL))
                       OR id IN (
                      SELECT made_up_by FROM judged WHERE kind='extend')
                       OR id IN (
                      SELECT id FROM agent_compute_operations
                      WHERE ($1::text IS NULL OR allocation_id=$1)
                        AND ($2::text IS NULL OR request_id=$2)
                        AND ($3::text[] IS NULL OR kind=ANY($3::text[]))
                      ORDER BY created_at DESC LIMIT 200))
                ORDER BY created_at DESC""",
                    allocation_id,
                    request_id,
                    kinds,
                )
            ]

    async def claim_operation(
        self, *, worker_id: str, kinds: tuple[str, ...] | None = None
    ) -> dict[str, Any] | None:
        """Claim one allocation at a time, recovering an expired call before newer intents.

        An expired call retains its step/result for query recovery. The lease
        cannot cancel a remote request; adapters must never blindly replay it.
        A waiting extension may coexist with recovery rotation: it only changes
        the old resource's deadline, and no local provider call is still running.
        Other mutations, especially retirement, still wait for confirmation.

        Once an allocation's release is committed, only that release, its reads,
        a discard and the cleanup of a move whose Host already runs on the
        replacement are claimed.

        ``kinds`` limits what this worker claims, not what holds an operation
        back: an allocation's unsettled operation of any kind still does. Such a
        worker may take an operation before an older queued one of its allocation.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            await _lock_dispatch(conn)
            row = await conn.fetchrow(_CLAIM_SQL, kinds)
            if row is None:
                return None
            return _row(
                await conn.fetchrow(
                    """UPDATE agent_compute_operations
                SET state='running',worker_id=$2,generation=generation+1,
                    lease_expires_at=clock_timestamp()+make_interval(secs=>$3),updated_at=NOW()
                WHERE id=$1 RETURNING *""",
                    row["id"],
                    worker_id,
                    _LEASE_SECONDS,
                )
            )

    async def renew_operation_lease(
        self, *, operation_id: str, generation: int, worker_id: str
    ) -> bool:
        """Extend only the still-current worker lease."""
        async with self._pool.acquire() as conn, conn.transaction():
            try:
                await self._fence(conn, operation_id, generation, worker_id)
            except ValueError:
                return False
            return bool(
                await conn.fetchval(
                    """UPDATE agent_compute_operations
                SET lease_expires_at=clock_timestamp()+make_interval(secs=>$4),updated_at=NOW()
                WHERE id=$1 AND generation=$2 AND worker_id=$3 AND state='running'
                  AND lease_expires_at>clock_timestamp() RETURNING id""",
                    operation_id,
                    generation,
                    worker_id,
                    _LEASE_SECONDS,
                )
            )

    async def checkpoint_operation(
        self,
        *,
        operation_id: str,
        generation: int,
        worker_id: str,
        step: str,
        result: dict[str, Any] | None = None,
        drop: tuple[str, ...] = (),
    ) -> bool:
        """Merge a durable step receipt without releasing the external-call lease.

        ``drop`` names result keys to remove first, as if never written: checks
        that ask whether a key exists then see it absent, not null.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            try:
                await self._fence(conn, operation_id, generation, worker_id)
            except ValueError:
                return False
            return bool(
                await conn.fetchval(
                    """UPDATE agent_compute_operations
                SET step=$4,result=(result - $6::text[]) || $5::jsonb,updated_at=NOW()
                WHERE id=$1 AND generation=$2 AND worker_id=$3 AND state='running'
                  AND lease_expires_at>clock_timestamp() RETURNING id""",
                    operation_id,
                    generation,
                    worker_id,
                    step,
                    _json(result or {}),
                    list(drop),
                )
            )

    async def finish_operation(
        self,
        *,
        operation_id: str,
        generation: int,
        worker_id: str,
        state: str,
        step: str,
        message: str | None = None,
        result: dict[str, Any] | None = None,
        retry_after_seconds: float | None = None,
    ) -> bool:
        """Commit a fenced result and relinquish the external-call lease."""
        if state not in {"waiting", "blocked", "succeeded", "failed", "cancelled", "unknown"}:
            raise StorageConflict(ConflictCode.INVALID_OPERATION_STATE)
        async with self._pool.acquire() as conn, conn.transaction():
            await lock_compute_entry(conn, exclusive=True)
            try:
                await self._fence(conn, operation_id, generation, worker_id)
            except ValueError:
                return False
            row = await conn.fetchrow(
                """UPDATE agent_compute_operations
                SET state=$4,step=$5,message=$6,result=result || $7::jsonb,
                    next_attempt_at=clock_timestamp()+make_interval(secs=>$8),lease_expires_at=NULL,worker_id=NULL,
                    updated_at=NOW(),completed_at=CASE WHEN $4 IN ('succeeded','failed','cancelled') THEN NOW() ELSE NULL END
                WHERE id=$1 AND generation=$2 AND worker_id=$3 AND state='running'
                  AND lease_expires_at>clock_timestamp() RETURNING id,allocation_id,kind""",
                operation_id,
                generation,
                worker_id,
                state,
                step,
                message,
                _json(result or {}),
                retry_after_seconds or 30.0,
            )
            if row is None:
                return False
            if row["kind"] in {"acquire", "retire", "discard"} and row["allocation_id"] is not None:
                await self._release_terminal_autoscaling_reservation(conn, row["allocation_id"])
            return True

    async def copied_replacement(self, operation_id: str) -> str | None:
        """The replacement of this move that may hold files of its Host and is not given up."""
        async with self._pool.acquire() as conn:
            return await conn.fetchval(_COPIED_REPLACEMENT_SQL, operation_id)

    async def record_last_copy(self, operation_id: str, *, candidate_id: str, reason: str) -> bool:
        """Save what a cancel of this move has to acknowledge; False while a worker runs it.

        It stays until the old server shows its files: a heartbeat of its Host is not enough.
        """
        async with self._pool.acquire() as conn:
            updated = await conn.execute(
                """UPDATE agent_compute_operations
                SET result=result || jsonb_build_object(
                        'last_copy',jsonb_build_object('candidate',$2::text,'reason',$3::text),
                        'last_copy_asked',TRUE),
                    updated_at=NOW()
                WHERE id=$1 AND kind='rotate' AND state IN ('pending','waiting','blocked')""",
                operation_id,
                candidate_id,
                reason,
            )
        return updated == "UPDATE 1"

    async def cancel_operation(
        self,
        operation_id: str,
        *,
        acknowledged_reason: str | None = None,
        source_shows_files: bool | None = None,
    ) -> dict[str, Any]:
        """Cancel a safe pre-submit acquisition, retirement or rotation intent.

        A retirement can be cancelled until it stops its runners, and only its own
        restriction is removed. A rotation can be cancelled until the old node
        stops: its claim pause is lifted and its replacement node, if any, is
        queued for release. Once the old server has ended, a rotation can be
        cancelled only after it stopped to say what its replacement holds. When
        it stopped because that may be the last copy of the Host's files,
        ``acknowledged_reason`` must be the code of that reason.
        ``source_shows_files`` is what the old server has just answered. When it is
        False, any copy needs a reason; when nobody asked, a removed Host's does. Once the old
        server is released as well, its replacement stays as a server of its
        own. A cancelled acquisition also queues a discard, to free what the
        provider set aside for it.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            row, allocation = await self._lock_for_cancellation(conn, operation_id)
            operation = _row(row)
            candidate = _row(allocation) if allocation is not None else None
            if autoscaling_retirement_needs_settlement(operation, candidate):
                raise StorageConflict(ConflictCode.OPERATION_NOT_CANCELLABLE)
            if autoscaling_operation_is_terminal(operation, candidate):
                return await self._cancel_terminal_retirement(conn, row, candidate)
            if row["kind"] == "acquire":
                return await self._cancel_acquisition(conn, row, candidate)
            if row["kind"] == "rotate":
                return await self._cancel_rotation(
                    conn, row, allocation, acknowledged_reason, source_shows_files
                )
            return await self._cancel_retirement(conn, row)

    async def _lock_for_cancellation(self, conn: Any, operation_id: str) -> tuple[Any, Any]:
        """Lock the operation and its allocation, refusing work in flight or a committed release."""
        row = await _lock_operation(conn, operation_id)
        if row["state"] == "running":
            raise StorageConflict(ConflictCode.OPERATION_IN_FLIGHT)
        allocation = await conn.fetchrow(
            """SELECT a.*,
                      EXISTS (
                          SELECT 1 FROM agent_cloudlab_autoscaling_members m
                          WHERE m.allocation_id=a.id
                      ) AS autoscaling_owned,
                      (SELECT m.state FROM agent_cloudlab_autoscaling_members m
                       WHERE m.allocation_id=a.id) AS autoscaling_member_state,
                      EXISTS (
                          SELECT 1 FROM agent_compute_nodes n
                          WHERE n.allocation_id=a.id
                      ) AS has_nodes
               FROM agent_compute_allocations a
               WHERE a.id=$1 FOR UPDATE OF a""",
            row["allocation_id"],
        )
        if (
            allocation is not None
            and allocation["release_committed_at"]
            and not rotation_outlived_source(dict(row), dict(allocation))
        ):
            raise StorageConflict(ConflictCode.RELEASE_COMMITTED)
        return row, allocation

    async def _cancel_terminal_retirement(
        self, conn: Any, row: Any, candidate: dict[str, Any] | None
    ) -> dict[str, Any]:
        """Cancel a waiting retirement of a server its provider already ended; refuse the rest."""
        if (
            row["kind"] == "retire"
            and row["state"] in ("pending", "waiting", "blocked")
            and candidate is not None
            and candidate.get("autoscaling_member_state") != "released"
        ):
            await conn.execute(
                "DELETE FROM agent_host_admission_holds WHERE allocation_id=$1 AND purpose='retirement' AND source_id=$2",
                row["allocation_id"],
                row["id"],
            )
            cancelled = _row(
                await conn.fetchrow(
                    """UPDATE agent_compute_operations
                       SET state='cancelled',
                           message='Retirement cancelled after terminal provider observation.',
                           completed_at=NOW(),updated_at=NOW()
                       WHERE id=$1 RETURNING *""",
                    row["id"],
                )
            )
            if not await self._release_terminal_autoscaling_reservation(conn, row["allocation_id"]):
                raise StorageConflict(ConflictCode.OPERATION_NOT_CANCELLABLE)
            return cancelled
        raise StorageConflict(ConflictCode.OPERATION_NOT_CANCELLABLE)

    async def _cancel_acquisition(
        self, conn: Any, row: Any, candidate: dict[str, Any] | None
    ) -> dict[str, Any]:
        """Cancel an acquisition its provider never received, and free its deployment profile."""
        if candidate is not None:
            candidate["nodes"] = [True] if candidate.pop("has_nodes") else []
        if not autoscaling_acquire_can_cancel(_row(row), candidate):
            raise StorageConflict(ConflictCode.OPERATION_NOT_CANCELLABLE)
        cancelled = _row(
            await conn.fetchrow(
                """UPDATE agent_compute_operations
                   SET state='cancelled',
                       message='Acquisition cancelled before provider submission.',
                       completed_at=NOW(),updated_at=NOW()
                   WHERE id=$1 RETURNING *""",
                row["id"],
            )
        )
        await conn.execute(
            """UPDATE agent_compute_allocations
               SET desired_state='absent',observed_state='absent',
                   scope_complete=TRUE,observation_error=NULL,observed_at=NOW(),
                   revision=revision+1,updated_at=NOW()
               WHERE id=$1""",
            row["allocation_id"],
        )
        if not await self._release_terminal_autoscaling_reservation(conn, row["allocation_id"]):
            raise StorageConflict(ConflictCode.OPERATION_NOT_CANCELLABLE)
        await self._queue_discard(conn, row["allocation_id"], requested_by="compute-acquisition")
        return cancelled

    async def _queue_discard(self, conn: Any, allocation_id: str, *, requested_by: str) -> None:
        """Queue the one operation that releases what a given-up acquisition left behind."""
        request_id = discard_request_id(allocation_id)
        if await conn.fetchval(
            "SELECT 1 FROM agent_compute_operations WHERE request_id=$1", request_id
        ):
            return
        parameters = {"allocation_id": allocation_id}
        await self._insert_operation(
            conn,
            request_id=request_id,
            fingerprint=operation_fingerprint("discard", parameters),
            kind="discard",
            allocation_id=allocation_id,
            parameters=parameters,
            requested_by=requested_by,
        )

    async def _cancel_retirement(self, conn: Any, row: Any) -> dict[str, Any]:
        """Lift a waiting retirement's hold; want the server again unless another one is open."""
        if (load_json(row["result"]) or {}).get("external_pending"):
            raise StorageConflict(ConflictCode.EXTERNAL_OPERATION_UNRESOLVED)
        if not retirement_cancellable(row["kind"], row["state"], load_json(row["result"])):
            raise StorageConflict(ConflictCode.OPERATION_NOT_CANCELLABLE)
        await conn.execute(
            "DELETE FROM agent_host_admission_holds WHERE allocation_id=$1 AND purpose='retirement' AND source_id=$2",
            row["allocation_id"],
            row["id"],
        )
        other = await conn.fetchval(
            "SELECT 1 FROM agent_compute_operations WHERE allocation_id=$1 AND id<>$2 AND kind='retire' AND state NOT IN ('succeeded','failed','cancelled') LIMIT 1",
            row["allocation_id"],
            row["id"],
        )
        if not other:
            await conn.execute(
                "UPDATE agent_compute_allocations SET desired_state='present',revision=revision+1,updated_at=NOW() WHERE id=$1",
                row["allocation_id"],
            )
            await conn.execute(
                """UPDATE agent_cloudlab_autoscaling_members m
                   SET state=CASE
                           WHEN a.observed_state='ready'
                            AND a.desired_state='present'
                            AND a.release_committed_at IS NULL
                           THEN 'active'
                           ELSE 'provisioning'
                       END,
                       updated_at=NOW()
                   FROM agent_compute_allocations a
                   WHERE a.id=m.allocation_id AND m.allocation_id=$1""",
                row["allocation_id"],
            )
        cancelled = _row(
            await conn.fetchrow(
                "UPDATE agent_compute_operations SET state='cancelled',completed_at=NOW(),updated_at=NOW() WHERE id=$1 RETURNING *",
                row["id"],
            )
        )
        await self._release_terminal_autoscaling_reservation(conn, row["allocation_id"])
        return cancelled

    @staticmethod
    def _require_cancellable_rotation(row: Any, source: Any, acknowledged: str | None) -> None:
        """Refuse to cancel a move that only its worker can bring to a safe end.

        Also refuse to delete what may be the last copy of the Host's files for an administrator
        who has not read that it is.
        """
        result = load_json(row["result"]) or {}
        if row["state"] not in ("pending", "waiting", "blocked"):
            raise StorageConflict(ConflictCode.OPERATION_NOT_CANCELLABLE)
        if result.get("rebound"):
            raise StorageConflict(ConflictCode.ROTATION_SWITCHING)
        if source["observed_state"] in TERMINAL_STATES:
            # Cancelling may delete the last copy of the Host's files: the move says so first.
            if not rotation_kept_last_copy(result):
                raise StorageConflict(ConflictCode.ROTATION_SOURCE_ENDED)
        elif result.get("source_stopping") or result.get("source_stopped"):
            # Only the worker's own rollback can bring the Host back.
            raise StorageConflict(ConflictCode.ROTATION_SWITCHING)
        reason = last_copy_reason(result)
        if reason is not None and acknowledged != reason:
            raise StorageConflict(ConflictCode.ROTATION_COPY_UNACKNOWLEDGED)

    @staticmethod
    async def _require_no_copy(conn: Any, row: Any) -> None:
        """Refuse to delete a copy whose originals the old server did not show.

        Read here, and not from the reason the caller has recorded: a worker may have run since.
        """
        if await conn.fetchval(_COPIED_REPLACEMENT_SQL, row["id"]):
            raise StorageConflict(ConflictCode.ROTATION_COPY_UNACKNOWLEDGED)

    @staticmethod
    async def _require_asked_source(conn: Any, row: Any) -> None:
        """Refuse to delete a removed Host's copy before the old server was asked for its files."""
        if (
            last_copy_reason(load_json(row["result"]) or {}) is None
            and await conn.fetchval(
                """SELECT 1 FROM agent_runner_hosts h
                JOIN agent_compute_nodes n ON n.id=h.compute_node_id
                WHERE n.allocation_id=$1 AND h.credential_hash IS NULL""",
                row["allocation_id"],
            )
            and await conn.fetchval(_COPIED_REPLACEMENT_SQL, row["id"])
        ):
            raise StorageConflict(ConflictCode.ROTATION_HOST_REMOVED)

    async def _keep_replacement(self, conn: Any, allocation_id: str) -> bool:
        """Make a move's replacement an ordinary server; False when there is none to keep.

        The server it was to replace is released, so the replacement may be all that is left of
        the Host. Without its predecessor the records of either can be removed on their own.
        """
        if not await conn.fetchval(
            """UPDATE agent_compute_allocations SET predecessor_id=NULL,updated_at=NOW()
            WHERE id=$1 AND external_id IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM agent_compute_operations WHERE request_id=$2)
            RETURNING id""",
            allocation_id,
            discard_request_id(allocation_id),
        ):
            return False
        # What is left of its acquisition would only copy from the released server.
        await conn.execute(
            """UPDATE agent_compute_operations
            SET state='cancelled',message='move_cancelled',completed_at=NOW(),updated_at=NOW()
            WHERE allocation_id=$1 AND kind='acquire' AND state IN ('pending','waiting','blocked')""",
            allocation_id,
        )
        return True

    async def _cancel_rotation(
        self,
        conn: Any,
        row: Any,
        source: Any,
        acknowledged: str | None,
        source_shows_files: bool | None,
    ) -> dict[str, Any]:
        outlived = rotation_outlived_source(dict(row), dict(source))
        if not outlived:
            self._require_cancellable_rotation(row, source, acknowledged)
            if source_shows_files is None:
                await self._require_asked_source(conn, row)
            elif not source_shows_files and acknowledged is None:
                await self._require_no_copy(conn, row)
        # Read from the servers themselves: a replacement exists before the move records it.
        candidates = [
            candidate["id"]
            for candidate in await conn.fetch(
                """SELECT a.id FROM agent_compute_allocations a
                WHERE a.release_committed_at IS NULL AND EXISTS (
                    SELECT 1 FROM agent_compute_operations o
                    WHERE o.allocation_id=a.id AND o.kind='acquire'
                      AND o.parameters->>'rotation_operation_id'=$1)
                ORDER BY a.id FOR UPDATE OF a""",
                row["id"],
            )
        ]
        if await conn.fetchval(
            """SELECT 1 FROM agent_compute_operations
            WHERE allocation_id=ANY($1::text[]) AND state IN ('running','unknown') LIMIT 1""",
            candidates,
        ):
            raise StorageConflict(ConflictCode.OPERATION_IN_FLIGHT)
        lifted = await conn.fetch(
            "DELETE FROM agent_host_admission_holds WHERE purpose='rotation' AND source_id=$1 RETURNING host",
            row["id"],
        )
        await cancel_enroll_tokens(conn, [hold["host"] for hold in lifted])
        message = None
        for candidate in candidates:
            if outlived and await self._keep_replacement(conn, candidate):
                moved = (load_json(row["result"]) or {}).get("rebound")
                message = _REPLACEMENT_KEPT if moved else _COPY_KEPT
                continue
            request_id = discard_request_id(candidate)
            # A release already queued goes on.
            await conn.execute(
                """UPDATE agent_compute_operations
                SET state='cancelled',message='candidate_abandoned',completed_at=NOW(),updated_at=NOW()
                WHERE allocation_id=$1 AND request_id<>$2
                  AND state IN ('pending','waiting','blocked')""",
                candidate,
                request_id,
            )
            await self._queue_discard(conn, candidate, requested_by="compute-rotation")
        return _row(
            await conn.fetchrow(
                """UPDATE agent_compute_operations
                SET state='cancelled',message=COALESCE($2,message),completed_at=NOW(),updated_at=NOW()
                WHERE id=$1 RETURNING *""",
                row["id"],
                message,
            )
        )

    async def resolve_acquisition(self, *, operation_id: str, external_id: str) -> dict[str, Any]:
        """Record explicit administrator identification of an unknown acquisition.

        This never asserts ownership or success. The same operation resumes
        through provider inspection and scope validation before any deployment.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            operation = await _lock_operation(conn, operation_id)
            if operation["kind"] != "acquire" or operation["state"] != "unknown":
                raise StorageConflict(ConflictCode.OPERATION_NOT_RESOLVABLE)
            if (load_json(operation["result"]) or {}).get("resource_ref"):
                raise StorageConflict(ConflictCode.OPERATION_NOT_RESOLVABLE)
            allocation = await conn.fetchrow(
                "SELECT * FROM agent_compute_allocations WHERE id=$1 FOR UPDATE",
                operation["allocation_id"],
            )
            if (
                allocation is None
                or allocation["external_id"] is not None
                or allocation["release_committed_at"] is not None
            ):
                raise StorageConflict(ConflictCode.OPERATION_NOT_RESOLVABLE)
            if await conn.fetchval(
                "SELECT 1 FROM agent_compute_allocations WHERE provider_id=$1 AND external_id=$2",
                allocation["provider_id"],
                external_id,
            ):
                raise StorageConflict(ConflictCode.RESOURCE_ALREADY_MANAGED)
            await conn.execute(
                "UPDATE agent_compute_allocations SET external_id=$2,revision=revision+1,updated_at=NOW() WHERE id=$1",
                allocation["id"],
                external_id,
            )
            return _row(
                await conn.fetchrow(
                    """UPDATE agent_compute_operations
                SET state='pending',next_attempt_at=NOW(),updated_at=NOW(),completed_at=NULL,
                    result=result || jsonb_build_object('resolved_external_id',$2::text)
                WHERE id=$1 RETURNING *""",
                    operation_id,
                    external_id,
                )
            )

    async def confirm_acquisition_absent(self, *, operation_id: str) -> dict[str, Any]:
        """Close an acquisition an administrator confirmed created nothing.

        Nothing here asks the provider: the administrator checked its portal,
        and ``acquisition_absence_confirmable`` names the acquisitions whose
        records cannot contradict them. A node that registered can, since only
        a created machine runs one. The operation is cancelled, so nothing
        retries it into a new request, and the allocation becomes absent,
        which lets its records be removed. A discard operation is queued to
        free what the provider set aside for the acquisition.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            operation = await _lock_operation(conn, operation_id)
            await conn.execute(
                "SELECT 1 FROM agent_compute_allocations WHERE id=$1 FOR UPDATE",
                operation["allocation_id"],
            )
            allocation = await self._allocation(conn, operation["allocation_id"])
            if not acquisition_absence_confirmable(_row(operation), allocation):
                raise StorageConflict(ConflictCode.ABSENCE_NOT_CONFIRMABLE)
            assert allocation is not None
            # A node's first boot registers without the compute fence. Taking the open rows
            # waits for one in flight, and leaves a later one no token to register with.
            await conn.execute(
                "DELETE FROM agent_compute_node_registrations "
                "WHERE allocation_id=$1 AND registered_at IS NULL",
                allocation["id"],
            )
            if await conn.fetchval(
                "SELECT 1 FROM agent_compute_node_registrations "
                "WHERE allocation_id=$1 AND registered_at IS NOT NULL LIMIT 1",
                allocation["id"],
            ):
                raise StorageConflict(ConflictCode.PROVIDER_NODE_REGISTERED)
            await conn.execute(
                """UPDATE agent_compute_allocations
                   SET desired_state='absent',observed_state='absent',
                       scope_complete=TRUE,observation_error=NULL,observed_at=NOW(),
                       revision=revision+1,updated_at=NOW()
                   WHERE id=$1""",
                allocation["id"],
            )
            await self._queue_discard(conn, allocation["id"], requested_by="compute-acquisition")
            return _row(
                await conn.fetchrow(
                    """UPDATE agent_compute_operations
                       SET state='cancelled',
                           message='An administrator confirmed the provider created nothing for this request.',
                           result=result || jsonb_build_object('confirmed_absent',TRUE),
                           completed_at=NOW(),updated_at=NOW()
                       WHERE id=$1 RETURNING *""",
                    operation_id,
                )
            )

    async def _require_retryable_beside_others(self, conn: Any, operation: dict[str, Any]) -> None:
        """Refuse a retry after the server's release, or of a release and a move together."""
        allocation = await conn.fetchrow(
            "SELECT * FROM agent_compute_allocations WHERE id=$1 FOR UPDATE",
            operation["allocation_id"],
        )
        if allocation is None:
            return
        kind = operation["kind"]
        if kind not in {"retire", "inspect", "discard"} and allocation["release_committed_at"]:
            raise StorageConflict(ConflictCode.OPERATION_NOT_RETRYABLE)
        if kind == "retire":
            await self._require_no_move(conn, allocation, operation["requested_by"])
        elif (
            kind == "rotate"
            and rotation_needs_source({**operation, "state": "pending"}, allocation)
            and await self._release_requested(conn, allocation)
        ):
            raise StorageConflict(ConflictCode.RESOURCE_RETIRING)

    async def retry_operation(self, operation_id: str) -> dict[str, Any]:
        """Resume an operation from its durable step and original parameters."""
        async with self._pool.acquire() as conn, conn.transaction():
            row = await _lock_operation(conn, operation_id)
            if row["state"] not in ("failed", "blocked", "unknown"):
                raise StorageConflict(ConflictCode.OPERATION_NOT_RETRYABLE)
            await self._require_retryable_beside_others(conn, _row(row))
            if row["kind"] in {"acquire", "retire", "discard"} and row["allocation_id"] is not None:
                allocation = await conn.fetchrow(
                    """SELECT a.observed_state,a.release_committed_at,
                              m.state AS autoscaling_member_state
                       FROM agent_compute_allocations a
                       JOIN agent_cloudlab_autoscaling_members m
                         ON m.allocation_id=a.id
                       WHERE a.id=$1 FOR UPDATE OF a,m""",
                    row["allocation_id"],
                )
                if allocation is not None:
                    allocation_view = {
                        "autoscaling_owned": True,
                        **dict(allocation),
                    }
                    if autoscaling_operation_is_terminal(_row(row), allocation_view):
                        raise StorageConflict(ConflictCode.OPERATION_NOT_RETRYABLE)
            return _row(
                await conn.fetchrow(
                    """UPDATE agent_compute_operations
                SET state='pending',next_attempt_at=NOW(),completed_at=NULL,updated_at=NOW(),
                    result=CASE kind
                           WHEN 'upgrade' THEN result - 'release_attempts' - 'restore_attempted'
                                                      - 'host_looked_at' - 'host_waited_seconds'
                           WHEN 'acquire' THEN result - 'boot_looked_at' - 'boot_waited_seconds'
                                                      - 'host_looked_at' - 'host_waited_seconds'
                           ELSE result END
                WHERE id=$1 RETURNING *""",
                    operation_id,
                )
            )
