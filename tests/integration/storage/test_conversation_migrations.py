"""Tests of the revisions that change conversations, turns and messages.

Each section holds the tests written for one revision, or for two or three that
change the same thing, under a heading that names them. The sections are in
revision order.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
import pytest
from tests.support.agent_jobs import (
    create_job as _create_job,
    reserve_shared_chat as _reserve_shared_chat,
)
from tests.support.db import db_config
from tests.support.migrations import apply_migrations, downgrade_to
from tests.support.pg_listen import listen as _listen
from tests.support.thread_history import history

from cloud_agent.schemas.admin_observability import RunFilters
from cloud_agent.storage.assembly import Storage
from cloud_agent.storage.repositories.admin.runs import PostgresAdminRunQueries
from cloud_agent.storage.repositories.admin.usage import PostgresAdminUsageQueries
from cloud_agent.workers.owner_change_signal import CHANNEL as OWNER

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

# Each test keeps the fixtures it was written against. The storage conftest
# says what each one sets up.


# ── Shared by more than one revision's tests ──────────────────────────

#: Enough history that reading all of it is the plan to avoid, one turn a minute.
_TURNS = 5000


# ── 0023_pending_messages ─────────────────────────────────────────────
# The pending-message queue's revision: additive on the way up, careful on the way down.

_PENDING_MESSAGES_BEFORE = "0022_goal_open_ended"
_PENDING_MESSAGES_THIS = "0023_pending_messages"


async def _rows(conn, table: str) -> list[dict]:
    return [dict(row) for row in await conn.fetch(f"SELECT * FROM {table} ORDER BY id")]


async def test_upgrade_adds_the_queue_without_touching_existing_rows(upgrade_store):
    job = await _create_job(upgrade_store)
    await upgrade_store.attachments.create_attachment(
        user_id=job["user_id"], path="notes.txt", content=b"notes", content_type="text/plain"
    )
    config = db_config()
    downgrade_to(config, _PENDING_MESSAGES_BEFORE)
    conn = await asyncpg.connect(**config)
    try:
        threads = await _rows(conn, "agent_threads")
        uploads = await _rows(conn, "agent_job_attachments")
        transcript = await _rows(conn, "agent_thread_messages")
    finally:
        await conn.close()

    apply_migrations(config, _PENDING_MESSAGES_THIS)
    conn = await asyncpg.connect(**config)
    try:
        # Every thread starts with a queue that is neither paused nor has acted
        # on any ending, and every upload is held by no message.
        assert await _rows(conn, "agent_threads") == [
            {**row, "queue_paused_reason": None, "queue_settled_job_id": None} for row in threads
        ]
        assert await _rows(conn, "agent_job_attachments") == [
            {**row, "pending_message_id": None} for row in uploads
        ]
        # Every existing transcript row is what it was: a prompt or a reply.
        assert transcript
        assert await _rows(conn, "agent_thread_messages") == [
            {**row, "mid_turn": False} for row in transcript
        ]
        # Positions come from one sequence, in insertion order.
        first = await conn.fetchval(
            "INSERT INTO agent_pending_messages (id, thread_id, user_id, state, prompt) "
            "VALUES ('apmsg_one', $1, $2, 'queued', 'first') RETURNING position",
            job["thread_id"],
            job["user_id"],
        )
        second = await conn.fetchval(
            "INSERT INTO agent_pending_messages (id, thread_id, user_id, state, prompt) "
            "VALUES ('apmsg_two', $1, $2, 'held', 'second') RETURNING position",
            job["thread_id"],
            job["user_id"],
        )
        assert second > first
    finally:
        await conn.close()


async def test_the_schema_refuses_what_the_queue_cannot_represent(upgrade_store):
    job = await _create_job(upgrade_store)
    config = db_config()
    conn = await asyncpg.connect(**config)
    try:
        refused = [
            # A state the queue does not have.
            (
                "INSERT INTO agent_pending_messages (id, thread_id, user_id, state, prompt) "
                "VALUES ('apmsg_bad', $1, $2, 'delivered', 'x')"
            ),
            # An empty message.
            (
                "INSERT INTO agent_pending_messages (id, thread_id, user_id, state, prompt) "
                "VALUES ('apmsg_bad', $1, $2, 'queued', '')"
            ),
            # A key without the fingerprint that says what it named.
            (
                "INSERT INTO agent_pending_messages "
                "(id, thread_id, user_id, state, prompt, client_request_id) "
                "VALUES ('apmsg_bad', $1, $2, 'queued', 'x', 'key-1')"
            ),
            # A pause reason nothing writes.
            (
                "UPDATE agent_threads SET queue_paused_reason = 'unknown' "
                "WHERE id = $1 AND user_id = $2"
            ),
        ]
        for statement in refused:
            with pytest.raises(asyncpg.CheckViolationError):
                await conn.execute(statement, job["thread_id"], job["user_id"])
        # A reply is never a message the owner sent into the turn.
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "INSERT INTO agent_thread_messages (thread_id, job_id, role, content, mid_turn) "
                "VALUES ($1, $2, 'assistant', 'x', TRUE)",
                job["thread_id"],
                job["id"],
            )
        # One prompt per turn, as before; a message sent into the running turn
        # is another user row of the same job, and there may be several.
        with pytest.raises(asyncpg.UniqueViolationError):
            await conn.execute(
                "INSERT INTO agent_thread_messages (thread_id, job_id, role, content) "
                "VALUES ($1, $2, 'user', 'a second prompt')",
                job["thread_id"],
                job["id"],
            )
        for text in ("also check the docs", "and the changelog"):
            await conn.execute(
                "INSERT INTO agent_thread_messages (thread_id, job_id, role, content, mid_turn) "
                "VALUES ($1, $2, 'user', $3, TRUE)",
                job["thread_id"],
                job["id"],
                text,
            )
        # One key per owner, across every conversation they have.
        await conn.execute(
            "INSERT INTO agent_pending_messages "
            "(id, thread_id, user_id, state, prompt, client_request_id, "
            " client_request_fingerprint) "
            "VALUES ('apmsg_key', $1, $2, 'queued', 'x', 'key-1', 'fp')",
            job["thread_id"],
            job["user_id"],
        )
        with pytest.raises(asyncpg.UniqueViolationError):
            await conn.execute(
                "INSERT INTO agent_pending_messages "
                "(id, thread_id, user_id, state, prompt, client_request_id, "
                " client_request_fingerprint) "
                "VALUES ('apmsg_key2', $1, $2, 'queued', 'y', 'key-1', 'fp2')",
                job["thread_id"],
                job["user_id"],
            )
    finally:
        await conn.close()


async def test_downgrade_refuses_to_drop_a_waiting_message_then_restores_the_schema(upgrade_store):
    job = await _create_job(upgrade_store)
    upload = await upgrade_store.attachments.create_attachment(
        user_id=job["user_id"], path="notes.txt", content=b"notes", content_type="text/plain"
    )
    config = db_config()
    downgrade_to(config, _PENDING_MESSAGES_BEFORE)
    conn = await asyncpg.connect(**config)
    try:
        threads = await _rows(conn, "agent_threads")
        uploads = await _rows(conn, "agent_job_attachments")
    finally:
        await conn.close()
    apply_migrations(config, _PENDING_MESSAGES_THIS)
    conn = await asyncpg.connect(**config)
    try:
        await conn.execute(
            "INSERT INTO agent_pending_messages (id, thread_id, user_id, state, prompt) "
            "VALUES ('apmsg_waiting', $1, $2, 'queued', 'still to send')",
            job["thread_id"],
            job["user_id"],
        )
        await conn.execute(
            "UPDATE agent_job_attachments SET pending_message_id = 'apmsg_waiting' WHERE id = $1",
            upload["id"],
        )
    finally:
        await conn.close()

    # A waiting message exists nowhere else: dropping it would lose what the
    # owner wrote without a word.
    with pytest.raises(Exception, match="Send or delete pending messages before downgrading"):
        downgrade_to(config, _PENDING_MESSAGES_BEFORE)

    conn = await asyncpg.connect(**config)
    try:
        assert await conn.fetchval("SELECT count(*) FROM agent_pending_messages") == 1
        # Deleting the message releases its upload back to staged.
        await conn.execute("DELETE FROM agent_pending_messages WHERE id = 'apmsg_waiting'")
        assert (
            await conn.fetchval(
                "SELECT pending_message_id FROM agent_job_attachments WHERE id = $1",
                upload["id"],
            )
            is None
        )
    finally:
        await conn.close()

    downgrade_to(config, _PENDING_MESSAGES_BEFORE)
    conn = await asyncpg.connect(**config)
    try:
        assert await _rows(conn, "agent_threads") == threads
        assert await _rows(conn, "agent_job_attachments") == uploads
        assert await conn.fetchval("SELECT to_regclass('agent_pending_messages')") is None
        assert (
            await conn.fetchval("SELECT to_regclass('agent_pending_message_position_seq')") is None
        )
    finally:
        await conn.close()
    apply_migrations(config)


async def test_downgrade_refuses_while_a_transcript_holds_a_message_sent_into_a_turn(upgrade_store):
    job = await _create_job(upgrade_store)
    config = db_config()
    conn = await asyncpg.connect(**config)
    try:
        await conn.execute(
            "INSERT INTO agent_thread_messages (thread_id, job_id, role, content, mid_turn) "
            "VALUES ($1, $2, 'user', 'also check the docs', TRUE)",
            job["thread_id"],
            job["id"],
        )
    finally:
        await conn.close()

    # The older schema allows one user row per job; this job has two, and
    # dropping one would rewrite a conversation the owner already had.
    with pytest.raises(Exception, match="messages sent into running turns"):
        downgrade_to(config, _PENDING_MESSAGES_BEFORE)

    conn = await asyncpg.connect(**config)
    try:
        await conn.execute("DELETE FROM agent_thread_messages WHERE mid_turn")
    finally:
        await conn.close()
    downgrade_to(config, _PENDING_MESSAGES_BEFORE)
    conn = await asyncpg.connect(**config)
    try:
        assert (
            await conn.fetchval(
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_name = 'agent_thread_messages' AND column_name = 'mid_turn'"
            )
            == 0
        )
        # The index is the one-user-row-per-job index again.
        with pytest.raises(asyncpg.UniqueViolationError):
            await conn.execute(
                "INSERT INTO agent_thread_messages (thread_id, job_id, role, content) "
                "VALUES ($1, $2, 'user', 'a second user row')",
                job["thread_id"],
                job["id"],
            )
    finally:
        await conn.close()
    apply_migrations(config)


# ── 0046_job_claim_retry ──────────────────────────────────────────────
# Claim retry eligibility upgrades over the merged upstream schema and data.


async def test_claim_retry_upgrade_preserves_existing_jobs_and_round_trips(job_store, job_pool):
    job = await _create_job(job_store)
    config = db_config()
    columns = "id, thread_id, user_id, state, task_prompt, metadata, current_attempt_id"
    async with job_pool.acquire() as conn:
        original = dict(
            await conn.fetchrow(f"SELECT {columns} FROM agent_jobs WHERE id=$1", job["id"])
        )
    try:
        downgrade_to(config, "0045_admin_sandbox_deletion")
        for _ in range(2):
            apply_migrations(config, "0046_job_claim_retry")
            async with job_pool.acquire() as conn:
                assert (
                    await conn.fetchval("SELECT version_num FROM alembic_version")
                    == "0046_job_claim_retry"
                )
                current = dict(
                    await conn.fetchrow(f"SELECT {columns} FROM agent_jobs WHERE id=$1", job["id"])
                )
                assert current == original
                assert (
                    await conn.fetchval(
                        "SELECT claim_retry_at FROM agent_jobs WHERE id=$1", job["id"]
                    )
                    is None
                )
                column = await conn.fetchrow(
                    "SELECT data_type, is_nullable FROM information_schema.columns "
                    "WHERE table_schema='public' AND table_name='agent_jobs' AND column_name='claim_retry_at'"
                )
                assert dict(column) == {
                    "data_type": "timestamp with time zone",
                    "is_nullable": "YES",
                }
            downgrade_to(config, "0045_admin_sandbox_deletion")
            async with job_pool.acquire() as conn:
                assert (
                    await conn.fetchval(
                        "SELECT COUNT(*) FROM information_schema.columns WHERE table_schema='public' "
                        "AND table_name='agent_jobs' AND column_name='claim_retry_at'"
                    )
                    == 0
                )
                assert (
                    dict(
                        await conn.fetchrow(
                            f"SELECT {columns} FROM agent_jobs WHERE id=$1", job["id"]
                        )
                    )
                    == original
                )
    finally:
        apply_migrations(config)


# ── 0048_sandbox_plugins ──────────────────────────────────────────────
# Sandbox plugin selections upgrade over existing chats and round-trip safely.

_SANDBOX_PLUGINS_BEFORE = "0047_user_memory"
_SANDBOX_PLUGINS_THIS = "0048_sandbox_plugins"


async def test_plugin_upgrade_defaults_and_rollback_preserve_existing_chats(upgrade_store):
    """Older writers can omit plugins; rollback removes only the new column."""
    job = await _create_job(upgrade_store, metadata={"origin": "test"})
    config = db_config()
    downgrade_to(config, _SANDBOX_PLUGINS_BEFORE)
    conn = await asyncpg.connect(**config)
    try:
        # A chat from before environments, with its own setup script.
        await conn.execute(
            "UPDATE agent_threads SET setup_script = 'npm ci' WHERE id = $1", job["thread_id"]
        )
        original_memory = dict(
            await conn.fetchrow(
                "INSERT INTO agent_user_memories (user_id, portrait, memories) "
                "VALUES ($1, $2::jsonb, $3::jsonb) RETURNING *",
                job["user_id"],
                json.dumps({"summary": "Prefers readable API tests."}),
                json.dumps([{"text": "Keep migration assertions precise."}]),
            )
        )
        original_thread = dict(
            await conn.fetchrow("SELECT * FROM agent_threads WHERE id = $1", job["thread_id"])
        )
        original_job = dict(
            await conn.fetchrow("SELECT * FROM agent_jobs WHERE id = $1", job["id"])
        )
    finally:
        await conn.close()

    apply_migrations(config, _SANDBOX_PLUGINS_THIS)
    conn = await asyncpg.connect(**config)
    try:
        assert (
            dict(
                await conn.fetchrow(
                    "SELECT * FROM agent_user_memories WHERE user_id = $1", job["user_id"]
                )
            )
            == original_memory
        )
        upgraded_thread = dict(
            await conn.fetchrow("SELECT * FROM agent_threads WHERE id = $1", job["thread_id"])
        )
        assert json.loads(upgraded_thread.pop("plugins")) == []
        assert upgraded_thread == original_thread
        assert dict(await conn.fetchrow("SELECT * FROM agent_jobs WHERE id = $1", job["id"])) == (
            original_job
        )
        column = await conn.fetchrow(
            "SELECT data_type, is_nullable, column_default FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'agent_threads' "
            "AND column_name = 'plugins'"
        )
        assert dict(column) == {
            "data_type": "jsonb",
            "is_nullable": "NO",
            "column_default": "'[]'::jsonb",
        }
        # This is the INSERT the preceding release's writer can still issue.
        legacy_thread = dict(
            await conn.fetchrow(
                "INSERT INTO agent_threads (id, user_id, repo, title, execution_profile) "
                "VALUES ('athread_legacy_plugins', 'user-1', 'owner/repo', 'Legacy chat', 'trusted-v1') "
                "RETURNING *"
            )
        )
        assert json.loads(legacy_thread.pop("plugins")) == []
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "UPDATE agent_threads SET plugins = '{}'::jsonb WHERE id = $1", job["thread_id"]
            )
        await conn.execute(
            "UPDATE agent_threads SET plugins = $2::jsonb WHERE id = $1",
            legacy_thread["id"],
            json.dumps([{"plugin": "reviewer@team-tools", "marketplace": "owner/repo"}]),
        )
        legacy_thread = dict(
            await conn.fetchrow("SELECT * FROM agent_threads WHERE id = $1", legacy_thread["id"])
        )
        assert json.loads(legacy_thread.pop("plugins")) == [
            {"plugin": "reviewer@team-tools", "marketplace": "owner/repo"}
        ]
    finally:
        await conn.close()

    downgrade_to(config, _SANDBOX_PLUGINS_BEFORE)
    conn = await asyncpg.connect(**config)
    try:
        assert (
            dict(
                await conn.fetchrow(
                    "SELECT * FROM agent_user_memories WHERE user_id = $1", job["user_id"]
                )
            )
            == original_memory
        )
        assert (
            dict(await conn.fetchrow("SELECT * FROM agent_threads WHERE id = $1", job["thread_id"]))
            == original_thread
        )
        assert dict(await conn.fetchrow("SELECT * FROM agent_jobs WHERE id = $1", job["id"])) == (
            original_job
        )
        assert (
            dict(
                await conn.fetchrow(
                    "SELECT * FROM agent_threads WHERE id = $1", legacy_thread["id"]
                )
            )
            == legacy_thread
        )
        assert (
            await conn.fetchval(
                "SELECT COUNT(*) FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = 'agent_threads' "
                "AND column_name = 'plugins'"
            )
            == 0
        )
    finally:
        await conn.close()
    apply_migrations(config)


# ── 0066_admin_job_listing_index ──────────────────────────────────────
# The admin listings read every owner's turns in creation order through an index.
#
# Without one, a listing with no owner filter scanned and sorted the whole job
# history on every page, under the admin reads' 5 s statement timeout. The plan
# checks run the statements the admin queries actually send, captured on the
# wire, so a later edit that stops the index from serving them fails here.

_ADMIN_JOB_LISTING_INDEX_BEFORE = "0065_environments"
_ADMIN_JOB_LISTING_INDEX_THIS = "0066_admin_job_listing_index"
_ADMIN_JOB_LISTING_INDEX = "idx_agent_jobs_created"


async def _admin_job_listing_index(pool) -> asyncpg.Record | None:
    """Whether the index exists, whether it is valid, and what it covers."""
    async with pool.acquire() as conn:
        return await conn.fetchrow(
            "SELECT i.indisvalid, pg_get_indexdef(i.indexrelid) AS definition "
            "FROM pg_index i WHERE i.indexrelid = to_regclass($1)",
            _ADMIN_JOB_LISTING_INDEX,
        )


async def test_admin_job_listing_index_an_interrupted_concurrent_build_is_replaced_by_a_valid_index(
    job_store, job_pool
):
    """A concurrent build that failed leaves an invalid index; the upgrade rebuilds it.

    ``IF NOT EXISTS`` would have kept the broken one, which the planner never
    uses, so the upgrade would have reported success over an index that does
    nothing.
    """
    config = db_config()
    try:
        # Seed while the current store matches the current schema. The rows
        # survive the downgrade; newer source columns deliberately do not.
        await _create_job(job_store)
        await _create_job(job_store)
        downgrade_to(config, _ADMIN_JOB_LISTING_INDEX_BEFORE)
        assert await _admin_job_listing_index(job_pool) is None
        # Two turns of one owner fail a unique build part-way, which is how an
        # interrupted ``CONCURRENTLY`` build leaves its index behind.
        async with job_pool.acquire() as conn:
            with pytest.raises(asyncpg.UniqueViolationError):
                await conn.execute(
                    f"CREATE UNIQUE INDEX CONCURRENTLY {_ADMIN_JOB_LISTING_INDEX} ON agent_jobs (user_id)"
                )
        leftover = await _admin_job_listing_index(job_pool)
        assert leftover is not None and leftover["indisvalid"] is False

        apply_migrations(config, _ADMIN_JOB_LISTING_INDEX_THIS)

        built = await _admin_job_listing_index(job_pool)
        assert built is not None and built["indisvalid"] is True
        assert built["definition"].endswith("USING btree (created_at DESC, id DESC)")

        downgrade_to(config, _ADMIN_JOB_LISTING_INDEX_BEFORE)
        assert await _admin_job_listing_index(job_pool) is None
    finally:
        apply_migrations(config)


async def _admin_job_listing_index_seed_history(pool) -> None:
    """``_TURNS`` single-turn conversations across many owners, one a minute."""
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO agent_threads
                (id, user_id, repo, title, title_source, setup_script, execution_profile)
            SELECT 'athr_hist_' || g, 'user-' || (g % 50), 'example-org/example-repo',
                   'history', 'fallback', NULL, 'trusted-v1'
            FROM generate_series(1, $1) g
            """,
            _TURNS,
        )
        await conn.execute(
            """
            INSERT INTO agent_jobs
                (id, thread_id, user_id, turn_no, task_prompt, runtime, model, state,
                 native_turn_no, created_at, updated_at)
            SELECT 'ajob_hist_' || g, 'athr_hist_' || g, 'user-' || (g % 50), 1, 'p',
                   'claude-code', 'glm-5.1', 'succeeded', 1,
                   NOW() - make_interval(mins => g), NOW()
            FROM generate_series(1, $1) g
            """,
            _TURNS,
        )
        await conn.execute("ANALYZE agent_threads")
        await conn.execute("ANALYZE agent_jobs")


