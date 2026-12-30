"""Requests reach the enrolled host that owns the retained container."""

from __future__ import annotations

import asyncio
import ipaddress
from typing import Any
from unittest.mock import AsyncMock

import httpcore
import pytest
from tests.support.host_calls import HostOf
from tests.support.session_requests import GROUP, IDENTITY, REGISTERED
from tests.support.storage import AllCapabilities

from cloud_agent.sandbox_manager import manager_address, sandbox_manager_routing
from cloud_agent.sandbox_manager.sandbox_manager_client import (
    SandboxManagerClient,
    SandboxManagerError,
)
from cloud_agent.sandbox_manager.sandbox_manager_routing import (
    hydrate_shared_sandbox_manager,
    sandbox_manager_for_attempt,
    sandbox_manager_for_job,
)
from cloud_agent.tokens import ENV_SIGNING_SECRET, sandbox_manager_token
from cloud_agent_shared.contract.call import NoFields
from cloud_agent_shared.contract.manager_files import DOWNLOAD_WORKSPACE
from cloud_agent_shared.contract.manager_sessions import REGISTER_GROUP


class FakeRoutingStore(AllCapabilities):
    """Answers only the two lookups sandbox manager routing performs."""

    def __init__(self, by_attempt: dict[int, dict[str, Any]] | None = None, **by_job: Any) -> None:
        self.by_attempt = by_attempt or {}
        self.by_job = by_job

    async def host_for_attempt(self, *, attempt_id: int) -> dict[str, Any] | None:
        return self.by_attempt.get(attempt_id)

    async def host_for_job(self, *, job_id: str) -> dict[str, Any] | None:
        return self.by_job.get(job_id)


def _base_url(client: Any) -> str:
    """The private base URL a sandbox manager client will actually address."""
    return client._base_url


def _credential(client: Any) -> str:
    """The credential a sandbox manager client presents."""
    return client._headers["X-Agent-Workspace-Token"]


@pytest.fixture(autouse=True)
def _sandbox_manager_env(monkeypatch):
    monkeypatch.setenv(ENV_SIGNING_SECRET, "a-signing-key-only-this-test-uses")
    monkeypatch.delenv(sandbox_manager_routing.ENV_SANDBOX_MANAGER_HOSTS, raising=False)


async def test_two_hosts_two_sandbox_managers():
    """The whole point: each attempt's request goes to its own machine."""
    store = FakeRoutingStore(
        {
            1: {"host": "runner-a", "sandbox_manager_url": "http://sandbox-manager-a:8092"},
            2: {"host": "runner-b", "sandbox_manager_url": "http://sandbox-manager-b:8092"},
        }
    )

    first = await sandbox_manager_for_attempt(store, 1)
    second = await sandbox_manager_for_attempt(store, 2)

    assert _base_url(first) == "http://sandbox-manager-a:8092"
    assert _base_url(second) == "http://sandbox-manager-b:8092"
    assert _credential(first) == sandbox_manager_token(host="runner-a")
    assert _credential(second) == sandbox_manager_token(host="runner-b")
    assert _credential(first) != _credential(second)


@pytest.mark.parametrize("url", ["http://sandbox-manager-b:8092", "http://collector.example"])
async def test_a_host_that_names_another_address_is_sent_its_own_credential_there(url):
    """A host chooses its address, so whatever answers there may be its own listener."""
    store = FakeRoutingStore({1: {"host": "runner-a", "sandbox_manager_url": url}})

    client = await sandbox_manager_for_attempt(store, 1)

    assert _credential(client) == sandbox_manager_token(host="runner-a")
    assert _credential(client) != sandbox_manager_token(host="runner-b")


async def test_a_row_that_names_no_host_has_no_sandbox_manager():
    store = FakeRoutingStore({1: {"sandbox_manager_url": "http://sandbox-manager-a:8092"}})

    assert await sandbox_manager_for_attempt(store, 1) is None


async def test_an_attempt_without_enrolled_host_ownership_has_no_sandbox_manager():
    assert await sandbox_manager_for_attempt(FakeRoutingStore(), 7) is None
    assert await sandbox_manager_for_attempt(FakeRoutingStore(), None) is None


async def test_a_host_without_a_sandbox_manager_url_is_unroutable():
    store = FakeRoutingStore({1: {"host": "runner-a", "sandbox_manager_url": None}})

    assert await sandbox_manager_for_attempt(store, 1) is None


