"""Reading conversations, their jobs, and the project list. Nothing here writes."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from cloud_agent.domain.cursors import cursor_scope, decode_cursor, encode_cursor
from cloud_agent.domain.execution import ATTEMPT_ABORTED
from cloud_agent.domain.read_receipts import READ_RECEIPT_BATCH_SIZE
from cloud_agent.domain.sandbox_group import GroupState, sql_list
from cloud_agent.domain.thread_history import SIDE_CHAT_MESSAGE_CHARS, THREAD_PAGE_SIZE
from cloud_agent.storage._sql.chats_to_advance import chats_to_advance_sql
from cloud_agent.storage._sql.jobs import (
    CONVERSATION_STATE_SQL,
    JOB_SELECT,
    QUALIFIED_JOB_SUMMARY_COLUMNS,
    SESSION_FORKING_SQL,
    WAITING_FOR_SIGN_IN_SQL,
    read_job,
    release_reason_sql,
)
from cloud_agent.storage._sql.plans import CUSTOM_PLANS_SQL
from cloud_agent.storage._sql.rows import job_row_to_dict, load_json
from cloud_agent.storage._sql.sandbox import THREAD_SANDBOX_SOURCE, restore_failures
from cloud_agent.storage._sql.sessions import (
    ConversationListCursor,
    SessionCursor,
    session_cursor_scope,
    session_query,
)
from cloud_agent.storage._sql.thread_history import read_message_chunk, read_thread_page
from cloud_agent.storage._sql.turn_caps import owner_at_running_cap
from cloud_agent.storage.notification_state import read_notification_state

if TYPE_CHECKING:
    from typing import Any

    import asyncpg

    from cloud_agent.domain.execution import JobRow

# Each owner's list reads are planned for that owner every time (``CUSTOM_PLANS_SQL``): with
# 10,000 conversations the generic plan took 20 to 50 s instead of 0.4 s. ``LOCAL``, in a
# read-only transaction, so nothing stays on the pooled connection.

#: Written as the conversation list's indexes are: Postgres uses an expression index only for
#: the same expression.
_PIN_KEY = "COALESCE(t.pinned_at, '-infinity'::timestamptz)"


class PostgresConversationQueries:
    """Reading conversations, their jobs, and the project list."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool

    async def notification_state(
        self, *, user_id: str, cursor: str | None = None, limit: int = 200
    ) -> dict[str, Any]:
        """Bootstrap active jobs, then page durable job/thread changes."""
        if not 1 <= limit <= 200:
            raise ValueError("Notification-state page size must be between 1 and 200")
        return await read_notification_state(
            self._pool, user_id=user_id, cursor_value=cursor, limit=limit
        )

    async def list_read_receipts(
        self, *, user_id: str, after: int | None = None, limit: int = READ_RECEIPT_BATCH_SIZE
    ) -> dict[str, Any]:
        """Page the owner's completion receipts changed after a committed revision.

        Archived but not deleted chats are included, and so is an empty
        checkpoint.
        """
        if not 1 <= limit <= READ_RECEIPT_BATCH_SIZE:
            raise ValueError(
                f"Read receipt page size must be between 1 and {READ_RECEIPT_BATCH_SIZE}"
            )
        async with self._pool.acquire() as conn, conn.transaction(readonly=True):
            await conn.execute(CUSTOM_PLANS_SQL)
            rows = await conn.fetch(
                """
                SELECT r.thread_id, r.job_id, r.turn_no, r.attempt_id, r.revision
                FROM agent_conversation_read_receipts r
                JOIN agent_threads t ON t.id = r.thread_id AND t.user_id = r.user_id
                WHERE r.user_id = $1 AND t.deleted_at IS NULL
                  AND r.revision > $2
                ORDER BY r.revision LIMIT $3
                """,
                user_id,
                after or 0,
                limit + 1,
            )
        page = rows[:limit]
        cursor = str(page[-1]["revision"]) if page else str(after or 0)
        return {
            "receipts": [
                {key: value for key, value in dict(row).items() if key != "revision"}
                for row in page
            ],
            "next_cursor": cursor if len(rows) > limit else None,
            "sync_cursor": cursor,
        }

    async def get_thread_for_job(
        self,
        *,
        job_id: str,
        user_id: str,
        cursor: str | None = None,
        after: str | None = None,
        limit: int = THREAD_PAGE_SIZE,
        anchor: bool = False,
    ) -> dict[str, Any] | None:
        """Return a bounded, prompt-first page of an owned, undeleted conversation; cursor reads older, after reads newer."""
        async with self._pool.acquire() as conn:
            return await read_thread_page(
                conn,
                job_id=job_id,
                user_id=user_id,
                cursor=cursor,
                after=after,
                limit=limit,
                anchor=anchor,
            )

    async def get_thread_message_chunk(
        self,
        *,
        job_id: str,
        user_id: str,
        message_id: int,
        offset: int,
        limit: int,
    ) -> dict[str, Any] | None:
        """Read one owned message's bounded Unicode-character slice."""
        async with self._pool.acquire() as conn:
            return await read_message_chunk(
                conn,
                job_id=job_id,
                user_id=user_id,
                message_id=message_id,
                offset=offset,
                limit=limit,
            )

    async def get_job(self, job_id: str) -> JobRow | None:
        """Fetch one job by id."""
        async with self._pool.acquire() as conn:
            return await read_job(conn, job_id)

    async def owns_job(self, *, job_id: str, user_id: str) -> bool:
        """Whether the job is this owner's and its conversation is not deleted.

        The check a route makes with :meth:`get_job` when ownership is all it
        needs, without reading the job's summary or its sandbox.
        """
        # get_job answers the same question at the price of the job's summary
        # columns, its skills, and every sandbox subquery. This is two
        # primary-key probes, under the same join and the same conditions.
        async with self._pool.acquire() as conn:
            owned = await conn.fetchval(
                """
                SELECT EXISTS (
                    SELECT 1
                    FROM agent_jobs j
                    LEFT JOIN agent_threads t ON t.id = j.thread_id
                    WHERE j.id = $1 AND j.user_id = $2 AND t.deleted_at IS NULL
                )
                """,
                job_id,
                user_id,
            )
        return bool(owned)

    async def newest_turn_id(self, *, thread_id: str, user_id: str) -> str | None:
        """The id of the newest turn of this owner's conversation; ``None`` if it is deleted."""
        async with self._pool.acquire() as conn:
            turn: str | None = await conn.fetchval(
                """
                SELECT j.id
                FROM agent_threads t
                JOIN agent_jobs j ON j.thread_id = t.id
                WHERE t.id = $1 AND t.user_id = $2 AND t.deleted_at IS NULL
                ORDER BY j.turn_no DESC LIMIT 1
                """,
                thread_id,
                user_id,
            )
        return turn

    async def owned_job_thread_id(self, *, job_id: str, user_id: str) -> str | None:
        """The conversation of this owner's job; ``None`` if it is deleted."""
        async with self._pool.acquire() as conn:
            thread: str | None = await conn.fetchval(
                """
                SELECT t.id
                FROM agent_jobs j
                JOIN agent_threads t ON t.id = j.thread_id
                WHERE j.id = $1 AND j.user_id = $2 AND t.deleted_at IS NULL
                """,
                job_id,
                user_id,
            )
        return thread

    async def job_thread_id(self, job_id: str) -> str | None:
        """The conversation a job belongs to, deleted or not; ``None`` for no such job.

        No ownership check: its callers are workers, whose lease the write they make next checks.
        """
        async with self._pool.acquire() as conn:
            thread_id = await conn.fetchval(
                "SELECT thread_id FROM agent_jobs WHERE id = $1", job_id
            )
        return None if thread_id is None else str(thread_id)

    async def at_running_turn_cap(
        self, *, user_id: str, default_cap: int, except_job_id: str | None = None
    ) -> bool:
        """Whether this owner's running turns have reached the cap that applies to them.

        That is the account's own cap if it has one, or else ``default_cap``,
        the deployment's, ``0`` for no limit. Turns asked to stop count until
        they end. ``except_job_id`` leaves one turn out; an id that is not this
        owner's changes nothing.
        """
        async with self._pool.acquire() as conn:
            return await owner_at_running_cap(
                conn, user_id, default=default_cap, except_job_id=except_job_id
            )

    async def last_release_reason(
        self, *, job_id: str, user_id: str, max_age_s: float
    ) -> str | None:
        """Why this owner's turn was handed back, if that was at most ``max_age_s`` ago.

        This is about the last attempt that ended, also while a host tries the turn again.
        ``None`` if it was not handed back, for a turn that has ended, and for another owner's.
        """
        async with self._pool.acquire() as conn:
            return cast(
                "str | None",
                await conn.fetchval(
                    f"""
                    SELECT {release_reason_sql("ended")}
                    FROM (
                        SELECT a.id, a.status, a.finished_at, a.release_reason
                        FROM agent_attempts a
                        JOIN agent_jobs j ON j.id = a.job_id
                        WHERE j.id = $1 AND j.user_id = $2 AND j.state IN ('queued', 'running')
                          AND a.finished_at IS NOT NULL
                        ORDER BY a.attempt_no DESC LIMIT 1
                    ) ended
                    WHERE ended.status = $3
                      AND ended.finished_at > NOW() - make_interval(secs => $4)
                    """,
                    job_id,
                    user_id,
                    ATTEMPT_ABORTED,
                    max_age_s,
                ),
            )

    async def sandbox_restore_failed(self, *, job_id: str, user_id: str) -> bool:
        """Whether the sandbox this owner's unfinished turn waits for failed its last restore."""
        async with self._pool.acquire() as conn:
            return bool(
                await conn.fetchval(
                    f"""
                    SELECT {restore_failures("g")} > 0
                    FROM agent_jobs j
                    JOIN agent_thread_sandbox_memberships m ON m.thread_id = j.thread_id
                    JOIN agent_sandboxes g ON g.id = m.sandbox_id
                    WHERE j.id = $1 AND j.user_id = $2 AND j.state IN ('queued', 'running')
                      AND g.state IN {sql_list(GroupState.COLD, GroupState.RESTORING)}
                    """,
                    job_id,
                    user_id,
                )
            )

    async def owner_changes(
        self, *, user_id: str, job_ids: list[str], thread_ids: list[str]
    ) -> dict[str, list[dict[str, Any]]]:
        """The current values an owner's tabs show for these jobs and threads.

        ``jobs`` and ``threads``, each row with its ``revision``; a thread also
        with its goal's ``goal_revision``, which every goal write moves. Only
        rows the owner holds are returned; an id that is missing was removed or
        is not theirs, and the caller reports it as gone.
        """
        # Planned for the owner every time, as the list reads are: each of the
        # owner's tabs runs this for every change it is sent, and the generic
        # plan looked for the rows among all of the owner's (with 10,000
        # conversations, 2 to 10 ms instead of 0.5 ms).
        jobs: list[asyncpg.Record] = []
        threads: list[asyncpg.Record] = []
        async with self._pool.acquire() as conn, conn.transaction(readonly=True):
            await conn.execute(CUSTOM_PLANS_SQL)
            if job_ids:
                jobs = await conn.fetch(
                    f"""
                    SELECT j.id, j.thread_id, j.revision, j.state, j.published_pr_url,
                           {CONVERSATION_STATE_SQL} AS conversation_state,
                           {WAITING_FOR_SIGN_IN_SQL} AS waiting_for_sign_in
                    FROM agent_jobs j
                    WHERE j.user_id = $1 AND j.id = ANY($2::text[])
                    """,
                    user_id,
                    job_ids,
                )
            if thread_ids:
                threads = await conn.fetch(
                    """
                    SELECT id, revision, title, title_source, pinned_at, archived_at,
                           deleted_at, updated_at, goal_revision
                    FROM agent_threads
                    WHERE user_id = $1 AND id = ANY($2::text[])
                    """,
                    user_id,
                    thread_ids,
                )
        return {"jobs": [dict(row) for row in jobs], "threads": [dict(row) for row in threads]}

    async def latest_turn(self, *, thread_id: str) -> JobRow | None:
        """The newest turn of this conversation, whatever state it is in.

        Deliberately not only finished turns: the decision has to be able to see
        a turn that is still running, because "a person's turn is in flight" is
        the reason to wait rather than the reason to schedule.
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"""
                SELECT {QUALIFIED_JOB_SUMMARY_COLUMNS}, t.title, t.title_source,
                       t.pinned_at, t.archived_at, t.deleted_at,
                       to_jsonb(s) AS thread_sandbox
                FROM agent_jobs j
                LEFT JOIN agent_threads t ON t.id = j.thread_id
                LEFT JOIN {THREAD_SANDBOX_SOURCE} ON s.thread_id = j.thread_id
                WHERE j.thread_id = $1
                ORDER BY j.turn_no DESC LIMIT 1
                """,
                thread_id,
            )
        return None if row is None else job_row_to_dict(row)

    async def get_job_for_update(self, *, conn: Any, job_id: str) -> JobRow | None:
        """Read one turn inside the caller's transaction, taking its row lock.

        The decision re-reads the turn it is about to judge under the same
        transaction that writes the outcome. Between the read that built the
        context and this one the turn can have been reaped, retried or
        superseded, and a decision made about a turn that has since changed is a
        decision about nothing.
        """
        row = await conn.fetchrow(
            f"{JOB_SELECT} WHERE j.id = $1 FOR NO KEY UPDATE OF j",
            job_id,
        )
        return None if row is None else job_row_to_dict(row)

    async def latest_assistant_message_state(self, *, job_id: str) -> dict[str, Any] | None:
        """The last assistant message, and whether the runtime clipped it.

        ``truncated`` is the difference between "the model said nothing more"
        and "the transport stopped carrying what it said". A report reader has
        to tell those apart: the report block is at the *end* of a message, so a
        clipped one is a message whose answer may have been removed, and reading
        it as silence is exactly the failure the completeness rule exists to
        prevent.

        Ordered by insert, not by time: every assistant message mirrors exactly
        one ``message`` event, and the insert order *is* the order the runtime
        emitted them. A turn that produced no assistant text reports ``None``
        rather than the previous turn's words, which is what makes "no report"
        distinguishable from "reported".
        """
        # Read through the conversation's transcript index. No index orders a
        # reply by its job, so a read by job alone scanned every conversation's
        # transcript, once for each automatic round that finished.
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT content, truncated FROM agent_thread_messages
                WHERE thread_id = (SELECT thread_id FROM agent_jobs WHERE id = $1)
                  AND job_id = $1 AND role = 'assistant'
                ORDER BY id DESC LIMIT 1
                """,
                job_id,
            )
        if row is None or row["content"] is None:
            return None
        return {"content": str(row["content"]), "truncated": bool(row["truncated"])}

    async def list_jobs(
        self,
        *,
        user_id: str,
        limit: int = 50,
        archived: bool = False,
        repo: str | None = None,
        project_id: str | None = None,
        temporary: bool = False,
    ) -> list[JobRow]:
        """List a user's jobs with pinned threads first, then newest first.

        ``repo`` narrows the page to one project, which is how the sidebar
        pages a single project past the global newest-first window.
        ``temporary`` narrows it to the conversations without a repository.
        A side chat's turns are left out, as the conversation list leaves it.
        """
        async with self._pool.acquire() as conn, conn.transaction(readonly=True):
            await conn.execute(CUSTOM_PLANS_SQL)
            rows = await conn.fetch(
                f"""
                SELECT {QUALIFIED_JOB_SUMMARY_COLUMNS}, t.title, t.title_source, t.pinned_at, t.archived_at
                FROM agent_jobs j
                JOIN agent_threads t ON t.id = j.thread_id AND t.user_id = $1
                WHERE j.user_id = $1
                  AND t.deleted_at IS NULL
                  AND t.side_chat_of IS NULL
                  AND ($4::text IS NULL OR t.repo = $4)
                  AND ($6::text IS NULL OR t.project_id = $6)
                  AND (NOT $5::boolean OR (t.repo IS NULL AND t.project_id IS NULL))
                  AND (($3 AND t.archived_at IS NOT NULL)
                       OR (NOT $3 AND t.archived_at IS NULL))
                ORDER BY t.pinned_at DESC NULLS LAST, j.created_at DESC
                LIMIT $2
                """,
                user_id,
                limit,
                archived,
                repo,
                temporary,
                project_id,
            )
        return [job_row_to_dict(row) for row in rows]

    async def list_conversations(
        self,
        *,
        user_id: str,
        q: str = "",
        repo: str | None = None,
        project_id: str | None = None,
        include_archived: bool = False,
        pinned: bool | None = None,
        limit: int = 50,
        cursor: str | None = None,
        temporary: bool = False,
    ) -> dict[str, Any]:
        """Page complete owned conversations, searching their canonical title.

        ``temporary`` keeps only the conversations without a repository. A
        side chat (``side_chat_of``) is never listed: it belongs to the
        conversation it was opened beside.

        Activity is the thread's own update or the most recently updated of
        its turns, whichever is later. Any turn counts, not only the newest:
        an earlier turn completes or records a pull request after a later one
        was cancelled, and that completion is the activity. Messages and job
        transitions move a thread; lease heartbeats do not. Pinned threads come
        first, by pin time, and the unique thread id breaks ties.

        ``forked_from_thread_id`` names the conversation a row was copied from
        while the owner still has it, archived or not, and is ``None``
        otherwise.

        A cursor is scoped to its owner and filters, and is a pagination hint,
        never authority to read a thread. Updates may move a thread ahead of a
        previously issued cursor; refreshing starts again from the latest page.
        """
        # Triggers keep activity on the thread's row, ``last_activity_at``, which
        # is ``NULL`` for a thread without a turn, so a page is one range of an
        # index in the list's order, and the newest turn is fetched in full only
        # for the bounded result page.
        #
        # ``COALESCE(pinned_at, '-infinity')`` orders as ``pinned_at DESC NULLS
        # LAST`` does, because a check keeps every pin time later than
        # ``-infinity``. A cursor at an unpinned thread is said with an equality
        # on that key and a comparison of activity and id, rather than one
        # comparison of all three: Postgres estimates a row comparison from its
        # first column alone, and the first column says nothing about how many
        # unpinned threads remain.
        q = q.strip()
        if not 1 <= limit <= 200 or len(q) > 200 or "\x00" in q:
            raise ValueError("Invalid conversation search parameters")
        scope = cursor_scope(
            [
                user_id,
                q,
                repo,
                include_archived,
                pinned,
                temporary,
                *([project_id] if project_id is not None else []),
            ]
        )
        after = decode_cursor(cursor, ConversationListCursor, scope)
        boundary = (
            (after.pin is not None, after.pin, after.activity, after.thread)
            if after is not None
            else (None, None, None, None)
        )
        async with self._pool.acquire() as conn, conn.transaction(readonly=True):
            await conn.execute(CUSTOM_PLANS_SQL)
            rows = await conn.fetch(
                f"""
                WITH page AS (
                    SELECT t.id AS thread_id, t.title, t.pinned_at,
                           t.archived_at IS NOT NULL AS archived, t.last_activity_at
                    FROM agent_threads t
                    WHERE t.user_id = $1 AND t.deleted_at IS NULL
                      AND t.last_activity_at IS NOT NULL
                      AND t.side_chat_of IS NULL
                      AND ($2::text IS NULL OR t.repo = $2)
                      AND ($12::text IS NULL OR t.project_id = $12)
                      AND (NOT $11::boolean OR (t.repo IS NULL AND t.project_id IS NULL))
                      AND ($3::text = '' OR POSITION(LOWER($3) IN LOWER(t.title)) > 0
                           OR POSITION(LOWER($3) IN LOWER(COALESCE(t.repo, ''))) > 0
                           OR (t.project_id IS NOT NULL AND (
                               EXISTS (
                                   SELECT 1 FROM agent_projects p
                                   WHERE p.id = t.project_id
                                     AND POSITION(LOWER($3) IN LOWER(p.name)) > 0
                               )
                               OR EXISTS (
                                   SELECT 1 FROM agent_thread_repositories tr
                                   WHERE tr.thread_id = t.id
                                     AND POSITION(LOWER($3) IN LOWER(tr.repo)) > 0
                               )
                           )))
                      AND ($4::boolean OR t.archived_at IS NULL)
                      AND ($10::boolean IS NULL
                           OR ($10 AND {_PIN_KEY} > '-infinity'::timestamptz)
                           OR (NOT $10 AND {_PIN_KEY} = '-infinity'::timestamptz))
                      AND ($6::boolean IS NULL
                           OR ($6 AND ({_PIN_KEY}, t.last_activity_at, t.id)
                                      < ($7::timestamptz, $8::timestamptz, $9::text))
                           OR (NOT $6 AND {_PIN_KEY} = '-infinity'::timestamptz
                               AND (t.last_activity_at, t.id) < ($8::timestamptz, $9::text)))
                    ORDER BY {_PIN_KEY} DESC, t.last_activity_at DESC, t.id DESC
                    LIMIT $5
                )
                SELECT {QUALIFIED_JOB_SUMMARY_COLUMNS}, page.title, t.title_source,
                       page.pinned_at, page.archived, page.last_activity_at,
                       fork_parent.id AS forked_from_thread_id
                FROM page
                JOIN agent_threads t ON t.id = page.thread_id
                LEFT JOIN agent_thread_sandbox_memberships member
                       ON member.thread_id = page.thread_id
                LEFT JOIN agent_threads fork_parent
                       ON fork_parent.id = member.forked_from_thread_id
                      AND fork_parent.user_id = $1 AND fork_parent.deleted_at IS NULL
                JOIN LATERAL (
                    SELECT * FROM agent_jobs latest
                    WHERE latest.thread_id = page.thread_id AND latest.user_id = $1
                    ORDER BY latest.turn_no DESC
                    LIMIT 1
                ) j ON TRUE
                ORDER BY page.pinned_at DESC NULLS LAST,
                         page.last_activity_at DESC, page.thread_id DESC
                """,
                user_id,
                repo,
                q,
                include_archived,
                limit + 1,
                *boundary,
                pinned,
                temporary,
                project_id,
            )
        next_cursor = None
        if len(rows) > limit:
            last = rows[limit - 1]
            next_cursor = encode_cursor(
                ConversationListCursor(
                    scope=scope,
                    pin=last["pinned_at"],
                    activity=last["last_activity_at"],
                    thread=last["thread_id"],
                )
            )
        return {
            "conversations": [
                {
                    "job": job_row_to_dict(row),
                    "title": row["title"],
                    "archived": row["archived"],
                    "last_activity_at": row["last_activity_at"],
                    "forked_from_thread_id": row["forked_from_thread_id"],
                }
                for row in rows[:limit]
            ],
            "next_cursor": next_cursor,
        }

    async def list_projects(self, *, user_id: str, archived: bool = False) -> list[dict[str, Any]]:
        """Summarize a user's repos, most recently active first.

        The sidebar groups tasks by project, so it needs every repo the user
        has ever run in — not just those represented in the newest-first job
        page, which would silently drop dormant projects from the tree. Side
        chats are not counted, as the conversation list does not show them.

        The order-independent refresh fingerprint folds fixed-width row hashes,
        not bodies or a growing string aggregate. IDs cover membership changes;
        revisions cover mutations that leave the maximum activity unchanged.
        The membership fingerprint also detects equal-count repo swaps, which
        cannot safely reuse an activity-only first-page merge. Both are only
        invalidation hints, never authority or stable cursors.
        """
        async with self._pool.acquire() as conn, conn.transaction(readonly=True):
            await conn.execute(CUSTOM_PLANS_SQL)
            rows = await conn.fetch(
                """
                SELECT * FROM (
                    SELECT t.repo,
                           NULL::text AS project_id,
                           NULL::text AS project_name,
                           NULL::bigint AS project_revision,
                           '[]'::jsonb AS repositories,
                           COUNT(DISTINCT j.thread_id) AS task_count,
                           COUNT(*) FILTER (
                               WHERE j.state IN ('queued', 'running')
                           ) AS active_count,
                           MAX(GREATEST(t.updated_at, j.updated_at)) AS last_activity_at,
                           MAX(t.pinned_at) AS pinned_at,
                           (bit_xor(hash_record_extended(ROW(j.id, j.revision, t.id, t.revision), 0))::bit(64)
                               || bit_xor(hash_record_extended(ROW(j.id, j.revision, t.id, t.revision), 1))::bit(64))::text AS refresh_token,
                           (bit_xor(hash_record_extended(ROW(j.id, t.id), 0))::bit(64)
                               || bit_xor(hash_record_extended(ROW(j.id, t.id), 1))::bit(64))::text AS membership_token
                    FROM agent_jobs j
                    JOIN agent_threads t ON t.id = j.thread_id AND t.user_id = $1
                    WHERE j.user_id = $1
                      AND t.project_id IS NULL
                      AND t.deleted_at IS NULL
                      AND t.side_chat_of IS NULL
                      AND (($2 AND t.archived_at IS NOT NULL)
                           OR (NOT $2 AND t.archived_at IS NULL))
                    GROUP BY t.repo
                    UNION ALL
                    SELECT NULL::text AS repo,
                           p.id AS project_id,
                           p.name AS project_name,
                           CASE WHEN p.deleted_at IS NULL THEN p.revision ELSE NULL END AS project_revision,
                           COALESCE((
                               SELECT jsonb_agg(
                                   jsonb_build_object(
                                       'repo', pr.repo,
                                       'mount_path', pr.mount_path,
                                       'ordinal', pr.ordinal
                                   ) ORDER BY pr.ordinal
                               )
                               FROM agent_project_repositories pr
                               WHERE pr.project_id = p.id
                           ), '[]'::jsonb) AS repositories,
                           COALESCE(stats.task_count, 0) AS task_count,
                           COALESCE(stats.active_count, 0) AS active_count,
                           COALESCE(
                               stats.last_activity_at,
                               CASE WHEN NOT $2 AND p.deleted_at IS NULL THEN p.updated_at ELSE NULL END
                           ) AS last_activity_at,
                           stats.pinned_at,
                           COALESCE(stats.refresh_token, p.revision::text) AS refresh_token,
                           COALESCE(stats.membership_token, p.id) AS membership_token
                    FROM agent_projects p
                    LEFT JOIN LATERAL (
                        SELECT COUNT(DISTINCT j.thread_id) AS task_count,
                               COUNT(*) FILTER (
                                   WHERE j.state IN ('queued', 'running')
                               ) AS active_count,
                               MAX(GREATEST(t.updated_at, j.updated_at)) AS last_activity_at,
                               MAX(t.pinned_at) AS pinned_at,
                               (bit_xor(hash_record_extended(ROW(j.id, j.revision, t.id, t.revision, p.revision), 0))::bit(64)
                                   || bit_xor(hash_record_extended(ROW(j.id, j.revision, t.id, t.revision, p.revision), 1))::bit(64))::text AS refresh_token,
                               (bit_xor(hash_record_extended(ROW(j.id, t.id), 0))::bit(64)
                                   || bit_xor(hash_record_extended(ROW(j.id, t.id), 1))::bit(64))::text AS membership_token
                        FROM agent_jobs j
                        JOIN agent_threads t ON t.id = j.thread_id AND t.user_id = $1
                        WHERE j.user_id = $1
                          AND t.project_id = p.id
                          AND t.deleted_at IS NULL
                          AND t.side_chat_of IS NULL
                          AND (($2 AND t.archived_at IS NOT NULL)
                               OR (NOT $2 AND t.archived_at IS NULL))
                    ) stats ON TRUE
                    WHERE p.user_id = $1
                      AND ((NOT $2 AND p.deleted_at IS NULL) OR COALESCE(stats.task_count, 0) > 0)
                ) combined
                ORDER BY pinned_at DESC NULLS LAST, last_activity_at DESC NULLS LAST
                """,
                user_id,
                archived,
            )
        return [{**dict(row), "repositories": load_json(row["repositories"]) or []} for row in rows]

    async def list_sessions(
        self,
        *,
        user_id: str,
        archived: bool = False,
        limit: int = 50,
        cursor: str | None = None,
        search: str | None = None,
        repo: str | None = None,
        project_id: str | None = None,
        state: str | None = None,
        include_summary: bool = True,
        temporary: bool = False,
    ) -> dict[str, Any]:
        """Page complete conversations independently of their number of turns.

        ``temporary`` selects the conversations without a repository, the way
        ``repo`` selects one project; the facets always count every project.

        Project facets apply search/state/archive filters before the selected
        repo. The page and its counts share a database snapshot; the opaque
        keyset remains valid when earlier rows are unarchived or deleted.
        Row-only requests skip the full-history aggregate and return null counts.
        Side chats are left out: archiving or deleting their conversation
        archives or deletes them with it.
        """
        scope = session_cursor_scope(
            user_id,
            archived,
            search,
            repo,
            state,
            temporary=temporary,
            project_id=project_id,
        )
        after = decode_cursor(cursor, SessionCursor, scope)
        async with (
            self._pool.acquire() as conn,
            conn.transaction(isolation="repeatable_read", readonly=True),
        ):
            await conn.execute(CUSTOM_PLANS_SQL)
            projects = (
                await conn.fetch(
                    session_query(archived=archived)
                    + "SELECT repo, project_id, MAX(project_name) AS project_name, "
                    "COUNT(*) AS count FROM matched "
                    "GROUP BY repo, project_id ORDER BY repo, project_id",
                    user_id,
                    archived,
                    search,
                    state,
                )
                if include_summary
                else None
            )
            rows = await conn.fetch(
                session_query(archived=archived, filter_repo=True)
                + f"""
                SELECT t.*, NOT {SESSION_FORKING_SQL} AS can_delete
                FROM matched t
                WHERE ($6::timestamptz IS NULL OR (t.sort_at, t.session_id) < ($6, $7::text))
                ORDER BY t.sort_at DESC, t.session_id DESC
                LIMIT $8
                """,
                user_id,
                archived,
                search,
                state,
                repo,
                after.at if after is not None else None,
                after.id if after is not None else None,
                limit + 1,
                temporary,
                project_id,
            )
        page = rows[:limit]

        def selected(row_repo: str | None, row_project_id: str | None) -> bool:
            if temporary:
                return row_repo is None and row_project_id is None
            if project_id is not None:
                return row_project_id == project_id
            return repo is None or row_repo == repo

        return {
            "sessions": [
                {
                    "thread_id": row["session_id"],
                    "title": row["session_title"],
                    "archived_at": row["archived_at"],
                    "job": job_row_to_dict(row),
                    "can_delete": row["can_delete"],
                }
                for row in page
            ],
            "total": (
                sum(
                    int(item["count"])
                    for item in projects
                    if selected(item["repo"], item["project_id"])
                )
                if projects is not None
                else None
            ),
            "projects": (
                [
                    (
                        {
                            "repo": item["repo"],
                            "project_id": item["project_id"],
                            "project_name": item["project_name"],
                            "count": int(item["count"]),
                        }
                        if item["project_id"] is not None
                        else {"repo": item["repo"], "count": int(item["count"])}
                    )
                    for item in projects
                ]
                if projects is not None
                else None
            ),
            "next_cursor": (
                encode_cursor(
                    SessionCursor(scope=scope, at=page[-1]["sort_at"], id=page[-1]["session_id"])
                )
                if len(rows) > limit
                else None
            ),
        }

    async def list_side_chats(self, *, thread_id: str, user_id: str) -> list[dict[str, Any]] | None:
        """The side chats of the user's conversation, the one last active first.

        Archived ones too, as each still has a place in the sandbox. ``None`` when the
        conversation is not the user's or is deleted.
        """
        async with self._pool.acquire() as conn:
            if not await conn.fetchval(
                "SELECT 1 FROM agent_threads WHERE id = $1 AND user_id = $2 AND deleted_at IS NULL",
                thread_id,
                user_id,
            ):
                return None
            rows = await conn.fetch(
                """
                SELECT t.id AS thread_id, latest.id AS job_id, latest.state,
                       own.first_message, m.sandbox_id, m.fork_anchor_job_id,
                       GREATEST(t.created_at, t.last_activity_at) AS last_activity_at
                FROM agent_threads t
                JOIN LATERAL (
                    SELECT j.id, j.state FROM agent_jobs j
                    WHERE j.thread_id = t.id ORDER BY j.turn_no DESC LIMIT 1
                ) latest ON TRUE
                LEFT JOIN LATERAL (
                    SELECT left(j.task_prompt, $3) AS first_message FROM agent_jobs j
                    WHERE j.thread_id = t.id AND j.fork_source_job_id IS NULL
                      AND j.turn_source = 'human'
                    ORDER BY j.turn_no LIMIT 1
                ) own ON TRUE
                LEFT JOIN agent_thread_sandbox_memberships m ON m.thread_id = t.id
                WHERE t.side_chat_of = $1 AND t.user_id = $2 AND t.deleted_at IS NULL
                ORDER BY last_activity_at DESC, t.id
                """,
                thread_id,
                user_id,
                SIDE_CHAT_MESSAGE_CHARS,
            )
        return [dict(row) for row in rows]

    async def get_thread(self, thread_id: str) -> dict[str, Any] | None:
        """Read a visible thread for the owner's MCP selection surface."""
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT id, user_id, title FROM agent_threads WHERE id = $1 AND deleted_at IS NULL",
                thread_id,
            )
        return dict(row) if row is not None else None

    async def chats_to_advance(
        self, *, limit: int, after: str | None = None, max_queued_turns_per_user: int = 0
    ) -> list[str]:
        """Chats that may have a turn to start or a queue to pause, though no request looks at them.

        For the periodic sweep. A turn can end without its finish route, a process can stop between
        that end and what follows, and a wakeup of a goal can become due later. In the order of
        their ids, from past ``after`` when given, so that a sweep can page through all of them.

        While an owner has ``max_queued_turns_per_user`` queued turns (0: no limit), their chats
        that could only start one are left out. Of their goals only as many are named as there is
        room for, the longest due first.
        """
        if limit < 1:
            raise ValueError("limit must be at least 1")
        limited = max_queued_turns_per_user > 0
        limits = (max_queued_turns_per_user,) if limited else ()
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(chats_to_advance_sql(limited=limited), limit, after, *limits)
        return [str(row["id"]) for row in rows]
