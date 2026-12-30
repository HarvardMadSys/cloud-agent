"""Connections are reused across calls, and released when the process ends.

Every one of these paths used to build an `httpx.AsyncClient` per call, so a
request paid a TCP connect — and a TLS handshake, where the peer is behind TLS
— before it did anything. On the interactive paths that is not occasional:
admission runs on every owner route including terminal input, repository
entitlement runs on every file read, and both were reconnecting each time.

A claim about pooling that only a human reads is a claim nothing checks, which
is why these are tests and not a comment.
"""

from __future__ import annotations

import asyncio
import json
import re
from contextlib import AsyncExitStack
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import asyncpg
import httpx
import pytest
from fastapi import FastAPI
from tests.support.host_calls import terminal
from tests.support.owners import use_session_secret
from tests.support.session_requests import REGISTERED
from tests.support.storage import partial_storage

from cloud_agent.app import lifespan
from cloud_agent.application.workspace.chat_workspace import registered_host
from cloud_agent.domain.sandbox_group import TerminalControlRoute
from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent.source_control.github_app import AppConfig, GitHubAppCredentials
from cloud_agent_shared.contract.call import NoFields
from cloud_agent_shared.contract.manager_files import OPEN_PATH, WorkspacePathRequest
from cloud_agent_shared.contract.manager_sessions import STOP_TURN, SharedStopTurnRequest
from cloud_agent_shared.contract.manager_terminals import CLOSE_TERMINAL

if TYPE_CHECKING:
    from collections.abc import Awaitable

    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient

_KEY = "-----BEGIN RSA PRIVATE KEY-----\nnot-a-real-key\n-----END RSA PRIVATE KEY-----"


def _credentials(**kwargs) -> GitHubAppCredentials:
    return GitHubAppCredentials(AppConfig(app_id="1", private_key=_KEY), **kwargs)


async def test_the_lifespan_owns_its_pools(monkeypatch) -> None:
    """The shared HTTP pool opens and closes with the application and keeps no cookies;
    every database session the service opens leaves PostgreSQL's JIT compiler off.

    One owner's answer must not set a cookie that rides on the next owner's
    request: the pool carries the deployment's credentials, and each per-call
    client it replaced had a jar of its own.

    The planner prices a correlated subquery once per outer row, so a statement
    that reads a few hundred indexed rows can be estimated far past
    ``jit_above_cost``. At a thousand hosts the admin host list then spent
    1.9 s compiling a statement that ran in 85 ms, and every reaper pass spent
    170 ms compiling a host-removal check that ran in under one.
    """
    use_session_secret(monkeypatch)
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "pool-test-source-control-key")
    monkeypatch.setenv("AGENT_DATABASE_URL", "postgresql://test-only")
    create_pool = AsyncMock(return_value=AsyncMock())
    monkeypatch.setattr(asyncpg, "create_pool", create_pool)
    # This test's pool is a socket-ownership sentinel, not a settings database.
    # Initialization/import semantics have separate repository-backed tests.
    monkeypatch.setattr("cloud_agent.settings.initialize_settings", AsyncMock())
    app = FastAPI()
    url = "https://api.github.example/repos"

    async with lifespan(app, background=False):
        shared = app.state.services.http
        assert not shared.is_closed
        # What the client does with every answer it receives.
        shared.cookies.extract_cookies(
            httpx.Response(
                200,
                headers={"set-cookie": "session=owner-a; Path=/"},
                request=httpx.Request("POST", url),
            )
        )
        follow_up = shared.build_request("POST", url)

    assert shared.is_closed, "the pool outlived the application that owned it"
    assert not shared.cookies
    assert "cookie" not in follow_up.headers
    settings = create_pool.await_args.kwargs.get("server_settings") or {}
    assert settings.get("jit") == "off", f"the pool opens sessions with {settings or 'defaults'}"


async def test_the_github_app_keeps_one_client_for_its_lifetime() -> None:
    """Entitlement resolves through this object on every workspace request."""
    credentials = _credentials()

    async with credentials._http() as first:
        pass
    async with credentials._http() as second:
        pass

    assert first is second
    assert not first.is_closed

    await credentials.aclose()
    assert first.is_closed


