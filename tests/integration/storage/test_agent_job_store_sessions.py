"""PostgreSQL thread-event and session query behavior."""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.agent_jobs import (
    claim_job as _claim,
    create_job as _create_job,
    reserve_shared_chat as _reserve_shared_chat,
)
from tests.support.db import heartbeat_one
from tests.support.follow_ups import append_follow_up
from tests.support.held_claims import recorded

from cloud_agent.domain.conversation_refusals import SelectedSessionsNotFound, SessionArchived
from cloud_agent.storage._sql.plans import CUSTOM_PLANS_SQL

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def test_thread_events_span_every_turn_and_page(job_pool, job_store: Storage):
    """A thread's complete log stays ordered and pageable across follow-ups."""
    first = await _create_job(job_store)
    claim = await _claim(job_store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None
    for kind in ("tool_use", "tool_result", "message"):
        await job_store.attempt_commands.append_event(
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"],
            event_type=kind,
            payload={"marker": kind},
        )
    await job_store.attempt_commands.transition(
        job_id=first["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        from_states=("running",),
        to_state="failed",
        detail="synthetic first-turn failure",
    )
    second = await append_follow_up(
        job_pool, parent_job_id=first["id"], user_id="user-1", prompt="and the docs"
    )
    assert second is not None

    whole = await job_store.execution_queries.list_thread_events_after(
        job_id=second["id"], user_id="user-1"
    )
    assert whole is not None
    events, more = whole
    assert [event["event_type"] for event in events] == ["tool_use", "tool_result", "message"]
    assert all(event["turn_no"] == 1 for event in events)
    assert json.loads(events[0]["payload_json"]) == {"marker": "tool_use"}
    assert more is False

    page = await job_store.execution_queries.list_thread_events_after(
        job_id=second["id"], user_id="user-1", limit=2
    )
    assert page == (events[:2], True)
    rest = await job_store.execution_queries.list_thread_events_after(
        job_id=second["id"], user_id="user-1", after_id=events[1]["id"]
    )
    assert rest == (events[2:], False)


async def test_session_pages_count_threads_and_keep_long_conversation_titles(
    job_pool, job_store: Storage
):
    """A long thread cannot consume the history window or replace its title."""
    jobs = [await _create_job(job_store, task_prompt=f"History task {index}") for index in range(6)]
    long_thread = jobs[0]
    # More turns than one page holds: paging by turn would fill it with this thread.
    for index in range(6):
        child = await append_follow_up(
            job_pool, parent_job_id=long_thread["id"], user_id="user-1", prompt=f"Follow-up {index}"
        )
        assert child is not None and child["turn_no"] == index + 2
    await job_store.conversation_commands.set_sessions_archived(
        thread_ids=[job["thread_id"] for job in jobs], user_id="user-1", archived=True
    )
    first = await job_store.conversation_queries.list_sessions(
        user_id="user-1", archived=True, limit=5
    )
    assert first["total"] == 6 and len(first["sessions"]) == 5
    assert first["next_cursor"] is not None
    # Removing a preceding row must not skip the next conversation, as an
    # offset cursor would. Counts reflect the current owner history.
    await job_store.conversation_commands.set_sessions_archived(
        thread_ids=[first["sessions"][0]["thread_id"]], user_id="user-1", archived=False
    )
    second = await job_store.conversation_queries.list_sessions(
        user_id="user-1", archived=True, limit=5, cursor=first["next_cursor"]
    )
    assert second["total"] == 5 and len(second["sessions"]) == 1
    assert second["next_cursor"] is None
    all_sessions = first["sessions"] + second["sessions"]
    assert {session["thread_id"] for session in all_sessions} == {job["thread_id"] for job in jobs}
    long_session = next(row for row in all_sessions if row["thread_id"] == long_thread["thread_id"])
    assert long_session["title"] == "History task 0"
    assert long_session["job"]["turn_no"] == 7
    assert long_session["job"]["task_prompt"] == "Follow-up 5"
    assert long_session["job"]["archived_at"] == long_session["archived_at"]


async def test_archived_sessions_page_by_archive_time_through_its_index(
    job_pool, job_store: Storage
):
    """Every page follows the last, ties included, and reads no conversation behind it."""
    for index in range(9):
        await _create_job(job_store, task_prompt=f"History task {index}")
    left_active = await _create_job(job_store, task_prompt="still here")
    # Three conversations share each archive time, against the order they were made in.
    await job_pool.execute(
        "WITH numbered AS (SELECT id, row_number() OVER (ORDER BY created_at, id) AS n "
        "FROM agent_threads WHERE id <> $1) "
        "UPDATE agent_threads t SET archived_at = "
        "TIMESTAMPTZ '2026-01-10 00:00+00' - make_interval(days => ((n - 1) / 3)::int) "
        "FROM numbered WHERE numbered.id = t.id",
        left_active["thread_id"],
    )
    expected = [
        row["id"]
        for row in await job_pool.fetch(
            "SELECT t.id FROM agent_threads t JOIN agent_jobs j ON j.thread_id = t.id "
            "WHERE t.archived_at IS NOT NULL "
            "ORDER BY COALESCE(t.archived_at, j.created_at) DESC, t.id DESC"
        )
    ]

    captured: list[Any] = []
    async with recorded(captured) as store:
        seen: list[str] = []
        cursor = None
        for size in (2, 2, 2, 2, 1):
            page = await store.conversation_queries.list_sessions(
                user_id="user-1", archived=True, limit=2, cursor=cursor, include_summary=False
            )
            assert len(page["sessions"]) == size
            seen += [session["thread_id"] for session in page["sessions"]]
            cursor = page["next_cursor"]
    assert cursor is None
    assert len(set(expected)) == 9 and seen == expected

    active = await job_store.conversation_queries.list_sessions(user_id="user-1", archived=False)
    assert [row["thread_id"] for row in active["sessions"]] == [left_active["thread_id"]]

    pages = [entry for entry in captured if "ORDER BY t.sort_at DESC" in entry.query]
    async with job_pool.acquire() as conn, conn.transaction():
        await conn.execute(CUSTOM_PLANS_SQL)
        # Tables this small are read whole; what matters is that the index can give the order.
        await conn.execute("SET LOCAL enable_seqscan = off")
        await conn.execute("SET LOCAL enable_bitmapscan = off")
        for entry in (pages[0], pages[1]):
            plan = "\n".join(
                row[0] for row in await conn.fetch(f"EXPLAIN {entry.query}", *entry.args)
            )
            assert "idx_agent_threads_archive_history" in plan
            assert "Sort Key: t.archived_at" not in plan


async def test_session_search_state_and_project_facets_apply_before_pagination(
    job_pool,
    job_store: Storage,
):
    target = await _create_job(job_store, task_prompt="Repair 100%_ Coverage", repo="acme/api")
    other_project = await _create_job(job_store, task_prompt="Repair Dashboard", repo="acme/web")
    needs_review = await _create_job(job_store, task_prompt="Repair renderer", repo="acme/api")
    foreign = await _create_job(job_store, user_id="user-2", task_prompt="Repair 100%_ Coverage")
    for job in (target, other_project, needs_review, foreign):
        await job_store.conversation_commands.set_thread_archived(
            job_id=job["id"], user_id=job["user_id"], archived=True
        )
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_jobs SET state = 'succeeded', "
            "native_turn_no = COALESCE(native_turn_no, turn_no)"
        )
        await conn.execute(
            "UPDATE agent_jobs SET published_pr_url = 'https://example.test/pr/1' "
            "WHERE id = ANY($1::text[])",
            [target["id"], other_project["id"]],
        )
    literal = await job_store.conversation_queries.list_sessions(
        user_id="user-1", archived=True, search="100%_"
    )
    assert [row["thread_id"] for row in literal["sessions"]] == [target["thread_id"]]
    found = await job_store.conversation_queries.list_sessions(
        user_id="user-1", archived=True, search="rEPAir", state="done", repo="acme/api", limit=1
    )
    assert found["total"] == 1
    assert found["projects"] == [{"repo": "acme/api", "count": 1}, {"repo": "acme/web", "count": 1}]
    assert found["sessions"][0]["thread_id"] == target["thread_id"]
    review = await job_store.conversation_queries.list_sessions(
        user_id="user-1", archived=True, state="needs_review"
    )
    assert review["total"] == 1 and review["sessions"][0]["thread_id"] == needs_review["thread_id"]
    missing = await job_store.conversation_queries.list_sessions(
        user_id="user-1", archived=True, repo="acme/missing"
    )
    assert missing["total"] == 0 and missing["sessions"] == []
    assert missing["projects"] == [
        {"repo": "acme/api", "count": 2},
        {"repo": "acme/web", "count": 1},
    ]


async def test_idle_sessions_filter_latest_turn_before_pagination_and_facets(
    job_pool, job_store: Storage
):
    completed = await _create_job(job_store, task_prompt="Completed", repo="acme/api")
    published = await _create_job(job_store, task_prompt="Published", repo="acme/web")
    stopped = await _create_job(job_store, task_prompt="Stopped", repo="acme/api")
    older_completed = await _create_job(job_store, task_prompt="Continued", repo="acme/api")
    follow_up = await append_follow_up(
        job_pool, parent_job_id=older_completed["id"], user_id="user-1", prompt="Continue working"
    )
    assert follow_up is not None and follow_up["state"] == "queued"
    foreign = await _create_job(job_store, user_id="user-2", repo="acme/api")
    unarchived = await _create_job(job_store, repo="acme/api")
    excluded = [
        await _create_job(job_store, task_prompt=state) for state in ("failed", "queued", "running")
    ]
    states = [
        (completed, "succeeded"),
        (published, "succeeded"),
        (stopped, "cancelled"),
        (older_completed, "succeeded"),
        (foreign, "succeeded"),
        (unarchived, "succeeded"),
        *zip(excluded, ("failed", "queued", "running"), strict=True),
    ]
    for job, state in states:
        async with job_pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_jobs SET state = $2, "
                "native_turn_no = CASE WHEN $2 = 'succeeded' THEN turn_no ELSE NULL END "
                "WHERE id = $1",
                job["id"],
                state,
            )
        if job is not unarchived:
            await job_store.conversation_commands.set_thread_archived(
                job_id=job["id"], user_id=job["user_id"], archived=True
            )
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_jobs SET published_pr_url = 'https://example.test/pr/1' WHERE id = $1",
            published["id"],
        )
    cursor = None
    found = []
    for _ in range(3):
        page = await job_store.conversation_queries.list_sessions(
            user_id="user-1", archived=True, state="idle", limit=1, cursor=cursor
        )
        assert page["total"] == 3
        assert page["projects"] == [
            {"repo": "acme/api", "count": 2},
            {"repo": "acme/web", "count": 1},
        ]
        found.extend(page["sessions"])
        cursor = page["next_cursor"]
    assert cursor is None
    assert {row["thread_id"] for row in found} == {
        completed["thread_id"],
        published["thread_id"],
        stopped["thread_id"],
    }
    assert {row["job"]["state"] for row in found} == {"succeeded", "cancelled"}

    project = await job_store.conversation_queries.list_sessions(
        user_id="user-1", archived=True, state="idle", repo="acme/api"
    )
    assert project["total"] == 2
    assert {row["thread_id"] for row in project["sessions"]} == {
        completed["thread_id"],
        stopped["thread_id"],
    }
    assert project["projects"] == page["projects"]


