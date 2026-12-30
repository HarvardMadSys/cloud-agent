"""A project's workspace while GitHub refuses one of its repositories, or cannot answer for it."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from tests.servers.test_file_restores_api import _DONE, _REQUEST, POINT, _Restores
from tests.servers.test_renamed_repository import (  # noqa: F401 - shared pytest fixtures
    _GitHub,
    _Repository,
    connect,
)
from tests.support.fake_storage import _OWNER, FakeStorage
from tests.support.host_calls import AnswersCalls, Asked, answers
from tests.support.jobs import (  # noqa: F401 - shared pytest fixtures
    _api_key_secret,
    _attach_shared_workspace,
    _build_app,
)
from tests.support.start_fences import fenced
from tests.unit.test_agent_github_app import config, keypair  # noqa: F401 - shared pytest fixtures

from cloud_agent.api.deps import get_agent_app_credentials
from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent.source_control import github_app
from cloud_agent_host.workspace.workspace_git import GitMount
from cloud_agent_shared.contract.manager_files import OPEN_PATH, READ_GIT, RESTORE_FILES, SAVE_FILE
from cloud_agent_shared.shared_protocol import CLOSED_REPOSITORIES_CAPABILITY

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.asyncio


class _Manager(AnswersCalls):
    """A host whose workspace has the project's folders; it records what it is told."""

    def __init__(self, folders: list[str]) -> None:
        self.folders = folders
        self.asked: list[tuple[str, Any]] = []
        self.refuses: int | None = None

    def with_start_fence(self, count_start: Any) -> Any:
        return fenced(self, count_start)

    @answers(OPEN_PATH)
    async def files(self, asked: Asked):
        path = asked.request.path
        self.asked.append((path, json.loads(asked.request.closed or "[]")))
        if self.refuses:
            raise SandboxManagerError(self.refuses, "closed")
        entries = (
            [] if path else [{"name": f, "path": f, "kind": "directory"} for f in self.folders]
        )
        return {"path": path, "kind": "directory", "entries": entries, "writable": True}

    @answers(SAVE_FILE)
    async def write_file(self, asked: Asked):
        path = asked.in_query.path
        self.asked.append((path, json.loads(asked.in_query.closed or "[]")))
        if self.refuses:
            raise SandboxManagerError(self.refuses, "closed")
        return {"path": path, "kind": "file", "content": asked.request.content}

    @answers(RESTORE_FILES)
    async def restore_files(self, asked: Asked):
        self.asked.append(("restore", asked.request.request_id))
        return _DONE

    @answers(READ_GIT)
    async def git(self, asked: Asked):
        mounts = json.loads(asked.request.mounts)
        self.asked.append(("git", {mount["mount_path"]: mount.get("closed") for mount in mounts}))
        return {"available": True, "revision": "a" * 64}


@dataclass
class _Chat:
    client: AsyncClient
    github: _GitHub
    credentials: Any
    manager: _Manager
    store: FakeStorage
    job_id: str

    async def get(self, what: str, **params: str) -> httpx.Response:
        return await self.client.get(f"/v1/agent/jobs/{self.job_id}/{what}", params=params)

    def delete(self, name: str) -> None:
        """GitHub no longer has the repository."""
        for key, repository in list(self.github.repositories.items()):
            if repository.name == f"owner/{name}":
                del self.github.repositories[key]
        self.credentials.forget_user(_OWNER)

    def answer_502(self, *identities: int) -> None:
        real = self.github._answer
        self.github._answer = lambda identity, rest: (  # type: ignore[method-assign]
            httpx.Response(502) if identity in identities else real(identity, rest)
        )


