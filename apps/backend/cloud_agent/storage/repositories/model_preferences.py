"""Postgres read of the model an owner last chose."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.schemas.model_preferences import ModelPreferenceView

if TYPE_CHECKING:
    import asyncpg


#: The model and connection of the newest turn the owner wrote. A Fork copies its
#: source's turns, and an automatic round runs on the model of the turn before it.
_LAST_TURN_SQL = (
    "SELECT model, model_connection_id FROM agent_jobs WHERE user_id = $1 "
    "AND fork_source_job_id IS NULL AND turn_source = 'human' ORDER BY created_at DESC LIMIT 1"
)


class PostgresModelPreferenceRepository:
    """Read where the newest turn an owner wrote ran, which a new task starts on."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Share the control plane's connection pool."""
        self._pool = pool

    async def get_model_preference(self, user_id: str) -> ModelPreferenceView:
        """Read the model and connection of the newest turn the owner wrote.

        Whether that turn has finished does not matter: a task in flight is
        still the model the owner chose most recently.
        """
        async with self._pool.acquire() as conn:
            last = await conn.fetchrow(_LAST_TURN_SQL, user_id)
        if last is None:
            return ModelPreferenceView()
        return ModelPreferenceView(
            last_model=last["model"], last_model_connection_id=last["model_connection_id"]
        )
