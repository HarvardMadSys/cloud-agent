"""Connecting and disconnecting GitHub or GitLab while the provider is slow to answer.

A change holds the owner's account lock, and the database connection the lock lives on, across
its provider calls. These tests use the pool the control plane opens and a provider that answers
when the test says, so what a slow provider takes from every other request shows.

The database is required (``-m dbtest``); a missing one fails, never skips.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, quote, urlparse

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI, Request
from tests.support.db import db_config

from cloud_agent.api import source_control as source_control_api
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api.deps import (
    get_agent_app_credentials,
    get_agent_gitlab_oauth,
    get_github_app_state,
    get_gitlab_load_status,
    get_storage,
)
from cloud_agent.bootstrap.lifespan import DATABASE_POOL_SIZE, create_database_pool
from cloud_agent.source_control.github_app import (
    GITHUB_API,
    AppConfig,
    GitHubAppCredentials,
)
from cloud_agent.source_control.github_user_token import user_access_token
from cloud_agent.source_control.source_control import (
    GitLabOAuthClient,
    GitLabOAuthConfig,
    SourceControlCipher,
    issue_oauth_state,
)
from cloud_agent.storage.assembly import Storage
from cloud_agent.storage.repositories.source_control import ACCOUNT_SESSIONS_PER_PROVIDER

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_USERS = [f"user-{number}" for number in range(DATABASE_POOL_SIZE)]


class _Provider:
    """GitHub or GitLab, whose first call of a change or renewal answers once ``answer`` is set."""

    def __init__(self) -> None:
        self.answer = asyncio.Event()
        #: Users whose first provider call is in flight.
        self.waiting = 0
        #: The changes that reached the provider, in order: a connect by its code.
        self.changes: list[str] = []

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith(("/access_token", "/oauth/token")):
            form = parse_qs(request.content.decode())
            await self._until_answered(form.get("code", ["renewal"])[0])
            tokens = {"access_token": "access", "refresh_token": "refresh", "expires_in": 7200}
            return httpx.Response(200, json=tokens)
        if path.endswith(("/grant", "/oauth/revoke")):
            await self._until_answered("disconnect")
            return httpx.Response(204)
        if path.endswith("/user"):
            return httpx.Response(200, json={"id": 1, "login": "octocat", "username": "octocat"})
        if path.endswith("/user/installations"):
            return httpx.Response(200, json={"total_count": 0, "installations": []})
        assert path.endswith("/projects"), path
        return httpx.Response(200, json=[])

    async def _until_answered(self, change: str) -> None:
        self.changes.append(change)
        self.waiting += 1
        try:
            await self.answer.wait()
        finally:
            self.waiting -= 1

    async def reached(self, calls: int) -> None:
        """Return once ``calls`` changes wait for the provider."""
        async with asyncio.timeout(30):
            while self.waiting < calls:
                await asyncio.sleep(0.01)


class _Service:
    """The integration routes over the control plane's own pool, as several users see them."""

    def __init__(self, pool: Any) -> None:
        self.pool = pool
        self.storage = Storage(pool)
        self.providers = {"github": _Provider(), "gitlab": _Provider()}
        self.cipher = SourceControlCipher("test-source-control-key")
        self.github = GitHubAppCredentials(
            AppConfig(app_id="1", private_key="k", client_id="client", client_secret="secret"),
            client=httpx.AsyncClient(transport=httpx.MockTransport(self.providers["github"])),
        )
        self.github._cipher = self.cipher
        self.gitlab = GitLabOAuthClient(
            GitLabOAuthConfig("client", "secret", "https://example.com/callback"),
            cipher=self.cipher,
            transport=httpx.MockTransport(self.providers["gitlab"]),
        )
        app = FastAPI()
        app.include_router(source_control_api.router)

        def owner(request: Request) -> dict[str, str]:
            return {"user_id": request.headers["X-User"]}

        app.dependency_overrides.update(
            {
                require_agent_owner: owner,
                get_storage: lambda: self.storage,
                get_github_app_state: lambda: SimpleNamespace(
                    credentials=self.github, load_status="ready"
                ),
                get_agent_app_credentials: lambda: self.github,
                get_agent_gitlab_oauth: lambda: self.gitlab,
                get_gitlab_load_status: lambda: "ready",
            }
        )
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )

    async def prepare(self, change: str, user_id: str, *, code: str = "code") -> dict[str, Any]:
        """The request that makes ``change`` for this user, once what it needs is stored."""
        store = self.storage.source_control
        provider, action = change.split("-")
        path = f"/v1/agent/integrations/{provider}"
        request: dict[str, Any] = {"headers": {"X-User": user_id}}
        if action == "connect":
            if provider == "github":
                state = await issue_oauth_state(store, user_id=user_id, provider="github")
            else:
                url = await self.gitlab.authorization_url(store, user_id=user_id)
                state = parse_qs(urlparse(url).query)["state"][0]
            body = {"code": code, "state": state}
            return {**request, "method": "POST", "url": f"{path}/connect", "json": body}
        token = self.cipher.encrypt("access")
        if provider == "github":
            await store.connect_github_account(
                user_id=user_id,
                github_user_id=1,
                login="octocat",
                installations=[],
                connected_to=GITHUB_API,
                access_token_ciphertext=token,
            )
            return {**request, "method": "DELETE", "url": path}
        connection_id = await store.upsert_gitlab_connection(
            user_id=user_id,
            external_user_id=1,
            username="octocat",
            display_name=None,
            web_url=None,
            access_token_ciphertext=token,
            refresh_token_ciphertext=token,
            expires_at=datetime.now(UTC) + timedelta(hours=2),
        )
        return {**request, "method": "DELETE", "url": f"{path}/connections/{connection_id}"}

    async def connect_with_a_due_token(self, provider: str, user_id: str) -> None:
        """Store a connection whose token must be renewed before it is used."""
        store = self.storage.source_control
        token, soon = self.cipher.encrypt("old"), datetime.now(UTC) + timedelta(minutes=2)
        if provider == "github":
            await store.connect_github_account(
                user_id=user_id,
                github_user_id=1,
                login="octocat",
                installations=[],
                connected_to=GITHUB_API,
                access_token_ciphertext=token,
                access_expires_at=soon,
                refresh_token_ciphertext=token,
                refresh_expires_at=datetime.now(UTC) + timedelta(days=1),
            )
            return
        await store.upsert_gitlab_connection(
            user_id=user_id,
            external_user_id=1,
            username="octocat",
            display_name=None,
            web_url=None,
            access_token_ciphertext=token,
            refresh_token_ciphertext=token,
            expires_at=soon,
        )

    async def live_token(self, provider: str, user_id: str) -> str:
        """The user's token as the relay or a listing gets it, renewed if it is due."""
        store = self.storage.source_control
        if provider == "github":
            token = await user_access_token(user_id, store=store, app_credentials=self.github)
            assert token is not None
            return token.value
        connection = await store.get_gitlab_connection(user_id=user_id)
        assert connection is not None
        return await self.gitlab.access_token_for_connection(store, connection)

    async def serves_everyone_else(self) -> None:
        """Another user's request, a host's heartbeat or the readiness check gets a connection."""
        async with asyncio.timeout(1):
            await self.storage.conversation_queries.get_job("someone-elses-job")

    async def every_connection_is_free(self) -> None:
        """Take the whole pool at once: nothing kept a connection."""
        async with asyncio.timeout(1), contextlib.AsyncExitStack() as taken:
            for _ in range(DATABASE_POOL_SIZE):
                await taken.enter_async_context(self.pool.acquire())