async def _plan(pool, statement: Any) -> str:
    """The plan PostgreSQL chooses for one captured statement and its arguments."""
    async with pool.acquire() as conn:
        rows = await conn.fetch(f"EXPLAIN {statement.query}", *statement.args)
    return "\n".join(row[0] for row in rows)


async def test_the_admin_listings_read_the_window_through_the_index(job_store, job_pool):
    """Newest-first runs and the oldest-first usage cohort both walk the index."""
    await _admin_job_listing_index_seed_history(job_pool)
    captured: list[Any] = []

    async def capture_queries(conn: asyncpg.Connection) -> None:
        conn.add_query_logger(captured.append)

    listing_pool = await asyncpg.create_pool(
        **db_config(), min_size=1, max_size=1, init=capture_queries
    )
    now = datetime.now(UTC)
    since = now - timedelta(days=1)
    try:
        page = await PostgresAdminRunQueries(listing_pool).list_runs(
            filters=RunFilters(), since=since, until=now, cursor=None, limit=50
        )
        cohort, _ = await PostgresAdminUsageQueries(listing_pool).selection(
            since=since,
            until=now,
            user_id=None,
            model=None,
            runtime=None,
            repo=None,
            max_runs=_TURNS,
            max_attempts=_TURNS,
        )
    finally:
        await listing_pool.close()
    async with job_pool.acquire() as conn:
        in_window = await conn.fetchval(
            "SELECT count(*) FROM agent_jobs WHERE created_at >= $1 AND created_at < $2",
            since,
            now,
        )
    assert 50 < in_window < _TURNS
    assert len(page.runs) == 50 and page.next_cursor is not None
    assert len(cohort) == in_window

    (runs,) = [item for item in captured if "ORDER BY j.created_at DESC, j.id DESC" in item.query]
    (usage,) = [
        item
        for item in captured
        if "ORDER BY j.created_at, j.id" in item.query and "attempt_no" not in item.query
    ]
    for statement in (runs, usage):
        plan = await _plan(job_pool, statement)
        assert _ADMIN_JOB_LISTING_INDEX in plan, plan
        assert "Seq Scan on agent_jobs" not in plan, plan


