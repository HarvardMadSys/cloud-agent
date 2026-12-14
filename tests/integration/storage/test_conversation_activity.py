"""A conversation's activity time, kept on its row, against a real database.

The conversation list orders an owner's conversations by activity: the later of
a conversation's own ``updated_at`` and the newest ``updated_at`` among its
turns -- any turn, not only the newest. Revision ``0154_conversation_activity``
keeps that time in ``agent_threads.last_activity_at``, by triggers, so that a
page is one range of an index rather than a probe of every conversation the
owner has (#815). What only Postgres can settle about it is here:

- every write that moves a conversation or one of its turns leaves the column
  equal to the time it stands for, whichever code path writes, and a lease
  heartbeat or an owner's pin, rename or archive moves nothing;
- the column moving alone leaves the conversation's revision, so the owner's
  open tabs hear of exactly what they heard of before;
- a Fork's copies write their new conversation's row once a statement, and
  are one statement unless they are longer than one carries;
- the upgrade fills it with what the list worked out before;
- the list pages exactly as it did when it worked activity out on every read:
  the same conversations, in the same order, on the same pages;
- a page reads only the turns of the conversations it shows.

Where each writer takes the conversation, so that writing its activity cannot
deadlock, is in ``test_lock_order``.
"""

from __future__ import annotations

import json
from datetime import timedelta
from typing import TYPE_CHECKING, Any

import asyncpg
import pytest
from tests.support.agent_jobs import (
    claim_job as _claim,
    create_job as _create_job,
    reserve_shared_chat as _reserve_shared_chat,
    settled as _settled,
)
from tests.support.db import db_config
from tests.support.follow_ups import append_follow_up
from tests.support.migrations import apply_migrations, downgrade_to
from tests.support.session_forks import forked, materialized

from cloud_agent.storage._sql.jobs import QUALIFIED_JOB_SUMMARY_COLUMNS
from cloud_agent.storage._sql.plans import CUSTOM_PLANS_SQL
from cloud_agent.storage.repositories import session_fork as session_fork_module
from cloud_agent.storage.repositories.conversation_queries import PostgresConversationQueries

if TYPE_CHECKING:
    from collections.abc import Iterator
    from datetime import datetime

    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_OWNER = "user-1"

#: Every conversation whose stored activity is not the time it stands for: the
#: later of its own update and its turns' newest, and none without a turn.
_STALE = """
    SELECT t.id FROM agent_threads t
    WHERE t.last_activity_at IS DISTINCT FROM (
        SELECT GREATEST(t.updated_at, max(j.updated_at))
        FROM agent_jobs j WHERE j.thread_id = t.id
        HAVING count(*) > 0
    )
    ORDER BY t.id
"""


async def _activity(pool, thread_id: str) -> datetime | None:
    """A conversation's activity, once every conversation's is the time it stands for."""
    async with pool.acquire() as conn:
        assert [row["id"] for row in await conn.fetch(_STALE)] == []
        return await conn.fetchval(
            "SELECT last_activity_at FROM agent_threads WHERE id = $1", thread_id
        )


async def _revision(pool, thread_id: str) -> int:
    async with pool.acquire() as conn:
        return await conn.fetchval("SELECT revision FROM agent_threads WHERE id = $1", thread_id)


# ── Every writer ──────────────────────────────────────────────────────


