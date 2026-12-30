"""Turns from before the revision get the sizes of their texts, and what they carried."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

import asyncpg
import pytest
from tests.support.attempt_ledger import read_events
from tests.support.conversations import add_attempt, add_thread, add_turn, events
from tests.support.db import db_config
from tests.support.migrations import apply_migrations, downgrade_to

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_BEFORE = "0206_configuration_history_index"
_REVISION = "0207_context_totals"
_RECORDED = Path(__file__).parents[2] / "fixtures" / "trajectory_events"


async def _rows(statement: str) -> list[dict[str, Any]]:
    # A connection of its own: one of the pool remembers the columns that a revision changed.
    conn = await asyncpg.connect(**db_config())
    try:
        return [dict(row) for row in await conn.fetch(statement)]
    finally:
        await conn.close()


async def test_older_turns_get_their_sizes_once_they_are_read_again(
    mcp_pool, upgrade_store: Storage
) -> None:
    await add_thread(mcp_pool, upgrade_store, "athr_older")
    names = ("claude-code_background_work_and_two_results", "codex_plan_files_collab")
    for turn_no, name in enumerate(names, start=1):
        told = json.loads((_RECORDED / f"{name}.json").read_text())
        job = await add_turn(
            mcp_pool, upgrade_store, "athr_older", turn_no, runtime=told["runtime"]
        )
        await add_attempt(mcp_pool, job)
        rows = [(event["event_type"], event["payload"]) for event in told["events"]]
        await events(mcp_pool, job, rows)
    await read_events(upgrade_store)
    spans = "SELECT * FROM agent_spans ORDER BY attempt_id, no"
    totals = "SELECT * FROM agent_attempt_totals ORDER BY attempt_id"
    whole = [await _rows(spans), await _rows(totals)]
    assert any(span["output_estimate"] for span in whole[0])
    assert all(total["requests"] and json.loads(total["recorded"]) for total in whole[1])
    await mcp_pool.expire_connections()

    # As the release before this revision left them.
    downgrade_to(db_config(), _BEFORE)
    [older_span, *_], [older_total, *_] = await _rows(spans), await _rows(totals)
    assert not {"input_chars", "output_estimate"} & older_span.keys()
    assert not {"requests", "carried"} & older_total.keys()

    apply_migrations(db_config(), _REVISION)
    assert not any(span["output_chars"] for span in await _rows(spans))
    assert not any(total["requests"] for total in await _rows(totals))
    # The reader of today's release needs the revisions since, too.
    apply_migrations(db_config())
    await mcp_pool.expire_connections()
    await read_events(upgrade_store)
    assert [await _rows(spans), await _rows(totals)] == whole
