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
from cloud_agent.source_control import token_renewal
from cloud_agent.source_control.github_app import AppConfig, GitHubAppCredentials
from cloud_agent.source_control.source_control import (
    GitLabOAuthClient,
    GitLabOAuthConfig,
    SourceControlCipher,
    issue_oauth_state,
)
from cloud_agent.storage.assembly import Storage
from cloud_agent.storage.repositories.source_control import ACCOUNT_SESSIONS_AT_ONCE

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_USERS = [f"user-{number}" for number in range(DATABASE_POOL_SIZE)]


class _Provider:
    """GitHub and GitLab, whose first call of a change answers once ``answer`` is set."""

    def __init__(self) -> None:
        self.answer = asyncio.Event()
        #: Changes whose first provider call is in flight, and the most there ever were.
        self.waiting = 0
        self.most_waiting = 0

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith(("/access_token", "/grant", "/oauth/token", "/oauth/revoke")):
            await self._until_answered()
        if path.endswith(("/access_token", "/oauth/token")):
            tokens = {"access_token": "access", "refresh_token": "refresh", "expires_in": 7200}
            return httpx.Response(200, json=tokens)
        if path.endswith("/user"):
            return httpx.Response(200, json={"id": 1, "login": "octocat", "username": "octocat"})
        if path.endswith("/user/installations"):
            return httpx.Response(200, json={"total_count": 0, "installations": []})
        if path.endswith("/projects"):
            return httpx.Response(200, json=[])
        assert path.endswith(("/grant", "/oauth/revoke")), path
        return httpx.Response(204)

    async def _until_answered(self) -> None:
        self.waiting += 1
        self.most_waiting = max(self.most_waiting, self.waiting)
        try:
            await self.answer.wait()
        finally:
            self.waiting -= 1

    async def reached(self, calls: int) -> None:
        """Return once ``calls`` changes wait for the provider."""
        async with asyncio.timeout(5):
            while self.waiting < calls:
                await asyncio.sleep(0.01)


class _Service:
    """The integration routes over the control plane's own pool, as several users see them."""

    def __init__(self, pool: Any, provider: _Provider) -> None:
        self.pool = pool
        self.storage = Storage(pool)
        self.provider = provider
        self.cipher = SourceControlCipher("test-source-control-key")
        self.github = GitHubAppCredentials(
            AppConfig(app_id="1", private_key="k", client_id="client", client_secret="secret"),
            client=httpx.AsyncClient(transport=httpx.MockTransport(provider)),
        )
        self.github._cipher = self.cipher
        self.gitlab = GitLabOAuthClient(
            GitLabOAuthConfig("client", "secret", "https://example.com/callback"),
            cipher=self.cipher,
            transport=httpx.MockTransport(provider),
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

    async def prepare(self, change: str, user_id: str) -> dict[str, Any]:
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
            body = {"code": "code", "state": state}
            return {**request, "method": "POST", "url": f"{path}/connect", "json": body}
        token = self.cipher.encrypt("access")
        if provider == "github":
            await store.connect_github_account(
                user_id=user_id,
                github_user_id=1,
                login="octocat",
                installations=[],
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
    service = _Service(created, _Provider())
    try:
        yield service
    finally:
        service.provider.answer.set()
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
    requests = [await service.prepare(change, user_id) for user_id in _USERS]
    running += [asyncio.create_task(service.client.request(**request)) for request in requests]
    await service.provider.reached(ACCOUNT_SESSIONS_AT_ONCE)
    await _settle()

    assert service.provider.waiting == ACCOUNT_SESSIONS_AT_ONCE
    await service.serves_everyone_else()

    # Each of them gets its turn once the provider answers.
    service.provider.answer.set()
    async with asyncio.timeout(10):
        answers = await asyncio.gather(*running)
    assert [answer.status_code for answer in answers] == [200] * len(_USERS)
    await service.every_connection_is_free()


async def test_one_user_repeating_a_disconnect_uses_one_connection(
    service: _Service, running: list[asyncio.Task[httpx.Response]]
) -> None:
    repeated = await service.prepare("github-disconnect", "user-0")
    other = await service.prepare("github-disconnect", "user-1")
    running += [asyncio.create_task(service.client.request(**repeated)) for _ in _USERS]
    await service.provider.reached(1)
    await _settle()

    assert service.provider.waiting == 1
    await service.serves_everyone_else()
    # The requests that wait for the first take no turn from another user's.
    running.append(asyncio.create_task(service.client.request(**other)))
    await service.provider.reached(2)

    service.provider.answer.set()
    async with asyncio.timeout(10):
        answers = await asyncio.gather(*running)
    assert {answer.status_code for answer in answers} == {200}


async def test_a_change_whose_turn_does_not_come_says_so_and_changes_nothing(
    service: _Service, running: list[asyncio.Task[httpx.Response]], monkeypatch
) -> None:
    disconnect = await service.prepare("github-disconnect", "user-0")
    connect = await service.prepare("github-connect", "user-0")
    running.append(asyncio.create_task(service.client.request(**disconnect)))
    await service.provider.reached(1)

    # Each look at the clock is a minute after the one before.
    minutes = iter(range(0, 6000, 60))
    monkeypatch.setattr(token_renewal, "_clock", lambda: float(next(minutes)))
    for late in (connect, disconnect):
        async with asyncio.timeout(5):
            answer = await service.client.request(**late)
        assert answer.status_code == 503
        assert answer.headers["Retry-After"] == "60"
        assert answer.json()["detail"]["error"] == {
            "type": "source_control_busy",
            "message": (
                "Earlier connection changes are still in progress. Nothing was changed. "
                "Try again in a minute."
            ),
        }
    assert service.provider.most_waiting == 1, "a late change reached the provider"


async def test_a_client_that_leaves_while_it_waits_leaves_nothing_behind(
    service: _Service, running: list[asyncio.Task[httpx.Response]]
) -> None:
    requests = [await service.prepare("gitlab-disconnect", user_id) for user_id in _USERS]
    running += [asyncio.create_task(service.client.request(**request)) for request in requests]
    running += [asyncio.create_task(service.client.request(**request)) for request in requests]
    await service.provider.reached(ACCOUNT_SESSIONS_AT_ONCE)
    await _settle()

    # Those waiting for their turn and those waiting for the provider alike.
    for task in running:
        task.cancel()
    async with asyncio.timeout(5):
        await asyncio.gather(*running, return_exceptions=True)

    await service.every_connection_is_free()
    service.provider.answer.set()
    again = await service.prepare("gitlab-connect", "user-0")
    async with asyncio.timeout(5):
        answer = await service.client.request(**again)
    assert answer.status_code == 200, json.dumps(answer.json())
