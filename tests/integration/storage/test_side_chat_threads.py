"""A side chat belongs to the conversation it was opened beside (#1691).

A workspace's Side chat and Review tabs each make a Fork marked as a side chat
(``agent_threads.side_chat_of``). None of the owner's lists shows it, and
archiving, restoring or deleting its conversation does the same to it, so
nothing the owner cannot see is left behind.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import pytest
from tests.support.agent_jobs import create_job, reserve_shared_chat
from tests.support.db import settle_task, wait_for_lock_wait, waiting_on
from tests.support.session_forks import materialized, run_turn

from cloud_agent.domain.conversation_refusals import (
    SelectedSessionForking,
    SelectedSessionsNotFound,
)
from cloud_agent.storage.repositories import conversation_commands

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _prepared(store: Storage, job: dict, *, side_chat: bool, rewind: bool = False) -> dict:
    """Prepare a Fork of ``job``'s settled turn: its child exists, unfinished."""
    operation = await store.session_fork.prepare_session_fork(
        source_job_id=job["id"],
        user_id=job["user_id"],
        idempotency_key=f"fork-of-{job['id']}",
        side_chat=side_chat,
        rewind=rewind,
    )
    assert operation is not None and operation.get("error") is None, operation
    return operation


async def _finished(store: Storage, operation: dict) -> dict:
    """Take a prepared Fork through to its finalized child."""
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


async def _forked(store: Storage, job: dict, *, side_chat: bool) -> dict:
    """Fork ``job``'s settled turn through to its finalized child."""
    return await _finished(store, await _prepared(store, job, side_chat=side_chat))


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
            "SELECT side_chat_of, archived_at, deleted_at, title, title_source "
            "FROM agent_threads WHERE id = $1",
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


async def test_an_edit_and_rewind_copy_is_titled_apart_from_a_fork(
    job_pool, job_store: Storage
) -> None:
    """A Fork and an Edit & rewind of one task must not share its title (#1690)."""
    job = await _settled_chat(job_store)

    child = await _finished(
        job_store, await _prepared(job_store, job, side_chat=False, rewind=True)
    )

    row = await _thread(job_pool, child["thread_id"])
    assert row["title"] == f"{job['title']} (rewind to run {job['turn_no']})"
    assert row["title_source"] == "inherited"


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
    with pytest.raises(SelectedSessionsNotFound):
        await job_store.conversation_commands.delete_sessions(
            thread_ids=[side["thread_id"]], user_id=job["user_id"]
        )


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


async def test_a_replayed_fork_reports_the_mark_its_child_was_made_with(
    job_pool, job_store: Storage
) -> None:
    job = await _settled_chat(job_store)
    operation = await _prepared(job_store, job, side_chat=True)

    replayed = await _prepared(job_store, job, side_chat=False)

    assert replayed["id"] == operation["id"]
    assert operation["target_side_chat_of"] == job["thread_id"]
    assert replayed["target_side_chat_of"] == job["thread_id"]


# The statement the owner's archive or delete locks a conversation and its side
# chats with, as ``pg_stat_activity`` shows it while it waits.
_OWNER_LOCKS = "OR side_chat_of = ANY"


async def _fork_racing(
    job_pool, store: Storage, source: dict, owner_write: Callable[[], Awaitable[dict | None]]
) -> tuple[dict, dict | None]:
    """Prepare a side chat of ``source`` while the owner's write waits for that Fork.

    The Fork takes its source conversation and then waits, still holding it,
    for the source turn, which this test holds. The owner's write starts then,
    and its locking statement waits for the source conversation. Releasing the
    turn lets the Fork insert its side chat and commit while that statement is
    still waiting, so the statement's snapshot never had the side chat.
    """
    fork = write = None
    try:
        async with job_pool.acquire() as holder, asyncio.timeout(30):
            turn_lock = holder.transaction()
            await turn_lock.start()
            await holder.execute("SELECT 1 FROM agent_jobs WHERE id = $1 FOR UPDATE", source["id"])
            fork = asyncio.create_task(_prepared(store, source, side_chat=True))
            await waiting_on(job_pool, await holder.fetchval("SELECT pg_backend_pid()"))
            write = asyncio.create_task(owner_write())
            await wait_for_lock_wait(job_pool, _OWNER_LOCKS)
            await turn_lock.rollback()
            operation = await fork
            return operation, await write
    finally:
        await settle_task(fork)
        await settle_task(write)


