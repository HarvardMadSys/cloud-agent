"""Persist native Messages connections and keep Claude follow-ups on their source."""

from __future__ import annotations

import pytest
from tests.support.agent_jobs import create_job as _create_job
from tests.support.follow_ups import append_follow_up
from tests.support.model_connections import OTHER_OWNER_ID, OWNER_ID, admit_owner

from cloud_agent.application.models.model_connections import new_connection_id

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


def _verified(*protocols: str) -> dict:
    return {
        "checked_at": "2026-10-28T00:00:00+00:00",
        "protocols": {p: {"status": "supported", "category": "supported"} for p in protocols},
    }


@pytest.mark.parametrize(
    "protocols",
    [
        ("anthropic_messages",),
        ("chat_completions", "responses", "anthropic_messages"),
    ],
)
async def test_messages_connection_survives_storage_and_claude_follow_up(
    job_pool, job_store, protocols
):
    await admit_owner(job_store, OWNER_ID)
    source = await job_store.model_connections.create_model_connection(
        user_id=OWNER_ID,
        values={
            "id": new_connection_id(),
            "name": "Native Messages",
            "base_url": "https://provider.example/anthropic/v1",
            "models": ["fixture-claude"],
            "api_key_ciphertext": "fixture-encrypted-key",
            "model_checks": {"fixture-claude": _verified(*protocols)},
        },
    )
    stored = await job_store.model_connections.get_model_connection(
        user_id=OWNER_ID, connection_id=source["id"]
    )
    assert stored["model_checks"]["fixture-claude"] == {**_verified(*protocols), "revision": 1}
    assert (
        await job_store.model_connections.get_model_connection(
            user_id=OTHER_OWNER_ID, connection_id=source["id"]
        )
        is None
    )
    first = await _create_job(
        job_store,
        user_id=OWNER_ID,
        runtime="claude-code",
        model="fixture-claude",
        model_connection_id=source["id"],
    )
    async with job_pool.acquire() as conn:
        await conn.execute("UPDATE agent_jobs SET state = 'cancelled' WHERE id = $1", first["id"])
    follow_up = await append_follow_up(
        job_pool, parent_job_id=first["id"], user_id=OWNER_ID, prompt="continue"
    )
    assert follow_up["runtime"] == "claude-code"
    assert follow_up["model"] == "fixture-claude"
    assert follow_up["model_connection_id"] == source["id"]
    assert follow_up["reasoning_effort"] is None
