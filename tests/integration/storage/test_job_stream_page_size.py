"""A job stream's page ends by the size of its events too, and says whether more may follow."""

from __future__ import annotations

from typing import Any

import pytest
import pytest_asyncio
from tests.support.agent_jobs import claim_job, create_job

from cloud_agent.storage.assembly import Storage
from cloud_agent.storage.repositories.execution_queries import PostgresExecutionQueries

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_OWNER = "user-1"
#: What the payloads of a page may take before its last event.
_PAGE_BYTES = 1024 * 1024


@pytest_asyncio.fixture
async def store(db):
    """What this test needs, to create a job and claim it."""
    return Storage(db)


@pytest_asyncio.fixture
async def queries(db):
    """The capability under test, on the repository that owns it."""
    return PostgresExecutionQueries(db)


async def _stored(db: Any, store: Storage, text: str, repeats: list[int]) -> str:
    """A running job with one event for each of ``repeats``, which holds ``text`` that often."""
    job = await create_job(store, user_id=_OWNER)
    claim = await claim_job(store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None
    async with db.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO agent_job_events (job_id, attempt_id, seq, event_type, payload)
            SELECT $1, $2, n, 'tool_result', jsonb_build_object('n', n, 'output', repeat($3, times))
            FROM unnest($4::int[]) WITH ORDINALITY AS given(times, n)
            """,
            job["id"],
            claim["attempt_id"],
            text,
            repeats,
        )
    return str(job["id"])


async def _pages(
    queries: PostgresExecutionQueries, job_id: str, limit: int = 100
) -> list[list[dict[str, Any]]]:
    """Every page, each read after the last event of the one before."""
    pages: list[list[dict[str, Any]]] = []
    cursor, more = 0, True
    while more:
        read = await queries.job_stream_page(
            job_id=job_id, user_id=_OWNER, after_id=cursor, limit=limit
        )
        assert read is not None
        events, _, more = read
        pages.append(events)
        cursor = events[-1]["id"] if events else cursor
    return pages


async def _assert_all_in_order(db: Any, pages: list[list[dict[str, Any]]], job_id: str) -> None:
    async with db.acquire() as conn:
        stored = await conn.fetch(
            "SELECT id, payload FROM agent_job_events WHERE job_id = $1 ORDER BY id", job_id
        )
    read = [(event["id"], event["payload_json"]) for page in pages for event in page]
    assert read == [tuple(row) for row in stored]


def _bytes(events: list[dict[str, Any]]) -> int:
    return sum(len(event["payload_json"].encode()) for event in events)


async def test_large_events_come_in_smaller_pages(
    db, store: Storage, queries: PostgresExecutionQueries
) -> None:
    job_id = await _stored(db, store, "界", [80_000] * 40)

    pages = await _pages(queries, job_id)

    assert [len(page) for page in pages] == [5] * 8 + [0]
    assert all(_bytes(page[:-1]) < _PAGE_BYTES for page in pages)
    await _assert_all_in_order(db, pages, job_id)


async def test_an_event_larger_than_a_page_comes_as_the_last_of_one(
    db, store: Storage, queries: PostgresExecutionQueries
) -> None:
    job_id = await _stored(db, store, "x", [10, 2 * _PAGE_BYTES, 2 * _PAGE_BYTES, 10])

    pages = await _pages(queries, job_id)

    assert [len(page) for page in pages] == [2, 1, 1]
    await _assert_all_in_order(db, pages, job_id)


async def test_small_events_fill_a_page_by_their_number(
    db, store: Storage, queries: PostgresExecutionQueries
) -> None:
    job_id = await _stored(db, store, "x", [100] * 250)

    pages = await _pages(queries, job_id)

    assert [len(page) for page in pages] == [100, 100, 50]
    await _assert_all_in_order(db, pages, job_id)
