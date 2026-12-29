"""The GitHub relay listener: nothing but the relay, the App's credentials and its own client."""

from __future__ import annotations

import asyncio
import contextlib
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import uvicorn
import yaml
from tests.support.held_upstream import HeldUpstream
from tests.support.services import started_kind, use_services

from cloud_agent import app as app_module
from cloud_agent.relays.github import relay as github_relay
from cloud_agent.relays.github.records import (
    CANCEL_WAIT_S,
    LAST_TRY_S,
    CreatedPullRequest,
    PullRequestRecords,
)
from cloud_agent.settings import SETTINGS_BY_KEY

_COMPOSE = Path(__file__).resolve().parents[2] / "deploy/control-plane/docker-compose.yml"


@pytest.mark.asyncio
async def test_the_listener_loads_source_control_without_owning_background_work(monkeypatch):
    seen: list[dict] = []

    @contextlib.asynccontextmanager
    async def recording(app, **kwargs):
        seen.append(kwargs)
        use_services(app, started_kind(**kwargs))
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
        use_services(app, started_kind(**kwargs))
        yield

    build = github_relay.relay_client
    monkeypatch.setattr(app_module, "lifespan", nothing)
    monkeypatch.setattr(github_relay, "relay_client", lambda: build(httpx.MockTransport(github)))
    relay = app_module.create_github_relay_app()
    async with (
        relay.router.lifespan_context(relay),
        httpx.AsyncClient(transport=httpx.MockTransport(shared)) as pool,
    ):
        use_services(relay, http=pool)
        own = relay.state.services.upstream
        transport = httpx.ASGITransport(app=relay)
        async with httpx.AsyncClient(transport=transport, base_url="https://api.github.com") as git:
            assert (await git.get("/repos/owner/repo")).status_code == 200
        assert not own.is_closed
    assert reached == ["https://api.github.com/repos/owner/repo"]
    assert own.is_closed, "the relay's client outlived the listener"


_CREATED = CreatedPullRequest(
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


@pytest.fixture
def holding(monkeypatch):
    """A listener whose first write of a pull request fails, and what happened to it, in order."""
    done: list[str] = []

    @contextlib.asynccontextmanager
    async def database(app, **kwargs):
        use_services(app, started_kind(**kwargs))
        yield
        done.append("database closed")

    class Relay:
        async def record_pull_request(self, **row):
            if not done:
                done.append("write failed")
                raise OSError("the database is away")
            done.append("recorded")

    records = PullRequestRecords(delays=(3600.0,), answer_wait_s=0.01)
    monkeypatch.setattr(app_module, "lifespan", database)
    monkeypatch.setattr(github_relay, "_RECORDS", records)

    async def create() -> None:
        await records.record(SimpleNamespace(github_relay=Relay()), _CREATED)

    return SimpleNamespace(create=create, done=done)


@pytest.mark.asyncio
async def test_a_stopping_listener_records_what_it_still_holds_while_its_database_is_open(holding):
    relay = app_module.create_github_relay_app()
    async with relay.router.lifespan_context(relay):
        await holding.create()
        assert holding.done == ["write failed"]
    assert holding.done == ["write failed", "recorded", "database closed"]


def _service() -> dict[str, Any]:
    return yaml.safe_load(_COMPOSE.read_text())["services"]["github-relay"]


def _graceful_shutdown_s() -> int:
    """How long the deployed listener waits for open requests before it stops."""
    command = _service()["command"]
    return int(command[command.index("--timeout-graceful-shutdown") + 1])


@pytest.mark.asyncio
async def test_a_clone_that_goes_on_does_not_keep_a_stopping_listener_from_recording(
    monkeypatch, holding
):
    """uvicorn waits for open requests before the lifespan ends, without end unless it is told."""

    class Pack(httpx.AsyncByteStream):
        async def __aiter__(self):
            while True:
                yield b"pack"
                await asyncio.sleep(0.01)

    async def github(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=Pack())

    build = github_relay.relay_client
    monkeypatch.setattr(github_relay, "relay_client", lambda: build(httpx.MockTransport(github)))
    server = uvicorn.Server(
        uvicorn.Config(
            app_module.create_github_relay_app(),
            host="127.0.0.1",
            port=0,
            log_config=None,
            # The deployed listener's, but not its whole length.
            timeout_graceful_shutdown=min(_graceful_shutdown_s(), 1),
        )
    )
    serving = asyncio.create_task(server.serve())
    async with asyncio.timeout(20), httpx.AsyncClient(trust_env=False) as git:
        while not server.started:
            await asyncio.sleep(0.01)
        port = server.servers[0].sockets[0].getsockname()[1]
        url = f"http://127.0.0.1:{port}/owner/repo.git/info/refs?service=git-upload-pack"
        async with git.stream("GET", url, headers={"host": "github.com"}) as clone:
            pack = clone.aiter_raw()
            assert (await anext(pack)).startswith(b"pack")
            await holding.create()
            server.should_exit = True
            # Cut, and seen as broken off: git does not take half a clone for a whole one.
            with pytest.raises(httpx.RemoteProtocolError):
                async for _ in pack:
                    pass
        await serving
    assert holding.done == ["write failed", "recorded", "database closed"]


def test_docker_gives_a_stopping_listener_the_time_its_shutdown_may_take():
    grace = re.fullmatch(r"(\d+)m", _service()["stop_grace_period"])
    assert grace is not None
    renewal = max(
        SETTINGS_BY_KEY[f"{provider}_request_timeout_s"].default
        for provider in ("github", "gitlab")
    )
    needed = _graceful_shutdown_s() + LAST_TRY_S + CANCEL_WAIT_S + renewal
    # Ten seconds are left for the rest of the teardown.
    assert int(grace[1]) * 60 >= needed + 10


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


@pytest.mark.asyncio
@pytest.mark.parametrize("proxied", [False, True])
async def test_a_request_reuses_its_connection_beside_many_held_clones(monkeypatch, proxied):
    """More answers streaming than idle connections kept: each request dialled again.

    A proxy the environment names has a pool of its own.
    """
    for name in ("http_proxy", "https_proxy", "all_proxy", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.upper(), raising=False)
    async with HeldUpstream() as upstream:
        address = f"127.0.0.1:{upstream.port}"
        if proxied:
            monkeypatch.setenv("http_proxy", f"http://{address}")
            monkeypatch.setenv("no_proxy", "exempt.test")
        host = "github.test" if proxied else address
        async with github_relay.relay_client() as client:
            url = f"http://{host}/owner/repo.git/git-upload-pack"
            assert await upstream.dialled_while_holding(client, url, held=25, calls=10) == 1