def _archive(store: Storage, main: dict, *, by: str) -> Callable[[], Awaitable[dict | None]]:
    """The owner archiving ``main`` from its page or from the Archived view's selection."""
    commands = store.conversation_commands
    if by == "page":
        return lambda: commands.set_thread_archived(
            job_id=main["id"], user_id=main["user_id"], archived=True
        )
    return lambda: commands.set_sessions_archived(
        thread_ids=[main["thread_id"]], user_id=main["user_id"], archived=True
    )


@pytest.mark.parametrize("by", ["page", "selection"])
async def test_a_side_chat_forked_while_its_conversation_is_archived_is_archived_too(
    job_pool, job_store: Storage, by: str
) -> None:
    job = await _settled_chat(job_store)

    operation, archived = await _fork_racing(
        job_pool, job_store, job, _archive(job_store, job, by=by)
    )

    assert archived is not None and "error" not in archived
    assert (await _thread(job_pool, job["thread_id"]))["archived_at"] is not None
    side = await _thread(job_pool, operation["target_thread_id"])
    assert side["side_chat_of"] == job["thread_id"]
    assert side["archived_at"] is not None
    # The Fork still finishes, into a side chat archived with its conversation.
    child = await _finished(job_store, operation)
    assert (await _thread(job_pool, child["thread_id"]))["archived_at"] is not None


@pytest.mark.parametrize("main_sorts_first", [True, False])
async def test_a_side_chat_forked_from_a_side_chat_while_the_conversation_is_archived(
    job_pool, job_store: Storage, monkeypatch: pytest.MonkeyPatch, main_sorts_first: bool
) -> None:
    """The archive waits for the side chat the Fork holds, not the conversation.

    When the main conversation's id sorts first, the archive already holds it
    while it waits, and the Fork's new side chat refers to it by a foreign key:
    that reference must not wait for the archive, or the two deadlock.
    """
    job = await _settled_chat(job_store)
    main_id = "athr_0000000000000000" if main_sorts_first else "athr_ffffffffffffffff"
    monkeypatch.setattr(conversation_commands, "new_thread_id", lambda: main_id)
    main = await create_job(job_store, user_id=job["user_id"])
    monkeypatch.undo()
    # The chat the Fork starts from is itself a side chat of ``main``.
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_threads SET side_chat_of = $1 WHERE id = $2",
            main["thread_id"],
            job["thread_id"],
        )

    operation, archived = await _fork_racing(
        job_pool, job_store, job, _archive(job_store, main, by="page")
    )

    assert archived is not None and archived["thread_id"] == main_id
    for thread_id in (job["thread_id"], operation["target_thread_id"]):
        row = await _thread(job_pool, thread_id)
        assert row["side_chat_of"] == main_id
        assert row["archived_at"] is not None, thread_id


async def test_a_conversation_is_not_deleted_from_under_a_side_chat_forked_meanwhile(
    job_pool, job_store: Storage
) -> None:
    job = await _settled_chat(job_store)
    commands = job_store.conversation_commands

    def delete() -> Awaitable[dict]:
        return commands.delete_sessions(thread_ids=[job["thread_id"]], user_id=job["user_id"])

    async def refused_delete() -> None:
        with pytest.raises(SelectedSessionForking):
            await delete()

    # The Fork the delete waited for is unfinished, so the delete is refused
    # and nothing is left deleted beside a live side chat.
    operation, _ = await _fork_racing(job_pool, job_store, job, refused_delete)
    assert (await _thread(job_pool, job["thread_id"]))["deleted_at"] is None
    side = await _finished(job_store, operation)
    deleted = await delete()
    assert deleted["thread_ids"] == [job["thread_id"]]
    assert (await _thread(job_pool, side["thread_id"]))["deleted_at"] is not None
    assert side["thread_id"] in {row["thread_id"] for row in deleted["released_residencies"]}
