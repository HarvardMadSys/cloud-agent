"""Postgres implementation of the conversation write port."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, override

import asyncpg

from cloud_agent.domain.conversation_refusals import (
    ClientRequestConflict,
    SandboxContextLost,
    SelectedSessionForking,
    SelectedSessionsNotFound,
    SessionArchived,
    TurnAlreadyWaiting,
)
from cloud_agent.domain.execution import QUEUED, SUCCEEDED
from cloud_agent.domain.execution_profiles import default_execution_profile
from cloud_agent.domain.ids import new_job_id, new_thread_id
from cloud_agent.domain.pending_messages import QUEUE_PAUSED_ARCHIVED
from cloud_agent.domain.queued_turns import QueuedTurnLimitReached
from cloud_agent.domain.read_receipts import READ_RECEIPT_BATCH_SIZE
from cloud_agent.domain.requests import check_client_request
from cloud_agent.ports.conversation_commands import ConversationCommands
from cloud_agent.storage._sql.attachments import claim_attachments
from cloud_agent.storage._sql.fences import leased_attempt_sql
from cloud_agent.storage._sql.goals import (
    CANCEL_QUEUED_GOAL_ROUNDS_SQL,
    PAUSE_GOALS_SQL,
    arm_goal_wakeup,
)
from cloud_agent.storage._sql.hosts import LIVE_ATTEMPT_HOST
from cloud_agent.storage._sql.jobs import JOB_SELECT, SESSION_FORKING_SQL, read_job
from cloud_agent.storage._sql.mcp import write_mcp_bindings
from cloud_agent.storage._sql.pending_messages import PAUSE_QUEUE_SQL
from cloud_agent.storage._sql.queued_turns import require_queue_room
from cloud_agent.storage._sql.read_receipts import merge_read_receipts
from cloud_agent.storage._sql.rows import job_row_to_dict, load_json
from cloud_agent.storage._sql.sandbox import lock_memberships
from cloud_agent.storage._sql.sandbox_transitions import (
    RELEASE_THREADS_RESIDENCIES_SQL,
)
from cloud_agent.storage._sql.ssh import enable_ssh_servers
from cloud_agent.storage.repositories.environments import bind_environment
from cloud_agent.storage.repositories.goals import new_goal_id
from cloud_agent.task_titles import fallback_title

if TYPE_CHECKING:
    from cloud_agent.domain.execution import JobRow
    from cloud_agent.schemas.goals import GoalInput


async def _lock_with_side_chats(
    conn: asyncpg.Connection, thread_ids: list[str], user_id: str
) -> list[str] | None:
    """Lock the owner's selected conversations and their side chats, in id order.

    Returns the selection followed by the side chats it did not name, or ``None`` when a
    selected conversation is not the owner's or is deleted.

    A Fork holds its source while it inserts a side chat, and the statement that waited for
    that source returns only rows its own snapshot had. So the side chats are read again under
    the locks, and when one is missing everything is given back to a savepoint and locked again
    in one statement, which keeps id order. ``FOR NO KEY UPDATE``, because the Fork's foreign
    key check must not wait for a main conversation held here.
    """
    while True:
        savepoint = conn.transaction()
        await savepoint.start()
        rows = await conn.fetch(
            "SELECT id FROM agent_threads "
            "WHERE user_id = $2 AND deleted_at IS NULL "
            "AND (id = ANY($1::text[]) OR side_chat_of = ANY($1::text[])) "
            "ORDER BY id FOR NO KEY UPDATE",
            thread_ids,
            user_id,
        )
        locked = {str(row["id"]) for row in rows}
        if not locked.issuperset(thread_ids):
            await savepoint.commit()
            return None
        current = await conn.fetch(
            "SELECT id FROM agent_threads "
            "WHERE user_id = $2 AND deleted_at IS NULL "
            "AND side_chat_of = ANY($1::text[])",
            thread_ids,
            user_id,
        )
        if locked.issuperset(str(row["id"]) for row in current):
            await savepoint.commit()
            selected = set(thread_ids)
            return [*thread_ids, *(str(row["id"]) for row in rows if row["id"] not in selected)]
        await savepoint.rollback()


async def _set_archived(
    conn: asyncpg.Connection, thread_ids: list[str], user_id: str, *, archived: bool
) -> dict[str, dict[str, Any]]:
    """Archive or restore locked conversations; each one's new state by id.

    Automatic rounds do not belong in an archived conversation: its goal is paused for the
    owner to resume. Waiting messages stay waiting, and stay stopped after a restore.
    """
    updated = await conn.fetch(
        """
        UPDATE agent_threads
        SET archived_at = CASE WHEN $3 THEN COALESCE(archived_at, NOW()) ELSE NULL END
        WHERE id = ANY($1::text[]) AND user_id = $2
        RETURNING id AS thread_id, archived_at
        """,
        thread_ids,
        user_id,
        archived,
    )
    if archived:
        await conn.execute(
            PAUSE_GOALS_SQL,
            thread_ids,
            "archived",
            "the conversation was archived; resume the goal to continue it",
        )
        await conn.execute(CANCEL_QUEUED_GOAL_ROUNDS_SQL, thread_ids)
        await conn.execute(PAUSE_QUEUE_SQL, thread_ids, QUEUE_PAUSED_ARCHIVED)
    return {str(row["thread_id"]): dict(row) for row in updated}


class PostgresConversationCommands(ConversationCommands):
    """Submissions, follow-ups, and the thread metadata a person edits."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    @override
    async def merge_read_receipts(
        self, *, user_id: str, receipts: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        if len(receipts) > READ_RECEIPT_BATCH_SIZE:
            raise ValueError(
                f"At most {READ_RECEIPT_BATCH_SIZE} read receipts may be merged at once"
            )
        async with self._pool.acquire() as conn, conn.transaction():
            # Revisions are allocated under the owner's lock: a sequence alone can commit out
            # of order, and a client that polled past the late one would lose it.
            await conn.execute(
                "SELECT pg_advisory_xact_lock(hashtext('agent_read_receipts'), hashtext($1))",
                user_id,
            )
            return await merge_read_receipts(conn, user_id=user_id, receipts=receipts)

    @override
    async def create_job(
        self,
        *,
        user_id: str,
        repo: str | None,
        project_id: str | None = None,
        thread_repositories: list[dict[str, Any]] | None = None,
        task_prompt: str,
        runtime: str,
        model: str,
        model_connection_id: str | None = None,
        execution_profile: str | None = None,
        reasoning_effort: str | None = None,
        base_sha: str | None = None,
        environment_selection: dict[str, Any],
        plugins: list[dict[str, Any]] | None = None,
        metadata: dict[str, Any] | None = None,
        mcp_bindings: list[dict[str, Any]] | None = None,
        skills: list[dict[str, Any]] | None = None,
        attachments: list[dict[str, Any]] | None = None,
        goal: GoalInput | None = None,
        client_request_id: str | None = None,
        client_request_fingerprint: str | None = None,
        ssh_server_ids: list[str] | None = None,
        max_queued_turns_per_user: int = 0,
    ) -> JobRow:
        check_client_request(client_request_id, client_request_fingerprint)
        if execution_profile is None:
            execution_profile = default_execution_profile().value
        if client_request_id is not None:
            replayed = await self.replayed_submission(
                user_id=user_id,
                client_request_id=client_request_id,
                fingerprint=client_request_fingerprint,
            )
            if replayed is not None:
                return replayed
        job_id = new_job_id()
        thread_id = new_thread_id()
        # Person-authored messages so far: a goal is one, a plain task is not. The first turn
        # stamps it, and the goal's completion check compares against it.
        user_input_seq = 1 if goal is not None else 0
        try:
            async with self._pool.acquire() as conn, conn.transaction():
                binding_id = await bind_environment(
                    conn, user_id, repo, environment_selection, project_id=project_id
                )
                await conn.execute(
                    """
                    INSERT INTO agent_threads
                        (id, user_id, repo, project_id, title, title_source,
                         execution_profile,
                         goal_id, goal_objective, goal_state, goal_max_rounds,
                         goal_revision, goal_created_at, goal_updated_at,
                         user_input_seq, plugins, environment_binding_id)
                    VALUES ($1, $2, $3, $12, $4, 'fallback', $5,
                            CASE WHEN $6::text IS NULL THEN NULL ELSE $8 END,
                            $6, CASE WHEN $6::text IS NULL THEN NULL ELSE 'active' END,
                            $7,
                            CASE WHEN $6::text IS NULL THEN 0 ELSE 1 END,
                            CASE WHEN $6::text IS NULL THEN NULL ELSE NOW() END,
                            CASE WHEN $6::text IS NULL THEN NULL ELSE NOW() END,
                            -- As the first turn below stamps itself.
                            $9, $10::jsonb, $11)
                    """,
                    thread_id,
                    user_id,
                    repo,
                    fallback_title(task_prompt),
                    execution_profile,
                    goal.objective if goal is not None else None,
                    goal.max_rounds if goal is not None else None,
                    new_goal_id(),
                    user_input_seq,
                    json.dumps(plugins or []),
                    binding_id,
                    project_id,
                )
                if thread_repositories:
                    await conn.executemany(
                        """
                        INSERT INTO agent_thread_repositories
                            (thread_id, user_id, repo, mount_path, base_sha, ordinal)
                        VALUES ($1, $2, $3, $4, $5, $6)
                        """,
                        [
                            (
                                thread_id,
                                user_id,
                                item["repo"],
                                item["mount_path"],
                                item.get("base_sha"),
                                int(item.get("ordinal", idx)),
                            )
                            for idx, item in enumerate(thread_repositories)
                        ],
                    )
                await write_mcp_bindings(conn, thread_id=thread_id, bindings=mcp_bindings)
                if ssh_server_ids:
                    await enable_ssh_servers(
                        conn, user_id=user_id, thread_id=thread_id, server_ids=ssh_server_ids
                    )
                await require_queue_room(conn, user_id=user_id, limit=max_queued_turns_per_user)
                await conn.execute(
                    """
                    INSERT INTO agent_jobs
                        (id, thread_id, turn_no, user_id, base_sha, task_prompt,
                         runtime, model, reasoning_effort, metadata,
                         client_request_id, client_request_fingerprint, skills,
                         attachments, input_seq_at_create, model_connection_id)
                    VALUES ($1, $2, 1, $3, $4, $5, $6, $7, $8, $9::jsonb, $10, $11, $12::jsonb,
                            $13::jsonb, $14, $15)
                    """,
                    job_id,
                    thread_id,
                    user_id,
                    base_sha,
                    task_prompt,
                    runtime,
                    model,
                    reasoning_effort,
                    json.dumps(metadata) if metadata is not None else None,
                    client_request_id,
                    client_request_fingerprint,
                    # An empty selection has no earlier instructions to clear.
                    json.dumps(skills) if skills else None,
                    json.dumps(attachments) if attachments else None,
                    user_input_seq,
                    model_connection_id,
                )
                await claim_attachments(
                    conn,
                    user_id=user_id,
                    job_id=job_id,
                    thread_id=thread_id,
                    attachments=attachments,
                )
                row = await conn.fetchrow(f"{JOB_SELECT} WHERE j.id = $1", job_id)
                await conn.execute(
                    """
                    INSERT INTO agent_thread_messages (thread_id, job_id, role, content)
                    VALUES ($1, $2, 'user', $3)
                    """,
                    thread_id,
                    job_id,
                    task_prompt,
                )
                if goal is not None:
                    # The first turn does the work; this obligation queues the round after it.
                    await arm_goal_wakeup(
                        conn,
                        thread_id=thread_id,
                        trigger="owner",
                        trigger_ref="set:1",
                    )
        except (QueuedTurnLimitReached, asyncpg.UniqueViolationError):
            # Another send of the same submission may have won: this one reads its turn.
            if client_request_id is None:
                raise
            replayed = await self.replayed_submission(
                user_id=user_id,
                client_request_id=client_request_id,
                fingerprint=client_request_fingerprint,
            )
            if replayed is None:
                raise
            return replayed
        result = job_row_to_dict(row)
        result["title"] = fallback_title(task_prompt)
        result["title_source"] = "fallback"
        return result

    @override
    async def replayed_submission(
        self, *, user_id: str, client_request_id: str, fingerprint: str | None
    ) -> JobRow | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT id, client_request_fingerprint FROM agent_jobs "
                "WHERE user_id = $1 AND client_request_id = $2",
                user_id,
                client_request_id,
            )
            if row is None:
                return None
            if row["client_request_fingerprint"] != fingerprint:
                raise ClientRequestConflict
            return await read_job(conn, str(row["id"]))

    @override
    async def set_sessions_archived(
        self, *, thread_ids: list[str], user_id: str, archived: bool
    ) -> dict[str, Any]:
        async with self._pool.acquire() as conn, conn.transaction():
            locked = await _lock_with_side_chats(conn, thread_ids, user_id)
            if locked is None:
                raise SelectedSessionsNotFound
            updated = await _set_archived(conn, locked, user_id, archived=archived)
        return {"sessions": [updated[thread_id] for thread_id in dict.fromkeys(thread_ids)]}

    @override
    async def delete_sessions(self, *, thread_ids: list[str], user_id: str) -> dict[str, Any]:
        selection = thread_ids
        async with self._pool.acquire() as conn, conn.transaction():
            locked = await _lock_with_side_chats(conn, thread_ids, user_id)
            if locked is None:
                raise SelectedSessionsNotFound
            thread_ids = locked
            if await conn.fetchval(
                f"""
                SELECT EXISTS (
                    SELECT 1 FROM unnest($1::text[]) AS t(session_id) WHERE {SESSION_FORKING_SQL}
                )
                """,
                thread_ids,
            ):
                raise SelectedSessionForking
            await conn.execute(
                "UPDATE agent_threads SET deleted_at = NOW() "
                "WHERE id = ANY($1::text[]) AND user_id = $2",
                thread_ids,
                user_id,
            )
            # Claims read the tombstone only for an automatic round, so any other queued turn
            # is cancelled here. A running one stops through its worker's fenced transition.
            await conn.execute(
                "UPDATE agent_jobs SET state = 'cancelled', cancel_requested = TRUE, "
                "terminal_resume_pending = TRUE, updated_at = NOW() "
                "WHERE thread_id = ANY($1::text[]) AND state = 'queued'",
                thread_ids,
            )
            await conn.execute(
                "UPDATE agent_jobs SET cancel_requested = TRUE, updated_at = NOW() "
                "WHERE thread_id = ANY($1::text[]) AND state = 'running'",
                thread_ids,
            )
            await conn.execute(
                PAUSE_GOALS_SQL, thread_ids, "cancelled", "the conversation was deleted"
            )
            # Memberships in thread order first, as a heartbeat extending several takes them:
            # the update's plan picks its own order.
            await lock_memberships(conn, thread_ids)
            released = await conn.fetch(
                RELEASE_THREADS_RESIDENCIES_SQL,
                thread_ids,
            )
            # The owner's content, not an audit row like the job rows the soft delete keeps,
            # and the foreign key's cascade never fires while those survive.
            await conn.execute(
                "DELETE FROM agent_job_attachments WHERE thread_id = ANY($1::text[]) "
                "AND user_id = $2",
                thread_ids,
                user_id,
            )
            # So are messages never sent, and the uploads they hold, staged without a thread.
            await conn.execute(
                """
                DELETE FROM agent_job_attachments
                WHERE user_id = $2 AND pending_message_id IN (
                    SELECT id FROM agent_pending_messages WHERE thread_id = ANY($1::text[])
                )
                """,
                thread_ids,
                user_id,
            )
            await conn.execute(
                "DELETE FROM agent_pending_messages WHERE thread_id = ANY($1::text[])",
                thread_ids,
            )
            # And the keys of those taken or deleted before: each has a hash of the message's text.
            await conn.execute(
                "DELETE FROM agent_spent_message_keys WHERE thread_id = ANY($1::text[])",
                thread_ids,
            )
        return {
            "thread_ids": selection,
            "released_residencies": [dict(row) for row in released],
        }

    @override
    async def set_thread_archived(
        self, *, job_id: str, user_id: str, archived: bool
    ) -> dict[str, Any] | None:
        async with self._pool.acquire() as conn, conn.transaction():
            thread_id = await conn.fetchval(
                "SELECT thread_id FROM agent_jobs WHERE id = $1 AND user_id = $2",
                job_id,
                user_id,
            )
            if thread_id is None:
                return None
            thread_ids = await _lock_with_side_chats(conn, [thread_id], user_id)
            if thread_ids is None:
                return None
            updated = await _set_archived(conn, thread_ids, user_id, archived=archived)
            return updated[thread_id]

    @override
    async def set_thread_title(
        self, *, job_id: str, user_id: str, title: str
    ) -> dict[str, Any] | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                UPDATE agent_threads t
                SET title = $3, title_source = 'manual'
                WHERE t.user_id = $2
                  AND t.deleted_at IS NULL
                  AND EXISTS (
                      SELECT 1 FROM agent_jobs j
                      WHERE j.id = $1 AND j.thread_id = t.id AND j.user_id = $2
                  )
                RETURNING t.id AS thread_id, t.title
                """,
                job_id,
                user_id,
                title,
            )
        return dict(row) if row is not None else None

    @override
    async def adopt_agent_title(
        self, *, job_id: str, attempt_id: int, lease_generation: int, title: str
    ) -> bool:
        async with self._pool.acquire() as conn:
            adopted = await conn.fetchval(
                f"""
                UPDATE agent_threads t
                SET title = $4, title_source = 'generated'
                FROM agent_jobs j
                JOIN agent_attempts a ON a.id = j.current_attempt_id
                WHERE j.id = $1 AND j.thread_id = t.id AND j.state = 'running'
                  AND {leased_attempt_sql("$2", "$3")}
                  AND {LIVE_ATTEMPT_HOST}
                  AND t.title_source IN ('fallback', 'generated') AND t.deleted_at IS NULL
                RETURNING TRUE
                """,
                job_id,
                attempt_id,
                lease_generation,
                title,
            )
        return bool(adopted)

    @override
    async def set_thread_pinned(
        self, *, job_id: str, user_id: str, pinned: bool
    ) -> dict[str, Any] | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                UPDATE agent_threads t
                SET pinned_at = CASE
                    WHEN $3 THEN COALESCE(t.pinned_at, NOW())
                    ELSE NULL
                END
                WHERE t.user_id = $2
                  AND t.deleted_at IS NULL
                  AND EXISTS (
                      SELECT 1
                      FROM agent_jobs j
                      WHERE j.id = $1
                        AND j.thread_id = t.id
                        AND j.user_id = $2
                  )
                RETURNING t.id AS thread_id, t.pinned_at
                """,
                job_id,
                user_id,
                pinned,
            )
        if row is None:
            return None
        return {"thread_id": row["thread_id"], "pinned_at": row["pinned_at"]}

    @override
    async def create_goal_round(
        self,
        *,
        conn: Any,
        thread_id: str,
        goal_id: str,
        revision: int,
        round_number: int,
        prompt: str,
        client_request_id: str,
        client_request_fingerprint: str,
        wakeup_id: str | None = None,
        max_queued_turns_per_user: int = 0,
    ) -> JobRow | None:
        existing = await conn.fetchval(
            """
            SELECT j.id FROM agent_jobs j
            JOIN agent_threads t ON t.id = j.thread_id
            WHERE t.id = $1 AND j.client_request_id = $2
            """,
            thread_id,
            client_request_id,
        )
        if existing is not None:
            await _wakeup_processed(conn, wakeup_id)
            # A replayed wakeup finds the round it already produced.
            return None
        parent = await conn.fetchrow(
            f"{JOB_SELECT} WHERE j.thread_id = $1 ORDER BY j.turn_no DESC LIMIT 1 FOR NO KEY UPDATE OF j",
            thread_id,
        )
        job_id = new_job_id()
        await require_queue_room(conn, user_id=parent["user_id"], limit=max_queued_turns_per_user)
        await conn.execute(
            """
            INSERT INTO agent_jobs
                (id, thread_id, parent_job_id, turn_no, user_id, base_sha,
                 task_prompt, runtime, model, reasoning_effort, state, metadata,
                 client_request_id, client_request_fingerprint, skills,
                 turn_source, goal_round, goal_round_kind, goal_revision, goal_id,
                 model_connection_id, input_seq_at_create)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12::jsonb,
                    $13, $14, $15::jsonb, 'goal', $16, 'work', $17, $18, $19,
                    -- As this round was created: zero would refuse every completion.
                    (SELECT user_input_seq FROM agent_threads WHERE id = $2))
            """,
            job_id,
            thread_id,
            parent["id"],
            parent["turn_no"] + 1,
            parent["user_id"],
            parent["base_sha"],
            prompt,
            parent["runtime"],
            parent["model"],
            parent["reasoning_effort"],
            QUEUED,
            json.dumps(load_json(parent["metadata"]) or {}),
            client_request_id,
            client_request_fingerprint,
            parent["skills"],
            round_number,
            revision,
            goal_id,
            parent["model_connection_id"],
        )
        await conn.execute(
            """
            INSERT INTO agent_thread_messages (thread_id, job_id, role, content)
            VALUES ($1, $2, 'user', $3)
            """,
            thread_id,
            job_id,
            prompt,
        )
        await conn.execute("UPDATE agent_threads SET updated_at = NOW() WHERE id = $1", thread_id)
        # The obligation and the turn it produced, one commit.
        await _wakeup_processed(conn, wakeup_id)
        row = await conn.fetchrow(f"{JOB_SELECT} WHERE j.id = $1", job_id)
        return job_row_to_dict(row)


