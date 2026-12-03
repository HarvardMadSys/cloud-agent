"""Conversation reads, against a real database.

The unit tier drives these through fakes, so it pins what the *code* does with
rows it is handed. What only Postgres can settle is the thing every one of
these six methods turns on: **the scope is in the query, not in the caller**.

- `get_thread_for_job` and `get_job` answer for their owner and nobody else. A
  missing `WHERE user_id` reads exactly like a correct one until two people
  have jobs, at which point one is reading the other's task prompt.
- `list_projects` groups by repo and filters by archive state; the scoping is
  in the join, so a user's project list cannot contain a repo only somebody
  else has run in.
- `list_conversations` and `list_sessions` page, and a page that is scoped
  wrongly is still a page -- which is why the filtering is asserted here rather
  than only the shape of the result.

Setup goes through the store, because a job is ConversationCommands' to create
and that capability has not moved yet. Every assertion goes through this
repository.

`latest_assistant_message_state` is here for what only Postgres can settle
about it: which rows it reads. Every automatic round calls it as it finishes.
So are an owner's list reads and the read of what changed in their tabs, for
how Postgres plans them: a pooled connection that has already served one five
times still plans it for the owner it reads. And a turn's conversation state,
for what it reads: that conversation's turns, not all of its owner's.
"""

from __future__ import annotations

import json
from typing import Any

import asyncpg
import pytest
from tests.integration.storage.test_agent_job_store import _create_job
from tests.support.db import db_config
from tests.support.plans import PLANNED_EVERY_RUN, read_on_one_connection

from cloud_agent.bootstrap.lifespan import DATABASE_SESSION_SETTINGS, _release_as_is
from cloud_agent.storage.repositories.conversation_queries import PostgresConversationQueries

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_OWNER = "user-1"
_OTHER = "user-2"


# ── Ownership ─────────────────────────────────────────────────────────


async def test_a_job_is_only_read_by_its_owner(
    conversation_store, conversation_queries: PostgresConversationQueries
) -> None:
    """Another user's id answers nothing, and answers it as absence."""
    job = await _create_job(conversation_store)

    assert await conversation_queries.get_job(job["id"]) is not None
    assert (
        await conversation_queries.get_thread_for_job(job_id=job["id"], user_id=_OWNER) is not None
    )
    assert await conversation_queries.get_thread_for_job(job_id=job["id"], user_id=_OTHER) is None


async def test_ownership_is_answered_as_the_full_job_read_answers_it(
    conversation_store, conversation_queries: PostgresConversationQueries, conversation_db
) -> None:
    """The narrow check refuses what the full read's fields refuse, and nothing else."""
    job = await _create_job(conversation_store, user_id=_OWNER)

    def owned(row: dict[str, Any] | None, user_id: str) -> bool:
        return row is not None and row["user_id"] == user_id and row.get("deleted_at") is None

    for user_id in (_OWNER, _OTHER):
        assert await conversation_queries.owns_job(job_id=job["id"], user_id=user_id) == owned(
            await conversation_queries.get_job(job["id"]), user_id
        )
    assert await conversation_queries.owns_job(job_id=job["id"], user_id=_OWNER) is True
    assert await conversation_queries.owns_job(job_id=job["id"], user_id=_OTHER) is False
    assert await conversation_queries.owns_job(job_id="ajob_missing", user_id=_OWNER) is False

    async with conversation_db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_threads SET deleted_at = NOW() WHERE id = $1", job["thread_id"]
        )
    assert owned(await conversation_queries.get_job(job["id"]), _OWNER) is False
    assert await conversation_queries.owns_job(job_id=job["id"], user_id=_OWNER) is False


async def test_an_unknown_job_answers_nothing(
    conversation_queries: PostgresConversationQueries,
) -> None:
    """Absence and refusal are the same answer, which callers rely on."""
    assert await conversation_queries.get_job("ajob_does_not_exist") is None
    assert (
        await conversation_queries.get_thread_for_job(job_id="ajob_does_not_exist", user_id=_OWNER)
        is None
    )


