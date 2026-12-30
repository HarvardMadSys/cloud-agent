"""Forking a native session into a new chat, beside its source or in a sandbox of its own.

A fork is a multi-step operation with its own claim, materialization record,
and failure cleanup; each step is exposed so the caller can be resumed at any
point without forking twice.
"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

from cloud_agent.domain.execution import CANCELLED, SUCCEEDED, TERMINAL_STATES
from cloud_agent.domain.ids import new_job_id, new_sandbox_id, new_session_fork_id, new_thread_id
from cloud_agent.domain.sandbox_group import DELETED_GROUP_STATES
from cloud_agent.domain.session_fork import ForkRefusalCode, ForkRefused
from cloud_agent.storage._sql.compute_admission import host_compute_admission, lock_compute_entry
from cloud_agent.storage._sql.fork_notes import TELL_FORK_OF_RESTORES_SQL, next_turn_sql
from cloud_agent.storage._sql.hosts import TAKES_NEW_SANDBOXES_SQL, refuse_start_on_revoked_host
from cloud_agent.storage._sql.jobs import JOB_SELECT, read_job
from cloud_agent.storage._sql.rows import job_row_to_dict, load_json, sandbox_row_to_dict
from cloud_agent.storage._sql.sandbox import (
    NATIVE_FORK_CAPABLE,
    THREAD_SANDBOX_SOURCE,
    lock_memberships,
)
from cloud_agent.storage._sql.sandbox_transitions import (
    END_SESSION_FORK_OWN_GROUP_SQL,
    ESTABLISH_SESSION_FORK_RESIDENCIES_MEMBERS_2_SQL,
    ESTABLISH_SESSION_FORK_RESIDENCIES_MEMBERS_SQL,
    FAIL_UNSTARTED_SESSION_FORK_SOURCE_SQL,
    FINALIZE_SESSION_FORK_GROUP_SQL,
    FINALIZE_SESSION_FORK_MEMBERS_2_SQL,
    FINALIZE_SESSION_FORK_MEMBERS_SQL,
    PREPARE_SESSION_FORK_GROUP_SQL,
    PREPARE_SESSION_FORK_MEMBERS_2_SQL,
    PREPARE_SESSION_FORK_MEMBERS_3_SQL,
    PREPARE_SESSION_FORK_MEMBERS_SQL,
    PREPARE_SESSION_FORK_OWN_GROUP_SQL,
    REAP_STALLED_SESSION_FORKS_GROUP_SQL,
    REAP_STALLED_SESSION_FORKS_SOURCE_SQL,
    REAP_STALLED_SESSION_FORKS_TARGET_SQL,
    RECORD_SESSION_FORK_MATERIALIZED_GROUP_SQL,
    RECORD_SESSION_FORK_MATERIALIZED_MEMBERS_SQL,
    RECORD_SESSION_FORK_OWN_GROUP_SQL,
    RELEASE_RESIDENCY_MEMBERS_SQL,
)
from cloud_agent.storage.repositories.goals import new_goal_id
from cloud_agent_shared.fork_prompt import WHITESPACE, prompt_parts
from cloud_agent_shared.interrupted_runs import RUN_INTERRUPTED
from cloud_agent_shared.shared_protocol import WORKSPACE_COPY_CAPABILITY, chat_container_name

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterator, Sequence
    from datetime import datetime

    import asyncpg

    from cloud_agent.domain.execution import JobRow

#: The longest title a conversation keeps.
_TITLE_LIMIT = 160


def fork_title(title: str, *, turn_no: int, rewind: bool) -> str:
    """The title of a copy of ``title`` made from run ``turn_no``.

    It names the run and whether the copy is a Fork or an Edit & rewind, so two copies of one
    conversation do not share a title. The source title is cut, not the suffix, to stay within the
    limit.
    """
    suffix = f" (rewind to run {turn_no})" if rewind else f" (fork of run {turn_no})"
    return title[: _TITLE_LIMIT - len(suffix)] + suffix


#: A batch of the turns a Fork copies, in one statement: the turns' activity trigger rewrites the new
#: conversation's row once per statement. The copies keep their order, a microsecond apart from when
#: the first batch is made; that batch returns the time, and later ones are given it as ``$4``.
#: What a goal's round was and reported is read from its source: without it, the page takes the
#: platform's prompt for its owner's message. A Fork has its source's files or a copy of them, and so
#: their restore points. No copy counts for the Fork's own goal, whose id is new.
_COPY_TURNS_SQL = """
    WITH made AS MATERIALIZED (
        SELECT coalesce($4::timestamptz, clock_timestamp()) AS at
    ), copied AS (
        INSERT INTO agent_jobs (
            id, thread_id, parent_job_id, turn_no, native_turn_no, user_id,
            base_sha, task_prompt, runtime, model, reasoning_effort, state,
            published_pr_url, detail, metadata,
            fork_source_job_id, skills, model_connection_id,
            turn_source, goal_round, goal_id, goal_report_parse, goal_report_outcome,
            goal_report_reason, goal_report_detail, files_point, files_point_reason,
            created_at, updated_at
        )
        SELECT copy.id, $2, copy.parent_job_id, copy.turn_no, copy.native_turn_no, $3,
               copy.base_sha, copy.task_prompt, copy.runtime, copy.model,
               copy.reasoning_effort, copy.state, copy.published_pr_url, copy.detail,
               copy.metadata::jsonb, copy.fork_source_job_id, copy.skills::jsonb,
               copy.model_connection_id,
               source.turn_source, source.goal_round, source.goal_id, source.goal_report_parse,
               source.goal_report_outcome, source.goal_report_reason, source.goal_report_detail,
               source.files_point, source.files_point_reason,
               made.at + copy.ordinal * INTERVAL '1 microsecond',
               made.at + copy.ordinal * INTERVAL '1 microsecond'
        FROM jsonb_to_recordset($1::jsonb) AS copy(
            ordinal integer, id text, parent_job_id text, turn_no integer,
            native_turn_no integer, base_sha text, task_prompt text, runtime text,
            model text, reasoning_effort text, state text, published_pr_url text,
            detail text, metadata text, fork_source_job_id text, skills text,
            model_connection_id text
        )
        JOIN agent_jobs source ON source.id = copy.fork_source_job_id
        CROSS JOIN made
        ORDER BY copy.ordinal
    )
    SELECT at FROM made
"""

#: The most JSON text one batch of copies carries. Postgres holds a statement's whole parameter at
#: once and caps a ``jsonb`` value at 256 MiB, and a chat has no limit on its turns.
_COPY_BATCH_CHARS = 8 * 1024 * 1024

#: Deletes the child of a Fork that failed: a conversation without a turn, which nobody has seen.
_DELETE_CHILD_SQL = """
    UPDATE agent_threads
    SET deleted_at = NOW(), updated_at = NOW()
    WHERE id = $1 AND deleted_at IS NULL
      AND NOT EXISTS (SELECT 1 FROM agent_jobs WHERE thread_id = $1)