async def test_conversation_state_keeps_active_work_visible_after_cancelling_queued_turn(
    job_pool,
    job_store: Storage,
):
    first = await _create_job(job_store)
    follow_up = await append_follow_up(
        job_pool, parent_job_id=first["id"], user_id="user-1", prompt="Queued follow-up"
    )
    assert follow_up is not None and follow_up["state"] == "queued"
    assert (await job_store.conversation_queries.get_job(first["id"]))[
        "conversation_state"
    ] == "queued"
    async with job_pool.acquire() as conn:
        await conn.execute("UPDATE agent_jobs SET state = 'running' WHERE id = $1", first["id"])
    assert (
        await job_store.attempt_commands.request_cancel(job_id=follow_up["id"], user_id="user-1")
        == "cancelled"
    )

    for job_id in (first["id"], follow_up["id"]):
        assert (await job_store.conversation_queries.get_job(job_id))[
            "conversation_state"
        ] == "running"
    conversation = (await job_store.conversation_queries.list_conversations(user_id="user-1"))[
        "conversations"
    ][0]["job"]
    assert conversation["id"] == follow_up["id"]
    assert conversation["state"] == "cancelled"
    assert conversation["conversation_state"] == "running"
    assert (await job_store.conversation_queries.list_sessions(user_id="user-1", state="running"))[
        "total"
    ] == 1
    assert (await job_store.conversation_queries.list_sessions(user_id="user-1", state="idle"))[
        "total"
    ] == 0

    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_jobs SET state = 'succeeded', native_turn_no = 1 WHERE id = $1",
            first["id"],
        )
    assert (await job_store.conversation_queries.get_job(first["id"]))[
        "conversation_state"
    ] == "idle"
    assert (await job_store.conversation_queries.get_job(follow_up["id"]))[
        "conversation_state"
    ] == "idle"
    assert (await job_store.conversation_queries.list_sessions(user_id="user-1", state="idle"))[
        "total"
    ] == 1

    async with job_pool.acquire() as conn:
        await conn.execute("UPDATE agent_jobs SET state = 'failed' WHERE id = $1", follow_up["id"])
    historical = await job_store.conversation_queries.get_job(first["id"])
    assert historical["state"] == "succeeded"
    assert historical["conversation_state"] == "failed"
    assert (await job_store.conversation_queries.list_sessions(user_id="user-1", state="failed"))[
        "total"
    ] == 1
    assert (await job_store.conversation_queries.list_sessions(user_id="user-1", state="idle"))[
        "total"
    ] == 0