async def test_a_turns_writes_move_its_conversation_and_a_heartbeat_does_not(
    job_pool, job_store: Storage
):
    """Creating, claiming, answering and finishing a turn each move it."""
    job = await _create_job(job_store)
    thread_id = job["thread_id"]
    created = await _activity(job_pool, thread_id)
    assert created is not None
    claim = await _claim(job_store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None and claim["id"] == job["id"]
    fence = {"attempt_id": claim["attempt_id"], "lease_generation": claim["lease_generation"]}
    claimed = await _activity(job_pool, thread_id)
    assert claimed is not None and claimed > created
    assert await job_store.attempt_commands.heartbeat(**fence, lease_ttl_seconds=60)
    assert await _activity(job_pool, thread_id) == claimed
    assert await job_store.attempt_commands.append_event(
        **fence, event_type="message", payload={"text": "Reading the failing test."}
    )
    answered = await _activity(job_pool, thread_id)
    assert answered is not None and answered > claimed
    await _settled(job_pool, job_store, job["id"])
    assert await job_store.attempt_commands.transition(
        job_id=job["id"], **fence, from_states=("running",), to_state="succeeded"
    )
    finished = await _activity(job_pool, thread_id)
    assert finished is not None and finished > answered


async def test_a_follow_up_and_its_cancel_move_the_conversation(job_pool, job_store: Storage):
    """A retained chat's next turn moves it as it is queued, and again as it is cancelled."""
    job, claim, sandbox = await _reserve_shared_chat(job_store)
    fence = {
        "thread_id": job["thread_id"],
        "attempt_id": claim["attempt_id"],
        "lease_generation": claim["lease_generation"],
        "sandbox_generation": sandbox["generation"],
        "activation_generation": sandbox["activation_generation"],
    }
    residency = {"residency_generation": sandbox["residency_generation"], "job_id": job["id"]}
    sandboxes = job_store.sandbox
    assert await sandboxes.mark_thread_sandbox_running(
        **fence, container_id="container-activity", context_status="new"
    )
    assert await sandboxes.admit_thread_sandbox_turn(**fence, **residency)
    assert await sandboxes.settle_thread_sandbox(
        **fence,
        **residency,
        context_status="live",
        native_session_id="native-activity",
        idle_timeout_seconds=1800,
        base_sha=job["base_sha"],
    )
    assert await job_store.attempt_commands.transition(
        job_id=job["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        from_states=("running",),
        to_state="succeeded",
    )
    finished = await _activity(job_pool, job["thread_id"])
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id=job["user_id"], prompt="and the docs"
    )
    assert follow_up is not None and follow_up.get("error") is None
    followed_up = await _activity(job_pool, job["thread_id"])
    assert finished is not None and followed_up is not None and followed_up > finished
    assert await job_store.attempt_commands.request_cancel(job_id=follow_up["id"]) == "cancelled"
    cancelled = await _activity(job_pool, job["thread_id"])
    assert cancelled is not None and cancelled > followed_up


async def test_an_earlier_turn_moving_back_takes_the_activity_back_with_it(
    job_pool, job_store: Storage
):
    """Activity is worked out from the turns as they stand, not raised to the newest write.

    A turn's ``updated_at`` is its transaction's start, so a later write can
    carry an earlier time. The list's order has always followed the turns as
    they stand.
    """
    job = await _create_job(job_store)
    thread_id = job["thread_id"]
    created = await _activity(job_pool, thread_id)
    assert created is not None
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_jobs SET updated_at = updated_at + INTERVAL '1 hour' WHERE id = $1",
            job["id"],
        )
        ahead = await _activity(job_pool, thread_id)
        await conn.execute(
            "UPDATE agent_jobs SET updated_at = updated_at - INTERVAL '2 hours' WHERE id = $1",
            job["id"],
        )
        # Written directly, the column is worked out again rather than kept.
        await conn.execute(
            "UPDATE agent_threads SET last_activity_at = 'epoch' WHERE id = $1", thread_id
        )
    assert ahead is not None and ahead > created
    # The turn is now older than the conversation's own update, which stands.
    assert await _activity(job_pool, thread_id) == created


