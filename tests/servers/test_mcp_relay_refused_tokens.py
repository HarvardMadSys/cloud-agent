"""A tool call whose token has ended: renewed and sent again, or shown as needing a sign-in."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from tests.servers.test_mcp_relay_host import (
    _HOST_URL,
    _auth,
    _binding,
    _rpc,
    _secrets as _secrets,
    _snapshot,
    client as client,
    store as store,
)
from tests.support.mcp_held_calls import held_confirm_rules as held_confirm_rules
from tests.unit.test_mcp_refresh import (
    FakeStore as CredentialStore,
    forget_refreshes as forget_refreshes,
)

from cloud_agent.mcp import host as host_module, refresh, runtime as mcp_runtime
from cloud_agent.mcp.host import McpHost
from cloud_agent.mcp.net_policy import EgressPolicy
from cloud_agent.mcp.registry import mcp_cipher
from cloud_agent.mcp.transports import connect_streamable

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from tests.servers.test_mcp_relay_host import FakeStore

pytestmark = pytest.mark.asyncio


class Upstream:
    """An MCP server that runs only what carries a token it accepts, and its issuer."""

    def __init__(self) -> None:
        self.accepted = {"new-access"}
        self.refusal = 401
        self.sent: list[tuple[str, str]] = []
        self.token_requests: list[str] = []
        self.token_answer: dict[str, Any] | Exception = {
            "access_token": "new-access",
            "refresh_token": "new-refresh",
        }
        self.meanwhile: Any = lambda: None

    def ran(self, method: str) -> int:
        """How many requests of this method the server ran."""
        return sum(sent == (method, token) for sent in self.sent for token in self.accepted)

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        method = body["method"]
        token = request.headers["authorization"].removeprefix("Bearer ")
        if method != "server/discover":
            self.sent.append((method, token))
            if token not in self.accepted:
                return httpx.Response(self.refusal)
        result: dict[str, Any] = {
            "server/discover": {"supportedVersions": ["2026-07-28"], "capabilities": {"tools": {}}},
            "tools/call": {"content": [{"type": "text", "text": "done"}]},
            "resources/read": {"contents": [{"uri": "file:///a", "text": "body"}]},
        }[method]
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": result})

    async def token(self, request: Any, *, policy: Any) -> dict[str, Any]:
        self.token_requests.append(request.data["refresh_token"])
        self.meanwhile()
        if isinstance(self.token_answer, Exception):
            raise self.token_answer
        return self.token_answer


@pytest.fixture()
async def upstream(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Upstream]:
    """The real protocol host, before a server and an issuer that answer as told."""
    server = Upstream()

    async def connect(config: Any) -> Any:
        return await connect_streamable(
            config, client=httpx.AsyncClient(transport=httpx.MockTransport(server))
        )

    monkeypatch.setattr(host_module, "connect_streamable", connect)
    monkeypatch.setattr(refresh, "_post", server.token)
    built = McpHost(policy=EgressPolicy(allow_private=True, allow_plain_http=True))
    monkeypatch.setattr(mcp_runtime, "_HOST_INSTANCE", built)
    yield server
    await built.aclose()


@pytest.fixture(autouse=True)
def credentials(store: FakeStore) -> CredentialStore:
    """Give the relay's store an OAuth connection whose issuer never said when its token ends."""
    cipher = mcp_cipher()
    row = store.connections[8]
    row.update(
        auth_kind="oauth",
        auth_config={"client_id": "c"},
        access_token_ciphertext=cipher.encrypt("old-access"),
        refresh_token_ciphertext=cipher.encrypt("old-refresh"),
        issuer="http://127.0.0.1:9",
        resource="http://127.0.0.1:9/mcp",
        token_endpoint="http://127.0.0.1:9/token",
        refresh_generation=0,
        refresh_lease_expires_at=None,
    )
    credentials = CredentialStore(row)
    for name in (
        "claim_mcp_refresh",
        "release_mcp_refresh_claim",
        "set_mcp_credential",
        "set_mcp_connection_status",
    ):
        setattr(store, name, getattr(credentials, name))
    return credentials


async def _call(client: httpx.AsyncClient, method: str = "tools/call", **params: Any) -> Any:
    params = params or {"name": "docs__search", "arguments": {}}
    return (await client.post(_HOST_URL, json=_rpc(method, **params), headers=_auth())).json()


async def test_a_token_that_ended_unannounced_is_renewed_and_the_call_sent_again(
    client, upstream
) -> None:
    """The 401 says that the server did not run the first one."""
    assert (await _call(client))["result"]["content"][0]["text"] == "done"
    assert upstream.sent == [("tools/call", "old-access"), ("tools/call", "new-access")]
    assert upstream.token_requests == ["old-refresh"]
    # The next call starts with the token that works.
    assert "result" in await _call(client)
    assert upstream.sent[2:] == [("tools/call", "new-access")]


