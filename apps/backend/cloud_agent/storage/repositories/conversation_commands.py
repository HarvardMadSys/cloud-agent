"""Postgres implementation of the conversation write port.

Lifted verbatim from the single storage class this package replaced: the
statements, their bound parameters and their transaction ownership are what
they were, and only the class holding them changed.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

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
from cloud_agent.storage._sql.attachments import claim_attachments
from cloud_agent.storage._sql.fences import leased_attempt_sql
from cloud_agent.storage._sql.goals import (
    CANCEL_QUEUED_GOAL_ROUNDS_SQL,
    PAUSE_GOALS_SQL,
    arm_goal_wakeup,
)
from cloud_agent.storage._sql.hosts import LIVE_ATTEMPT_HOST
from cloud_agent.storage._sql.jobs import JOB_SELECT, SESSION_DELETE_BLOCK_SQL, read_job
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
    from cloud_agent.schemas.goals import GoalInput

#: The refusal for each reason ``SESSION_DELETE_BLOCK_SQL`` can give.
_DELETE_BLOCKS = {"fork_in_progress": SelectedSessionForking}


async def _lock_with_side_chats(
    conn: asyncpg.Connection, thread_ids: list[str], user_id: str
) -> list[str] | None:
    """Lock the owner's selected conversations and their side chats, in id order.

    Returns the selection followed by the side chats it did not name, or
    ``None`` when a selected conversation is not the owner's or is deleted. A
    side chat (``agent_threads.side_chat_of``) is in no list the owner sees, so
    what is done to its conversation is done to it as well.

    A Fork that makes a side chat holds its source (the conversation or one of
    its side chats) while it inserts the child. A locking statement that waits
    for that source resumes once the Fork commits, but it returns only rows its
    own snapshot had, so the new side chat is not among them. So the side
    chats are read again once the locks are held, by a new statement that sees
    the Fork's commit. Every Fork that starts later waits for these locks and
    then finds its source archived or deleted. When the second read finds a
    side chat that is not locked, the locks are given back to a savepoint and
    taken again, the new side chat with them, in one statement in id order, so
    the storage lock order holds however its id sorts.

    The rows are taken ``FOR NO KEY UPDATE``, the lock an archive or a delete
    needs for what it writes. The Fork the statement waits for inserts its
    child with a foreign key to the main conversation, which may already be
    held here, and that key-share lock must not wait for this one.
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


