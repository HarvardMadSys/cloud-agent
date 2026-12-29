"""Owner-scoped command-execution reads for one conversation.

Every statement names the caller, so a conversation that is not theirs (or is deleted) reads
as absent. The reads are bounded, and a capped subset is reported as one.
"""

from __future__ import annotations

import asyncio
import math
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, override

from cloud_agent.context.command_executions import (
    DEFAULT_COMMAND_PAGE,
    MAX_COMMAND_EXECUTIONS,
    CommandReadTimeout,
    assemble_command_executions,
    command_executions_page,
    poll_tool_names,
)
from cloud_agent.ports.command_executions import CommandExecutionQueries
from cloud_agent.storage._sql.command_executions import (
    CALLS_SQL,
    ENDS_SQL,
    POLLS_SQL,
    RESULTS_SQL,
    TOTAL_SQL,
    TURNS_SQL,
)
from cloud_agent.storage._sql.plans import CUSTOM_PLANS_SQL
from cloud_agent.storage._sql.rows import load_json

if TYPE_CHECKING:
    import asyncpg

    from cloud_agent.domain.command_executions import CommandFilter, CommandSort

#: Result rows a read may return for each ``RESULTS_CHUNK`` calls it covers, and polls it may
#: follow; a read that reaches either bound is reported as partial coverage.
RESULTS_BATCH_LIMIT = 1_000
RESULTS_CHUNK = 200
#: Bounds the whole read, acquisition included.
COMMAND_READ_TIMEOUT_S = 15.0


class PostgresCommandExecutionQueries(CommandExecutionQueries):
    """The Command Executions read behind one conversation."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Share the existing pool."""
        self._pool = pool

    @override
    async def command_executions(
        self,
        *,
        job_id: str,
        user_id: str,
        filter: CommandFilter = "all",
        sort: CommandSort = "latest",
        q: str = "",
        program: str | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_COMMAND_PAGE,
    ) -> dict[str, Any] | None:
        # The deadline covers acquisition and every statement; the LOCAL timeout is the
        # database's backstop.
        try:
            async with asyncio.timeout(COMMAND_READ_TIMEOUT_S):
                async with self._pool.acquire() as conn, conn.transaction():
                    await conn.execute(
                        f"SET LOCAL statement_timeout = {int(COMMAND_READ_TIMEOUT_S * 1000)};"
                        f" {CUSTOM_PLANS_SQL}"
                    )
                    return await self._read(
                        conn,
                        job_id=job_id,
                        user_id=user_id,
                        filter=filter,
                        sort=sort,
                        q=q,
                        program=program,
                        cursor=cursor,
                        limit=limit,
                    )
        except TimeoutError:
            raise CommandReadTimeout(COMMAND_READ_TIMEOUT_S) from None

    async def _read(
        self,
        conn: Any,
        *,
        job_id: str,
        user_id: str,
        filter: CommandFilter,
        sort: CommandSort,
        q: str,
        program: str | None,
        cursor: str | None,
        limit: int,
    ) -> dict[str, Any] | None:
        turns = [dict(row) for row in await conn.fetch(TURNS_SQL, job_id, user_id)]
        if not turns:
            return None
        calls = [
            dict(row)
            for row in await conn.fetch(CALLS_SQL, job_id, user_id, MAX_COMMAND_EXECUTIONS)
        ]
        total = int(await conn.fetchval(TOTAL_SQL, job_id, user_id) or 0)
        polls, related, results_partial = await self._results(
            conn, calls, job_id=job_id, user_id=user_id
        )
        assembly = assemble_command_executions(
            thread_id=turns[0]["thread_id"],
            generated_at=datetime.now(UTC),
            jobs=turns,
            rows=[*calls, *polls, *related],
            executions_total=total,
            results_partial=results_partial,
        )
        page = command_executions_page(
            assembly, filter=filter, sort=sort, q=q, program=program, cursor=cursor, limit=limit
        )
        return page.model_dump(mode="json")

    async def _results(
        self, conn: Any, calls: list[dict[str, Any]], *, job_id: str, user_id: str
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], bool]:
        """The polls of the covered calls, their results, and whether a bound was hit.

        Only results that name a covered call or a session one opened are asked for, so
        unrelated rows cannot crowd a command's result out. A poll's id is asked for too: its
        result may repeat no session.
        """
        if not calls:
            return [], [], False
        attempt_ids = sorted({call["attempt_id"] for call in calls})
        call_ids = sorted({call["call_id"] for call in calls if call["call_id"]})
        polls = [
            dict(row)
            for row in await conn.fetch(
                POLLS_SQL,
                attempt_ids,
                user_id,
                job_id,
                list(poll_tool_names()),
                RESULTS_BATCH_LIMIT,
            )
        ]
        partial = len(polls) >= RESULTS_BATCH_LIMIT
        poll_ids = sorted({p["call_id"] for p in polls if p["call_id"] and p["session_id"]})
        sessions = sorted({row["session_id"] for row in [*calls, *polls] if row["session_id"]})
        # One statement for every id: each one reads all results of the covered attempts.
        limit = RESULTS_BATCH_LIMIT * max(1, math.ceil(len(call_ids) / RESULTS_CHUNK))
        rows = await conn.fetch(
            RESULTS_SQL,
            attempt_ids,
            user_id,
            job_id,
            [*call_ids, *poll_ids] or [""],
            sessions or [""],
            limit,
        )
        related = [
            {**dict(row), "structured_output": load_json(row["structured_output"])} for row in rows
        ]
        partial = partial or len(rows) >= limit
        background = {call["call_id"] for call in calls if call["background"]} | {
            row["tool_use_id"]
            for row in related
            if "backgroundTaskId" in (row["structured_output"] or {})
        }
        if ids := sorted(background & set(call_ids)):
            ends = await conn.fetch(ENDS_SQL, job_id, user_id, ids, limit, attempt_ids[0])
            related.extend(dict(row) for row in ends)
            partial = partial or len(ends) >= limit
        return polls, related, partial
