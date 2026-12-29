"""The workspace and terminal fences of a chat's sandbox."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, override

from cloud_agent.domain.execution import TERMINAL_STATES
from cloud_agent.ports.sandbox import SandboxRepository
from cloud_agent.storage._sql.fences import (
    LockMode,
    attempt_lease_is_live,
    leased_attempt_sql,
    lock_running_attempt,
)
from cloud_agent.storage._sql.sandbox import (
    FILES_READY_SQL,
    WORKSPACE_READY_SQL,
    fence_sandbox_start,
    read_terminal_control_route,
)
from cloud_agent.storage._sql.sandbox_transitions import RECORD_TERMINAL_OBSERVATION_GROUP_SQL
from cloud_agent.storage._sql.terminal_replay import (
    page as terminal_replay_page,
)
from cloud_agent.storage.repositories.sandbox._common import SandboxRepositoryBase

if TYPE_CHECKING:
    from datetime import datetime

    from cloud_agent.ports.sandbox import TerminalControlRoute


class WorkspaceMixin(SandboxRepositoryBase, SandboxRepository):
    """Fence workspace and terminal access to a chat's sandbox."""

    @override
    async def thread_workspace_ready(self, *, thread_id: str) -> bool:
        return await self._member_is(WORKSPACE_READY_SQL, thread_id)

    @override
    async def thread_files_ready(self, *, thread_id: str) -> bool:
        return await self._member_is(FILES_READY_SQL, thread_id)

    async def _member_is(self, ready: str, thread_id: str) -> bool:
        async with self._pool.acquire() as conn:
            return bool(
                await conn.fetchval(
                    f"""
                    SELECT {ready}
                    FROM agent_thread_sandbox_memberships m
                    JOIN agent_sandboxes g ON g.id = m.sandbox_id
                    WHERE m.thread_id = $1
                    """,
                    thread_id,
                )
            )

    @override
    async def host_advertises(self, *, host: str, capability: str) -> bool:
        async with self._pool.acquire() as conn:
            found = await conn.fetchval(
                "SELECT capabilities ? $2 FROM agent_runner_hosts WHERE host = $1", host, capability
            )
        return bool(found)

    @override
    async def terminal_control_route(
        self, *, job_id: str, user_id: str
    ) -> TerminalControlRoute | None:
        async with self._pool.acquire() as conn:
            return await read_terminal_control_route(conn, job_id=job_id, user_id=user_id)

    @override
    async def fence_terminal_workspace(
        self,
        *,
        attempt_id: int,
        lease_generation: int,
    ) -> bool:
        async with self._pool.acquire() as conn, conn.transaction():
            if not await lock_running_attempt(
                conn, attempt_id, lease_generation, LockMode.UPDATE
            ) or not await attempt_lease_is_live(conn, attempt_id):
                return False
            result = await conn.execute(
                f"""
                UPDATE agent_attempts
                SET terminal_ready = FALSE
                WHERE {leased_attempt_sql("$1", "$2", alias="")}
                """,
                attempt_id,
                lease_generation,
            )
        return result == "UPDATE 1"

    @override
    async def terminal_resume_page(
        self, *, after: tuple[datetime, str] | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        async with self._pool.acquire() as conn:
            return await terminal_replay_page(conn, after=after, limit=limit)

    @override
    async def mark_terminal_resume_complete(self, *, job_id: str) -> bool:
        async with self._pool.acquire() as conn:
            result = await conn.execute(
                """
                UPDATE agent_jobs
                SET terminal_resume_pending = FALSE
                WHERE id = $1
                  AND terminal_resume_pending = TRUE
                  AND state = ANY($2::text[])
                """,
                job_id,
                list(TERMINAL_STATES),
            )
        return result == "UPDATE 1"

    @override
    async def fence_workspace_start(
        self, *, thread_id: str, host: str, generation: int
    ) -> tuple[str, int | None] | None:
        async with self._pool.acquire() as conn, conn.transaction():
            sandbox_id = await conn.fetchval(
                "SELECT sandbox_id FROM agent_thread_sandbox_memberships WHERE thread_id = $1",
                thread_id,
            )
            if sandbox_id is None:
                return None
            return await fence_sandbox_start(
                conn, str(sandbox_id), host=host, generation=generation
            )

    @override
    async def record_terminal_observation(
        self,
        *,
        sandbox_id: str,
        host: str,
        generation: int,
        container_id: str,
        terminal_count: int,
    ) -> bool:
        if (
            isinstance(terminal_count, bool)
            or not isinstance(terminal_count, int)
            or not 0 <= terminal_count <= 4096
        ):
            raise ValueError("Invalid terminal count")
        async with self._pool.acquire() as conn:
            return bool(
                await conn.fetchval(
                    RECORD_TERMINAL_OBSERVATION_GROUP_SQL,
                    sandbox_id,
                    host,
                    generation,
                    container_id,
                    terminal_count,
                )
            )