# ── 0085_terminal_resume_index and 0103_terminal_resume_keyset ────────
# The terminal-resume replay finds its few marked turns through an index.
#
# Every maintenance pass, every thirty seconds, asks for the settled turns whose
# terminals still wait to be resumed. Nothing indexed the marker, so each pass
# read the whole job history to find a handful of rows. The plan check runs the
# statement the replay actually sends, captured on the wire, so a later edit
# that stops the index from serving it fails here.

_TERMINAL_RESUME_INDEX_BEFORE = "0084_host_removal_move_out"
_TERMINAL_RESUME_INDEX_THIS = "0085_terminal_resume_index"
_KEYSET_BEFORE = "0102_admin_sandbox_marker_order"
_KEYSET = "0103_terminal_resume_keyset"
_TERMINAL_RESUME_INDEX = "idx_agent_jobs_terminal_resume"
#: Settled turns still waiting for their terminals, oldest first.
_MARKED = ["ajob_hist_4000", "ajob_hist_2000", "ajob_hist_10"]


async def _terminal_resume_index(pool) -> asyncpg.Record | None:
    """Whether the index exists, whether it is valid, and what it covers."""
    async with pool.acquire() as conn:
        return await conn.fetchrow(
            "SELECT i.indisvalid, pg_get_indexdef(i.indexrelid) AS definition "
            "FROM pg_index i WHERE i.indexrelid = to_regclass($1)",
            _TERMINAL_RESUME_INDEX,
        )


