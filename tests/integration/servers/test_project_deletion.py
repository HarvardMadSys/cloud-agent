"""Deleting a named project, and what it does to the project's conversations.

``conversations=delete`` and ``=archive`` leave a conversation as deleting or archiving it
from the task list does, and neither lets go of one that is created or forked meanwhile.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from tests.integration.servers.test_pending_message_queue import _OWNER, _REPO, Api, api as api

from cloud_agent.domain.session_fork import ForkRefused
from cloud_agent.storage._sql.local_erasure import erase_owner_rows
from cloud_agent.storage.repositories.projects import PostgresProjectRepository

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_PATH = "/v1/agent/named-projects"


async def _project(api: Api, name: str = "Checkout") -> str:
    created = await api.client.post(_PATH, json={"name": name, "repositories": [{"repo": _REPO}]})
    assert created.status_code == 201, created.text
    return created.json()["id"]


async def _chat(api: Api, project_id: str) -> dict[str, Any]:
    return await api.create(repo=None, project_id=project_id, base_sha=None)


async def _delete(api: Api, project_id: str, conversations: str) -> Any:
    return await api.client.delete(f"{_PATH}/{project_id}", params={"conversations": conversations})


async def _waiting_on_a_lock(api: Api, writers: int) -> None:
    """Until ``writers`` of this test's connections wait for a lock."""
    async with asyncio.timeout(10):
        while (
            await api.pool.fetchval(
                "SELECT COUNT(*) FROM pg_stat_activity "
                "WHERE datname = current_database() AND wait_event_type = 'Lock'"
            )
            < writers
        ):
            await asyncio.sleep(0.02)


async def test_deleting_the_conversations_removes_what_waited_in_them(api: Api) -> None:
    project_id = await _project(api)
    job = await _chat(api, project_id)
    thread_id = job["thread_id"]
    turn = await api.start(job)
    sent = await api.send(thread_id, "A", key="sent-key")
    withdrawn = await api.send(thread_id, "B", key="withdrawn-key")
    assert (await api.delete(thread_id, withdrawn.json()["pending"])).status_code == 200
    await api.finish({**turn, "base_sha": "a" * 40})
    queued = (await api.turns(thread_id))[1]
    assert sent.status_code == 201 and queued["state"] == "queued"
    upload = await api.store.attachments.create_attachment(
        user_id=_OWNER, path="notes.md", content=b"private notes", content_type="text/plain"
    )
    held = await api.send(thread_id, "read this", attachment_ids=[upload["id"]])
    assert held.json()["pending"] is not None, held.text

    deleted = await _delete(api, project_id, "delete")

    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["affected_conversations"] == 1
    left = await api.pool.fetchrow(
        "SELECT (SELECT COUNT(*) FROM agent_pending_messages) AS messages, "
        "(SELECT COUNT(*) FROM agent_job_attachments) AS uploads, "
        "(SELECT COUNT(*) FROM agent_spent_message_keys) AS keys"
    )
    assert dict(left) == {"messages": 0, "uploads": 0, "keys": 0}
    turn_row = await api.pool.fetchrow(
        "SELECT state, terminal_resume_pending FROM agent_jobs WHERE id = $1", queued["id"]
    )
    assert tuple(turn_row) == ("cancelled", True)


async def test_archiving_leaves_the_conversations_archived_before_alone(api: Api) -> None:
    project_id = await _project(api)
    earlier, current = await _chat(api, project_id), await _chat(api, project_id)
    await api.store.conversation_commands.set_sessions_archived(
        thread_ids=[earlier["thread_id"]], user_id=_OWNER, archived=True
    )
    read = "SELECT updated_at, archived_at FROM agent_threads WHERE id = $1"
    before = await api.pool.fetchrow(read, earlier["thread_id"])

    archived = await _delete(api, project_id, "archive")

    assert archived.status_code == 200 and archived.json()["affected_conversations"] == 1
    assert await api.pool.fetchrow(read, earlier["thread_id"]) == before
    assert (await api.pool.fetchrow(read, current["thread_id"]))["archived_at"] is not None


