"""``0139_owner_wake_after_commit`` against Postgres.

An upload carrying the main agent's answer moves its conversation's
``updated_at``, and the conversation's owner trigger notified the owner's tabs
from inside the upload's transaction, which then took Postgres's notify lock at
commit. The trigger function now leaves out the one row the transaction names
in ``cloud_agent.owner_wake_after_commit``, whose owner the writer wakes after
its commit (``test_job_event_notify.py``). What has to hold:

* the named row is left out, and only it: every other conversation and job
  changed in the same transaction is notified as before;
* the setting ends with its transaction, so the connection's next
  transaction notifies that row again, the upload's own included;
* every other writer of a conversation (a rename, a pin, an append that does
  not wake after its commit) still notifies at commit;
* the downgrade notifies for every row again.

Negative answers are made exact with a sentinel: Postgres delivers
notifications in commit order, so if the sentinel sent afterwards is the next
one heard, nothing was sent before it.
"""

from __future__ import annotations

import json

import asyncpg
import pytest
from tests.support.agent_jobs import claim_job as _claim, create_job as _create_job
from tests.support.db import db_config
from tests.support.migrations import apply_migrations, downgrade_to
from tests.support.pg_listen import Heard, listen as _listen

from cloud_agent.bootstrap.lifespan import _release_as_is
from cloud_agent.ports.change_wakes import OWNER_CHANGES_CHANNEL
from cloud_agent.storage._sql.event_batches import append_attempt_events
from cloud_agent.storage._sql.events import OWNER_WAKE_AFTER_COMMIT
from cloud_agent.storage.assembly import Storage
from cloud_agent.workers.change_wakes import NotifyOutbox, ProcessWakes

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_BEFORE = "0138_settle_older_release_rows"
_SENTINEL = {"user": "sentinel", "kind": "job", "id": "sentinel"}
_ANSWER = ("message", {"text": "The fixture's clock is the culprit."})


async def _heard_until_quiet(heard: Heard, pool: asyncpg.Pool) -> list[tuple[str, str]]:
    """Every owner change heard before a sentinel sent now, as ``(kind, id)``, in order."""
    async with pool.acquire() as conn:
        await conn.execute("SELECT pg_notify($1, $2)", OWNER_CHANGES_CHANNEL, json.dumps(_SENTINEL))
    found = []
    while (change := json.loads(await heard.next())) != _SENTINEL:
        found.append((change["kind"], change["id"]))
    return found


async def _moved(conn: asyncpg.Connection, thread_id: str) -> None:
    """Move a conversation's ``updated_at``, as an answer's mirror and other writers do."""
    await conn.execute(
        "UPDATE agent_threads SET updated_at = clock_timestamp() WHERE id = $1", thread_id
    )


async def test_the_named_row_is_left_to_its_writer_and_every_other_row_notifies(
    job_store, job_pool
):
    named, other = await _create_job(job_store), await _create_job(job_store)
    owners = await _listen(OWNER_CHANGES_CHANNEL)
    try:
        await _heard_until_quiet(owners, job_pool)
        async with job_pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    "SELECT set_config($1, $2, true)",
                    OWNER_WAKE_AFTER_COMMIT,
                    f"thread:{named['thread_id']}",
                )
                await _moved(conn, named["thread_id"])
                await _moved(conn, other["thread_id"])
                await conn.execute(
                    "UPDATE agent_jobs SET detail = 'moved' WHERE id = $1", named["id"]
                )
            assert await _heard_until_quiet(owners, job_pool) == [
                ("thread", other["thread_id"]),
                ("job", named["id"]),
            ], "only the named conversation is left to its writer"

            # The setting ended with that transaction.
            async with conn.transaction():
                await _moved(conn, named["thread_id"])
            assert await _heard_until_quiet(owners, job_pool) == [("thread", named["thread_id"])]
    finally:
        await owners.connection.close()


