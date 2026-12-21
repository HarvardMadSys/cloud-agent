"""A side chat belongs to the conversation it was opened beside (#1691).

A workspace's Side chat and Review tabs each make a Fork marked as a side chat
(``agent_threads.side_chat_of``). None of the owner's lists shows it, and
archiving, restoring or deleting its conversation does the same to it, so
nothing the owner cannot see is left behind.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.support.agent_jobs import create_job, reserve_shared_chat
from tests.support.session_forks import materialized, run_turn

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _forked(store: Storage, job: dict, *, side_chat: bool) -> dict:
    """Fork ``job``'s settled turn through to its finalized child."""
    operation = await store.session_fork.prepare_session_fork(
        source_job_id=job["id"],
        user_id=job["user_id"],
        idempotency_key=f"fork-of-{job['id']}",
        side_chat=side_chat,
    )
    assert operation is not None and operation.get("error") is None, operation
    assert await store.session_fork.claim_session_fork_materialization(
        operation_id=operation["id"], coordinator_token="coordinator", lease_seconds=990
    )
    residencies = await store.session_fork.establish_session_fork_residencies(
        operation_id=operation["id"], coordinator_token="coordinator", ttl_seconds=120
    )
    assert residencies is not None
    await materialized(store, {**operation, "residencies": residencies})
    child = await store.session_fork.finalize_session_fork(operation_id=operation["id"])
    assert child is not None
    return child


async def _settled_chat(store: Storage) -> dict:
    """A shared chat whose one turn has run and settled, ready to fork."""
    job, claim, sandbox = await reserve_shared_chat(store)
    await run_turn(store, job, claim, sandbox)
    return job


async def _listed(store: Storage, user_id: str, *, archived: bool = False) -> dict[str, set]:
    """The conversations each of the owner's lists names."""
    conversations = await store.conversation_queries.list_conversations(
        user_id=user_id, include_archived=archived
    )
    jobs = await store.conversation_queries.list_jobs(user_id=user_id, archived=archived)
    sessions = await store.conversation_queries.list_sessions(user_id=user_id, archived=archived)
    return {
        "conversations": {row["job"]["thread_id"] for row in conversations["conversations"]},
        "jobs": {row["thread_id"] for row in jobs},
        "sessions": {row["thread_id"] for row in sessions["sessions"]},
    }


async def _thread(job_pool, thread_id: str):
    async with job_pool.acquire() as conn:
        return await conn.fetchrow(
            "SELECT side_chat_of, archived_at, deleted_at FROM agent_threads WHERE id = $1",
            thread_id,
        )


@pytest.mark.parametrize("side_chat", [True, False])
async def test_only_a_side_chat_is_left_out_of_the_owners_lists(
    job_pool, job_store: Storage, side_chat: bool
) -> None:
    job = await _settled_chat(job_store)
    child = await _forked(job_store, job, side_chat=side_chat)

    row = await _thread(job_pool, child["thread_id"])
    assert row["side_chat_of"] == (job["thread_id"] if side_chat else None)
    listed = await _listed(job_store, job["user_id"])
    for name, threads in listed.items():
        assert job["thread_id"] in threads, name
        assert (child["thread_id"] in threads) is not side_chat, name
    projects = await job_store.conversation_queries.list_projects(user_id=job["user_id"])
    assert sum(project["task_count"] for project in projects) == (1 if side_chat else 2)
    # A search for the title the Fork copied finds the main task alone.
    found = await job_store.conversation_queries.list_conversations(
        user_id=job["user_id"], q=job["title"][:20]
    )
    assert {row["job"]["thread_id"] for row in found["conversations"]} == (
        {job["thread_id"]} if side_chat else {job["thread_id"], child["thread_id"]}
    )
    # The side chat itself is still the owner's to open by its own turn.
    assert await job_store.conversation_queries.owns_job(job_id=child["id"], user_id=job["user_id"])


async def test_a_side_chat_of_a_side_chat_belongs_to_the_main_conversation(
    job_pool, job_store: Storage
) -> None:
    job = await _settled_chat(job_store)
    main = await create_job(job_store, user_id=job["user_id"])
    # The chat forked here is itself a side chat of ``main``.
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_threads SET side_chat_of = $1 WHERE id = $2",
            main["thread_id"],
            job["thread_id"],
        )

    child = await _forked(job_store, job, side_chat=True)

    assert (await _thread(job_pool, child["thread_id"]))["side_chat_of"] == main["thread_id"]


async def test_archiving_a_conversation_archives_its_side_chats_and_restoring_restores_them(
    job_pool, job_store: Storage
) -> None:
    job = await _settled_chat(job_store)
    side = await _forked(job_store, job, side_chat=True)
    commands = job_store.conversation_commands

    archived = await commands.set_thread_archived(
        job_id=job["id"], user_id=job["user_id"], archived=True
    )

    assert archived is not None and archived["thread_id"] == job["thread_id"]
    assert (await _thread(job_pool, side["thread_id"]))["archived_at"] is not None
    listed = await _listed(job_store, job["user_id"], archived=True)
    assert all(side["thread_id"] not in threads for threads in listed.values())

    restored = await commands.set_sessions_archived(
        thread_ids=[job["thread_id"]], user_id=job["user_id"], archived=False
    )

    # What is returned is what the owner chose; the side chat came along.
    assert [row["thread_id"] for row in restored["sessions"]] == [job["thread_id"]]
    assert (await _thread(job_pool, side["thread_id"]))["archived_at"] is None
    assert (await _thread(job_pool, job["thread_id"]))["archived_at"] is None

    await commands.set_sessions_archived(
        thread_ids=[job["thread_id"]], user_id=job["user_id"], archived=True
    )
    assert (await _thread(job_pool, side["thread_id"]))["archived_at"] is not None


async def test_deleting_a_conversation_deletes_its_side_chats_and_releases_them(
    job_pool, job_store: Storage
) -> None:
    job = await _settled_chat(job_store)
    side = await _forked(job_store, job, side_chat=True)
    other = await create_job(job_store, user_id=job["user_id"])

    deleted = await job_store.conversation_commands.delete_sessions(
        thread_ids=[job["thread_id"]], user_id=job["user_id"]
    )

    assert deleted["thread_ids"] == [job["thread_id"]]
    assert (await _thread(job_pool, side["thread_id"]))["deleted_at"] is not None
    assert {row["thread_id"] for row in deleted["released_residencies"]} == {
        job["thread_id"],
        side["thread_id"],
    }
    # Another conversation of the same owner is untouched.
    assert (await _thread(job_pool, other["thread_id"]))["deleted_at"] is None
    # A side chat deleted with its conversation leaves nothing to select again.
    again = await job_store.conversation_commands.delete_sessions(
        thread_ids=[side["thread_id"]], user_id=job["user_id"]
    )
    assert again == {"error": "not_found"}


async def test_a_side_chat_can_still_be_archived_or_deleted_by_itself(
    job_pool, job_store: Storage
) -> None:
    job = await _settled_chat(job_store)
    side = await _forked(job_store, job, side_chat=True)
    commands = job_store.conversation_commands

    archived = await commands.set_thread_archived(
        job_id=side["id"], user_id=job["user_id"], archived=True
    )
    assert archived is not None and archived["thread_id"] == side["thread_id"]
    assert (await _thread(job_pool, job["thread_id"]))["archived_at"] is None

    deleted = await commands.delete_sessions(thread_ids=[side["thread_id"]], user_id=job["user_id"])
    assert deleted["thread_ids"] == [side["thread_id"]]
    assert (await _thread(job_pool, job["thread_id"]))["deleted_at"] is None
