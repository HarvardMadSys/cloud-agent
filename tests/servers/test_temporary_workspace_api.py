"""Temporary workspaces through the owner and worker APIs."""

from __future__ import annotations

import gc
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from tests.support.host_calls import AnswersCalls, Asked, answers
from tests.support.jobs import (
    _api_key_secret as _api_key_secret,
    _attach_shared_workspace,
    _build_app,
    _claim_body,
    _create_job,
    _send,
    client as client,
    store as store,
)
from tests.support.observers import open_streams
from tests.support.owners import on_connection
from tests.support.start_fences import fenced

from cloud_agent.api import workspace
from cloud_agent.api._stream_slots import DOWNLOAD_SLOTS
from cloud_agent.application import conversation_access
from cloud_agent.domain.errors import Refused
from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent_shared.contract.manager_files import DOWNLOAD_WORKSPACE, OPEN_PATH
from cloud_agent_shared.git.temporary_workspace import TEMPORARY_WORKSPACE_BASE_SHA

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from fastapi.responses import StreamingResponse
    from tests.support.fake_storage import (
        FakeStorage,
    )

_TEMPORARY = on_connection({"repo": None, "task_prompt": "write a script", "model": "glm-5.1"})


def _no_repository_check(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail the test if a chat's access to a repository is asked for."""

    async def refuse(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("a temporary workspace has no repository to check")

    monkeypatch.setattr(conversation_access, "require_entitled_repo", refuse)


async def _create_temporary(client: AsyncClient) -> dict[str, Any]:
    created = await client.post("/v1/agent/jobs", json=_TEMPORARY)
    assert created.status_code == 201, created.text
    return created.json()


async def test_null_repo_creates_a_temporary_workspace_and_follow_ups_on_the_fixed_base(
    client: AsyncClient, store: FakeStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No repository is checked, and the base is the empty commit every one starts from."""
    _no_repository_check(monkeypatch)

    job = await _create_temporary(client)

    assert job["repo"] is None
    assert job["base_sha"] == TEMPORARY_WORKSPACE_BASE_SHA
    # Nothing is published, so there is no branch to show.
    assert job["output_branch"] is None
    assert store.jobs[job["id"]]["repo"] is None
    fetched = await client.get(f"/v1/agent/jobs/{job['id']}")
    assert fetched.json()["repo"] is None

    store.jobs[job["id"]]["state"] = "succeeded"
    sent = await _send(client, store, job["id"], {"prompt": "now add tests"})

    assert sent.status_code == 201, sent.text
    follow_up = sent.json()["job"]
    assert follow_up["repo"] is None
    assert follow_up["base_sha"] == TEMPORARY_WORKSPACE_BASE_SHA


@pytest.mark.parametrize(
    ("body", "detail"),
    [
        ({"task_prompt": "fix it", "model": "glm-5.1"}, "Field required"),
        # This route reports a body-level refusal without its message, since a
        # request body may carry Secrets; the refusal is what matters here.
        ({**_TEMPORARY, "base_ref": "main"}, "value_error"),
        ({**_TEMPORARY, "environment_id": "env_1"}, "value_error"),
    ],
)
async def test_a_temporary_workspace_request_names_nothing_in_a_repository(
    client: AsyncClient, store: FakeStorage, body: dict[str, Any], detail: str
) -> None:
    """Leaving repo out is still refused, and repository settings need a repository."""
    refused = await client.post("/v1/agent/jobs", json=body)

    assert refused.status_code == 422
    assert detail in refused.text
    assert store.jobs == {}


async def test_lists_select_temporary_workspaces_or_one_repository(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``temporary`` narrows a list to them; naming a repository as well is refused."""
    repo_job = await _create_job(client)
    temporary = await _create_temporary(client)

    everything = await client.get("/v1/agent/jobs")
    only_temporary = await client.get("/v1/agent/jobs", params={"temporary": "true"})
    contradiction = await client.get(
        "/v1/agent/jobs", params={"temporary": "true", "repo": "owner/name"}
    )

    assert {job["id"] for job in everything.json()["jobs"]} == {repo_job, temporary["id"]}
    assert [job["id"] for job in only_temporary.json()["jobs"]] == [temporary["id"]]
    assert contradiction.status_code == 422
    assert "cannot be combined" in contradiction.text


@pytest.mark.parametrize(
    ("path", "method", "page"),
    [
        (
            "/v1/agent/conversations",
            "list_conversations",
            {"conversations": [], "next_cursor": None},
        ),
        (
            "/v1/agent/sessions",
            "list_sessions",
            {"sessions": [], "total": 0, "projects": [], "next_cursor": None},
        ),
    ],
)
async def test_conversation_and_session_lists_forward_the_temporary_filter(
    client: AsyncClient,
    store: FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    method: str,
    page: dict[str, Any],
) -> None:
    """Both owner lists pass the filter to storage and refuse it beside a repository."""
    listing = AsyncMock(return_value=page)
    monkeypatch.setattr(store, method, listing, raising=False)

    selected = await client.get(path, params={"temporary": "true"})
    contradiction = await client.get(path, params={"temporary": "true", "repo": "owner/name"})

    assert selected.status_code == 200, selected.text
    assert listing.await_args.kwargs["temporary"] is True
    assert listing.await_args.kwargs["repo"] is None
    assert contradiction.status_code == 422
    assert listing.await_count == 1


async def test_a_temporary_claim_carries_its_owners_memories_and_no_repository_credential(
    store: FakeStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no repository there is nothing to clone and nothing to scope a token to."""
    from cloud_agent.api.deps import get_agent_app_credentials

    asked: list[str] = []

    class FakeApp:
        async def token_for(self, repo: str, **_kwargs: Any) -> str:
            asked.append(repo)
            return "token"

    read = AsyncMock(
        return_value={
            "repo": None,
            "project": [],
            "user": [{"id": "user-rule", "content": "Always label chart axes."}],
        }
    )
    mark = AsyncMock()
    monkeypatch.setattr(store, "task_memories", read, raising=False)
    monkeypatch.setattr(store, "mark_memories_used", mark, raising=False)
    _no_repository_check(monkeypatch)
    app = _build_app(store)
    app.dependency_overrides[get_agent_app_credentials] = lambda: FakeApp()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        job = await _create_temporary(client)
        claim = await client.post("/v1/agent/worker/claim", json=_claim_body())

    assert claim.status_code == 200, claim.text
    body = claim.json()
    assert body["repo"] is None
    assert body["base_sha"] == TEMPORARY_WORKSPACE_BASE_SHA
    assert body["clone_token"] is None
    assert "github_token" not in body
    assert asked == []
    owner = store.jobs[job["id"]]["user_id"]
    read.assert_awaited_once_with(owner, None)
    mark.assert_awaited_once_with(owner, ["user-rule"])
    prompt = claim.json()["task_prompt"]
    assert '"project": {"repo": null, "memories": []}' in prompt
    assert '{"id": "user-rule", "content": "Always label chart axes."}' in prompt
    assert "memory_update" in prompt
    assert prompt.endswith("Current task:\nwrite a script")


class _ArchiveStream:
    """What ``SandboxManagerClient.workspace_archive`` hands back, in memory."""

    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks
        self.content_length = sum(len(chunk) for chunk in chunks)
        self.closed = False

    async def __aiter__(self):
        for chunk in self._chunks:
            yield chunk

    async def aclose(self) -> None:
        self.closed = True


class _SandboxManager(AnswersCalls):
    def __init__(self, archive: _ArchiveStream | SandboxManagerError) -> None:
        self.archive = archive
        self.calls: list[tuple[str, str]] = []

    def with_start_fence(self, count_start: Any):
        return fenced(self, count_start)

    async def register_shared_sandbox(self, _sandbox: dict[str, Any]) -> None:
        return None

    @answers(OPEN_PATH)
    async def files(self, asked: Asked) -> dict:
        self.calls.append(("files", asked.workspace_id))
        return {"path": asked.request.path, "kind": "directory", "entries": [], "writable": True}

    @answers(DOWNLOAD_WORKSPACE)
    async def workspace_archive(self, asked: Asked) -> _ArchiveStream:
        self.calls.append(("archive", asked.workspace_id))
        if isinstance(self.archive, SandboxManagerError):
            raise self.archive
        return self.archive


async def test_the_workspace_downloads_as_one_archive_from_its_host(
    store: FakeStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The owner gets the host's archive as an attachment, named after the conversation."""
    stream = _ArchiveStream([b"\x1f\x8b", b"archive-bytes"])
    manager = _SandboxManager(stream)
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: manager)
    _no_repository_check(monkeypatch)
    app = _build_app(store)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        job = await _create_temporary(client)
        store.jobs[job["id"]]["title"] = "数据/分析"
        workspace_id = _attach_shared_workspace(store, job["id"])
        listing = await client.get(f"/v1/agent/jobs/{job['id']}/files")
        download = await client.get(f"/v1/agent/jobs/{job['id']}/workspace/archive")

    assert listing.status_code == 200, listing.text
    assert download.status_code == 200, download.text
    assert download.content == b"\x1f\x8barchive-bytes"
    assert download.headers["content-type"] == "application/gzip"
    assert download.headers["content-length"] == str(stream.content_length)
    disposition = download.headers["content-disposition"]
    assert disposition.startswith("attachment;")
    assert f'filename="workspace-{store.jobs[job["id"]]["thread_id"]}.tar.gz"' in disposition
    assert "filename*=UTF-8''%E6%95%B0%E6%8D%AE-%E5%88%86%E6%9E%90.tar.gz" in disposition
    assert download.headers["cache-control"] == "no-store"
    assert manager.calls == [("files", workspace_id), ("archive", workspace_id)]
    assert stream.closed


async def test_a_workspace_over_the_hosts_download_limit_is_refused_whole(
    store: FakeStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The host's 413 reaches the owner with its message, before any byte is sent."""
    manager = _SandboxManager(
        SandboxManagerError(
            413, "The workspace is larger than this server's 1024 MiB download limit."
        )
    )
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: manager)
    app = _build_app(store)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        job = await _create_temporary(client)
        _attach_shared_workspace(store, job["id"])
        refused = await client.get(f"/v1/agent/jobs/{job['id']}/workspace/archive")

    assert refused.status_code == 413
    assert "1024 MiB download limit" in refused.json()["detail"]["error"]["message"]


async def _downloads(
    store: FakeStorage, monkeypatch: pytest.MonkeyPatch, manager: _SandboxManager
) -> Callable[[], Awaitable[StreamingResponse]]:
    """Ask the route for one chat's download as often as it is called, its body left to the test."""
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: manager)
    app = _build_app(store)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        job = await _create_temporary(client)
    _attach_shared_workspace(store, job["id"])
    user = {"user_id": store.jobs[job["id"]]["user_id"]}
    return lambda: workspace.download_agent_job_workspace(
        job_id=job["id"], user=user, store=store, app_credentials=None
    )


async def test_an_account_has_two_downloads_open_at_a_time(
    store: FakeStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A finished archive waits on its host's disk, so a download counts until it is sent."""
    manager = _SandboxManager(_ArchiveStream([b"archive"]))
    download = await _downloads(store, monkeypatch, manager)

    first, second = await download(), await download()
    with pytest.raises(HTTPException) as refused:
        await download()
    assert refused.value.status_code == 429
    assert refused.value.detail["error"]["type"] == "too_many_downloads"
    assert len(manager.calls) == 2, "the refused download was not built"

    assert [chunk async for chunk in first.body_iterator] == [b"archive"]
    third = await download()
    for response in (second, third):
        await response.body_iterator.aclose()


async def test_a_download_gives_its_place_back_however_it_ends(
    store: FakeStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = _ArchiveStream([b"arch", b"ive"])
    manager = _SandboxManager(archive)
    download = await _downloads(store, monkeypatch, manager)
    owner = next(iter(store.jobs.values()))["user_id"]

    left = await download()
    assert await anext(left.body_iterator) == b"arch"
    assert open_streams(DOWNLOAD_SLOTS, owner) == 1
    await left.body_iterator.aclose()
    assert archive.closed
    assert open_streams(DOWNLOAD_SLOTS, owner) == 0

    unread = await download()
    assert open_streams(DOWNLOAD_SLOTS, owner) == 1
    del unread
    gc.collect()
    assert open_streams(DOWNLOAD_SLOTS, owner) == 0

    manager.archive = SandboxManagerError(413, "The workspace is too large.")
    with pytest.raises(Refused, match="too large"):
        await download()
    assert open_streams(DOWNLOAD_SLOTS, owner) == 0


async def test_a_download_needs_an_owned_retained_workspace(
    client: AsyncClient, store: FakeStorage
) -> None:
    """No sandbox yet is a conflict, and someone else's conversation does not exist."""
    job = await _create_temporary(client)
    theirs = await _create_temporary(client)
    store.jobs[theirs["id"]]["user_id"] = "someone-else"
    _attach_shared_workspace(store, theirs["id"])

    not_yet = await client.get(f"/v1/agent/jobs/{job['id']}/workspace/archive")
    missing = await client.get("/v1/agent/jobs/ajob_missing/workspace/archive")
    foreign = await client.get(f"/v1/agent/jobs/{theirs['id']}/workspace/archive")

    assert not_yet.status_code == 409
    assert not_yet.json()["detail"]["error"]["type"] == "workspace_unavailable"
    assert missing.status_code == 404
    assert foreign.status_code == 404
