"""How the administration's lists show and find a chat that works in a project's repositories."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from tests.support.agent_jobs import create_job
from tests.support.db import waiting_on
from tests.support.sandbox_restores import (
    ARCHIVE_HOST,
    claim_on_host,
    enrol_host,
    reserve,
)

from cloud_agent.domain.cursors import decode_cursor
from cloud_agent.domain.projects import resolve_project_repositories
from cloud_agent.schemas.admin_observability import RunFilters
from cloud_agent.schemas.admin_sandbox_inventory import SandboxInventoryCursor, inventory_scope

if TYPE_CHECKING:
    import asyncpg

    from cloud_agent.schemas.admin_sandbox_inventory import AdminSandboxInventoryPage
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_REPOSITORIES = ["org/web", "org/api"]
_RESOLVED = resolve_project_repositories([(repo, None) for repo in _REPOSITORIES])


def _window() -> dict[str, datetime]:
    now = datetime.now(UTC)
    return {"since": now - timedelta(days=1), "until": now + timedelta(days=1)}


async def _project(store: Storage) -> dict:
    """What a chat of a project named Checkout is created with."""
    project = await store.projects.create_named_project(
        user_id="user-1",
        name="Checkout",
        repositories=_RESOLVED,
    )
    return {
        "user_id": "user-1",
        "repo": None,
        "project_id": project["id"],
        "thread_repositories": project["repositories"],
        "base_sha": None,
    }


async def _runs(store: Storage, repo: str | None = None) -> dict[str, tuple]:
    found = await store.admin_runs.list_runs(
        filters=RunFilters(repo=repo), cursor=None, limit=10, **_window()
    )
    return {run.id: (run.repo, run.project_name, run.project_repositories) for run in found.runs}


async def _chats(store: Storage, repo: str | None = None) -> dict[str, tuple]:
    found = await store.admin_conversations.list_conversations(
        filters=RunFilters(repo=repo), cursor=None, limit=10, **_window()
    )
    return {
        chat.latest_job_id: (chat.repo, chat.project_name, chat.project_repositories)
        for chat in found.conversations
    }


async def _usage_runs(store: Storage, repo: str | None = None) -> int:
    """How many turns Usage counts."""
    parts = store.admin_usage.run_sums(
        repo=repo, max_runs=10, max_attempts=10, deadline=time.monotonic() + 30, **_window()
    )
    return sum(
        row["run_count"]
        for (sums, *_) in [part async for part in parts]
        for row in sums
        if row["level"] == "all"
    )


async def test_a_projects_chat_is_shown_and_found_by_its_repositories(job_store: Storage) -> None:
    project = await _project(job_store)
    in_project = (await create_job(job_store, **project))["id"]
    scratch = (await create_job(job_store, user_id="user-1", repo=None))["id"]
    alone = (await create_job(job_store, user_id="user-1", repo="org/api"))["id"]

    for read in (_runs, _chats):
        assert await read(job_store) == {
            in_project: (None, "Checkout", _REPOSITORIES),
            scratch: (None, None, []),
            alone: ("org/api", None, []),
        }
        assert set(await read(job_store, "org/api")) == {in_project, alone}
        assert set(await read(job_store, "org/web")) == {in_project}
        assert await read(job_store, "org/other") == {}
    assert await _usage_runs(job_store, "org/api") == 2
    assert await _usage_runs(job_store, "org/web") == 1
    assert await _usage_runs(job_store) == 3

    # The chats of a deleted project keep its name.
    await job_store.projects.delete_named_project(
        user_id="user-1", project_id=project["project_id"], conversations_action="keep"
    )
    assert (await _runs(job_store))[in_project] == (None, "Checkout", _REPOSITORIES)


async def _sandbox_of(store: Storage, project: dict) -> None:
    await enrol_host(store, "runner-a", ARCHIVE_HOST)
    job = await create_job(store, **project)
    claim = await claim_on_host(store, "runner-a", ARCHIVE_HOST)
    assert claim is not None
    await reserve(store, job, claim, "runner-a", "asbx_project")


async def test_a_sandbox_names_the_project_its_chat_works_in(job_store: Storage) -> None:
    await _sandbox_of(job_store, await _project(job_store))

    found = await job_store.admin_sandboxes.list_sandboxes(cursor=None, limit=10, state="all")

    [sandbox] = found.sandboxes
    assert (sandbox.repo, sandbox.project_name) == (None, "Checkout")
    assert sandbox.project_repositories == _REPOSITORIES


async def test_an_open_sandbox_list_learns_a_projects_new_name(job_store: Storage) -> None:
    project = await _project(job_store)
    await _sandbox_of(job_store, project)

    async def read(cursor: str | None = None) -> AdminSandboxInventoryPage:
        return await job_store.admin_sandboxes.inventory.read(
            cursor=decode_cursor(cursor, SandboxInventoryCursor, inventory_scope("all", True, 10)),
            state="all",
            include_archived=True,
            limit=10,
        )

    async def save(name: str, revision: int) -> None:
        await job_store.projects.update_named_project(
            user_id="user-1",
            project_id=project["project_id"],
            expected_revision=revision,
            name=name,
            repositories=_RESOLVED,
        )

    opened = await read()
    # Saved with the name it has, the project is shown as before.
    await save("Checkout", 1)
    same = await read(opened.change_cursor)
    assert same.sandboxes == []

    await save("Payments", 2)
    [sandbox] = (await read(same.change_cursor)).sandboxes
    assert (sandbox.id, sandbox.project_name) == ("asbx_project", "Payments")


async def test_a_rename_and_a_fork_at_once_both_finish(
    job_pool: asyncpg.Pool, job_store: Storage
) -> None:
    project = await _project(job_store)
    await _sandbox_of(job_store, project)

    async with job_pool.acquire() as fork, fork.transaction():
        # A Fork writes the sandbox, and then the conversation, whose foreign key reads the project.
        await fork.execute("SELECT agent_mark_admin_sandbox_change('sandbox', 'asbx_project')")
        rename = asyncio.create_task(
            job_store.projects.update_named_project(
                user_id="user-1",
                project_id=project["project_id"],
                expected_revision=1,
                name="Payments",
                repositories=_RESOLVED,
            )
        )
        await waiting_on(job_pool, await fork.fetchval("SELECT pg_backend_pid()"))
        await fork.execute("SET LOCAL lock_timeout = '500ms'")
        await fork.execute(
            "SELECT 1 FROM agent_projects WHERE id = $1 FOR KEY SHARE", project["project_id"]
        )

    assert (await rename)["name"] == "Payments"
