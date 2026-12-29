"""A chat's workspace images: one image as its own bytes, and the artifacts' screenshots."""

from __future__ import annotations

import base64
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from tests.support.fake_storage import (
    _OTHER,
    FakeStorage,
)
from tests.support.host_calls import AnswersCalls, Asked, answers
from tests.support.jobs import (  # noqa: F401 - shared pytest fixtures
    _api_key_secret,
    _attach_shared_workspace,
    _build_app,
    _create_job,
)
from tests.support.start_fences import fenced

from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent_shared.contract.manager_files import (
    LIST_IMAGES,
    OPEN_IMAGE,
    READ_BASE_FILE,
    READ_BYTES,
)

pytestmark = pytest.mark.asyncio


@pytest.fixture()
def store() -> FakeStorage:
    """A fresh in-memory store, as the jobs API tests use."""
    return FakeStorage()


_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


class _SandboxManager(AnswersCalls):
    def __init__(self, image: dict[str, Any] | None = None) -> None:
        self.calls: list[tuple[str, str, Any]] = []
        self.image = image or {
            "path": "shot.png",
            "kind": "file",
            "content": None,
            "content_base64": base64.b64encode(_PNG).decode("ascii"),
            "media_type": "image/png",
            "size": len(_PNG),
            "binary": True,
            "truncated": False,
            "source": "workspace",
        }

    def with_start_fence(self, count_start: Any):
        return fenced(self, count_start)

    async def register_shared_sandbox(self, _sandbox: dict[str, Any]):
        return None

    @answers(OPEN_IMAGE)
    async def file_image(self, asked: Asked) -> dict[str, Any]:
        self.calls.append(("image", asked.workspace_id, asked.request.path))
        return self.image

    @answers(READ_BYTES)
    async def file_bytes(self, asked: Asked) -> dict[str, Any]:
        self.calls.append(("bytes", asked.workspace_id, asked.request.path))
        return self.image

    @answers(READ_BASE_FILE)
    async def git_file(self, asked: Asked) -> dict[str, Any]:
        self.calls.append(
            ("base", asked.workspace_id, (asked.request.path, asked.request.base_sha))
        )
        return self.image

    @answers(LIST_IMAGES)
    async def artifact_images(self, asked: Asked) -> dict[str, Any]:
        self.calls.append(("list", asked.workspace_id, asked.request.since))
        return {
            "images": [
                {
                    "path": ".cloud-agent-artifacts/playwright-mcp/page.png",
                    "size": 2048,
                    "modified_at": 1_800_000_100.5,
                }
            ],
            "truncated": False,
        }


async def _owned_and_foreign(client: AsyncClient, store: FakeStorage) -> tuple[str, str, str]:
    job_id = await _create_job(client)
    workspace_id = _attach_shared_workspace(store, job_id)
    foreign = await store.conversation_commands.create_job(
        user_id=_OTHER,
        repo="owner/other",
        task_prompt="not yours",
        runtime="claude-code",
        model="glm-5.1",
    )
    _attach_shared_workspace(store, foreign["id"])
    return job_id, workspace_id, foreign["id"]


async def test_an_image_comes_back_as_its_own_bytes_for_its_owner_only(
    store: FakeStorage, monkeypatch
):
    sandbox_manager = _SandboxManager()
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    async with AsyncClient(
        transport=ASGITransport(app=_build_app(store)), base_url="http://t"
    ) as c:
        job_id, workspace_id, foreign = await _owned_and_foreign(c, store)
        fetched = await c.get(f"/v1/agent/jobs/{job_id}/files/image", params={"path": "shot.png"})
        refused = await c.get(f"/v1/agent/jobs/{foreign}/files/image", params={"path": "shot.png"})
        traversal = await c.get(
            f"/v1/agent/jobs/{job_id}/files/image", params={"path": "../shot.png"}
        )

    assert fetched.status_code == 200
    assert fetched.content == _PNG
    assert fetched.headers["content-type"] == "image/png"
    assert fetched.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in fetched.headers["content-security-policy"]
    assert refused.status_code == 404
    assert traversal.status_code == 400
    assert sandbox_manager.calls == [("image", workspace_id, "shot.png")]


@pytest.mark.parametrize(
    ("answer", "status"),
    [
        ({"path": "x", "kind": "file", "omitted_reason": "too_large", "size": 99_000_000}, 413),
        ({"path": "x", "kind": "file", "omitted_reason": "not_an_image", "content": None}, 415),
        ({"path": "x", "kind": "file", "media_type": "image/png", "content_base64": "%%%"}, 502),
    ],
    ids=["too-large", "not-an-image", "unreadable"],
)
async def test_a_file_the_image_read_cannot_show_says_why(
    store: FakeStorage, monkeypatch, answer: dict[str, Any], status: int
):
    sandbox_manager = _SandboxManager(image={"path": "x", **answer})
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    async with AsyncClient(
        transport=ASGITransport(app=_build_app(store)), base_url="http://t"
    ) as c:
        job_id, _workspace_id, _foreign = await _owned_and_foreign(c, store)
        response = await c.get(f"/v1/agent/jobs/{job_id}/files/image", params={"path": "x"})

    assert response.status_code == status