@pytest_asyncio.fixture
async def service(pool) -> AsyncIterator[_Service]:
    del pool  # the emptied database; the routes get a pool made as the control plane makes it
    where = {key: quote(str(value), safe="") for key, value in db_config().items()}
    created = await create_database_pool(
        "postgresql://{user}:{password}@{host}:{port}/{database}".format(**where)
    )
    service = _Service(created)
    try:
        yield service
    finally:
        for provider in service.providers.values():
            provider.answer.set()
        await service.client.aclose()
        created.terminate()


@pytest_asyncio.fixture
async def running() -> AsyncIterator[list[asyncio.Task[httpx.Response]]]:
    """The requests a test starts; any it leaves are cancelled."""
    tasks: list[asyncio.Task[httpx.Response]] = []
    yield tasks
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


async def _settle() -> None:
    """Time for every started request to go as far as it can while the provider is silent."""
    await asyncio.sleep(0.5)


@pytest.mark.parametrize(
    "change", ["github-connect", "github-disconnect", "gitlab-connect", "gitlab-disconnect"]
)
async def test_ten_users_changing_connections_leave_the_pool_to_everyone_else(
    service: _Service, running: list[asyncio.Task[httpx.Response]], change: str
) -> None:
    provider = service.providers[change.split("-")[0]]
    requests = [await service.prepare(change, user_id) for user_id in _USERS]
    running += [asyncio.create_task(service.client.request(**request)) for request in requests]
    await provider.reached(ACCOUNT_SESSIONS_PER_PROVIDER)
    await _settle()

    assert provider.waiting == ACCOUNT_SESSIONS_PER_PROVIDER
    await service.serves_everyone_else()

    # Each of them gets its turn once the provider answers.
    provider.answer.set()
    async with asyncio.timeout(10):
        answers = await asyncio.gather(*running)
    assert [answer.status_code for answer in answers] == [200] * len(_USERS)
    await service.every_connection_is_free()


