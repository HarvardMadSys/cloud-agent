"""Conversations copied from a template, for the File Activity tests.

:func:`conversation` makes one with ``turns`` finished turns, for
:data:`OWNER` unless told otherwise; :data:`OTHER` is a second owner.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from tests.support.agent_jobs import create_job as _create_job

OWNER = "fa-owner"
OTHER = "fa-other"
#: The template conversation and the pool it was created over. Each test has a
#: pool of its own over a database emptied for it, so a template created over
#: any other pool is gone.
_TEMPLATE: dict[str, Any] = {}
_CLONE_THREAD_SQL = """
    INSERT INTO agent_threads
    SELECT (jsonb_populate_record(NULL::agent_threads, to_jsonb(t) || jsonb_build_object(
        'id', $2::text, 'user_id', $3::text, 'title', $4::text))).*
    FROM agent_threads t WHERE t.id = $1
"""
_CLONE_JOB_SQL = """
    INSERT INTO agent_jobs
    SELECT (jsonb_populate_record(NULL::agent_jobs, to_jsonb(j) || jsonb_build_object(
        'id', $2::text, 'thread_id', $3::text, 'user_id', $4::text, 'parent_job_id', $5::text,
        'turn_no', $6::int, 'native_turn_no', $6::int, 'state', 'succeeded',
        'task_prompt', $7::text, 'created_at', $8::timestamptz, 'current_attempt_id', NULL,
        'runtime', $9::text, 'model', $10::text))).*
    FROM agent_jobs j WHERE j.id = $1
"""


async def _template(db, store) -> tuple[str, str]:
    if _TEMPLATE.get("db") is not db:
        job = await _create_job(store, user_id="fa-template")
        _TEMPLATE.update(db=db, thread=job["thread_id"], job=job["id"])
    return _TEMPLATE["thread"], _TEMPLATE["job"]


async def conversation(
    db, store, thread_id: str, *, user_id: str = OWNER, turns: int = 1
) -> list[str]:
    """One conversation with ``turns`` turns, each one finished attempt."""
    template_thread, template_job = await _template(db, store)
    base = datetime.now(UTC) - timedelta(hours=2)
    job_ids: list[str] = []
    async with db.acquire() as conn:
        await conn.execute(
            _CLONE_THREAD_SQL, template_thread, thread_id, user_id, f"Title {thread_id}"
        )
        parent = None
        for turn in range(1, turns + 1):
            job_id = f"{thread_id}-j{turn}"
            at = base + timedelta(minutes=turn)
            await conn.execute(
                _CLONE_JOB_SQL,
                template_job,
                job_id,
                thread_id,
                user_id,
                parent,
                turn,
                "p",
                at,
                "claude-code",
                "m",
            )
            await conn.execute(
                """
                INSERT INTO agent_attempts (job_id, thread_id, attempt_no, lease_owner,
                    lease_generation, lease_expires_at, status, started_at, finished_at)
                VALUES ($1, $2, 1, 'fa-test', 1, NOW(), 'finished', $3, $3)
                """,
                job_id,
                thread_id,
                at,
            )
            parent = job_id
            job_ids.append(job_id)
    return job_ids
