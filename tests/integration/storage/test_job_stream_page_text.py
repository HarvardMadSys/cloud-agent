"""A job stream's page carries each payload as ``jsonb`` prints it, on one line.

The stream splices that text into its frames (``cloud_agent.api.threads``),
which is safe because ``jsonb`` prints a value on one line: its output function
escapes line feeds, carriage returns and every other control character inside
a string, and puts only ``", "`` and ``": "`` between tokens. The page reads
the column as stored, and asyncpg hands ``jsonb`` over as that text. What only
PostgreSQL can settle:

- **The page's text is the printed text.** Each payload the page returns is
  what ``payload::text``, the output function, prints for its row.
- **Written payloads come back on one line.** Whatever a string holds, the
  page's text holds no line break, decodes to the payload as written, and its
  frame is one event carrying what the old rendering sent.
- **The column prints the text again.** A row whose payload was given as JSON
  text with line breaks between its tokens, by a writer that is not the store
  (which casts to ``jsonb`` itself), comes back on one line, in ``jsonb``'s
  form. A ``json`` column would keep the text as given, and fail this.
- **Every character.** A key and a value holding each code point from U+0001
  to U+FFFF, surrogates aside, and characters from the astral planes.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
import pytest_asyncio
from tests.support.agent_jobs import claim_job, create_job
from tests.support.db import db as db
from tests.support.job_stream_frames import PAYLOADS, assert_one_event_as_before

from cloud_agent.api import threads
from cloud_agent.storage.assembly import Storage
from cloud_agent.storage.repositories.execution_queries import PostgresExecutionQueries

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_OWNER = "user-1"


@pytest_asyncio.fixture
async def store(db):
    """What this test needs, to create a job, claim it and append."""
    return Storage(db)


@pytest_asyncio.fixture
async def queries(db):
    """The capability under test, on the repository that owns it."""
    return PostgresExecutionQueries(db)


async def _claimed(store: Storage) -> tuple[dict[str, Any], dict[str, Any]]:
    job = await create_job(store, user_id=_OWNER)
    claim = await claim_job(store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None
    return job, claim


async def _read(db: Any, queries: PostgresExecutionQueries, job_id: str) -> list[Any]:
    """Each event as the stream's page reads it, beside the event list's decoded read."""
    page = await queries.job_stream_page(job_id=job_id, user_id=_OWNER, after_id=0, limit=500)
    assert page is not None
    listed = await queries.list_events_after(job_id=job_id)
    assert [event["id"] for event in page[0]] == [event["id"] for event in listed]
    async with db.acquire() as conn:
        printed = await conn.fetch(
            "SELECT id, payload::text FROM agent_job_events WHERE job_id = $1 ORDER BY id",
            job_id,
        )
    assert [(event["id"], event["payload_json"]) for event in page[0]] == [
        tuple(row) for row in printed
    ]
    return list(zip(page[0], listed, strict=True))


def _assert_one_line_and_framed_as_before(
    event: dict[str, Any], listed: dict[str, Any], written: Any
) -> None:
    text = event["payload_json"]
    if written is None:
        assert text is None
    else:
        assert "\n" not in text
        assert "\r" not in text
        assert json.loads(text) == written
    frame = threads._sse_frame(event)
    assert_one_event_as_before(frame, event, listed["payload"], name="tool_result")


async def test_written_payloads_come_back_on_one_line_and_framed_as_before(
    db, store: Storage, queries: PostgresExecutionQueries
) -> None:
    job, claim = await _claimed(store)
    for payload in PAYLOADS.values():
        await store.attempt_commands.append_event(
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"],
            event_type="tool_result",
            payload=payload,
        )

    read = await _read(db, queries, job["id"])

    for (event, listed), written in zip(read, PAYLOADS.values(), strict=True):
        _assert_one_line_and_framed_as_before(event, listed, written)


async def test_line_breaks_between_tokens_come_back_as_jsonb_prints_them(
    db, store: Storage, queries: PostgresExecutionQueries
) -> None:
    job, claim = await _claimed(store)
    given = '{\r\n  "text": "a\\nb",\n  "list": [\r 1,\n 2\r\n  ]\n}'
    async with db.acquire() as conn:
        # The parameter takes the column's type: nothing here casts to jsonb.
        await conn.execute(
            "INSERT INTO agent_job_events (job_id, attempt_id, seq, event_type, payload) "
            "VALUES ($1, $2, 1, 'tool_result', $3)",
            job["id"],
            claim["attempt_id"],
            given,
        )

    ((event, listed),) = await _read(db, queries, job["id"])

    assert event["payload_json"] == '{"list": [1, 2], "text": "a\\nb"}'
    _assert_one_line_and_framed_as_before(event, listed, json.loads(given))


async def test_every_character_comes_back_as_itself_or_escaped(
    db, store: Storage, queries: PostgresExecutionQueries
) -> None:
    every = "".join(chr(code) for code in range(1, 0x10000) if not 0xD800 <= code <= 0xDFFF)
    every += "\U00010000\U0001f600\U0010ffff"
    payload = {every: every}
    job, claim = await _claimed(store)
    await store.attempt_commands.append_event(
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        event_type="tool_result",
        payload=payload,
    )

    ((event, listed),) = await _read(db, queries, job["id"])

    _assert_one_line_and_framed_as_before(event, listed, payload)