async def test_session_cursor_is_scoped_to_owner_and_filters(job_store: Storage):
    for _ in range(2):
        job = await _create_job(job_store)
        await job_store.conversation_commands.set_thread_archived(
            job_id=job["id"], user_id="user-1", archived=True
        )
    page = await job_store.conversation_queries.list_sessions(
        user_id="user-1", archived=True, limit=1
    )
    assert page["next_cursor"] is not None
    for overrides in (
        {"user_id": "user-2"},
        {"archived": False},
        {"search": "another title"},
        {"repo": "different/repo"},
        {"state": "queued"},
        {"cursor": "bad cursor"},
    ):
        args = {"user_id": "user-1", "archived": True, "cursor": page["next_cursor"], **overrides}
        with pytest.raises(ValueError, match="Invalid pagination cursor"):
            await job_store.conversation_queries.list_sessions(**args)


async def test_a_cursor_written_before_an_update_still_continues_its_list(job_store: Storage):
    """A page that was open during the update sends the cursor the older version wrote.

    Both are for the whole list of ``user-1``, after a conversation last active in 2099.
    """
    job = await _create_job(job_store)
    sessions = await job_store.conversation_queries.list_sessions(
        user_id="user-1",
        cursor="eyJhdCI6ICIyMDk5LTAxLTAyVDAzOjA0OjA1LjY3ODkwMSswMDowMCIsICJpZCI6ICJhdGhyXzEiLCAic2Nv"
        "cGUiOiAiYmY4OTI1MWQxNDE4NmRiMDE1Zjk2MDRkN2E4NjkwNWExMzQxZmUwOGJjOGMzMWFlNWM0OWFlYTU3ODJk"
        "YzIyMCJ9",
    )
    assert [row["thread_id"] for row in sessions["sessions"]] == [job["thread_id"]]
    conversations = await job_store.conversation_queries.list_conversations(
        user_id="user-1",
        cursor="eyJ2IjoxLCJzY29wZSI6IjdmZTc5ZjIyZTQyNGEwYWFhYmIwODlhOTBmZmJjNjcyZjhjZjg2NjY0OTc3NWJk"
        "OWJjMTRmMTQ2YTQ5ZGQxZTIiLCJwaW4iOm51bGwsImFjdGl2aXR5IjoiMjA5OS0wMS0wMlQwMzowNDowNS42Nzg5"
        "MDErMDA6MDAiLCJ0aHJlYWQiOiJhdGhyXzEifQ==",
    )
    assert [row["job"]["id"] for row in conversations["conversations"]] == [job["id"]]