@pytest.fixture
async def chat(connect, monkeypatch) -> Any:  # noqa: F811
    clients: list[AsyncClient] = []

    async def start(*names: str) -> _Chat:
        store = FakeStorage()
        monkeypatch.setattr(
            store.source_control,
            "list_repo_grants",
            AsyncMock(return_value=[{"installation_id": 11}]),
        )
        job = await store.conversation_commands.create_job(
            user_id=_OWNER,
            repo=None,
            project_id="aproj_0123456789abcdef",
            thread_repositories=[
                {"repo": f"owner/{name}", "mount_path": name, "base_sha": "a" * 40, "ordinal": at}
                for at, name in enumerate(names)
            ],
            task_prompt="task",
            runtime="claude-code",
            model="glm-5.1",
        )
        _attach_shared_workspace(store, job["id"])
        store.jobs[job["id"]].update(state="succeeded", project_name="Shop")
        manager = _Manager(list(names))
        monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: manager)
        repositories = {at: _Repository(f"owner/{name}") for at, name in enumerate(names, 1)}
        github = _GitHub(repositories, {})
        app = _build_app(store)
        credentials = connect(github)
        app.dependency_overrides[get_agent_app_credentials] = lambda: credentials
        client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        clients.append(client)
        return _Chat(client, github, credentials, manager, store, job["id"])

    yield start
    for client in clients:
        await client.aclose()


def _error(response: httpx.Response) -> tuple[str, str]:
    error = response.json()["detail"]["error"]
    return error["type"], error["message"]


async def test_a_deleted_repository_closes_its_own_folder_alone(chat: Callable[..., Any]) -> None:
    open_chat = await chat("api", "web")
    open_chat.delete("web")

    root = await open_chat.get("files")
    api = await open_chat.get("files", path="api/main.py")
    web = await open_chat.get("files", path="web/index.html")
    diff = await open_chat.get("git")

    assert [(e["path"], e["omitted_reason"]) for e in root.json()["entries"]] == [
        ("api", None),
        ("web", "no_access"),
    ]
    assert api.status_code == 200
    assert web.status_code == 403
    kind, message = _error(web)
    assert kind == "repo_not_allowed"
    assert "'owner/web'" in message
    assert "remove it from the project 'Shop'" in message
    assert diff.status_code == 200
    # The host is told each time: it alone sees where a path leads. The refused path never got there.
    named = ["+api=owner/api", "web=owner/web"]
    assert open_chat.manager.asked == [
        ("", named),
        ("api/main.py", named),
        ("git", {"api": None, "web": "no_access"}),
    ]


async def test_a_path_that_leads_into_the_closed_folder_is_refused_as_that_repository(
    chat: Callable[..., Any],
) -> None:
    open_chat = await chat("api", "web")
    open_chat.delete("web")
    open_chat.manager.refuses = 423

    path = {"path": "moved/index.html"}
    read = await open_chat.get("files", **path)
    # As the editor opens and saves it.
    edited = await open_chat.get("files", **path, editing="true")
    url = f"/v1/agent/jobs/{open_chat.job_id}/files"
    saved = await open_chat.client.put(url, params=path, json={"content": "x"})

    for led in (read, edited, saved):
        assert led.status_code == 403
        assert "'owner/web'" in _error(led)[1]
    closed = ["+api=owner/api", "web=owner/web"]
    assert open_chat.manager.asked == [("moved/index.html", closed)] * 3


class _PreviousHost(_Manager):
    """A host of the release before: it reads the request as that one did, without ``closed``."""

    async def files(self, asked: Asked) -> dict[str, Any]:
        path = asked.request.path
        self.asked.append((path, []))
        return {"path": path, "kind": "file", "content": f"served {path}", "writable": True}

    async def git(self, asked: Asked):
        read = [
            GitMount(repo=item["repo"], mount_path=item["mount_path"], base_sha=item["base_sha"])
            for item in json.loads(asked.request.mounts)
        ]
        self.asked.append(("git", read))
        patch = "".join(f"+++ b/{mount.mount_path}/changed\n" for mount in read)
        return {"available": True, "revision": "a" * 64, "patch": patch}


