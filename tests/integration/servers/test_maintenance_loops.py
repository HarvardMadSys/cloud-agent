"""The loops of the control plane, run as the process runs them, on PostgreSQL."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import pytest
from tests.integration.servers.test_pending_message_queue import _OWNER, api as api

from cloud_agent.settings import integer_setting
from cloud_agent.workers.attempts import reap_expired_attempts
from cloud_agent.workers.recovery_maintenance import run_conversation_advance

if TYPE_CHECKING:
    from tests.integration.servers.test_pending_message_queue import Api

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def test_the_maintenance_loops_run_queue_and_staged_attachment_sweeps(api: Api, monkeypatch):
    """The sweeps are wired into the loops that run in production, not only callable."""
    claimed_upload = await api.store.attachments.create_attachment(
        user_id=_OWNER, path="claimed.txt", content=b"claimed", content_type="text/plain"
    )
    job = await api.create(attachment_ids=[claimed_upload["id"]])
    thread_id = job["thread_id"]
    claim = await api.claim(job["id"])
    pending_upload = await api.store.attachments.create_attachment(
        user_id=_OWNER, path="pending.txt", content=b"pending", content_type="text/plain"
    )
    sent = await api.send(thread_id, "waits for a decision", attachment_ids=[pending_upload["id"]])
    assert sent.status_code == 201, sent.text
    pending_message = sent.json()["pending"]
    abandoned_upload = await api.store.attachments.create_attachment(
        user_id=_OWNER, path="abandoned.txt", content=b"abandoned", content_type="text/plain"
    )
    async with api.pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_attempts SET lease_expires_at = NOW() - INTERVAL '1 second' "
            "WHERE id = $1",
            claim["attempt_id"],
        )
        await conn.execute(
            "UPDATE agent_job_attachments SET created_at = NOW() - INTERVAL '2 hours'"
        )

    # Eligible under the saved setting, not under the 24-hour default.
    monkeypatch.setattr(
        "cloud_agent.workers.attempts.integer_setting",
        lambda key: 1 if key == "attachments.staged_retention_hours" else integer_setting(key),
    )

    monkeypatch.setattr("cloud_agent.workers.recovery_maintenance.REAP_INTERVAL_S", 0.05)

    loops = [
        asyncio.create_task(
            reap_expired_attempts(api.store, interval_seconds=0.05, max_attempts=1)
        ),
        asyncio.create_task(
            run_conversation_advance(api.store, github_app=None, owners=api.owners)
        ),
    ]
    try:
        # Generous: one loop pass also reaps hosts, residencies and goals, and
        # a slow disk can make that pass take seconds.
        deadline = asyncio.get_running_loop().time() + 60
        while asyncio.get_running_loop().time() < deadline:
            # Both effects, because two loops make them: the sweep can
            # pause the queue before the reaper's pass reaches the purge.
            async with api.pool.acquire() as conn:
                purged = not await conn.fetchval(
                    "SELECT EXISTS (SELECT 1 FROM agent_job_attachments WHERE id = $1)",
                    abandoned_upload["id"],
                )
            if purged and (await api.queue(thread_id))["queue_paused_reason"] == "failed":
                break
            await asyncio.sleep(0.05)
    finally:
        for loop in loops:
            loop.cancel()
        for loop in loops:
            with pytest.raises(asyncio.CancelledError):
                await loop

    assert (await api.queue(thread_id))["queue_paused_reason"] == "failed"
    assert [turn["state"] for turn in await api.turns(thread_id)] == ["failed"]
    async with api.pool.acquire() as conn:
        attachments = await conn.fetch(
            "SELECT id, job_id, pending_message_id FROM agent_job_attachments ORDER BY id"
        )
    assert [dict(row) for row in attachments] == [
        {
            "id": claimed_upload["id"],
            "job_id": job["id"],
            "pending_message_id": None,
        },
        {
            "id": pending_upload["id"],
            "job_id": None,
            "pending_message_id": pending_message["id"],
        },
    ]
    assert abandoned_upload["id"] not in {row["id"] for row in attachments}