async def test_session_pages_can_skip_summary_without_changing_rows_or_cursor(job_store: Storage):
    for repo in ("acme/api", "acme/api", "acme/web"):
        job = await _create_job(job_store, repo=repo)
        await job_store.conversation_commands.set_thread_archived(
            job_id=job["id"], user_id="user-1", archived=True
        )
    options = {"user_id": "user-1", "archived": True, "repo": "acme/api", "limit": 1}
    summary = await job_store.conversation_queries.list_sessions(**options)
    rows = await job_store.conversation_queries.list_sessions(**options, include_summary=False)
    assert rows == {**summary, "total": None, "projects": None}
    assert summary["projects"] == [
        {"repo": "acme/api", "count": 2},
        {"repo": "acme/web", "count": 1},
    ]
    assert rows["next_cursor"] is not None
    next_rows = await job_store.conversation_queries.list_sessions(
        **options, cursor=rows["next_cursor"], include_summary=False
    )
    assert next_rows["total"] is None and next_rows["projects"] is None
    assert next_rows["sessions"][0]["thread_id"] != rows["sessions"][0]["thread_id"]
    assert next_rows["sessions"][0]["job"]["repo"] == "acme/api"
    assert next_rows["next_cursor"] is None


async def test_session_mutations_are_atomic_owner_scoped_and_irreversible(
    job_pool, job_store: Storage
):
    mine = await _create_job(job_store)
    busy = await _create_job(job_store)
    foreign = await _create_job(job_store, user_id="user-2")
    async with job_pool.acquire() as conn:
        await conn.execute("UPDATE agent_jobs SET state = 'failed' WHERE id = $1", mine["id"])
    with pytest.raises(SelectedSessionsNotFound):
        await job_store.conversation_commands.set_sessions_archived(
            thread_ids=[mine["thread_id"], foreign["thread_id"]], user_id="user-1", archived=True
        )
    assert (await job_store.conversation_queries.get_job(mine["id"]))["archived_at"] is None
    selection = [mine["thread_id"], busy["thread_id"]]
    archived = await job_store.conversation_commands.set_sessions_archived(
        thread_ids=selection, user_id="user-1", archived=True
    )
    assert len(archived["sessions"]) == 2
    assert len({row["archived_at"] for row in archived["sessions"]}) == 1
    with pytest.raises(SelectedSessionsNotFound):
        await job_store.conversation_commands.delete_sessions(
            thread_ids=[mine["thread_id"], foreign["thread_id"]], user_id="user-1"
        )
    assert (await job_store.conversation_queries.get_job(mine["id"]))["deleted_at"] is None
    assert await job_store.conversation_commands.delete_sessions(
        thread_ids=[mine["thread_id"]], user_id="user-1"
    ) == {"thread_ids": [mine["thread_id"]], "released_residencies": [], "stopping_turns": []}
    retained = await job_store.conversation_queries.get_job(mine["id"])
    assert retained is not None and retained["deleted_at"] is not None
    assert retained["task_prompt"] == mine["task_prompt"]
    assert (
        await job_store.conversation_queries.get_thread_for_job(job_id=mine["id"], user_id="user-1")
        is None
    )
    assert (
        await job_store.execution_queries.list_thread_events_after(
            job_id=mine["id"], user_id="user-1"
        )
        is None
    )
    assert (
        await job_store.execution_queries.thread_stats(job_id=mine["id"], user_id="user-1") is None
    )
    assert (
        await job_store.conversation_commands.set_thread_archived(
            job_id=mine["id"], user_id="user-1", archived=False
        )
        is None
    )
    assert (
        await job_store.conversation_commands.set_thread_pinned(
            job_id=mine["id"], user_id="user-1", pinned=True
        )
        is None
    )
    with pytest.raises(SelectedSessionsNotFound):
        await job_store.conversation_commands.set_sessions_archived(
            thread_ids=selection, user_id="user-1", archived=False
        )
    assert (await job_store.conversation_queries.get_job(busy["id"]))["archived_at"] is not None
    assert (
        await append_follow_up(
            job_pool, parent_job_id=mine["id"], user_id="user-1", prompt="must not resurrect"
        )
        is None
    )
    assert (
        await job_store.session_fork.prepare_session_fork(
            source_job_id=mine["id"], user_id="user-1", idempotency_key="deleted-history"
        )
        is None
    )
    assert {
        job["id"]
        for job in await job_store.conversation_queries.list_jobs(user_id="user-1", archived=True)
    } == {busy["id"]}
    assert (await job_store.conversation_queries.list_sessions(user_id="user-1", archived=True))[
        "total"
    ] == 1
    assert {
        item["job"]["id"]
        for item in (
            await job_store.conversation_queries.list_conversations(
                user_id="user-1", include_archived=True
            )
        )["conversations"]
    } == {busy["id"]}
    assert (await job_store.conversation_queries.list_projects(user_id="user-1", archived=True))[0][
        "task_count"
    ] == 1