class PostgresConversationCommands:
    """Submissions, follow-ups, and the thread metadata a person edits."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    async def merge_read_receipts(
        self, *, user_id: str, receipts: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Advance the owner's read progress without modifying chat activity."""
        if len(receipts) > READ_RECEIPT_BATCH_SIZE:
            raise ValueError(
                f"At most {READ_RECEIPT_BATCH_SIZE} read receipts may be merged at once"
            )
        async with self._pool.acquire() as conn, conn.transaction():
            # Allocate revisions only after acquiring the owner's transaction lock.
            # A sequence alone can commit out of order and lose a late commit when
            # a polling client has already advanced past its revision.
            await conn.execute(
                "SELECT pg_advisory_xact_lock(hashtext('agent_read_receipts'), hashtext($1))",
                user_id,
            )
            return await merge_read_receipts(conn, user_id=user_id, receipts=receipts)

    async def create_job(
        self,
        *,
        user_id: str,
        repo: str | None,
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
    ) -> dict[str, Any]:
        """Create a queued job and return it.

        A null ``repo`` creates a temporary workspace: a conversation whose
        sandbox starts empty and whose turns are never published.

        ``environment_selection`` chooses the environment the conversation is
        bound to (:func:`bind_environment`), and its setup script; the binding
        is frozen in this transaction, so every conversation created has one.

        ``ssh_server_ids`` are enabled for the new chat in this transaction,
        so its first claim already carries them; any that is not the owner's
        ready server raises ``SshServerUnavailable`` and nothing is created.

        ``goal`` sets the conversation's completion condition in the same
        transaction that creates it, so the first turn is already working
        toward it rather than learning about it one turn later.

        Callers that do not name a profile still go through the deployment's
        server-owned default.  This matters for internal producers that call
        the store directly: bypassing the HTTP route must not silently turn a
        secure deployment's jobs into ``trusted-v1`` work.

        ``client_request_id`` is the caller's key for this one submission,
        unique per owner, with ``client_request_fingerprint`` describing what
        was submitted under it. A resend with the same pair returns the job
        the first send created; the same key with a different fingerprint
        raises ``ClientRequestConflict`` instead of returning someone
        else's task. Both or neither.

        ``max_queued_turns_per_user`` is how many turns the owner may have
        queued, 0 for no limit. At the limit this raises
        ``QueuedTurnLimitReached`` and creates nothing.
        """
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
        # How many person-authored messages this conversation has accepted. The
        # first one is the task itself, so a conversation created with a goal
        # starts at one and one created with a plain task starts at zero; the
        # first turn stamps whatever this is, and the goal's completion check
        # compares against it.
        user_input_seq = 1 if goal is not None else 0
        try:
            async with self._pool.acquire() as conn, conn.transaction():
                binding_id, setup_script = await bind_environment(
                    conn, user_id, repo, environment_selection
                )
                # What every turn of this conversation shares is written once,
                # here, on the thread; the turns below carry only their own.
                await conn.execute(
                    """
                    INSERT INTO agent_threads
                        (id, user_id, repo, title, title_source,
                         setup_script, execution_profile,
                         goal_id, goal_objective, goal_state, goal_max_rounds,
                         goal_revision, goal_created_at, goal_updated_at,
                         user_input_seq, plugins, environment_binding_id)
                    VALUES ($1, $2, $3, $4, 'fallback', $5, $6,
                            CASE WHEN $7::text IS NULL THEN NULL ELSE $9 END,
                            $7, CASE WHEN $7::text IS NULL THEN NULL ELSE 'active' END,
                            $8,
                            CASE WHEN $7::text IS NULL THEN 0 ELSE 1 END,
                            CASE WHEN $7::text IS NULL THEN NULL ELSE NOW() END,
                            CASE WHEN $7::text IS NULL THEN NULL ELSE NOW() END,
                            -- The same counter the first turn below stamps
                            -- itself with: a thread that says one while its own
                            -- first turn says zero makes that turn look older
                            -- than the message that created it.
                            $10, $11::jsonb, $12)
                    """,
                    thread_id,
                    user_id,
                    repo,
                    fallback_title(task_prompt),
                    setup_script,
                    execution_profile,
                    goal.objective if goal is not None else None,
                    goal.max_rounds if goal is not None else None,
                    new_goal_id(),
                    user_input_seq,
                    json.dumps(plugins or []),
                    binding_id,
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
                    # No earlier skill instructions exist in a new conversation.
                    # An empty selection needs no clearing context in its prompt.
                    json.dumps(skills) if skills else None,
                    json.dumps(attachments) if attachments else None,
                    # The conversation's counter as this first turn saw it. Zero
                    # here while the thread says one would make the very first
                    # turn look older than its own message: a completion it
                    # reported would be refused as "the owner has spoken since",
                    # and no goal on a fresh conversation could ever complete.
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
                    # A conversation created with a goal already owes a
                    # decision, and it is recorded in the transaction that
                    # created it: the first turn does the work, and this
                    # obligation is what queues the round after it. Without it
                    # the goal would wait for a finish that owes it nothing,
                    # and the only repair would be the recovery sweep.
                    await arm_goal_wakeup(
                        conn,
                        thread_id=thread_id,
                        trigger="owner",
                        trigger_ref="set:1",
                    )
        except QueuedTurnLimitReached:
            # The first send of this key may have taken the last place while
            # this one waited for it: a resend still finds its turn.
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
        except asyncpg.UniqueViolationError as exc:
            # Two sends of one submission racing: the loser reads the winner.
            if exc.constraint_name != "uq_agent_jobs_client_request":
                raise
            # The violated constraint is on client_request_id, so the winner has one.
            assert client_request_id is not None
            replayed = await self.replayed_submission(
                user_id=user_id,
                client_request_id=client_request_id,
                fingerprint=client_request_fingerprint,
            )
            assert replayed is not None
            return replayed
        result = job_row_to_dict(row)
        result["title"] = fallback_title(task_prompt)
        result["title_source"] = "fallback"
        return result

    async def replayed_submission(
        self, *, user_id: str, client_request_id: str, fingerprint: str | None
    ) -> dict[str, Any] | None:
        """The job an owner's key already made, or ``None`` for a new key.

        Raises ``ClientRequestConflict`` when the key named another submission.

        Public because the routes ask it *before* their checks that can change
        between two sends of one submission — model resolution, repo
        entitlement, tool-server connections, whether the session is still
        open. A resend must reach the job the first send made whatever has
        happened since; only a key that has never been used runs those checks.
        :meth:`create_job` still asks it itself, and the message queue asks
        its own under the conversation's lock, so a race that slips past the
        route is still resolved by the unique index rather than by a second
        task.
        """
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
        async with self._pool.acquire() as conn:
            return await read_job(conn, str(row["id"]))

    async def set_sessions_archived(
        self, *, thread_ids: list[str], user_id: str, archived: bool
    ) -> dict[str, Any]:
        """Set every owned selected thread's archive state, or change none.

        A selected conversation's side chats are archived or restored with it.
        The sessions returned are the selection's, as the owner chose them.

        Raises ``SelectedSessionsNotFound`` when one of them is not the owner's.
        """
        selection = set(thread_ids)
        async with self._pool.acquire() as conn, conn.transaction():
            locked = await _lock_with_side_chats(conn, thread_ids, user_id)
            if locked is None:
                raise SelectedSessionsNotFound
            thread_ids = locked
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
                # The same statement the reaper uses for the same reason: an
                # archived conversation is not one automatic rounds belong in,
                # and the owner keeps the goal to resume when it comes back.
                await conn.execute(
                    PAUSE_GOALS_SQL,
                    thread_ids,
                    "archived",
                    "the conversation was archived; resume the goal to continue it",
                )
                await conn.execute(CANCEL_QUEUED_GOAL_ROUNDS_SQL, thread_ids)
                # Messages the owner left waiting stay waiting, and stay
                # stopped after a restore: continuing is their call.
                await conn.execute(PAUSE_QUEUE_SQL, thread_ids, QUEUE_PAUSED_ARCHIVED)
        return {"sessions": [dict(row) for row in updated if row["thread_id"] in selection]}

    async def delete_sessions(self, *, thread_ids: list[str], user_id: str) -> dict[str, Any]:
        """Irreversibly hide chats from their owner while retaining audit rows.

        A chat need not be archived or idle. The thread lock serializes owner
        deletion against follow-up insertion, native-fork preparation and
        archive changes, so the same commit can end everything the chat would
        otherwise keep doing: queued turns are cancelled, a running turn is
        asked to stop, an active goal is paused, and the chat's residency is
        released. The caller asks each returned residency's host to close
        that member's process; a missed request is repeated by the host's next
        residency heartbeat, which now finds it lost.

        The job, residency and sandbox ledgers are kept. A fork's shared
        workspace is never removed here; the sandbox deletion worker removes a
        stopped sandbox once every chat in it is deleted.

        Files the owner uploaded are the exception: those rows are deleted
        rather than hidden, because they are the owner's content rather than an
        audit trail, and nothing else would ever remove them.

        A selected conversation's side chats are deleted with it, since no list
        shows them; their residencies are among those released. The
        ``thread_ids`` returned are the selection, as the owner chose it.

        Raises ``SelectedSessionsNotFound``, or ``SelectedSessionForking`` while
        a Fork of a selected chat is being made. Nothing is deleted then.
        """
        selection = thread_ids
        async with self._pool.acquire() as conn, conn.transaction():
            locked = await _lock_with_side_chats(conn, thread_ids, user_id)
            if locked is None:
                raise SelectedSessionsNotFound
            thread_ids = locked
            blocked = await conn.fetchrow(
                f"""
                WITH selected AS (
                    SELECT id AS session_id, archived_at FROM agent_threads
                    WHERE id = ANY($1::text[]) AND user_id = $2
                ), checked AS (
                    SELECT t.session_id, {SESSION_DELETE_BLOCK_SQL} AS reason
                    FROM selected t
                )
                SELECT reason FROM checked WHERE reason IS NOT NULL ORDER BY session_id LIMIT 1
                """,
                thread_ids,
                user_id,
            )
            if blocked is not None:
                raise _DELETE_BLOCKS[blocked["reason"]]
            await conn.execute(
                "UPDATE agent_threads SET deleted_at = NOW() "
                "WHERE id = ANY($1::text[]) AND user_id = $2",
                thread_ids,
                user_id,
            )
            # Claims read the thread tombstone only for an automatic round, so
            # any other turn left queued would still run. Cancel it the way a
            # cancelled goal round is cancelled; a running turn is asked to stop
            # and reaches its terminal state through the worker's fenced
            # transition.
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
            # Thread -> membership, the order Fork preparation also takes. A
            # released generation opens nothing more: no heartbeat extends it
            # and no credential is renewed for it. The memberships are locked
            # in thread order first, as a heartbeat extending several takes
            # them: the update's plan picks its own order.
            await lock_memberships(conn, thread_ids)
            released = await conn.fetch(
                RELEASE_THREADS_RESIDENCIES_SQL,
                thread_ids,
            )
            # Uploaded bytes are removed outright, not soft-deleted with the
            # rest. A soft delete keeps the ledger — jobs, residency, sandbox
            # history — because those are audit rows. A file the owner attached
            # is their content, not an audit row, and the foreign key's cascade
            # never fires here because the job rows above deliberately survive.
            # Without this the bytes would outlive the conversation forever.
            await conn.execute(
                "DELETE FROM agent_job_attachments WHERE thread_id = ANY($1::text[]) "
                "AND user_id = $2",
                thread_ids,
                user_id,
            )
            # Messages that were never sent are the owner's content for the
            # same reason, and so are the uploads they hold — which are still
            # staged, with no thread of their own, so the delete above cannot
            # see them.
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
        return {
            "thread_ids": selection,
            "released_residencies": [dict(row) for row in released],
        }

    async def set_thread_archived(
        self, *, job_id: str, user_id: str, archived: bool
    ) -> dict[str, Any] | None:
        """Archive or restore the owned thread containing ``job_id``.

        Its side chats are archived or restored with it.
        """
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
            rows = await conn.fetch(
                """
                UPDATE agent_threads t
                SET archived_at = CASE
                    WHEN $3 THEN COALESCE(t.archived_at, NOW())
                    ELSE NULL
                END
                WHERE t.id = ANY($1::text[]) AND t.user_id = $2
                RETURNING t.id AS thread_id, t.archived_at
                """,
                thread_ids,
                user_id,
                archived,
            )
            row = next(row for row in rows if row["thread_id"] == thread_id)
            if archived:
                # An archived conversation is not one automatic rounds belong
                # in. Pausing here, rather than refusing the archive, keeps the
                # owner's action authoritative and leaves the goal resumable
                # afterwards — and it shares the transaction, so "archived" and
                # "still running itself" are never both true.
                await conn.execute(
                    PAUSE_GOALS_SQL,
                    thread_ids,
                    "archived",
                    "the conversation was archived; resume the goal to continue it",
                )
                await conn.execute(CANCEL_QUEUED_GOAL_ROUNDS_SQL, thread_ids)
                # The same for the owner's waiting messages: archived, they do
                # not send themselves, and restoring does not start them.
                await conn.execute(PAUSE_QUEUE_SQL, thread_ids, QUEUE_PAUSED_ARCHIVED)
            return {"thread_id": row["thread_id"], "archived_at": row["archived_at"]}

    async def set_thread_title(
        self, *, job_id: str, user_id: str, title: str
    ) -> dict[str, Any] | None:
        """Rename the owned conversation without changing any turn's prompt."""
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

    async def adopt_agent_title(
        self, *, job_id: str, attempt_id: int, lease_generation: int, title: str
    ) -> bool:
        """Name the conversation after its agent's own name for it; whether it was.

        Heard from the attempt holding the live lease of any of the
        conversation's turns, while the title is the one taken from the prompt
        or an earlier agent name: an owner's rename and a fork's inherited
        title are kept. A first turn's prompt starts with the platform's notes,
        so Claude Code runs a ``/rename`` only from a later turn. A rename that
        commits first is seen here, as the row is re-read once its lock is free.
        """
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

    async def set_thread_pinned(
        self, *, job_id: str, user_id: str, pinned: bool
    ) -> dict[str, Any] | None:
        """Pin or unpin the owned thread containing ``job_id``."""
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

    async def create_goal_round(
        self,
        *,
        conn: Any | None = None,
        thread_id: str,
        goal_id: str,
        revision: int,
        kind: str,
        round_number: int,
        prompt: str,
        client_request_id: str,
        client_request_fingerprint: str,
        wakeup_id: str | None = None,
        max_queued_turns_per_user: int = 0,
    ) -> dict[str, Any] | None:
        """Append one automatic round inside the caller's transaction.

        The scheduling obligation and the turn it produced commit together —
        that pair is the whole reason this appends on the caller's transaction
        rather than one of its own. ``conn`` is already holding the
        conversation's lock, taken by the controller before it read the state
        this decision was made from, so nothing can be appended between the read
        and this write.

        Returns ``None`` when this event already produced a round. That is not
        an error: a replayed wakeup is supposed to find the work it already did
        rather than starting a second turn, and the identity that makes it find
        it is the turn that triggered the decision. It also returns ``None``
        when the conversation is gone.

        ``conn`` is the caller's transaction, and the controller always passes
        one: this insert commits with the wakeup's completion. The fallback is
        for a caller that wants a round on its own, and in that case this method
        owns the transaction.

        Raises ``QueuedTurnLimitReached``, having written nothing, when the
        owner already has ``max_queued_turns_per_user`` queued turns (0: no
        limit). The caller's transaction stays usable: the controller puts the
        wakeup back in it.
        """
        if conn is not None:
            return await self._create_goal_round_on(
                conn,
                thread_id=thread_id,
                goal_id=goal_id,
                revision=revision,
                kind=kind,
                round_number=round_number,
                prompt=prompt,
                client_request_id=client_request_id,
                client_request_fingerprint=client_request_fingerprint,
                wakeup_id=wakeup_id,
                max_queued_turns_per_user=max_queued_turns_per_user,
            )
        async with self._pool.acquire() as acquired, acquired.transaction():
            # The conversation's lock, which a controller's transaction already
            # holds when it passes one: the round's insert writes the
            # conversation's activity time, and the conversation comes before
            # the turns this reads. ``NO KEY``, as for any writer that changes
            # no key of it: still exclusive of every other writer of the
            # conversation, and a foreign-key check never waits for it.
            await acquired.execute(
                "SELECT id FROM agent_threads WHERE id = $1 FOR NO KEY UPDATE", thread_id
            )
            return await self._create_goal_round_on(
                acquired,
                thread_id=thread_id,
                goal_id=goal_id,
                revision=revision,
                kind=kind,
                round_number=round_number,
                prompt=prompt,
                client_request_id=client_request_id,
                client_request_fingerprint=client_request_fingerprint,
                wakeup_id=wakeup_id,
                max_queued_turns_per_user=max_queued_turns_per_user,
            )

    async def _create_goal_round_on(
        self,
        conn: Any,
        *,
        thread_id: str,
        goal_id: str,
        revision: int,
        kind: str,
        round_number: int,
        prompt: str,
        client_request_id: str,
        client_request_fingerprint: str,
        wakeup_id: str | None,
        max_queued_turns_per_user: int,
    ) -> dict[str, Any] | None:
        """The one-transaction body of :meth:`create_goal_round`."""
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
            if wakeup_id is not None:
                await conn.execute(
                    "UPDATE agent_goal_wakeups SET state = 'processed', "
                    "lease_owner = NULL, lease_expires_at = NULL, updated_at = NOW() "
                    "WHERE id = $1",
                    wakeup_id,
                )
            return None
        parent = await conn.fetchrow(
            f"{JOB_SELECT} WHERE j.thread_id = $1 ORDER BY j.turn_no DESC LIMIT 1 FOR UPDATE OF j",
            thread_id,
        )
        if parent is None:  # Defensive: every thread is created with turn one.
            return None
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
                    $13, $14, $15::jsonb, 'goal', $16, $17, $18, $19,
                    -- A round runs where the turn before it ran: the same
                    -- model from the same source, never the Gateway's
                    -- namesake. Its claim re-checks the connection.
                    $20,
                    -- The input counter as this round was created, so that a
                    -- completion it reports can be checked against whether the
                    -- owner has spoken since. Zero here would make every round
                    -- look older than the first person's message, and rule 7
                    -- would refuse every completion the platform ever read.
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
            # The parent's, as a person's follow-up copies it. Every shared-live
            # host reports a turn's final message whole, so a round needs no
            # host of its own to read its report from.
            json.dumps(load_json(parent["metadata"]) or {}),
            client_request_id,
            client_request_fingerprint,
            parent["skills"],
            round_number,
            kind,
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
        if wakeup_id is not None:
            # The obligation and the turn it produced, one commit. A crash
            # before this cannot leave a round nobody accounted for.
            await conn.execute(
                "UPDATE agent_goal_wakeups SET state = 'processed', lease_owner = NULL, "
                "lease_expires_at = NULL, updated_at = NOW() WHERE id = $1",
                wakeup_id,
            )
        row = await conn.fetchrow(f"{JOB_SELECT} WHERE j.id = $1", job_id)
        return job_row_to_dict(row)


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
) -> dict[str, Any] | None:
    """Append a user turn inside the caller's transaction.

    How a person's turn after the first is written: on a connection the caller
    already holds, so that it commits with whatever decided to append it — the
    queue's settlement sending a waiting message, or an idle-only message. An
    automatic goal round has its own insert,
    :meth:`PostgresConversationCommands.create_goal_round`. The caller owns the
    transaction, so what it wrote before a refusal commits only if it catches
    the refusal inside that transaction.

    Every follow-up is ``queued`` until all earlier turns have finished. The
    thread row is locked before selecting the latest turn, so concurrent
    submissions form one linear chain instead of siblings that could later
    mutate the same branch at once. A request made from an old turn also
    appends to the current tip, matching chat semantics.

    ``yield_to_queued`` refuses to append while another turn of this
    conversation is already queued or running, raising
    ``TurnAlreadyWaiting``. It is asked under this transaction's thread lock,
    which is the only place the answer cannot go stale.

    ``model`` is named together with its source: with ``model`` set,
    ``model_connection_id`` is the connection it runs on, ``None`` being the
    Gateway. Omitting ``model`` inherits the parent's model *and* its source,
    so a turn never moves between sources without being told to.

    ``reasoning_effort`` overrides the inherited depth; omitting it keeps the
    parent's, as an omitted model does. ``reset_reasoning_effort`` clears it
    back to Auto — the one thing a null override cannot express, since null is
    what "inherit" already sends.

    ``client_request_id`` and ``client_request_fingerprint`` are stored on the
    turn, whose unique index resolves two sends of one key racing; the caller
    checks for a replay first.

    ``pending_message_id`` names the waiting message this turn is sent from,
    whose pinned uploads it may claim; every other turn claims only uploads no
    message holds.

    Answers ``None`` for a conversation the owner does not have. Raises, having
    written nothing, ``SessionArchived``, ``SandboxContextLost``, or
    ``QueuedTurnLimitReached`` when the owner already has
    ``max_queued_turns_per_user`` queued turns (0: no limit).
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
        "WHERE id = $1 AND user_id = $2 AND deleted_at IS NULL FOR UPDATE",
        requested["thread_id"],
        user_id,
    )
    if thread is None:
        return None
    if thread["archived_at"] is not None:
        raise SessionArchived
    thread_id = thread["id"]
    if yield_to_queued:
        # Under the lock this transaction already holds, so a message
        # that arrives after this point either saw this round or waits
        # behind it — there is no moment where both are queued.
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
        f"{JOB_SELECT} WHERE j.thread_id = $1 ORDER BY j.turn_no DESC LIMIT 1 FOR UPDATE OF j",
        thread_id,
    )
    if parent is None:  # Defensive: every thread is created with turn one.
        return None
    # The owner-facing route checks this before doing entitlement and
    # MCP work, but that check is necessarily advisory: an activation
    # can become indeterminate while those awaits run. Locking the
    # durable sandbox here closes that TOCTOU. If this transaction
    # wins the row first, the concurrent LOST writer subsequently
    # fails the inserted turn in its own transaction; if LOST wins,
    # no turn is inserted at all.
    # Every lifecycle writer takes membership before sandbox. Locking
    # the two joined rows in planner order would make that order
    # implicit and could invert against host reconciliation.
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
        # A successful native turn settles inside its group, so a succeeded
        # parent without one has no context to continue from, and the new
        # turn is refused rather than given a fabricated continuity.
        raise SandboxContextLost
    turn_no = parent["turn_no"] + 1
    connection_id = model_connection_id if model else parent["model_connection_id"]
    # Inherited like the model; the caller checked the resulting level against
    # the connection's declared levels (``require_usable``).
    effort = None if reset_reasoning_effort else (reasoning_effort or parent["reasoning_effort"])
    previous_skills = load_json(parent["skills"]) if parent["skills"] is not None else None
    selected_skills = previous_skills if skills is None else skills
    if selected_skills == [] and previous_skills is None:
        selected_skills = None
    # Repo, setup script, execution profile and tool servers are the
    # thread's, not copied per turn: the next turn of a conversation
    # runs with the surface the thread has been running with, and a
    # follow-up cannot quietly gain a server the owner never chose.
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
        # Not inherited. Earlier turns' files are already under /uploads
        # and are re-imported whenever the sandbox is rebuilt, so this
        # column records only what this turn added.
        json.dumps(attachments) if attachments else None,
        thread["goal_id"],
        # A person's turn is what "the owner has moved on" is measured
        # against: the sequence it lands on is stamped below, after the
        # thread's counter has moved. An automatic round carries zero
        # and never advances it.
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
    # The bump and the turn are one commit. A completion claim is honored only
    # while the thread's counter still equals the one its turn was created at,
    # so the message that would make an in-flight claim stale is stamped by the
    # same transaction that accepts it.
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
    # The same commit records that this conversation's active goal has to be
    # looked at again. Without it, a goal whose one obligation was consumed
    # before the message arrived — which is exactly what a message racing a
    # decision looks like — would wait for a finish that no longer owes it
    # anything.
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
