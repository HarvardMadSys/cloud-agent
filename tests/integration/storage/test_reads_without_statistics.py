"""Reads of a long conversation, whatever the planner takes the tables for.

Autovacuum can count a table while a transaction fills it. The planner takes it for empty until the
next count, and then a join that is not kept to its key reads the whole log for every span.
"""

from __future__ import annotations

import asyncio
import random
from contextlib import suppress
from datetime import UTC, datetime
from itertools import product
from typing import TYPE_CHECKING, TypeVar

import pytest
from tests.integration.storage.test_tool_calls import OWNER, conversation, log
from tests.support.context_story import Asked, Story

from cloud_agent.domain.trajectory import LogPlace

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_Read = TypeVar("_Read")

_TABLES = ("agent_jobs", "agent_attempts", "agent_spans", "agent_records")


async def _count(conn, *, empty: tuple[str, ...], values: bool) -> None:
    """Have the planner know the tables, but take ``empty`` for empty, or know no ``values``."""
    await conn.execute(f"ANALYZE {', '.join(_TABLES)}")
    if not values:
        await conn.execute(
            "DELETE FROM pg_statistic WHERE starelid = ANY($1::regclass[])", list(_TABLES)
        )
    await conn.execute(
        "UPDATE pg_class SET reltuples = 0 WHERE oid = ANY($1::regclass[])", list(empty)
    )


async def _within(
    seconds: float, read: Callable[..., Awaitable[_Read]], *args: object, **named: object
) -> _Read:
    """What ``read`` gives, once it takes no longer. A bad plan is slow each time, a stall is not."""
    for _ in range(2):
        with suppress(TimeoutError):
            async with asyncio.timeout(seconds):
                return await read(*args, **named)
    async with asyncio.timeout(seconds):
        return await read(*args, **named)


async def test_a_long_conversation_is_read_in_time(ledger_db, ledger_store) -> None:
    """By their keys, each read takes a fraction of a second. Otherwise some take five."""
    [turn] = await conversation(ledger_db, ledger_store)
    story = Story(random.Random(3), datetime(2026, 12, 1, tzinfo=UTC), steps=6_000)
    await log(ledger_db, turn, story.records)
    last = [told.no for told in story.told if isinstance(told, Asked)][-1]
    attempt = await ledger_db.fetchval("SELECT id FROM agent_attempts")
    mine = {"user_id": OWNER}
    contexts, tools = ledger_store.conversation_contexts, ledger_store.tool_calls
    logs = ledger_store.trajectories
    reads = []

    for empty, values in product(((), _TABLES[2:3], _TABLES[3:], _TABLES), (True, False)):
        await _count(ledger_db, empty=empty, values=values)
        assert await _within(3, contexts.overview, turn.job_id, **mine, newest=2_000)
        carried = await _within(3, contexts.carried, turn.job_id, **mine, first=0, last=2_000)
        request = await _within(
            3, contexts.request, turn.job_id, **mine, answer=(attempt, last), previews=300
        )
        commands = await _within(3, tools.commands, turn.job_id, **mine, limit=2_000, chars=100)
        calls = [told.call for told in commands.calls]
        # 0.02 s on a fast machine, and 1 s if it reads the log past the end of each call.
        outputs = await _within(0.5, tools.outputs, calls, **mine, chars=100)
        files = await _within(3, tools.file_calls, turn.job_id, **mine, limit=5_000)
        page = await _within(3, logs.page, job_id=turn.job_id, **mine, limit=2_000)
        # It reads a few records at a time, as a stream does, and so takes the longest.
        news = await _within(
            10, logs.news, job_id=turn.job_id, **mine, after=LogPlace(), limit=1_000
        )
        told = (carried.texts, request.previews, request.left_out, request.marks)
        reads.append((told, commands, outputs, files, page, news))

    assert all(read == reads[0] for read in reads)
    assert len(commands.calls) > 500
    assert len(files.calls) > 500