async def test_terminal_resume_index_an_interrupted_concurrent_build_is_replaced_by_a_valid_index(
    job_store, job_pool
):
    """A concurrent build that failed leaves an invalid index; the upgrade rebuilds it."""
    config = db_config()
    try:
        # Seed while the current store matches the current schema. The rows
        # survive the downgrade; newer source columns deliberately do not.
        await _create_job(job_store)
        await _create_job(job_store)
        downgrade_to(config, _TERMINAL_RESUME_INDEX_BEFORE)
        assert await _terminal_resume_index(job_pool) is None
        # Two turns of one owner fail a unique build part-way, which is how an
        # interrupted ``CONCURRENTLY`` build leaves its index behind.
        async with job_pool.acquire() as conn:
            with pytest.raises(asyncpg.UniqueViolationError):
                await conn.execute(
                    f"CREATE UNIQUE INDEX CONCURRENTLY {_TERMINAL_RESUME_INDEX} ON agent_jobs (user_id)"
                )
        leftover = await _terminal_resume_index(job_pool)
        assert leftover is not None and leftover["indisvalid"] is False

        apply_migrations(config, _TERMINAL_RESUME_INDEX_THIS)

        built = await _terminal_resume_index(job_pool)
        assert built is not None and built["indisvalid"] is True
        assert built["definition"].endswith(
            "USING btree (updated_at) WHERE terminal_resume_pending"
        )

        downgrade_to(config, _TERMINAL_RESUME_INDEX_BEFORE)
        assert await _terminal_resume_index(job_pool) is None
    finally:
        apply_migrations(config)


async def test_head_index_covers_the_full_cursor_and_downgrade_restores_its_parent(job_pool):
    """The head and its parent each retain the access path their query expects."""
    config = db_config()
    try:
        downgrade_to(config, _KEYSET_BEFORE)
        previous = await _terminal_resume_index(job_pool)
        assert previous is not None
        assert previous["definition"].endswith(
            "USING btree (updated_at) WHERE terminal_resume_pending"
        )

        apply_migrations(config, _KEYSET)
        keyset = await _terminal_resume_index(job_pool)
        assert keyset is not None
        assert keyset["definition"].endswith(
            "USING btree (updated_at, id) WHERE terminal_resume_pending"
        )

        downgrade_to(config, _KEYSET_BEFORE)
        restored = await _terminal_resume_index(job_pool)
        assert restored is not None and restored["definition"] == previous["definition"]
    finally:
        apply_migrations(config)