async def test_an_owners_own_writes_leave_the_activity_where_it_was(job_pool, job_store: Storage):
    """Pinning, renaming, archiving and restoring order the list, but are not activity."""
    job = await _create_job(job_store)
    owner = {"job_id": job["id"], "user_id": job["user_id"]}
    commands = job_store.conversation_commands
    before = await _activity(job_pool, job["thread_id"])
    assert await commands.set_thread_pinned(**owner, pinned=True)
    assert await commands.set_thread_title(**owner, title="Renamed")
    assert await commands.set_thread_archived(**owner, archived=True)
    assert await _activity(job_pool, job["thread_id"]) == before
    listed = job_store.conversation_queries.list_conversations
    assert (await listed(user_id=_OWNER))["conversations"] == []
    [archived] = (await listed(user_id=_OWNER, include_archived=True))["conversations"]
    assert archived["archived"] and archived["last_activity_at"] == before
    assert await commands.set_thread_archived(**owner, archived=False)
    assert await commands.set_thread_pinned(**owner, pinned=False)
    [restored] = (await listed(user_id=_OWNER, pinned=False))["conversations"]
    assert restored["last_activity_at"] == before
    deleted = await commands.delete_sessions(thread_ids=[job["thread_id"]], user_id=_OWNER)
    assert deleted.get("error") is None, deleted
    await _activity(job_pool, job["thread_id"])
    assert (await listed(user_id=_OWNER, include_archived=True))["conversations"] == []


