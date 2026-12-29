"""Cross-user conversation reads using explicit metadata projections only."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.domain.cursors import cursor_scope, encode_cursor
from cloud_agent.schemas.admin_conversations import (
    AdminConversation,
    AdminConversationDetail,
    AdminConversationList,
    AdminConversationMatch,
    AdminConversationTurn,
    ConversationCursor,
    ConversationTurnsCursor,
    turns_scope,
)
from cloud_agent.storage._sql.admin_workplace import ADMIN_WORKPLACE_SQL, works_in_sql
from cloud_agent.storage._sql.jobs import CONVERSATION_STATE_SQL
from cloud_agent.storage.repositories.admin._common import filter_values, read_view
from cloud_agent.storage.repositories.admin.runs import _RUN_COLUMNS, _fold_run_resource_summary

if TYPE_CHECKING:
    from datetime import datetime

    import asyncpg

    from cloud_agent.schemas.admin_observability import RunFilters


# EXISTS keeps several attempts on one host from duplicating a turn.
_FILTERS = f"""
    ($1::timestamptz IS NULL OR j.created_at >= $1)
    AND ($2::timestamptz IS NULL OR j.created_at < $2)
    AND ($3::text IS NULL OR j.user_id = $3)
    AND {works_in_sql("$4")}
    AND ($5::text IS NULL OR j.state = $5)
    AND ($6::text IS NULL OR j.runtime = $6)
    AND ($7::text IS NULL OR j.model = $7)
    AND ($8::text IS NULL OR EXISTS (
        SELECT 1 FROM agent_attempts a WHERE a.job_id = j.id AND a.host_id = $8
    ))
"""

# The same turns as Usage counts and the runs list shows: a Fork's copies of its source's turns
# match nothing.
_MATCH = f"j.fork_source_job_id IS NULL AND {_FILTERS}"

# The turns that list a conversation. A Fork without a turn of its own is listed by its copies, so
# that an administrator can find it, but not by a state: they ended in the source.
_LISTS = f"""
    {_FILTERS}
    AND (j.fork_source_job_id IS NULL OR ($5::text IS NULL AND NOT EXISTS (
        SELECT 1 FROM agent_jobs own
        WHERE own.thread_id = j.thread_id AND own.fork_source_job_id IS NULL
    )))
"""

_COLUMNS = f"""
    t.id AS thread_id,
    CASE WHEN t.title_source IN ('generated', 'manual')
         THEN LEFT(t.title, 160) END AS title,
    LEFT(t.user_id, 256) AS user_id, {ADMIN_WORKPLACE_SQL},
    t.created_at, t.archived_at, t.deleted_at,
    ({CONVERSATION_STATE_SQL}) AS state,
    (SELECT COUNT(*) FROM agent_jobs x WHERE x.thread_id = t.id) AS turn_count,
    (SELECT MAX(x.updated_at) FROM agent_jobs x WHERE x.thread_id = t.id) AS last_activity_at,
    j.id AS latest_job_id, j.turn_no AS latest_turn_no, j.state AS latest_turn_state,
    LEFT(j.runtime, 128) AS latest_runtime, LEFT(j.model, 256) AS latest_model
"""

_FROM = """
    FROM agent_threads t
    CROSS JOIN LATERAL (
        SELECT x.id, x.thread_id, x.user_id, x.turn_no, x.state, x.runtime, x.model
        FROM agent_jobs x WHERE x.thread_id = t.id
        ORDER BY x.turn_no DESC LIMIT 1
    ) j
"""


class PostgresAdminConversationQueries:
    """Conversations whose turns match a run cohort, and one conversation's turns.

    Bounded admin projections, independent of owner-authenticated readers.
    """

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Use the shared Agent database pool."""
        self._pool = pool

    async def list_conversations(
        self,
        *,
        filters: RunFilters,
        since: datetime,
        until: datetime,
        cursor: ConversationCursor | None,
        limit: int,
    ) -> AdminConversationList:
        """Conversations ordered by their newest matching turn, then identity.

        A Fork's copied turns match nothing, except that a Fork without a turn
        of its own is listed by them while ``filters`` names no state.
        """
        async with read_view(self._pool) as conn:
            rows = await conn.fetch(
                f"""
                WITH matching AS (
                    SELECT j.thread_id, MAX(j.created_at) AS last_matching_turn_at
                    FROM agent_jobs j JOIN agent_threads t ON t.id = j.thread_id
                    WHERE {_LISTS}
                    GROUP BY j.thread_id
                ), page AS (
                    SELECT thread_id, last_matching_turn_at
                    FROM matching
                    WHERE $9::timestamptz IS NULL
                       OR (last_matching_turn_at, thread_id) < ($9, $10::text)
                    ORDER BY last_matching_turn_at DESC, thread_id DESC LIMIT $11
                )
                SELECT {_COLUMNS}, p.last_matching_turn_at
                {_FROM}
                JOIN page p ON p.thread_id = t.id
                ORDER BY p.last_matching_turn_at DESC, t.id DESC
                """,
                since,
                until,
                *filter_values(filters),
                cursor.created_at if cursor else None,
                cursor.thread_id if cursor else None,
                limit + 1,
            )
        conversations = [AdminConversationMatch.model_validate(dict(row)) for row in rows[:limit]]
        next_cursor = None
        if len(rows) > limit:
            last = conversations[-1]
            next_cursor = encode_cursor(
                ConversationCursor(
                    scope=cursor_scope(["conversations", filters.model_dump()]),
                    since=since,
                    until=until,
                    created_at=last.last_matching_turn_at,
                    thread_id=last.thread_id,
                )
            )
        return AdminConversationList(
            conversations=conversations,
            since=since,
            until=until,
            next_cursor=next_cursor,
        )

    async def detail(
        self,
        thread_id: str,
        *,
        filters: RunFilters,
        since: datetime | None,
        until: datetime | None,
        cursor: ConversationTurnsCursor | None,
        limit: int,
    ) -> AdminConversationDetail | None:
        """Keep all turns in context, marking matches instead of hiding siblings."""
        async with read_view(self._pool) as conn:
            header = await conn.fetchrow(
                f"SELECT {_COLUMNS} {_FROM} WHERE t.id = $1",
                thread_id,
            )
            if header is None:
                return None
            rows = await conn.fetch(
                f"""
                SELECT {_RUN_COLUMNS}, j.fork_source_job_id,
                       -- Null for a chat without a repository when one is asked for.
                       COALESCE(({_MATCH}), FALSE) AS matches_filters
                FROM agent_jobs j JOIN agent_threads t ON t.id = j.thread_id
                WHERE j.thread_id = $9
                  AND ($10::integer IS NULL OR j.turn_no < $10)
                ORDER BY j.turn_no DESC LIMIT $11
                """,
                since,
                until,
                *filter_values(filters),
                thread_id,
                cursor.before_turn_no if cursor else None,
                limit + 1,
            )
        turns = [
            AdminConversationTurn.model_validate(_fold_run_resource_summary(dict(row)))
            for row in rows[:limit]
        ]
        next_cursor = None
        if len(rows) > limit:
            next_cursor = encode_cursor(
                ConversationTurnsCursor(
                    scope=turns_scope(thread_id, filters, since, until),
                    before_turn_no=turns[-1].turn_no,
                )
            )
        return AdminConversationDetail(
            conversation=AdminConversation.model_validate(dict(header)),
            turns=turns,
            next_cursor=next_cursor,
        )
