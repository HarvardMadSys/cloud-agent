"""What a sandbox that stalls can hold of the GitHub relay, and what a wait may outlive."""

from __future__ import annotations

import asyncio
import gzip
import json
import logging
import socket
import tracemalloc
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

import httpx
import pytest
import uvicorn
from tests.servers.test_github_relay import (
    _OID,
    _app,
    _basic,
    _GitHub,
    _logged,
    _pkt,
    _placeholder,
    _send,
    _Store,
)

from cloud_agent.relays import bodies, live_turn
from cloud_agent.relays.github import relay as github_relay
from cloud_agent.relays.github.limits import GitHubLimits
from cloud_agent.source_control.github_user_token import LiveUserToken

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

pytestmark = pytest.mark.asyncio

_PUSH = _pkt(f"{_OID} {'b' * 40} refs/heads/dev\0report-status\n") + b"0000"
#: A request with no placeholder, which shares its places with every sandbox, and a checked push.
_STREAMED = pytest.mark.parametrize(
    ("url", "head", "own"),
    [
        ("https://github.com/another/page", b"a", False),
        ("https://github.com/owner/repo.git/git-receive-pack", _PUSH, True),
    ],
    ids=["unattributed", "push"],
)


@pytest.fixture(autouse=True)
def _secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "github-relay-test-secret")
    monkeypatch.setattr(github_relay, "_token_accepted", {})


async def _streamed(
    url: str, content: AsyncIterator[bytes], *, own: bool, **kwargs: Any
) -> tuple[httpx.Response, GitHubLimits, _GitHub]:
    github, limits = _GitHub(), GitHubLimits()
    async with asyncio.timeout(10):
        response = await _send(
            _Store(),
            github,
            "POST",
            url,
            auth=_basic(_placeholder()) if own else None,
            content=content,
            limits=limits,
            **kwargs,
        )
    return response, limits, github


@_STREAMED
async def test_a_streamed_body_that_stops_arriving_gives_its_place_back(
    monkeypatch, url, head, own
):
    monkeypatch.setattr(bodies, "STREAMED_BODY_IDLE_S", 0.05)

    async def stalled():
        yield head
        await asyncio.Event().wait()

    response, limits, _ = await _streamed(url, stalled(), own=own)
    assert response.status_code == 408
    assert limits.in_flight == 0


@_STREAMED
async def test_a_streamed_body_that_drips_is_waited_for_only_so_long(monkeypatch, url, head, own):
    monkeypatch.setattr(bodies, "STREAMED_BODY_WAIT_S", 0.2)

    async def dripping():
        yield head
        while True:
            await asyncio.sleep(0.03)
            yield b"P"

    response, limits, _ = await _streamed(url, dripping(), own=own)
    assert response.status_code == 408
    assert limits.in_flight == 0


@_STREAMED
async def test_a_slow_body_goes_on_whole_and_githubs_pace_never_counts(monkeypatch, url, head, own):
    """The sender pauses for less than it may, and GitHub takes each chunk for longer than that."""
    monkeypatch.setattr(bodies, "STREAMED_BODY_IDLE_S", 0.2)
    monkeypatch.setattr(bodies, "STREAMED_BODY_WAIT_S", 0.5)
    taken: list[bytes] = []

    async def slowly():
        yield head
        for _ in range(4):
            await asyncio.sleep(0.03)
            yield b"P"

    async def slow_github(request: httpx.Request) -> httpx.Response:
        async for chunk in request.stream:
            await asyncio.sleep(0.3)
            taken.append(chunk)
        return httpx.Response(200, stream=httpx.ByteStream(b"ok"))

    response, limits, _ = await _streamed(
        url,
        slowly(),
        own=own,
        upstream=github_relay.relay_client(httpx.MockTransport(slow_github)),
    )
    assert response.status_code == 200
    assert b"".join(taken) == head + b"PPPP"
    assert limits.in_flight == 0


@asynccontextmanager
async def _served(answer: AsyncIterator[bytes], limits: GitHubLimits) -> AsyncIterator[int]:
    """The relay on a port of its own, with GitHub answering ``answer``."""

    async def handle(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=answer)

    app = _app(_Store(), github_relay.relay_client(httpx.MockTransport(handle)), limits)
    server = uvicorn.Server(uvicorn.Config(app, port=0, log_level="critical", lifespan="off"))
    serving = asyncio.create_task(server.serve())
    try:
        while not server.started:
            assert not serving.done()
            await asyncio.sleep(0.01)
        yield server.servers[0].sockets[0].getsockname()[1]
    finally:
        server.should_exit = server.force_exit = True
        await serving