async def test_the_job_list_is_scoped_to_its_owner(
    conversation_store, conversation_queries: PostgresConversationQueries
) -> None:
    """Two users, one page each: neither sees the other's job."""
    mine = await _create_job(conversation_store, user_id=_OWNER, task_prompt="mine")
    theirs = await _create_job(conversation_store, user_id=_OTHER, task_prompt="theirs")

    mine_page = [row["id"] for row in await conversation_queries.list_jobs(user_id=_OWNER)]
    theirs_page = [row["id"] for row in await conversation_queries.list_jobs(user_id=_OTHER)]

    assert mine["id"] in mine_page and theirs["id"] not in mine_page
    assert theirs["id"] in theirs_page and mine["id"] not in theirs_page


async def test_the_job_list_narrows_to_one_repo(
    conversation_store, conversation_queries: PostgresConversationQueries
) -> None:
    """``repo`` is how the sidebar pages a single project past the global window."""
    here = await _create_job(conversation_store, repo="org/here")
    there = await _create_job(conversation_store, repo="org/there")

    page = [
        row["id"] for row in await conversation_queries.list_jobs(user_id=_OWNER, repo="org/here")
    ]

    assert here["id"] in page
    assert there["id"] not in page


# ── Projects ──────────────────────────────────────────────────────────


async def test_projects_group_by_repo_and_stay_scoped(
    conversation_store, conversation_queries: PostgresConversationQueries
) -> None:
    """A repo only somebody else has run in is not this user's project."""
    await _create_job(conversation_store, user_id=_OWNER, repo="org/mine")
    await _create_job(conversation_store, user_id=_OWNER, repo="org/mine")
    await _create_job(conversation_store, user_id=_OTHER, repo="org/theirs")

    projects = await conversation_queries.list_projects(user_id=_OWNER)

    assert [row["repo"] for row in projects] == ["org/mine"]
    assert projects[0]["task_count"] == 2


async def test_an_archived_project_leaves_the_default_list(
    conversation_store, conversation_queries: PostgresConversationQueries
) -> None:
    """The archive filter is applied to the thread, not to the jobs."""
    job = await _create_job(conversation_store, repo="org/archived")
    await conversation_store.conversation_commands.set_thread_archived(
        job_id=job["id"], user_id=_OWNER, archived=True
    )

    assert await conversation_queries.list_projects(user_id=_OWNER) == []
    assert [
        row["repo"]
        for row in await conversation_queries.list_projects(user_id=_OWNER, archived=True)
    ] == ["org/archived"]


# ── Paged reads ───────────────────────────────────────────────────────


async def test_a_conversation_page_carries_its_own_thread(
    conversation_store, conversation_queries: PostgresConversationQueries
) -> None:
    """The page is complete conversations, keyed by the thread they belong to."""
    job = await _create_job(conversation_store, task_prompt="a conversation")

    page = await conversation_queries.list_conversations(user_id=_OWNER)

    # A conversation carries its thread's identity and its latest turn.
    assert "conversations" in page and "next_cursor" in page
    assert [item["job"]["thread_id"] for item in page["conversations"]] == [job["thread_id"]]


async def test_a_conversation_page_stays_scoped(
    conversation_store, conversation_queries: PostgresConversationQueries
) -> None:
    """Another user's conversation is not in this user's page."""
    await _create_job(conversation_store, user_id=_OTHER, task_prompt="not mine")

    page = await conversation_queries.list_conversations(user_id=_OWNER)

    assert page["conversations"] == []


async def test_a_session_page_stays_scoped(
    conversation_store, conversation_queries: PostgresConversationQueries
) -> None:
    """The session list is the same scoping question, answered in another shape."""
    job = await _create_job(conversation_store, task_prompt="a session")
    await _create_job(conversation_store, user_id=_OTHER, task_prompt="not mine")

    page = await conversation_queries.list_sessions(user_id=_OWNER)

    assert [row["thread_id"] for row in page["sessions"]] == [job["thread_id"]]


async def test_a_row_only_session_page_skips_the_history_aggregate(
    conversation_store, conversation_queries: PostgresConversationQueries
) -> None:
    """``include_summary=False`` returns null counts rather than wrong ones."""
    await _create_job(conversation_store)

    page = await conversation_queries.list_sessions(user_id=_OWNER, include_summary=False)

    assert page["sessions"], "the page should still list the row"
    assert page["total"] is None and page["projects"] is None


