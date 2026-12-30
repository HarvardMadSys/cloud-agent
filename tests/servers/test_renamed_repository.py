"""A repository renamed or moved on GitHub, as the chats that started under its old name meet it."""

from __future__ import annotations

import json
from dataclasses import dataclass
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from tests.support.fake_storage import _OWNER, FakeStorage
from tests.support.host_calls import AnswersCalls, answers
from tests.support.jobs import (  # noqa: F401 - shared pytest fixtures
    _api_key_secret,
    _attach_shared_workspace,
    _build_app,
)
from tests.support.start_fences import fenced
from tests.unit.test_agent_github_app import config, keypair  # noqa: F401 - shared pytest fixtures

from cloud_agent.api.deps import get_agent_app_credentials
from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent.source_control import entitlement, github_app
from cloud_agent.source_control.entitlement import (
    RepoAccessUnavailable,
    RepoNotAllowed,
    RepoRenamed,
    require_entitled_repo,
)
from cloud_agent.source_control.github_app import (
    AppNotInstalled,
    GitHubAppCredentials,
    RepositoryMoved,
)
from cloud_agent_shared.contract.manager_files import OPEN_PATH

if TYPE_CHECKING:
    from cloud_agent.source_control.github_app import AppConfig

pytestmark = pytest.mark.asyncio

_API = "https://api.test"


@dataclass
class _Repository:
    name: str
    installation: int | None = 11
    push: bool = True


class _GitHub:
    """GitHub's repositories by id, and the old names that redirect to one.

    A name in use answers for itself; only a free one still redirects, by id, as GitHub's does.
    """

    def __init__(self, repositories: dict[int, _Repository], redirects: dict[str, int]) -> None:
        self.repositories = repositories
        self.redirects = redirects
        self.location = f"{_API}/repositories/{{id}}{{rest}}"
        self.requests: list[httpx.Request] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path.startswith("/app/installations/"):
            return httpx.Response(201, json={"token": "ghs_minted"})
        kind, _, tail = path.lstrip("/").partition("/")
        if kind == "repositories":
            identity, _, rest = tail.partition("/")
            return self._answer(int(identity), rest)
        owner, name, *more = tail.split("/", 2)
        rest = more[0] if more else ""
        named = f"{owner}/{name}"
        for identity, repository in self.repositories.items():
            if repository.name == named:
                return self._answer(identity, rest)
        if named not in self.redirects:
            return httpx.Response(404, json={"message": "Not Found"})
        location = self.location.format(id=self.redirects[named], rest=f"/{rest}" if rest else "")
        return httpx.Response(
            301,
            headers={"location": location},
            json={"message": "Moved Permanently", "url": location},
        )

    def _answer(self, identity: int, rest: str) -> httpx.Response:
        repository = self.repositories.get(identity)
        if repository is None or (rest == "installation" and repository.installation is None):
            return httpx.Response(404, json={"message": "Not Found"})
        if rest == "installation":
            return httpx.Response(200, json={"id": repository.installation})
        return httpx.Response(
            200, json={"full_name": repository.name, "permissions": {"push": repository.push}}
        )


@pytest.fixture()
def connect(config: AppConfig, monkeypatch):  # noqa: F811
    """The credentials of a user whose connection covers installation 11, at a given GitHub."""
    monkeypatch.setattr(
        entitlement,
        "user_access_token",
        AsyncMock(return_value=SimpleNamespace(value="ghu_user", ciphertext="cipher")),
    )

    def credentials(github: _GitHub) -> GitHubAppCredentials:
        client = httpx.AsyncClient(transport=httpx.MockTransport(github.handle))
        return GitHubAppCredentials(config, client=client)

    return credentials


_STORE = SimpleNamespace(list_repo_grants=AsyncMock(return_value=[{"installation_id": 11}]))


async def _require(
    credentials: GitHubAppCredentials,
    repo: str = "owner/old",
    *,
    user: str = "user_1",
    store: SimpleNamespace = _STORE,
    **env: str,
) -> None:
    await require_entitled_repo(repo, user, store=store, app_credentials=credentials, env=env)