"""


#: How long a Fork may go without a request, or stay given up, before it is failed.
_STALL_S = 900.0
#: Stalled Forks one pass of the reaper takes, all in one transaction.
_STALLED_BATCH = 50

#: The files as turn ``$2`` of chat ``$1`` left them: the point of the turn after it, among those
#: there were at ``$3``.
_FILES_AFTER_SQL = next_turn_sql("j.files_point", thread="$1", turn_no="$2", before="$3")

#: Of a preparing Fork: the reaper fails it. A given-up one is due at a time that nothing moves.
#: Its lease then covers only a request to end it, which may arrive after the Fork has failed.
_STALLED_PREPARING_SQL = """(end_due_at <= NOW()
    OR (end_due_at IS NULL AND updated_at < NOW() - make_interval(secs => {stall})
        AND (coordinator_lease_expires_at IS NULL
             OR coordinator_lease_expires_at <= clock_timestamp())))"""


def _copy_batches(copies: list[dict[str, Any]], limit: int) -> Iterator[str]:
    """``copies`` in order, as JSON arrays of at most ``limit`` characters or of one copy."""
    batch: list[str] = []
    size = 1  # the opening bracket
    for row in copies:
        encoded = json.dumps(row)
        if batch and size + len(encoded) + 1 > limit:
            yield f"[{','.join(batch)}]"
            batch, size = [], 1
        batch.append(encoded)
        size += len(encoded) + 1  # the copy, and the comma or bracket after it
    if batch:
        yield f"[{','.join(batch)}]"


@asynccontextmanager
async def _committing_refusals(conn: Any) -> AsyncIterator[None]:
    """A transaction that a refused Fork commits before the refusal leaves.

    A refusal check may write: the revoked-host check hands a covered group on.
    """
    refusal: ForkRefused | None = None
    async with conn.transaction():
        try:
            yield
        except ForkRefused as refused:
            refusal = refused
    if refusal is not None:
        raise refusal


def _refuse_if(code: ForkRefusalCode | None) -> None:
    """Raise the store's refusal ``code``, if there is one."""
    if code is not None:
        raise ForkRefused(code)


def _anchor_refusal(source: Any) -> ForkRefusalCode | None:
    """Why a source turn cannot anchor a fork, or None."""
    # A failed or cancelled job is no proof of a completed native exchange.
    if source["state"] != SUCCEEDED:
        return "anchor_not_settled"
    if not source["native_turn_no"]:
        return "native_context_unavailable"
    return None


def _group_refusal(row: Any) -> ForkRefusalCode | None:
    """Why the source's sandbox group cannot be forked from, or None."""
    if row is None:
        return "no_sandbox_group"
    if row["deletion_state"] in DELETED_GROUP_STATES:
        return "sandbox_not_ready"
    return None


def _revocation_error(refused: str) -> ForkRefusalCode:
    """The fork error for a start the host revocation check refused."""
    if refused == "host_revoked":
        return "host_removed"
    # A late checkpoint handed the group on; its next turn restores it.
    return "sandbox_not_ready"


def _member_refusal(row: Any) -> ForkRefusalCode | None:
    """Why the source member cannot serve a native fork, or None."""
    if not row["native_fork_capable"]:
        # Never degraded into a fork of the latest session.
        return "native_fork_unavailable"
    if row["active_attempt_id"] is not None:
        return "source_busy"
    if row["fork_operation_id"] is not None:
        return "fork_given_up" if row["fork_given_up"] else "fork_in_progress"
    if row["native_state"] != "ready" or not str(row["native_session_id"] or "").strip():
        return "native_context_unavailable"
    return None


def _settled_group_refusal(row: Any, source: Any, latest_settled: Any) -> ForkRefusalCode | None:
    """Why the settled native context or its group cannot take a child, or None."""
    if (
        latest_settled is None
        or latest_settled["native_turn_no"] is None
        or int(latest_settled["turn_no"]) < int(source["turn_no"])
        or int(latest_settled["native_turn_no"]) < int(source["native_turn_no"])
    ):
        return "native_context_unavailable"
    if row["resident_slot_id"] is None:
        return "sandbox_not_ready"
    if row["sandbox_state"] in {
        "lost",
        "provisioning",
        "stopping",
        # Only a checkpoint holds the group; the next turn restores it.
        "cold",
        "restoring",
    }:
        return "sandbox_not_ready"
    if not row["container_id"]:
        return "sandbox_not_ready"
    if row["runtime_id"] != source["runtime"]:
        return "runtime_mismatch"
    return None


async def _copy_refusal(conn: Any, row: Any) -> ForkRefusalCode | None:
    """Why the files of the locked source group cannot be copied now, or None."""
    # A copy holds every chat of the sandbox still, and never waits for a turn to end.
    if await conn.fetchval(
        """
        SELECT EXISTS (
            SELECT 1 FROM agent_thread_sandbox_memberships
            WHERE sandbox_id = $1 AND (active_attempt_id IS NOT NULL OR fork_operation_id IS NOT NULL)
        )
        """,
        row["sandbox_id"],
    ):
        return "workspace_busy"
    if not await conn.fetchval(
        f"""
        SELECT EXISTS (
            SELECT 1 FROM agent_runner_hosts h
            WHERE h.host = $1 AND h.capabilities ? '{WORKSPACE_COPY_CAPABILITY}'
              AND {TAKES_NEW_SANDBOXES_SQL}
        )
        """,
        row["host"],
    ):
        return "workspace_copy_unavailable"
    return None


async def _own_sandbox(conn: Any, operation: Any) -> str | None:
    """The sandbox a Fork gives its child; None if the child shares the source's."""
    sandbox_id = await conn.fetchval(
        "SELECT sandbox_id FROM agent_thread_sandbox_memberships WHERE thread_id = $1",
        operation["target_thread_id"],
    )
    return None if sandbox_id in {None, operation["sandbox_id"]} else str(sandbox_id)


async def _lock_groups(conn: Any, operations: Sequence[Any]) -> None:
    """Lock the sandboxes of these Forks in id order, as the removal of their host takes them.

    The caller holds the memberships, which say what sandbox a child has.
    """
    await conn.execute(
        """
        SELECT id FROM agent_sandboxes WHERE id IN (
            SELECT unnest($1::text[])
            UNION
            SELECT sandbox_id FROM agent_thread_sandbox_memberships
            WHERE thread_id = ANY($2::text[])
        )
        ORDER BY id FOR NO KEY UPDATE
        """,
        [operation["sandbox_id"] for operation in operations],
        [operation["target_thread_id"] for operation in operations],
    )


async def _release_groups(conn: Any, operation: Any) -> None:
    """End a failed Fork's use of its sandboxes, whose rows its caller may lock in id order."""
    own_sandbox_id = await _own_sandbox(conn, operation)
    for sandbox_id in sorted(filter(None, {operation["sandbox_id"], own_sandbox_id})):
        await conn.execute(REAP_STALLED_SESSION_FORKS_GROUP_SQL, sandbox_id)


