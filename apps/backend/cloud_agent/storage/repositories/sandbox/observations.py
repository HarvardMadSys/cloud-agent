"""Reconciling the Docker observations a host reports for its groups."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, override

import asyncpg

from cloud_agent.ports.sandbox import SandboxRepository
from cloud_agent.storage._sql.sandbox_observations import (
    observation_changes_nothing,
    observed_groups,
)
from cloud_agent.storage.deadlocks import retry_deadlock_victim
from cloud_agent.storage.repositories.sandbox import observation_chunks
from cloud_agent.storage.repositories.sandbox._common import (
    SandboxRepositoryBase,
    logger,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

#: The longest a chunk waits for any one lock. It holds up to 128 groups' rows,
#: so a writer holding one of them must not hold up the rest for longer; and in
#: a lock cycle the chunk gives up before Postgres looks for one.
_BOUND_LOCK_WAITS_SQL = "SET LOCAL lock_timeout = '50ms'"


class ObservationMixin(SandboxRepositoryBase, SandboxRepository):
    """Join a host's group observations with the durable group and members."""

    @override
    async def reconcile_thread_sandbox_observation(
        self, *, host: str, **observation: Any
    ) -> str | None:
        async with self._pool.acquire() as conn, conn.transaction():
            [answer] = await observation_chunks.reconcile_chunk(conn, host, [observation])
        return answer

    @override
    async def reconcile_thread_sandbox_observations(
        self, *, host: str, observations: Sequence[Mapping[str, Any]]
    ) -> list[str | None]:
        if not observations:
            return []
        async with self._pool.acquire() as conn:
            groups, members = await observed_groups(
                conn, [str(observation["sandbox_id"]) for observation in observations]
            )
        results: list[str | None] = [None] * len(observations)
        fenced: set[str] = set()
        chunk: list[tuple[int, Mapping[str, Any]]] = []

        async def reconcile_chunk() -> None:
            answers = await self._reconcile_running_chunk(
                host=host, observations=[observation for _, observation in chunk]
            )
            for (index, _), answer in zip(chunk, answers, strict=True):
                results[index] = answer
            chunk.clear()

        for index, observation in enumerate(observations):
            sandbox_id = str(observation["sandbox_id"])
            first = sandbox_id not in fenced
            if first and observation_changes_nothing(
                observation,
                host=host,
                group=groups.get(sandbox_id),
                members=members.get(sandbox_id, {}),
            ):
                continue
            fenced.add(sandbox_id)
            if first and observation["running"]:
                chunk.append((index, observation))
                if len(chunk) >= observation_chunks.RECONCILE_CHUNK_GROUPS:
                    await reconcile_chunk()
                continue
            if any(str(listed["sandbox_id"]) == sandbox_id for _, listed in chunk):
                await reconcile_chunk()
            results[index] = await self.reconcile_thread_sandbox_observation(
                host=host, **observation
            )
        if chunk:
            await reconcile_chunk()
        return results

    async def _reconcile_running_chunk(
        self, *, host: str, observations: Sequence[Mapping[str, Any]]
    ) -> list[str | None]:
        """Reconcile running containers of different groups in one fenced transaction.

        It runs again if Postgres picks it as a deadlock's victim. A lock it
        cannot take within 50 ms rolls it back, and its groups are reconciled
        in order, each in a fenced transaction of its own that waits for its
        locks.
        """

        async def reconcile() -> list[str | None]:
            async with self._pool.acquire() as conn, conn.transaction():
                await conn.execute(_BOUND_LOCK_WAITS_SQL)
                return await observation_chunks.reconcile_chunk(conn, host, observations)

        try:
            return await retry_deadlock_victim("reconcile_running_sandbox_observations", reconcile)
        except asyncpg.exceptions.LockNotAvailableError:
            logger.warning(
                "sandbox_observation_chunk_contended",
                exc_info=True,
                extra={
                    "event": "sandbox_observation_chunk_contended",
                    "groups": len(observations),
                },
            )
        return [
            await self.reconcile_thread_sandbox_observation(host=host, **observation)
            for observation in observations
        ]