async def _terminal_resume_index_seed_history(pool) -> None:
    """``_TURNS`` settled single-turn conversations; ``_MARKED`` still wait to resume."""
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO agent_threads
                (id, user_id, repo, title, title_source, setup_script, execution_profile)
            SELECT 'athr_hist_' || g, 'user-' || (g % 50), 'example-org/example-repo',
                   'history', 'fallback', NULL, 'trusted-v1'
            FROM generate_series(1, $1) g
            """,
            _TURNS,
        )
        await conn.execute(
            """
            INSERT INTO agent_jobs
                (id, thread_id, user_id, turn_no, task_prompt, runtime, model, state,
                 native_turn_no, terminal_resume_pending, created_at, updated_at)
            SELECT 'ajob_hist_' || g, 'athr_hist_' || g, 'user-' || (g % 50), 1, 'p',
                   'claude-code', 'glm-5.1', 'succeeded', 1,
                   ('ajob_hist_' || g) = ANY($2::text[]),
                   NOW() - make_interval(mins => g), NOW() - make_interval(mins => g)
            FROM generate_series(1, $1) g
            """,
            _TURNS,
            _MARKED,
        )
        await conn.execute("ANALYZE agent_jobs")


def _plan_nodes(node: dict[str, Any]) -> list[dict[str, Any]]:
    """Every node of one ``EXPLAIN (FORMAT JSON)`` plan, subplans included."""
    return [node, *(item for child in node.get("Plans", []) for item in _plan_nodes(child))]


async def test_the_resume_replay_reads_only_the_marked_turns(job_store, job_pool):
    """The replay walks the marked turns oldest first, and reads nothing else."""
    await _terminal_resume_index_seed_history(job_pool)
    captured: list[Any] = []

    async def capture_queries(conn: asyncpg.Connection) -> None:
        conn.add_query_logger(captured.append)

    replay_pool = await asyncpg.create_pool(
        **db_config(), min_size=1, max_size=1, init=capture_queries
    )
    try:
        sandbox = Storage(replay_pool).sandbox
        pending = [row["id"] for row in await sandbox.terminal_resume_page()]
    finally:
        await replay_pool.close()
    assert pending == _MARKED

    (statement,) = [item for item in captured if "terminal_resume_pending" in item.query]
    async with job_pool.acquire() as conn:
        plan = await conn.fetchval(
            f"EXPLAIN (ANALYZE, FORMAT JSON) {statement.query}", *statement.args
        )
    read = sum(
        (node["Actual Rows"] + node.get("Rows Removed by Filter", 0)) * node["Actual Loops"]
        for node in _plan_nodes(json.loads(plan)[0]["Plan"])
        if node.get("Relation Name") == "agent_jobs"
    )
    assert read <= len(_MARKED), f"read {read} turns to find {len(_MARKED)}"


# ── 0094_thread_message_pages ─────────────────────────────────────────
# The online index can recover an interrupted build and downgrade without data loss.


async def test_rebuilds_an_invalid_index_and_preserves_messages_on_downgrade(
    conversation_store, conversation_db
):
    root = await history(conversation_store, conversation_db, 2)
    config = db_config()
    index = "idx_agent_thread_messages_job_order"
    try:
        downgrade_to(config, "0092_targeted_work_wakes")
        async with conversation_db.acquire() as conn:
            with pytest.raises(asyncpg.UniqueViolationError):
                await conn.execute(
                    f"CREATE UNIQUE INDEX CONCURRENTLY {index} ON agent_thread_messages (thread_id)"
                )
            assert (
                await conn.fetchval(
                    "SELECT indisvalid FROM pg_index WHERE indexrelid=to_regclass($1)", index
                )
                is False
            )
        apply_migrations(config)
        async with conversation_db.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT indisvalid,pg_get_indexdef(indexrelid) AS definition FROM pg_index WHERE indexrelid=to_regclass($1)",
                index,
            )
            assert row["indisvalid"] is True
            assert "job_id" in row["definition"] and "mid_turn" in row["definition"]
        downgrade_to(config, "0092_targeted_work_wakes")
        async with conversation_db.acquire() as conn:
            assert await conn.fetchval("SELECT to_regclass($1)", index) is None
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM agent_thread_messages WHERE thread_id=$1",
                    root["thread_id"],
                )
                == 6
            )
    finally:
        apply_migrations(config)


# ── 0104_notification_change_keyset ───────────────────────────────────
# Notification delta pagination keeps an index aligned with its full keyset.

_NOTIFICATION_DELTA_INDEX_BEFORE = "0103_terminal_resume_keyset"
_NOTIFICATION_DELTA_INDEX_THIS = "0104_notification_change_keyset"
_PREVIOUS_INDEX = "idx_agent_notification_changes_owner_xid"
_KEYSET_INDEX = "idx_agent_notification_changes_owner_kind_xid"


async def _notification_delta_index(pool, name: str) -> asyncpg.Record | None:
    async with pool.acquire() as conn:
        return await conn.fetchrow(
            "SELECT i.indisvalid,pg_get_indexdef(i.indexrelid) AS definition "
            "FROM pg_index i WHERE i.indexrelid=to_regclass($1)",
            name,
        )


async def test_keyset_index_replaces_and_restores_the_previous_access_path(job_pool):
    config = db_config()
    try:
        downgrade_to(config, _NOTIFICATION_DELTA_INDEX_BEFORE)
        previous = await _notification_delta_index(job_pool, _PREVIOUS_INDEX)
        assert previous is not None and previous["indisvalid"] is True
        assert await _notification_delta_index(job_pool, _KEYSET_INDEX) is None

        apply_migrations(config, _NOTIFICATION_DELTA_INDEX_THIS)
        keyset = await _notification_delta_index(job_pool, _KEYSET_INDEX)
        assert keyset is not None and keyset["indisvalid"] is True
        assert keyset["definition"].endswith("USING btree (user_id, kind, change_xid, entity_id)")
        assert await _notification_delta_index(job_pool, _PREVIOUS_INDEX) is None

        downgrade_to(config, _NOTIFICATION_DELTA_INDEX_BEFORE)
        restored = await _notification_delta_index(job_pool, _PREVIOUS_INDEX)
        assert restored is not None and restored["definition"] == previous["definition"]
        assert await _notification_delta_index(job_pool, _KEYSET_INDEX) is None
    finally:
        apply_migrations(config)


async def test_interrupted_keyset_index_build_is_replaced(job_pool):
    """A failed concurrent build leaves an invalid name that a retry must replace."""
    config = db_config()
    try:
        downgrade_to(config, _NOTIFICATION_DELTA_INDEX_BEFORE)
        async with job_pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO agent_notification_changes (
                    kind,entity_id,user_id,change_xid,changed_at,terminal
                ) VALUES
                    ('job','retry-a','retry-owner',pg_current_xact_id(),NOW(),FALSE),
                    ('job','retry-b','retry-owner',pg_current_xact_id(),NOW(),FALSE)
                """
            )
            with pytest.raises(asyncpg.UniqueViolationError):
                await conn.execute(
                    f"CREATE UNIQUE INDEX CONCURRENTLY {_KEYSET_INDEX} "
                    "ON agent_notification_changes (user_id)"
                )
        invalid = await _notification_delta_index(job_pool, _KEYSET_INDEX)
        assert invalid is not None and invalid["indisvalid"] is False
        previous = await _notification_delta_index(job_pool, _PREVIOUS_INDEX)
        assert previous is not None and previous["indisvalid"] is True

        apply_migrations(config, _NOTIFICATION_DELTA_INDEX_THIS)

        rebuilt = await _notification_delta_index(job_pool, _KEYSET_INDEX)
        assert rebuilt is not None and rebuilt["indisvalid"] is True
        assert rebuilt["definition"].endswith("USING btree (user_id, kind, change_xid, entity_id)")
        assert await _notification_delta_index(job_pool, _PREVIOUS_INDEX) is None
    finally:
        apply_migrations(config)


# ── 0122_drop_goal_report_routing ─────────────────────────────────────
# ``0122_drop_goal_report_routing`` against a real database.
#
# It removes ``goal_report_v1`` from every turn's ``metadata.requires``, and the
# key where nothing else is left in it, and changes nothing else. The downgrade
# changes nothing.

_GOAL_REPORT_ROUTING_BEFORE = "0121_drop_mcp_revocation"
_GOAL_REPORT_ROUTING_THIS = "0122_drop_goal_report_routing"

#: Each turn's metadata as an earlier release stored it, and what it must become.
_CASES: dict[str, tuple[dict[str, Any] | None, dict[str, Any] | None]] = {
    "round": (
        {"requires": ["goal_report_v1"], "ticket": "ABC"},
        {"ticket": "ABC"},
    ),
    "follow-up": (
        {"requires": ["goal_report_v1"], "_agent_base_ref": "dev"},
        {"_agent_base_ref": "dev"},
    ),
    "other-requirement": (
        {"requires": ["kata", "goal_report_v1"]},
        {"requires": ["kata"]},
    ),
    "untouched": ({"requires": ["kata"], "ticket": "XYZ"}, {"requires": ["kata"], "ticket": "XYZ"}),
    "no-requirement": ({"ticket": "XYZ"}, {"ticket": "XYZ"}),
    "no-metadata": (None, None),
    "not-a-list": ({"requires": "goal_report_v1"}, {"requires": "goal_report_v1"}),
}


async def _goal_report_routing_store_as_before(pool: asyncpg.Pool) -> None:
    """A conversation for each case, whose turn holds that case's metadata."""
    async with pool.acquire() as conn:
        for name, (metadata, _after) in _CASES.items():
            await conn.execute(
                "INSERT INTO agent_threads "
                "(id, user_id, repo, title, title_source, execution_profile) "
                "VALUES ($1, 'user-goal-req', 'owner/repo', 'Goal', 'fallback', 'trusted-v1')",
                f"athr_goal_req_{name}",
            )
            await conn.execute(
                """
                INSERT INTO agent_jobs
                    (id, thread_id, turn_no, user_id, task_prompt, runtime, model, metadata)
                VALUES ($1, $2, 1, 'user-goal-req', 'go', 'codex', 'm', $3::jsonb)
                """,
                f"ajob_goal_req_{name}",
                f"athr_goal_req_{name}",
                None if metadata is None else json.dumps(metadata),
            )


async def _metadata(pool: asyncpg.Pool) -> dict[str, Any]:
    """Each case's stored metadata, decoded."""
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT id, metadata FROM agent_jobs WHERE user_id = 'user-goal-req'"
        )
    return {
        row["id"].removeprefix("ajob_goal_req_"): (
            None if row["metadata"] is None else json.loads(row["metadata"])
        )
        for row in rows
    }


