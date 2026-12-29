"""Session owners release sockets on disconnect, cancellation and job completion."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from tests.support.background_loops import loop_names
from tests.support.owners import use_session_secret
from tests.unit.test_mcp_host_sessions_and_results import Transport, session
from tests.unit.test_mcp_protocol_and_authorization import _connection
from tests.unit.test_mcp_transports import _client, _config

from cloud_agent.app import lifespan
from cloud_agent.mcp import host, protocol, runtime as mcp_runtime, transports

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize("owned", [True, False])
async def test_streamable_session_releases_only_its_own_client(monkeypatch, owned):
    http = _client(lambda request: httpx.Response(204))
    monkeypatch.setattr(transports, "build_client", lambda: http)
    monkeypatch.setattr(
        transports, "discover_server", AsyncMock(return_value=protocol.Handshake("2025-11-25"))
    )
    transport, _ = await transports.connect_streamable(_config(), client=None if owned else http)
    await session(transport).aclose()
    try:
        assert http.is_closed is owned
    finally:
        await http.aclose()


@pytest.mark.parametrize("cancel", [False, True])
async def test_slow_termination_cannot_skip_local_cleanup(monkeypatch, cancel):
    monkeypatch.setattr(host, "SESSION_CLOSE_TIMEOUT_S", 0.02, raising=False)
    transport = Transport()
    terminating = asyncio.Event()

    async def terminate():
        terminating.set()
        await asyncio.Event().wait()

    transport.terminate = terminate
    current = session(transport)
    closing = asyncio.create_task(current.aclose())
    await terminating.wait()
    if cancel:
        closing.cancel()
        with pytest.raises(asyncio.CancelledError):
            await closing
    else:
        await asyncio.wait_for(closing, timeout=0.5)
    assert transport.closed
    await current.aclose()


async def _opened(monkeypatch, *members):
    built = host.McpHost()

    async def connect(connection, *, secret):
        return Transport(), protocol.Handshake("2025-11-25")

    monkeypatch.setattr(built, "_connect", connect)
    sessions = [
        await built.open(
            _connection(), secret=None, key=host.SessionKey(connection_id="7", member=member)
        )
        for member in members
    ]
    return built, sessions


async def test_reaper_preserves_live_fork_and_closes_completed_job(monkeypatch):
    built, (finished, running) = await _opened(monkeypatch, "parent:1", "fork:2")
    assert await built.reap_inactive(lambda key: _live(key, "fork:2")) == 1
    assert finished.transport.closed
    assert built.session(finished.key) is None
    assert built.session(running.key) is running
    assert not running.transport.closed
    await built.aclose()
    assert running.transport.closed


async def test_shutdown_closes_a_connection_that_finishes_opening_late(monkeypatch):
    built = host.McpHost()
    started, release = asyncio.Event(), asyncio.Event()
    transport = Transport()

    async def connect(connection, *, secret):
        started.set()
        await release.wait()
        return transport, protocol.Handshake("2025-11-25")

    monkeypatch.setattr(built, "_connect", connect)
    key = host.SessionKey(connection_id="7", member="job:1")
    opening = asyncio.create_task(built.open(_connection(), secret=None, key=key))
    await started.wait()
    await built.aclose()
    release.set()
    with pytest.raises(host.HostError, match="shutting down"):
        await opening
    assert transport.closed
    assert built.session(key) is None
    with pytest.raises(host.HostError, match="shutting down"):
        await built.open(_connection(), secret=None, key=key)


def _signed_in_again():
    """The connection after its owner signed in anew, perhaps to another account."""
    return replace(_connection(), oauth_generation=1, credential_version=2)


async def _live(key, member):
    return key.member == member


async def test_reaper_does_not_close_a_replacement_after_stale_lookup(monkeypatch):
    built, (old,) = await _opened(monkeypatch, "job:1")
    entered, release = asyncio.Event(), asyncio.Event()

    async def live(key):
        entered.set()
        await release.wait()
        return False

    reaping = asyncio.create_task(built.reap_inactive(live))
    await entered.wait()
    replacement = await built.open(_signed_in_again(), secret="rotated", key=old.key)
    release.set()
    assert await reaping == 0
    assert built.session(old.key) is replacement
    assert not replacement.transport.closed
    await built.aclose()


async def test_one_stalled_authority_lookup_does_not_block_other_cleanup(monkeypatch):
    built, (stalled, finished) = await _opened(monkeypatch, "stalled:1", "ended:2")
    monkeypatch.setattr(host, "SESSION_CHECK_TIMEOUT_S", 0.02)

    async def live(key):
        if key == stalled.key:
            await asyncio.Event().wait()
        return False

    assert await asyncio.wait_for(built.reap_inactive(live), timeout=0.5) == 1
    assert not stalled.transport.closed
    assert finished.transport.closed
    await built.aclose()


async def test_reaper_bounds_concurrent_database_lookups(monkeypatch):
    built, sessions = await _opened(monkeypatch, *(f"job-{index}:1" for index in range(20)))
    active = peak = 0

    async def live(key):
        nonlocal active, peak
        active += 1
        peak = max(active, peak)
        await asyncio.sleep(0)
        active -= 1
        return False

    assert await built.reap_inactive(live) == 20
    assert 1 < peak <= 8
    assert all(item.transport.closed for item in sessions)


@pytest.mark.parametrize("named", [True, False], ids=["live", "refused"])
async def test_maintenance_keeps_a_session_only_while_its_attempts_read_names_it(
    monkeypatch, named
):
    """The fenced read decides; which attempts and bindings it refuses, the store's tests pin."""
    built, (current,) = await _opened(monkeypatch, "job:1")
    read = AsyncMock(return_value={("job", 1, 0): {7}} if named else {})
    store = SimpleNamespace(credential_queries=SimpleNamespace(live_mcp_connections=read))
    monkeypatch.setattr(mcp_runtime, "_HOST_INSTANCE", built)
    await mcp_runtime.reap_host_sessions(store)
    read.assert_awaited_once_with({("job", 1, 0)})
    assert current.transport.closed is not named
    await mcp_runtime.close_host()
    assert current.transport.closed
    assert mcp_runtime._HOST_INSTANCE is None


