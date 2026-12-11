"""Durable authority counters stay nonnegative, against Postgres."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import asyncpg
import pytest

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def test_authority_counters_reject_negative_values(job_pool, job_store) -> None:
    """GitLab refresh generations cannot move below their origin."""
    async with job_pool.acquire() as conn:
        connection_id = await conn.fetchval(
            """
            INSERT INTO agent_gitlab_connections (
                user_id, external_user_id, username, access_token_ciphertext,
                refresh_token_ciphertext, expires_at
            )
            VALUES ($1, 1, 'counter-constraints', 'access', 'refresh', $2)
            RETURNING id
            """,
            "counter-constraints-owner",
            datetime.now(UTC) + timedelta(hours=1),
        )

        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "UPDATE agent_gitlab_connections SET refresh_generation = -1 WHERE id = $1",
                connection_id,
            )