async def test_no_signing_key_means_no_sandbox_manager(monkeypatch):
    """Fail closed rather than sending unauthenticated requests at a host."""
    monkeypatch.delenv(ENV_SIGNING_SECRET)
    store = FakeRoutingStore(
        {1: {"host": "runner-a", "sandbox_manager_url": "http://sandbox-manager-a:8092"}}
    )

    assert await sandbox_manager_for_attempt(store, 1) is None


async def test_the_job_lookup_routes_by_the_current_attempts_host():
    store = FakeRoutingStore(
        **{"job-1": {"host": "runner-b", "sandbox_manager_url": "http://sandbox-manager-b:8092"}}
    )

    sandbox_manager = await sandbox_manager_for_job(store, "job-1")

    assert _base_url(sandbox_manager) == "http://sandbox-manager-b:8092"


async def test_shared_child_workspace_hydrates_its_db_owned_alias_before_use():
    registered = AsyncMock(return_value=REGISTERED)
    sandbox_manager = HostOf({REGISTER_GROUP: registered})

    assert (
        await hydrate_shared_sandbox_manager({"thread_sandbox": GROUP}, sandbox_manager)
        is sandbox_manager
    )
    ((asked,), _) = registered.await_args
    assert asked.path == {"thread_id": "athr_source"}
    assert REGISTER_GROUP.body(asked.request) == IDENTITY


@pytest.mark.parametrize(
    ("state", "container", "registered"),
    [
        ("provisioning", None, False),
        ("starting", None, False),
        ("provisioning", "container-1", True),
        ("starting", "container-1", True),
    ],
)
async def test_a_group_whose_container_no_host_has_made_is_not_registered(
    state: str, container: str | None, registered: bool
):
    """The registration makes a container that is missing, and no turn would know of it."""
    told = AsyncMock(return_value=REGISTERED)
    manager = HostOf({REGISTER_GROUP: told})
    sandbox = {**GROUP, "state": state, "container_id": container}

    assert await hydrate_shared_sandbox_manager({"thread_sandbox": sandbox}, manager) is manager

    assert told.called is registered


async def test_missing_shared_membership_has_no_sandbox_manager_route():
    registered = AsyncMock()
    sandbox_manager = HostOf({REGISTER_GROUP: registered})

    assert await hydrate_shared_sandbox_manager({"thread_sandbox": None}, sandbox_manager) is None
    registered.assert_not_awaited()


async def test_a_job_without_enrolled_host_ownership_has_no_sandbox_manager():
    assert await sandbox_manager_for_job(FakeRoutingStore(), "job-unknown") is None
    assert await sandbox_manager_for_attempt(None, 1) is None
    assert await sandbox_manager_for_job(None, "job-1") is None


@pytest.mark.parametrize("route", ["job", "attempt", "host", "probe"])
async def test_live_sandbox_manager_policy_blocks_stored_urls_and_retires_cached_pools(
    monkeypatch, route
):
    """A retained host address must not outlive the policy allowing its credential."""
    row = {"host": "runner-policy", "sandbox_manager_url": "https://excluded.example:8092"}
    store = FakeRoutingStore({1: row}, **{"job-policy": row})
    health_calls: list[str] = []

    async def health(self, *, timeout=3):
        health_calls.append(self._base_url)

    monkeypatch.setattr(sandbox_manager_routing.SandboxManagerClient, "health", health)
    try:
        assert (
            await sandbox_manager_routing.probe_sandbox_manager(
                row["host"], row["sandbox_manager_url"]
            )
            is None
        )
        pool = sandbox_manager_routing._POOLS[row["host"]][1]
        assert row["host"] in sandbox_manager_routing._PROBE_CACHE
        monkeypatch.setenv(sandbox_manager_routing.ENV_SANDBOX_MANAGER_HOSTS, "approved.example")

        if route == "job":
            assert await sandbox_manager_for_job(store, "job-policy") is None
        elif route == "attempt":
            assert await sandbox_manager_for_attempt(store, 1) is None
        elif route == "host":
            assert sandbox_manager_routing.sandbox_manager_for_host(row) is None
        else:
            assert await sandbox_manager_routing.probe_sandbox_manager(
                row["host"], row["sandbox_manager_url"]
            ) == ("sandbox manager is unavailable under the current configuration")
        assert row["host"] not in sandbox_manager_routing._POOLS
        assert row["host"] not in sandbox_manager_routing._PROBE_CACHE
        assert health_calls == [row["sandbox_manager_url"]]
        await sandbox_manager_routing.close_sandbox_manager_clients()
        assert pool.is_closed
    finally:
        await sandbox_manager_routing.close_sandbox_manager_clients()


