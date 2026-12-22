"""Conversations and usage seeded quickly, for the context and usage tests.

The first conversation a test needs is created through the store and the rest
copy its rows, so :func:`thread` makes a conversation of finished turns
cheaply. :func:`events` and :func:`claude` add usage events, and
:func:`bulk_history` spreads one-turn conversations over a span of days.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from tests.support.agent_jobs import create_job as _create_job

from cloud_agent.domain.thread_stats import ATTEMPT_ROLLUP_VERSION

OWNER = "context-owner"
OTHER = "context-other"
BASE = datetime(2026, 1, 5, 9, tzinfo=UTC)
#: The template conversation and the pool it was created over. Each test has a
#: pool of its own over a database emptied for it, so a template created over
#: any other pool is gone.
_TEMPLATE: dict[str, Any] = {}


async def _template(db, store) -> tuple[str, str]:
    """A conversation the store created, whose rows the seeds below copy.

    Copying a real row keeps every column the schema requires without this
    test restating them; each copy overrides only its identity and history.
    """
    if _TEMPLATE.get("db") is not db:
        job = await _create_job(store, user_id="context-template")
        _TEMPLATE.update(db=db, thread=job["thread_id"], job=job["id"])
    return _TEMPLATE["thread"], _TEMPLATE["job"]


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


async def thread(
    db,
    store,
    thread_id: str,
    *,
    user_id: str = OWNER,
    turns: int = 1,
    at: datetime = BASE,
) -> list[str]:
    """One conversation with ``turns`` turns, each one finished attempt."""
    template_thread, template_job = await _template(db, store)
    job_ids = []
    async with db.acquire() as conn:
        await conn.execute(
            _CLONE_THREAD_SQL, template_thread, thread_id, user_id, f"Title of {thread_id}"
        )
        parent = None
        for turn in range(1, turns + 1):
            job_id = f"{thread_id}-j{turn}"
            await conn.execute(
                _CLONE_JOB_SQL,
                template_job,
                job_id,
                thread_id,
                user_id,
                parent,
                turn,
                "p" * 400,
                at + timedelta(minutes=turn),
                "claude-code",
                "m",
            )
            await conn.execute(
                """
                INSERT INTO agent_attempts (job_id, thread_id, attempt_no, lease_owner,
                    lease_generation, lease_expires_at, status, started_at, finished_at)
                VALUES ($1, $2, 1, 'ctx-test', 1, NOW(), 'finished', $3, $3)
                """,
                job_id,
                thread_id,
                at + timedelta(minutes=turn),
            )
            parent = job_id
            job_ids.append(job_id)
    return job_ids


async def events(db, job_id: str, rows: list[tuple[str, dict]]) -> None:
    async with db.acquire() as conn:
        attempt_id, start = await conn.fetchrow(
            "SELECT a.id, COALESCE(MAX(e.seq), 0) FROM agent_attempts a"
            " LEFT JOIN agent_job_events e ON e.attempt_id = a.id"
            " WHERE a.job_id = $1 GROUP BY a.id",
            job_id,
        )
        for offset, (kind, payload) in enumerate(rows, start=1):
            await conn.execute(
                "INSERT INTO agent_job_events (job_id, attempt_id, seq, event_type, payload)"
                " VALUES ($1, $2, $3, $4, $5::jsonb)",
                job_id,
                attempt_id,
                start + offset,
                kind,
                json.dumps(payload),
            )


def claude(usage_id: str, cached: int, **extra) -> tuple[str, dict]:
    return (
        "message",
        {
            "text": "answer",
            "usage": {
                "input_tokens": 10,
                "cache_read_input_tokens": cached,
                "cache_creation_input_tokens": 0,
                "output_tokens": 5,
            },
            "usage_id": usage_id,
            **extra,
        },
    )


#: Tokens each bulk run's agent reported, as its attempt's cached rollup.
BULK_OUTPUT_TOKENS = 7


async def bulk_history(
    db, store, *, user_id: str, runs: int, span_days: int, reported: bool = False
) -> int:
    """``runs`` one-turn conversations spread over ``span_days``; their output tokens.

    With ``reported``, each attempt carries one event and the rollup the reducer
    keeps for it at that event, so the usage read reuses the cache rather than
    reducing ten thousand attempts. Without it the attempts have no events at
    all: nothing to profile, and no usage reported.
    """
    template_thread, template_job = await _template(db, store)
    rollup = {
        "tool_calls": 0,
        "failed_tool_calls": 0,
        "wall_seconds": 1.0,
        "tool_seconds": 0.0,
        "first_output_at": None,
        "input_tokens": 3,
        "output_tokens": BULK_OUTPUT_TOKENS,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "reasoning_tokens": None,
        "saw_usage": True,
        "produced_text": True,
        "rate_tokens": 0,
        "rate_seconds": 0.0,
        "disjoint_input_tokens": 3,
        "inclusive_input_tokens": 3,
    }
    async with db.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO agent_threads
            SELECT (jsonb_populate_record(NULL::agent_threads, to_jsonb(t) || jsonb_build_object(
                'id', $2 || '-t' || n, 'user_id', $2, 'title', 'bulk'))).*
            FROM agent_threads t, generate_series(1, $3) n WHERE t.id = $1
            """,
            template_thread,
            user_id,
            runs,
        )
        await conn.execute(
            """
            INSERT INTO agent_jobs
            SELECT (jsonb_populate_record(NULL::agent_jobs, to_jsonb(j) || jsonb_build_object(
                'id', $2 || '-j' || n, 'thread_id', $2 || '-t' || n, 'user_id', $2,
                'turn_no', 1, 'native_turn_no', 1, 'parent_job_id', NULL, 'state', 'succeeded',
                'current_attempt_id', NULL, 'runtime', 'codex', 'model', 'model-' || (n % 3),
                'created_at', $4::timestamptz + (n * ($5::double precision / $3)) * INTERVAL '1 day'
            ))).*
            FROM agent_jobs j, generate_series(1, $3) n WHERE j.id = $1
            """,
            template_job,
            user_id,
            runs,
            datetime.now(UTC) - timedelta(days=span_days + 5),
            float(span_days),
        )
        await conn.execute(
            """
            INSERT INTO agent_attempts (job_id, thread_id, attempt_no, lease_owner,
                lease_generation, lease_expires_at, status, started_at, finished_at)
            SELECT j.id, j.thread_id, 1, 'bulk', 1, NOW(), 'finished', j.created_at, j.created_at
            FROM agent_jobs j WHERE j.user_id = $1
            """,
            user_id,
        )
        if not reported:
            return 0
        await conn.execute(
            """
            INSERT INTO agent_job_events (job_id, attempt_id, seq, event_type, payload)
            SELECT a.job_id, a.id, 1, 'status', '{}'::jsonb
            FROM agent_attempts a JOIN agent_jobs j ON j.id = a.job_id WHERE j.user_id = $1
            """,
            user_id,
        )
        await conn.execute(
            """
            INSERT INTO agent_attempt_thread_stats (attempt_id, event_seq, reducer_version, rollup)
            SELECT a.id, 1, $2, $3::jsonb
            FROM agent_attempts a JOIN agent_jobs j ON j.id = a.job_id WHERE j.user_id = $1
            """,
            user_id,
            ATTEMPT_ROLLUP_VERSION,
            json.dumps(rollup),
        )
    return BULK_OUTPUT_TOKENS * runs