def _sessions_of(built, attempts: int, per_attempt: int, *, generation: int = 3) -> None:
    for attempt in range(attempts):
        for connection in range(per_attempt):
            current = session(Transport())
            current.key = host.SessionKey(
                connection_id=str(connection),
                member=f"job-{attempt}:{attempt + 1}",
                owner_lease_generation=generation,
            )
            built._sessions[current.key.handle()] = current


async def test_maintenance_asks_one_fenced_read_for_every_attempt_in_a_pass(monkeypatch):
    """One read a pass, however many attempts hold sessions, never one for each."""
    built = host.McpHost()
    _sessions_of(built, attempts=10, per_attempt=10)
    attempts = {(f"job-{attempt}", attempt + 1, 3) for attempt in range(10)}
    live = {fence: set(range(10)) for fence in attempts}
    read = AsyncMock(side_effect=lambda asked: {fence: set(live[fence]) for fence in asked})
    store = SimpleNamespace(credential_queries=SimpleNamespace(live_mcp_connections=read))
    monkeypatch.setattr(mcp_runtime, "_HOST_INSTANCE", built)
    await mcp_runtime.reap_host_sessions(store)
    read.assert_awaited_once_with(attempts)
    assert len(built._sessions) == 100
    live[("job-0", 1, 3)].discard(0)
    await mcp_runtime.reap_host_sessions(store)
    assert read.await_count == 2
    assert len(built._sessions) == 99
    await built.aclose()


async def test_a_session_the_passs_read_did_not_cover_is_answered_by_its_own(monkeypatch):
    """An attempt the first read of a pass did not ask about is asked about alone, once."""
    built = host.McpHost()
    _sessions_of(built, attempts=3, per_attempt=2)
    keys = built.session_keys()
    covered = [key for key in keys if key.member != "job-2:3"]
    monkeypatch.setattr(built, "session_keys", lambda: covered)
    read = AsyncMock(side_effect=lambda asked: {fence: {0, 1} for fence in asked})
    store = SimpleNamespace(credential_queries=SimpleNamespace(live_mcp_connections=read))
    monkeypatch.setattr(mcp_runtime, "_HOST_INSTANCE", built)
    await mcp_runtime.reap_host_sessions(store)
    assert [call.args[0] for call in read.await_args_list] == [
        {("job-0", 1, 3), ("job-1", 2, 3)},
        {("job-2", 3, 3)},
    ]
    assert len(built._sessions) == 6
    await built.aclose()


async def test_a_member_that_names_no_attempt_is_kept_and_left_out_of_the_read(monkeypatch):
    """Its check fails, as its own read failed before, and no other session's does."""
    built, (diagnostic, ended) = await _opened(monkeypatch, "diagnostic", "job:1")
    read = AsyncMock(return_value={})
    store = SimpleNamespace(credential_queries=SimpleNamespace(live_mcp_connections=read))
    monkeypatch.setattr(mcp_runtime, "_HOST_INSTANCE", built)
    await mcp_runtime.reap_host_sessions(store)
    read.assert_awaited_once_with({("job", 1, 0)})
    assert not diagnostic.transport.closed
    assert ended.transport.closed
    await built.aclose()