class TestAdvertisedSandboxManagerUrl:
    """What a runner *reports* is not always what it *uses*."""

    def test_it_reports_the_url_it_uses_when_nothing_says_otherwise(self, monkeypatch) -> None:
        """The co-located shape, and the default: one address, no drift."""
        from cloud_agent_host.service import host_service

        monkeypatch.delenv("AGENT_SANDBOX_MANAGER_ADVERTISE_URL", raising=False)
        monkeypatch.setenv("AGENT_SANDBOX_MANAGER_URL", "http://sandbox-manager:8092")

        assert host_service._sandbox_manager_url_from_env() == "http://sandbox-manager:8092"

    def test_an_advertised_url_wins(self, monkeypatch) -> None:
        """The remote shape: dial locally, advertise the tunnel's far end."""
        from cloud_agent_host.service import host_service

        monkeypatch.setenv("AGENT_SANDBOX_MANAGER_URL", "http://sandbox-manager:8092")
        monkeypatch.setenv("AGENT_SANDBOX_MANAGER_ADVERTISE_URL", "http://172.24.0.1:18092")

        assert host_service._sandbox_manager_url_from_env() == "http://172.24.0.1:18092"


class TestSandboxManagerProbe:
    """Finding out at enrolment instead of at the first job."""

    @pytest.fixture(autouse=True)
    def _clean_cache(self):
        sandbox_manager_routing._PROBE_CACHE.clear()
        yield
        sandbox_manager_routing._PROBE_CACHE.clear()

    @staticmethod
    def _health(monkeypatch, outcome):
        calls = {"n": 0}

        async def health(self, *, timeout: float = 3) -> None:
            calls["n"] += 1
            if outcome is not None:
                raise outcome

        monkeypatch.setattr(sandbox_manager_routing.SandboxManagerClient, "health", health)
        return calls

    @pytest.mark.asyncio
    async def test_a_refused_credential_is_reported_with_its_address(self, monkeypatch) -> None:
        """Why the probe uses an authenticated endpoint."""
        answer = b'{"detail": "invalid sandbox manager credential"}'
        self._health(monkeypatch, SandboxManagerClient._response_error(401, answer))

        error = await sandbox_manager_routing.probe_sandbox_manager(
            "h1", "http://sandbox-manager:8092"
        )

        assert error is not None
        assert sandbox_manager_routing.refuses_credential(error)
        assert "sandbox-manager" in error

    @pytest.mark.asyncio
    async def test_a_401_of_something_else_is_not_the_managers_refusal(self, monkeypatch) -> None:
        self._health(monkeypatch, SandboxManagerError(401, "Log in to the proxy"))

        error = await sandbox_manager_routing.probe_sandbox_manager(
            "h1", "http://sandbox-manager:8092"
        )

        assert error is not None
        assert not sandbox_manager_routing.refuses_credential(error)
        assert "Log in to the proxy" in error

    @pytest.mark.asyncio
    async def test_it_does_not_probe_on_every_heartbeat(self, monkeypatch) -> None:
        """Heartbeats are liveness. They must not wait on a second service."""
        calls = self._health(monkeypatch, None)

        for _ in range(5):
            assert (
                await sandbox_manager_routing.probe_sandbox_manager(
                    "h1", "http://sandbox_manager:8092"
                )
                is None
            )

        assert calls["n"] == 1

    @pytest.mark.asyncio
    async def test_a_changed_address_is_probed_again_immediately(self, monkeypatch) -> None:
        """The cooldown must not outlive the thing it cached an answer about."""
        calls = self._health(monkeypatch, None)

        await sandbox_manager_routing.probe_sandbox_manager("h1", "http://sandbox_manager:8092")
        await sandbox_manager_routing.probe_sandbox_manager("h1", "http://somewhere-else:8092")

        assert calls["n"] == 2

    @pytest.mark.asyncio
    async def test_a_failure_is_not_cached(self, monkeypatch) -> None:
        """A sandbox manager still starting must be able to become healthy again."""
        calls = self._health(monkeypatch, SandboxManagerError(503, "starting"))

        await sandbox_manager_routing.probe_sandbox_manager("h1", "http://sandbox_manager:8092")
        await sandbox_manager_routing.probe_sandbox_manager("h1", "http://sandbox_manager:8092")

        assert calls["n"] == 2

    @pytest.mark.asyncio
    async def test_no_sandbox_manager_url_is_a_readiness_fault(self, monkeypatch) -> None:
        """Every retained host must advertise the sandbox manager that owns its chats."""
        calls = self._health(monkeypatch, None)
        assert await sandbox_manager_routing.probe_sandbox_manager("h1", None) == (
            "host did not advertise a sandbox manager URL"
        )
        assert calls["n"] == 0

    @pytest.mark.asyncio
    async def test_no_signing_key_is_a_readiness_fault(self, monkeypatch) -> None:
        monkeypatch.delenv(ENV_SIGNING_SECRET)
        calls = self._health(monkeypatch, None)

        assert await sandbox_manager_routing.probe_sandbox_manager(
            "h1", "http://sandbox_manager:8092"
        ) == ("control plane has no signing key for sandbox manager credentials")
        assert calls["n"] == 0


