"""Usage and queue hints on Postgres.

Negative answers are exact: Postgres delivers notifications in commit order, so
if a sentinel sent afterwards is the next one heard, nothing was sent before it.
"""

from __future__ import annotations

import json

import pytest
from tests.support.agent_jobs import claim_job as _claim, create_job as _create_job
from tests.support.pg_listen import listen as _listen

from cloud_agent.domain.attempt_totals import sum_tokens
from cloud_agent.ports.change_wakes import OWNER_CHANGES_CHANNEL as OWNER
from cloud_agent.storage._sql.trajectory import append_records
from cloud_agent_shared.trajectory.records import Open

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


def _owner_hints(payloads: list[str], kind: str) -> list[tuple[str, str]]:
    found = [json.loads(payload) for payload in payloads]
    return [(item["user"], item["id"]) for item in found if item["kind"] == kind]


async def test_a_model_calls_usage_is_pushed_to_its_owner_when_it_is_stored(job_store, job_pool):
    """The agent's usage report is what the owner's tabs show; each one tells them at once."""
    job = await _create_job(job_store)
    claim = await _claim(job_store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None
    owner = await _listen(OWNER)
    try:
        # An event without usage changes nobody's usage.
        await job_store.attempt_commands.append_event(
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"],
            event_type="tool_result",
            payload={"content": "ok"},
        )
        assert _owner_hints(await owner.until_quiet(job_pool), "usage") == []

        # A model call's usage, nested (Claude) or as its own event (pi, Codex).
        await job_store.attempt_commands.append_event(
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"],
            event_type="message",
            payload={"text": "done", "usage": {"input_tokens": 3, "output_tokens": 1}},
        )
        assert _owner_hints(await owner.until_quiet(job_pool), "usage") == [
            (job["user_id"], job["id"])
        ]
        await job_store.attempt_commands.append_event(
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"],
            event_type="usage",
            payload={"input_tokens": 4, "output_tokens": 2, "usage_id": "codex:t:6"},
        )
        assert _owner_hints(await owner.until_quiet(job_pool), "usage") == [
            (job["user_id"], job["id"])
        ]
    finally:
        await owner.connection.close()


async def test_an_owners_usage_is_read_from_one_snapshot_whose_version_orders_it(
    job_store, job_pool
):
    """A tab keeps the newer of a usage it read and one it was pushed, by version.

    A read's version is that of the statement's snapshot, so it is greater than an earlier
    read's once anything was committed between them.
    """
    job = await _create_job(job_store)
    claim = await _claim(job_store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None
    fence = {name: claim[name] for name in ("attempt_id", "lease_generation")}

    async def read() -> tuple[int | None, str]:
        turn = await job_store.trajectories.own_turn(job["id"], user_id=job["user_id"])
        assert turn is not None
        return sum_tokens(turn.attempts).input_tokens, turn.version

    first = await read()
    assert first[0] is None
    assert await job_store.trajectories.own_turn(job["id"], user_id="someone-else") is None

    async with job_pool.acquire() as other, other.transaction():
        await append_records(
            other, claim["attempt_id"], [Open(no=1, kind="answer", facts={"input_tokens": 9})]
        )
        during = await read()
    assert during[0] is None, "what was not committed is not in it"
    assert during[1] >= first[1]

    after = await read()
    assert after[0] == 9
    assert after[1] > during[1], "it saw a commit the other did not"

    await job_store.attempt_commands.append_event(
        **fence, event_type="usage", payload={"input_tokens": 1, "usage_id": "codex:t:6"}
    )
    again = await read()
    assert again[1] > after[1]


async def test_the_queue_tells_its_owner(job_store, job_pool):
    job = await _create_job(job_store)
    owner = await _listen(OWNER)
    try:
        async with job_pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO agent_pending_messages (id, thread_id, user_id, state, prompt) "
                "VALUES ('apmsg_1', $1, $2, 'queued', 'and then the docs')",
                job["thread_id"],
                job["user_id"],
            )
            await conn.execute("UPDATE agent_pending_messages SET state = 'held'")
            await conn.execute("DELETE FROM agent_pending_messages")
        assert (
            _owner_hints(await owner.until_quiet(job_pool), "queue")
            == [(job["user_id"], job["thread_id"])] * 3
        )
    finally:
        await owner.connection.close()