async def test_the_upload_names_its_conversation_for_its_own_transaction_only(job_store, job_pool):
    """On the upload's own connection, the conversation's next writer notifies again.

    One connection for both, released as the service's pool releases it,
    without a ``RESET ALL``: a setting that outlived the upload would leave
    the rename's notification out too, and the owner's tabs would not hear of
    it.
    """
    job = await _create_job(job_store)
    claim = await _claim(job_store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None
    fence = {"attempt_id": claim["attempt_id"], "lease_generation": claim["lease_generation"]}
    single = await asyncpg.create_pool(**db_config(), min_size=1, max_size=1, reset=_release_as_is)
    owners = await _listen(OWNER_CHANGES_CHANNEL)
    try:
        held = Storage(single, wakes=ProcessWakes(NotifyOutbox()))
        await _heard_until_quiet(owners, job_pool)
        assert await held.attempt_commands.append_events(**fence, events=[(*_ANSWER, 1)])
        assert await _heard_until_quiet(owners, job_pool) == [], (
            "left to the upload, after its commit"
        )
        assert await held.conversation_commands.set_thread_title(
            job_id=job["id"], user_id=job["user_id"], title="The flaky test"
        )
        assert await _heard_until_quiet(owners, job_pool) == [("thread", job["thread_id"])]
    finally:
        await owners.connection.close()
        await single.close()


async def test_every_other_writer_of_a_conversation_still_notifies_at_commit(job_store, job_pool):
    """A rename, a pin, and an append that does not wake its owner after its commit."""
    job = await _create_job(job_store)
    claim = await _claim(job_store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None and claim["id"] == job["id"]
    owners = await _listen(OWNER_CHANGES_CHANNEL)
    try:
        await _heard_until_quiet(owners, job_pool)
        assert await job_store.conversation_commands.set_thread_title(
            job_id=job["id"], user_id=job["user_id"], title="The flaky test"
        )
        assert ("thread", job["thread_id"]) in await _heard_until_quiet(owners, job_pool)
        assert await job_store.conversation_commands.set_thread_pinned(
            job_id=job["id"], user_id=job["user_id"], pinned=True
        )
        assert ("thread", job["thread_id"]) in await _heard_until_quiet(owners, job_pool)

        async with job_pool.acquire() as conn, conn.transaction():
            stored = await append_attempt_events(
                conn,
                attempt_id=claim["attempt_id"],
                lease_generation=claim["lease_generation"],
                events=[(*_ANSWER, 1)],
            )
        assert stored is not None
        assert await _heard_until_quiet(owners, job_pool) == [("thread", job["thread_id"])], (
            "a caller that does not wake the owner itself leaves it to the trigger"
        )
    finally:
        await owners.connection.close()


async def test_a_downgrade_notifies_from_inside_the_upload_again(job_store, job_pool):
    """Without 0139 the trigger ignores the setting; the upload's answer notifies at commit.

    The store here holds its own wakes back, so whatever is heard came from
    the upload's transaction.
    """
    job = await _create_job(job_store)
    claim = await _claim(job_store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None
    fence = {"attempt_id": claim["attempt_id"], "lease_generation": claim["lease_generation"]}
    held = Storage(job_pool, wakes=ProcessWakes(NotifyOutbox()))
    owners = await _listen(OWNER_CHANGES_CHANNEL)
    config = db_config()
    try:
        await _heard_until_quiet(owners, job_pool)
        assert await held.attempt_commands.append_events(**fence, events=[(*_ANSWER, 1)])
        assert await _heard_until_quiet(owners, job_pool) == [], "0139 leaves it to the writer"
        try:
            downgrade_to(config, _BEFORE)
            assert await held.attempt_commands.append_events(**fence, events=[(*_ANSWER, 2)])
            assert await _heard_until_quiet(owners, job_pool) == [("thread", job["thread_id"])]
        finally:
            apply_migrations(config)
        assert await held.attempt_commands.append_events(**fence, events=[(*_ANSWER, 3)])
        assert await _heard_until_quiet(owners, job_pool) == []
    finally:
        await owners.connection.close()