@pytest.mark.parametrize(("silent", "other"), [("gitlab", "github"), ("github", "gitlab")])
async def test_a_silent_provider_leaves_the_others_tokens_renewable(
    service: _Service, running: list[asyncio.Task[httpx.Response]], silent: str, other: str
) -> None:
    """What an agent pushes with is renewed whatever the provider it does not use is doing."""
    await service.connect_with_a_due_token(other, "someone-else")
    requests = [await service.prepare(f"{silent}-disconnect", user_id) for user_id in _USERS]
    running += [asyncio.create_task(service.client.request(**request)) for request in requests]
    await service.providers[silent].reached(ACCOUNT_SESSIONS_PER_PROVIDER)
    await _settle()

    service.providers[other].answer.set()
    async with asyncio.timeout(2):
        assert await service.live_token(other, "someone-else") == "access"
    assert service.providers[other].changes == ["renewal"]


async def test_one_user_repeating_a_disconnect_uses_one_connection(
    service: _Service, running: list[asyncio.Task[httpx.Response]]
) -> None:
    provider = service.providers["github"]
    repeated = await service.prepare("github-disconnect", "user-0")
    other = await service.prepare("github-disconnect", "user-1")
    running += [asyncio.create_task(service.client.request(**repeated)) for _ in _USERS]
    await provider.reached(1)
    await _settle()

    assert provider.waiting == 1
    await service.serves_everyone_else()
    # The requests that wait for the first take no turn from another user's.
    running.append(asyncio.create_task(service.client.request(**other)))
    await provider.reached(2)

    provider.answer.set()
    async with asyncio.timeout(10):
        answers = await asyncio.gather(*running)
    assert {answer.status_code for answer in answers} == {200}


async def test_one_users_changes_are_made_in_the_order_they_came(
    service: _Service, running: list[asyncio.Task[httpx.Response]]
) -> None:
    """A disconnect that waited must not undo a connect begun after it."""
    provider = service.providers["github"]
    order = ["disconnect", "first", "disconnect", "second", "disconnect", "third"]
    requests = [
        await service.prepare("github-disconnect", "user-0")
        if change == "disconnect"
        else await service.prepare("github-connect", "user-0", code=change)
        for change in order
    ]
    for request in requests:
        running.append(asyncio.create_task(service.client.request(**request)))
        await asyncio.sleep(0.05)
    assert provider.changes == order[:1]

    provider.answer.set()
    async with asyncio.timeout(10):
        answers = await asyncio.gather(*running)
    assert [answer.status_code for answer in answers] == [200] * len(order)
    assert provider.changes == order
    account = await service.storage.source_control.get_github_account(user_id="user-0")
    assert account is not None and account["access_token_ciphertext"] is not None