async def _goal_report_routing_clean_up(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM agent_jobs WHERE user_id = 'user-goal-req'")
        await conn.execute("DELETE FROM agent_threads WHERE user_id = 'user-goal-req'")


@pytest.mark.asyncio
async def test_the_requirement_goes_and_everything_else_stays(job_pool) -> None:
    config = db_config()
    downgrade_to(config, _GOAL_REPORT_ROUTING_BEFORE)
    try:
        await _goal_report_routing_store_as_before(job_pool)

        apply_migrations(config, _GOAL_REPORT_ROUTING_THIS)

        assert await _metadata(job_pool) == {name: after for name, (_, after) in _CASES.items()}
    finally:
        apply_migrations(config)
        await _goal_report_routing_clean_up(job_pool)


@pytest.mark.asyncio
async def test_a_downgrade_changes_nothing(job_pool) -> None:
    config = db_config()
    downgrade_to(config, _GOAL_REPORT_ROUTING_BEFORE)
    try:
        await _goal_report_routing_store_as_before(job_pool)
        apply_migrations(config, _GOAL_REPORT_ROUTING_THIS)
        migrated = await _metadata(job_pool)

        downgrade_to(config, _GOAL_REPORT_ROUTING_BEFORE)

        assert await _metadata(job_pool) == migrated
    finally:
        apply_migrations(config)
        await _goal_report_routing_clean_up(job_pool)


# ── 0133_drop_background_wakeups ──────────────────────────────────────
# ``0133_drop_background_wakeups`` against a real database.
#
# Nothing listens on ``agent_background_work`` any more. The revision drops the
# triggers that notified it, and their two functions; a finished job then
# notifies nothing there, and the owner's stream still hears of it. The
# downgrade puts the triggers back as ``0032`` made them.

_BACKGROUND_WAKEUPS_BEFORE = "0132_drop_orphan_tables"
_BACKGROUND_WAKEUPS_THIS = "0133_drop_background_wakeups"
_BACKGROUND = "agent_background_work"
_BACKGROUND_WAKEUPS_TRIGGERS = {
    "agent_jobs_snapshot_due",
    "agent_attempts_ledger_due",
    "agent_thread_sandbox_memberships_quiet",
    "agent_sandboxes_snapshot_due",
    "agent_sandboxes_import_due",
    "agent_attempt_ledger_refresh_scheduled",
}
_FUNCTIONS = {"agent_wake_background_from_trigger", "agent_notify_background"}


async def _background_wakeups_standing(pool: asyncpg.Pool) -> tuple[set[str], set[str]]:
    async with pool.acquire() as conn:
        triggers = await conn.fetch(
            "SELECT tgname FROM pg_trigger WHERE tgname = ANY($1::text[])",
            list(_BACKGROUND_WAKEUPS_TRIGGERS),
        )
        functions = await conn.fetch(
            "SELECT proname FROM pg_proc WHERE proname = ANY($1::text[])", list(_FUNCTIONS)
        )
    return {row["tgname"] for row in triggers}, {row["proname"] for row in functions}


async def _cancel(pool: asyncpg.Pool, job_id: str) -> None:
    async with pool.acquire() as conn:
        await conn.execute("UPDATE agent_jobs SET state = 'cancelled' WHERE id = $1", job_id)


async def test_a_finished_job_wakes_no_background_worker(job_store, job_pool) -> None:
    config = db_config()
    job = await _create_job(job_store)
    downgrade_to(config, _BACKGROUND_WAKEUPS_BEFORE)
    try:
        assert await _background_wakeups_standing(job_pool) == (
            _BACKGROUND_WAKEUPS_TRIGGERS,
            _FUNCTIONS,
        )
        apply_migrations(config, _BACKGROUND_WAKEUPS_THIS)
        assert await _background_wakeups_standing(job_pool) == (set(), set())

        background = await _listen(_BACKGROUND)
        owner = await _listen(OWNER)
        try:
            await _cancel(job_pool, job["id"])
            assert await background.until_quiet(job_pool) == []
            heard = await owner.until_quiet(job_pool)
            assert any(job["id"] in payload for payload in heard)
        finally:
            await background.connection.close()
            await owner.connection.close()
    finally:
        apply_migrations(config)


async def test_a_downgrade_puts_the_wakeups_back(job_store, job_pool) -> None:
    config = db_config()
    job = await _create_job(job_store)
    downgrade_to(config, _BACKGROUND_WAKEUPS_BEFORE)
    try:
        assert await _background_wakeups_standing(job_pool) == (
            _BACKGROUND_WAKEUPS_TRIGGERS,
            _FUNCTIONS,
        )
        background = await _listen(_BACKGROUND)
        try:
            await _cancel(job_pool, job["id"])
            assert await background.until_quiet(job_pool) == ["snapshot"]
        finally:
            await background.connection.close()
    finally:
        apply_migrations(config)
    assert await _background_wakeups_standing(job_pool) == (set(), set())


# ── 0135_drop_attempt_grant ───────────────────────────────────────────
# ``0135_drop_attempt_grant`` against a real database.
#
# The attempt's Gateway grant goes with its index, and so do the attempt
# ledger's two usage triggers and their function. The ledger and the
# membership's and the Fork's grant columns stay for a later revision: the
# control plane this release replaces still writes them. The downgrade puts the
# column, the index, the triggers and the function back.

_ATTEMPT_GRANT_BEFORE = "0134_finish_late_settings_import"
_ATTEMPT_GRANT_THIS = "0135_drop_attempt_grant"
_ATTEMPT_GRANT_TRIGGERS = {
    "agent_attempt_ledger_usage_inserted",
    "agent_attempt_ledger_usage_changed",
}
#: What the control plane being replaced still writes: a later revision drops it.
_KEPT_COLUMNS = {
    ("agent_thread_sandbox_memberships", "residency_grant_id"),
    ("agent_thread_sandbox_memberships", "residency_binding_id"),
    ("agent_session_forks", "previous_source_grant_id"),
    ("agent_session_forks", "previous_target_grant_id"),
}


async def _attempt_grant_standing(pool: asyncpg.Pool) -> dict[str, object]:
    """What of the attempt's grant, the ledger's hints and the kept grant state exists."""
    async with pool.acquire() as conn:
        columns = {
            (row["table_name"], row["column_name"])
            for row in await conn.fetch(
                "SELECT table_name, column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND column_name = ANY($1::text[])",
                ["grant_id", *(column for _, column in _KEPT_COLUMNS)],
            )
        }
        return {
            "attempt_grant": ("agent_attempts", "grant_id") in columns,
            "grant_index": await conn.fetchval(
                "SELECT to_regclass('idx_agent_attempts_grant') IS NOT NULL"
            ),
            "function": await conn.fetchval(
                "SELECT EXISTS (SELECT 1 FROM pg_proc WHERE proname = 'agent_notify_usage_changed')"
            ),
            "triggers": {
                row["tgname"]
                for row in await conn.fetch(
                    "SELECT tgname FROM pg_trigger WHERE tgname = ANY($1::text[])",
                    list(_ATTEMPT_GRANT_TRIGGERS),
                )
            },
            "ledger": await conn.fetchval("SELECT to_regclass('agent_attempt_ledger') IS NOT NULL"),
            "kept": columns & _KEPT_COLUMNS,
        }


_BEFORE_STANDING = {
    "attempt_grant": True,
    "grant_index": True,
    "function": True,
    "triggers": _ATTEMPT_GRANT_TRIGGERS,
    "ledger": True,
    "kept": _KEPT_COLUMNS,
}
_AFTER_STANDING = {
    "attempt_grant": False,
    "grant_index": False,
    "function": False,
    "triggers": set(),
    "ledger": True,
    "kept": _KEPT_COLUMNS,
}
#: At head, where ``0141_schema_baseline`` dropped the ledger and the Fork's
#: grant columns. The membership's stay until the next revision: the control
#: plane it replaces clears them at every residency mint.
_HEAD_STANDING = {
    **_AFTER_STANDING,
    "ledger": False,
    "kept": {
        ("agent_thread_sandbox_memberships", "residency_grant_id"),
        ("agent_thread_sandbox_memberships", "residency_binding_id"),
    },
}


async def test_the_attempts_grant_and_the_ledgers_hints_go(job_store, job_pool) -> None:
    config = db_config()
    job, claim, _sandbox = await _reserve_shared_chat(job_store)
    downgrade_to(config, _ATTEMPT_GRANT_BEFORE)
    try:
        assert await _attempt_grant_standing(job_pool) == _BEFORE_STANDING
        async with job_pool.acquire() as conn:
            # As an earlier release left them: the attempt's grant, and the
            # ledger row that copied it.
            await conn.execute(
                "UPDATE agent_attempts SET grant_id = 'agr-old' WHERE id = $1", claim["attempt_id"]
            )
            await conn.execute(
                "INSERT INTO agent_attempt_ledger "
                "(attempt_id, grant_id, residency_generation, binding_id, window_since) "
                "VALUES ($1, 'agr-old', 1, 'binding-old', NOW())",
                claim["attempt_id"],
            )

        apply_migrations(config, _ATTEMPT_GRANT_THIS)

        assert await _attempt_grant_standing(job_pool) == _AFTER_STANDING
        async with job_pool.acquire() as conn:
            assert (
                await conn.fetchval(
                    "SELECT job_id FROM agent_attempts WHERE id = $1", claim["attempt_id"]
                )
                == job["id"]
            )
            # The ledger stays, rows and all, until a later revision drops it.
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM agent_attempt_ledger WHERE attempt_id = $1",
                    claim["attempt_id"],
                )
                == 1
            )
            await conn.execute("DELETE FROM agent_attempt_ledger")
    finally:
        apply_migrations(config)


