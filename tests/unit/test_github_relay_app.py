"""The GitHub relay listener: nothing but the relay, the App's credentials and its own client."""

from __future__ import annotations

import contextlib
from pathlib import Path

import httpx
import pytest
import yaml
from tests.support.held_upstream import HeldUpstream

from cloud_agent import app as app_module
from cloud_agent.api import github_relay

COMPOSE = Path(__file__).resolve().parents[2] / "deploy/control-plane/docker-compose.yml"


def test_the_listener_parses_requests_with_httptools_or_does_not_start():
    """uvicorn's ``--http auto`` falls back to h11, without a word, when httptools is missing.

    h11 leaves a raw ``#`` in a request's path, where the relay's decision
    reads it as part of a name. The relay refuses such a path under either
    parser; pinned, a missing httptools stops the listener at start instead.
    """
    command = yaml.safe_load(COMPOSE.read_text())["services"]["github-relay"]["command"]
    assert command[:2] == ["uvicorn", "cloud_agent.app:create_github_relay_app"]
    assert command[command.index("--http") + 1] == "httptools"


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
    """Not the process's shared pool, which is lent to calls made at a bounded rate.

    A clone or a push holds its connection for as long as it runs, and this
    listener carries every running turn's git and gh.
    """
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
async def test_the_relay_holds_every_running_turn_s_clone_open_at_once(monkeypatch):
    """httpx's default pool opened 100 connections.

    The 101st clone, fetch or push at once waited out the pool timeout and was
    answered 502. The client reads proxies from the environment, as the shared
    pool did; this upstream is on loopback.
    """
    for name in ("http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.upper(), raising=False)
    async with HeldUpstream() as github, github_relay.relay_client() as client:
        url = f"http://127.0.0.1:{github.port}/owner/repo.git/git-upload-pack"
        assert await github.hold(client, url, 150) == {"served": 150}
        # Of the 150 whose requests ended it keeps twenty: keeping all of them
        # made the next 150 take seconds to dispatch (``_UPSTREAM_LIMITS``).
        assert await github.open_connections(at_most=20) == 20
