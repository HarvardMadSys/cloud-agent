"""The GitHub relay listener: nothing but the relay, the App's credentials and its own client."""

from __future__ import annotations

import contextlib
from types import SimpleNamespace

import httpx
import pytest
from tests.support.held_upstream import HeldUpstream

from cloud_agent import app as app_module
from cloud_agent.api import github_relay
from cloud_agent.api._github_relay_records import CreatedPullRequest, PullRequestRecords


@pytest.mark.asyncio
async def test_the_listener_loads_source_control_without_owning_background_work(monkeypatch):
    seen: list[dict] = []

    @contextlib.asynccontextmanager
    async def recording(app, **kwargs):
        seen.append(kwargs)
        yield

    monkeypatch.setattr(app_module, "lifespan", recording)
    relay = app_module.create_github_relay_app()
    async with relay.router.lifespan_context(relay):
        pass

    # Without source control an owner's token could not be renewed, and every
    # request about the conversation's repository would fail.
    assert seen == [{"background": False, "source_control": True}]
    # Every path is the relay's, which answers only for GitHub's two names.
    from httpx import ASGITransport, AsyncClient

    async with AsyncClient(transport=ASGITransport(app=relay), base_url="http://other") as client:
        for path in ("/docs", "/openapi.json", "/healthz", "/v1/agent/jobs"):
            assert (await client.get(path)).status_code == 421, path


@pytest.mark.asyncio
async def test_the_listener_forwards_with_its_own_client_and_closes_it(monkeypatch):
    """Not the process's shared pool, which is lent to calls made at a bounded rate."""
    reached: list[str] = []

    async def github(request: httpx.Request) -> httpx.Response:
        reached.append(str(request.url))
        # A stream, as from the network: the relay streams it back unread.
        return httpx.Response(200, stream=httpx.ByteStream(b"{}"))

    async def shared(request: httpx.Request) -> httpx.Response:
        raise AssertionError("the relay borrowed the process's shared pool")

    @contextlib.asynccontextmanager
    async def nothing(app, **kwargs):
        yield

    build = github_relay.relay_client
    monkeypatch.setattr(app_module, "lifespan", nothing)
    monkeypatch.setattr(github_relay, "relay_client", lambda: build(httpx.MockTransport(github)))
    relay = app_module.create_github_relay_app()
    async with (
        relay.router.lifespan_context(relay),
        httpx.AsyncClient(transport=httpx.MockTransport(shared)) as pool,
    ):
        relay.state.http = pool
        own = relay.state.github_relay_http
        transport = httpx.ASGITransport(app=relay)
        async with httpx.AsyncClient(transport=transport, base_url="https://api.github.com") as git:
            assert (await git.get("/repos/owner/repo")).status_code == 200
        assert not own.is_closed
    assert reached == ["https://api.github.com/repos/owner/repo"]
    assert own.is_closed, "the relay's client outlived the listener"


@pytest.mark.asyncio
async def test_a_stopping_listener_records_what_it_still_holds_while_its_database_is_open(
    monkeypatch,
):
    done: list[str] = []

    @contextlib.asynccontextmanager
    async def database(app, **kwargs):
        yield
        done.append("database closed")

    class Relay:
        async def record_pull_request(self, **row):
            if not done:
                done.append("write failed")
                raise OSError("the database is away")
            done.append("recorded")

    created = CreatedPullRequest(
        thread_id="athr_1",
        job_id="ajob_1",
        user_id="user_1",
        repo="owner/repo",
        number=42,
        url="https://github.com/owner/repo/pull/42",
        head_ref="fix",
        base_ref="dev",
        draft=False,
    )
    monkeypatch.setattr(app_module, "lifespan", database)
    monkeypatch.setattr(
        github_relay, "_RECORDS", PullRequestRecords(delays=(3600.0,), answer_wait_s=0.01)
    )
    relay = app_module.create_github_relay_app()
    async with relay.router.lifespan_context(relay):
        await github_relay.get_records().record(SimpleNamespace(github_relay=Relay()), created)
        assert done == ["write failed"]
    assert done == ["write failed", "recorded", "database closed"]


@pytest.mark.asyncio
async def test_the_relay_holds_every_running_turn_s_clone_open_at_once(monkeypatch):
    """httpx's default pool opened 100 connections."""
    for name in ("http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.upper(), raising=False)
    async with HeldUpstream() as github, github_relay.relay_client() as client:
        url = f"http://127.0.0.1:{github.port}/owner/repo.git/git-upload-pack"
        assert await github.hold(client, url, 150) == {"served": 150}
        # Of the 150 whose requests ended it keeps twenty: keeping all of them
        # made the next 150 take seconds to dispatch (``_UPSTREAM_LIMITS``).
        assert await github.open_connections(at_most=20) == 20
