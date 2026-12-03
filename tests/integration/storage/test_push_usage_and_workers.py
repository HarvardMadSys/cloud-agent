"""Usage, queue and approval hints, and the MCP relay's wake-up, on Postgres.

Migration ``0032``. Owners' tabs are told, by job or conversation, when usage,
the message queue or a tool approval changed. Its publication hints and the
wake-ups of the snapshot, publish and ledger workers went with those workers:
``0132`` and ``0133`` drop them. Negative answers are made exact with a
sentinel: Postgres delivers notifications in commit order, so if the sentinel
sent afterwards is the next one heard, nothing was sent before it.
"""

from __future__ import annotations

import asyncio
import json

import asyncpg
import pytest
from tests.integration.storage.test_agent_job_store import _claim, _create_job
from tests.support.db import db_config
from tests.support.mcp_connections import connect as _connect, invocation as _invocation
from tests.support.migrations import apply_migrations, downgrade_to
from tests.support.usage import job_usage_inputs, rollups_from_events

from cloud_agent.workers.mcp_decision_signal import CHANNEL as DECISIONS
from cloud_agent.workers.owner_change_signal import CHANNEL as OWNER

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_SENTINEL = "sentinel"
#: The channel ``0032``'s triggers woke the control plane's background workers
#: on, until ``0133`` dropped them with the workers.
BACKGROUND = "agent_background_work"


class Heard:
    """A connection listening on one channel, and what it has heard so far."""

    def __init__(self, connection: asyncpg.Connection, channel: str) -> None:
        self.connection = connection
        self.channel = channel
        self.payloads: asyncio.Queue[str] = asyncio.Queue()

    async def next(self) -> str:
        return await asyncio.wait_for(self.payloads.get(), 5)

    async def until_quiet(self, pool) -> list[str]:
        """Everything heard before a sentinel sent now, in order."""
        async with pool.acquire() as conn:
            await conn.execute("SELECT pg_notify($1, $2)", self.channel, _SENTINEL)
        heard = []
        while (payload := await self.next()) != _SENTINEL:
            heard.append(payload)
        return heard