async def test_a_host_that_would_serve_a_closed_folder_is_not_asked(
    chat: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    open_chat = await chat("api", "web")
    host = _PreviousHost(["api", "web"])
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: host)
    open_chat.store.advertised_capabilities = set()

    # With every repository open such a host serves the chat as before.
    assert "web/changed" in (await open_chat.get("git")).json()["patch"]
    host.asked.clear()
    open_chat.delete("web")

    for refused in (
        await open_chat.get("files"),
        await open_chat.get("files", path="api/main.py"),
        await open_chat.get("files", path="elsewhere/index.html"),
        await open_chat.get("git"),
    ):
        assert refused.status_code == 403
        assert "'owner/web'" in _error(refused)[1]
    assert host.asked == []

    # The refusal ends once the host is updated and says so.
    open_chat.store.advertised_capabilities = {CLOSED_REPOSITORIES_CAPABILITY}
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: open_chat.manager)
    assert (await open_chat.get("files", path="api/main.py")).status_code == 200


async def test_a_retry_is_offered_while_it_may_open_a_repository(chat: Callable[..., Any]) -> None:
    open_chat = await chat("api", "web")
    open_chat.answer_502(1)
    open_chat.delete("web")

    # One is refused and the other unanswered: a retry may open that one.
    assert (await open_chat.get("files")).status_code == 503
    assert (await open_chat.get("git")).status_code == 503
    # A terminal needs both, which no retry gives it.
    terminals = await open_chat.get("terminals")
    assert terminals.status_code == 403
    assert "'owner/web'" in _error(terminals)[1]


async def test_a_path_into_one_of_two_closed_folders_may_be_retried(
    chat: Callable[..., Any],
) -> None:
    open_chat = await chat("api", "web", "docs")
    open_chat.answer_502(3)
    open_chat.delete("web")
    open_chat.manager.refuses = 423

    assert (await open_chat.get("files", path="elsewhere/a")).status_code == 503


async def test_saving_a_file_asks_for_the_repository_it_is_in(chat: Callable[..., Any]) -> None:
    open_chat = await chat("api", "web")
    open_chat.delete("web")
    files = f"/v1/agent/jobs/{open_chat.job_id}/files"

    api = await open_chat.client.put(files, params={"path": "api/a"}, json={"content": "x"})
    web = await open_chat.client.put(files, params={"path": "web/a"}, json={"content": "x"})

    assert (api.status_code, web.status_code) == (200, 403)
    assert open_chat.manager.asked == [("api/a", ["+api=owner/api", "web=owner/web"])]


async def test_what_shows_every_file_needs_every_repository(chat: Callable[..., Any]) -> None:
    open_chat = await chat("api", "web")
    open_chat.delete("web")

    for what in ("workspace/archive", "terminals"):
        refused = await open_chat.get(what)
        assert refused.status_code == 403, what
        message = _error(refused)[1]
        assert message.startswith("Terminals, the workspace download and restoring files")
        assert "'owner/web'" in message
        assert "remove it from the project 'Shop'" in message


async def test_a_project_that_lost_every_repository_is_closed(chat: Callable[..., Any]) -> None:
    open_chat = await chat("api", "web")
    open_chat.delete("api")
    open_chat.delete("web")

    assert (await open_chat.get("files")).status_code == 403
    assert (await open_chat.get("git")).status_code == 403
    assert open_chat.manager.asked == []


