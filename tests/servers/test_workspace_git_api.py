"""The owner's requests about a job's live workspace, and its Git summary for the page's badge."""

from __future__ import annotations

from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from tests.support.fake_storage import FakeStorage
from tests.support.host_calls import AnswersCalls, Asked, answers
from tests.support.jobs import (  # noqa: F401 - shared pytest fixtures
    _api_key_secret,
    _attach_shared_workspace,
    _build_app,
    _create_job,
)
from tests.support.start_fences import fenced

from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent_shared.contract.manager_files import OPEN_PATH, READ_GIT, SAVE_FILE

pytestmark = pytest.mark.asyncio


@pytest.fixture()
def store() -> FakeStorage:
    """A fresh in-memory store, as the jobs API tests use."""
    return FakeStorage()


async def test_live_workspace_routes_use_the_job_sandbox_manager(store: FakeStorage, monkeypatch):
    """Files and Git address the same retained chat workspace."""

    class SandboxManager(AnswersCalls):
        def __init__(self) -> None:
            self.calls: list[tuple] = []

        def with_start_fence(self, count_start: Any):
            return fenced(self, count_start)

        async def register_shared_sandbox(self, _sandbox: dict[str, Any]):
            return None

        @answers(OPEN_PATH)
        async def files(self, asked: Asked):
            self.calls.append(("files", asked.workspace_id, asked.request.path))
            return {
                "path": asked.request.path,
                "kind": "directory",
                "entries": [],
                "writable": True,
                "source": "workspace",
            }

        @answers(SAVE_FILE)
        async def write_file(self, asked: Asked):
            path, content = asked.in_query.path, asked.request.content
            self.calls.append(("write", asked.workspace_id, path, content))
            return {
                "path": path,
                "kind": "file",
                "content": content,
                "size": len(content),
                "writable": True,
                "source": "workspace",
            }

        @answers(READ_GIT)
        async def git(self, asked: Asked):
            assert asked.request.changes_limit is None
            name = "git_metadata" if asked.request.metadata else "git"
            self.calls.append((name, asked.workspace_id, asked.request.base_sha))
            if asked.request.metadata:
                return {
                    "available": True,
                    "revision": "a" * 64,
                    "branch": "agent/thread",
                    "changes": [{"code": " M", "path": "README.md"}],
                    "change_count": 1,
                }
            return {
                "available": True,
                "revision": "a" * 64,
                "branch": "agent/thread",
                "changes": [{"code": " M", "path": "README.md"}],
                "patch": "diff --git a/README.md b/README.md\n",
                "commits": [],
            }

    sandbox_manager = SandboxManager()
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    app = _build_app(store)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as local_client:
        job_id = await _create_job(local_client)
        workspace_id = _attach_shared_workspace(store, job_id)
        listing = await local_client.get(f"/v1/agent/jobs/{job_id}/files")
        saved = await local_client.put(
            f"/v1/agent/jobs/{job_id}/files",
            params={"path": "README.md"},
            json={"content": "updated"},
        )
        metadata = await local_client.get(f"/v1/agent/jobs/{job_id}/git/metadata")
        git = await local_client.get(f"/v1/agent/jobs/{job_id}/git")

    assert listing.status_code == 200
    assert listing.json()["writable"] is True
    assert listing.json()["source"] == "workspace"
    assert saved.status_code == 200
    assert metadata.json() == {
        "available": True,
        "revision": "a" * 64,
        "branch": "agent/thread",
        "changes": [{"code": " M", "path": "README.md"}],
        "change_count": 1,
        "changes_omitted": False,
        "too_large": False,
    }
    assert "patch" not in metadata.json()
    assert git.json()["branch"] == "agent/thread"
    assert sandbox_manager.calls == [
        ("files", workspace_id, ""),
        ("write", workspace_id, "README.md", "updated"),
        ("git_metadata", workspace_id, store.jobs[job_id].get("base_sha")),
        ("git", workspace_id, store.jobs[job_id].get("base_sha")),
    ]
    # Each request may start the stopped container, so each fences it first.
    assert store.workspace_start_fences == [workspace_id] * 4


async def test_a_short_git_summary_counts_the_changes_it_leaves_out(
    store: FakeStorage, monkeypatch
):
    """The browser asks for the count, and lists the files only when it shows them."""
    asked: list[int | None] = []

    class SandboxManager(AnswersCalls):
        def with_start_fence(self, count_start: Any):
            return fenced(self, count_start)

        async def register_shared_sandbox(self, _sandbox: dict[str, Any]):
            return None

        @answers(READ_GIT)
        async def git(self, request: Asked):
            assert request.request.metadata
            asked.append(request.request.changes_limit)
            return {
                "available": True,
                "revision": "a" * 64,
                "branch": "main",
                "changes": [],
                "change_count": 2464,
                "changes_omitted": True,
                "too_large": True,
            }

    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: SandboxManager())
    async with AsyncClient(
        transport=ASGITransport(app=_build_app(store)), base_url="http://test"
    ) as client:
        job_id = await _create_job(client)
        _attach_shared_workspace(store, job_id)
        url = f"/v1/agent/jobs/{job_id}/git/metadata"
        summary = await client.get(url, params={"changes_limit": 200})
        negative = await client.get(url, params={"changes_limit": -1})

    assert summary.json() == {
        "available": True,
        "revision": "a" * 64,
        "branch": "main",
        "changes": [],
        "change_count": 2464,
        "changes_omitted": True,
        "too_large": True,
    }
    assert negative.status_code == 422
    assert asked == [200]
