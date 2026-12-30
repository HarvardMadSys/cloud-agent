"""Conversations put straight into the database, for the tests of what is read of them.

The first one that a test needs is created through the store, and the rest copy its rows, so
:func:`add_turn` and :func:`add_attempt` make a conversation in any state cheaply. An attempt has
either the records it is given or the events that :func:`events` adds, which
``tests.support.attempt_ledger.read_events`` then converts. :func:`bulk_history` spreads one-turn
conversations over a span of days.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from tests.support.agent_jobs import create_job as _create_job

from cloud_agent.context.context_view import MAX_VIEW_POINTS, assemble_thread_context
from cloud_agent.domain.context_insights import ContextRange, InsightsFilters
from cloud_agent.storage._sql.trajectory import append_records
from cloud_agent_shared.trajectory.records import Open

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from cloud_agent.context.context_view import ThreadContextView
    from cloud_agent.domain.context_insights import ContextRanking, ContextSort, RankingPlace
    from cloud_agent_shared.trajectory.records import Record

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


async def _copy(db, table: str, template: str, **columns: Any) -> None:
    await db.execute(
        f"""
        INSERT INTO {table}
        SELECT (jsonb_populate_record(NULL::{table}, to_jsonb(t) || $2::jsonb)).*
        FROM {table} t WHERE t.id = $1
        """,
        template,
        json.dumps(columns, default=str),
    )


async def add_thread(db, store, thread_id: str, *, user_id: str = OWNER, **columns: Any) -> None:
    """A conversation without turns."""
    template, _ = await _template(db, store)
    told = {"id": thread_id, "user_id": user_id, "title": f"Title of {thread_id}"} | columns
    await _copy(db, "agent_threads", template, **told)


async def add_turn(
    db, store, thread_id: str, turn_no: int = 1, *, user_id: str = OWNER, **columns: Any
) -> str:
    """The turn ``turn_no`` of a conversation, without an attempt, and its id."""
    _, template = await _template(db, store)
    job_id = f"{thread_id}-j{turn_no}"
    told = {
        "id": job_id,
        "thread_id": thread_id,
        "user_id": user_id,
        "parent_job_id": f"{thread_id}-j{turn_no - 1}" if turn_no > 1 else None,
        "turn_no": turn_no,
        "native_turn_no": turn_no,
        "state": "succeeded",
        "task_prompt": "p" * 400,
        "created_at": BASE + timedelta(minutes=turn_no),
        "current_attempt_id": None,
        "runtime": "claude-code",
        "model": "m",
    }
    await _copy(db, "agent_jobs", template, **told | columns)
    return job_id


async def add_attempt(
    db,
    job_id: str,
    records: Sequence[Record] = (),
    *,
    at: datetime = BASE,
    over: bool = True,
) -> int:
    """The next attempt of a turn, with ``records``, and its id."""
    async with db.acquire() as conn, conn.transaction():
        attempt_id = await conn.fetchval(
            """
            INSERT INTO agent_attempts (job_id, thread_id, attempt_no, lease_owner,
                lease_generation, lease_expires_at, status, started_at, finished_at)
            SELECT id, thread_id, 1 + (SELECT COUNT(*) FROM agent_attempts WHERE job_id = $1),
                   'ctx-test', 1, NOW(), $2, $3, $4
            FROM agent_jobs WHERE id = $1
            RETURNING id
            """,
            job_id,
            "finished" if over else "running",
            at,
            at if over else None,
        )
        await append_records(conn, attempt_id, records)
    return attempt_id


def done(no: int, kind: Any, **known: Any) -> Open:
    """A span that is over when it is told."""
    return Open(no=no, kind=kind, state="done", **known)


def asked(
    no: int, size: int | None = None, *, facts: Mapping[str, Any] | None = None, **known: Any
) -> Open:
    """A request of ``size`` tokens, by the answer to it."""
    told = {} if size is None else {"prompt_tokens": size}
    return done(no, "answer", facts=told | dict(facts or {}), **known)


async def conversation(
    db,
    store,
    *turns: Sequence[Sequence[Record]],
    thread_id: str = "athr_rules",
    user_id: str = OWNER,
    at: datetime = BASE,
    **columns: Any,
) -> tuple[list[str], list[int]]:
    """A conversation whose turns, a minute apart, have attempts with these records.

    Returns the ids of the turns and those of the attempts.
    """
    await add_thread(db, store, thread_id, user_id=user_id, **columns)
    jobs, attempts = [], []
    for turn_no, told in enumerate(turns, start=1):
        began = at + timedelta(minutes=turn_no)
        asks = {"task_prompt": f"Prompt {turn_no}", "created_at": began}
        jobs.append(await add_turn(db, store, thread_id, turn_no, user_id=user_id, **asks))
        attempts += [await add_attempt(db, jobs[-1], records, at=began) for records in told]
    return jobs, attempts


async def thread(
    db, store, thread_id: str, *, user_id: str = OWNER, turns: int = 1, at: datetime = BASE
) -> list[str]:
    """One conversation with ``turns`` turns, each one finished attempt."""
    await add_thread(db, store, thread_id, user_id=user_id)
    job_ids = []
    for turn in range(1, turns + 1):
        asked = at + timedelta(minutes=turn)
        job_ids.append(
            await add_turn(db, store, thread_id, turn, user_id=user_id, created_at=asked)
        )
        await add_attempt(db, job_ids[-1], at=asked)
    return job_ids


async def view_of(store, job_id: str, *, user_id: str = OWNER) -> ThreadContextView:
    """The Context view of the conversation that has the turn ``job_id``."""
    read = await store.conversation_contexts.overview(
        job_id, user_id=user_id, newest=MAX_VIEW_POINTS
    )
    return assemble_thread_context(read, generated_at=datetime.now(UTC))


async def ranking(
    store,
    *,
    user_id: str = OWNER,
    since: datetime = BASE - timedelta(days=1),
    until: datetime = BASE + timedelta(days=1),
    sort: ContextSort = "recent",
    after: RankingPlace | None = None,
    limit: int = 25,
    **filters: Any,
) -> ContextRanking:
    """The owner's conversations with turns in the range, ranked."""
    chosen = ContextRange(user_id, since, until, InsightsFilters(**filters))
    return await store.context_insights.ranking(chosen, sort=sort, after=after, limit=limit)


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


#: Tokens each bulk run's agent reported, as its attempt's kept totals.
BULK_OUTPUT_TOKENS = 7


async def bulk_history(
    db, store, *, user_id: str, runs: int, span_days: int, reported: bool = False
) -> int:
    """``runs`` one-turn conversations spread over ``span_days``; their output tokens.

    With ``reported``, each attempt has one event and its totals. Without it the attempts have no
    events at all: nothing to profile, and no usage reported.
    """
    template_thread, template_job = await _template(db, store)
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
            INSERT INTO agent_attempt_totals (
                attempt_id, tool_calls, failed_tool_calls, untimed_tool_calls, tools_ms,
                tools_exact, recorded_ms, prompt_tokens, input_tokens, output_tokens)
            SELECT a.id, 0, 0, 0, 0, FALSE, 1000, 3, 3, $2
            FROM agent_attempts a JOIN agent_jobs j ON j.id = a.job_id WHERE j.user_id = $1
            """,
            user_id,
            BULK_OUTPUT_TOKENS,
        )
    return BULK_OUTPUT_TOKENS * runs
