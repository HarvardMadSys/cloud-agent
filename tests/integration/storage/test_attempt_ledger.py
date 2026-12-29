"""A dedicated test database, a job's usage reads over it, and residency fencing."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from tests.support.agent_jobs import (
    reserve_shared_chat as _reserve_shared_chat,
)
from tests.support.attempt_ledger import read_events, seed_attempt as _seed_attempt
from tests.support.follow_ups import append_follow_up

from cloud_agent.domain.attempt_totals import sum_tokens

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _residency(store: Storage, job: dict, claim: dict, sandbox: dict) -> dict:
    residency = await store.residency.establish_residency(
        thread_id=job["thread_id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        host="shared-runner",
        ttl_seconds=1800,
        sandbox_id=sandbox["sandbox_id"],
    )
    assert residency is not None
    return residency


async def _record(store: Storage, job: dict, claim: dict, sandbox: dict, residency: dict):
    return await store.sandbox.record_shared_thread_residency(
        thread_id=job["thread_id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        sandbox_id=sandbox["sandbox_id"],
        residency_generation=residency["generation"],
    )


async def test_a_stale_residency_generation_is_refused_at_record(ledger_store):
    """The lease has one row now; a host echoing another generation is fenced out."""
    job, claim, sandbox = await _reserve_shared_chat(ledger_store)
    residency = await _residency(ledger_store, job, claim, sandbox)
    stale = {**residency, "generation": residency["generation"] + 1}
    assert not await _record(ledger_store, job, claim, sandbox, stale)
    assert await _record(ledger_store, job, claim, sandbox, residency)


async def test_job_runtime_usage_includes_retries_but_excludes_other_turns(ledger_db, ledger_store):
    """The same response id in each attempt, and an output of 0 beside a text."""
    ended = datetime.now(UTC)
    job, first = await _seed_attempt(ledger_db, ledger_store, finished_at=ended)
    _, retry = await _seed_attempt(
        ledger_db, ledger_store, job=job, attempt_no=2, finished_at=ended
    )
    # A real second turn of the same thread: the schema ties a job's messages
    # and parent to its thread, so a job cannot simply be re-pointed.
    sibling = await append_follow_up(
        ledger_db, parent_job_id=job["id"], user_id=job["user_id"], prompt="a sibling turn"
    )
    assert sibling is not None and sibling.get("error") is None
    _, sibling_attempt = await _seed_attempt(
        ledger_db, ledger_store, job=sibling, finished_at=ended
    )
    async with ledger_db.acquire() as conn:
        for event_job, attempt_id, tokens, text in [
            (job["id"], first, 10, " \n\t"),
            (job["id"], retry, 20, "non-empty output"),
            (sibling["id"], sibling_attempt, 1000, "unrelated turn"),
        ]:
            await conn.execute(
                """
                INSERT INTO agent_job_events (job_id, attempt_id, seq, event_type, payload)
                VALUES ($1, $2, 1, 'message', $3::jsonb)
                """,
                event_job,
                attempt_id,
                json.dumps(
                    {
                        "text": text,
                        "input": {"large": "input"},
                        "content": "bulky transcript",
                        "usage_id": "same-id-distinct-attempt",
                        "usage_scope": "message",
                        "usage": {"input_tokens": tokens, "output_tokens": 0},
                    }
                ),
            )
    await read_events(ledger_store)
    turn = await ledger_store.trajectories.own_turn(job["id"], user_id=job["user_id"])
    assert turn is not None
    assert [attempt.id for attempt in turn.attempts] == [first, retry]
    tokens = sum_tokens(turn.attempts)
    assert (tokens.input_tokens, tokens.output_tokens) == (30, None)


async def test_usage_counts_in_each_place_an_agent_puts_it(ledger_db, ledger_store):
    """Beside an answer's blocks, as an event of its own, and as the total a retry ends with."""
    base = datetime.now(UTC) - timedelta(minutes=10)
    job, first = await _seed_attempt(
        ledger_db, ledger_store, started_at=base, finished_at=base + timedelta(seconds=60)
    )
    _, retry = await _seed_attempt(
        ledger_db,
        ledger_store,
        job=job,
        attempt_no=2,
        started_at=base + timedelta(seconds=90),
        finished_at=base + timedelta(seconds=120),
    )
    output = "x = 1\n" * 5000
    events = [
        (
            first,
            "message",
            {
                "text": "Looking.",
                "usage_id": "msg_1",
                "usage": {"input_tokens": 100, "output_tokens": 0, "cache_read_input_tokens": 50},
            },
        ),
        (
            first,
            "tool_use",
            {
                "name": "Edit",
                "id": "call-1",
                "input": {"file_path": "a.py"},
                "usage_id": "msg_1",
                "usage": {"input_tokens": 100, "output_tokens": 40, "cache_read_input_tokens": 50},
            },
        ),
        (
            first,
            "tool_result",
            {
                "tool_use_id": "call-1",
                "is_error": False,
                "content": "Updated.",
                "structured_output": {"filePath": "a.py", "originalFile": output},
            },
        ),
        (first, "tool_use", {"name": "Bash", "id": "call-2", "input": {"command": "pytest"}}),
        (
            first,
            "tool_result",
            {
                "tool_use_id": "call-2",
                "is_error": True,
                "content": "1 failed",
                "structured_output": {"stdout": output},
            },
        ),
        (
            first,
            "usage",
            {"input_tokens": 7, "output_tokens": 3, "cache_read_tokens": 1, "usage_id": "call_1"},
        ),
        (first, "thinking", {"text": "Nearly there.", "signature": output}),
        (
            first,
            "message",
            {
                "text": "Done.",
                "usage_id": "msg_2",
                "usage": {"input_tokens": 5, "output_tokens": 9},
            },
        ),
        (
            retry,
            "message",
            {
                "text": "Again.",
                "usage_id": "msg_1",
                "usage": {"input_tokens": 20, "output_tokens": 4},
            },
        ),
        (retry, "tool_use", {"name": "Read", "id": 7}),
        (
            retry,
            "tool_result",
            {"tool_use_id": 7, "is_error": 1, "structured_output": {"file": output}},
        ),
        (
            retry,
            "lifecycle",
            {
                "phase": "result",
                "usage_scope": "attempt",
                "usage": {"input_tokens": 30, "output_tokens": 8},
            },
        ),
    ]
    async with ledger_db.acquire() as conn:
        for n, (attempt_id, event_type, payload) in enumerate(events):
            await conn.execute(
                """
                INSERT INTO agent_job_events
                    (job_id, attempt_id, seq, event_type, payload, created_at)
                VALUES ($1, $2, $3, $4, $5::jsonb, $6)
                """,
                job["id"],
                attempt_id,
                n + 1,
                event_type,
                json.dumps(payload),
                base + timedelta(seconds=5 * n + 1),
            )
    await read_events(ledger_store)
    [ran, retried] = await ledger_store.trajectories.turn(job["id"])
    assert ran.totals is not None and retried.totals is not None
    assert (ran.totals.input_tokens, ran.totals.output_tokens) == (100 + 7 + 5, 40 + 3 + 9)
    assert (retried.totals.input_tokens, retried.totals.output_tokens) == (30, 8)