# ── Plans ─────────────────────────────────────────────────────────────

#: The owner whose lists are read holds this many conversations in each of four
#: repos, five turns each, and has read every one of them.
_HEAVY_CHATS_PER_REPO = 50

#: Owners sharing the tables with them, one two-turn conversation each, so that
#: the average owner is small, as on a deployment with many owners.
_LIGHT_OWNERS = 300


async def _seed_one_heavy_owner(conn: asyncpg.Connection) -> None:
    """``_OWNER``'s long history among many short ones, read, and analyzed."""
    await conn.execute(
        """
        INSERT INTO agent_threads
            (id, user_id, repo, title, title_source, setup_script, execution_profile)
        SELECT 'athr_heavy_' || g, $1, 'org/repo-' || g % 4, 'history', 'fallback',
               NULL, 'trusted-v1'
        FROM generate_series(1, $2) g
        UNION ALL
        SELECT 'athr_light_' || g, 'light-' || g, 'org/light', 'history', 'fallback',
               NULL, 'trusted-v1'
        FROM generate_series(1, $3) g
        """,
        _OWNER,
        4 * _HEAVY_CHATS_PER_REPO,
        _LIGHT_OWNERS,
    )
    await conn.execute(
        """
        INSERT INTO agent_jobs
            (id, thread_id, user_id, parent_job_id, turn_no, native_turn_no,
             task_prompt, runtime, model, state)
        SELECT 'ajob' || substr(t.id, 5) || '_' || turn, t.id, t.user_id,
               CASE WHEN turn > 1 THEN 'ajob' || substr(t.id, 5) || '_' || (turn - 1) END,
               turn, turn, 'p', 'claude-code', 'glm-5.1', 'succeeded'
        FROM agent_threads t
        CROSS JOIN LATERAL generate_series(1, CASE WHEN t.user_id = $1 THEN 5 ELSE 2 END) turn
        """,
        _OWNER,
    )
    await conn.execute(
        """
        INSERT INTO agent_conversation_read_receipts (user_id, thread_id, job_id, turn_no)
        SELECT DISTINCT ON (thread_id) user_id, thread_id, id, turn_no
        FROM agent_jobs
        ORDER BY thread_id, turn_no DESC
        """
    )
    await conn.execute("ANALYZE agent_threads, agent_jobs, agent_conversation_read_receipts")


@pytest.mark.parametrize(
    ("read", "statement", "statements", "page", "rows"),
    [
        pytest.param("list_projects", "membership_token", 1, None, 4, id="projects"),
        pytest.param("list_jobs", "j.created_at DESC", 1, None, 50, id="jobs"),
        pytest.param("list_conversations", "freshest", 1, "conversations", 50, id="conversations"),
        pytest.param("list_sessions", "FROM matched", 2, "sessions", 50, id="sessions"),
        pytest.param(
            "list_read_receipts",
            "agent_conversation_read_receipts",
            1,
            "receipts",
            200,
            id="receipts",
        ),
    ],
)
async def test_an_owners_list_is_planned_for_that_owner_on_every_read(
    conversation_db, read: str, statement: str, statements: int, page: str | None, rows: int
) -> None:
    """A connection that has served a list read five times still plans it for its owner.

    asyncpg prepares each statement once per pooled connection, and after five
    runs Postgres may switch a prepared statement to a generic plan, made
    without the owner's id and so for an owner of average size. For these
    reads that plan was a nested loop that read a heavy owner's turns again
    for each of their conversations: with 50,000 turns the project list took
    18 s instead of 0.3 s, and the session list 47 s instead of 0.4 s. Seven
    reads on the one connection of a pool that releases connections the way
    the service's pool does: every statement is planned for the owner every
    time, and nothing the read sets stays on the connection.
    """
    async with conversation_db.acquire() as conn:
        await _seed_one_heavy_owner(conn)

    reading_pool = await asyncpg.create_pool(
        **db_config(),
        min_size=1,
        max_size=1,
        server_settings=DATABASE_SESSION_SETTINGS,
        reset=_release_as_is,
    )
    try:
        reader = getattr(PostgresConversationQueries(reading_pool), read)
        answers = [await reader(user_id=_OWNER) for _ in range(7)]
        async with reading_pool.acquire() as conn:
            plans = await conn.fetch(
                "SELECT generic_plans, custom_plans FROM pg_prepared_statements"
                " WHERE statement LIKE $1",
                f"%{statement}%",
            )
            setting = await conn.fetchval("SHOW plan_cache_mode")
    finally:
        await reading_pool.close()

    # Each statement the read prepared was planned for its owner all seven times.
    assert [dict(row) for row in plans] == [{"generic_plans": 0, "custom_plans": 7}] * statements
    # Nothing the read set is left on the pooled connection for the next caller.
    assert setting == "auto"
    assert all(answer == answers[0] for answer in answers)
    assert len(answers[0] if page is None else answers[0][page]) == rows