async def test_a_borrowed_github_client_survives_aclose() -> None:
    """A client passed in belongs to the caller; closing it is not ours to do."""
    borrowed = httpx.AsyncClient()
    credentials = _credentials(client=borrowed)

    async with credentials._http() as client:
        assert client is borrowed

    await credentials.aclose()
    assert not borrowed.is_closed
    await borrowed.aclose()


@pytest.fixture
async def sandbox_manager_pools(monkeypatch):
    """Sandbox Manager pools are process state; hand each test a clean, closed-after set."""
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "a-signing-key-only-this-test-uses")
    await sandbox_manager_routing.close_sandbox_manager_clients()
    yield
    await sandbox_manager_routing.close_sandbox_manager_clients()


def _row(host: str, url: str) -> dict[str, str]:
    """The two fields of a host row this path reads."""
    return {"host": host, "sandbox_manager_url": url}


async def test_one_pool_per_enrolled_host(sandbox_manager_pools) -> None:
    """A client is built per request, so the pool cannot live on the client."""
    first = sandbox_manager_routing._client_for(_row("host-a", "http://a:9000"))
    second = sandbox_manager_routing._client_for(_row("host-a", "http://a:9000"))
    other = sandbox_manager_routing._client_for(_row("host-b", "http://b:9000"))

    assert first is not second, "these are still built per request"
    assert set(sandbox_manager_routing._POOLS) == {"host-a", "host-b"}
    assert first._client is sandbox_manager_routing._POOLS["host-a"][1]
    assert second._client is first._client
    assert other._client is not first._client


async def test_a_host_that_moves_replaces_and_closes_its_pool(sandbox_manager_pools) -> None:
    """Keyed by host, not by address — a heartbeat overwrites the address.

    `host_pool.py` upserts `sandbox_manager_url = EXCLUDED.sandbox_manager_url`, so a rebuilt
    machine reports a new one. Keyed by URL, the old pool would sit in the
    dictionary holding sockets until the process ended, and with
    `AGENT_SANDBOX_MANAGER_URL_ALLOWED_HOSTS` unset the key would be a value the far
    side chooses.
    """
    sandbox_manager_routing._client_for(_row("host-a", "http://old:9000"))
    stale = sandbox_manager_routing._POOLS["host-a"][1]

    sandbox_manager_routing._client_for(_row("host-a", "http://new:9000"))

    # The close is scheduled rather than awaited, so that the factory on the
    # request path can stay synchronous. It still has to actually happen.
    assert sandbox_manager_routing._RETIRING, "the replaced pool was dropped, not retired"
    await asyncio.gather(*sandbox_manager_routing._RETIRING)
    assert stale.is_closed, "the pool for the old address was left open"
    assert not sandbox_manager_routing._RETIRING, "a finished close must not be held forever"
    assert list(sandbox_manager_routing._POOLS) == ["host-a"], "one host, one entry"
    assert sandbox_manager_routing._POOLS["host-a"][0] == "http://new:9000"


async def test_closing_the_pools_lets_the_next_request_open_a_new_one(
    sandbox_manager_pools,
) -> None:
    """Shutdown must release them, and must not leave a closed one behind."""
    before = sandbox_manager_routing._client_for(_row("host-a", "http://a:9000"))._client

    await sandbox_manager_routing.close_sandbox_manager_clients()
    assert before.is_closed
    assert not sandbox_manager_routing._POOLS

    after = sandbox_manager_routing._client_for(_row("host-a", "http://a:9000"))._client
    assert after is not before
    assert not after.is_closed


async def test_a_row_with_no_host_identity_gets_no_client(sandbox_manager_pools) -> None:
    """No host to derive a credential for, or to key a pool by."""
    client = sandbox_manager_routing._client_for({"sandbox_manager_url": "http://a:9000"})

    assert client is None
    assert not sandbox_manager_routing._POOLS


async def test_a_host_with_no_sandbox_manager_url_still_gets_no_client(
    sandbox_manager_pools,
) -> None:
    """Pooling must not turn an unreachable host row into a reachable one."""
    assert sandbox_manager_routing._client_for(_row("host-a", "")) is None
    assert sandbox_manager_routing._client_for({}) is None
    assert not sandbox_manager_routing._POOLS