class PostgresSessionForkRepository:
    """Forking a retained chat: prepare, materialize, finalize, reap."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    async def _replayed_fork(
        self, conn: asyncpg.Connection, existing: Any, *, source_job_id: str
    ) -> dict[str, Any] | None:
        """Answer an idempotent retry with the Fork its key already made."""
        result = await self._session_fork_details(conn, str(existing["id"]))
        if result is not None and existing["source_job_id"] != source_job_id:
            raise ForkRefused("idempotency_conflict")
        return result

    async def prepare_session_fork(
        self,
        *,
        source_job_id: str,
        user_id: str,
        idempotency_key: str,
        side_chat: bool = False,
        rewind: bool = False,
        own_workspace: bool = False,
    ) -> dict[str, Any] | None:
        """Fence a settled native boundary and reserve an invisible child.

        ``side_chat`` marks the child as a side chat of the source's
        conversation (``agent_threads.side_chat_of``), which the owner's lists
        leave out. A side chat of a side chat belongs to the same conversation.
        ``rewind`` titles the child as an Edit & rewind rather than a Fork.
        With ``own_workspace`` the child gets a sandbox of its own, for a copy of the files;
        without it the child joins the source's. The sandbox of a Fork that fails goes the way of
        any whose chats were all deleted.
        A replay keeps the child its key made, marked and titled as it was.
        Returns None when the owner has no such turn.

        Raises:
            ForkRefused: the turn, its conversation or its sandbox cannot be
                forked now, or the key was used for another source turn.
        """
        if not idempotency_key or len(idempotency_key) > 256 or "\x00" in idempotency_key:
            raise ValueError("session fork idempotency key is invalid")
        operation_id, target_thread_id = new_session_fork_id(), new_thread_id()
        async with self._pool.acquire() as conn, _committing_refusals(conn):
            await lock_compute_entry(conn)
            # Serializes a request racing itself before either can miss the row below.
            await conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
                json.dumps([user_id, idempotency_key], separators=(",", ":")),
            )
            # The operation before the source thread, as finalization holds them.
            existing = await conn.fetchrow(
                """
                SELECT * FROM agent_session_forks
                WHERE user_id = $1 AND idempotency_key = $2
                FOR NO KEY UPDATE
                """,
                user_id,
                idempotency_key,
            )
            thread_id = await conn.fetchval(
                "SELECT thread_id FROM agent_jobs WHERE id = $1 AND user_id = $2",
                source_job_id,
                user_id,
            )
            owned_thread = await conn.fetchval(
                "SELECT id FROM agent_threads "
                "WHERE id = $1 AND user_id = $2 AND deleted_at IS NULL FOR NO KEY UPDATE",
                thread_id,
                user_id,
            )
            if owned_thread is None:
                return None
            if existing is not None:
                return await self._replayed_fork(conn, existing, source_job_id=source_job_id)

            # A replay above may recover a committed child after archival.
            if (
                await conn.fetchval(
                    "SELECT archived_at FROM agent_threads WHERE id = $1", thread_id
                )
                is not None
            ):
                raise ForkRefused("session_archived")

            source = await conn.fetchrow(
                f"{JOB_SELECT} WHERE j.id = $1 AND j.user_id = $2 FOR NO KEY UPDATE OF j",
                source_job_id,
                user_id,
            )
            if source is None:
                return None
            _refuse_if(_anchor_refusal(source))
            await conn.fetchval(
                """
                SELECT thread_id
                FROM agent_thread_sandbox_memberships
                WHERE thread_id = $1
                FOR UPDATE
                """,
                source["thread_id"],
            )
            row = await conn.fetchrow(
                f"""
                SELECT m.*, g.generation AS sandbox_generation, g.host,
                       g.container_id, g.container_name, g.runtime_id,
                       g.runtime_version, g.sandbox_image_digest,
                       g.execution_profile, g.state AS sandbox_state, g.deletion_state,
                       g.resident_slot_capacity, g.memory_limit, g.cpu_limit, g.disk_limit_mib,
                       g.stop_timeout_seconds,
                       {NATIVE_FORK_CAPABLE} AS native_fork_capable,
                       EXISTS (
                           SELECT 1 FROM agent_session_forks f
                           WHERE f.id = m.fork_operation_id AND f.end_due_at IS NOT NULL
                       ) AS fork_given_up
                FROM agent_thread_sandbox_memberships m
                JOIN agent_sandboxes g ON g.id = m.sandbox_id
                WHERE m.thread_id = $1
                FOR UPDATE OF g
                """,
                source["thread_id"],
            )
            _refuse_if(_group_refusal(row))
            # Read again under the group's lock: a revocation may have held it.
            refused = await refuse_start_on_revoked_host(
                conn, {"id": row["sandbox_id"], "state": row["sandbox_state"], "host": row["host"]}
            )
            if refused is not None:
                raise ForkRefused(_revocation_error(refused))
            resource_new, _ = await host_compute_admission(conn, str(row["host"]))
            if not resource_new:
                raise ForkRefused("resource_admission_blocked")
            _refuse_if(_member_refusal(row))
            latest_settled = await conn.fetchrow(
                """
                -- A settled turn whose prompt the CLI lost has no number of its own.
                SELECT latest.turn_no, (
                    SELECT MAX(numbered.native_turn_no) FROM agent_jobs numbered
                    WHERE numbered.thread_id = latest.thread_id
                      AND numbered.turn_no <= latest.turn_no
                ) AS native_turn_no
                FROM agent_jobs latest
                WHERE latest.id = $1 AND latest.thread_id = $2
                """,
                row["last_settled_job_id"],
                source["thread_id"],
            )
            _refuse_if(_settled_group_refusal(row, source, latest_settled))
            if own_workspace:
                _refuse_if(await _copy_refusal(conn, row))

            # A deleted chat keeps its membership, and its slot, a fixed member UID, may serve a
            # new child once the old member can no longer act. SKIP LOCKED: this transaction
            # already holds the sandbox row, so it must not wait on a membership.
            await conn.execute(
                PREPARE_SESSION_FORK_MEMBERS_SQL,
                row["sandbox_id"],
            )
            occupied_rows = await conn.fetch(
                """
                SELECT resident_slot_id AS slot
                FROM agent_thread_sandbox_memberships
                WHERE sandbox_id = $1 AND resident_slot_id IS NOT NULL
                UNION ALL
                SELECT target_resident_slot_id AS slot
                FROM agent_session_forks
                WHERE sandbox_id = $1 AND state IN ('preparing', 'materialized')
                  AND target_resident_slot_id IS NOT NULL
                """,
                row["sandbox_id"],
            )
            occupied = {int(item["slot"]) for item in occupied_rows}
            target_slot = next(
                (
                    slot
                    for slot in range(int(row["resident_slot_capacity"]))
                    if slot not in occupied
                ),
                None,
            )
            if target_slot is None:
                raise ForkRefused("resident_capacity_exhausted")

            # The child exists from here on: a thread with no turns, invisible to every
            # owner-facing list until finalization copies the history in.
            source_thread = await conn.fetchrow(
                "SELECT repo, project_id, title, execution_profile, plugins, "
                "environment_binding_id, goal_objective, goal_max_rounds, side_chat_of "
                "FROM agent_threads WHERE id = $1",
                source["thread_id"],
            )
            # A fork inherits the objective, not the right to keep spending on it: its goal
            # starts paused, with its counters at zero.
            await conn.execute(
                """
                INSERT INTO agent_threads
                    (id, user_id, repo, project_id, title, title_source,
                     execution_profile,
                     goal_id, goal_objective, goal_state, goal_pause_reason,
                     goal_pause_detail, goal_max_rounds, goal_revision,
                     goal_created_at, goal_updated_at, plugins, environment_binding_id,
                     side_chat_of)
                VALUES ($1, $2, $3, $12, $4, 'inherited', $5,
                        CASE WHEN $6::text IS NULL THEN NULL ELSE $8 END,
                        $6, CASE WHEN $6::text IS NULL THEN NULL ELSE 'paused' END,
                        CASE WHEN $6::text IS NULL THEN NULL ELSE 'fork' END,
                        CASE WHEN $6::text IS NULL THEN NULL
                             ELSE 'copied from another conversation; resume it to start working' END,
                        $7, CASE WHEN $6::text IS NULL THEN 0 ELSE 1 END,
                        CASE WHEN $6::text IS NULL THEN NULL ELSE NOW() END,
                        CASE WHEN $6::text IS NULL THEN NULL ELSE NOW() END, $9::jsonb, $10,
                        $11)
                """,
                target_thread_id,
                user_id,
                source_thread["repo"],
                fork_title(source_thread["title"], turn_no=source["turn_no"], rewind=rewind),
                source_thread["execution_profile"],
                source_thread["goal_objective"],
                source_thread["goal_max_rounds"],
                new_goal_id(),
                json.dumps(load_json(source_thread["plugins"]) or []),
                source_thread["environment_binding_id"],
                (source_thread["side_chat_of"] or source["thread_id"]) if side_chat else None,
                source_thread["project_id"],
            )
            await conn.execute(
                """
                INSERT INTO agent_thread_repositories
                    (thread_id, user_id, repo, mount_path, base_sha, ordinal)
                SELECT $1, user_id, repo, mount_path, base_sha, ordinal
                FROM agent_thread_repositories WHERE thread_id = $2
                """,
                target_thread_id,
                source["thread_id"],
            )
            await conn.execute(
                """
                INSERT INTO agent_mcp_thread_bindings
                    (thread_id, connection_id, alias, enabled, selection_pending,
                     config_revision, authorization_epoch, capability_revision,
                     policy_revision, rules, resource_rules, prompt_rules)
                SELECT $1, connection_id, alias, enabled, selection_pending,
                       config_revision, authorization_epoch, capability_revision,
                       policy_revision, rules, resource_rules, prompt_rules
                FROM agent_mcp_thread_bindings WHERE thread_id = $2
                """,
                target_thread_id,
                source["thread_id"],
            )
            await conn.execute(
                """
                INSERT INTO agent_ssh_thread_bindings (thread_id, server_id, enabled)
                SELECT $1, server_id, enabled
                FROM agent_ssh_thread_bindings WHERE thread_id = $2
                """,
                target_thread_id,
                source["thread_id"],
            )
            await conn.execute(
                """
                INSERT INTO agent_session_forks (
                    id, user_id, idempotency_key, sandbox_id,
                    sandbox_generation, container_id, runtime_id,
                    runtime_version, source_thread_id, source_job_id,
                    source_native_session_id, source_activation_generation,
                    target_thread_id, target_resident_slot_id
                ) VALUES (
                    $1, $2, $3, $4, $5, $6, $7, $8,
                    $9, $10, $11, $12, $13, $14
                )
                """,
                operation_id,
                user_id,
                idempotency_key,
                row["sandbox_id"],
                row["sandbox_generation"],
                row["container_id"],
                row["runtime_id"],
                row["runtime_version"],
                source["thread_id"],
                source_job_id,
                row["native_session_id"],
                row["activation_generation"],
                target_thread_id,
                target_slot,
            )
            target_sandbox_id = str(row["sandbox_id"])
            if own_workspace:
                target_sandbox_id = new_sandbox_id()
                await conn.execute(
                    PREPARE_SESSION_FORK_OWN_GROUP_SQL,
                    row["sandbox_id"],
                    target_sandbox_id,
                    target_thread_id,
                    chat_container_name(target_thread_id, target_sandbox_id),
                )
            await conn.execute(
                PREPARE_SESSION_FORK_MEMBERS_2_SQL,
                target_thread_id,
                user_id,
                target_sandbox_id,
                target_slot,
                source["thread_id"],
                source_job_id,
                operation_id,
            )
            await conn.execute(
                PREPARE_SESSION_FORK_MEMBERS_3_SQL,
                source["thread_id"],
                operation_id,
            )
            await conn.execute(
                PREPARE_SESSION_FORK_GROUP_SQL,
                row["sandbox_id"],
            )
            return await self._session_fork_details(conn, operation_id)

    async def establish_session_fork_residencies(
        self,
        *,
        operation_id: str,
        coordinator_token: str,
        ttl_seconds: float,
    ) -> dict[str, Any] | None:
        """Create/recover the two independent process credentials for a fork."""
        if not coordinator_token or len(coordinator_token) > 256 or "\x00" in coordinator_token:
            raise ValueError("session fork coordinator token is invalid")
        async with self._pool.acquire() as conn, conn.transaction():
            operation = await conn.fetchrow(
                "SELECT * FROM agent_session_forks WHERE id = $1 FOR NO KEY UPDATE",
                operation_id,
            )
            if (
                operation is None
                or operation["state"] != "preparing"
                or operation["coordinator_token"] != coordinator_token
            ):
                return None
            coordinator_is_live = await conn.fetchval(
                "SELECT coordinator_lease_expires_at > clock_timestamp() "
                "FROM agent_session_forks WHERE id = $1",
                operation_id,
            )
            if not coordinator_is_live:
                return None
            source_job = await conn.fetchrow(
                """
                SELECT user_id, model FROM agent_jobs
                WHERE id = $1 AND user_id = $2
                """,
                operation["source_job_id"],
                operation["user_id"],
            )
            if source_job is None:
                return None
            generations: dict[str, int] = {}
            thread_ids = {
                "source": str(operation["source_thread_id"]),
                "target": str(operation["target_thread_id"]),
            }
            # The machine must still be enrolled: it is handed the two credentials minted here.
            sandbox_host = await conn.fetchval(
                """
                SELECT g.host FROM agent_sandboxes g
                JOIN agent_runner_hosts h ON h.host = g.host
                WHERE g.id = $1 AND g.generation = $2
                  AND h.credential_hash IS NOT NULL AND h.status <> 'disabled'
                """,
                operation["sandbox_id"],
                operation["sandbox_generation"],
            )
            if sandbox_host is None:
                return None
            # Both members before either, in thread order, as a heartbeat extending both takes them.
            await lock_memberships(conn, list(thread_ids.values()))
            for role, thread_id in thread_ids.items():
                sandbox_id = await conn.fetchval(
                    """
                    SELECT sandbox_id FROM agent_thread_sandbox_memberships
                    WHERE thread_id = $1 FOR UPDATE
                    """,
                    thread_id,
                )
                shared = sandbox_id == operation["sandbox_id"]
                # Only the child can have a sandbox of its own.
                if sandbox_id is None or (role == "source" and not shared):
                    return None
                # An earlier attempt's credential may already be inside an unacknowledged host process,
                # so every PREPARING attempt rotates the generation, which retires it.
                created = await conn.fetchrow(
                    ESTABLISH_SESSION_FORK_RESIDENCIES_MEMBERS_SQL,
                    thread_id,
                    sandbox_id,
                    ttl_seconds,
                    operation["sandbox_generation"] if shared else 1,
                )
                if created is None:
                    return None
                generations[role] = int(created["generation"])

            await conn.execute(
                """
                UPDATE agent_session_forks
                SET source_residency_generation = $2,
                    target_residency_generation = $3,
                    updated_at = NOW()
                WHERE id = $1
                """,
                operation_id,
                generations["source"],
                generations["target"],
            )
            await conn.execute(
                ESTABLISH_SESSION_FORK_RESIDENCIES_MEMBERS_2_SQL,
                operation["source_thread_id"],
                generations["source"],
                operation_id,
            )
            common = {
                "user_id": source_job["user_id"],
                "model": source_job["model"],
            }
            return {
                "source": {
                    **common,
                    "thread_id": thread_ids["source"],
                    "generation": generations["source"],
                },
                "target": {
                    **common,
                    "thread_id": thread_ids["target"],
                    "generation": generations["target"],
                },
            }

    async def claim_session_fork_materialization(
        self,
        *,
        operation_id: str,
        coordinator_token: str,
        lease_seconds: float,
        ending: bool = False,
    ) -> bool:
        """Lease the one external native mutation for a PREPARING saga.

        Idempotency-key insertion is serialized in :meth:`prepare_session_fork`,
        but its HTTP handler necessarily leaves that transaction before minting
        credentials and calling the host. This second durable fence prevents
        two workers handling the same request from rotating both member
        residencies and invoking the native fork concurrently. An abandoned
        coordinator can be taken over after the bounded lease. A given-up Fork is
        leased only with ``ending``, to a request that ends it on its host.
        """
        if not coordinator_token or len(coordinator_token) > 256 or "\x00" in coordinator_token:
            raise ValueError("session fork coordinator token is invalid")
        if lease_seconds <= 0:
            raise ValueError("session fork coordinator lease must be positive")
        async with self._pool.acquire() as conn, conn.transaction():
            locked = await conn.fetchval(
                "SELECT id FROM agent_session_forks "
                "WHERE id = $1 AND state = 'preparing' FOR NO KEY UPDATE",
                operation_id,
            )
            if locked is None:
                return False
            claimed = await conn.fetchval(
                """
                UPDATE agent_session_forks
                SET coordinator_token = $2,
                    coordinator_lease_expires_at = clock_timestamp() + make_interval(secs => $3),
                    updated_at = NOW()
                WHERE id = $1 AND state = 'preparing'
                  AND (
                    coordinator_token IS NULL
                    OR coordinator_lease_expires_at IS NULL
                    OR coordinator_lease_expires_at <= clock_timestamp()
                    OR coordinator_token = $2
                  )
                  AND ($4 OR end_due_at IS NULL)
                RETURNING 1
                """,
                operation_id,
                coordinator_token,
                lease_seconds,
                ending,
            )
        return claimed is not None

    async def release_session_fork_materialization(
        self,
        *,
        operation_id: str,
        coordinator_token: str,
    ) -> bool:
        """Release a coordinator that failed before any host mutation began."""
        async with self._pool.acquire() as conn, conn.transaction():
            locked = await conn.fetchval(
                "SELECT id FROM agent_session_forks "
                "WHERE id = $1 AND state = 'preparing' AND coordinator_token = $2 "
                "FOR NO KEY UPDATE",
                operation_id,
                coordinator_token,
            )
            if locked is None:
                return False
            released = await conn.fetchval(
                """
                UPDATE agent_session_forks
                SET coordinator_token = NULL, coordinator_lease_expires_at = NULL,
                    updated_at = NOW()
                WHERE id = $1 AND state = 'preparing' AND coordinator_token = $2
                  AND coordinator_lease_expires_at > clock_timestamp()
                RETURNING 1
                """,
                operation_id,
                coordinator_token,
            )
        return released is not None

    async def record_session_fork_materialized(
        self,
        *,
        operation_id: str,
        coordinator_token: str,
        receipt: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Persist a validated host receipt before exposing the child chat."""
        async with self._pool.acquire() as conn, conn.transaction():
            operation = await conn.fetchrow(
                "SELECT * FROM agent_session_forks WHERE id = $1 FOR NO KEY UPDATE",
                operation_id,
            )
            if operation is None or operation["state"] not in {"preparing", "materialized"}:
                return None
            if operation["state"] == "preparing" and (
                operation["coordinator_token"] != coordinator_token
                or not await conn.fetchval(
                    "SELECT coordinator_lease_expires_at > clock_timestamp() "
                    "FROM agent_session_forks WHERE id = $1",
                    operation_id,
                )
            ):
                return None
            expected = {
                "operation_id": operation_id,
                "sandbox_id": operation["sandbox_id"],
                "sandbox_generation": int(operation["sandbox_generation"]),
                "container_id": operation["container_id"],
                "runtime_id": operation["runtime_id"],
                "runtime_version": operation["runtime_version"],
                "source_thread_id": operation["source_thread_id"],
                "source_native_session_id": operation["source_native_session_id"],
                "target_thread_id": operation["target_thread_id"],
                "target_resident_slot_id": int(operation["target_resident_slot_id"]),
                "source_residency_generation": int(operation["source_residency_generation"] or 0),
                "target_residency_generation": int(operation["target_residency_generation"] or 0),
            }
            if any(receipt.get(key) != value for key, value in expected.items()):
                return None
            target_native_id = str(receipt.get("target_native_session_id") or "").strip()
            source_process = int(receipt.get("source_process_generation") or 0)
            target_process = int(receipt.get("target_process_generation") or 0)
            if (
                not target_native_id
                or target_native_id == operation["source_native_session_id"]
                or source_process <= 0
                or target_process <= 0
            ):
                return None
            own_sandbox_id = await _own_sandbox(conn, operation)
            copy = receipt.get("copy") or {}
            if copy.get("sandbox_id") != own_sandbox_id:
                return None
            if operation["state"] == "materialized":
                prior = load_json(operation["host_receipt"])
                return (
                    await self._session_fork_details(conn, operation_id)
                    if prior == receipt
                    else None
                )
            collision = await conn.fetchval(
                """
                SELECT 1 FROM agent_thread_sandbox_memberships
                WHERE sandbox_id = $1 AND native_session_id = $2
                """,
                operation["sandbox_id"],
                target_native_id,
            )
            if collision is not None:
                return None
            if own_sandbox_id is not None:
                if not copy.get("container_id"):
                    return None
                # Both members, then both groups, before any is written.
                await lock_memberships(
                    conn, [operation["source_thread_id"], operation["target_thread_id"]]
                )
                # Read without a lock above, and no earlier lock keeps the member as it was.
                if await _own_sandbox(conn, operation) != own_sandbox_id:
                    return None
                await _lock_groups(conn, [operation])
                if not await conn.fetchval(
                    RECORD_SESSION_FORK_OWN_GROUP_SQL, own_sandbox_id, copy["container_id"]
                ):
                    return None
            await conn.execute(
                """
                UPDATE agent_session_forks
                SET target_native_session_id = $2,
                    source_process_generation = $3,
                    target_process_generation = $4,
                    host_receipt = $5::jsonb, state = 'materialized', last_error = NULL,
                    coordinator_token = NULL, coordinator_lease_expires_at = NULL,
                    updated_at = NOW()
                WHERE id = $1
                """,
                operation_id,
                target_native_id,
                source_process,
                target_process,
                json.dumps(receipt),
            )
            await conn.execute(
                RECORD_SESSION_FORK_MATERIALIZED_MEMBERS_SQL,
                operation["source_thread_id"],
                source_process,
                operation["source_residency_generation"],
                operation_id,
            )
            await conn.execute(
                RECORD_SESSION_FORK_MATERIALIZED_GROUP_SQL,
                operation["sandbox_id"],
                operation["sandbox_generation"],
                operation["container_id"],
            )
            return await self._session_fork_details(conn, operation_id)

    async def finalize_session_fork(self, *, operation_id: str) -> JobRow | None:
        """Atomically create the visible child history and membership."""
        anchor_id: str | None = None
        async with self._pool.acquire() as conn, conn.transaction():
            operation = await conn.fetchrow(
                "SELECT * FROM agent_session_forks WHERE id = $1 FOR NO KEY UPDATE",
                operation_id,
            )
            if operation is None:
                return None
            if operation["state"] == "ready":
                anchor_id = str(operation["target_anchor_job_id"] or "") or None
            elif operation["state"] == "materialized":
                # Thread, job, membership, as insert_follow_up. The two conversations come first, lower
                # id first, as archiving or deleting both takes them. The copied turns write the target's
                # activity time, so its row is locked for that write here.
                target_lock = "SELECT 1 FROM agent_threads WHERE id = $1 FOR NO KEY UPDATE"
                target_first = operation["target_thread_id"] < operation["source_thread_id"]
                if target_first:
                    await conn.execute(target_lock, operation["target_thread_id"])
                thread = await conn.fetchrow(
                    "SELECT 1 FROM agent_threads WHERE id = $1 FOR NO KEY UPDATE",
                    operation["source_thread_id"],
                )
                if thread is None:
                    return None
                if not target_first:
                    await conn.execute(target_lock, operation["target_thread_id"])
                source = await conn.fetchrow(
                    f"{JOB_SELECT} WHERE j.id = $1 FOR NO KEY UPDATE OF j",
                    operation["source_job_id"],
                )
                # Then both members, in thread order, before either, as a heartbeat takes them.
                await lock_memberships(
                    conn, [operation["source_thread_id"], operation["target_thread_id"]]
                )
                membership = await conn.fetchrow(
                    """
                    SELECT * FROM agent_thread_sandbox_memberships
                    WHERE thread_id = $1 FOR UPDATE
                    """,
                    operation["source_thread_id"],
                )
                if (
                    source is None
                    or membership is None
                    or membership["fork_operation_id"] != operation_id
                    or membership["native_session_id"] != operation["source_native_session_id"]
                    or not operation["target_native_session_id"]
                ):
                    return None
                turns = await conn.fetch(
                    f"{JOB_SELECT} WHERE j.thread_id = $1 AND j.turn_no <= $2 ORDER BY j.turn_no",
                    operation["source_thread_id"],
                    source["turn_no"],
                )
                messages = await conn.fetch(
                    """
                    SELECT m.job_id, m.role, m.content, m.created_at, m.mid_turn
                    FROM agent_thread_messages m
                    JOIN agent_jobs j ON j.id = m.job_id
                    WHERE m.thread_id = $1 AND j.turn_no <= $2
                    ORDER BY j.turn_no,
                             CASE WHEN m.role = 'user' AND NOT m.mid_turn THEN 0 ELSE 1 END,
                             m.id
                    """,
                    operation["source_thread_id"],
                    source["turn_no"],
                )
                copied: dict[str, str] = {}
                previous_copy: str | None = None
                copied_turns: list[dict[str, Any]] = []
                for ordinal, turn in enumerate(turns, start=1):
                    copy_id = new_job_id()
                    copied[str(turn["id"])] = copy_id
                    copied_turns.append(
                        {
                            "ordinal": ordinal,
                            "id": copy_id,
                            "parent_job_id": previous_copy,
                            "turn_no": turn["turn_no"],
                            "native_turn_no": turn["native_turn_no"],
                            "base_sha": turn["base_sha"],
                            "task_prompt": turn["task_prompt"],
                            "runtime": turn["runtime"],
                            "model": turn["model"],
                            "reasoning_effort": turn["reasoning_effort"],
                            "state": turn["state"]
                            if turn["state"] in TERMINAL_STATES
                            else CANCELLED,
                            "published_pr_url": turn["published_pr_url"],
                            "detail": turn["detail"],
                            "metadata": json.dumps(load_json(turn["metadata"]))
                            if turn["metadata"] is not None
                            else None,
                            "fork_source_job_id": turn["id"],
                            "skills": json.dumps(load_json(turn["skills"]))
                            if turn["skills"] is not None
                            else None,
                            # The side chat continues on the source the copied
                            # turn ran on; it has the same owner, and its next
                            # claim re-checks that connection like any other.
                            "model_connection_id": turn["model_connection_id"],
                        }
                    )
                    previous_copy = copy_id
                made_at: datetime | None = None
                for batch in _copy_batches(copied_turns, _COPY_BATCH_CHARS):
                    made_at = await conn.fetchval(
                        _COPY_TURNS_SQL,
                        batch,
                        operation["target_thread_id"],
                        operation["user_id"],
                        made_at,
                    )
                await conn.executemany(
                    """
                    INSERT INTO agent_thread_messages
                        (thread_id, job_id, role, content, created_at, mid_turn)
                    VALUES ($1, $2, $3, $4, $5, $6)
                    """,
                    [
                        (
                            operation["target_thread_id"],
                            copied[str(message["job_id"])],
                            message["role"],
                            message["content"],
                            message["created_at"],
                            # A copy keeps what each row was: a turn with a
                            # message sent into it has two user rows here too.
                            message["mid_turn"],
                        )
                        for message in messages
                    ],
                )
                anchor_id = copied[str(source["id"])]
                own_sandbox_id = await _own_sandbox(conn, operation)
                # Preparation made the member; finalization makes it live.
                await conn.execute(
                    FINALIZE_SESSION_FORK_MEMBERS_SQL,
                    operation["target_thread_id"],
                    own_sandbox_id or operation["sandbox_id"],
                    operation["target_native_session_id"],
                    operation["target_process_generation"],
                    operation["target_residency_generation"],
                    operation["target_resident_slot_id"],
                    anchor_id,
                    operation_id,
                )
                await conn.execute(
                    FINALIZE_SESSION_FORK_MEMBERS_2_SQL,
                    operation["source_thread_id"],
                    operation["source_process_generation"],
                    operation["source_residency_generation"],
                    operation_id,
                )
                await conn.execute(
                    """
                    UPDATE agent_session_forks
                    SET target_anchor_job_id = $2, state = 'ready',
                        completed_at = NOW(), updated_at = NOW()
                    WHERE id = $1
                    """,
                    operation_id,
                    anchor_id,
                )
                for sandbox_id in sorted(filter(None, {operation["sandbox_id"], own_sandbox_id})):
                    await conn.execute(FINALIZE_SESSION_FORK_GROUP_SQL, sandbox_id)
                # The files were copied before the receipt was recorded, which is its last change.
                await conn.execute(TELL_FORK_OF_RESTORES_SQL, operation_id, operation["updated_at"])
            else:
                return None
        if anchor_id is None:
            return None
        async with self._pool.acquire() as conn:
            return await read_job(conn, anchor_id)

    async def fail_unstarted_session_fork(self, *, operation_id: str, error: str) -> bool:
        """Fail a PREPARING Fork that has minted no residency, and free its source chat.

        The host is asked to fork only under both residencies, so without them it has nothing
        to recover and no process to stop. Its hidden child is deleted, and a replay reads
        ``error``. Returns False, and changes nothing, when residencies were ever minted, when
        another coordinator holds the Fork, and when it is not PREPARING.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            failed = await conn.fetchrow(
                """
                UPDATE agent_session_forks
                SET state = 'failed', last_error = $2,
                    coordinator_token = NULL, coordinator_lease_expires_at = NULL,
                    updated_at = NOW(), completed_at = NOW()
                WHERE id = $1 AND state = 'preparing' AND source_residency_generation IS NULL
                  AND (coordinator_lease_expires_at IS NULL
                       OR coordinator_lease_expires_at <= clock_timestamp())
                RETURNING *
                """,
                operation_id,
                error,
            )
            if failed is None:
                return False
            # The reaper's locks, in its order: the child, then both members in thread order.
            source, target = failed["source_thread_id"], failed["target_thread_id"]
            await conn.execute(
                "SELECT id FROM agent_threads WHERE id = $1 FOR NO KEY UPDATE", target
            )
            await lock_memberships(conn, [source, target])
            await conn.execute(FAIL_UNSTARTED_SESSION_FORK_SOURCE_SQL, source, operation_id, error)
            await _release_groups(conn, failed)
            await conn.execute(REAP_STALLED_SESSION_FORKS_TARGET_SQL, target, operation_id, error)
            await conn.execute(_DELETE_CHILD_SQL, target)
        return True

    async def fail_ended_session_fork(
        self, *, operation_id: str, coordinator_token: str, error: str
    ) -> bool:
        """Fail a PREPARING Fork that its host has ended, and free its source chat.

        For the coordinator that holds it, once the host has answered that nothing of the Fork
        runs there or will. Both residencies are taken back, so the host's next heartbeat stops
        a process that still holds one. Otherwise as `fail_unstarted_session_fork`. Returns
        False, and changes nothing, when another coordinator has taken the Fork over.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            failed = await conn.fetchrow(
                """
                UPDATE agent_session_forks
                SET state = 'failed', last_error = $3,
                    coordinator_token = NULL, coordinator_lease_expires_at = NULL,
                    updated_at = NOW(), completed_at = NOW()
                WHERE id = $1 AND state = 'preparing' AND coordinator_token = $2
                RETURNING *
                """,
                operation_id,
                coordinator_token,
                error,
            )
            if failed is None:
                return False
            # The reaper's locks, in its order: the child, then both members in thread order.
            source, target = failed["source_thread_id"], failed["target_thread_id"]
            await conn.execute(
                "SELECT id FROM agent_threads WHERE id = $1 FOR NO KEY UPDATE", target
            )
            await lock_memberships(conn, [source, target])
            await self._undo_failed_fork(conn, failed, removed=True)
        return True

    async def note_session_fork_failure(
        self, *, operation_id: str, coordinator_token: str, error: str
    ) -> bool:
        """Keep why a Fork failed that its host may still be making, or may have ended unheard.

        The Fork is given up: it stays PREPARING, a replay reads ``error`` as its ``last_error``,
        and no request can claim it but to end it. The first call sets when
        `reap_stalled_session_forks` fails it, and nothing moves that time. Returns False, and
        changes nothing, when another coordinator has taken the Fork over.
        """
        async with self._pool.acquire() as conn:
            # Never due before the claim of the request that gave the Fork up would have run out:
            # until then its host may still be working on it.
            noted = await conn.fetchval(
                """
                UPDATE agent_session_forks
                SET last_error = $3, updated_at = NOW(),
                    end_due_at = COALESCE(end_due_at, GREATEST(
                        NOW() + make_interval(secs => $4), coordinator_lease_expires_at))
                WHERE id = $1 AND state = 'preparing' AND coordinator_token = $2
                RETURNING 1
                """,
                operation_id,
                coordinator_token,
                error,
                _STALL_S,
            )
        return noted is not None

    async def given_up_session_forks(self) -> list[dict[str, Any]]:
        """Forks `note_session_fork_failure` left PREPARING that no request holds.

        Only those whose host is online, and that `reap_stalled_session_forks` does not fail yet.
        """
        async with self._pool.acquire() as conn:
            # In no fixed order, so hosts that do not answer cannot keep the others out.
            rows = await conn.fetch(
                """
                SELECT f.id, f.source_job_id, f.source_thread_id, f.target_thread_id, f.last_error
                FROM agent_session_forks f
                JOIN agent_sandboxes g ON g.id = f.sandbox_id
                JOIN agent_runner_hosts h ON h.host = g.host
                WHERE f.state = 'preparing' AND f.end_due_at > NOW()
                  AND h.status IN ('online', 'draining')
                  AND (f.coordinator_lease_expires_at IS NULL
                       OR f.coordinator_lease_expires_at <= clock_timestamp())
                ORDER BY random()
                LIMIT 50
                """
            )
        return [dict(row) for row in rows]

    @staticmethod
    async def _undo_failed_fork(
        conn: Any, operation: Any, *, removed: bool
    ) -> list[dict[str, Any]]:
        """Free the source chat of a Fork just failed, and delete the hidden child.

        ``removed`` says that the host confirmed that nothing is left of the child's own sandbox.
        Returns the residencies this took back: a process may still hold one.
        """
        operation_id, error = operation["id"], operation["last_error"]
        await conn.execute(
            REAP_STALLED_SESSION_FORKS_SOURCE_SQL,
            operation["source_thread_id"],
            operation_id,
            error,
        )
        await _release_groups(conn, operation)
        own_sandbox_id = await _own_sandbox(conn, operation)
        if own_sandbox_id is not None:
            await conn.execute(END_SESSION_FORK_OWN_GROUP_SQL, own_sandbox_id, removed)
        host = await conn.fetchval(
            "SELECT host FROM agent_sandboxes WHERE id = $1", operation["sandbox_id"]
        )
        taken_back: list[dict[str, Any]] = []
        for role in ("source", "target"):
            generation = operation[f"{role}_residency_generation"]
            if generation is None:
                continue
            residency = await conn.fetchrow(
                RELEASE_RESIDENCY_MEMBERS_SQL, operation[f"{role}_thread_id"], generation, host
            )
            if residency is not None:
                taken_back.append({**dict(residency), "role": role})
        # The target is only preparation's placeholder: tombstoned as an owner's delete does,
        # which gives its resident slot back.
        await conn.execute(
            REAP_STALLED_SESSION_FORKS_TARGET_SQL,
            operation["target_thread_id"],
            operation_id,
            error,
        )
        await conn.execute(_DELETE_CHILD_SQL, operation["target_thread_id"])
        return taken_back

    async def reap_stalled_session_forks(
        self, *, stall_seconds: float = _STALL_S
    ) -> list[dict[str, Any]]:
        """Recover durable native-fork receipts or fail an ambiguous attempt.

        ``materialized`` has a validated host receipt and is safe to finalize.
        A stale ``preparing`` operation has no receipt the control plane can
        trust, so it is failed without exposing its hidden target. Its exact
        source/target residency generations are lapsed for member-scoped host
        cleanup; siblings are never touched. A given-up Fork is failed at the time
        `note_session_fork_failure` set, whoever holds its lease then.
        """
        actions: list[dict[str, Any]] = []
        async with self._pool.acquire() as conn, conn.transaction():
            candidates = await conn.fetch(
                f"""
                SELECT id FROM agent_session_forks
                WHERE (state = 'materialized' AND updated_at < NOW() - make_interval(secs => $1))
                   OR (state = 'preparing' AND {_STALLED_PREPARING_SQL.format(stall="$1")})
                -- Any, so that ones that fail every time do not keep the rest waiting.
                ORDER BY random() LIMIT $2
                """,
                stall_seconds,
                _STALLED_BATCH,
            )
            operations = []
            for candidate_id in sorted(candidate["id"] for candidate in candidates):
                operation = await conn.fetchrow(
                    "SELECT * FROM agent_session_forks WHERE id = $1 FOR NO KEY UPDATE SKIP LOCKED",
                    candidate_id,
                )
                if operation is not None:
                    operations.append(operation)
            stalled = [operation for operation in operations if operation["state"] == "preparing"]
            if stalled:
                # The conversations a pass tombstones below come before any member, in id order,
                # as archiving or deleting several takes them.
                await conn.execute(
                    "SELECT id FROM agent_threads WHERE id = ANY($1::text[]) "
                    "ORDER BY id FOR NO KEY UPDATE",
                    [operation["target_thread_id"] for operation in stalled],
                )
                # Then every member it writes, in thread order, as a heartbeat takes them.
                await lock_memberships(
                    conn,
                    [
                        operation[column]
                        for operation in stalled
                        for column in ("source_thread_id", "target_thread_id")
                    ],
                )
                # Then every group: the Forks are undone one after another below.
                await _lock_groups(conn, stalled)
            for operation in operations:
                if operation["state"] == "materialized":
                    item = dict(operation)
                    item["recovery_action"] = "finalize"
                    actions.append(item)
                    continue
                if operation["state"] != "preparing":
                    continue
                changed = await conn.fetchrow(
                    f"""
                    UPDATE agent_session_forks
                    SET state = 'failed',
                        last_error = COALESCE(
                            last_error,
                            'native fork coordinator stopped before a receipt was recorded'),
                        coordinator_token = NULL,
                        coordinator_lease_expires_at = NULL,
                        updated_at = NOW(), completed_at = NOW()
                    WHERE id = $1 AND state = 'preparing'
                      AND {_STALLED_PREPARING_SQL.format(stall="$2")}
                    RETURNING *
                    """,
                    operation["id"],
                    stall_seconds,
                )
                if changed is None:
                    continue
                item = dict(changed)
                item["recovery_action"] = "cleanup"
                item["cleanup_residencies"] = await self._undo_failed_fork(
                    conn, changed, removed=False
                )
                actions.append(item)
        return actions

    async def _session_fork_details(self, conn: Any, operation_id: str) -> dict[str, Any] | None:
        """Return one native-fork saga with its immutable host launch inputs."""
        operation = await conn.fetchrow(
            "SELECT * FROM agent_session_forks WHERE id = $1",
            operation_id,
        )
        if operation is None:
            return None
        sandbox = await conn.fetchrow(
            f"SELECT s.* FROM {THREAD_SANDBOX_SOURCE} WHERE s.thread_id = $1",
            operation["source_thread_id"],
        )
        source = await conn.fetchrow(
            f"{JOB_SELECT} WHERE j.id = $1",
            operation["source_job_id"],
        )
        result = dict(operation)
        result["host_receipt"] = load_json(result.get("host_receipt"))
        result["own_sandbox_id"] = await _own_sandbox(conn, operation)
        # As the child was made: a replay keeps it whatever its own request asked for.
        result["target_side_chat_of"] = await conn.fetchval(
            "SELECT side_chat_of FROM agent_threads WHERE id = $1",
            operation["target_thread_id"],
        )
        if sandbox is not None:
            sandbox_dict = sandbox_row_to_dict(sandbox)
            result["thread_sandbox"] = sandbox_dict
            for key, value in sandbox_dict.items():
                result.setdefault(key, value)
        if source is not None:
            result["source_job"] = job_row_to_dict(source)
            # From the native settlement, not the job's final state: a lease may expire between the
            # two, and later turns must still resolve to the provider's ordinal.
            result["source_native_turn_no"] = int(source["native_turn_no"] or 0)
            # The runs that were cut short, up to this turn and after it: the history may lack
            # their prompts. One without a number is in neither count, and no less a reason to count.
            interrupted = await conn.fetchrow(
                """
                SELECT COUNT(*) > 0 AS interrupted_run,
                       COUNT(*) FILTER (WHERE native_turn_no <= $3) AS interrupted_to,
                       COUNT(*) FILTER (WHERE native_turn_no > $3) AS interrupted_after
                FROM agent_jobs WHERE thread_id = $1 AND POSITION($2 IN detail) > 0
                """,
                operation["source_thread_id"],
                RUN_INTERRUPTED,
                result["source_native_turn_no"],
            )
            result.update(interrupted)
            # The CLI's history has to hold as many prompts, or the number finds another turn.
            result["latest_native_turn_no"] = await conn.fetchval(
                "SELECT COALESCE(MAX(native_turn_no), 0) FROM agent_jobs WHERE thread_id = $1",
                operation["source_thread_id"],
            )
            # The same of the turns alone whose prompts end with this turn's text.
            result.update(
                await conn.fetchrow(
                    """
                    SELECT COUNT(*) FILTER (WHERE NOT later) AS prompt_nth,
                           COUNT(*) AS prompt_of,
                           COUNT(*) FILTER (WHERE cut_short AND NOT later) AS prompt_interrupted_to,
                           COUNT(*) FILTER (WHERE cut_short AND later) AS prompt_interrupted_after
                    FROM (
                        SELECT native_turn_no > $3 AS later,
                               POSITION($2 IN COALESCE(detail, '')) > 0 AS cut_short
                        FROM agent_jobs
                        CROSS JOIN LATERAL (
                            SELECT RTRIM(task_prompt, $6::text) AS prompt
                        ) trimmed
                        CROSS JOIN LATERAL (
                            SELECT LEFT(prompt, GREATEST(LENGTH(prompt) - LENGTH($5::text), 0))
                                AS before
                        ) cut
                        WHERE thread_id = $1 AND native_turn_no IS NOT NULL
                          AND RIGHT(prompt, LENGTH($5)) = $5
                          -- Any space may be between a command's name and its arguments.
                          AND RIGHT(RTRIM(before, $6), LENGTH($4::text)) = $4
                          AND ($4 = '' OR $5 = '' OR RTRIM(before, $6) <> before)
                    ) alike
                    """,
                    operation["source_thread_id"],
                    RUN_INTERRUPTED,
                    result["source_native_turn_no"],
                    *prompt_parts(str(source["task_prompt"])),
                    WHITESPACE,
                )
            )
            result["files_point"] = await conn.fetchval(
                _FILES_AFTER_SQL,
                operation["source_thread_id"],
                source["turn_no"],
                operation["created_at"],
            )
        return result