async def test_activity_moving_alone_leaves_the_conversations_revision(
    job_pool, job_store: Storage
):
    """The owner's tabs hear of a turn's change from the turn, as before, and only once.

    A conversation's revision moves on every change to its row, and each move
    tells the owner's open tabs to read it again. The activity time moving is
    not a change of its own: the turn that moved it already said so.
    """
    job = await _create_job(job_store)
    revision = await _revision(job_pool, job["thread_id"])
    created = await _activity(job_pool, job["thread_id"])
    claim = await _claim(job_store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None
    claimed = await _activity(job_pool, job["thread_id"])
    assert created is not None and claimed is not None and claimed > created
    assert await _revision(job_pool, job["thread_id"]) == revision
    assert await job_store.conversation_commands.set_thread_title(
        job_id=job["id"], user_id=job["user_id"], title="Renamed"
    )
    assert await _revision(job_pool, job["thread_id"]) == revision + 1


#: How many turns the Fork below copies.
_FORKED_TURNS = 40

#: The turns a longer chat ran after its first, settled, as it leaves them.
_LONGER_CHAT = """
    INSERT INTO agent_jobs
        (id, thread_id, user_id, parent_job_id, turn_no, native_turn_no,
         task_prompt, runtime, model, state)
    SELECT 'ajob_longer_' || turn, $1, $2,
           CASE WHEN turn = 2 THEN $3 ELSE 'ajob_longer_' || (turn - 1) END,
           turn, turn, 'p', $4, $5, 'succeeded'
    FROM generate_series(2, $6::integer) turn
"""

#: Every write to a conversation's row, counted by a trigger of the test's own.
_COUNT_CONVERSATION_WRITES = """
    CREATE TABLE test_conversation_writes (thread_id text NOT NULL);
    CREATE FUNCTION test_count_conversation_write() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
        INSERT INTO test_conversation_writes VALUES (NEW.id);
        RETURN NULL;
    END;
    $$;
    CREATE TRIGGER test_count_conversation_write AFTER UPDATE ON agent_threads
    FOR EACH ROW EXECUTE FUNCTION test_count_conversation_write();
"""
_STOP_COUNTING = """
    DROP TRIGGER IF EXISTS test_count_conversation_write ON agent_threads;
    DROP FUNCTION IF EXISTS test_count_conversation_write();
    DROP TABLE IF EXISTS test_conversation_writes;
"""


@pytest.mark.parametrize(
    ("batch_chars", "statements"),
    [
        pytest.param(None, range(1, 2), id="in-one-statement"),
        # Copies longer than one statement carries: several, in order.
        pytest.param(2_000, range(2, _FORKED_TURNS), id="in-several"),
    ],
)
async def test_a_fork_writes_its_conversation_once_a_statement_of_copies(
    job_pool, job_store: Storage, monkeypatch, batch_chars: int | None, statements: range
):
    """A Fork's copies move its new conversation's activity, written once a statement.

    Finalization copies the source's turns into the new conversation, each
    stamped after the one before, so each moves its activity. A statement a
    copy rewrote the conversation's row once a copy, in one transaction: a Fork
    of 2,000 turns took 3.2 s, and takes 0.4 s. The copies are one statement,
    or as few as their length allows, and a statement's triggers run once it is
    done: only its first finds anything to move.
    """
    if batch_chars is not None:
        monkeypatch.setattr(session_fork_module, "_COPY_BATCH_CHARS", batch_chars)
    made: list[str] = []
    batches = session_fork_module._copy_batches

    def counted(copies: list[dict[str, Any]], limit: int) -> Iterator[str]:
        for batch in batches(copies, limit):
            made.append(batch)
            yield batch

    monkeypatch.setattr(session_fork_module, "_copy_batches", counted)
    operation, job = await forked(job_store, monkeypatch, target_sorts_first=False)
    await materialized(job_store, operation)
    target = operation["target_thread_id"]
    async with job_pool.acquire() as conn:
        # A longer chat than the one turn it ran, forked from its last turn.
        await conn.execute(
            _LONGER_CHAT,
            job["thread_id"],
            job["user_id"],
            job["id"],
            job["runtime"],
            job["model"],
            _FORKED_TURNS,
        )
        await conn.execute(
            "UPDATE agent_session_forks SET source_job_id = $2 WHERE id = $1",
            operation["id"],
            f"ajob_longer_{_FORKED_TURNS}",
        )
        await conn.execute(_STOP_COUNTING)
        await conn.execute(_COUNT_CONVERSATION_WRITES)
    try:
        anchor = await job_store.session_fork.finalize_session_fork(operation_id=operation["id"])
        async with job_pool.acquire() as conn:
            writes = await conn.fetchval(
                "SELECT count(*) FROM test_conversation_writes WHERE thread_id = $1", target
            )
    finally:
        async with job_pool.acquire() as conn:
            await conn.execute(_STOP_COUNTING)
    assert anchor is not None and anchor["thread_id"] == target
    assert len(made) in statements
    assert writes == len(made)
    async with job_pool.acquire() as conn:
        copies = await conn.fetch(
            "SELECT id, parent_job_id, fork_source_job_id, created_at, updated_at "
            "FROM agent_jobs WHERE thread_id = $1 ORDER BY turn_no",
            target,
        )
    assert [copy["fork_source_job_id"] for copy in copies] == [job["id"]] + [
        f"ajob_longer_{turn}" for turn in range(2, _FORKED_TURNS + 1)
    ]
    assert [copy["parent_job_id"] for copy in copies] == [None] + [
        copy["id"] for copy in copies[:-1]
    ]
    # In their turns' order, as when each copy was a statement of its own: a
    # microsecond apart from one time, across the statements too.
    stamps = [copy["created_at"] for copy in copies]
    assert [stamp - stamps[0] for stamp in stamps] == [
        timedelta(microseconds=turn) for turn in range(_FORKED_TURNS)
    ]
    assert [copy["updated_at"] for copy in copies] == stamps
    assert await _activity(job_pool, target) == stamps[-1]


# ── The upgrade's fill ────────────────────────────────────────────────

#: Conversations as revision 0153 held them: owned by two people, archived,
#: deleted, pinned, one with no turn, some updated after their turns and some
#: whose earlier turn was written last.
_HISTORY = """
    INSERT INTO agent_threads
        (id, user_id, repo, title, title_source, setup_script, execution_profile,
         created_at, updated_at, pinned_at, archived_at, deleted_at)
    SELECT 'athr_fill_' || g, 'user-' || (1 + g % 2), 'org/repo', 'history', 'fallback',
           NULL, 'trusted-v1', TIMESTAMPTZ '2026-01-01', TIMESTAMPTZ '2026-01-01'
           + make_interval(mins => CASE WHEN g % 4 = 0 THEN 500 ELSE g END),
           CASE WHEN g % 5 = 0 THEN TIMESTAMPTZ '2026-02-01' END,
           CASE WHEN g % 6 = 0 THEN TIMESTAMPTZ '2026-02-01' END,
           CASE WHEN g % 7 = 0 THEN TIMESTAMPTZ '2026-02-01' END
    FROM generate_series(1, 40) g;
    INSERT INTO agent_jobs
        (id, thread_id, user_id, parent_job_id, turn_no, native_turn_no,
         task_prompt, runtime, model, state, created_at, updated_at)
    SELECT 'ajob_fill_' || g || '_' || turn, 'athr_fill_' || g, 'user-' || (1 + g % 2),
           CASE WHEN turn > 1 THEN 'ajob_fill_' || g || '_' || (turn - 1) END,
           turn, turn, 'p', 'claude-code', 'glm-5.1', 'succeeded', TIMESTAMPTZ '2026-01-01',
           TIMESTAMPTZ '2026-01-01' + make_interval(
               mins => CASE WHEN turn = 1 AND g % 3 = 0 THEN 400 ELSE g + 10 * turn END)
    FROM generate_series(1, 40) g CROSS JOIN generate_series(1, 1 + g % 3) turn
    WHERE g % 13 <> 0;
"""

#: The activity the list worked out on every read before this revision, as it
#: did: conversations without a turn were not listed at all.
_ACTIVITY_BEFORE = """
    SELECT t.id, GREATEST(t.updated_at, freshest.updated_at) AS activity
    FROM agent_threads t
    CROSS JOIN LATERAL (
        SELECT j.updated_at FROM agent_jobs j
        WHERE j.thread_id = t.id AND j.user_id = t.user_id
        ORDER BY j.updated_at DESC
        LIMIT 1
    ) freshest
"""


async def test_the_upgrade_fills_activity_as_the_list_worked_it_out(upgrade_store: Storage):
    """Every conversation's filled time is the one its page read showed; no revision moves."""
    config = db_config()
    downgrade_to(config, "0153_autoscaling_provider")
    conn = await asyncpg.connect(**config)
    try:
        await conn.execute(_HISTORY)
        before = {row["id"]: row["activity"] for row in await conn.fetch(_ACTIVITY_BEFORE)}
        threads = await conn.fetch("SELECT id, revision FROM agent_threads ORDER BY id")
    finally:
        await conn.close()
    apply_migrations(config, "0154_conversation_activity")
    conn = await asyncpg.connect(**config)
    try:
        filled = await conn.fetch(
            "SELECT id, last_activity_at, revision FROM agent_threads ORDER BY id"
        )
    finally:
        await conn.close()
    assert len(before) < len(threads) == 40
    assert {row["id"]: row["last_activity_at"] for row in filled} == {
        row["id"]: before.get(row["id"]) for row in threads
    }
    assert [row["revision"] for row in filled] == [row["revision"] for row in threads]


# ── The same pages as before ──────────────────────────────────────────

#: Two owners' conversations: pinned (two at one time), archived, deleted, in
#: two repositories and none, titles to search, blocks of ten sharing one
#: activity time, some updated after their turns, some whose earlier turn was
#: written last, and some with no turn.
_VARIED = """
    INSERT INTO agent_threads
        (id, user_id, repo, title, title_source, setup_script, execution_profile,
         created_at, updated_at, pinned_at, archived_at, deleted_at)
    SELECT 'athr_page_' || lpad(g::text, 3, '0'),
           CASE WHEN g % 9 = 0 THEN 'user-2' ELSE 'user-1' END,
           CASE g % 4 WHEN 0 THEN NULL WHEN 1 THEN 'org/alpha' ELSE 'org/beta' END,
           CASE g % 3 WHEN 0 THEN 'Fix the login flow' WHEN 1 THEN 'Update the docs'
                      ELSE 'LOGIN page copy' END,
           'manual', NULL, 'trusted-v1', TIMESTAMPTZ '2026-01-01',
           TIMESTAMPTZ '2026-01-01' + make_interval(
               mins => CASE WHEN g % 10 < 4 THEN 300 ELSE (g * 37) % 61 + 200 * (g % 2) END),
           CASE WHEN g % 11 = 0 THEN TIMESTAMPTZ '2026-03-01' + make_interval(mins => g % 2) END,
           CASE WHEN g % 7 = 3 THEN TIMESTAMPTZ '2026-03-02' END,
           CASE WHEN g % 13 = 5 THEN TIMESTAMPTZ '2026-03-03' END
    FROM generate_series(1, 90) g;
    INSERT INTO agent_jobs
        (id, thread_id, user_id, parent_job_id, turn_no, native_turn_no,
         task_prompt, runtime, model, state, created_at, updated_at)
    SELECT 'ajob_page_' || lpad(g::text, 3, '0') || '_' || turn,
           'athr_page_' || lpad(g::text, 3, '0'),
           CASE WHEN g % 9 = 0 THEN 'user-2' ELSE 'user-1' END,
           CASE WHEN turn > 1 THEN 'ajob_page_' || lpad(g::text, 3, '0') || '_' || (turn - 1) END,
           turn, turn, 'p', 'claude-code', 'glm-5.1', 'succeeded', TIMESTAMPTZ '2026-01-01',
           TIMESTAMPTZ '2026-01-01' + make_interval(
               mins => CASE WHEN g % 10 < 4 THEN 300
                            WHEN turn = 1 AND g % 5 = 0 THEN 250
                            ELSE (g * 53 + turn) % 61 + 100 END)
    FROM generate_series(1, 90) g CROSS JOIN generate_series(1, 1 + g % 3) turn
    WHERE g % 17 <> 0;
"""

#: How a page was read before this revision, verbatim: the activity of every
#: conversation the owner has, worked out, then the page.
_PAGE_BEFORE = f"""
    WITH owned AS (
        SELECT t.id AS thread_id, t.title, t.pinned_at,
               t.archived_at IS NOT NULL AS archived,
               GREATEST(t.updated_at, freshest.updated_at) AS last_activity_at
        FROM agent_threads t
        CROSS JOIN LATERAL (
            SELECT j.updated_at
            FROM agent_jobs j
            WHERE j.thread_id = t.id AND j.user_id = $1
            ORDER BY j.updated_at DESC
            LIMIT 1
        ) freshest
        WHERE t.user_id = $1 AND t.deleted_at IS NULL
          AND ($2::text IS NULL OR t.repo = $2)
          AND (NOT $11::boolean OR t.repo IS NULL)
          AND ($3::text = '' OR POSITION(LOWER($3) IN LOWER(t.title)) > 0
               OR POSITION(LOWER($3) IN LOWER(t.repo)) > 0)
          AND ($4::boolean OR t.archived_at IS NULL)
          AND ($10::boolean IS NULL OR (t.pinned_at IS NOT NULL) = $10)
    ), page AS (
        SELECT * FROM owned
        WHERE ($6::boolean IS NULL OR (
              pinned_at IS NOT NULL,
              COALESCE(pinned_at, '-infinity'::timestamptz),
              last_activity_at, thread_id
          ) < (
              $6, COALESCE($7::timestamptz, '-infinity'::timestamptz),
              $8::timestamptz, $9::text
          ))
        ORDER BY pinned_at DESC NULLS LAST, last_activity_at DESC, thread_id DESC
        LIMIT $5
    )
    SELECT {QUALIFIED_JOB_SUMMARY_COLUMNS}, page.title, page.pinned_at,
           page.archived, page.last_activity_at
    FROM page
    JOIN agent_threads t ON t.id = page.thread_id
    JOIN LATERAL (
        SELECT * FROM agent_jobs latest
        WHERE latest.thread_id = page.thread_id AND latest.user_id = $1
        ORDER BY latest.turn_no DESC
        LIMIT 1
    ) j ON TRUE
    ORDER BY page.pinned_at DESC NULLS LAST,
             page.last_activity_at DESC, page.thread_id DESC
"""


async def _pages_before(pool, scope: dict[str, Any], limit: int) -> list[list[tuple]]:
    """Every page of ``scope``, read as before, each page's rows as the list shows them."""
    pages: list[list[tuple]] = []
    boundary: tuple = (None, None, None, None)
    while True:
        async with pool.acquire() as conn, conn.transaction(readonly=True):
            await conn.execute(CUSTOM_PLANS_SQL)
            rows = await conn.fetch(
                _PAGE_BEFORE,
                scope["user_id"],
                scope.get("repo"),
                scope.get("q", ""),
                scope.get("include_archived", False),
                limit + 1,
                *boundary,
                scope.get("pinned"),
                scope.get("temporary", False),
            )
        pages.append(
            [
                (
                    row["thread_id"],
                    row["id"],
                    row["title"],
                    row["archived"],
                    row["last_activity_at"],
                )
                for row in rows[:limit]
            ]
        )
        if len(rows) <= limit:
            return pages
        last = rows[limit - 1]
        boundary = (
            last["pinned_at"] is not None,
            last["pinned_at"],
            last["last_activity_at"],
            last["thread_id"],
        )


async def _pages_now(
    queries: PostgresConversationQueries, scope: dict[str, Any], limit: int
) -> list[list[tuple]]:
    """Every page of ``scope``, read through the repository's cursors."""
    pages: list[list[tuple]] = []
    cursor = None
    while True:
        page = await queries.list_conversations(**scope, limit=limit, cursor=cursor)
        pages.append(
            [
                (
                    item["job"]["thread_id"],
                    item["job"]["id"],
                    item["title"],
                    item["archived"],
                    item["last_activity_at"],
                )
                for item in page["conversations"]
            ]
        )
        cursor = page["next_cursor"]
        if cursor is None:
            return pages


@pytest.mark.parametrize(
    "scope",
    [
        pytest.param({}, id="everything"),
        pytest.param({"pinned": True}, id="pinned"),
        pytest.param({"pinned": False}, id="unpinned"),
        pytest.param({"repo": "org/alpha"}, id="repo"),
        pytest.param({"repo": "org/beta", "pinned": False}, id="repo-unpinned"),
        pytest.param({"temporary": True}, id="temporary"),
        pytest.param({"temporary": True, "pinned": False}, id="temporary-unpinned"),
        pytest.param({"q": "login"}, id="search"),
        pytest.param({"q": "ORG/BETA", "pinned": False}, id="search-repo"),
        pytest.param({"q": "docs", "include_archived": True}, id="search-archived"),
        pytest.param({"include_archived": True}, id="archived"),
        pytest.param({"include_archived": True, "repo": "org/beta"}, id="archived-repo"),
        pytest.param({"user_id": "user-2"}, id="another-owner"),
    ],
)
async def test_the_list_pages_exactly_as_it_did_before(
    conversation_db, conversation_queries: PostgresConversationQueries, scope: dict[str, Any]
):
    """The same conversations, in the same order, on the same pages, at every page size."""
    async with conversation_db.acquire() as conn:
        await conn.execute(_VARIED)
    scope = {"user_id": _OWNER, **scope}
    for limit in (1, 4, 50):
        now = await _pages_now(conversation_queries, scope, limit)
        assert now == await _pages_before(conversation_db, scope, limit), limit
    listed = [row for page in now for row in page]
    assert listed and len({row[0] for row in listed}) == len(listed)


async def test_a_cursor_from_another_scope_is_not_followed(
    conversation_db, conversation_queries: PostgresConversationQueries
):
    """A cursor stays its owner's and its filters', a hint and never authority."""
    async with conversation_db.acquire() as conn:
        await conn.execute(_VARIED)
    first = await conversation_queries.list_conversations(user_id=_OWNER, limit=4)
    assert first["next_cursor"] is not None
    for scope in ({"user_id": "user-2"}, {"user_id": _OWNER, "pinned": False}):
        with pytest.raises(ValueError, match="Invalid conversation cursor"):
            await conversation_queries.list_conversations(
                **scope, limit=4, cursor=first["next_cursor"]
            )


# ── What a page reads ─────────────────────────────────────────────────

#: The owner whose list is read: this many conversations, one turn each.
_LISTED = 2000

#: Other owners' conversations, without turns: rows in the table the owner's
#: page must not read.
_UNLISTED = 20000


def _plan_nodes(node: dict[str, Any]) -> list[dict[str, Any]]:
    """Every node of one ``EXPLAIN (FORMAT JSON)`` plan, subplans included."""
    return [node, *(item for child in node.get("Plans", []) for item in _plan_nodes(child))]


async def test_a_page_reads_only_the_turns_it_shows(conversation_db):
    """The first page is read from the activity index, and no other conversation's turns.

    Worked out on every read, the activity of an owner with 5,000 conversations
    cost a probe of each one's turns and some 15,000 buffers for a page of 50
    (#815). Read from the column, a page touches the turns of the conversations
    it shows, once each.
    """
    async with conversation_db.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO agent_threads
                (id, user_id, repo, title, title_source, setup_script, execution_profile)
            SELECT 'athr_read_' || g, $1, 'org/repo-' || g % 4, 'history', 'fallback',
                   NULL, 'trusted-v1'
            FROM generate_series(1, $2) g
            UNION ALL
            SELECT 'athr_other_' || g, 'other-' || g, 'org/other', 'history', 'fallback',
                   NULL, 'trusted-v1'
            FROM generate_series(1, $3) g
            """,
            _OWNER,
            _LISTED,
            _UNLISTED,
        )
        await conn.execute(
            """
            INSERT INTO agent_jobs
                (id, thread_id, user_id, turn_no, native_turn_no, task_prompt, runtime,
                 model, state, updated_at)
            SELECT 'ajob_read_' || g, 'athr_read_' || g, $1, 1, 1, 'p', 'claude-code',
                   'glm-5.1', 'succeeded', NOW() - make_interval(secs => (g * 7919) % $2)
            FROM generate_series(1, $2) g
            """,
            _OWNER,
            _LISTED,
        )
        await conn.execute("ANALYZE agent_threads, agent_jobs")
    captured: list[Any] = []

    async def capture_queries(conn: asyncpg.Connection) -> None:
        conn.add_query_logger(captured.append)

    reading_pool = await asyncpg.create_pool(
        **db_config(), min_size=1, max_size=1, init=capture_queries
    )
    try:
        page = await PostgresConversationQueries(reading_pool).list_conversations(
            user_id=_OWNER, limit=50
        )
    finally:
        await reading_pool.close()
    assert len(page["conversations"]) == 50
    (statement,) = [item for item in captured if "t.last_activity_at IS NOT NULL" in item.query]
    async with conversation_db.acquire() as conn, conn.transaction(readonly=True):
        await conn.execute(CUSTOM_PLANS_SQL)
        [plan] = json.loads(
            await conn.fetchval(
                f"EXPLAIN (ANALYZE, FORMAT JSON) {statement.query}", *statement.args
            )
        )
    nodes = _plan_nodes(plan["Plan"])
    assert any(node.get("Index Name") == "idx_agent_threads_activity" for node in nodes), plan
    # Nothing is read once per conversation the owner has: at most once per row
    # of the page, and the one row past it that says there is another page.
    assert max(node["Actual Loops"] for node in nodes) <= 51, plan