async def test_after_a_failed_read_the_pass_reads_no_more_and_reaps_nothing(monkeypatch, caplog):
    """A failed authority lookup is not evidence of revocation, and one is enough for a pass."""
    built, sessions = await _opened(monkeypatch, *(f"job-{index}:1" for index in range(9)))
    read = AsyncMock(side_effect=[RuntimeError("database restarting"), {}])
    store = SimpleNamespace(credential_queries=SimpleNamespace(live_mcp_connections=read))
    monkeypatch.setattr(mcp_runtime, "_HOST_INSTANCE", built)
    with caplog.at_level(logging.WARNING, logger=host.logger.name):
        await mcp_runtime.reap_host_sessions(store)
    read.assert_awaited_once()
    assert not any(item.transport.closed for item in sessions)
    logged = [record.getMessage() for record in caplog.records]
    assert logged.count("agent_mcp_session_reap_failed") == len(sessions)
    assert "agent_mcp_session_reap_timed_out" not in logged
    await mcp_runtime.reap_host_sessions(store)
    read.assert_awaited_with({(f"job-{index}", 1, 0) for index in range(9)})
    assert read.await_count == 2
    assert all(item.transport.closed for item in sessions)
    await built.aclose()


async def test_a_check_the_pass_answered_before_its_read_failed_is_still_decided(monkeypatch):
    """A failed read stops the pass's reads, not the answers it already has."""
    built = host.McpHost()
    _sessions_of(built, attempts=3, per_attempt=2)
    everything = list(built._sessions.values())
    covered = [key for key in built.session_keys() if key.member != "job-1:2"]
    monkeypatch.setattr(built, "session_keys", lambda: covered)
    answer = {("job-0", 1, 3): {0, 1}, ("job-2", 3, 3): {0}}
    read = AsyncMock(side_effect=[answer, RuntimeError("database restarting"), {}])
    store = SimpleNamespace(credential_queries=SimpleNamespace(live_mcp_connections=read))
    monkeypatch.setattr(mcp_runtime, "_HOST_INSTANCE", built)
    await mcp_runtime.reap_host_sessions(store)
    assert [call.args[0] for call in read.await_args_list] == [
        {("job-0", 1, 3), ("job-2", 3, 3)},
        {("job-1", 2, 3)},
    ]
    closed = {
        (item.key.member, item.key.connection_id) for item in everything if item.transport.closed
    }
    assert closed == {("job-2:3", "1")}
    await built.aclose()


async def test_a_read_its_checks_timeout_cancels_fails_the_pass_as_one_that_raised(monkeypatch):
    """Cancelled by its check's timeout, the read answered nothing, and no later check reads."""
    built, sessions = await _opened(monkeypatch, *(f"job-{index}:1" for index in range(9)))
    monkeypatch.setattr(host, "SESSION_CHECK_TIMEOUT_S", 0.02)
    reads = 0

    async def read(attempts):
        nonlocal reads
        reads += 1
        if reads == 1:
            await asyncio.Event().wait()
        return {}

    store = SimpleNamespace(credential_queries=SimpleNamespace(live_mcp_connections=read))
    monkeypatch.setattr(mcp_runtime, "_HOST_INSTANCE", built)
    await asyncio.wait_for(mcp_runtime.reap_host_sessions(store), timeout=1)
    assert reads == 1
    assert not any(item.transport.closed for item in sessions)
    await built.aclose()


async def test_reaping_deadline_rotates_past_a_stalled_prefix(monkeypatch):
    built, sessions = await _opened(monkeypatch, *(f"job-{i}:1" for i in range(9)))
    monkeypatch.setattr(host, "SESSION_REAP_DEADLINE_S", 0.02)
    active = 0

    async def live(key):
        nonlocal active
        if key == sessions[-1].key:
            return False
        active += 1
        try:
            await asyncio.Event().wait()
        finally:
            active -= 1

    await asyncio.wait_for(built.reap_inactive(live), timeout=1)
    assert not sessions[-1].transport.closed
    assert active == 0
    await asyncio.wait_for(built.reap_inactive(live), timeout=1)
    assert sessions[-1].transport.closed
    assert active == 0
    await built.aclose()