async def test_a_downgrade_puts_the_grant_and_the_hints_back(job_store, job_pool) -> None:
    config = db_config()
    _job, claim, _sandbox = await _reserve_shared_chat(job_store)
    assert await _attempt_grant_standing(job_pool) == _HEAD_STANDING
    downgrade_to(config, _ATTEMPT_GRANT_BEFORE)
    try:
        assert await _attempt_grant_standing(job_pool) == _BEFORE_STANDING
        async with job_pool.acquire() as conn:
            assert (
                await conn.fetchval(
                    "SELECT grant_id FROM agent_attempts WHERE id = $1", claim["attempt_id"]
                )
                is None
            )
        apply_migrations(config, _ATTEMPT_GRANT_THIS)
        assert await _attempt_grant_standing(job_pool) == _AFTER_STANDING
    finally:
        apply_migrations(config)


# ── 0138_settle_older_release_rows ────────────────────────────────────
# ``0138_settle_older_release_rows`` against a real database.
#
# It settles four kinds of row only an earlier release wrote, each as the code
# that used to handle it on every read or pass did, and changes no other row. It
# drops the user-run connector tables, ``0008``'s quarantine and the publisher's
# commit column. The downgrade puts that schema back, empty, and leaves the
# settled rows as they are.

_OLDER_RELEASE_ROWS_BEFORE = "0137_snapshot_deletion_host"
_OLDER_RELEASE_ROWS_THIS = "0138_settle_older_release_rows"
_USER = "user-0138"
_BINDING = "abind-0138-existing"
_FINGERPRINT = "f" * 64
_TEST_SNAPSHOT = "a" * 32
_PREBUILD_SNAPSHOT = "b" * 32

#: Each allocation's renewal policy as an earlier release stored it, and after.
_POLICIES: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {
    "before-the-field": (
        {"enabled": True, "renew_before_seconds": 3600},
        {"enabled": True, "renew_before_seconds": 3600, "move_out_before_seconds": 7200},
    ),
    "never": ({"move_out_before_seconds": 0}, {"move_out_before_seconds": 0}),
    "empty": ({}, {"move_out_before_seconds": 7200}),
}

#: The schema this revision drops: (table, column), column ``None`` for a table.
_DROPPED = (
    ("agent_mcp_connectors", None),
    ("agent_mcp_connector_connections", None),
    ("agent_mcp_legacy_bindings", None),
    ("agent_mcp_connections", "connector_id"),
    ("agent_jobs", "published_commit_sha"),
)


async def _thread(conn: Any, name: str, *, setup: str | None = None, goal: bool = False) -> str:
    thread_id = f"athr_0138_{name}"
    await conn.execute(
        """
        INSERT INTO agent_threads
            (id, user_id, repo, title, title_source, execution_profile, setup_script,
             goal_id, goal_objective, goal_state, goal_revision)
        VALUES ($1, $2, 'owner/repo', 'Older', 'fallback', 'trusted-v1', $3,
                CASE WHEN $4 THEN 'agoal_0138' END, CASE WHEN $4 THEN 'ship it' END,
                CASE WHEN $4 THEN 'active' END, CASE WHEN $4 THEN 1 ELSE 0 END)
        """,
        thread_id,
        _USER,
        setup,
        goal,
    )
    return thread_id


async def _turns(conn: Any, thread_id: str, parent_state: str) -> None:
    """A finished first turn and a follow-up queued behind it."""
    await conn.execute(
        """
        INSERT INTO agent_jobs
            (id, thread_id, turn_no, user_id, task_prompt, runtime, model, state, native_turn_no)
        VALUES ($1 || '_parent', $1, 1, $2, 'go', 'codex', 'm', $3, 1)
        """,
        thread_id,
        _USER,
        parent_state,
    )
    await conn.execute(
        """
        INSERT INTO agent_jobs
            (id, thread_id, turn_no, parent_job_id, user_id, task_prompt, runtime, model)
        VALUES ($1 || '_child', $1, 2, $1 || '_parent', $2, 'more', 'codex', 'm')
        """,
        thread_id,
        _USER,
    )


async def _older_release_rows_store_as_before(pool: asyncpg.Pool) -> dict[str, Any]:
    """Rows of each kind, beside rows of the same tables the revision leaves alone."""
    async with pool.acquire() as conn:
        stranded = await _thread(conn, "stranded", goal=True)
        await _turns(conn, stranded, "succeeded")
        failed = await _thread(conn, "failed_parent")
        await _turns(conn, failed, "failed")
        scripted = await _thread(conn, "scripted", setup="make setup")
        await _thread(conn, "unscripted")
        await conn.execute(
            "INSERT INTO agent_environment_bindings (id, user_id, repo) VALUES ($1, $2, 'owner/repo')",
            _BINDING,
            _USER,
        )
        bound = await _thread(conn, "bound")
        await conn.execute(
            "UPDATE agent_threads SET environment_binding_id = $1 WHERE id = $2", _BINDING, bound
        )
        for purpose, snapshot in (("test", _TEST_SNAPSHOT), ("prebuild", _PREBUILD_SNAPSHOT)):
            await conn.execute(
                """
                INSERT INTO agent_environment_runs (id, user_id, repo, base_sha, binding_id, purpose)
                VALUES ($1, $2, 'owner/repo', $3, $4, $5)
                """,
                f"arun-0138-{purpose}",
                _USER,
                "c" * 40,
                _BINDING,
                purpose,
            )
            await conn.execute(
                """
                INSERT INTO agent_environment_snapshots
                    (id, user_id, environment_id, revision, setup_fingerprint, state, run_id,
                     object_key, sha256, size_bytes, base_image, source_sha, ready_at)
                VALUES ($1, $2, 'aenv-0138', 1, $3, 'ready', $4,
                        'objects/' || $1, $3, 10, 'sha256:image', $5, NOW())
                """,
                snapshot,
                _USER,
                _FINGERPRINT,
                f"arun-0138-{purpose}",
                "c" * 40,
            )
        for name, (policy, _after) in _POLICIES.items():
            await conn.execute(
                """
                INSERT INTO agent_compute_allocations (id, name, provider_id, mode, policy)
                VALUES ($1, $1, 'existing_ssh', 'attach', $2::jsonb)
                """,
                f"acomp-0138-{name}",
                json.dumps(policy),
            )
        for state in ("pending", "succeeded"):
            await conn.execute(
                """
                INSERT INTO agent_compute_operations
                    (id, request_id, fingerprint, kind, state, parameters)
                VALUES ($1, $1, 'f', 'acquire', $2, $3::jsonb)
                """,
                f"aop-0138-{state}",
                state,
                json.dumps({"policy": {"enabled": False}}),
            )
        autoscaling = await conn.fetchval(
            "SELECT renewal_policy FROM agent_cloudlab_autoscaling_policy"
        )
        await conn.execute(
            "UPDATE agent_cloudlab_autoscaling_policy SET renewal_policy = '{\"enabled\": false}'"
        )
    return {"scripted": scripted, "bound": bound, "autoscaling": autoscaling}