async def test_a_renamed_repository_is_refused_by_its_old_name_with_the_new_one(connect):
    """The advice to give the App access changed nothing: the App had it all along."""
    github = _GitHub({7: _Repository("team/new")}, {"owner/old": 7})
    with pytest.raises(RepoRenamed, match="'owner/old' is now 'team/new' on GitHub"):
        await _require(connect(github))
    assert [request.url.path for request in github.requests] == [
        "/repos/owner/old/installation",
        "/repositories/7/installation",
        "/repositories/7",
    ]
    assert github.requests[-1].headers["authorization"] == "Bearer ghu_user"


async def test_the_present_name_is_kept_until_the_user_is_forgotten(connect):
    """Each request for a file of a renamed chat asked GitHub three times."""
    github = _GitHub({7: _Repository("team/new")}, {"owner/old": 7})
    credentials = connect(github)
    for repo in ("owner/old", "Owner/OLD"):
        with pytest.raises(RepoRenamed, match="'team/new'"):
            await _require(credentials, repo)
    assert len(github.requests) == 3

    github.repositories[7].push = False
    credentials.forget_user("user_1")
    with pytest.raises(RepoNotAllowed) as refused:
        await _require(credentials)
    assert not isinstance(refused.value, RepoRenamed)


async def test_the_present_name_is_kept_no_longer_than_a_permission(connect, monkeypatch):
    monkeypatch.setattr(github_app, "number_setting", lambda _name: 0.0)
    github = _GitHub({7: _Repository("team/new")}, {"owner/old": 7})
    credentials = connect(github)
    for _ in range(2):
        with pytest.raises(RepoRenamed):
            await _require(credentials)
    assert len(github.requests) == 6


async def test_a_kept_name_answers_only_its_user_installations_and_old_name(connect):
    github = _GitHub({7: _Repository("team/new")}, {"owner/old": 7, "owner/older": 7})
    credentials = connect(github)
    with pytest.raises(RepoRenamed):
        await _require(credentials)
    github.repositories[7].push = False
    others = SimpleNamespace(
        list_repo_grants=AsyncMock(return_value=[{"installation_id": 11}, {"installation_id": 12}])
    )
    for asked in ({"user": "user_2"}, {"store": others}, {"repo": "owner/older"}):
        with pytest.raises(RepoNotAllowed) as refused:
            await _require(credentials, **asked)
        assert not isinstance(refused.value, RepoRenamed)


async def test_a_refusal_behind_a_redirect_is_not_kept(connect):
    github = _GitHub({7: _Repository("team/new", push=False)}, {"owner/old": 7})
    credentials = connect(github)
    with pytest.raises(RepoNotAllowed) as refused:
        await _require(credentials)
    assert not isinstance(refused.value, RepoRenamed)
    github.repositories[7].push = True
    with pytest.raises(RepoRenamed):
        await _require(credentials)


@pytest.mark.parametrize(
    "moved",
    [
        pytest.param(_Repository("team/new", push=False), id="no push permission"),
        pytest.param(_Repository("team/new", installation=12), id="another installation"),
        pytest.param(_Repository("team/new", installation=None), id="App not installed"),
    ],
)
async def test_the_repository_behind_the_new_name_must_pass_every_check(connect, moved):
    """Refused as any repository that is not connected, without saying where it moved."""
    with pytest.raises(RepoNotAllowed, match="have not connected 'owner/old'") as refused:
        await _require(connect(_GitHub({7: moved}, {"owner/old": 7})))
    assert not isinstance(refused.value, RepoRenamed)
    assert "team/new" not in str(refused.value)


async def test_a_new_repository_under_the_old_name_is_judged_for_itself(connect):
    """GitHub stops redirecting then, and the new repository neither gives nor takes access."""
    taken = _Repository("owner/old", installation=99)
    github = _GitHub({7: _Repository("team/new"), 8: taken}, {"owner/old": 7})
    with pytest.raises(RepoNotAllowed) as refused:
        await _require(connect(github))
    assert not isinstance(refused.value, RepoRenamed)
    assert not any("/repositories/7" in request.url.path for request in github.requests)


