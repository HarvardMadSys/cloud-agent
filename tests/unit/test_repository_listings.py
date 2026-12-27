"""A listing of a user's repositories goes on after the request that stopped waiting for it."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from cloud_agent.source_control import entitlement, repository_listings
from cloud_agent.source_control.github_app import AppConfig, GitHubAppCredentials
from cloud_agent.source_control.source_control_runtime import (
    GitHubAppProvider,
    GitLabOAuthLoad,
    SourceControlRuntime,
)

_CONFIG = AppConfig(app_id="1", private_key="unused", api_base="https://api.test")


class _GitHub:
    """GitHub, which answers a listing only once it is ``open``."""

    def __init__(self) -> None:
        self.open = asyncio.Event()
        self.status = 200
        self.names = ["owner/a"]
        self.asked = 0
        self.ended = 0

    async def respond(self, request: httpx.Request) -> httpx.Response:
        self.asked += 1
        names = list(self.names)
        try:
            await self.open.wait()
        except asyncio.CancelledError:
            self.ended += 1
            raise
        entries = [{"full_name": name, "permissions": {"push": True}} for name in names]
        return httpx.Response(self.status, json={"repositories": entries})


@pytest.fixture
async def github():
    return _GitHub()


@pytest.fixture
async def app(github, monkeypatch):
    token = SimpleNamespace(value="synthetic", ciphertext="synthetic-cipher")
    monkeypatch.setattr(entitlement, "user_access_token", AsyncMock(return_value=token))
    monkeypatch.setattr(entitlement, "forget_revoked_token", AsyncMock())
    async with httpx.AsyncClient(transport=httpx.MockTransport(github.respond)) as client:
        credentials = GitHubAppCredentials(_CONFIG, client=client)
        yield credentials
        await credentials.listings.aclose()


async def _listed(app, *, wait_s: float | None = 0.02) -> entitlement.ListedRepositories:
    store = SimpleNamespace(list_repo_grants=AsyncMock(return_value=[{"installation_id": 7}]))
    async with asyncio.timeout(10):
        return await entitlement.list_repositories(
            "user", store=store, app_credentials=app, env={}, wait_s=wait_s
        )


async def test_a_later_read_joins_the_listing_that_an_earlier_one_left(github, app):
    for _ in range(3):
        assert not (await _listed(app)).complete
    assert (github.asked, github.ended) == (1, 0)

    joined = asyncio.create_task(_listed(app, wait_s=None))
    await asyncio.sleep(0)
    github.open.set()
    assert await joined == entitlement.ListedRepositories(["owner/a"])
    assert github.asked == 1
    # Nobody has to wait for it: the next read finds what it remembered.
    assert (await _listed(app)).names == ["owner/a"]
    assert github.asked == 1


async def test_a_changed_connection_ends_the_listing_that_began_before_it(github, app):
    waiting = asyncio.create_task(_listed(app, wait_s=None))
    while not github.asked:
        await asyncio.sleep(0)

    github.names = ["owner/b"]
    app.forget_user("user")
    github.open.set()

    assert (await waiting).names == ["owner/b"]
    assert (github.asked, github.ended) == (2, 1)
    assert app.cached_user_repositories("user", (7,)) == ["owner/b"]


async def test_a_listing_that_finds_the_authorization_revoked_still_answers(github, app):
    """It forgets the user itself, which must not end it."""
    github.status = 401
    github.open.set()
    assert (await _listed(app, wait_s=None)).reconnect


async def test_a_listing_ends_at_its_bound_and_the_next_one_starts_again(github, app, monkeypatch):
    monkeypatch.setattr(repository_listings, "LISTING_BOUND_S", 0.02)
    assert not (await _listed(app, wait_s=None)).complete
    assert github.ended == 1
    github.open.set()
    assert (await _listed(app, wait_s=None)).complete


async def test_shutdown_ends_the_listings_of_every_app_configuration(github, app):
    assert not (await _listed(app)).complete
    provider = GitHubAppProvider({})
    runtime = SourceControlRuntime(github=provider, gitlab=GitLabOAuthLoad({}))
    provider._retired.add(app)
    await runtime.drain_token_rotations()
    assert github.ended == 1
