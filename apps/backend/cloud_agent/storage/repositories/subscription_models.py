"""PostgreSQL storage for the models owners' own vendor sign-ins offer.

One row per owner and agent in ``agent_subscription_models``: what the
owner's signed-in CLI listed when a process of it last started. A host's
report is heard only from the attempt holding its job's live lease, for a job
that runs on that agent's subscription
(:meth:`PostgresSubscriptionModelRepository.record_listed_models`).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, override

from cloud_agent.ports.subscription_models import SubscriptionModelRepository
from cloud_agent.storage._sql.fences import leased_attempt_sql
from cloud_agent.storage._sql.hosts import LIVE_ATTEMPT_HOST
from cloud_agent_shared.subscriptions import subscription_source_id

if TYPE_CHECKING:
    from collections.abc import Sequence

    import asyncpg


class PostgresSubscriptionModelRepository(SubscriptionModelRepository):
    """Listed models in ``agent_subscription_models``."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    @override
    async def record_listed_models(
        self,
        *,
        job_id: str,
        attempt_id: int,
        lease_generation: int,
        runtime: str,
        models: Sequence[str],
    ) -> bool:
        async with self._pool.acquire() as conn:
            recorded = await conn.fetchval(
                f"""
                INSERT INTO agent_subscription_models (user_id, runtime, models)
                SELECT t.user_id, $4, $5::text[]
                FROM agent_attempts a
                JOIN agent_jobs j ON j.id = a.job_id
                JOIN agent_threads t ON t.id = j.thread_id
                WHERE {leased_attempt_sql("$2", "$3")}
                  AND j.id = $1 AND j.current_attempt_id = a.id AND j.state = 'running'
                  AND j.model_connection_id = $6
                  AND {LIVE_ATTEMPT_HOST}
                ON CONFLICT (user_id, runtime)
                DO UPDATE SET models = EXCLUDED.models, updated_at = NOW()
                RETURNING TRUE
                """,
                job_id,
                attempt_id,
                lease_generation,
                runtime,
                list(models),
                subscription_source_id(runtime),
            )
        return bool(recorded)

    @override
    async def listed_models(self, *, user_id: str) -> dict[str, tuple[str, ...]]:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT runtime, models FROM agent_subscription_models WHERE user_id = $1",
                user_id,
            )
        return {row["runtime"]: tuple(row["models"]) for row in rows}


__all__ = ["PostgresSubscriptionModelRepository"]