async def test_a_download_is_an_inert_attachment_for_its_owner_only(
    store: FakeStorage, monkeypatch
):
    page = b"<script>alert(1)</script>"
    sandbox_manager = _SandboxManager(
        image={
            "path": "x",
            "kind": "file",
            "content_base64": base64.b64encode(page).decode("ascii"),
        }
    )
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    async with AsyncClient(
        transport=ASGITransport(app=_build_app(store)), base_url="http://t"
    ) as c:
        job_id, workspace_id, foreign = await _owned_and_foreign(c, store)
        params = {"path": 'out/résumé "1".html'}
        fetched = await c.get(f"/v1/agent/jobs/{job_id}/files/download", params=params)
        refused = await c.get(f"/v1/agent/jobs/{foreign}/files/download", params=params)
        traversal = await c.get(
            f"/v1/agent/jobs/{job_id}/files/download", params={"path": "../a.html"}
        )

    assert fetched.status_code == 200
    assert fetched.content == page
    assert fetched.headers["content-type"] == "application/octet-stream"
    assert fetched.headers["content-disposition"] == (
        "attachment; filename=\"file\"; filename*=UTF-8''r%C3%A9sum%C3%A9%20-1-.html"
    )
    assert fetched.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in fetched.headers["content-security-policy"]
    assert refused.status_code == 404
    assert traversal.status_code == 400
    assert sandbox_manager.calls == [("bytes", workspace_id, params["path"])]


@pytest.mark.parametrize(
    ("answer", "status"),
    [
        ({"path": "x", "kind": "file", "omitted_reason": "too_large", "size": 99_000_000}, 413),
        ({"path": "x", "kind": "symlink", "omitted_reason": "symlink"}, 415),
        ({"path": "x", "kind": "file", "content_base64": "%%%"}, 502),
    ],
    ids=["too-large", "symlink", "unreadable"],
)
async def test_a_file_that_cannot_be_downloaded_says_why(
    store: FakeStorage, monkeypatch, answer: dict[str, Any], status: int
):
    sandbox_manager = _SandboxManager(image=answer)
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    async with AsyncClient(
        transport=ASGITransport(app=_build_app(store)), base_url="http://t"
    ) as c:
        job_id, _workspace_id, _foreign = await _owned_and_foreign(c, store)
        response = await c.get(f"/v1/agent/jobs/{job_id}/files/download", params={"path": "x"})

    assert response.status_code == status


async def test_a_file_as_it_was_is_read_from_the_commit_the_diff_starts_at(
    store: FakeStorage, monkeypatch
):
    sandbox_manager = _SandboxManager()
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    async with AsyncClient(
        transport=ASGITransport(app=_build_app(store)), base_url="http://t"
    ) as c:
        job_id, workspace_id, foreign = await _owned_and_foreign(c, store)
        store.jobs[job_id]["base_sha"] = "b" * 40
        fetched = await c.get(f"/v1/agent/jobs/{job_id}/git/file", params={"path": "a/plot.png"})
        refused = await c.get(f"/v1/agent/jobs/{foreign}/git/file", params={"path": "a/plot.png"})
        traversal = await c.get(f"/v1/agent/jobs/{job_id}/git/file", params={"path": "../x"})

    assert fetched.status_code == 200
    assert fetched.content == _PNG
    assert fetched.headers["content-type"] == "application/octet-stream"
    assert refused.status_code == 404
    assert traversal.status_code == 400
    assert sandbox_manager.calls == [("base", workspace_id, ("a/plot.png", "b" * 40))]


async def test_the_artifacts_screenshots_are_listed_since_a_time(store: FakeStorage, monkeypatch):
    sandbox_manager = _SandboxManager()
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    async with AsyncClient(
        transport=ASGITransport(app=_build_app(store)), base_url="http://t"
    ) as c:
        job_id, workspace_id, foreign = await _owned_and_foreign(c, store)
        listed = await c.get(
            f"/v1/agent/jobs/{job_id}/artifacts/images", params={"since": "1800000000"}
        )
        refused = await c.get(f"/v1/agent/jobs/{foreign}/artifacts/images")
        negative = await c.get(f"/v1/agent/jobs/{job_id}/artifacts/images", params={"since": -1})

    assert listed.status_code == 200
    assert listed.json() == {
        "images": [
            {
                "path": ".cloud-agent-artifacts/playwright-mcp/page.png",
                "size": 2048,
                "modified_at": 1_800_000_100.5,
            }
        ],
        "truncated": False,
    }
    assert refused.status_code == 404
    assert negative.status_code == 422
    assert sandbox_manager.calls == [("list", workspace_id, 1_800_000_000.0)]


async def test_a_workspace_that_was_never_made_is_a_conflict(store: FakeStorage, monkeypatch):
    class Missing(_SandboxManager):
        async def artifact_images(self, asked: Asked) -> dict[str, Any]:
            raise SandboxManagerError(404, "shared chat workspace is not materialized")

    sandbox_manager = Missing()
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    async with AsyncClient(
        transport=ASGITransport(app=_build_app(store)), base_url="http://t"
    ) as c:
        job_id, _workspace_id, _foreign = await _owned_and_foreign(c, store)
        response = await c.get(f"/v1/agent/jobs/{job_id}/artifacts/images")

    assert response.status_code == 409
    assert response.json()["detail"]["error"]["type"] == "workspace_unavailable"
