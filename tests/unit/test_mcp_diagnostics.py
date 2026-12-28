"""A slow connection test cannot publish stale results or leak its transport."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from tests.support.observers import open_streams
from tests.unit.test_mcp_connections_api import FakeStore
from tests.unit.test_mcp_host_sessions_and_results import Transport
from tests.unit.test_mcp_refresh import forget_refreshes as forget_refreshes

from cloud_agent.api import mcp_connections
from cloud_agent.api._stream_slots import CONNECTION_TEST_SLOTS
from cloud_agent.mcp import host, protocol, refresh
from cloud_agent.mcp.models import CapabilitySnapshot
from cloud_agent.mcp.refresh import (
    GrantRefused,
    RefreshOutcome,
    RefreshRefused,
    RequestRefused,
)
from cloud_agent.mcp.registry import mcp_cipher
from cloud_agent.mcp.transports import TransportError

pytestmark = pytest.mark.asyncio


async def setup_diagnostic(monkeypatch, *, fail=False, authenticated=False):
    """Open a real host session and pause only its upstream discovery reply."""
    store = FakeStore()
    row = await store.create_mcp_connection(
        user_id="owner",
        label="Docs",
        transport="streamable-http",
        location="remote",
        url="https://docs.example.com/mcp",
        auth_kind="static" if authenticated else "none",
    )
    if authenticated:
        monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "diagnostic-test-key")
        await store.set_mcp_credential(
            connection_id=row["id"],
            expected_authorization_epoch=row["authorization_epoch"],
            access_token_ciphertext=mcp_cipher().encrypt("old-token"),
        )
        row = await store.get_mcp_connection(connection_id=row["id"])
    built = host.McpHost()
    transport = Transport()
    monkeypatch.setattr(
        built,
        "_connect",
        AsyncMock(return_value=(transport, protocol.Handshake("2025-11-25"))),
    )
    entered, release = asyncio.Event(), asyncio.Event()

    async def discover(*args, **kwargs):
        entered.set()
        await release.wait()
        if fail:
            raise host.HostError("upstream unavailable")
        return CapabilitySnapshot(
            connection_id=str(row["id"]),
            capability_revision=2,
            config_revision=1,
            protocol_version="2025-11-25",
            server_name="original",
        )

    monkeypatch.setattr(protocol, "discover", discover)
    monkeypatch.setattr(mcp_connections, "McpHost", lambda **kwargs: built)
    task = asyncio.create_task(
        mcp_connections.test_connection(
            connection_id=row["id"],
            user={"user_id": "owner"},
            store=store,
        )
    )
    await asyncio.wait_for(entered.wait(), timeout=30)
    return store, row, built, transport, release, task


@pytest.mark.parametrize("outcome", ["success", "failure", "cancel", "save_failure"])
async def test_diagnostic_releases_its_session_on_every_exit(monkeypatch, outcome):
    store, row, built, transport, release, task = await setup_diagnostic(
        monkeypatch, fail=outcome == "failure"
    )
    try:
        if outcome == "save_failure":
            monkeypatch.setattr(
                store,
                "save_mcp_capabilities",
                AsyncMock(side_effect=RuntimeError("db unavailable")),
            )
        if outcome == "cancel":
            task.cancel()
        release.set()
        if outcome == "cancel":
            with pytest.raises(asyncio.CancelledError):
                await task
        elif outcome == "save_failure":
            with pytest.raises(RuntimeError, match="db unavailable"):
                await task
        else:
            result = await task
            assert result.ok is (outcome == "success")
        assert transport.closed
        assert open_streams(CONNECTION_TEST_SLOTS, "owner") == 0
        assert (
            built.session(host.SessionKey(connection_id=str(row["id"]), member="diagnostic"))
            is None
        )
    finally:
        release.set()
        await built.aclose()


async def test_an_account_tests_one_connection_at_a_time(monkeypatch):
    store, row, built, _transport, release, task = await setup_diagnostic(monkeypatch)
    try:
        with pytest.raises(HTTPException) as refused:
            await asyncio.wait_for(
                mcp_connections.test_connection(
                    connection_id=row["id"], user={"user_id": "owner"}, store=store
                ),
                timeout=30,
            )
        assert (refused.value.status_code, refused.value.headers) == (429, {"Retry-After": "5"})
        assert refused.value.detail["error"]["type"] == "too_many_connection_tests"
        release.set()
        assert (await task).ok, "the test that was running went on"
    finally:
        release.set()
        await built.aclose()


@pytest.mark.parametrize(
    ("changed", "fail"),
    [("authorization_epoch", False), ("deleted_at", False), ("authorization_epoch", True)],
)
async def test_diagnostic_refuses_a_result_after_connection_changes(monkeypatch, changed, fail):
    store, row, built, transport, release, task = await setup_diagnostic(monkeypatch, fail=fail)
    current = store.connections[row["id"]]
    current[changed] = 2
    current["status"] = "draft"
    store.capabilities[row["id"]] = {"server_name": "newer result"}
    release.set()
    try:
        with pytest.raises(HTTPException) as exc:
            await task
        assert exc.value.status_code == 409
        assert store.capabilities[row["id"]] == {"server_name": "newer result"}
        assert current["status"] == "draft"
        assert transport.closed
    finally:
        await built.aclose()


@pytest.mark.parametrize("fail", [False, True])
async def test_rotated_credential_invalidates_in_flight_diagnostic(monkeypatch, fail):
    store, row, built, transport, release, task = await setup_diagnostic(
        monkeypatch, fail=fail, authenticated=True
    )
    await store.set_mcp_credential(
        connection_id=row["id"],
        expected_authorization_epoch=row["authorization_epoch"],
        access_token_ciphertext=mcp_cipher().encrypt("new-token"),
        bump_epoch=False,
    )
    current = store.connections[row["id"]]
    assert current["authorization_epoch"] == row["authorization_epoch"]
    assert current["credential_version"] == row["credential_version"] + 1
    current["status"] = "draft"
    store.capabilities[row["id"]] = {"server_name": "newer result"}
    release.set()
    try:
        with pytest.raises(HTTPException) as exc:
            await task
        assert exc.value.status_code == 409
        assert current["status"] == "draft"
        assert store.capabilities[row["id"]] == {"server_name": "newer result"}
        assert transport.closed
    finally:
        await built.aclose()


async def test_losing_refresh_cannot_mark_replacement_credential_as_failed(monkeypatch):
    store = FakeStore()
    row = await store.create_mcp_connection(
        user_id="owner",
        label="Docs",
        transport="streamable-http",
        location="remote",
        auth_kind="oauth",
    )

    async def replaced_during_refresh(*args, **kwargs):
        await store.set_mcp_credential(
            connection_id=row["id"],
            expected_authorization_epoch=row["authorization_epoch"],
            access_token_ciphertext="replacement-ciphertext",
        )
        raise RefreshRefused("a newer authorization replaced the refresh")

    monkeypatch.setattr(mcp_connections, "ensure_fresh", replaced_during_refresh)
    with pytest.raises(HTTPException) as exc:
        await mcp_connections.test_connection(
            connection_id=row["id"], user={"user_id": "owner"}, store=store
        )
    assert exc.value.status_code == 409
    assert store.connections[row["id"]]["status"] == "draft"


async def test_diagnostic_can_publish_with_its_own_refreshed_credential(monkeypatch):
    async def refresh_before_discovery(store, *, row, policy, put_off):
        assert not put_off
        await store.set_mcp_credential(
            connection_id=row["id"],
            expected_authorization_epoch=row["authorization_epoch"],
            access_token_ciphertext=mcp_cipher().encrypt("refreshed-token"),
        )
        return await store.get_mcp_connection(connection_id=row["id"])

    monkeypatch.setattr(mcp_connections, "ensure_fresh", refresh_before_discovery)
    store, row, built, transport, release, task = await setup_diagnostic(
        monkeypatch, authenticated=True
    )
    release.set()
    try:
        assert (await task).ok
        assert store.connections[row["id"]]["credential_version"] == row["credential_version"] + 1
        assert store.connections[row["id"]]["status"] == "active"
        assert transport.closed
    finally:
        await built.aclose()


async def test_rotation_after_discovery_commit_cannot_publish_stale_success(monkeypatch):
    store, row, built, transport, release, task = await setup_diagnostic(
        monkeypatch, authenticated=True
    )
    save = store.save_mcp_capabilities

    async def save_then_rotate(**kwargs):
        revision = await save(**kwargs)
        await store.set_mcp_credential(
            connection_id=row["id"],
            expected_authorization_epoch=row["authorization_epoch"],
            access_token_ciphertext=mcp_cipher().encrypt("replacement-token"),
            reset_status=True,
        )
        return revision

    monkeypatch.setattr(store, "save_mcp_capabilities", save_then_rotate)
    release.set()
    try:
        with pytest.raises(HTTPException) as exc:
            await task
        assert exc.value.status_code == 409
        assert store.connections[row["id"]]["status"] == "draft"
        assert transport.closed
    finally:
        await built.aclose()


async def test_a_discovery_past_its_deadline_is_recorded_as_a_failure(monkeypatch):
    monkeypatch.setattr(host, "DISCOVERY_TIMEOUT_S", 0.05)
    store, row, built, transport, release, task = await setup_diagnostic(monkeypatch)
    try:
        result = await asyncio.wait_for(task, timeout=5)
        assert not result.ok
        assert result.error_kind == "unreachable"
        assert "did not finish listing" in result.message
        assert store.connections[row["id"]]["status"] == "error"
        assert row["id"] not in store.capabilities
        assert transport.closed
    finally:
        release.set()
        await built.aclose()


async def test_a_catalogue_past_its_bound_is_refused_and_not_stored(monkeypatch):
    store = FakeStore()
    row = await store.create_mcp_connection(
        user_id="owner",
        label="Docs",
        transport="streamable-http",
        location="remote",
        url="https://docs.example.com/mcp",
        auth_kind="none",
    )
    listed = [{"name": f"tool-{index}"} for index in range(protocol.MAX_SURFACE_ITEMS + 1)]
    built = host.McpHost()
    monkeypatch.setattr(
        built,
        "_connect",
        AsyncMock(
            return_value=(
                Transport({"tools": listed}),
                protocol.Handshake(protocol_version="2025-11-25", capabilities={"tools": {}}),
            )
        ),
    )
    monkeypatch.setattr(mcp_connections, "McpHost", lambda **kwargs: built)
    result = await mcp_connections.test_connection(
        connection_id=row["id"], user={"user_id": "owner"}, store=store
    )
    assert not result.ok
    assert result.error_kind == "protocol_incompatible"
    assert f"more than {protocol.MAX_SURFACE_ITEMS:,} entries on tools/list" in result.message
    assert store.connections[row["id"]]["status"] == "error"
    assert row["id"] not in store.capabilities


@pytest.mark.parametrize("renewal", ["succeeds", "refused", "may-pass"])
async def test_a_test_renews_a_token_whose_end_was_never_announced(monkeypatch, renewal):
    """What it stores decides whether the relay goes on using the connection."""
    renews = renewal == "succeeds"
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "diagnostic-test-key")
    store = FakeStore()
    row = await store.create_mcp_connection(
        user_id="owner",
        label="Docs",
        transport="streamable-http",
        location="remote",
        url="https://docs.example.com/mcp",
        auth_kind="oauth",
    )

    async def signed_in(token):
        return await store.set_mcp_credential(
            connection_id=row["id"],
            expected_authorization_epoch=row["authorization_epoch"],
            access_token_ciphertext=mcp_cipher().encrypt(token),
            refresh_token_ciphertext=mcp_cipher().encrypt("refresh"),
            issuer="https://auth.example.com",
            resource="https://docs.example.com/mcp",
        )

    async def renew(store, *, row, refused, **kwargs):
        assert refused
        if renewal == "refused":
            raise GrantRefused("the token endpoint answered 400 (invalid_grant)")
        if renewal == "may-pass":
            raise RefreshRefused("the token endpoint did not answer", kind="unreachable")
        await signed_in("new-token")
        return RefreshOutcome(refreshed=True)

    presented = []

    async def connect(connection, *, secret):
        presented.append(secret)
        if secret != "new-token":
            raise host.HostError("rejected", kind="needs_authorization") from TransportError(
                "rejected", status=401
            )
        return Transport({"tools": []}), protocol.Handshake("2025-11-25")

    await signed_in("old-token")
    store.connections[row["id"]]["status"] = "active"
    monkeypatch.setattr(refresh, "refresh_credential", renew)
    built = host.McpHost()
    monkeypatch.setattr(built, "_connect", connect)
    monkeypatch.setattr(mcp_connections, "McpHost", lambda **kwargs: built)
    result = await mcp_connections.test_connection(
        connection_id=row["id"], user={"user_id": "owner"}, store=store
    )
    assert result.ok is renews
    assert presented == ["old-token", "new-token"][: 1 + renews]
    stored = store.connections[row["id"]]
    assert (stored["status"], stored["error_kind"]) == (
        ("error", "needs_authorization") if renewal == "refused" else ("active", "none")
    )
    if renewal == "may-pass":
        assert (result.error_kind, result.message) == (
            "unreachable",
            "the token endpoint did not answer",
        )


@pytest.mark.parametrize(
    ("failure", "stored"),
    [
        (RefreshRefused("not renewed", uncertain=True), False),
        (RequestRefused("not renewed"), False),
        (GrantRefused("not renewed"), True),
        # This deployment's own refusal, such as a credential it cannot read.
        (RefreshRefused("not renewed"), True),
    ],
    ids=["may-pass", "request-refused", "grant-refused", "local"],
)
async def test_a_failed_refresh_is_stored_only_when_the_owner_has_to_mend_it(
    monkeypatch, failure, stored
):
    store = FakeStore()
    row = await store.create_mcp_connection(
        user_id="owner",
        label="Docs",
        transport="streamable-http",
        location="remote",
        auth_kind="oauth",
    )
    store.connections[row["id"]]["status"] = "active"

    async def fails(*args, **kwargs):
        raise failure

    monkeypatch.setattr(mcp_connections, "ensure_fresh", fails)
    result = await mcp_connections.test_connection(
        connection_id=row["id"], user={"user_id": "owner"}, store=store
    )
    assert (result.ok, result.message) == (False, "not renewed")
    assert store.connections[row["id"]]["status"] == ("error" if stored else "active")