async def test_a_change_whose_turn_does_not_come_says_so_and_changes_nothing(
    service: _Service, running: list[asyncio.Task[httpx.Response]], monkeypatch
) -> None:
    provider = service.providers["github"]
    # The owner's own change ahead of these, and other users' with every place there is.
    ahead = [await service.prepare("github-disconnect", user_id) for user_id in _USERS[:2]]
    late = {
        user_id: [
            await service.prepare("github-connect", user_id),
            await service.prepare("github-disconnect", user_id),
        ]
        for user_id in ("user-0", "user-2")
    }
    running += [asyncio.create_task(service.client.request(**request)) for request in ahead]
    await provider.reached(ACCOUNT_SESSIONS_PER_PROVIDER)

    monkeypatch.setattr(source_control_api, "_TURN_WAIT_S", 0.3)
    in_progress = "Earlier connection changes are still in progress. Nothing was changed. "
    for connect, disconnect in late.values():
        async with asyncio.timeout(5):
            refused = await service.client.request(**connect)
        # Its one-time state is used, so sending the same request again cannot help.
        assert (refused.status_code, refused.headers.get("Retry-After")) == (503, None)
        assert refused.json()["detail"]["error"] == {
            "type": "source_control_busy",
            "message": in_progress + "Start connecting again in a minute.",
        }
        async with asyncio.timeout(5):
            refused = await service.client.request(**disconnect)
        assert (refused.status_code, refused.headers.get("Retry-After")) == (503, "60")
        assert refused.json()["detail"]["error"] == {
            "type": "source_control_busy",
            "message": in_progress + "Try again in a minute.",
        }
    assert provider.changes == ["disconnect"] * len(ahead), "a late change reached the provider"
    account = await service.storage.source_control.get_github_account(user_id="user-2")
    assert account is not None and account["access_token_ciphertext"] is not None


async def test_a_disconnect_does_not_wait_for_the_other_providers_listing(
    service: _Service, running: list[asyncio.Task[httpx.Response]], monkeypatch
) -> None:
    """Its answer lists GitLab projects, and the token for that waits for a place at GitLab."""
    monkeypatch.setattr(source_control_api, "_LISTING_WAIT_S", 0.3)
    disconnect = await service.prepare("github-disconnect", "user-0")
    await service.connect_with_a_due_token("gitlab", "user-0")
    for user_id in _USERS[1:3]:
        request = await service.prepare("gitlab-disconnect", user_id)
        running.append(asyncio.create_task(service.client.request(**request)))
    await service.providers["gitlab"].reached(ACCOUNT_SESSIONS_PER_PROVIDER)

    service.providers["github"].answer.set()
    async with asyncio.timeout(5):
        answer = await service.client.request(**disconnect)
    assert answer.status_code == 200, answer.text
    github, gitlab = answer.json()["providers"]
    assert github["connected"] is False
    assert gitlab["connected"] is True
    assert gitlab["error"] == "GitLab repositories are temporarily unavailable."

    # The renewal it left behind finishes on its own.
    service.providers["gitlab"].answer.set()
    async with asyncio.timeout(5):
        assert await service.live_token("gitlab", "user-0") == "access"
    assert service.providers["gitlab"].changes.count("renewal") == 1


async def test_a_client_that_leaves_while_it_waits_leaves_nothing_behind(
    service: _Service, running: list[asyncio.Task[httpx.Response]]
) -> None:
    requests = [await service.prepare("gitlab-disconnect", user_id) for user_id in _USERS]
    running += [asyncio.create_task(service.client.request(**request)) for request in requests]
    running += [asyncio.create_task(service.client.request(**request)) for request in requests]
    provider = service.providers["gitlab"]
    await provider.reached(ACCOUNT_SESSIONS_PER_PROVIDER)
    await _settle()

    # Those waiting for their turn and those waiting for the provider alike.
    for task in running:
        task.cancel()
    async with asyncio.timeout(5):
        await asyncio.gather(*running, return_exceptions=True)

    await service.every_connection_is_free()
    provider.answer.set()
    again = await service.prepare("gitlab-connect", "user-0")
    async with asyncio.timeout(5):
        answer = await service.client.request(**again)
    assert answer.status_code == 200, json.dumps(answer.json())