async def _asked(
    port: int, *, buffer: int = 8192
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    """A request for a public page, from a client that keeps little of the answer unread."""
    client = socket.socket()
    client.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, buffer)
    client.setblocking(False)
    await asyncio.get_running_loop().sock_connect(client, ("127.0.0.1", port))
    reader, writer = await asyncio.open_connection(sock=client, limit=buffer)
    writer.write(b"GET /another/page HTTP/1.1\r\nHost: github.com\r\nConnection: close\r\n\r\n")
    return reader, writer


async def test_an_answer_nobody_reads_gives_its_place_back(monkeypatch):
    monkeypatch.setattr(github_relay, "UNREAD_ANSWER_S", 0.3)
    limits, sent = GitHubLimits(), asyncio.Event()

    async def endless():
        while True:
            sent.set()
            yield b"x" * 65536

    async with _served(endless(), limits) as port:
        _reader, writer = await _asked(port)
        try:
            async with asyncio.timeout(10):
                await sent.wait()
                assert limits.in_flight == 1
                while limits.in_flight:
                    await asyncio.sleep(0.01)
        finally:
            writer.transport.abort()


async def test_an_answer_read_slowly_arrives_whole(monkeypatch):
    """One large chunk too: it is handed on in pieces, so its reader is seen to read."""
    monkeypatch.setattr(github_relay, "UNREAD_ANSWER_S", 1.0)
    size = 16 * 1024 * 1024

    async def once():
        yield b"x" * size

    async with _served(once(), GitHubLimits()) as port:
        reader, writer = await _asked(port, buffer=1 << 18)
        started, read = asyncio.get_running_loop().time(), 0
        async with asyncio.timeout(60):
            while chunk := await reader.read(65536):
                read += chunk.count(b"x")
                await asyncio.sleep(0.005)
        assert read >= size
        assert asyncio.get_running_loop().time() - started > github_relay.UNREAD_ANSWER_S
        writer.close()


async def test_githubs_silence_does_not_cut_its_answer(monkeypatch):
    monkeypatch.setattr(github_relay, "UNREAD_ANSWER_S", 0.05)

    async def pausing():
        yield b"first "
        await asyncio.sleep(0.3)
        yield b"second"

    async with _served(pausing(), GitHubLimits()) as port, httpx.AsyncClient() as client:
        answer = await client.get(
            f"http://127.0.0.1:{port}/another/page", headers={"Host": "github.com"}
        )
    assert answer.text == "first second"


@pytest.mark.parametrize("stopped", [False, True], ids=["running", "stopped"])
async def test_a_write_waits_for_the_owners_token_only_while_its_turn_runs(monkeypatch, stopped):
    """A renewal can take seconds, and Stop may come meanwhile."""
    monkeypatch.setattr(live_turn, "TURN_FRESH_S", 0.01)
    store, github = _Store(), _GitHub()

    async def renewed(*_args: Any, **_kwargs: Any) -> LiveUserToken:
        async def no_turn(**_residency: Any) -> None:
            return None

        if stopped:
            monkeypatch.setattr(store.github_relay, "resolve_github_caller", no_turn)
        await asyncio.sleep(0.05)
        return LiveUserToken("ghu_renewed", "ciphertext")

    monkeypatch.setattr(github_relay, "user_access_token", renewed)
    response = await _send(
        store,
        github,
        "POST",
        "https://api.github.com/repos/owner/repo/issues/1/comments",
        auth=f"token {_placeholder()}",
        json={"body": "x"},
    )
    assert response.status_code == (401 if stopped else 200)
    assert len(github.requests) == (0 if stopped else 1)