@pytest.mark.parametrize(
    "location",
    [
        "https://elsewhere.test/repositories/7/installation",
        "https://api.test.elsewhere.test/repositories/7/installation",
        "https://api.test/repositories/7/../8/installation",
        "https://api.test/repos/team/new/installation",
        "",
    ],
)
async def test_only_a_redirect_to_a_repository_of_the_same_api_is_followed(connect, location):
    github = _GitHub({7: _Repository("team/new")}, {"owner/old": 7})
    github.location = location
    with pytest.raises(RepoNotAllowed) as refused:
        await _require(connect(github))
    assert not isinstance(refused.value, RepoRenamed)
    assert len(github.requests) == 1


async def test_a_second_redirect_is_not_followed(connect):
    github = _GitHub({7: _Repository("team/new")}, {"owner/old": 7})
    answer = github._answer
    github._answer = lambda identity, rest: (  # type: ignore[method-assign]
        httpx.Response(301, headers={"location": f"{_API}/repositories/8/installation"})
        if rest == "installation"
        else answer(identity, rest)
    )
    with pytest.raises(RepoAccessUnavailable):
        await _require(connect(github))
    assert len(github.requests) == 2


async def test_the_allowlist_and_a_minted_token_do_not_follow_a_repository_that_moved(connect):
    """The allowlist opens names to everyone, and a token's scope is a name in one account.

    Followed there, ``owner/*`` would open a repository that moved away from ``owner``, and the
    token would be for whatever the new account calls ``old``.
    """
    github = _GitHub(
        {7: _Repository("team/new"), 8: _Repository("team/old", push=False)}, {"owner/old": 7}
    )
    credentials = connect(github)
    await _require(credentials, AGENT_REPO_ALLOWLIST="owner/*")
    assert github.requests == []

    with pytest.raises(RepoRenamed):
        await _require(credentials)
    with pytest.raises(RepositoryMoved) as moved:
        await credentials.token_for("owner/old", permissions={"contents": "read"})
    # What a caller that carries on without a credential catches.
    assert isinstance(moved.value, AppNotInstalled)
    assert not any("access_tokens" in request.url.path for request in github.requests)


async def test_a_chat_s_workspace_stays_open_after_its_repository_was_renamed(
    connect,
    monkeypatch,
):
    """Its uncommitted work was out of reach until the old name existed again."""
    store = FakeStorage()
    monkeypatch.setattr(
        store.source_control,
        "list_repo_grants",
        AsyncMock(return_value=[{"installation_id": 11}]),
    )
    job = await store.conversation_commands.create_job(
        user_id=_OWNER,
        repo="owner/old",
        task_prompt="task",
        runtime="claude-code",
        model="glm-5.1",
    )
    _attach_shared_workspace(store, job["id"])
    job["state"] = "succeeded"

    class SandboxManager(AnswersCalls):
        def with_start_fence(self, count_start):
            return fenced(self, count_start)

        async def register_shared_sandbox(self, _sandbox):
            return None

        @answers(OPEN_PATH)
        async def files(self, asked):
            return {
                "path": asked.request.path,
                "kind": "directory",
                "entries": [],
                "writable": True,
                "source": "workspace",
            }

    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: SandboxManager())
    github = _GitHub({7: _Repository("team/new")}, {"owner/old": 7})
    app = _build_app(store)
    credentials = connect(github)
    app.dependency_overrides[get_agent_app_credentials] = lambda: credentials
    files = f"/v1/agent/jobs/{job['id']}/files"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        opened = await client.get(files)
        followed_up = await client.post(
            f"/v1/agent/threads/{job['thread_id']}/messages", json={"prompt": "go on"}
        )
        github.repositories[7].push = False
        credentials.forget_user(_OWNER)
        closed = await client.get(files)

    assert opened.status_code == 200, opened.text
    assert followed_up.status_code == 403
    assert "is now 'team/new' on GitHub" in json.dumps(followed_up.json())
    assert closed.status_code == 403