#: The conversations whose turn and title change at once, in one batch.
_CHANGED = 20


async def test_an_owners_changes_are_planned_for_that_owner_on_every_read(
    conversation_db,
) -> None:
    """Each of an owner's tabs reads what changed, for every change: planned for the owner.

    The generic plan looked for the changed rows among all of the owner's
    rather than by their ids: with 10,000 conversations, 2 to 10 ms instead of
    0.5 ms, for every change each tab is sent. Seven reads on one connection,
    as the list reads above: both statements are planned for the owner every
    time, and nothing the read sets stays on the connection.
    """
    async with conversation_db.acquire() as conn:
        await _seed_one_heavy_owner(conn)
    changed = range(1, _CHANGED + 1)
    job_ids = [f"ajob_heavy_{n}_5" for n in changed]
    thread_ids = [f"athr_heavy_{n}" for n in changed]

    answers, plans, setting = await read_on_one_connection(
        lambda pool: PostgresConversationQueries(pool).owner_changes(
            user_id=_OWNER, job_ids=job_ids, thread_ids=thread_ids
        ),
        "= ANY($2::text[])",
    )

    assert plans == [PLANNED_EVERY_RUN] * 2
    assert setting == "auto"
    assert all(answer == answers[0] for answer in answers)
    assert [len(answers[0]["jobs"]), len(answers[0]["threads"])] == [_CHANGED, _CHANGED]


#: The turns of each of the heavy owner's conversations (``_seed_one_heavy_owner``).
_HEAVY_TURNS = 5


async def test_a_turns_conversation_state_is_read_from_its_own_conversation(
    conversation_db,
) -> None:
    """Every read of a turn reports its conversation's state, from that conversation's turns.

    Each turn carries its conversation's owner, so the owner narrows nothing
    the conversation has not. Given it anyway, Postgres combined each probe
    with the owner's own index, which reads the ids of every turn the owner
    has: 50,000 of them for a heavy owner, for each conversation reported, in
    any plan. The plan check runs the statement the read actually sends.
    """
    async with conversation_db.acquire() as conn:
        await _seed_one_heavy_owner(conn)
        indexes = {
            row["indexname"]
            for row in await conn.fetch(
                "SELECT indexname FROM pg_indexes WHERE tablename = 'agent_jobs'"
            )
        }

    captured: list[Any] = []

    async def capture_queries(conn: asyncpg.Connection) -> None:
        conn.add_query_logger(captured.append)

    reading_pool = await asyncpg.create_pool(
        **db_config(), min_size=1, max_size=1, init=capture_queries
    )
    try:
        job = await PostgresConversationQueries(reading_pool).get_job("ajob_heavy_7_5")
    finally:
        await reading_pool.close()
    assert job is not None
    assert job["conversation_state"] == "idle"

    (statement,) = [item for item in captured if "conversation_state" in item.query]
    async with conversation_db.acquire() as conn:
        plan = await conn.fetchval(
            f"EXPLAIN (ANALYZE, FORMAT JSON) {statement.query}", *statement.args
        )
    read = sum(
        (node["Actual Rows"] + node.get("Rows Removed by Filter", 0)) * node["Actual Loops"]
        for node in _plan_nodes(json.loads(plan)[0]["Plan"])
        if node.get("Relation Name") == "agent_jobs" or node.get("Index Name") in indexes
    )
    assert read <= _HEAVY_TURNS, f"read {read} turns to report a conversation of {_HEAVY_TURNS}"


# ── The final message of a turn ───────────────────────────────────────

#: Conversations whose transcripts share the table with the one under test.
_TRANSCRIPT_CHATS = 1000