async def test_a_stored_metadata_address_gets_no_client(sandbox_manager_pools, monkeypatch) -> None:
    """A row written before the refusal existed is refused when it is used.

    The address is checked where the token is about to be lent, so a sandbox
    manager URL already stored as the metadata service never receives the
    pool's credential, with or without an allowlist.
    """
    monkeypatch.delenv(sandbox_manager_routing.ENV_SANDBOX_MANAGER_HOSTS, raising=False)

    assert sandbox_manager_routing._client_for(_row("host-a", "http://169.254.169.254:80")) is None
    assert not sandbox_manager_routing._POOLS


async def test_removed_hosts_release_pool_and_probe_entries(sandbox_manager_pools) -> None:
    pools = []
    for index in range(3):
        name = f"host-{index}"
        client = sandbox_manager_routing._client_for(_row(name, "http://manager:9000"))
        pools.append(client._client)
        sandbox_manager_routing._PROBE_CACHE[name] = (float("inf"), "http://manager:9000")

    sandbox_manager_routing.retire_sandbox_manager_hosts(f"host-{index}" for index in range(3))
    await asyncio.gather(*sandbox_manager_routing._RETIRING)

    assert not sandbox_manager_routing._POOLS
    assert not sandbox_manager_routing._PROBE_CACHE
    assert not sandbox_manager_routing._POOL_LEASES
    assert all(pool.is_closed for pool in pools)


async def test_retirement_drains_a_borrower_and_reregistration_gets_a_new_pool(
    sandbox_manager_pools,
) -> None:
    row = _row("host-a", "http://manager:9000")
    old = sandbox_manager_routing._client_for(row)
    async with old._http(3) as borrowed:
        sandbox_manager_routing.retire_sandbox_manager_hosts(["host-a"])
        await asyncio.sleep(0)
        assert not borrowed.is_closed
        replacement = sandbox_manager_routing._client_for(row)
        assert replacement._client is not borrowed
        with pytest.raises(sandbox_manager_routing.SandboxManagerError, match="retired"):
            async with old._http(3):
                pytest.fail("a retired pool accepted another borrower")

    await asyncio.gather(*sandbox_manager_routing._RETIRING)
    assert borrowed.is_closed
    assert not replacement._client.is_closed


async def test_idle_sweep_expires_missed_removals_but_keeps_active_requests(
    sandbox_manager_pools,
    monkeypatch,
) -> None:
    idle = sandbox_manager_routing._client_for(_row("idle", "http://idle:9000"))
    active = sandbox_manager_routing._client_for(_row("active", "http://active:9000"))
    now = sandbox_manager_routing.time.monotonic()
    sandbox_manager_routing._PROBE_CACHE["orphan"] = (now + 60, "http://gone:9000")
    async with active._http(3):
        monkeypatch.setattr(sandbox_manager_routing.time, "monotonic", lambda: now + 601)
        sandbox_manager_routing.sweep_sandbox_manager_clients()
        await asyncio.gather(*sandbox_manager_routing._RETIRING)
        assert idle._client.is_closed
        assert not active._client.is_closed
        assert set(sandbox_manager_routing._POOLS) == {"active"}
        assert not sandbox_manager_routing._PROBE_CACHE


_FOLDER = {"path": "", "kind": "directory", "entries": []}
#: What the manager below answers to other requests than those for a folder.
_SAID: dict[bytes, dict[str, Any]] = {
    b"/terminals/": terminal(),
    b"/register": REGISTERED,
    b"/stop-turn": {"interrupted": True},
}


def _folder(client: SandboxManagerClient, chat: str) -> Awaitable[Any]:
    """The listing of a chat's workspace, which takes one of its places."""
    asked = WorkspacePathRequest(path="")
    return client.send(OPEN_PATH, asked, workspace_id=chat)


class _SilentManager:
    """A sandbox manager on a loopback port. Requests to ``route`` end only once ``answer`` is set."""

    def __init__(self, route: bytes) -> None:
        self.route = route
        self.answer = asyncio.Event()
        #: Requests to ``route`` open now.
        self.open = 0

    async def serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while True:
                head = await reader.readuntil(b"\r\n\r\n")
                length = re.search(rb"content-length: (\d+)", head, re.IGNORECASE)
                await reader.readexactly(int(length[1]) if length else 0)
                if self.route in head.split(b"\r\n", 1)[0]:
                    self.open += 1
                    await self.answer.wait()
                    self.open -= 1
                answer = next(
                    (said for route, said in _SAID.items() if route in head.split(b"\r\n", 1)[0]),
                    _FOLDER,
                )
                body = json.dumps(answer).encode()
                writer.write(b"HTTP/1.1 200 OK\r\ncontent-length: %d\r\n\r\n" % len(body))
                writer.write(body)
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            return
        finally:
            writer.close()

    async def opened(self, number: int) -> None:
        async with asyncio.timeout(10):
            while self.open < number:
                await asyncio.sleep(0.01)


