"""A resent submission is the same submission; an administrator is a person.

Both halves: the key an owner sends with a create or a message returns what
that key already made, refuses the key under different content, and survives
two sends racing; and the audit trail carries who acted, not only from where.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import asyncpg
import pytest
from tests.support.agent_jobs import create_job as _create_job

from cloud_agent.domain.conversation_refusals import ClientRequestConflict
from cloud_agent.domain.requests import request_fingerprint

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


_CREATE = {"repo": "example-org/example-repo", "task_prompt": "fix the flaky test"}


async def test_a_resent_create_returns_the_job_the_first_send_made(job_pool, job_store: Storage):
    key = "submit-1"
    fingerprint = request_fingerprint("create", _CREATE)
    first = await _create_job(
        job_store, client_request_id=key, client_request_fingerprint=fingerprint
    )
    again = await _create_job(
        job_store, client_request_id=key, client_request_fingerprint=fingerprint
    )
    assert again["id"] == first["id"]
    assert again["thread_id"] == first["thread_id"]
    assert again["title"] == first["title"]
    async with job_pool.acquire() as conn:
        assert await conn.fetchval("SELECT COUNT(*) FROM agent_jobs") == 1
        assert await conn.fetchval("SELECT COUNT(*) FROM agent_threads") == 1


async def test_the_same_key_under_different_content_is_refused(job_pool, job_store: Storage):
    key = "submit-1"
    first = await _create_job(
        job_store,
        client_request_id=key,
        client_request_fingerprint=request_fingerprint("create", _CREATE),
    )
    with pytest.raises(ClientRequestConflict):
        await _create_job(
            job_store,
            task_prompt="fix the other test",
            client_request_id=key,
            client_request_fingerprint=request_fingerprint(
                "create", {**_CREATE, "task_prompt": "fix the other test"}
            ),
        )
    async with job_pool.acquire() as conn:
        assert await conn.fetch("SELECT id FROM agent_jobs") == [(first["id"],)]


async def test_keys_are_scoped_to_their_owner(job_store: Storage):
    fingerprint = request_fingerprint("create", _CREATE)
    mine = await _create_job(
        job_store, client_request_id="k", client_request_fingerprint=fingerprint
    )
    theirs = await _create_job(
        job_store, user_id="user-2", client_request_id="k", client_request_fingerprint=fingerprint
    )
    assert theirs["id"] != mine["id"]


async def test_two_sends_racing_produce_one_job(job_pool, job_store: Storage):
    fingerprint = request_fingerprint("create", _CREATE)
    results = await asyncio.gather(
        *[
            _create_job(job_store, client_request_id="race", client_request_fingerprint=fingerprint)
            for _ in range(6)
        ]
    )
    assert len({job["id"] for job in results}) == 1
    async with job_pool.acquire() as conn:
        assert await conn.fetchval("SELECT COUNT(*) FROM agent_jobs") == 1
        assert await conn.fetchval("SELECT COUNT(*) FROM agent_threads") == 1


async def test_a_resent_message_returns_what_the_first_send_made(job_pool, job_store: Storage):
    parent = await _create_job(job_store)
    payload = {"thread_id": parent["thread_id"], "prompt": "and then"}

    async def send(prompt: str, fingerprint: str) -> dict:
        return await job_store.pending_messages.submit_message(
            thread_id=parent["thread_id"],
            user_id="user-1",
            prompt=prompt,
            skill_ids=None,
            attachment_ids=None,
            model=None,
            reasoning_effort=None,
            client_request_id="turn-2",
            client_request_fingerprint=fingerprint,
        )

    fingerprint = request_fingerprint("thread_message", payload)
    first = await send("and then", fingerprint)
    again = await send("and then", fingerprint)
    assert again["message"]["id"] == first["message"]["id"]
    with pytest.raises(ClientRequestConflict):
        await send(
            "and then something else",
            request_fingerprint("thread_message", {**payload, "prompt": "and then something else"}),
        )
    async with job_pool.acquire() as conn:
        assert await conn.fetchval("SELECT COUNT(*) FROM agent_pending_messages") == 1


async def test_a_key_travels_with_its_fingerprint(job_pool, job_store: Storage):
    with pytest.raises(ValueError):
        await _create_job(job_store, client_request_id="alone")
    async with job_pool.acquire() as conn:
        job = await _create_job(job_store)
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "UPDATE agent_jobs SET client_request_id = 'alone' WHERE id = $1", job["id"]
            )


async def test_an_admin_action_records_who_acted(job_pool, job_store: Storage):
    row_id = await job_store.audit.record_admin_action(
        action="agent.runner_host.drain",
        actor_id="admin-7",
        admin_ip="203.0.113.9",
        details={"host": "runner-a"},
    )
    async with job_pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT actor_id, admin_ip, action FROM agent_admin_audit_log WHERE id = $1", row_id
        )
        assert dict(row) == {
            "actor_id": "admin-7",
            "admin_ip": "203.0.113.9",
            "action": "agent.runner_host.drain",
        }
        with pytest.raises(asyncpg.NotNullViolationError):
            await conn.execute(
                "INSERT INTO agent_admin_audit_log (action, admin_ip) VALUES ('x', '203.0.113.9')"
            )
