"""One member's activation in its sandbox group: reserve, start, admit, settle or abandon."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import asyncpg

from cloud_agent.domain.host_pool import CLAIMABLE_STATUSES
from cloud_agent.domain.reservation_refusals import HostNotOnline, ReservationForkInProgress
from cloud_agent.domain.sandbox_group import DELETED_GROUP_STATES
from cloud_agent.domain.turn_endings import CHECKPOINT_LOST
from cloud_agent.ports.change_wakes import OwnerChange
from cloud_agent.storage._sql.compute_admission import lock_compute_entry
from cloud_agent.storage._sql.fences import (
    LockMode,
    attempt_and_residency_are_live,
    attempt_lease_is_live,
    lock_running_attempt,
)
from cloud_agent.storage._sql.hosts import UNDELETED_GROUP_SQL
from cloud_agent.storage._sql.rows import sandbox_row_to_dict
from cloud_agent.storage._sql.sandbox import THREAD_SANDBOX_SOURCE
from cloud_agent.storage._sql.sandbox_transitions import (
    ABANDON_THREAD_SANDBOX_GROUP_SQL,
    ABANDON_THREAD_SANDBOX_MEMBERS_SQL,
    ADMIT_THREAD_SANDBOX_TURN_GROUP_SQL,
    ADMIT_THREAD_SANDBOX_TURN_MEMBERS_SQL,
    FORGET_UNUSED_MEMBER_SQL,
    INSERT_SANDBOX_GROUP_SQL,
    INSERT_SANDBOX_MEMBERSHIP_SQL,
    INTERRUPT_THREAD_SANDBOX_MEMBERS_SQL,
    MARK_THREAD_SANDBOX_RUNNING_GROUP_AND_MEMBERS_SQL,
    RECORD_SHARED_THREAD_RESIDENCY_MEMBERS_SQL,
    RECORD_THREAD_SANDBOX_PROCESS_MEMBERS_SQL,
    RESERVE_ACTIVATE_GROUP_SQL,
    RESERVE_ACTIVATE_MEMBER_SQL,
    SETTLE_THREAD_SANDBOX_GROUP_SQL,
    SETTLE_THREAD_SANDBOX_MEMBERS_SQL,
)
from cloud_agent.storage._sql.turn_ledger import ContextLost, end_turns, store_outcome
from cloud_agent.storage.repositories.sandbox._common import SandboxRepositoryBase
from cloud_agent_shared.host_settings import (
    DEFAULT_RESIDENT_SLOTS,
    DEFAULT_SANDBOX_CPU_LIMIT,
    DEFAULT_SANDBOX_DISK_MIB,
    DEFAULT_SANDBOX_MEMORY_LIMIT,
    DEFAULT_SANDBOX_STOP_TIMEOUT_S,
    MAX_RESIDENT_SLOTS,
    MAX_SANDBOX_DISK_MIB,
    MIN_RESIDENT_SLOTS,
)
from cloud_agent_shared.interrupted_runs import RUN_INTERRUPTED_GUIDANCE

if TYPE_CHECKING:
    from cloud_agent.domain.sandbox_group import ThreadSandboxRow
    from cloud_agent.domain.turn_endings import SettledOutcome

logger = logging.getLogger(__name__)


async def _require_host_takes_new_chats(conn: Any, host: str) -> None:
    """Refuse a new group on a host that left the pool, or that never could hold one."""
    row = await conn.fetchrow(
        """
        SELECT status, capabilities @> '["shared-sandbox-v1"]'::jsonb AS shares_sandboxes
        FROM agent_runner_hosts WHERE host = $1
        """,
        host,
    )
    if row is not None and row["status"] not in CLAIMABLE_STATUSES:
        raise HostNotOnline
    if row is None or not row["shares_sandboxes"]:
        raise ValueError("host has not advertised shared-sandbox-v1")


#: Whether chat ``$1``'s residency still stands. Its number stays in the row after a release.
_OPEN_RESIDENCY_SQL = """
    SELECT residency_status = 'hot' AND residency_lease_expires_at > clock_timestamp()
    FROM agent_thread_sandbox_memberships WHERE thread_id = $1
