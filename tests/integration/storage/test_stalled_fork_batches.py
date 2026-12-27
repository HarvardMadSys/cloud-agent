"""One pass of the reaper takes a limited number of stalled Forks, and the next ones the rest."""

from __future__ import annotations

import json
from typing import Any

import pytest
from tests.support.agent_jobs import reserve_shared_chat
from tests.support.session_forks import run_turn

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _copy(pool: Any, table: str, row_id: str, **changed: Any) -> None:
    await pool.execute(
        f"INSERT INTO {table} SELECT (jsonb_populate_record(t, $2::jsonb)).* "
        f"FROM {table} t WHERE id = $1",
        row_id,
        json.dumps(changed),
    )


async def test_every_stalled_fork_gets_its_turn_although_none_is_ever_finished(
    job_store, job_pool, monkeypatch
):
    monkeypatch.setattr("cloud_agent.storage.repositories.session_fork._STALLED_BATCH", 1)
    job, claim, sandbox = await reserve_shared_chat(job_store)
    await run_turn(job_store, job, claim, sandbox)
    fork = await job_store.session_fork.prepare_session_fork(
        source_job_id=job["id"], user_id=job["user_id"], idempotency_key="fork"
    )
    # Copied by the host, and its chat never opened: what the reaper finalizes.
    await job_pool.execute("UPDATE agent_session_forks SET state = 'materialized'")
    for name in ("source", "target"):
        await _copy(job_pool, "agent_threads", fork[f"{name}_thread_id"], id=f"other-{name}")
    await _copy(
        job_pool,
        "agent_jobs",
        job["id"],
        id="other-job",
        thread_id="other-source",
        current_attempt_id=None,
    )
    await _copy(
        job_pool,
        "agent_session_forks",
        fork["id"],
        id="other-fork",
        idempotency_key="other",
        source_thread_id="other-source",
        source_job_id="other-job",
        target_thread_id="other-target",
        target_resident_slot_id=fork["target_resident_slot_id"] + 1,
    )

    taken = set()
    for _ in range(60):
        [stalled] = await job_store.session_fork.reap_stalled_session_forks(stall_seconds=0)
        taken.add(stalled["id"])
    assert taken == {fork["id"], "other-fork"}