async def test_maintenance_keeps_reaping_this_listeners_sessions(monkeypatch):
    reaped = asyncio.Event()
    stores = []

    async def reap(store):
        stores.append(store)
        if len(stores) == 2:
            reaped.set()

    store = SimpleNamespace()
    monkeypatch.setattr(mcp_runtime, "HOST_MAINTENANCE_INTERVAL_S", 0.001)
    monkeypatch.setattr(mcp_runtime, "reap_host_sessions", reap)
    task = asyncio.create_task(mcp_runtime.maintain_host_sessions(store))
    try:
        await asyncio.wait_for(reaped.wait(), timeout=0.5)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert stores[:2] == [store, store]


async def test_relay_lifespan_runs_maintenance_and_releases_upstream_sessions(monkeypatch):
    built, (current,) = await _opened(monkeypatch, "job:1")
    monkeypatch.setattr(mcp_runtime, "_HOST_INSTANCE", built)
    use_session_secret(monkeypatch)
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "relay-lifespan-encryption-key")
    monkeypatch.setenv("AGENT_DATABASE_URL", "postgresql://test-only")
    monkeypatch.setattr("asyncpg.create_pool", AsyncMock(return_value=AsyncMock()))
    monkeypatch.setattr("cloud_agent.settings.initialize_settings", AsyncMock())
    started = asyncio.Event()

    async def maintain(store):
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr("cloud_agent.bootstrap.loops.maintain_host_sessions", maintain)
    app = FastAPI()
    async with lifespan(app, background=False):
        await asyncio.wait_for(started.wait(), timeout=0.5)
        assert loop_names(app.state.services.background_loops) == [
            "settings_task",
            "mcp_maintenance_task",
        ]
        assert not current.transport.closed
    assert app.state.services.background_loops.task("mcp_maintenance_task").cancelled()
    assert current.transport.closed


@pytest.mark.parametrize("live", [True, False])
async def test_a_call_in_a_replaced_session_ends_with_its_right(monkeypatch, live):
    """Another sign-in replaces the session, and calls that run in the old one may finish."""
    built, (first,) = await _opened(monkeypatch, "job:1")
    first.transport.release.clear()
    calling = asyncio.create_task(built.call_tool(first, name="slow"))
    await first.transport.started.wait()
    second = await built.open(_signed_in_again(), secret="another", key=first.key)
    assert second is not first and not first.transport.closed
    assert built.session_keys() == [first.key] * 2

    assert await built.reap_inactive(AsyncMock(return_value=live)) == (0 if live else 2)
    assert first.transport.closed is second.transport.closed is not live
    first.transport.release.set()
    if live:
        await calling
        assert first.transport.closed and second.reusable
    else:
        with pytest.raises((host.HostError, AssertionError)):
            await calling
    await built.reap_inactive(AsyncMock(return_value=True))
    assert built.session_keys() == ([second.key] if live else [])
    await built.aclose()


@pytest.mark.parametrize("change", [None, "config_revision", "authorization_epoch"])
async def test_a_call_in_a_replaced_session_outlives_a_failed_connect(monkeypatch, change):
    """Only a change of the address or the authorization ends it, not a server that was busy."""
    built, (first,) = await _opened(monkeypatch, "job:1")
    first.transport.release.clear()
    calling = asyncio.create_task(built.call_tool(first, name="slow"))
    await first.transport.started.wait()
    connect = built._connect
    monkeypatch.setattr(built, "_connect", AsyncMock(side_effect=host.HostError("answered 429")))
    for _ in range(2):
        with pytest.raises(host.HostError, match="429"):
            await built.open(_signed_in_again(), secret="another", key=first.key)
        assert not first.transport.closed and first.busy

    monkeypatch.setattr(built, "_connect", connect)
    now = _signed_in_again() if change is None else replace(_signed_in_again(), **{change: 2})
    second = await built.open(now, secret="another", key=first.key)
    assert first.transport.closed is (change is not None)
    first.transport.release.set()
    if change is None:
        await calling
        assert first.transport.closed
    else:
        with pytest.raises((host.HostError, AssertionError)):
            await calling
    assert second.reusable
    await built.aclose()


async def test_the_reaper_leaves_the_calls_of_a_session_that_another_call_ended(monkeypatch):
    built, (current,) = await _opened(monkeypatch, "job:1")
    current.transport.release.clear()
    calling = asyncio.create_task(built.call_tool(current, name="slow"))
    await current.transport.started.wait()
    with pytest.raises(host.HostError):
        async with current.using():
            raise transports.TransportError("connection closed")
    assert not current.reusable
    assert await built.reap_inactive(AsyncMock(return_value=True)) == 0
    assert not current.transport.closed
    current.transport.release.set()
    await calling
    await built.aclose()