async def test_a_chats_waiting_reads_leave_connections_for_every_other_call(
    sandbox_manager_pools,
) -> None:
    """A chat's sandbox decides how long its reads take, and a pool has a hundred connections."""
    manager = _SilentManager(b"/files")
    async with await asyncio.start_server(manager.serve, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        client = sandbox_manager_routing._client_for(_row("host-a", f"http://127.0.0.1:{port}"))
        count_start = AsyncMock(return_value=27)
        reads = [
            asyncio.create_task(_folder(client.with_start_fence(count_start), "athr_one"))
            for _ in range(120)
        ]
        try:
            await manager.opened(8)
            await client.health()
            stop = SharedStopTurnRequest(owner="attempt:2")
            await client.send(STOP_TURN, stop, thread_id="athr_two")
            await client.send(
                CLOSE_TERMINAL, NoFields(), workspace_id="athr_one", terminal_id="term_a"
            )
            reads.append(asyncio.create_task(_folder(client, "athr_two")))
            await manager.opened(9)
            assert manager.open == 9, "one chat took more connections than its places"
            # The manager never hears of a read that gives up while it waits here.
            assert count_start.await_count == 8, "a read that was not sent counted a start"
            # A read that its owner no longer waits for gives its place back.
            for read in reads:
                read.cancel()
            await asyncio.gather(*reads, return_exceptions=True)
            manager.answer.set()
            assert (await _folder(client, "athr_one")).model_dump(exclude_unset=True) == _FOLDER
        finally:
            manager.answer.set()
            for read in reads:
                read.cancel()
            await sandbox_manager_routing.close_sandbox_manager_clients()


async def test_owners_requests_wait_for_a_place_only_as_long_as_they_may(
    sandbox_manager_pools,
) -> None:
    client = sandbox_manager_routing._client_for(_row("host-a", "http://manager:9000"))
    lease = sandbox_manager_routing._POOL_LEASES[client._client]
    async with AsyncExitStack() as held:
        for chat in range(8):
            for _ in range(8):
                await held.enter_async_context(lease.borrow(f"athr_{chat}", 10))
        for places in ("athr_0", "athr_new"):
            with pytest.raises(httpx.PoolTimeout):
                async with lease.borrow(places, 0.01):
                    pytest.fail("more requests than places")
        async with lease.borrow():
            assert lease.active == 65
    async with lease.borrow("athr_0", 10):
        assert lease.active == 1
    assert lease.active == 0


async def test_a_retired_pool_keeps_no_request_waiting_for_a_place(sandbox_manager_pools) -> None:
    client = sandbox_manager_routing._client_for(_row("host-a", "http://manager:9000"))
    lease = sandbox_manager_routing._POOL_LEASES[client._client]

    async def borrow(timeout: float) -> None:
        async with lease.borrow("athr_one", timeout):
            pytest.fail("a retired pool accepted another borrower")

    async with AsyncExitStack() as held:
        for _ in range(8):
            await held.enter_async_context(lease.borrow("athr_one", 10))
        waiting = asyncio.create_task(borrow(10))
        await asyncio.sleep(0)
        sandbox_manager_routing.retire_sandbox_manager_hosts(["host-a"])
        with pytest.raises(sandbox_manager_routing.SandboxManagerError, match="retired"):
            await borrow(0.01)
    with pytest.raises(sandbox_manager_routing.SandboxManagerError, match="retired"):
        await waiting


def _chat(number: int, host: dict[str, str]) -> tuple[Any, Any]:
    """The storage and the job of a chat on ``host``, as a workspace request reads them."""
    thread_id = f"athr_{number}"
    route = TerminalControlRoute(
        thread_id=thread_id,
        workspace_ready=True,
        terminal_resume_pending=False,
        group_state="running",
        host_revoked=False,
        host=host,
    )
    sandbox = {
        "sandbox_id": f"asbx_{number}",
        "state": "running",
        "host": host["host"],
        "generation": 1,
        "origin_thread_id": thread_id,
        "runtime_id": "claude-code",
        "resident_slot_capacity": 8,
        "memory_limit": "4g",
        "cpu_limit": "2",
        "disk_limit_mib": 16384,
        "stop_timeout_seconds": 10,
        "group_members": [{"thread_id": thread_id}],
    }
    store = SimpleNamespace(
        sandbox=SimpleNamespace(terminal_control_route=AsyncMock(return_value=route))
    )
    return store, {"id": f"ajob_{number}", "user_id": "owner", "thread_sandbox": sandbox}


async def test_registrations_of_many_chats_leave_connections_for_every_other_call(
    sandbox_manager_pools,
) -> None:
    """The server holds one while the chat's sandbox starts or stops, as many may at once."""
    manager = _SilentManager(b"/register")
    async with await asyncio.start_server(manager.serve, "127.0.0.1", 0) as server:
        url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        host = _row("host-a", url)
        client = sandbox_manager_routing._client_for(host)
        requests = [
            asyncio.create_task(registered_host(*_chat(chat, host)))
            for chat in range(26)
            for _ in range(4)
        ]
        try:
            await manager.opened(16)
            await client.health()
            stop = SharedStopTurnRequest(owner="attempt:2")
            await client.send(STOP_TURN, stop, thread_id="athr_0")
            assert manager.open == 16, "one server's registrations took more than their places"
            # Another server has places of its own.
            elsewhere = _chat(26, _row("host-b", url))
            requests.append(asyncio.create_task(registered_host(*elsewhere)))
            await manager.opened(17)
            manager.answer.set()
            assert all(await asyncio.gather(*requests))
        finally:
            manager.answer.set()
            for request in requests:
                request.cancel()
            await sandbox_manager_routing.close_sandbox_manager_clients()


@pytest.mark.parametrize(
    "outcome, retired", [("ok", True), ("draining", False), ("moving_out", False)]
)
async def test_host_removal_retires_only_after_completion(monkeypatch, outcome, retired) -> None:
    from types import SimpleNamespace
    from unittest.mock import Mock

    from cloud_agent.application.compute.host_commands import HostCommands

    retirement = Mock()
    monkeypatch.setattr(
        "cloud_agent.application.compute.host_commands.retire_sandbox_manager_hosts", retirement
    )
    await HostCommands(
        partial_storage(host_pool=SimpleNamespace(remove_host=AsyncMock(return_value=outcome)))
    ).remove(host="host-a")
    assert retirement.call_args_list == ([((["host-a"],), {})] if retired else [])


@pytest.mark.parametrize(
    "outcome, retired",
    [
        ("deleted", True),
        ("active", False),
        ("retained_groups_present", False),
    ],
)
async def test_host_forget_retires_only_after_deletion(monkeypatch, outcome, retired) -> None:
    from types import SimpleNamespace
    from unittest.mock import Mock

    from cloud_agent.application.compute.host_commands import HostCommandError, HostCommands

    retirement = Mock()
    monkeypatch.setattr(
        "cloud_agent.application.compute.host_commands.retire_sandbox_manager_hosts", retirement
    )
    command = HostCommands(
        partial_storage(
            host_pool=SimpleNamespace(forget_runner_host=AsyncMock(return_value=outcome))
        )
    )
    if outcome == "deleted":
        await command.forget("host-a")
    else:
        with pytest.raises(HostCommandError):
            await command.forget("host-a")
    assert retirement.call_args_list == ([((["host-a"],), {})] if retired else [])


async def test_reaper_retires_completed_host_removals(monkeypatch) -> None:
    from types import SimpleNamespace
    from unittest.mock import Mock

    from cloud_agent.workers.attempts import _reap_offline_hosts

    retirement = Mock()
    sweep = Mock()
    monkeypatch.setattr(sandbox_manager_routing, "retire_sandbox_manager_hosts", retirement)
    monkeypatch.setattr(sandbox_manager_routing, "sweep_sandbox_manager_clients", sweep)
    await _reap_offline_hosts(
        partial_storage(
            host_pool=SimpleNamespace(
                reap_offline_hosts=AsyncMock(return_value=[]),
                finish_host_removals=AsyncMock(return_value=["gone"]),
            )
        ),
        Mock(),
    )
    retirement.assert_called_once_with(["gone"])
    sweep.assert_called_once_with()