async def _wakeup_processed(conn: Any, wakeup_id: str | None) -> None:
    """Close the wakeup a round answers, if one asked for it."""
    if wakeup_id is None:
        return
    await conn.execute(
        "UPDATE agent_goal_wakeups SET state = 'processed', lease_owner = NULL, "
        "lease_expires_at = NULL, updated_at = NOW() WHERE id = $1",
        wakeup_id,
    )


async def insert_follow_up(
    conn: Any,
    *,
    parent_job_id: str,
    user_id: str,
    prompt: str,
    model: str | None = None,
    model_connection_id: str | None = None,
    reasoning_effort: str | None = None,
    reset_reasoning_effort: bool = False,
    skills: list[dict[str, Any]] | None = None,
    attachments: list[dict[str, Any]] | None = None,
    yield_to_queued: bool = False,
    client_request_id: str | None = None,
    client_request_fingerprint: str | None = None,
    pending_message_id: str | None = None,
    max_queued_turns_per_user: int = 0,
) -> JobRow | None:
    """Append a person's follow-up inside the caller's transaction.

    Follow-ups are ``queued`` until all earlier turns have finished. The thread row is locked
    before the latest turn is selected, so concurrent submissions form one linear chain, and a
    request made from an old turn appends to the current tip.

    ``yield_to_queued`` raises ``TurnAlreadyWaiting`` while another turn is queued or running.
    Omitting ``model`` inherits the parent's model *and* its connection; omitting
    ``reasoning_effort`` keeps the parent's, and ``reset_reasoning_effort`` clears it to Auto.
    The caller checks for a replay of ``client_request_id`` first. ``pending_message_id`` names
    the waiting message this turn is sent from, whose pinned uploads it may claim.

    ``None`` for a conversation the owner does not have. Raises, having written nothing,
    ``SessionArchived``, ``SandboxContextLost`` or ``QueuedTurnLimitReached``.
    """
    job_id = new_job_id()
    requested = await conn.fetchrow(
        "SELECT thread_id FROM agent_jobs WHERE id = $1 AND user_id = $2",
        parent_job_id,
        user_id,
    )
    if requested is None:
        return None
    thread = await conn.fetchrow(
        "SELECT id, title, title_source, pinned_at, archived_at, goal_id FROM agent_threads "
        "WHERE id = $1 AND user_id = $2 AND deleted_at IS NULL FOR NO KEY UPDATE",
        requested["thread_id"],
        user_id,
    )
    if thread is None:
        return None
    if thread["archived_at"] is not None:
        raise SessionArchived
    thread_id = thread["id"]
    if yield_to_queued:
        # Under the conversation's lock, the only place the answer cannot go stale.
        waiting = await conn.fetchval(
            """
            SELECT EXISTS (
                SELECT 1 FROM agent_jobs pending
                WHERE pending.thread_id = $1
                  AND pending.state IN ('queued', 'running')
            )
            """,
            thread_id,
        )
        if waiting:
            raise TurnAlreadyWaiting
    parent = await conn.fetchrow(
        f"{JOB_SELECT} WHERE j.thread_id = $1 ORDER BY j.turn_no DESC LIMIT 1 FOR NO KEY UPDATE OF j",
        thread_id,
    )
    # The route's own check is advisory: an activation can become indeterminate while its
    # awaits run. Locked here, a LOST writer either sees this turn and fails it, or is seen.
    # Membership before sandbox, as every lifecycle writer takes them.
    await conn.fetchval(
        """
        SELECT thread_id
        FROM agent_thread_sandbox_memberships
        WHERE thread_id = $1
        FOR UPDATE
        """,
        thread_id,
    )
    sandbox = await conn.fetchrow(
        """
        SELECT g.state, m.context_status
        FROM agent_thread_sandbox_memberships m
        JOIN agent_sandboxes g ON g.id = m.sandbox_id
        WHERE m.thread_id = $1
        FOR UPDATE OF g
        """,
        thread_id,
    )
    if sandbox is not None and (sandbox["context_status"] == "lost" or sandbox["state"] == "lost"):
        raise SandboxContextLost
    if sandbox is None and parent["state"] == SUCCEEDED:
        # A successful turn settles inside its group, so without one there is no context left.
        raise SandboxContextLost
    turn_no = parent["turn_no"] + 1
    connection_id = model_connection_id if model else parent["model_connection_id"]
    # The caller checked the level against the connection's declared ones (``require_usable``).
    effort = None if reset_reasoning_effort else (reasoning_effort or parent["reasoning_effort"])
    previous_skills = load_json(parent["skills"]) if parent["skills"] is not None else None
    selected_skills = previous_skills if skills is None else skills
    if selected_skills == [] and previous_skills is None:
        selected_skills = None
    await require_queue_room(conn, user_id=user_id, limit=max_queued_turns_per_user)
    await conn.execute(
        """
        INSERT INTO agent_jobs
            (id, thread_id, parent_job_id, turn_no, user_id, base_sha,
             task_prompt, runtime, model, reasoning_effort, state, metadata,
             client_request_id, client_request_fingerprint, skills, attachments,
             turn_source, goal_id, input_seq_at_create, model_connection_id)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12::jsonb, $13, $14,
                $15::jsonb, $16::jsonb, 'human', $17, $18, $19)
        """,
        job_id,
        thread_id,
        parent["id"],
        turn_no,
        user_id,
        parent["base_sha"],
        prompt,
        parent["runtime"],
        model or parent["model"],
        effort,
        QUEUED,
        json.dumps(load_json(parent["metadata"])) if parent["metadata"] is not None else None,
        client_request_id,
        client_request_fingerprint,
        json.dumps(selected_skills) if selected_skills is not None else None,
        # Not inherited: only what this turn added.
        json.dumps(attachments) if attachments else None,
        thread["goal_id"],
        # Stamped below, once the thread's counter has moved.
        0,
        connection_id,
    )
    await claim_attachments(
        conn,
        user_id=user_id,
        job_id=job_id,
        thread_id=thread_id,
        attachments=attachments,
        pending_message_id=pending_message_id,
    )
    row = await conn.fetchrow(f"{JOB_SELECT} WHERE j.id = $1", job_id)
    await conn.execute(
        """
        INSERT INTO agent_thread_messages (thread_id, job_id, role, content)
        VALUES ($1, $2, 'user', $3)
        """,
        thread_id,
        job_id,
        prompt,
    )
    # In the turn's own commit: a completion claim is honored only while this counter still
    # equals the one its turn was created at.
    stamped = await conn.fetchval(
        """
        UPDATE agent_threads
        SET user_input_seq = user_input_seq + 1, updated_at = NOW()
        WHERE id = $1
        RETURNING user_input_seq
        """,
        thread_id,
    )
    await conn.execute(
        "UPDATE agent_jobs SET input_seq_at_create = $2 WHERE id = $1",
        job_id,
        stamped,
    )
    # An active goal has to be looked at again; its one obligation may already be consumed.
    await arm_goal_wakeup(
        conn,
        thread_id=thread_id,
        trigger="finish",
        trigger_ref=f"input:{stamped}",
    )
    result = job_row_to_dict(row)
    result["title"] = thread["title"]
    result["title_source"] = thread["title_source"]
    result["pinned_at"] = thread["pinned_at"]
    return result