async def _create_answered(
    stream: httpx.AsyncByteStream, headers: dict[str, str], limits: GitHubLimits, store: _Store
) -> httpx.Response:
    """What a sandbox that creates a pull request is told when GitHub answers ``stream``."""

    def handle(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(201, headers=headers, stream=stream)

    async with github_relay.relay_client(httpx.MockTransport(handle)) as upstream:
        return await _send(
            store,
            _GitHub(),
            "POST",
            "https://api.github.com/repos/owner/repo/pulls",
            auth=f"token {_placeholder()}",
            json={"title": "Fix", "head": "fix", "base": "dev"},
            upstream=upstream,
            limits=limits,
        )


async def test_only_so_much_of_the_answer_about_a_new_pull_request_is_read(caplog):
    """All of it was read, 100 MiB here, and held until the sandbox had it."""
    read = 0

    class Long(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            nonlocal read
            for _ in range(100):
                read += 1 << 20
                yield b" " * (1 << 20)

    limits, store = GitHubLimits(), _Store()
    response = await _create_answered(Long(), {}, limits, store)
    assert read <= 4 << 20
    assert response.status_code == 502
    assert "too large" in response.json()["message"]
    assert "may have been carried out" in response.json()["message"]
    assert store.recorded == []
    [logged] = _logged(caplog.records, "agent_github_relay_pull_request_unread")
    assert logged.levelno == logging.WARNING and "too large" in logged.reason
    assert limits.in_flight == 0


async def test_an_answer_about_a_new_pull_request_is_never_decompressed(caplog):
    """The relay asks for it plain, so that what it counts is what it holds."""
    answer = httpx.ByteStream(gzip.compress(b" " * (64 << 20)))
    limits, store = GitHubLimits(), _Store()
    tracemalloc.start()
    try:
        response = await _create_answered(answer, {"content-encoding": "gzip"}, limits, store)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 8 << 20
    assert response.status_code == 502
    assert "may have been carried out" in response.json()["message"]
    [logged] = _logged(caplog.records, "agent_github_relay_pull_request_unread")
    assert logged.levelno == logging.WARNING and logged.reason == "broke off"
    assert limits.in_flight == 0


async def test_an_answer_about_git_lfs_objects_is_never_decompressed(caplog):
    """A few hundred KB of gzip took hundreds of MiB before the limit refused it."""
    asked: list[str] = []
    answer = httpx.ByteStream(gzip.compress(b" " * (64 << 20)))

    def handle(request: httpx.Request) -> httpx.Response:
        asked.append(request.headers["accept-encoding"])
        return httpx.Response(200, headers={"content-encoding": "gzip"}, stream=answer)

    limits = GitHubLimits()
    async with github_relay.relay_client(httpx.MockTransport(handle)) as upstream:
        tracemalloc.start()
        try:
            response = await _send(
                _Store(),
                _GitHub(),
                "POST",
                "https://github.com/owner/repo.git/info/lfs/objects/batch",
                auth=_basic(_placeholder()),
                json={"operation": "download", "objects": []},
                upstream=upstream,
                limits=limits,
            )
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
    assert peak < 8 << 20
    assert asked == ["identity"]
    assert response.status_code == 502
    [logged] = _logged(caplog.records, "agent_github_relay_lfs_answer_unread")
    assert logged.levelno == logging.WARNING and logged.reason == "broke off"
    assert limits.in_flight == 0


@pytest.mark.parametrize(
    ("url", "body"),
    [
        (
            "https://github.com/owner/repo.git/info/lfs/objects/batch",
            {"operation": "download", "objects": []},
        ),
        (
            "https://api.github.com/repos/owner/repo/pulls",
            {"title": "Fix", "head": "fix", "base": "dev"},
        ),
    ],
    ids=["lfs", "pull-request"],
)
@pytest.mark.parametrize("status", [401, 307, 429])
async def test_an_error_that_comes_back_compressed_still_says_what_it_is(url, body, status):
    """Its body is not read, and its status and headers hold without it."""

    def handle(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status,
            headers={"content-encoding": "gzip", "retry-after": "7"},
            stream=httpx.ByteStream(gzip.compress(b'{"message": "GitHub"}')),
        )

    limits, store = GitHubLimits(), _Store()
    async with github_relay.relay_client(httpx.MockTransport(handle)) as upstream:
        response = await _send(
            store,
            _GitHub(),
            "POST",
            url,
            auth=_basic(_placeholder()),
            json=body,
            upstream=upstream,
            limits=limits,
        )
    assert "content-encoding" not in response.headers
    # A dead token is forgotten, so that the owner reconnects.
    assert store.cleared == (["user_1"] if status == 401 else [])
    if "lfs" in url and status != 429:
        assert response.status_code == 403
        said = "was renamed or moved" if status == 307 else "must reconnect GitHub"
        assert said in response.json()["message"]
    else:
        assert (response.status_code, response.content) == (status, b"")
        assert response.headers["retry-after"] == "7"
    assert limits.in_flight == 0


async def test_the_answer_about_a_pull_request_with_a_long_description_is_passed_on():
    """GitHub takes 65,536 characters, each up to six bytes of the answer."""
    created = {
        "number": 42,
        "html_url": "https://github.com/owner/repo/pull/42",
        "body": "\x01" * 65_536,
    }
    limits, store = GitHubLimits(), _Store()
    answer = httpx.ByteStream(json.dumps(created).encode())
    response = await _create_answered(answer, {}, limits, store)
    assert response.status_code == 201 and response.json() == created
    assert [row["number"] for row in store.recorded] == [42]
    assert limits.in_flight == 0