async def test_the_repositories_are_asked_for_at_the_same_time(
    chat: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    open_chat = await chat(*(f"repo-{at}" for at in range(10)))
    asking = most = 0

    async def slowly(request: httpx.Request) -> httpx.Response:
        nonlocal asking, most
        asking += 1
        most = max(most, asking)
        await asyncio.sleep(0.02)
        asking -= 1
        return open_chat.github.handle(request)

    open_chat.credentials._client = httpx.AsyncClient(transport=httpx.MockTransport(slowly))
    assert (await open_chat.get("files")).status_code == 200
    assert most == 5

    # The panels of the page read the workspace again at once; GitHub is not asked again.
    asked = len(open_chat.github.requests)
    assert (await open_chat.get("git")).status_code == 200
    assert len(open_chat.github.requests) == asked

    # A positive answer is kept for a moment only.
    monkeypatch.setattr(github_app, "_VERIFIED_REPOSITORY_S", 0.0)
    assert (await open_chat.get("files")).status_code == 200
    assert len(open_chat.github.requests) > asked


async def test_an_unanswered_check_closes_that_repository_alone(chat: Callable[..., Any]) -> None:
    open_chat = await chat(*(f"repo-{at}" for at in range(10)))
    real = open_chat.github._answer
    open_chat.answer_502(7)

    root = await open_chat.get("files")
    other = await open_chat.get("files", path="repo-0")
    same = await open_chat.get("files", path="repo-6")
    terminals = await open_chat.get("terminals")

    closed = {e["path"]: e["omitted_reason"] for e in root.json()["entries"] if e["omitted_reason"]}
    assert closed == {"repo-6": "access_unconfirmed"}
    assert [r.status_code for r in (other, same, terminals)] == [200, 503, 503]

    # The failure is not remembered.
    open_chat.github._answer = real
    assert (await open_chat.get("files", path="repo-6")).status_code == 200


async def test_a_rename_tells_a_projects_owner_to_change_the_project(
    chat: Callable[..., Any],
) -> None:
    open_chat = await chat("api", "web")
    open_chat.github.repositories[2].name = "owner/frontend"
    open_chat.github.redirects["owner/web"] = 2
    thread = open_chat.store.jobs[open_chat.job_id]["thread_id"]

    assert (await open_chat.get("files", path="web/index.html")).status_code == 200
    refused = await open_chat.client.post(
        f"/v1/agent/threads/{thread}/messages", json={"prompt": "go on"}
    )

    assert refused.status_code == 403
    assert "Edit the project 'Shop': replace 'owner/web' with 'owner/frontend'" in json.dumps(
        refused.json(), ensure_ascii=False
    )


async def test_a_repeated_restore_says_nothing_of_a_repository_that_was_lost_since(
    chat: Callable[..., Any],
) -> None:
    open_chat = await chat("api", "web")
    open_chat.store.jobs[open_chat.job_id]["files_point"] = POINT
    open_chat.store.file_restores = _Restores()  # type: ignore[attr-defined]

    async def restore() -> httpx.Response:
        return await open_chat.client.post(
            f"/v1/agent/jobs/{open_chat.job_id}/files/restore", json={"request_id": _REQUEST}
        )

    done = await restore()
    assert (done.status_code, (await restore()).json()) == (200, done.json())
    open_chat.delete("web")

    again = await restore()

    assert again.status_code == 403
    assert _error(again)[0] == "repo_not_allowed"
    assert "'owner/web'" in _error(again)[1]
    assert open_chat.manager.asked == [("restore", _REQUEST)]


async def test_the_list_of_restores_names_no_file_once_a_repository_was_lost(
    chat: Callable[..., Any],
) -> None:
    open_chat = await chat("api", "web")
    open_chat.store.jobs[open_chat.job_id]["files_point"] = POINT
    open_chat.store.file_restores = _Restores()  # type: ignore[attr-defined]

    async def goes() -> dict[str, Any]:
        listed = await open_chat.get("files/restores")
        assert listed.status_code == 200
        (restore,) = listed.json()["restores"]
        return restore["changes"]["goes"]

    done = await open_chat.client.post(
        f"/v1/agent/jobs/{open_chat.job_id}/files/restore", json={"request_id": _REQUEST}
    )
    named = done.json()["changes"]["goes"]
    assert named["paths"]
    assert await goes() == named
    open_chat.delete("web")

    # The page still says how many: it shows the restore's line by that.
    assert await goes() == {"count": named["count"], "paths": []}