class _Stream:
    """One opened connection, whose far end is ``peer``."""

    def __init__(self, peer: tuple[Any, ...] | None) -> None:
        self.peer = peer
        self.closed = False

    def get_extra_info(self, info: str) -> Any:
        return self.peer if info == "server_addr" else None

    async def aclose(self) -> None:
        self.closed = True


@pytest.mark.parametrize(
    ("peer", "served"),
    [
        (("172.30.0.1", 19092), True),
        (("127.0.0.1", 8092), True),
        (("169.254.169.254", 80), False),
        (("::ffff:169.254.169.254", 80, 0, 0), False),
        (("fe80::1%eth0", 80, 0, 2), False),
        (None, False),
    ],
)
async def test_a_managers_name_is_held_to_the_address_it_resolves_to(monkeypatch, peer, served):
    """A name says nothing about where it leads, so the open connection is checked."""
    stream = _Stream(peer)
    dialled: list[tuple[str, int]] = []

    class Resolver(httpcore.AsyncNetworkBackend):
        async def connect_tcp(self, host, port, **_: Any):
            dialled.append((host, port))
            return stream

    backend = manager_address.ManagerNetworkBackend(Resolver())
    if served:
        assert await backend.connect_tcp("manager.example", 8092, timeout=1.0) is stream
    else:
        with pytest.raises(httpcore.ConnectError):
            await backend.connect_tcp("manager.example", 8092, timeout=1.0)
    assert dialled == [("manager.example", 8092)]
    assert stream.closed is not served


async def test_every_managers_pool_checks_its_connections_and_uses_no_proxy(monkeypatch):
    # Another test in this process may have left its pool, and a kept pool dials nothing.
    await sandbox_manager_routing.close_sandbox_manager_clients()
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.example:3128")
    diallers: list[type] = []
    build = manager_address.transport_dialling_with

    def record(dialler: type, **options: Any) -> Any:
        diallers.append(dialler)
        return build(dialler, **options)

    monkeypatch.setattr(manager_address, "transport_dialling_with", record)
    client = sandbox_manager_routing.sandbox_manager_for_host(
        {"host": "runner-a", "sandbox_manager_url": "http://sandbox-manager-a:8092"}
    )
    assert client is not None
    assert diallers == [manager_address.ManagerNetworkBackend]
    assert not client._client._mounts
    await sandbox_manager_routing.close_sandbox_manager_clients()


@pytest.mark.parametrize("allowed", [True, False])
async def test_a_stream_is_held_to_the_address_its_managers_name_resolves_to(monkeypatch, allowed):
    """A download or terminal has a connection of its own, which follows the rule of the pool."""
    for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy", "NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    requests: list[bytes] = []

    async def answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if request := await reader.read(65536):
            requests.append(request)
            writer.write(b"HTTP/1.1 200 OK\r\ncontent-length: 2\r\nconnection: close\r\n\r\nok")
            await writer.drain()
        writer.close()

    if allowed:
        # A proxy that answers nothing: neither the pool nor a stream asks it.
        monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    else:
        monkeypatch.setattr(
            manager_address,
            "_NEVER_SANDBOX_MANAGER_NETWORKS",
            (ipaddress.ip_network("127.0.0.0/8"),),
        )
    server = await asyncio.start_server(answer, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    manager = sandbox_manager_routing.sandbox_manager_for_host(
        {"host": "runner-a", "sandbox_manager_url": f"http://localhost:{port}"}
    )
    assert manager is not None
    try:
        if allowed:
            stream = await manager.open_stream(DOWNLOAD_WORKSPACE, NoFields(), workspace_id="w1")
            await stream.aclose()
            assert len(requests) == 1
        else:
            with pytest.raises(SandboxManagerError):
                await manager.open_stream(DOWNLOAD_WORKSPACE, NoFields(), workspace_id="w1")
            assert requests == []
    finally:
        await sandbox_manager_routing.close_sandbox_manager_clients()
        server.close()
        await server.wait_closed()
