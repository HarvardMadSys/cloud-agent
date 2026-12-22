"""The conversation list names the conversation each Fork was copied from.

The sidebar draws a Fork under its source, so the list has to say which one
that is. It says so only while the owner still has the source.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.support.agent_jobs import create_job
from tests.support.session_forks import forked, materialized

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _parents(store: Storage, user_id: str, **filters) -> dict[str, str | None]:
    """The source each listed conversation names, by conversation."""
    page = await store.conversation_queries.list_conversations(user_id=user_id, **filters)
    return {row["job"]["thread_id"]: row["forked_from_thread_id"] for row in page["conversations"]}


@pytest.fixture
async def fork(job_store: Storage, monkeypatch) -> tuple[dict, dict]:
    """A conversation and the finished Fork of it."""
    operation, source = await forked(job_store, monkeypatch, target_sorts_first=True)
    await materialized(job_store, operation)
    child = await job_store.session_fork.finalize_session_fork(operation_id=operation["id"])
    assert child is not None
    return source, child


async def test_a_fork_names_its_source_and_other_conversations_name_none(
    job_store: Storage, fork
) -> None:
    source, child = fork
    other = await create_job(job_store, user_id=source["user_id"])

    assert await _parents(job_store, source["user_id"]) == {
        source["thread_id"]: None,
        child["thread_id"]: source["thread_id"],
        other["thread_id"]: None,
    }


async def test_a_renamed_fork_still_names_its_source(job_store: Storage, fork) -> None:
    source, child = fork
    assert await job_store.conversation_commands.set_thread_title(
        job_id=child["id"], user_id=child["user_id"], title="My own title"
    )

    assert (await _parents(job_store, source["user_id"]))[child["thread_id"]] == source["thread_id"]


async def test_an_archived_source_is_named_and_a_deleted_one_is_not(
    job_store: Storage, fork
) -> None:
    source, child = fork
    owner = source["user_id"]
    await job_store.conversation_commands.set_sessions_archived(
        thread_ids=[source["thread_id"]], user_id=owner, archived=True
    )
    assert await _parents(job_store, owner) == {child["thread_id"]: source["thread_id"]}

    await job_store.conversation_commands.delete_sessions(
        thread_ids=[source["thread_id"]], user_id=owner
    )
    assert await _parents(job_store, owner) == {child["thread_id"]: None}


async def test_a_source_of_another_owner_is_not_named(job_pool, job_store: Storage, fork) -> None:
    source, child = fork
    stranger = await create_job(job_store, user_id="user-2")
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_thread_sandbox_memberships"
            " SET forked_from_thread_id = $1, fork_anchor_job_id = $2 WHERE thread_id = $3",
            stranger["thread_id"],
            stranger["id"],
            child["thread_id"],
        )

    assert await _parents(job_store, source["user_id"]) == {
        source["thread_id"]: None,
        child["thread_id"]: None,
    }
    assert await _parents(job_store, "user-2") == {stranger["thread_id"]: None}