"""


#: Until the transaction ends or it is '', the automatic history of sandbox ``$1`` may be deleted.
_FORGETTING_SQL = "SELECT set_config('agent.forgetting_sandbox', $1, true)"


async def _forget_unused_group(
    conn: Any,
    thread_id: str,
    sandbox_id: str,
    sandbox_generation: int,
    activation_generation: int,
) -> bool:
    """Make a chat no turn of which got a sandbox a new one again, which any host may claim.

    A group with anything on record stays: another chat, a settled turn, a deletion, an event or
    whatever else refers to it.
    """
    try:
        async with conn.transaction():
            left = await conn.fetchval(
                FORGET_UNUSED_MEMBER_SQL,
                thread_id,
                sandbox_id,
                sandbox_generation,
                activation_generation,
            )
            if left is None:
                return False
            await conn.execute(_FORGETTING_SQL, sandbox_id)
            await conn.execute(
                "DELETE FROM agent_sandbox_events WHERE sandbox_id = $1 AND source = 'system'",
                sandbox_id,
            )
            await conn.execute("DELETE FROM agent_sandboxes WHERE id = $1", sandbox_id)
            await conn.execute(_FORGETTING_SQL, "")
    except asyncpg.ForeignKeyViolationError as exc:
        logger.info("unused sandbox %s stays on record: %s", sandbox_id, exc.constraint_name)
        return False
    logger.info(
        "chat without a sandbox left its server: thread_id=%s sandbox_id=%s",
        thread_id,
        sandbox_id,
        extra={"event": "unused_sandbox_forgotten"},
    )
    return True


async def _number_turn(conn: Any, thread_id: str, job_id: str) -> int | None:
    """Give a turn its ordinal in the CLI's history, once; a later Fork finds the turn by it."""
    number = await conn.fetchval(
        """
        UPDATE agent_jobs current_job
        SET native_turn_no = COALESCE(
            current_job.native_turn_no,
            (
                SELECT COALESCE(MAX(previous.native_turn_no), 0) + 1
                FROM agent_jobs previous
                WHERE previous.thread_id = $1
                  AND previous.turn_no < current_job.turn_no
            )
        )
        WHERE current_job.id = $2 AND current_job.thread_id = $1
        RETURNING native_turn_no
        """,
        thread_id,
        job_id,
    )
    return None if number is None else int(number)


#: The boundary an interrupted turn already left, for a report sent again after a lost answer.
_INTERRUPTED_ALREADY_SQL = """
    SELECT 1
    FROM agent_thread_sandbox_memberships m
    JOIN agent_sandboxes g ON g.id = m.sandbox_id
    JOIN agent_attempts a ON a.id = $2 AND a.lease_generation = $3
    WHERE m.thread_id = $1 AND g.generation = $4 AND m.activation_generation = $5
      AND m.active_attempt_id IS NULL
      AND m.admitted_job_id = a.job_id AND m.last_settled_job_id = a.job_id
      AND m.native_state = 'ready' AND m.context_status <> 'lost'
"""


async def _interrupt_turn(
    conn: Any,
    *,
    thread_id: str,
    attempt_id: int,
    lease_generation: int,
    sandbox_generation: int,
    activation_generation: int,
    detail: str | None,
    idle_timeout_seconds: float,
    native_session_id: str | None,
    prompt_sent: bool,
) -> ThreadSandboxRow | None:
    """End an admitted turn whose agent was cut short, keeping its chat; ``None`` if it cannot.

    Refused, it has written nothing. It takes attempt, conversation, job, membership and group
    in the order every writer that ends a turn does.
    """
    fence = (thread_id, attempt_id, lease_generation, sandbox_generation, activation_generation)
    job_id = await conn.fetchval(
        "SELECT job_id FROM agent_attempts WHERE id = $1 FOR NO KEY UPDATE", attempt_id
    )
    await conn.execute("SELECT id FROM agent_threads WHERE id = $1 FOR NO KEY UPDATE", thread_id)
    await conn.execute(
        "SELECT id FROM agent_jobs WHERE id = $1 AND thread_id = $2 FOR NO KEY UPDATE",
        job_id,
        thread_id,
    )
    if not await conn.fetchval(_INTERRUPTED_ALREADY_SQL, *fence):
        ended = await conn.fetchrow(
            INTERRUPT_THREAD_SANDBOX_MEMBERS_SQL, *fence, detail, native_session_id
        )
        if ended is None:
            return None
        # The history may lack a prompt that was sent, or hold it: a Fork of the chat has it
        # counted. One that never was is not in it, and takes no place there.
        if prompt_sent:
            await _number_turn(conn, thread_id, ended["job_id"])
        await conn.execute(
            ABANDON_THREAD_SANDBOX_GROUP_SQL,
            ended["sandbox_id"],
            idle_timeout_seconds,
            False,
            detail,
            thread_id,
            None,
            None,
        )
        # Kept where the turn's end cannot replace it: the runner may die before it reports one, and
        # a later Fork has to know. It follows the reason of a turn that the platform stopped.
        await conn.execute(
            "UPDATE agent_jobs SET stop_reason = CONCAT_WS(' ', stop_reason, $2::text) WHERE id = $1",
            ended["job_id"],
            detail or RUN_INTERRUPTED_GUIDANCE,
        )
    row = await conn.fetchrow(
        f"SELECT s.* FROM {THREAD_SANDBOX_SOURCE} WHERE s.thread_id = $1", thread_id
    )
    return None if row is None else sandbox_row_to_dict(row)


