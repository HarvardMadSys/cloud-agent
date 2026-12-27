"""A memory write names only a project its owner has and has not deleted.

The routes run over the real store, whose foreign key and settings table are what a
wrong project id used to reach.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from tests.support.owners import FakeOwners

from cloud_agent.api._owner_auth import authenticate_agent_owner
from cloud_agent.api.deps import get_owner_directory, get_storage
from cloud_agent.app import create_app
from cloud_agent.domain.projects import ProjectNotFound, resolve_project_repositories
from cloud_agent.storage.assembly import Storage

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_OWNER = "user-1"
_PATH = "/v1/agent/memories"
_UNKNOWN = "aproj_0000000000000000"
_NOT_FOUND = {"detail": {"error": {"type": "project_not_found", "message": "Project not found."}}}


@pytest_asyncio.fixture
async def store(pool) -> Storage:
    return Storage(pool)


@pytest_asyncio.fixture
async def http(store: Storage) -> AsyncIterator[AsyncClient]:
    app = create_app()
    app.dependency_overrides[get_storage] = lambda: store
    app.dependency_overrides[get_owner_directory] = lambda: FakeOwners()
    app.dependency_overrides[authenticate_agent_owner] = lambda: {
        "user_id": _OWNER,
        "role": "free",
        "authenticated": True,
    }
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


async def _project(store: Storage, name: str, *, user_id: str = _OWNER) -> str:
    project = await store.projects.create_named_project(
        user_id=user_id, name=name, repositories=resolve_project_repositories([("org/api", None)])
    )
    return str(project["id"])


async def _delete(store: Storage, project_id: str) -> None:
    await store.projects.delete_named_project(user_id=_OWNER, project_id=project_id)


async def _add(http: AsyncClient, content: str, **scope: Any) -> Any:
    return await http.post(_PATH, json={"repo": None, "content": content, **scope})


async def _rows(pool: Any) -> list[tuple[int, int]]:
    return [
        tuple(row)
        for row in await pool.fetch(
            "SELECT (SELECT COUNT(*) FROM agent_memories WHERE project_id IS NOT NULL), "
            "(SELECT COUNT(*) FROM agent_memory_settings)"
        )
    ]


@pytest.mark.parametrize("whose", ["unknown", "another owner's", "deleted"])
async def test_a_write_to_a_project_its_owner_does_not_have_is_refused(
    http: AsyncClient, store: Storage, pool, whose: str
) -> None:
    if whose == "unknown":
        project_id = _UNKNOWN
    elif whose == "another owner's":
        project_id = await _project(store, "Theirs", user_id="user-2")
    else:
        project_id = await _project(store, "Gone")
        await _delete(store, project_id)
    general = (await _add(http, "Use pnpm")).json()
    scope = {"repo": None, "project_id": project_id}

    answers = [
        await http.post(_PATH, json={**scope, "content": "Use make"}),
        await http.patch(
            f"{_PATH}/{general['id']}",
            json={**scope, "content": "Use pnpm", "expected_version": 0},
        ),
        await http.put(f"{_PATH}/settings", json={**scope, "enabled": False}),
        await http.put(f"{_PATH}/settings/native-import", json={**scope, "enabled": False}),
    ]

    assert [answer.status_code for answer in answers] == [404] * 4
    assert [answer.json() for answer in answers] == [_NOT_FOUND] * 4
    assert await _rows(pool) == [(0, 0)]
    kept = (await http.get(_PATH)).json()["memories"]
    assert [(memory["id"], memory["version"]) for memory in kept] == [(general["id"], 0)]


async def test_the_owners_own_project_takes_every_write(http: AsyncClient, store: Storage) -> None:
    scope = {"repo": None, "project_id": await _project(store, "Mine")}
    general = (await _add(http, "Use pnpm")).json()

    assert (await _add(http, "Use make", **scope)).status_code == 201
    moved = await http.patch(
        f"{_PATH}/{general['id']}", json={**scope, "content": "Use pnpm", "expected_version": 0}
    )
    assert moved.status_code == 200 and moved.json()["project_id"] == scope["project_id"]
    switched = await http.put(f"{_PATH}/settings", json={**scope, "enabled": False})
    assert switched.status_code == 200 and switched.json()["enabled"] is False
    imports = await http.put(f"{_PATH}/settings/native-import", json={**scope, "enabled": False})
    assert imports.status_code == 200 and imports.json()["native_import"] is False


async def test_memories_of_a_deleted_project_can_still_be_edited_and_moved_out(
    http: AsyncClient, store: Storage
) -> None:
    """Its kept conversations go on receiving them."""
    project_id = await _project(store, "Gone")
    scope = {"repo": None, "project_id": project_id}
    memory = (await _add(http, "Use make", **scope)).json()
    await _delete(store, project_id)

    edited = await http.patch(
        f"{_PATH}/{memory['id']}", json={**scope, "content": "Use just", "expected_version": 0}
    )
    assert edited.status_code == 200 and edited.json()["content"] == "Use just"
    moved = await http.patch(
        f"{_PATH}/{memory['id']}",
        json={"repo": None, "content": "Use just", "expected_version": 1},
    )
    assert moved.status_code == 200 and "project_id" not in moved.json()


async def test_a_write_waits_for_a_deletion_in_progress(store: Storage, pool) -> None:
    project_id = await _project(store, "Going")
    async with pool.acquire() as conn:
        deletion = conn.transaction()
        await deletion.start()
        await conn.execute("UPDATE agent_projects SET deleted_at = NOW() WHERE id = $1", project_id)
        write = asyncio.create_task(
            store.agent_memory.add_memory(_OWNER, None, "Use make", project_id=project_id)
        )
        done, _ = await asyncio.wait({write}, timeout=0.3)
        assert not done
        await deletion.commit()
    with pytest.raises(ProjectNotFound):
        await write
    assert await _rows(pool) == [(0, 0)]