async def test_a_resource_is_read_again_too(client, store, upstream) -> None:
    store.snapshots[8] = _snapshot(8, resources=("file:///a",))
    store.bindings = [_binding(8, "docs", resource_rules={"file:///a": "allow"})]
    listed = await _call(client, "resources/list", cursor=None)
    (resource,) = listed["result"]["resources"]
    reply = await _call(client, "resources/read", uri=resource["uri"])
    assert reply["result"]["contents"][0]["text"] == "body"
    assert upstream.ran("resources/read") == 1


async def test_a_renewed_token_that_is_refused_as_well_ends_the_call(client, upstream) -> None:
    upstream.accepted = set()
    reply = await _call(client)
    assert "rejected this connection's credential" in reply["error"]["message"]
    assert len(upstream.sent) == 2
    assert len(upstream.token_requests) == 1


async def test_a_server_that_refuses_every_token_costs_one_renewal(client, store, upstream) -> None:
    """Each renewal replaces the refresh token, so not one for every call."""
    upstream.accepted = set()
    for _ in range(10):
        assert "error" in await _call(client)
    assert len(upstream.token_requests) == 1
    assert len(upstream.sent) == 11


async def test_a_new_sign_in_works_at_once_after_a_renewal_that_did_not_help(
    client, store, upstream
) -> None:
    upstream.accepted = {"callback-access"}
    assert "error" in await _call(client)
    row = store.connections[8]
    row.update(
        access_token_ciphertext=mcp_cipher().encrypt("callback-access"),
        refresh_token_ciphertext=mcp_cipher().encrypt("callback-refresh"),
        credential_version=row["credential_version"] + 1,
    )
    assert "result" in await _call(client)
    assert len(upstream.token_requests) == 1


async def test_a_renewal_that_may_work_later_is_tried_by_the_next_call(
    client, store, upstream
) -> None:
    answer = upstream.token_answer
    upstream.token_answer = refresh.RefreshRefused("no answer", kind="unreachable")
    assert "rejected this connection's credential" in (await _call(client))["error"]["message"]
    assert store.connections[8]["status"] == "active"
    upstream.token_answer = answer
    assert "result" in await _call(client)


@pytest.mark.parametrize("why", ["forbidden", "failed", "known-end"])
async def test_no_other_failure_sends_a_call_twice(client, store, upstream, why: str) -> None:
    """The server may have run it, or a new token would change nothing."""
    if why == "known-end":
        store.connections[8]["expires_at"] = datetime.now(UTC) + timedelta(hours=1)
    else:
        upstream.refusal = 403 if why == "forbidden" else 502
    assert "error" in await _call(client)
    assert len(upstream.sent) == 1
    assert upstream.token_requests == []


@pytest.mark.parametrize("change", ["turned-off", "stopped"])
async def test_a_call_no_longer_allowed_is_not_sent_again(
    client, store, upstream, change: str
) -> None:
    def meanwhile() -> None:
        if change == "stopped":
            store.live = False
        else:
            store.connections[8].update(
                enabled=False, authorization_epoch=store.connections[8]["authorization_epoch"] + 1
            )

    upstream.meanwhile = meanwhile
    assert "error" in await _call(client)
    assert upstream.sent == [("tools/call", "old-access")]


async def test_an_approved_call_sent_again_is_settled_once(
    client, store, upstream, held_confirm_rules
) -> None:
    store.bindings = [
        _binding(8, "docs", rules={"search": {"policy": "confirm", "fingerprint": ""}})
    ]
    store.approved = {"id": 41, "status": "approved", "residency_generation": 3}
    assert "result" in await _call(client)
    assert store.claimed == [41]
    assert [(row["invocation_id"], row["status"]) for row in store.finished] == [(41, "completed")]


@pytest.mark.parametrize(
    "failure",
    [
        refresh.RefreshRefused("no answer", kind="unreachable"),
        refresh.RequestRefused("the token endpoint answered 400 (invalid_request)"),
    ],
    ids=["may-pass", "request-refused"],
)
async def test_a_renewal_that_may_work_later_does_not_send_the_owner_to_reconnect(
    client, store, upstream, failure
) -> None:
    store.connections[8]["expires_at"] = datetime.now(UTC) - timedelta(minutes=5)
    upstream.token_answer = failure
    message = (await _call(client))["error"]["message"]
    assert "try again" in message
    assert "reconnect" not in message


async def test_a_grant_its_issuer_refused_is_shown_as_needing_a_sign_in(
    client, store, upstream
) -> None:
    """Instead of asking the issuer again on every call, with the connection shown as connected."""
    store.connections[8]["expires_at"] = datetime.now(UTC) - timedelta(minutes=5)
    upstream.token_answer = refresh.GrantRefused("the token endpoint answered 400 (invalid_grant)")
    first = await _call(client)
    assert "needs to be reconnected" in first["error"]["message"]
    assert "error" in await _call(client)
    row = store.connections[8]
    assert (row["status"], row["error_kind"]) == ("error", "needs_authorization")
    assert upstream.token_requests == ["old-refresh"]
    assert upstream.sent == []