async def test_archiving_serializes_with_follow_up_creation(job_pool, job_store: Storage):
    job = await _create_job(job_store)
    async with job_pool.acquire() as conn, conn.transaction():
        await conn.execute(
            "UPDATE agent_threads SET archived_at = NOW() WHERE id = $1", job["thread_id"]
        )
        follow_up = asyncio.create_task(
            append_follow_up(
                job_pool, parent_job_id=job["id"], user_id="user-1", prompt="racing message"
            )
        )
        await asyncio.sleep(0.03)
        assert not follow_up.done()
    with pytest.raises(SessionArchived):
        await asyncio.wait_for(follow_up, timeout=30)
    assert (
        len(
            (
                await job_store.conversation_queries.get_thread_for_job(
                    job_id=job["id"], user_id="user-1"
                )
            )["jobs"]
        )
        == 1
    )
    await job_store.conversation_commands.set_sessions_archived(
        thread_ids=[job["thread_id"]], user_id="user-1", archived=False
    )
    resumed = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="resume"
    )
    assert resumed is not None and resumed["turn_no"] == 2


async def test_deleting_an_idle_shared_session_keeps_workspace_sibling_and_billing(
    job_pool,
    job_store: Storage,
):
    """Deleting a chat ends its residency but not the shared container's lifetime."""
    source, claim, sandbox = await _reserve_shared_chat(job_store)
    fence = {
        "thread_id": source["thread_id"],
        "attempt_id": claim["attempt_id"],
        "lease_generation": claim["lease_generation"],
        "sandbox_generation": sandbox["generation"],
        "activation_generation": sandbox["activation_generation"],
    }
    assert await job_store.sandbox.mark_thread_sandbox_running(
        **fence, container_id="container-history-delete", context_status="new"
    )
    assert await job_store.sandbox.admit_thread_sandbox_turn(
        **fence, residency_generation=sandbox["residency_generation"], job_id=source["id"]
    )
    assert await job_store.attempt_commands.append_event(
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        event_type="message",
        payload={"text": "Retained answer for the source session"},
    )
    assert await job_store.sandbox.settle_thread_sandbox(
        **fence,
        residency_generation=sandbox["residency_generation"],
        job_id=source["id"],
        context_status="live",
        native_session_id="native-source-history",
        idle_timeout_seconds=1800,
        base_sha=source["base_sha"],
    )
    assert await job_store.attempt_commands.transition(
        job_id=source["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        from_states=("running",),
        to_state="succeeded",
    )
    await job_store.conversation_commands.set_thread_archived(
        job_id=source["id"], user_id="user-1", archived=True
    )
    # Nothing the platform publishes holds a finished chat back any more.
    idle = await job_store.conversation_queries.list_sessions(user_id="user-1", archived=True)
    assert idle["sessions"][0]["can_delete"] is True
    sibling = await _create_job(job_store, task_prompt="forked sibling")
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_jobs SET state = 'succeeded', "
            "native_turn_no = COALESCE(native_turn_no, turn_no), fork_source_job_id = $2 WHERE id = $1",
            sibling["id"],
            source["id"],
        )
        await conn.execute(
            """
            INSERT INTO agent_thread_sandbox_memberships (
                thread_id, user_id, sandbox_id, native_session_id, native_state, context_status,
                resident_state, last_settled_job_id, forked_from_thread_id, fork_anchor_job_id
            ) VALUES ($1, (SELECT user_id FROM agent_threads WHERE id = $1), $2, 'native-sibling-history', 'ready', 'live', 'live', $3, $4, $5)
            """,
            sibling["thread_id"],
            sandbox["sandbox_id"],
            sibling["id"],
            source["thread_id"],
            source["id"],
        )
        await conn.execute(
            """
            UPDATE agent_thread_sandbox_memberships
            SET residency_generation = 1, residency_status = 'hot',
                residency_lease_expires_at = NOW() + INTERVAL '1 hour'
            WHERE thread_id = $1 AND sandbox_id = $2
            """,
            source["thread_id"],
            sandbox["sandbox_id"],
        )
    sibling_turn = await append_follow_up(
        job_pool, parent_job_id=sibling["id"], user_id="user-1", prompt="independent work"
    )
    assert sibling_turn is not None and sibling_turn["state"] == "queued"
    before = await job_store.sandbox.thread_sandbox(thread_id=source["thread_id"])
    assert before["resident_state"] == "live"
    assert (await job_store.conversation_queries.list_sessions(user_id="user-1", archived=True))[
        "sessions"
    ][0]["can_delete"]
    assert await job_store.conversation_commands.delete_sessions(
        thread_ids=[source["thread_id"]], user_id="user-1"
    ) == {
        "thread_ids": [source["thread_id"]],
        "released_residencies": [
            {
                "thread_id": source["thread_id"],
                "generation": 1,
                "host": "shared-runner",
            }
        ],
        "stopping_turns": [],
    }
    assert await job_store.sandbox.thread_sandbox(thread_id=source["thread_id"]) == before
    assert (await job_store.conversation_queries.get_job(sibling_turn["id"]))["state"] == "queued"
    assert (
        await job_store.conversation_queries.get_thread_for_job(
            job_id=sibling["id"], user_id="user-1"
        )
        is not None
    )
    async with job_pool.acquire() as conn:
        assert (
            await conn.fetchval(
                "SELECT COUNT(*) FROM agent_job_events WHERE job_id = $1", source["id"]
            )
            > 0
        )
    # The deleted chat's process loses its credential with the chat: the
    # host's next beat for that generation extends nothing, and comes back in
    # residencies_lost so the host closes the process.
    assert (
        await heartbeat_one(
            job_store.residency,
            thread_id=source["thread_id"],
            generation=1,
            host="shared-runner",
        )
        is False
    )