async def test_no_conversation_starts_in_a_project_deleted_while_it_is_admitted(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The project is read first, then GitHub is asked about each of its repositories."""
    project_id = await _project(api)
    read = PostgresProjectRepository.get_named_project

    async def deleted_after_the_read(self: Any, **kwargs: Any) -> Any:
        found = await read(self, **kwargs)
        await self.delete_named_project(**kwargs, conversations_action="delete")
        return found

    monkeypatch.setattr(PostgresProjectRepository, "get_named_project", deleted_after_the_read)
    refused = await api.client.post(
        "/v1/agent/jobs",
        json={
            "project_id": project_id,
            "task_prompt": "fix it",
            "model": "glm-5.1",
            "model_connection_id": api.connection["id"],
        },
    )

    assert refused.status_code == 404, refused.text
    assert refused.json()["detail"]["error"]["type"] == "project_not_found"
    assert await api.pool.fetchval("SELECT COUNT(*) FROM agent_threads") == 0


async def _delete_during_a_fork(
    api: Api, project_id: str, job: dict[str, Any], conversations: str
) -> Any:
    """The answer to a deletion that waits for the first step of a Fork of ``job``.

    The Fork holds its source and then reads the project, the deletion the reverse.
    """
    async with api.pool.acquire() as conn:
        group = conn.transaction()
        await group.start()
        await conn.execute("SELECT 1 FROM agent_sandboxes FOR UPDATE")
        fork = asyncio.create_task(
            api.store.session_fork.prepare_session_fork(
                source_job_id=job["id"],
                user_id=_OWNER,
                # The key ``api.fork`` takes, which so goes on with this Fork.
                idempotency_key=f"queue-test-fork:{job['id']}:1",
            )
        )
        await _waiting_on_a_lock(api, 1)
        deletion = asyncio.create_task(_delete(api, project_id, conversations))
        await _waiting_on_a_lock(api, 2)
        await group.commit()
    assert await fork is not None
    return await deletion


async def test_a_deletion_and_a_fork_of_one_conversation_both_end(api: Api) -> None:
    project_id = await _project(api)
    job = await _chat(api, project_id)
    await api.finish({**await api.start(job), "base_sha": "a" * 40})

    refused = await _delete_during_a_fork(api, project_id, job, "delete")

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["error"]["type"] == "fork_in_progress"
    assert (await api.client.get(f"{_PATH}/{project_id}")).status_code == 200


async def test_archiving_takes_along_the_conversation_a_fork_is_making(api: Api) -> None:
    project_id = await _project(api)
    job = await _chat(api, project_id)
    await api.finish({**await api.start(job), "base_sha": "a" * 40})

    archived = await _delete_during_a_fork(api, project_id, job, "archive")

    assert archived.status_code == 200, archived.text
    assert archived.json()["affected_conversations"] == 2
    child = await api.fork(job)
    assert child["thread_id"] != job["thread_id"]
    assert not await api.pool.fetch("SELECT id FROM agent_threads WHERE archived_at IS NULL")
    # One that starts now finds its source archived.
    with pytest.raises(ForkRefused, match="session_archived"):
        await api.store.session_fork.prepare_session_fork(
            source_job_id=job["id"], user_id=_OWNER, idempotency_key="after"
        )


async def test_a_deletion_and_the_erasure_of_the_account_both_end(api: Api) -> None:
    project_id = await _project(api)
    job = await _chat(api, project_id)

    async def erase() -> None:
        async with api.pool.acquire() as conn, conn.transaction():
            await erase_owner_rows(conn, _OWNER)

    async with api.pool.acquire() as conn:
        chat = conn.transaction()
        await chat.start()
        await conn.execute("SELECT 1 FROM agent_threads WHERE id = $1 FOR UPDATE", job["thread_id"])
        erasure = asyncio.create_task(erase())
        await _waiting_on_a_lock(api, 1)
        deletion = asyncio.create_task(_delete(api, project_id, "archive"))
        await _waiting_on_a_lock(api, 2)
        await chat.commit()

    await erasure
    assert (await deletion).status_code == 404
    assert await api.pool.fetchval("SELECT COUNT(*) FROM agent_projects") == 0