async def _listen(channel: str) -> Heard:
    heard = Heard(await asyncpg.connect(**db_config()), channel)
    await heard.connection.add_listener(
        channel, lambda _c, _pid, _channel, payload: heard.payloads.put_nowait(payload)
    )
    return heard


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
    job_store, job_pool, monkeypatch
):
    """A tab keeps the newer of a usage it read and one it was pushed, by version.

    The read is one ``REPEATABLE READ`` snapshot: a commit that lands while it
    reads is not half in it. Its version is greater than an earlier read's once
    anything was committed between them, and no read sees another owner's job.
    """
    from cloud_agent.storage.repositories import ledger as ledger_repository

    job = await _create_job(job_store)
    claim = await _claim(job_store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None
    first = await job_store.ledger.job_usage_reads(job_id=job["id"], user_id=job["user_id"])
    assert first is not None
    assert first["job"]["state"] == "running" and first["job"]["runtime"] == job["runtime"]
    assert set(first) == {"job", "rollups", "version"}
    inputs = await job_usage_inputs(job_pool, job_id=job["id"])
    assert first["rollups"] == rollups_from_events(inputs["events"])
    assert await job_store.ledger.job_usage_reads(job_id=job["id"], user_id="someone-else") is None

    # A usage event lands while the read is under way, after its first
    # statement: it is not in it.
    real_rollups = ledger_repository.read_job_rollups

    async def a_commit_lands_first(conn, job_id):
        async with job_pool.acquire() as other:
            await other.execute(
                "INSERT INTO agent_job_events (job_id, attempt_id, seq, event_type, payload) "
                "VALUES ($1, $2, 1, 'usage', '{\"input_tokens\": 9}'::jsonb)",
                job["id"],
                claim["attempt_id"],
            )
        return await real_rollups(conn, job_id)

    monkeypatch.setattr(ledger_repository, "read_job_rollups", a_commit_lands_first)
    during = await job_store.ledger.job_usage_reads(job_id=job["id"], user_id=job["user_id"])
    monkeypatch.setattr(ledger_repository, "read_job_rollups", real_rollups)
    assert during is not None
    assert during["rollups"] == [], "the event committed mid-read is not in it"
    assert during["version"] >= first["version"]

    after = await job_store.ledger.job_usage_reads(job_id=job["id"], user_id=job["user_id"])
    assert after is not None
    assert [(rollup.saw_usage, rollup.input_tokens) for rollup in after["rollups"]] == [(True, 9)]
    assert after["rollups"] == rollups_from_events(
        (await job_usage_inputs(job_pool, job_id=job["id"]))["events"]
    )
    assert after["version"] > during["version"], "it saw a commit the other did not"
    again = await job_store.ledger.job_usage_reads(job_id=job["id"], user_id=job["user_id"])
    assert again is not None and again["version"] >= after["version"]


async def test_the_queue_and_tool_approvals_tell_their_owner(job_store, job_pool):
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

        connection = await _connect(job_store, job["user_id"])
        invocation = await _invocation(job_store, job, connection)
        assert _owner_hints(await owner.until_quiet(job_pool), "mcp") == [
            (job["user_id"], job["id"])
        ]
        assert await job_store.mcp.decide_mcp_invocation(
            invocation_id=int(invocation["id"]), approve=True, decided_by=job["user_id"]
        )
        assert _owner_hints(await owner.until_quiet(job_pool), "mcp") == [
            (job["user_id"], job["id"])
        ]
    finally:
        await owner.connection.close()


async def test_a_held_call_leaving_pending_wakes_the_relay_holding_it(job_store, job_pool):
    """Approved, denied or expired, the relay's request for that call is told.

    What follows an approval is the relay's own doing, and is not announced.
    """
    job = await _create_job(job_store)
    connection = await _connect(job_store, job["user_id"])
    approved = await _invocation(job_store, job, connection)
    denied = await _invocation(job_store, job, connection)
    expired = await _invocation(job_store, job, connection)
    decisions = await _listen(DECISIONS)
    try:
        assert await job_store.mcp.decide_mcp_invocation(
            invocation_id=int(approved["id"]), approve=True, decided_by=job["user_id"]
        )
        assert await job_store.mcp.decide_mcp_invocation(
            invocation_id=int(denied["id"]), approve=False, decided_by=job["user_id"]
        )
        assert await job_store.mcp.expire_mcp_invocation(invocation_id=int(expired["id"]))
        assert await decisions.until_quiet(job_pool) == [
            str(approved["id"]),
            str(denied["id"]),
            str(expired["id"]),
        ]

        async with job_pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_mcp_invocations SET status = 'dispatching' WHERE id = $1",
                int(approved["id"]),
            )
        assert await decisions.until_quiet(job_pool) == []
    finally:
        await decisions.connection.close()


async def test_the_hints_and_wake_ups_go_with_a_downgrade_and_come_back(job_store, job_pool):
    config = db_config()
    # What 0032 made and stands at head: 0132, 0133 and 0135 dropped the rest.
    standing = {
        "agent_notify_owner",
        "agent_notify_queue_changed",
        "agent_notify_mcp_changed",
        "agent_notify_mcp_decided",
    }

    async def functions() -> set[str]:
        async with job_pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT proname FROM pg_proc WHERE proname IN ("
                "'agent_notify_owner', 'agent_notify_usage_changed', "
                "'agent_notify_queue_changed', 'agent_notify_mcp_changed', "
                "'agent_notify_publication_changed', 'agent_notify_background', "
                "'agent_notify_background_snapshot_state', 'agent_wake_background_from_trigger', "
                "'agent_notify_mcp_decided')"
            )
        return {row["proname"] for row in rows}

    assert await functions() == standing
    # Seed with the current writer before restoring the historical schema:
    # newer thread columns need not exist at the revision under test.
    job = await _create_job(job_store)
    try:
        downgrade_to(config, "0031_owner_change_notify")
        assert await functions() == set()
        background = await _listen(BACKGROUND)
        try:
            async with job_pool.acquire() as conn:
                await conn.execute(
                    "UPDATE agent_jobs SET state = 'cancelled' WHERE id = $1", job["id"]
                )
            assert await background.until_quiet(job_pool) == []
        finally:
            await background.connection.close()
    finally:
        apply_migrations(config)
    assert await functions() == standing