#: The messages the conversation under test holds: two turns, one reply twice.
_OWN_MESSAGES = 5


def _plan_nodes(node: dict[str, Any]) -> list[dict[str, Any]]:
    """Every node of one ``EXPLAIN (FORMAT JSON)`` plan, subplans included."""
    return [node, *(item for child in node.get("Plans", []) for item in _plan_nodes(child))]


async def _seed_transcripts(conn: asyncpg.Connection, turns: list[int]) -> None:
    """Every conversation's prompt and reply for ``turns``, oldest first."""
    await conn.execute(
        """
        INSERT INTO agent_thread_messages (thread_id, job_id, role, content)
        SELECT j.thread_id, j.id, role.name, role.name || ' of ' || j.id
        FROM agent_jobs j CROSS JOIN (VALUES ('user'), ('assistant')) AS role(name)
        WHERE j.turn_no = ANY($1::int[])
        ORDER BY j.turn_no, j.id, role.name DESC
        """,
        turns,
    )


async def test_a_turns_final_message_is_read_from_its_own_conversation(conversation_db) -> None:
    """Every automatic round reads its final message as it finishes: one transcript, not all.

    The message table holds every conversation's transcript, and nothing
    indexes a reply by its job. Read by job alone, each finishing round read
    the table until it reached that reply -- all of it, in the plan a large
    table gets -- so the read grew with everything anyone had been answered
    since. The plan check runs the statement the read actually sends.
    """
    async with conversation_db.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO agent_threads
                (id, user_id, repo, title, title_source, setup_script, execution_profile)
            SELECT 'athr_tx_' || g, $2, 'example-org/example-repo', 'history', 'fallback',
                   NULL, 'trusted-v1'
            FROM generate_series(1, $1) g
            """,
            _TRANSCRIPT_CHATS,
            _OWNER,
        )
        await conn.execute(
            """
            INSERT INTO agent_jobs
                (id, thread_id, user_id, parent_job_id, turn_no, native_turn_no,
                 task_prompt, runtime, model, state)
            SELECT 'ajob_tx_' || g || '_' || turn, 'athr_tx_' || g, $2,
                   CASE WHEN turn = 2 THEN 'ajob_tx_' || g || '_1' END, turn, turn,
                   'p', 'claude-code', 'glm-5.1', 'succeeded'
            FROM generate_series(1, $1) g CROSS JOIN generate_series(1, 2) turn
            """,
            _TRANSCRIPT_CHATS,
            _OWNER,
        )
        await _seed_transcripts(conn, [1])
        # The turn under test answered twice; its last reply is its report.
        await conn.execute(
            "INSERT INTO agent_thread_messages (thread_id, job_id, role, content, truncated) "
            "VALUES ('athr_tx_7', 'ajob_tx_7_1', 'assistant', 'the final answer', TRUE)"
        )
        # Every conversation went on talking after it.
        await _seed_transcripts(conn, [2])
        await conn.execute("ANALYZE agent_jobs")
        await conn.execute("ANALYZE agent_thread_messages")

    captured: list[Any] = []

    async def capture_queries(conn: asyncpg.Connection) -> None:
        conn.add_query_logger(captured.append)

    reading_pool = await asyncpg.create_pool(
        **db_config(), min_size=1, max_size=1, init=capture_queries
    )
    try:
        state = await PostgresConversationQueries(reading_pool).latest_assistant_message_state(
            job_id="ajob_tx_7_1"
        )
    finally:
        await reading_pool.close()
    assert state == {"content": "the final answer", "truncated": True}

    (statement,) = [item for item in captured if "agent_thread_messages" in item.query]
    async with conversation_db.acquire() as conn:
        plan = await conn.fetchval(
            f"EXPLAIN (ANALYZE, FORMAT JSON) {statement.query}", *statement.args
        )
    read = sum(
        (node["Actual Rows"] + node.get("Rows Removed by Filter", 0)) * node["Actual Loops"]
        for node in _plan_nodes(json.loads(plan)[0]["Plan"])
        if node.get("Relation Name") == "agent_thread_messages"
    )
    assert read <= _OWN_MESSAGES, f"read {read} messages to find one of {_OWN_MESSAGES}"