async def test_deleting_a_working_session_cancels_its_turns_and_goal(job_pool, job_store: Storage):
    """Permanent deletion need not wait for archive or idleness; it ends the work."""
    from cloud_agent.schemas.goals import GoalInput

    queued = await _create_job(job_store)
    running = await _create_job(job_store)
    assert await job_store.goals.set_goal(
        thread_id=queued["thread_id"],
        user_id="user-1",
        goal=GoalInput(objective="ship it", max_rounds=5),
    )
    async with job_pool.acquire() as conn:
        await conn.execute("UPDATE agent_jobs SET state = 'running' WHERE id = $1", running["id"])

    # Neither chat is archived, and one has a turn running.
    selection = [queued["thread_id"], running["thread_id"]]
    assert await job_store.conversation_commands.delete_sessions(
        thread_ids=selection, user_id="user-1"
    ) == {"thread_ids": selection, "released_residencies": [], "stopping_turns": []}

    async with job_pool.acquire() as conn:
        jobs = {
            row["id"]: row
            for row in await conn.fetch(
                "SELECT id, state, cancel_requested FROM agent_jobs WHERE id = ANY($1::text[])",
                [queued["id"], running["id"]],
            )
        }
    # A claim does not read the thread tombstone, so the queued turn must not
    # stay queued; the running one stops through the worker's own transition.
    assert (jobs[queued["id"]]["state"], jobs[queued["id"]]["cancel_requested"]) == (
        "cancelled",
        True,
    )
    assert (jobs[running["id"]]["state"], jobs[running["id"]]["cancel_requested"]) == (
        "running",
        True,
    )
    goal = await job_store.goals.get_goal(thread_id=queued["thread_id"])
    assert goal is not None
    assert (goal["state"], goal["pause_reason"]) == ("paused", "cancelled")
