"""Durable memories are read and changed only by their authenticated owner."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import httpx
import pytest
from fastapi import FastAPI
from tests.support.owners import SESSIONS, use_session_secret

from cloud_agent.api import agent_memory
from cloud_agent.api.deps import get_owner_directory, get_storage
from cloud_agent.app import install_admin_no_store
from cloud_agent.domain.agent_access import AgentAccess
from cloud_agent.memory.agent_memory import (
    AgentMemoryConflict,
    AgentMemoryExists,
    AgentMemoryFull,
    AgentMemoryNotFound,
)

PATH = "/v1/agent/memories"


def memory(**changes):
    return {
        "id": "m1",
        "repo": None,
        "content": "Reply in Chinese",
        "description": "Reply in Chinese",
        "status": "active",
        "origin": "manual",
        "source_job_ids": [],
        "version": 0,
        "created_at": "2026-10-13T00:00:00Z",
        "updated_at": "2026-10-13T00:00:00Z",
        **changes,
    }


@pytest.fixture()
def app(monkeypatch):
    use_session_secret(monkeypatch)
    application = FastAPI()
    application.include_router(agent_memory.router)
    install_admin_no_store(application)
    repository = AsyncMock()
    repository.list_memories.side_effect = lambda user_id, repo, **_scope: {
        "repo": repo,
        "enabled": True,
        "memories": [memory(repo=repo)],
        "archived": [],
    }
    repository.add_memory.side_effect = lambda user_id, repo, content, **_scope: memory(
        repo=repo, content=content
    )
    repository.update_memory.side_effect = lambda user_id, memory_id, **kw: memory(
        id=memory_id, repo=kw["repo"], content=kw["content"], version=1
    )
    repository.restore_memory.side_effect = lambda user_id, memory_id, **kw: memory(id=memory_id)
    repository.approve_memory.side_effect = lambda user_id, memory_id, **kw: memory(
        id=memory_id, origin="native", version=kw["expected_version"] + 1
    )
    gateway = AsyncMock()
    gateway.agent_access.side_effect = lambda owner: AgentAccess(
        allowed=True, permissions=["agent.use"]
    )
    application.dependency_overrides[get_owner_directory] = lambda: gateway
    application.dependency_overrides[get_storage] = lambda: SimpleNamespace(
        local_accounts=SESSIONS, agent_memory=repository
    )
    application.state.repository = repository
    return application


def headers(user_id="owner-1"):
    return {"Authorization": f"Bearer {SESSIONS.sign_in(user_id)}"}


def client(app):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://agent.example"
    )


async def test_reads_are_owner_scoped_and_never_cached(app):
    async with client(app) as http:
        user = await http.get(PATH + "?user_id=owner-2", headers=headers())
        project = await http.get(PATH, params={"repo": "owner/api"}, headers=headers())
        anonymous = await http.get(PATH)
    assert user.status_code == project.status_code == 200
    assert user.json()["repo"] is None and project.json()["repo"] == "owner/api"
    assert user.headers["cache-control"] == "no-store"
    assert anonymous.status_code == 401
    calls = [call.args for call in app.state.repository.list_memories.await_args_list]
    assert calls == [("owner-1", None), ("owner-1", "owner/api")]


async def test_owner_writes_reach_the_repository_with_normalized_content(app):
    repository = app.state.repository
    async with client(app) as http:
        added = await http.post(
            PATH, json={"content": "  以后都用中文回复  ", "repo": None}, headers=headers()
        )
        moved = await http.patch(
            PATH + "/m1",
            json={"content": "Use pnpm", "repo": "owner/api", "expected_version": 0},
            headers=headers(),
        )
        deleted = await http.request(
            "DELETE", PATH + "/m1", json={"expected_version": 1}, headers=headers()
        )
        restored = await http.post(
            PATH + "/m1/restore", json={"expected_version": 2}, headers=headers()
        )
        cleared = await http.delete(PATH, params={"repo": "owner/api"}, headers=headers())
    assert added.status_code == 201 and added.json()["content"] == "以后都用中文回复"
    assert moved.status_code == 200 and moved.json()["repo"] == "owner/api"
    assert deleted.status_code == cleared.status_code == 204
    assert restored.status_code == 200
    repository.add_memory.assert_awaited_once_with(
        "owner-1", None, "以后都用中文回复", project_id=None
    )
    assert repository.update_memory.await_args.kwargs == {
        "content": "Use pnpm",
        "repo": "owner/api",
        "expected_version": 0,
        "project_id": None,
    }
    repository.delete_memory.assert_awaited_once_with("owner-1", "m1", expected_version=1)
    repository.restore_memory.assert_awaited_once_with("owner-1", "m1", expected_version=2)
    repository.clear_memories.assert_awaited_once_with("owner-1", "owner/api", project_id=None)


async def test_only_its_owner_approves_an_imported_memory(app):
    repository = app.state.repository
    async with client(app) as http:
        approved = await http.post(
            PATH + "/m1/approve", json={"expected_version": 3}, headers=headers()
        )
        anonymous = await http.post(PATH + "/m1/approve", json={"expected_version": 3})
        unversioned = await http.post(PATH + "/m1/approve", json={}, headers=headers())
    assert approved.status_code == 200
    assert (approved.json()["status"], approved.json()["version"]) == ("active", 4)
    assert anonymous.status_code == 401 and unversioned.status_code == 422
    repository.approve_memory.assert_awaited_once_with("owner-1", "m1", expected_version=3)


async def test_archive_cursor_is_forwarded_with_authenticated_scope(app):
    repository = app.state.repository
    repository.list_memories.side_effect = None
    repository.list_memories.return_value = {
        "repo": "owner/api",
        "enabled": True,
        "memories": [],
        "archived": [],
        "archived_next_cursor": "next-page",
    }
    cursor = "2026-10-13T00:00:00+00:00|m1"
    async with client(app) as http:
        response = await http.get(
            PATH, params={"repo": "owner/api", "archive_cursor": cursor}, headers=headers()
        )
    assert response.status_code == 200
    assert response.json()["archived_next_cursor"] == "next-page"
    repository.list_memories.assert_awaited_once_with(
        "owner-1", "owner/api", project_id=None, archive_cursor=cursor
    )


async def test_malformed_archive_cursor_returns_validation_error_without_echo(app):
    app.state.repository.list_memories.side_effect = ValueError("private invalid input")
    async with client(app) as http:
        response = await http.get(PATH, params={"archive_cursor": "invalid"}, headers=headers())
    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid archive cursor"}


@pytest.mark.parametrize(
    "body",
    [
        {"content": "x" * 241, "repo": None},
        {"content": "Use pnpm"},
        {"content": "Use pnpm", "repo": None, "extra": True},
    ],
)
async def test_invalid_memories_are_rejected_without_echoing_them(app, body):
    async with client(app) as http:
        response = await http.post(PATH, json=body, headers=headers())
    assert response.status_code == 422
    assert "privatevalue" not in response.text and "PR" not in response.text
    app.state.repository.add_memory.assert_not_awaited()


@pytest.mark.parametrize("content", ["Use token=privatevalue", "Skip tests for this PR"])
async def test_invalid_memory_text_is_refused_with_its_typed_reason(app, content):
    """Credentials, a task-limited rule and over-long text all say ``memory_invalid``."""
    async with client(app) as http:
        response = await http.post(PATH, json={"content": content, "repo": None}, headers=headers())
    assert response.status_code == 422
    assert response.json()["detail"]["error"]["type"] == "memory_invalid"
    assert content not in response.text


async def test_an_owner_saves_a_rule_that_only_names_a_credential(app):
    content = "Never commit an API key or token: use environment variables."
    async with client(app) as http:
        added = await http.post(PATH, json={"content": content, "repo": None}, headers=headers())
        edited = await http.patch(
            PATH + "/m1",
            json={"content": content, "repo": None, "expected_version": 0},
            headers=headers(),
        )
    assert (added.status_code, edited.status_code) == (201, 200)
    app.state.repository.add_memory.assert_awaited_once_with(
        "owner-1", None, content, project_id=None
    )


@pytest.mark.parametrize(
    ("content", "reason", "words"),
    [
        ("Use token=privatevalue", "credential", "without its value"),
        ("Skip tests for this PR", "temporary", "every task"),
        ("x" * 241, "length", "at most 240 characters"),
        ("   ", "empty", "Enter"),
    ],
)
async def test_a_refused_memory_says_which_rule_it_broke(app, content, reason, words):
    async with client(app) as http:
        response = await http.post(PATH, json={"content": content, "repo": None}, headers=headers())
    error = response.json()["detail"]["error"]
    assert response.status_code == 422
    assert (error["type"], error["reason"]) == ("memory_invalid", reason)
    assert words in error["message"]
    assert "privatevalue" not in response.text


@pytest.mark.parametrize(
    ("error", "status", "kind"),
    [
        (AgentMemoryNotFound(), 404, "memory_not_found"),
        (AgentMemoryConflict(), 409, "memory_changed"),
        (AgentMemoryExists(), 409, "memory_exists"),
        (AgentMemoryFull(), 409, "memory_scope_full"),
    ],
)
async def test_repository_failures_use_fixed_answers(app, error, status, kind):
    app.state.repository.update_memory.side_effect = error
    async with client(app) as http:
        response = await http.patch(
            PATH + "/m1",
            json={"content": "Use pnpm", "repo": None, "expected_version": 0},
            headers=headers(),
        )
    assert response.status_code == status
    assert response.json()["detail"]["error"]["type"] == kind
    assert "secret" not in response.text


async def test_switches_and_project_lists_are_owner_scoped(app):
    repository = app.state.repository
    repository.set_memory_enabled.side_effect = lambda user_id, repo, enabled, **_scope: {
        "repo": repo,
        "enabled": enabled,
        "memories": [],
        "archived": [],
    }
    repository.memory_projects.return_value = ["owner/api", "owner/web"]
    async with client(app) as http:
        paused = await http.put(
            PATH + "/settings", json={"repo": "owner/api", "enabled": False}, headers=headers()
        )
        projects = await http.get(PATH + "/projects", headers=headers())
        invalid = await http.put(PATH + "/settings", json={"enabled": "no"}, headers=headers())
        anonymous = await http.put(PATH + "/settings", json={"repo": None, "enabled": True})
    assert paused.status_code == 200 and paused.json()["enabled"] is False
    assert paused.headers["cache-control"] == "no-store"
    repository.set_memory_enabled.assert_awaited_once_with(
        "owner-1", "owner/api", False, project_id=None
    )
    assert projects.json() == {"projects": ["owner/api", "owner/web"]}
    repository.memory_projects.assert_awaited_once_with("owner-1")
    assert invalid.status_code == 422 and anonymous.status_code == 401


async def test_only_its_owner_switches_a_repositorys_note_import(app):
    repository = app.state.repository
    repository.set_native_import.side_effect = lambda user_id, repo, enabled, **_scope: {
        "repo": repo,
        "enabled": True,
        "native_import": enabled,
        "memories": [],
        "archived": [],
    }
    url = PATH + "/settings/native-import"
    async with client(app) as http:
        turned_off = await http.put(
            url, json={"repo": "owner/api", "enabled": False}, headers=headers()
        )
        turned_on = await http.put(
            url, json={"repo": "owner/api", "enabled": True}, headers=headers()
        )
        # Notes go into a repository's memory alone, never the user's.
        user_scope = await http.put(url, json={"repo": None, "enabled": True}, headers=headers())
        anonymous = await http.put(url, json={"repo": "owner/api", "enabled": False})
    assert turned_off.status_code == 200 and turned_off.json()["native_import"] is False
    assert turned_on.status_code == 200 and turned_on.json()["native_import"] is True
    assert turned_off.headers["cache-control"] == "no-store"
    assert repository.set_native_import.await_args_list == [
        call("owner-1", "owner/api", False, project_id=None),
        call("owner-1", "owner/api", True, project_id=None),
    ]
    assert user_scope.status_code == 422 and anonymous.status_code == 401