class MemberLifecycleMixin(SandboxRepositoryBase):
    """Reserve, start, admit, settle and abandon one member of a group."""

    async def reserve_thread_sandbox(
        self,
        *,
        thread_id: str,
        attempt_id: int,
        lease_generation: int,
        host: str,
        sandbox_id: str,
        container_name: str,
        runtime_id: str,
        runtime_version: str | None,
        sandbox_image_digest: str | None,
        execution_profile: str,
        resident_slot_capacity: int = DEFAULT_RESIDENT_SLOTS,
        memory_limit: str = DEFAULT_SANDBOX_MEMORY_LIMIT,
        cpu_limit: str = DEFAULT_SANDBOX_CPU_LIMIT,
        disk_limit_mib: int = DEFAULT_SANDBOX_DISK_MIB,
        stop_timeout_seconds: int = DEFAULT_SANDBOX_STOP_TIMEOUT_S,
        fork_helper_version: str | None = None,
    ) -> ThreadSandboxRow | None:
        """Reserve/start one thread's durable sandbox under its attempt fence.

        Unlike HOT residency this mapping is never taken over by another host:
        before persistent storage, the retained container's writable layer is
        the only copy. A different host must leave the turn queued rather than
        create an empty replacement and call it continuity.

        ``fork_helper_version`` is the image's ``claude-session-fork`` version;
        it is recorded with a new group and ignored for one that already exists.

        Returns ``None`` when the attempt lost its lease, or its chat's sandbox can take no
        turn. Raises :class:`~cloud_agent.domain.reservation_refusals.ReservationDeferred`
        for a refusal that will pass, after which the caller hands the turn back to the
        queue, and ``ValueError`` for one that will not.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            await lock_compute_entry(conn)
            # The attempt, then the conversation, then the turn: a first reservation's foreign
            # keys share-lock the conversation, and an account's erasure holds it while it
            # deletes the turn.
            await conn.execute("SELECT id FROM agent_attempts WHERE id = $1 FOR SHARE", attempt_id)
            await conn.execute(
                "SELECT id FROM agent_threads WHERE id = $1 FOR KEY SHARE", thread_id
            )
            earns = await conn.fetchrow(
                """
                SELECT j.id, j.thread_id, j.user_id
                FROM agent_attempts a
                JOIN agent_jobs j ON j.id = a.job_id
                WHERE a.id = $1 AND a.lease_generation = $2
                  AND a.status = 'running'
                  AND a.host_id = $3 AND j.thread_id = $4
                  AND j.current_attempt_id = a.id
                FOR SHARE OF a, j
                """,
                attempt_id,
                lease_generation,
                host,
                thread_id,
            )
            if earns is None or not await attempt_lease_is_live(conn, attempt_id):
                return None
            reserved = await self._reserve_shared_thread_sandbox(
                conn,
                thread_id=thread_id,
                attempt_id=attempt_id,
                host=host,
                sandbox_id=sandbox_id,
                container_name=container_name,
                runtime_id=runtime_id,
                runtime_version=runtime_version,
                sandbox_image_digest=sandbox_image_digest,
                execution_profile=execution_profile,
                resident_slot_capacity=resident_slot_capacity,
                memory_limit=memory_limit,
                cpu_limit=cpu_limit,
                disk_limit_mib=disk_limit_mib,
                stop_timeout_seconds=stop_timeout_seconds,
                fork_helper_version=fork_helper_version,
                user_id=str(earns["user_id"]),
                job_id=str(earns["id"]),
            )
        # A conversation's first sandbox is what lets its running turn take a waiting message
        # (``mid_turn_input_supported``). The claim woke the owner's tabs before there was one,
        # and no trigger watches the sandbox tables. A later turn has its sandbox when claimed.
        if reserved is not None and reserved["activation_generation"] == 1:
            await self._wakes.committed(
                owner_changes=[OwnerChange(str(earns["user_id"]), "queue", thread_id)]
            )
        return reserved

    async def mark_thread_sandbox_running(
        self,
        *,
        thread_id: str,
        attempt_id: int,
        lease_generation: int,
        sandbox_generation: int,
        activation_generation: int,
        container_id: str,
        context_status: str,
    ) -> ThreadSandboxRow | None:
        """Confirm Docker start under both attempt and sandbox generations.

        The answer's ``residency_generation`` is 0 once the chat's residency was released or
        has expired. The runner uses it to take on the chat's live process, and a turn on a
        process whose residency has ended is refused.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            if not await lock_running_attempt(conn, attempt_id, lease_generation, LockMode.SHARE):
                return None
            locked_membership = await conn.fetchval(
                """
                SELECT thread_id
                FROM agent_thread_sandbox_memberships
                WHERE thread_id = $1
                FOR UPDATE
                """,
                thread_id,
            )
            if locked_membership is None:
                return None
            locked_group = await conn.fetchrow(
                f"""
                SELECT g.id, g.state, g.restore_checkpoint_id
                FROM agent_sandboxes g
                JOIN agent_thread_sandbox_memberships m ON m.sandbox_id = g.id
                WHERE m.thread_id = $1 AND g.generation = $2
                  AND g.stop_requested_at IS NULL
                  AND {UNDELETED_GROUP_SQL}
                  AND (g.container_id IS NULL OR g.container_id = $3)
                FOR UPDATE OF g
                """,
                thread_id,
                sandbox_generation,
                container_id,
            )
            if locked_group is None or not await attempt_lease_is_live(conn, attempt_id):
                return None
            shared = await conn.fetchrow(
                MARK_THREAD_SANDBOX_RUNNING_GROUP_AND_MEMBERS_SQL,
                thread_id,
                attempt_id,
                lease_generation,
                sandbox_generation,
                activation_generation,
                container_id,
                context_status,
            )
            if shared is None:
                return None
            if locked_group["state"] == "restoring" and locked_group["restore_checkpoint_id"]:
                # A host recreated this exact container from the checkpoint: it is loadable.
                await conn.execute(
                    "UPDATE agent_sandbox_checkpoints SET state = 'verified' "
                    "WHERE id = $1 AND state = 'reported'",
                    locked_group["restore_checkpoint_id"],
                )
            row = await conn.fetchrow(
                f"SELECT s.* FROM {THREAD_SANDBOX_SOURCE} WHERE s.thread_id = $1",
                thread_id,
            )
            residency_open = await conn.fetchval(_OPEN_RESIDENCY_SQL, thread_id)
        if row is None:
            return None
        sandbox = sandbox_row_to_dict(row)
        if not residency_open:
            sandbox["residency_generation"] = 0
        return sandbox

    async def record_thread_sandbox_process(
        self,
        *,
        thread_id: str,
        attempt_id: int,
        lease_generation: int,
        sandbox_generation: int,
        activation_generation: int,
        residency_generation: int,
        process_generation: int,
    ) -> bool:
        """Record a nondecreasing supervisor CLI process generation.

        Equal reports are idempotent while the process is starting or live,
        but cannot undo a later STOPPED/LOST observation. A delayed report
        older than the durable generation is rejected so it cannot authorize
        a stale stopped-process observation to release the newer process's
        residency.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            if not await lock_running_attempt(conn, attempt_id, lease_generation, LockMode.SHARE):
                return False
            locked_membership = await conn.fetchval(
                """
                SELECT thread_id FROM agent_thread_sandbox_memberships
                WHERE thread_id = $1 AND activation_generation = $2
                  AND residency_generation = $3 AND residency_status = 'hot'
                  AND active_attempt_id = $4
                FOR UPDATE
                """,
                thread_id,
                activation_generation,
                residency_generation,
                attempt_id,
            )
            if locked_membership is None or not await attempt_and_residency_are_live(
                conn, attempt_id, thread_id
            ):
                return False
            shared = await conn.fetchval(
                RECORD_THREAD_SANDBOX_PROCESS_MEMBERS_SQL,
                thread_id,
                attempt_id,
                lease_generation,
                sandbox_generation,
                activation_generation,
                residency_generation,
                process_generation,
            )
            return shared is not None

    async def record_shared_thread_residency(
        self,
        *,
        thread_id: str,
        attempt_id: int,
        lease_generation: int,
        sandbox_id: str,
        residency_generation: int,
    ) -> bool:
        """Bind a residency and its immutable attribution before CLI startup."""
        async with self._pool.acquire() as conn, conn.transaction():
            # The attempt before the membership, as terminal transitions and the reaper.
            if not await lock_running_attempt(conn, attempt_id, lease_generation, LockMode.SHARE):
                return False
            locked_membership = await conn.fetchval(
                """
                SELECT thread_id FROM agent_thread_sandbox_memberships
                WHERE thread_id = $1 AND sandbox_id = $2
                  AND residency_generation = $3 AND residency_status = 'hot'
                  AND active_attempt_id = $4
                FOR UPDATE
                """,
                thread_id,
                sandbox_id,
                residency_generation,
                attempt_id,
            )
            if locked_membership is None or not await attempt_and_residency_are_live(
                conn, attempt_id, thread_id
            ):
                return False
            shared = await conn.fetchval(
                RECORD_SHARED_THREAD_RESIDENCY_MEMBERS_SQL,
                thread_id,
                attempt_id,
                lease_generation,
                sandbox_id,
                residency_generation,
            )
            return shared is not None

    async def admit_thread_sandbox_turn(
        self,
        *,
        thread_id: str,
        job_id: str,
        attempt_id: int,
        lease_generation: int,
        sandbox_generation: int,
        activation_generation: int,
        residency_generation: int,
        files_point: str | None = None,
        files_point_reason: str | None = None,
    ) -> bool:
        """Reserve one prompt delivery durably before Agent CLI stdin.

        ``files_point`` is the restore point of the files before the turn, and
        ``files_point_reason`` why it has none. The first admission's stays: a
        later attempt's point already holds what the first one changed.

        The update is idempotent for the same job/attempt, but a different job
        cannot replace an unresolved admission.  A control-plane reservation
        followed by a runner crash is intentionally conservative: the reaper
        records LOST instead of sending the same user message a second time.
        """
        records_point = files_point is not None or files_point_reason is not None
        async with self._pool.acquire() as conn, conn.transaction():
            if not await lock_running_attempt(conn, attempt_id, lease_generation, LockMode.SHARE):
                return False
            if records_point:
                # Attempt, thread, job, membership, as in ``settle_thread_sandbox``: the job's
                # change also rewrites its thread.
                await conn.execute(
                    "SELECT id FROM agent_threads WHERE id = $1 FOR NO KEY UPDATE", thread_id
                )
                await conn.execute(
                    "SELECT id FROM agent_jobs WHERE id = $1 FOR NO KEY UPDATE", job_id
                )
            locked_membership = await conn.fetchval(
                """
                SELECT thread_id FROM agent_thread_sandbox_memberships
                WHERE thread_id = $1 AND activation_generation = $2
                  AND residency_generation = $3 AND residency_status = 'hot'
                  AND active_attempt_id = $4
                FOR UPDATE
                """,
                thread_id,
                activation_generation,
                residency_generation,
                attempt_id,
            )
            if locked_membership is None or not await attempt_and_residency_are_live(
                conn, attempt_id, thread_id
            ):
                return False
            # This statement checks the tombstone in its own snapshot, so no prompt reaches a
            # chat its owner has deleted.
            shared = await conn.fetchval(
                ADMIT_THREAD_SANDBOX_TURN_MEMBERS_SQL,
                thread_id,
                attempt_id,
                lease_generation,
                sandbox_generation,
                activation_generation,
                residency_generation,
                job_id,
            )
            if shared is None:
                return False
            await conn.execute(
                ADMIT_THREAD_SANDBOX_TURN_GROUP_SQL,
                thread_id,
            )
            if records_point:
                await conn.execute(
                    """
                    UPDATE agent_jobs SET files_point = $2, files_point_reason = $3
                    WHERE id = $1 AND files_point IS NULL AND files_point_reason IS NULL
                    """,
                    job_id,
                    files_point,
                    files_point_reason,
                )
            return True

    async def settle_thread_sandbox(
        self,
        *,
        thread_id: str,
        attempt_id: int,
        lease_generation: int,
        sandbox_generation: int,
        activation_generation: int,
        residency_generation: int,
        job_id: str,
        context_status: str,
        native_session_id: str | None,
        idle_timeout_seconds: float,
        base_sha: str | None = None,
        prompt_lost: bool = False,
        outcome: SettledOutcome | None = None,
    ) -> ThreadSandboxRow | None:
        """Close one turn boundary and arm deactivation without deleting state.

        A turn whose prompt the CLI did not keep gets no native number: a Fork counts the
        turns in the CLI's own history by them. ``outcome`` is how the turn ends if its lease
        expires before its finish. One that cannot be stored is left out.
        """
        native_session_id = (native_session_id or "").strip() or None
        async with self._pool.acquire() as conn, conn.transaction():
            # Attempt, thread, job, membership: the order terminal transitions and the reaper
            # keep.
            locked_attempt = await conn.fetchval(
                "SELECT id FROM agent_attempts WHERE id = $1 AND lease_generation = $2 FOR SHARE",
                attempt_id,
                lease_generation,
            )
            if locked_attempt is None:
                return None
            locked_thread = await conn.fetchrow(
                "SELECT id FROM agent_threads WHERE id = $1 FOR NO KEY UPDATE",
                thread_id,
            )
            if locked_thread is None:
                return None
            locked_job = await conn.fetchval(
                "SELECT id FROM agent_jobs WHERE id = $1 AND thread_id = $2 FOR NO KEY UPDATE",
                job_id,
                thread_id,
            )
            if locked_job is None:
                return None
            # A committed settlement can lose its HTTP acknowledgement: answer the same boundary
            # without advancing it. Read-only, so the attempt's lease may have lapsed since, and a
            # beat may have ended the residency of a conversation archived meanwhile.
            replay = await conn.fetchval(
                """
                SELECT m.thread_id
                FROM agent_thread_sandbox_memberships m
                JOIN agent_sandboxes g ON g.id = m.sandbox_id
                JOIN agent_attempts a ON a.id = $2
                JOIN agent_jobs j ON j.id = a.job_id
                WHERE m.thread_id = $1
                  AND g.generation = $4 AND m.activation_generation = $5
                  AND (
                        m.residency_generation = $6
                        OR (m.residency_generation = $6 + 1 AND m.residency_status = 'none')
                  )
                  AND m.active_attempt_id IS NULL
                  AND m.admitted_job_id = $7 AND m.last_settled_job_id = $7
                  AND m.native_state = 'ready' AND m.context_status = $8
                  AND (
                        $9::text IS NULL
                        OR BTRIM(m.native_session_id) = $9
                  )
                  AND a.lease_generation = $3 AND a.job_id = $7
                  AND j.thread_id = m.thread_id AND j.current_attempt_id = a.id
                  AND j.state = 'running'
                """,
                thread_id,
                attempt_id,
                lease_generation,
                sandbox_generation,
                activation_generation,
                residency_generation,
                job_id,
                context_status,
                native_session_id,
            )
            if replay is not None:
                row = await conn.fetchrow(
                    f"SELECT s.* FROM {THREAD_SANDBOX_SOURCE} WHERE s.thread_id = $1",
                    thread_id,
                )
                return sandbox_row_to_dict(row)
            locked_membership = await conn.fetchval(
                """
                SELECT thread_id FROM agent_thread_sandbox_memberships
                WHERE thread_id = $1 AND activation_generation = $2
                  AND residency_generation = $3 AND active_attempt_id = $4
                  AND admitted_job_id = $5
                FOR UPDATE
                """,
                thread_id,
                activation_generation,
                residency_generation,
                attempt_id,
                job_id,
            )
            if locked_membership is None or not await conn.fetchval(
                """
                SELECT a.status = 'running'
                   AND a.job_id = $3
                   AND a.lease_expires_at > clock_timestamp()
                   AND m.residency_status = 'hot'
                   AND m.residency_lease_expires_at > clock_timestamp()
                FROM agent_attempts a, agent_thread_sandbox_memberships m
                WHERE a.id = $1 AND m.thread_id = $2
                """,
                attempt_id,
                thread_id,
                job_id,
            ):
                return None
            shared = await conn.fetchrow(
                SETTLE_THREAD_SANDBOX_MEMBERS_SQL,
                thread_id,
                attempt_id,
                lease_generation,
                sandbox_generation,
                activation_generation,
                residency_generation,
                job_id,
                context_status,
                native_session_id,
            )
            if shared is None:
                return None
            if not prompt_lost and not await _number_turn(conn, thread_id, job_id):
                raise ValueError("shared workspace settlement has no native turn ordinal")
            if outcome is not None:
                await store_outcome(conn, job_id, outcome)
            if base_sha is None:
                base_sha = await conn.fetchval(
                    "SELECT base_sha FROM agent_jobs WHERE id = $1",
                    job_id,
                )
            if base_sha is None:
                base_sha = await conn.fetchval(
                    """
                    SELECT encode(
                        sha256(
                            string_agg(repo || ':' || base_sha, E'\\n' ORDER BY ordinal)::bytea
                        ),
                        'hex'
                    )
                    FROM agent_thread_repositories
                    WHERE thread_id = $1
                    HAVING COUNT(*) > 0 AND BOOL_AND(base_sha IS NOT NULL)
                    """,
                    thread_id,
                )
            group = await conn.fetchrow(
                SETTLE_THREAD_SANDBOX_GROUP_SQL,
                shared["sandbox_id"],
                idle_timeout_seconds,
                base_sha,
            )
            if group is None or not group["published_base_sha"]:
                raise ValueError("shared workspace settlement has no resolved Git base")
            row = await conn.fetchrow(
                f"SELECT s.* FROM {THREAD_SANDBOX_SOURCE} WHERE s.thread_id = $1",
                thread_id,
            )
        return None if row is None else sandbox_row_to_dict(row)

    async def abandon_thread_sandbox(
        self,
        *,
        thread_id: str,
        attempt_id: int,
        lease_generation: int,
        sandbox_generation: int,
        activation_generation: int,
        lost: bool,
        detail: str | None,
        idle_timeout_seconds: float,
        unused_start_seq: int | None = None,
        checkpoint_valid: bool | None = None,
        interrupted: bool = False,
        native_session_id: str | None = None,
    ) -> ThreadSandboxRow | None:
        """Release a failed shared-member activation without replaying it.

        ``interrupted``, with ``lost``, is the host's word that the agent can go on from its saved
        session. The chat then keeps its context if the attempt still holds its lease and that
        session is known: an earlier turn settled in this container, or ``native_session_id``
        names the one a first turn saved its prompt in. The turn counts as settled, so nothing
        ever sends its prompt again. Otherwise the chat is lost.

        ``interrupted`` without ``lost`` is for a runner that sent no prompt, because it never heard
        whether the turn was admitted. An admitted turn ends as above, and the chat of any other is
        released as it was.

        ``checkpoint_valid`` is what a failed restore found out about the stored checkpoint:
        whether it is what its record says, or ``None`` when it did not get that far.

        ``unused_start_seq`` is the reservation's ``start_seq`` when its host's sandbox manager
        was never asked to start anything under it. The count is taken back, unless another request
        counted a start since: otherwise no checkpoint would ever name it, and the chat could not
        leave its host.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            if interrupted:
                kept = await _interrupt_turn(
                    conn,
                    thread_id=thread_id,
                    attempt_id=attempt_id,
                    lease_generation=lease_generation,
                    sandbox_generation=sandbox_generation,
                    activation_generation=activation_generation,
                    detail=detail,
                    idle_timeout_seconds=idle_timeout_seconds,
                    native_session_id=native_session_id,
                    prompt_sent=lost,
                )
                if kept is not None:
                    return kept
            if lost:
                # Marking its context lost writes the attempt, so it comes before its
                # membership and group, as the reaper takes it.
                await conn.execute(
                    "SELECT id FROM agent_attempts WHERE id = $1 FOR NO KEY UPDATE", attempt_id
                )
                # Then the conversation: failing the queued turns after the membership would
                # cross a deletion, which holds those turns while it waits for the membership.
                await conn.execute(
                    "SELECT id FROM agent_threads WHERE id = $1 FOR NO KEY UPDATE", thread_id
                )
            else:
                if not await lock_running_attempt(
                    conn, attempt_id, lease_generation, LockMode.SHARE
                ) or not await attempt_lease_is_live(conn, attempt_id):
                    # Releasing an activation as intact is its runner's word, which only a live
                    # lease can give; the reaper fails an expired activation closed.
                    return None
                # Then the conversation, as above: failing a queued turn writes its activity
                # time. ``NO KEY`` never blocks a foreign-key check of it.
                await conn.execute(
                    "SELECT id FROM agent_threads WHERE id = $1 FOR NO KEY UPDATE", thread_id
                )
            shared = await conn.fetchrow(
                ABANDON_THREAD_SANDBOX_MEMBERS_SQL,
                thread_id,
                attempt_id,
                lease_generation,
                sandbox_generation,
                activation_generation,
                lost,
                detail,
            )
            if shared is None:
                return None
            group_state = await conn.fetchval(
                ABANDON_THREAD_SANDBOX_GROUP_SQL,
                shared["sandbox_id"],
                idle_timeout_seconds,
                lost,
                detail,
                thread_id,
                checkpoint_valid,
                unused_start_seq,
            )
            if group_state == "lost" and not lost:
                # Its checkpoint is invalid, so the queued turns behind this one can never run.
                await end_turns(conn, ContextLost(thread_id, CHECKPOINT_LOST))
            if lost:
                await conn.execute(
                    "UPDATE agent_attempts SET context_status = 'lost' "
                    "WHERE id = $1 AND lease_generation = $2",
                    attempt_id,
                    lease_generation,
                )
                await end_turns(conn, ContextLost(thread_id))
            current = await conn.fetchrow(
                f"SELECT s.* FROM {THREAD_SANDBOX_SOURCE} WHERE s.thread_id = $1",
                thread_id,
            )
        return None if current is None else sandbox_row_to_dict(current)

    async def forget_unused_sandbox(
        self,
        *,
        thread_id: str,
        attempt_id: int,
        lease_generation: int,
        sandbox_id: str,
        sandbox_generation: int,
        activation_generation: int,
    ) -> bool | None:
        """Remove the group of a chat that never got its sandbox, so any host may take the chat.

        The running attempt has released its activation, and its host says that it has no container
        of the sandbox and makes none. ``True`` once the chat has no group, so asking again is safe. ``False`` leaves
        a group that has anything on record as it is. ``None``: the attempt's lease is over.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            # The attempt keeps every other turn of the chat from starting meanwhile.
            if not await lock_running_attempt(conn, attempt_id, lease_generation, LockMode.SHARE):
                return None
            # The conversation, its membership and its group, in the order of an abandon.
            await conn.execute(
                "SELECT id FROM agent_threads WHERE id = $1 FOR NO KEY UPDATE", thread_id
            )
            held = await conn.fetchval(
                "SELECT sandbox_id FROM agent_thread_sandbox_memberships "
                "WHERE thread_id = $1 FOR UPDATE",
                thread_id,
            )
            await conn.execute("SELECT id FROM agent_sandboxes WHERE id = $1 FOR UPDATE", held)
            if not await attempt_lease_is_live(conn, attempt_id):
                return None
            return held is None or await _forget_unused_group(
                conn, thread_id, sandbox_id, sandbox_generation, activation_generation
            )

    async def thread_sandbox(self, *, thread_id: str) -> ThreadSandboxRow | None:
        """Return the durable local sandbox mapping, including STOPPED/LOST."""
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"SELECT s.* FROM {THREAD_SANDBOX_SOURCE} WHERE s.thread_id = $1",
                thread_id,
            )
        return None if row is None else sandbox_row_to_dict(row)

    async def _reserve_shared_thread_sandbox(
        self,
        conn: Any,
        *,
        thread_id: str,
        attempt_id: int,
        host: str,
        sandbox_id: str,
        container_name: str,
        runtime_id: str,
        runtime_version: str | None,
        sandbox_image_digest: str | None,
        execution_profile: str,
        resident_slot_capacity: int,
        memory_limit: str,
        cpu_limit: str,
        disk_limit_mib: int,
        stop_timeout_seconds: int,
        fork_helper_version: str | None,
        user_id: str,
        job_id: str,
    ) -> ThreadSandboxRow | None:
        """Reserve one independently fenced member in a shared-live group."""
        if type(disk_limit_mib) is not int or not 0 <= disk_limit_mib <= MAX_SANDBOX_DISK_MIB:
            raise ValueError(
                f"sandbox disk limit must be an integer between 0 and {MAX_SANDBOX_DISK_MIB} MiB"
            )
        if not MIN_RESIDENT_SLOTS <= resident_slot_capacity <= MAX_RESIDENT_SLOTS:
            raise ValueError(
                "shared sandbox resident slot capacity must be between "
                f"{MIN_RESIDENT_SLOTS} and {MAX_RESIDENT_SLOTS}"
            )
        # Membership before group, as Docker reconciliation locks them.
        await conn.fetchval(
            """
            SELECT thread_id
            FROM agent_thread_sandbox_memberships
            WHERE thread_id = $1
            FOR UPDATE
            """,
            thread_id,
        )
        membership = await conn.fetchrow(
            """
            SELECT m.*, g.origin_thread_id
            FROM agent_thread_sandbox_memberships m
            JOIN agent_sandboxes g ON g.id = m.sandbox_id
            WHERE m.thread_id = $1
            FOR UPDATE OF g
            """,
            thread_id,
        )
        if membership is None:
            await _require_host_takes_new_chats(conn, host)
            await conn.execute(
                INSERT_SANDBOX_GROUP_SQL,
                sandbox_id,
                thread_id,
                user_id,
                host,
                container_name,
                runtime_id,
                runtime_version,
                sandbox_image_digest,
                execution_profile,
                resident_slot_capacity,
                memory_limit,
                cpu_limit,
                stop_timeout_seconds,
                # An image without the label says nothing, not "".
                fork_helper_version or None,
                disk_limit_mib,
            )
            await conn.execute(
                INSERT_SANDBOX_MEMBERSHIP_SQL,
                thread_id,
                user_id,
                sandbox_id,
            )
            membership = await conn.fetchrow(
                """
                SELECT m.*, g.origin_thread_id
                FROM agent_thread_sandbox_memberships m
                JOIN agent_sandboxes g ON g.id = m.sandbox_id
                WHERE m.thread_id = $1
                FOR UPDATE OF g
                """,
                thread_id,
            )
        if membership is None:
            return None
        group = await conn.fetchrow(
            "SELECT * FROM agent_sandboxes WHERE id = $1 FOR UPDATE",
            membership["sandbox_id"],
        )
        if group is None:
            return None
        # Without the image's fork helper version: only the runner creating the container reads
        # it off the image, so a follow-up's reservation does not carry it.
        immutable = {
            "id": sandbox_id,
            "host": host,
            "container_name": container_name,
            "runtime_id": runtime_id,
            "runtime_version": runtime_version,
            "sandbox_image_digest": sandbox_image_digest,
            "execution_profile": execution_profile,
            "memory_limit": memory_limit,
            "cpu_limit": cpu_limit,
            "disk_limit_mib": disk_limit_mib,
            "stop_timeout_seconds": stop_timeout_seconds,
        }
        if any(group[key] != value for key, value in immutable.items()):
            raise ValueError("shared sandbox immutable identity or runtime changed")
        if (
            # Only the claim that rehomes a cold group (cold -> restoring) may reserve it.
            group["state"] in {"lost", "stopping", "cold"}
            or group["stop_requested_at"] is not None
            or group["deletion_state"] in DELETED_GROUP_STATES
            or membership["native_state"] == "lost"
        ):
            return None
        if membership["fork_operation_id"] is not None:
            # A Fork may win between the claim and this. Never append a turn to the source
            # session while its settled prefix is being materialized.
            raise ReservationForkInProgress
        active_attempt = membership["active_attempt_id"]
        if active_attempt is not None and active_attempt != attempt_id:
            return None
        admitted_job = membership["admitted_job_id"]
        if admitted_job is not None and admitted_job != job_id:
            return None
        already_admitted = active_attempt == attempt_id and group["state"] in {
            "starting",
            "running",
        }
        # Only now: the waits above may have outlasted the attempt's lease.
        if not await attempt_lease_is_live(conn, attempt_id):
            return None
        activation_generation = int(membership["activation_generation"])
        if not already_admitted:
            activation_generation += 1
        context_status = "new" if membership["last_settled_job_id"] is None else "restored"
        await conn.execute(
            RESERVE_ACTIVATE_MEMBER_SQL,
            thread_id,
            attempt_id,
            activation_generation,
            context_status,
        )
        # Activation starts this member's process, not the group's container. A restoring group
        # stays restoring, and keeps its checkpoint, until its container is confirmed.
        await conn.execute(
            RESERVE_ACTIVATE_GROUP_SQL,
            group["id"],
        )
        row = await conn.fetchrow(
            f"SELECT s.* FROM {THREAD_SANDBOX_SOURCE} WHERE s.thread_id = $1",
            thread_id,
        )
        return None if row is None else sandbox_row_to_dict(row)