async def _read(pool: asyncpg.Pool) -> dict[str, Any]:
    """What the revision may have changed, keyed by row."""
    async with pool.acquire() as conn:
        jobs = await conn.fetch(
            "SELECT id, state, detail FROM agent_jobs WHERE user_id = $1 ORDER BY id", _USER
        )
        threads = await conn.fetch(
            """
            SELECT t.id, t.goal_state, t.goal_pause_reason, t.goal_revision,
                   t.environment_binding_id, b.repo, b.setup_override, b.has_setup_override,
                   b.required, b.environment_version_id, b.global_version_id
            FROM agent_threads t
            LEFT JOIN agent_environment_bindings b ON b.id = t.environment_binding_id
            WHERE t.user_id = $1 ORDER BY t.id
            """,
            _USER,
        )
        snapshots = await conn.fetch(
            "SELECT id, state, detail FROM agent_environment_snapshots WHERE user_id = $1", _USER
        )
        allocations = await conn.fetch(
            "SELECT id, policy, revision FROM agent_compute_allocations WHERE id LIKE 'acomp-0138-%'"
        )
        operations = await conn.fetch(
            "SELECT id, parameters FROM agent_compute_operations WHERE id LIKE 'aop-0138-%'"
        )
        autoscaling = await conn.fetchval(
            "SELECT renewal_policy FROM agent_cloudlab_autoscaling_policy"
        )
    return {
        "jobs": {row["id"].removeprefix("athr_0138_"): dict(row) for row in jobs},
        "threads": {row["id"].removeprefix("athr_0138_"): dict(row) for row in threads},
        "snapshots": {row["id"]: (row["state"], row["detail"]) for row in snapshots},
        "allocations": {
            row["id"].removeprefix("acomp-0138-"): (json.loads(row["policy"]), row["revision"])
            for row in allocations
        },
        "operations": {
            row["id"].removeprefix("aop-0138-"): json.loads(row["parameters"]) for row in operations
        },
        "autoscaling": json.loads(autoscaling),
    }


async def _older_release_rows_standing(pool: asyncpg.Pool) -> set[tuple[str, str | None]]:
    """Which of the dropped tables and columns exist."""
    async with pool.acquire() as conn:
        found = set()
        for table, column in _DROPPED:
            if column is None:
                present = await conn.fetchval("SELECT to_regclass($1) IS NOT NULL", table)
            else:
                present = await conn.fetchval(
                    "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = $1 AND column_name = $2)",
                    table,
                    column,
                )
            if present:
                found.add((table, column))
    return found


async def _older_release_rows_clean_up(pool: asyncpg.Pool, autoscaling: Any) -> None:
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM agent_compute_operations WHERE id LIKE 'aop-0138-%'")
        await conn.execute("DELETE FROM agent_compute_allocations WHERE id LIKE 'acomp-0138-%'")
        await conn.execute("DELETE FROM agent_environment_snapshots WHERE user_id = $1", _USER)
        await conn.execute("DELETE FROM agent_environment_runs WHERE user_id = $1", _USER)
        await conn.execute("DELETE FROM agent_jobs WHERE user_id = $1", _USER)
        await conn.execute("DELETE FROM agent_threads WHERE user_id = $1", _USER)
        await conn.execute("DELETE FROM agent_environment_bindings WHERE user_id = $1", _USER)
        if autoscaling is not None:
            await conn.execute(
                "UPDATE agent_cloudlab_autoscaling_policy SET renewal_policy = $1::jsonb",
                autoscaling,
            )


@pytest.mark.asyncio
async def test_older_rows_are_settled_and_nothing_else_changes(job_pool) -> None:
    config = db_config()
    downgrade_to(config, _OLDER_RELEASE_ROWS_BEFORE)
    seeded: dict[str, Any] = {"autoscaling": None}
    try:
        seeded = await _older_release_rows_store_as_before(job_pool)
        before = await _read(job_pool)

        apply_migrations(config, _OLDER_RELEASE_ROWS_THIS)
        after = await _read(job_pool)

        # The stranded follow-up fails, and the goal that queued it pauses.
        assert after["jobs"]["stranded_child"]["state"] == "failed"
        assert after["jobs"]["stranded_child"]["detail"] == (
            "not run because its parent predates retained-session continuity"
        )
        stranded = after["threads"]["stranded"]
        assert (stranded["goal_state"], stranded["goal_pause_reason"]) == ("paused", "context_lost")
        assert stranded["goal_revision"] == before["threads"]["stranded"]["goal_revision"] + 1
        # A follow-up of a failed turn is claimable, and every other turn stays.
        for job in ("stranded_parent", "failed_parent_parent", "failed_parent_child"):
            assert after["jobs"][job] == before["jobs"][job]

        # Each conversation without a binding gets one that carries its setup
        # but is not required, so its turns run as they did.
        bindings = {
            name: (
                row["repo"],
                row["setup_override"],
                row["has_setup_override"],
                row["required"],
                row["environment_version_id"],
                row["global_version_id"],
            )
            for name, row in after["threads"].items()
        }
        assert bindings["scripted"] == ("owner/repo", "make setup", True, False, None, None)
        assert bindings["unscripted"] == ("owner/repo", None, False, False, None, None)
        assert after["threads"]["bound"]["environment_binding_id"] == _BINDING
        assert len({row["environment_binding_id"] for row in after["threads"].values()}) == len(
            after["threads"]
        )

        # Only the snapshot a test run saved is retired.
        assert after["snapshots"] == {
            _TEST_SNAPSHOT: ("deleting", "Saved by an environment test"),
            _PREBUILD_SNAPSHOT: ("ready", None),
        }

        # Each renewal policy says the two hours it was read as; no revision moves.
        assert after["allocations"] == {
            name: (policy, before["allocations"][name][1])
            for name, (_before, policy) in _POLICIES.items()
        }
        assert after["autoscaling"] == {"enabled": False, "move_out_before_seconds": 7200}
        assert after["operations"] == {
            "pending": {"policy": {"enabled": False, "move_out_before_seconds": 7200}},
            "succeeded": {"policy": {"enabled": False}},
        }

        assert await _older_release_rows_standing(job_pool) == set()
    finally:
        apply_migrations(config)
        await _older_release_rows_clean_up(job_pool, seeded["autoscaling"])


@pytest.mark.asyncio
async def test_a_downgrade_restores_the_schema_and_keeps_the_settled_rows(job_pool) -> None:
    config = db_config()
    downgrade_to(config, _OLDER_RELEASE_ROWS_BEFORE)
    seeded: dict[str, Any] = {"autoscaling": None}
    try:
        seeded = await _older_release_rows_store_as_before(job_pool)
        apply_migrations(config, _OLDER_RELEASE_ROWS_THIS)
        migrated = await _read(job_pool)

        downgrade_to(config, _OLDER_RELEASE_ROWS_BEFORE)

        assert await _read(job_pool) == migrated
        assert await _older_release_rows_standing(job_pool) == set(_DROPPED)
        async with job_pool.acquire() as conn:
            for table in ("agent_mcp_connectors", "agent_mcp_connector_connections"):
                assert await conn.fetchval(f"SELECT count(*) FROM {table}") == 0
    finally:
        apply_migrations(config)
        await _older_release_rows_clean_up(job_pool, seeded["autoscaling"])
