"""A listing of a user's repositories goes on after the request that stopped waiting for it."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from cloud_agent.source_control import entitlement, github_cache, repository_listings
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
        self.fails = False
        self.names = ["owner/a"]
        self.asked = 0
        self.ended = 0

    async def respond(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/user/installations":
            return httpx.Response(200, json={"installations": [{"id": 7, "account": {"id": 70}}]})
        self.asked += 1
        names = list(self.names)
        try:
            await self.open.wait()
        except asyncio.CancelledError:
            self.ended += 1
            raise
        if self.fails:
            raise httpx.ReadTimeout("synthetic")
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


async def _waiting_for_github(app, github) -> entitlement.ListedRepositories:
    """What a read answers once the minute's cache has run out and GitHub is slow."""
    github.open.clear()
    app._user_repositories.pop(("user", (7,)))
    app._user_installation_repositories.pop(("user", 7))
    return await _listed(app)


async def test_a_later_read_joins_the_listing_that_an_earlier_one_left(github, app):
    for _ in range(3):
        listed = await _listed(app)
        assert (listed.names, listed.complete, listed.reading) == ([], False, True)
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


async def test_the_last_list_is_shown_while_the_next_one_is_read(github, app):
    github.open.set()
    await _listed(app, wait_s=None)

    github.names = ["owner/a", "owner/b"]
    assert await _waiting_for_github(app, github) == entitlement.ListedRepositories(
        ["owner/a"], complete=False, reading=True
    )

    github.open.set()
    assert await _listed(app, wait_s=None) == entitlement.ListedRepositories(["owner/a", "owner/b"])


async def test_the_last_list_shortens_the_wait(github, app, monkeypatch):
    github.open.set()
    await _listed(app, wait_s=None)
    monkeypatch.setattr(entitlement, "_WAIT_WITH_LAST_S", 0.02)
    app._user_repositories.pop(("user", (7,)))
    app._user_installation_repositories.pop(("user", 7))
    github.open.clear()
    assert (await _listed(app, wait_s=60)).reading


@pytest.mark.parametrize("ended", ["changed", "refused", "without-a-token"])
async def test_a_connection_that_changed_or_ended_drops_the_last_list(
    github, app, monkeypatch, ended
):
    github.open.set()
    await _listed(app, wait_s=None)
    if ended == "changed":
        app.forget_user("user")
    else:
        app._user_repositories.pop(("user", (7,)))
        app._user_installation_repositories.pop(("user", 7))
        github.status = 401
        if ended == "without-a-token":
            monkeypatch.setattr(entitlement, "user_access_token", AsyncMock(return_value=None))
        assert (await _listed(app, wait_s=None)).reconnect
    monkeypatch.setattr(
        entitlement, "user_access_token", AsyncMock(return_value=SimpleNamespace(value="new"))
    )

    listed = await _waiting_for_github(app, github)
    assert (listed.names, listed.reading) == ([], True)


async def test_a_listing_that_failed_is_not_one_still_being_read(github, app):
    github.status = 502
    github.open.set()
    listed = await _listed(app, wait_s=None)
    assert (listed.complete, listed.reading) == (False, False)


@pytest.fixture
def clock(monkeypatch):
    """The seconds that the kept answers go by."""
    now = SimpleNamespace(seconds=1_000.0)
    monkeypatch.setattr(github_cache, "time", SimpleNamespace(monotonic=lambda: now.seconds))
    return now


@pytest.mark.parametrize("known", [[], ["owner/a"]])
@pytest.mark.parametrize("failure", ["timeout", "bad-gateway"])
async def test_a_listing_that_fails_between_two_reads_is_still_reported(
    github, app, clock, known, failure
):
    """GitHub fails after 30 s, and a page that waits for the list reads every 3 s."""
    if known:
        github.open.set()
        await _listed(app, wait_s=None)
        await _waiting_for_github(app, github)
    github.fails = failure == "timeout"
    github.status = 502
    asked = github.asked
    seen = []
    for second in range(0, 60, 3):
        clock.seconds += 3
        if second == 30:
            # Read at once as it ends, before anything else has heard of it.
            listing = app.listings._running["user"]
            github.open.set()
            while not listing.done():
                await asyncio.sleep(0)
            github.open.clear()
        listed = await _listed(app, wait_s=0.005)
        assert not listed.complete
        assert listed.names == (known if listed.reading else [])
        seen.append(listed.reading)
        await asyncio.sleep(0)
    assert seen == [True] * 10 + [False] * 10
    assert github.asked == max(asked, 1)

    # After a pause GitHub is asked again.
    clock.seconds += repository_listings.FAILED_KEPT_S
    assert (await _listed(app, wait_s=0.005)).reading


async def test_a_user_who_tries_again_does_not_wait_for_the_pause(github, app):
    github.status = 502
    github.open.set()
    await _listed(app, wait_s=None)
    github.status = 200
    assert not (await _listed(app, wait_s=None)).complete
    app.listings.retry("user")
    assert (await _listed(app, wait_s=None)).complete


async def test_a_connection_that_changed_drops_the_failure(github, app):
    github.status = 502
    github.open.set()
    await _listed(app, wait_s=None)
    github.status = 200
    app.forget_user("user")
    assert (await _listed(app, wait_s=None)).complete


async def test_a_listing_ends_at_its_bound_and_the_next_one_starts_again(github, app, monkeypatch):
    bounds = []

    def timeout(delay: float) -> asyncio.Timeout:
        bounds.append((delay, made := asyncio.timeout(delay)))
        return made

    monkeypatch.setattr(
        repository_listings, "asyncio", SimpleNamespace(**{**vars(asyncio), "timeout": timeout})
    )
    first = asyncio.create_task(_listed(app, wait_s=None))
    while not github.asked and not first.done():
        await asyncio.sleep(0)
    assert not first.done()
    [(delay, bound)] = bounds
    assert delay == repository_listings.LISTING_BOUND_S
    # The bound is reached while GitHub has still not answered.
    bound.reschedule(asyncio.get_running_loop().time())
    listed = await first
    assert (listed.complete, listed.reading) == (False, False)
    assert github.ended == 1
    github.open.set()
    app.listings.retry("user")
    assert (await _listed(app, wait_s=None)).complete


async def test_shutdown_ends_the_listings_of_every_app_configuration(github, app):
    assert not (await _listed(app)).complete
    provider = GitHubAppProvider({})
    runtime = SourceControlRuntime(github=provider, gitlab=GitLabOAuthLoad({}))
    provider._retired.add(app)
    await runtime.drain_token_rotations()
    assert github.ended == 1
