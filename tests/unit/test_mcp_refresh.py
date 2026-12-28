"""Credential refresh: the claim, the rotation contract, and the disconnect."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from cloud_agent.mcp import refresh
from cloud_agent.mcp.host import HostError
from cloud_agent.mcp.net_policy import EgressPolicy
from cloud_agent.mcp.registry import mcp_cipher
from cloud_agent.mcp.transports import TransportError

_KEY = "refresh-test-encryption-key"


@pytest.fixture(autouse=True)
def _key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", _KEY)


@pytest.fixture(autouse=True)
def forget_refreshes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start each test without what this process remembers of earlier refreshes."""
    monkeypatch.setattr(refresh, "_refused_renewals", {})
    monkeypatch.setattr(refresh, "_unanswered", {})


def _row(**overrides: Any) -> dict[str, Any]:
    cipher = mcp_cipher(_KEY)
    row: dict[str, Any] = {
        "id": 7,
        "user_id": "u1",
        "label": "Docs",
        "auth_kind": "oauth",
        "auth_config": {"client_id": "our-client"},
        "access_token_ciphertext": cipher.encrypt("old-access"),
        "refresh_token_ciphertext": cipher.encrypt("old-refresh"),
        "client_secret_ciphertext": None,
        "expires_at": datetime.now(UTC) + timedelta(seconds=30),
        "scopes": ["read"],
        "issuer": "https://auth.example.com",
        "resource": "https://mcp.example.com/mcp",
        "refresh_rotates": False,
        "token_endpoint": "https://auth.example.com/token",
        "registration_endpoint": None,
        "client_auth_method": "none",
        "registration": "preregistered",
        "credential_version": 4,
        "authorization_epoch": 2,
        "oauth_generation": 3,
        "config_revision": 5,
        "capability_revision": 6,
        "status": "active",
        "error_kind": "none",
        "error_detail": None,
        "refresh_generation": 0,
        "refresh_lease_expires_at": None,
        "deleted_at": None,
    }
    row.update(overrides)
    return row


class FakeStore:
    """A store whose claim is a real lease, and whose write is fenced on it."""

    def __init__(self, row: dict[str, Any]) -> None:
        self.row = row
        self.claims = 0
        self.writes: list[dict[str, Any]] = []
        self.leased: set[int] = set()
        self.released: list[int] = []

    async def claim_mcp_refresh(
        self,
        *,
        connection_id: int,
        expected_credential_version: int,
        lease_seconds: float,
    ) -> dict[str, Any] | None:
        self.claims += 1
        if self.row["credential_version"] != expected_credential_version:
            return None
        generation = int(self.row.get("refresh_generation") or 0)
        if generation in self.leased:
            # Somebody is already on the network with this token.
            return None
        if lease_seconds <= 0:
            raise ValueError("an MCP refresh lease must be positive")
        self.row["refresh_generation"] = generation + 1
        self.leased.add(generation + 1)
        return dict(self.row)

    async def release_mcp_refresh_claim(
        self, *, connection_id: int, refresh_generation: int
    ) -> bool:
        if refresh_generation not in self.leased:
            return False
        self.leased.discard(refresh_generation)
        self.released.append(refresh_generation)
        return True

    async def set_mcp_credential(self, **kwargs: Any) -> bool:
        self.writes.append(kwargs)
        if self.row["authorization_epoch"] != kwargs["expected_authorization_epoch"]:
            return False
        generation = kwargs.get("expected_refresh_generation")
        if generation is not None:
            if int(self.row.get("refresh_generation") or 0) != generation:
                return False
            if generation not in self.leased:
                return False
        for key, column in (
            ("expected_oauth_generation", "oauth_generation"),
            ("expected_config_revision", "config_revision"),
            ("expected_credential_version", "credential_version"),
        ):
            expected = kwargs.get(key)
            if expected is not None and int(self.row.get(column) or 0) != expected:
                return False
        if generation is not None:
            self.leased.discard(generation)
        self.row["access_token_ciphertext"] = kwargs.get("access_token_ciphertext")
        if kwargs.get("refresh_token_ciphertext"):
            self.row["refresh_token_ciphertext"] = kwargs["refresh_token_ciphertext"]
        self.row["expires_at"] = kwargs.get("expires_at")
        self.row["credential_version"] = int(self.row["credential_version"]) + 1
        return True

    async def set_mcp_connection_status(self, *, connection_id: int, **kwargs: Any) -> bool:
        fences = {key: value for key, value in kwargs.items() if key.startswith("expected_")}
        if any(self.row[key.removeprefix("expected_")] != fences[key] for key in fences):
            return False
        self.row.update({key: value for key, value in kwargs.items() if key not in fences})
        return True

    async def get_mcp_connection(self, *, connection_id: int) -> dict[str, Any] | None:
        return dict(self.row)


class RotatingIssuer:
    """A token endpoint that spends each refresh token once and says when it did.

    It holds its answer until ``answer`` is set, as a network does.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.valid = "old-refresh"
        self.presented: list[str] = []
        self.spent = asyncio.Event()
        self.answer = asyncio.Event()
        monkeypatch.setattr(refresh, "_post", self._post)

    async def _post(self, request: Any, *, policy: Any) -> dict[str, Any]:
        presented = request.data["refresh_token"]
        self.presented.append(presented)
        if presented != self.valid:
            raise refresh.RefreshRefused("the token endpoint answered 400 (invalid_grant)")
        self.valid = f"new-refresh-{len(self.presented)}"
        self.spent.set()
        await self.answer.wait()
        return {
            "access_token": f"new-access-{len(self.presented)}",
            "refresh_token": self.valid,
            "expires_in": 3600,
        }


def _stored(store: FakeStore, column: str) -> str:
    return mcp_cipher(_KEY).decrypt(store.row[column])


def _patch_token_response(monkeypatch: pytest.MonkeyPatch, payload: dict[str, Any]) -> list[Any]:
    seen: list[Any] = []

    async def fake_post(request: Any, *, policy: Any) -> dict[str, Any]:
        seen.append(request)
        return payload

    monkeypatch.setattr(refresh, "_post", fake_post)
    return seen


def _client_that_fails(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    import httpx

    real_client = httpx.AsyncClient

    def factory(**kwargs: Any) -> Any:
        def handler(request: Any) -> Any:
            raise error

        # The production call pins the transport it dials with; this fake
        # supplies the transport it wants the failure to come from instead.
        kwargs.pop("transport", None)
        return real_client(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)


def _client_that_answers(monkeypatch: pytest.MonkeyPatch, *, status_code: int, text: str) -> None:
    import httpx

    real_client = httpx.AsyncClient

    def factory(**kwargs: Any) -> Any:
        def handler(request: Any) -> Any:
            return httpx.Response(status_code, text=text)

        # Same as above: the fake's transport replaces the pinned one.
        kwargs.pop("transport", None)
        return real_client(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)


#: A token endpoint at a literal loopback address, so the real ``_post`` resolves
#: nothing and the transport failure under test is the first thing it meets.
_LOOPBACK_TOKEN_ENDPOINT = "https://127.0.0.1/token"
_ALLOW_LOOPBACK = EgressPolicy(allow_private=True)


class TestWhenToRefresh:
    """The margin, and what counts as refreshable."""

    def test_a_token_inside_the_margin_is_refreshed(self) -> None:
        """A tool call can take minutes, so renewal is not left to expiry."""
        assert refresh.should_refresh(_row())

    def test_a_comfortably_valid_token_is_left_alone(self) -> None:
        """Refreshing on every call would hammer the authorization server."""
        row = _row(expires_at=datetime.now(UTC) + timedelta(hours=2))
        assert not refresh.should_refresh(row)

    def test_no_expiry_means_no_refresh(self) -> None:
        """An issuer that gave no expiry is taken at its word."""
        assert not refresh.should_refresh(_row(expires_at=None))

    def test_a_static_credential_is_never_refreshed(self) -> None:
        """There is no refresh token, and inventing one would be a bug."""
        assert not refresh.should_refresh(_row(auth_kind="static"))


class TestRefresh:
    """The refresh itself, and the races around it."""

    @pytest.mark.asyncio
    async def test_a_second_refresher_is_refused_while_the_lease_is_held(self, monkeypatch) -> None:
        """The race the credential version could not see."""
        store = FakeStore(_row())
        nested: list[Any] = []
        arrived = False

        async def post_that_races(request: Any, *, policy: Any) -> dict[str, Any]:
            nonlocal arrived
            if not arrived:
                arrived = True
                nested.append(
                    await refresh.refresh_credential(
                        store,
                        row=await store.get_mcp_connection(connection_id=7),
                        policy=policy,
                    )
                )
            return {"access_token": "new-access", "expires_in": 3600}

        monkeypatch.setattr(refresh, "_post", post_that_races)
        first = await refresh.refresh_credential(
            store,
            row=store.row,
            policy=EgressPolicy(),  # type: ignore[arg-type]
        )
        assert first.refreshed
        assert len(nested) == 1
        assert nested[0].contended
        assert not nested[0].refreshed

    @pytest.mark.asyncio
    async def test_a_confidential_client_reads_its_secret_under_the_oauth_domain(
        self, monkeypatch
    ) -> None:
        """The client secret and the tokens are wrapped under different domains."""
        import base64

        from cloud_agent.mcp.registry import oauth_cipher

        store = FakeStore(
            _row(
                client_secret_ciphertext=oauth_cipher(_KEY).encrypt("s3cret"),
                client_auth_method="client_secret_basic",
            )
        )
        seen = _patch_token_response(monkeypatch, {"access_token": "new", "expires_in": 3600})
        outcome = await refresh.refresh_credential(
            store,
            row=store.row,
            policy=EgressPolicy(),  # type: ignore[arg-type]
        )
        assert outcome.refreshed
        assert len(seen) == 1
        # Negotiated as basic, so the secret travels in the header and not in
        # the body -- the mechanism the server agreed to, not a second one.
        credentials = base64.b64decode(
            seen[0].headers()["authorization"].removeprefix("Basic ")
        ).decode()
        assert credentials == "our-client:s3cret"
        assert "client_secret" not in seen[0].form()

    @pytest.mark.asyncio
    async def test_a_refresh_fences_its_write_on_what_it_claimed(self, monkeypatch) -> None:
        """The callback fence, seen from the other side."""
        store = FakeStore(_row(oauth_generation=3, config_revision=5))
        _patch_token_response(monkeypatch, {"access_token": "new-access", "expires_in": 3600})
        outcome = await refresh.refresh_credential(
            store,
            row=store.row,
            policy=EgressPolicy(),  # type: ignore[arg-type]
        )
        # The ordinary case first: renewed and stored, through the cipher both ways.
        assert outcome.refreshed
        cipher = mcp_cipher(_KEY)
        write = store.writes[0]
        assert cipher.decrypt(write["access_token_ciphertext"]) == "new-access"
        assert write["expected_refresh_generation"] == 1
        assert write["expected_oauth_generation"] == 3
        assert write["expected_config_revision"] == 5

        store = FakeStore(_row(oauth_generation=3, config_revision=5))

        async def post_that_reauthorizes(request: Any, *, policy: Any) -> dict[str, Any]:
            # A newer flow finishes while this refresh is still on the network.
            store.row["oauth_generation"] = 4
            store.row["access_token_ciphertext"] = cipher.encrypt("callback-access")
            store.row["credential_version"] = int(store.row["credential_version"]) + 1
            return {"access_token": "stale-access", "expires_in": 3600}

        monkeypatch.setattr(refresh, "_post", post_that_reauthorizes)
        with pytest.raises(refresh.RefreshRefused):
            await refresh.refresh_credential(
                store,
                row=store.row,
                policy=EgressPolicy(),  # type: ignore[arg-type]
            )
        assert cipher.decrypt(store.row["access_token_ciphertext"]) == "callback-access"

    @pytest.mark.asyncio
    async def test_a_refresh_does_not_overwrite_a_callback_that_lands_first(
        self, monkeypatch
    ) -> None:
        """A flow already started when the refresh claimed shares its generation."""
        store = FakeStore(_row(oauth_generation=3, config_revision=5))
        cipher = mcp_cipher(_KEY)

        async def post_while_a_callback_lands(request: Any, *, policy: Any) -> dict[str, Any]:
            store.row["access_token_ciphertext"] = cipher.encrypt("callback-access")
            store.row["credential_version"] = int(store.row["credential_version"]) + 1
            return {"access_token": "stale-access", "expires_in": 3600}

        monkeypatch.setattr(refresh, "_post", post_while_a_callback_lands)
        with pytest.raises(refresh.RefreshRefused):
            await refresh.refresh_credential(
                store,
                row=store.row,
                policy=EgressPolicy(),  # type: ignore[arg-type]
            )
        assert cipher.decrypt(store.row["access_token_ciphertext"]) == "callback-access"

    @pytest.mark.asyncio
    async def test_an_issuer_that_rotates_once_keeps_the_stored_token_when_none_arrives(
        self, monkeypatch
    ) -> None:
        """An omission is "keep the one you have", not "it is dead"."""
        store = FakeStore(_row(refresh_rotates=True))
        _patch_token_response(monkeypatch, {"access_token": "new"})
        outcome = await refresh.refresh_credential(
            store,
            row=store.row,
            policy=EgressPolicy(),  # type: ignore[arg-type]
        )
        assert outcome.refreshed is True
        assert store.writes[0]["refresh_rotates"] is True
        # The stored token is kept, so the write still carries one.
        assert store.writes[0]["refresh_token_ciphertext"]

    @pytest.mark.asyncio
    async def test_a_disconnect_during_a_refresh_is_not_undone(self, monkeypatch) -> None:
        """The owner removed the credential; their decision wins."""
        store = FakeStore(_row())

        async def post_while_the_owner_disconnects(request: Any, *, policy: Any) -> dict[str, Any]:
            # A disconnect clears the tokens and moves the epoch the refresh claimed.
            store.row.update(
                access_token_ciphertext=None,
                refresh_token_ciphertext=None,
                authorization_epoch=int(store.row["authorization_epoch"]) + 1,
            )
            return {"access_token": "new", "expires_in": 60}

        monkeypatch.setattr(refresh, "_post", post_while_the_owner_disconnects)
        with pytest.raises(refresh.RefreshRefused):
            await refresh.refresh_credential(
                store,
                row=store.row,
                policy=EgressPolicy(),  # type: ignore[arg-type]
            )
        assert store.row["access_token_ciphertext"] is None
        assert store.row["refresh_token_ciphertext"] is None

    @pytest.mark.asyncio
    async def test_a_connection_with_no_recorded_token_endpoint_is_refused(self) -> None:
        """Guessing one from the issuer's origin is right often enough to hurt."""
        store = FakeStore(_row(token_endpoint=None))
        with pytest.raises(refresh.RefreshRefused) as raised:
            await refresh.refresh_credential(
                store,
                row=store.row,
                policy=EgressPolicy(),  # type: ignore[arg-type]
            )
        assert raised.value.kind == "protocol_incompatible"

    @pytest.mark.asyncio
    async def test_an_expired_connection_with_no_refresh_token_says_reconnect(self) -> None:
        """There is nothing to try, and "expired" is what the user can act on."""
        store = FakeStore(_row(refresh_token_ciphertext=None, expires_at=datetime.now(UTC)))
        with pytest.raises(refresh.RefreshRefused):
            await refresh.refresh_credential(
                store,
                row=store.row,
                policy=EgressPolicy(),  # type: ignore[arg-type]
            )


class TestTheLeaseAfterANetworkFailure:
    """What a transport failure does to the claim, through the real ``_post``."""

    @pytest.mark.asyncio
    async def test_a_connection_that_never_opened_releases_the_lease(self, monkeypatch) -> None:
        """Nothing was sent, so nothing rotated: the next call may retry."""
        import httpx

        store = FakeStore(_row(token_endpoint=_LOOPBACK_TOKEN_ENDPOINT))
        _client_that_fails(monkeypatch, httpx.ConnectError("connection refused"))
        with pytest.raises(refresh.RefreshRefused) as raised:
            await refresh.refresh_credential(store, row=store.row, policy=_ALLOW_LOOPBACK)
        assert not raised.value.uncertain
        assert raised.value.kind == "unreachable"
        assert store.released == [1]
        assert store.leased == set()

    @pytest.mark.asyncio
    async def test_a_timeout_after_the_request_left_keeps_the_lease(self, monkeypatch) -> None:
        """The token may already have rotated, so nobody retries at once."""
        import httpx

        store = FakeStore(_row(token_endpoint=_LOOPBACK_TOKEN_ENDPOINT))
        _client_that_fails(monkeypatch, httpx.ReadTimeout("timed out"))
        with pytest.raises(refresh.RefreshRefused) as raised:
            await refresh.refresh_credential(store, row=store.row, policy=_ALLOW_LOOPBACK)
        assert raised.value.uncertain
        assert store.released == []
        assert store.leased == {1}
        # And the lease is what the next caller meets, rather than the network.
        outcome = await refresh.refresh_credential(store, row=store.row, policy=_ALLOW_LOOPBACK)
        assert outcome.contended

    @pytest.mark.asyncio
    async def test_an_answer_that_trickles_ends_while_the_lease_is_held(self, monkeypatch) -> None:
        """httpx's timeout is per read, so a trickled answer never trips it."""
        import asyncio

        import httpx

        class _Trickle(httpx.AsyncByteStream):
            async def __aiter__(self) -> Any:
                yield b'{"access_token": "'
                while True:
                    await asyncio.sleep(0.01)
                    yield b"x"

            async def aclose(self) -> None:
                pass

        real_client = httpx.AsyncClient

        def factory(**kwargs: Any) -> Any:
            kwargs.pop("transport", None)
            return real_client(
                transport=httpx.MockTransport(
                    lambda request: httpx.Response(200, stream=_Trickle())
                ),
                **kwargs,
            )

        monkeypatch.setattr(httpx, "AsyncClient", factory)
        monkeypatch.setattr(refresh, "REFRESH_EXCHANGE_SECONDS", 0.2)
        store = FakeStore(_row(token_endpoint=_LOOPBACK_TOKEN_ENDPOINT))
        with pytest.raises(refresh.RefreshRefused) as raised:
            await asyncio.wait_for(
                refresh.refresh_credential(store, row=store.row, policy=_ALLOW_LOOPBACK),
                timeout=5,
            )
        assert raised.value.uncertain
        assert store.released == []
        assert store.leased == {1}

    @pytest.mark.asyncio
    async def test_a_resolver_that_does_not_answer_in_time_releases_the_lease(
        self, monkeypatch
    ) -> None:
        """The deadline covers resolution too, and nothing was sent before it."""
        import asyncio
        import socket
        import threading

        over = threading.Event()
        monkeypatch.setattr(socket, "getaddrinfo", lambda *_args, **_kwargs: over.wait(20))
        monkeypatch.setattr(refresh, "REFRESH_EXCHANGE_SECONDS", 0.05)
        store = FakeStore(_row(token_endpoint="https://slow-resolver.example/token"))
        try:
            with pytest.raises(refresh.RefreshRefused) as raised:
                await asyncio.wait_for(
                    refresh.refresh_credential(store, row=store.row, policy=EgressPolicy()),
                    timeout=5,
                )
        finally:
            over.set()
        assert not raised.value.uncertain
        assert raised.value.kind == "unreachable"
        assert store.released == [1]

    def test_the_exchange_ends_before_the_lease_does(self) -> None:
        """The margin is what the fenced write after the exchange runs in."""
        assert 0 < refresh.REFRESH_EXCHANGE_SECONDS < refresh.REFRESH_LEASE_SECONDS

    @pytest.mark.asyncio
    async def test_an_answered_refusal_releases_the_lease(self, monkeypatch) -> None:
        """The other side of the line: the endpoint answered, and said no."""
        store = FakeStore(_row(token_endpoint=_LOOPBACK_TOKEN_ENDPOINT))
        _client_that_answers(monkeypatch, status_code=400, text='{"error": "invalid_grant"}')
        with pytest.raises(refresh.RefreshRefused) as raised:
            await refresh.refresh_credential(store, row=store.row, policy=_ALLOW_LOOPBACK)
        assert not raised.value.uncertain
        assert raised.value.kind == "needs_authorization"
        assert "invalid_grant" in str(raised.value)
        assert store.released == [1]
        # And the row is claimable again: a refused attempt is not a lock.
        _patch_token_response(monkeypatch, {"access_token": "new-access", "expires_in": 3600})
        outcome = await refresh.refresh_credential(
            store,
            row=store.row,
            policy=_ALLOW_LOOPBACK,
        )
        assert outcome.refreshed

    @pytest.mark.parametrize(
        ("status", "body"),
        [
            (502, '{"error": "bad_gateway"}'),
            (400, '{"error": "bad_gateway"}'),
            (400, "[" * 100_000),
            (200, "[]"),
            (200, '{"refresh_token": "rotated"}'),
            (200, "<html>not json</html>"),
        ],
        ids=[
            "bad-gateway",
            "unnamed-4xx",
            "nested-4xx",
            "non-object",
            "no-access-token",
            "not-json",
        ],
    )
    @pytest.mark.asyncio
    async def test_a_response_that_proves_nothing_keeps_the_lease(
        self, status: int, body: str, monkeypatch
    ) -> None:
        """A status code is not a refusal, and an answer is not a credential."""
        store = FakeStore(_row(token_endpoint=_LOOPBACK_TOKEN_ENDPOINT))
        _client_that_answers(monkeypatch, status_code=status, text=body)
        with pytest.raises(refresh.RefreshRefused) as raised:
            await refresh.refresh_credential(store, row=store.row, policy=_ALLOW_LOOPBACK)
        assert raised.value.uncertain
        assert store.released == []
        assert store.leased == {1}
        # The lease, not the network, is what the next caller meets.
        second = await refresh.refresh_credential(store, row=store.row, policy=_ALLOW_LOOPBACK)
        assert second.contended

    @pytest.mark.asyncio
    async def test_a_target_the_policy_refuses_releases_the_lease(self, monkeypatch) -> None:
        """Refused before the socket: certain, so the lease goes straight back."""
        store = FakeStore(_row(token_endpoint=_LOOPBACK_TOKEN_ENDPOINT))
        with pytest.raises(refresh.RefreshRefused) as raised:
            # The default policy refuses a loopback target, and does so before
            # anything is dialled.
            await refresh.refresh_credential(store, row=store.row, policy=EgressPolicy())
        assert raised.value.kind == "blocked_target"
        assert not raised.value.uncertain
        assert store.released == [1]

    @pytest.mark.asyncio
    async def test_with_no_policy_given_the_deployments_protected_blocks_are_refused(
        self, monkeypatch
    ) -> None:
        """A token endpoint there is never sent the refresh token."""
        import socket

        def protected_address(_host: str, port: Any, **_kwargs: Any) -> Any:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

        monkeypatch.setenv("AGENT_EGRESS_PROTECTED_CIDRS", "93.184.216.0/24")
        monkeypatch.setattr(socket, "getaddrinfo", protected_address)
        store = FakeStore(_row())
        with pytest.raises(refresh.RefreshRefused, match="this deployment protects") as raised:
            await refresh.refresh_credential(store, row=store.row)
        assert raised.value.kind == "blocked_target"
        assert store.released == [1]


class TestEnsureFresh:
    """The one entry point callers should use."""

    @pytest.mark.asyncio
    async def test_a_fresh_credential_costs_nothing(self, monkeypatch) -> None:
        """No claim, no request: the common case is a dictionary read."""
        store = FakeStore(_row(expires_at=datetime.now(UTC) + timedelta(hours=1)))
        row = await refresh.ensure_fresh(store, row=store.row)  # type: ignore[arg-type]
        assert store.claims == 0
        assert row["id"] == 7

    @pytest.mark.asyncio
    async def test_a_contended_refresh_returns_what_is_there_now(self, monkeypatch) -> None:
        """Re-reading beats waiting: the other instance's write is newer."""
        store = FakeStore(_row(credential_version=9))
        row = await refresh.ensure_fresh(
            store,
            row=_row(credential_version=8),  # type: ignore[arg-type]
        )
        assert row["credential_version"] == 9

    @pytest.mark.asyncio
    async def test_an_expired_token_waits_for_the_existing_refresher(self, monkeypatch):
        import asyncio

        store = FakeStore(
            _row(
                expires_at=datetime.now(UTC) - timedelta(seconds=1),
                refresh_lease_expires_at=datetime.now(UTC) + timedelta(seconds=60),
            )
        )
        store.leased.add(0)
        # The wait polls at most every lease-remaining seconds; a short lease keeps it quick.
        monkeypatch.setattr(refresh, "REFRESH_LEASE_SECONDS", 0.05)
        read = asyncio.Event()
        original = store.get_mcp_connection

        async def get(**kwargs):
            read.set()
            return await original(**kwargs)

        monkeypatch.setattr(store, "get_mcp_connection", get)
        task = asyncio.create_task(refresh.ensure_fresh(store, row=dict(store.row)))
        await asyncio.wait_for(read.wait(), 30)
        assert not task.done()
        store.row.update(
            access_token_ciphertext=mcp_cipher(_KEY).encrypt("fresh-access"),
            expires_at=datetime.now(UTC) + timedelta(hours=1),
            credential_version=5,
            refresh_lease_expires_at=None,
        )
        row = await asyncio.wait_for(task, 30)
        assert mcp_cipher(_KEY).decrypt(row["access_token_ciphertext"]) == "fresh-access"
        assert store.claims == 1
        assert store.writes == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize("change", ["expired-lease", "timeout", "disabled"])
    async def test_an_expired_contended_token_is_never_returned(self, monkeypatch, change):
        store = FakeStore(
            _row(
                credential_version=5,
                expires_at=datetime.now(UTC) - timedelta(seconds=1),
            )
        )
        if change == "expired-lease":
            store.row["refresh_lease_expires_at"] = datetime.now(UTC) - timedelta(seconds=1)
        elif change == "timeout":
            monkeypatch.setattr(refresh, "REFRESH_LEASE_SECONDS", 0.01)
            store.row["refresh_lease_expires_at"] = datetime.now(UTC) + timedelta(seconds=60)
        elif change == "disabled":
            store.row["status"] = "disabled"
        with pytest.raises(refresh.RefreshRefused):
            await refresh.ensure_fresh(store, row={**store.row, "credential_version": 4})
        assert store.claims == 1
        assert store.writes == []

    @pytest.mark.asyncio
    async def test_cancelling_a_refresh_wait_does_not_release_another_workers_lease(self):
        import asyncio

        store = FakeStore(
            _row(
                expires_at=datetime.now(UTC) - timedelta(seconds=1),
                refresh_lease_expires_at=datetime.now(UTC) + timedelta(seconds=60),
            )
        )
        store.leased.add(0)
        task = asyncio.create_task(refresh.ensure_fresh(store, row=dict(store.row)))
        await asyncio.sleep(0)
        assert not task.done()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert store.leased == {0}
        assert store.released == []
        assert store.claims == 1


class TestARefreshIsNotItsCallers:
    """It runs in a task of its own: the issuer replaces the refresh token before it answers."""

    @pytest.mark.asyncio
    async def test_a_caller_that_leaves_does_not_lose_the_replaced_refresh_token(
        self, monkeypatch
    ) -> None:
        """A tool call is cancelled when its CLI disconnects."""
        issuer = RotatingIssuer(monkeypatch)
        store = FakeStore(_row())
        call = asyncio.create_task(refresh.ensure_fresh(store, row=dict(store.row)))
        await asyncio.wait_for(issuer.spent.wait(), 30)
        call.cancel()
        with pytest.raises(asyncio.CancelledError):
            await call

        issuer.answer.set()
        await asyncio.wait_for(refresh.drain_refreshes(), 30)

        assert _stored(store, "refresh_token_ciphertext") == issuer.valid == "new-refresh-1"
        # So the connection still refreshes, once the new token is due in turn.
        store.row["expires_at"] = datetime.now(UTC)
        row = await refresh.ensure_fresh(store, row=dict(store.row))
        assert mcp_cipher(_KEY).decrypt(row["access_token_ciphertext"]) == "new-access-2"

    @pytest.mark.asyncio
    async def test_calls_at_the_same_time_share_one_refresh(self, monkeypatch) -> None:
        """None is handed the old token, which an issuer may retire with the refresh."""
        issuer = RotatingIssuer(monkeypatch)
        store = FakeStore(_row())
        calls = [
            asyncio.create_task(refresh.ensure_fresh(store, row=dict(store.row))) for _ in range(3)
        ]
        await asyncio.wait_for(issuer.spent.wait(), 30)
        done, _ = await asyncio.wait(calls, timeout=0.05)
        assert not done
        issuer.answer.set()

        rows = await asyncio.wait_for(asyncio.gather(*calls), 30)

        cipher = mcp_cipher(_KEY)
        assert [cipher.decrypt(row["access_token_ciphertext"]) for row in rows] == [
            "new-access-1"
        ] * 3
        assert issuer.presented == ["old-refresh"]

    @pytest.mark.asyncio
    async def test_a_failed_refresh_leaves_the_stored_token_in_use_until_its_end(
        self, monkeypatch
    ) -> None:
        """A refresh starts two minutes early, so its failure alone fails no call."""
        import httpx

        store = FakeStore(_row(token_endpoint=_LOOPBACK_TOKEN_ENDPOINT))
        _client_that_fails(monkeypatch, httpx.ConnectError("connection refused"))
        calls = [
            refresh.ensure_fresh(store, row=dict(store.row), policy=_ALLOW_LOOPBACK)
            for _ in range(2)
        ]
        for row in await asyncio.gather(*calls):
            assert mcp_cipher(_KEY).decrypt(row["access_token_ciphertext"]) == "old-access"

        store.row["expires_at"] = datetime.now(UTC)
        with pytest.raises(refresh.RefreshRefused) as raised:
            await refresh.ensure_fresh(store, row=dict(store.row), policy=_ALLOW_LOOPBACK)
        assert raised.value.kind == "unreachable"

    @pytest.mark.asyncio
    async def test_a_refused_grant_is_reported_while_the_stored_token_still_serves(
        self, monkeypatch
    ) -> None:
        """Only its owner can mend it, so a Test that passed would hide it until the token ends."""
        store = FakeStore(_row(token_endpoint=_LOOPBACK_TOKEN_ENDPOINT))
        _client_that_answers(monkeypatch, status_code=400, text='{"error": "invalid_grant"}')
        row = dict(store.row)
        with pytest.raises(refresh.RefreshRefused, match="invalid_grant"):
            await refresh.ensure_fresh(store, row=row, policy=_ALLOW_LOOPBACK)

        # Unless the grant refused is one its owner has replaced since.
        store.row.update(
            access_token_ciphertext=mcp_cipher(_KEY).encrypt("callback-access"),
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
        claim = store.claim_mcp_refresh

        async def claim_then_sign_in(**kwargs: Any) -> dict[str, Any] | None:
            claimed = await claim(**kwargs)
            store.row["credential_version"] += 1
            return claimed

        monkeypatch.setattr(store, "claim_mcp_refresh", claim_then_sign_in)
        current = await refresh.ensure_fresh(store, row=row, policy=_ALLOW_LOOPBACK)
        assert mcp_cipher(_KEY).decrypt(current["access_token_ciphertext"]) == "callback-access"

    @pytest.mark.parametrize("contended", [False, True])
    @pytest.mark.asyncio
    async def test_a_test_puts_no_refresh_off(self, monkeypatch, contended: bool) -> None:
        """A refusal without a known name may be a grant that has ended."""
        store = FakeStore(_row(token_endpoint=_LOOPBACK_TOKEN_ENDPOINT))
        _client_that_answers(monkeypatch, status_code=200, text='{"error": "token_revoked"}')
        if contended:
            store.leased.add(0)
        row = dict(store.row)
        with pytest.raises(refresh.RefreshRefused) as raised:
            await refresh.ensure_fresh(store, row=row, policy=_ALLOW_LOOPBACK, put_off=False)
        assert raised.value.may_pass
        current = await refresh.ensure_fresh(store, row=row, policy=_ALLOW_LOOPBACK)
        assert mcp_cipher(_KEY).decrypt(current["access_token_ciphertext"]) == "old-access"

    @pytest.mark.asyncio
    async def test_a_disconnect_during_a_refresh_refuses_every_caller(self, monkeypatch) -> None:
        """The old token's remaining time is not a reason to use it."""
        issuer = RotatingIssuer(monkeypatch)
        store = FakeStore(_row())
        calls = [
            asyncio.create_task(refresh.ensure_fresh(store, row=dict(store.row))) for _ in range(2)
        ]
        await asyncio.wait_for(issuer.spent.wait(), 30)
        store.row.update(
            status="disabled",
            deleted_at=datetime.now(UTC),
            authorization_epoch=int(store.row["authorization_epoch"]) + 1,
        )
        issuer.answer.set()
        outcomes = await asyncio.gather(*calls, return_exceptions=True)
        assert [type(outcome) for outcome in outcomes] == [refresh.RefreshRefused] * 2

    @pytest.mark.asyncio
    async def test_shutdown_waits_a_lease_and_no_longer(self, monkeypatch) -> None:
        """No write of a refresh succeeds after its lease, so waiting on would keep nothing."""
        issuer = RotatingIssuer(monkeypatch)
        monkeypatch.setattr(refresh, "REFRESH_LEASE_SECONDS", 0.05)
        store = FakeStore(_row(expires_at=datetime.now(UTC)))
        call = asyncio.create_task(refresh.ensure_fresh(store, row=dict(store.row)))
        await asyncio.wait_for(issuer.spent.wait(), 30)

        await asyncio.wait_for(refresh.drain_refreshes(), 1)

        assert not call.done()
        # The loop's end cancels it. Its caller sees a refusal, not a cancellation of its own.
        refresh._refreshes.tasks["7"].cancel()
        with pytest.raises(refresh.RefreshRefused) as raised:
            await call
        assert raised.value.uncertain
        assert store.leased == {1}


class TestTheWriteAfterTheExchange:
    """The issuer has replaced the refresh token by then, so only this write can keep it."""

    @pytest.fixture(autouse=True)
    def _short_pauses(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(refresh, "_WRITE_PAUSE_SECONDS", (0.001, 0.002))

    @staticmethod
    def _issue(monkeypatch: pytest.MonkeyPatch) -> None:
        _patch_token_response(
            monkeypatch,
            {"access_token": "new-access", "refresh_token": "new-refresh", "expires_in": 3600},
        )

    @pytest.mark.asyncio
    async def test_a_write_that_fails_is_tried_again(self, monkeypatch, caplog) -> None:
        self._issue(monkeypatch)
        store = FakeStore(_row())
        write, failures = (
            store.set_mcp_credential,
            [ConnectionResetError("db-host"), TimeoutError()],
        )

        async def fail_then_write(**kwargs: Any) -> bool:
            if failures:
                raise failures.pop(0)
            return await write(**kwargs)

        monkeypatch.setattr(store, "set_mcp_credential", fail_then_write)
        outcome = await refresh.refresh_credential(store, row=dict(store.row))

        assert outcome.refreshed
        assert _stored(store, "refresh_token_ciphertext") == "new-refresh"
        logged = [r for r in caplog.records if r.message == "agent_mcp_refresh_write_failed"]
        assert [(r.connection_id, r.error_type, r.gives_up) for r in logged] == [
            (7, "ConnectionResetError", False),
            (7, "TimeoutError", False),
        ]
        # Neither the failure's own text nor a token.
        assert not any(text in str(vars(r)) for r in logged for text in ("db-host", "new-"))

    @pytest.mark.asyncio
    async def test_a_write_whose_answer_was_lost_counts(self, monkeypatch) -> None:
        self._issue(monkeypatch)
        store = FakeStore(_row())
        write = store.set_mcp_credential

        async def write_then_fail(**kwargs: Any) -> bool:
            if await write(**kwargs):
                raise ConnectionResetError
            return False

        monkeypatch.setattr(store, "set_mcp_credential", write_then_fail)
        assert (await refresh.refresh_credential(store, row=dict(store.row))).refreshed
        assert _stored(store, "refresh_token_ciphertext") == "new-refresh"

    @pytest.mark.asyncio
    async def test_a_write_that_keeps_failing_ends_with_the_lease(
        self, monkeypatch, caplog
    ) -> None:
        self._issue(monkeypatch)
        monkeypatch.setattr(refresh, "REFRESH_LEASE_SECONDS", 0.05)
        store = FakeStore(_row())

        async def fail(**kwargs: Any) -> bool:
            raise ConnectionResetError

        monkeypatch.setattr(store, "set_mcp_credential", fail)
        with pytest.raises(refresh.RefreshRefused) as raised:
            await asyncio.wait_for(refresh.refresh_credential(store, row=dict(store.row)), 1)
        assert raised.value.uncertain
        assert store.released == []
        assert [
            r.gives_up for r in caplog.records if r.message == "agent_mcp_refresh_write_failed"
        ][-2:] == [False, True]

    @pytest.mark.parametrize(
        "revision", ["oauth_generation", "authorization_epoch", "config_revision"]
    )
    @pytest.mark.asyncio
    async def test_an_owner_who_keeps_the_credential_does_not_lose_it(
        self, monkeypatch, revision: str
    ) -> None:
        """A sign-in started and left, the connection turned off, the same address saved again."""
        issuer = RotatingIssuer(monkeypatch)
        store = FakeStore(_row())
        call = asyncio.create_task(refresh.refresh_credential(store, row=dict(store.row)))
        await asyncio.wait_for(issuer.spent.wait(), 30)
        store.row[revision] += 1
        issuer.answer.set()

        assert (await asyncio.wait_for(call, 30)).refreshed
        assert _stored(store, "refresh_token_ciphertext") == issuer.valid


class TestARefusedGrant:
    """The token endpoint's own refusal shows the connection as needing a sign-in."""

    @staticmethod
    async def _refused(monkeypatch: pytest.MonkeyPatch, store: FakeStore, **answer: Any) -> Any:
        _client_that_answers(monkeypatch, **answer)
        with pytest.raises(refresh.RefreshRefused) as raised:
            await refresh.refresh_credential(store, row=dict(store.row), policy=_ALLOW_LOOPBACK)
        return raised.value

    @pytest.mark.parametrize(
        ("status", "error"),
        [(400, "invalid_grant"), (401, "invalid_client"), (200, "bad_refresh_token")],
        ids=["grant-ended", "client-forgotten", "github"],
    )
    @pytest.mark.asyncio
    async def test_it_is_stored_and_the_lease_given_back(
        self, monkeypatch, status: int, error: str
    ) -> None:
        store = FakeStore(_row(token_endpoint=_LOOPBACK_TOKEN_ENDPOINT))
        refusal = await self._refused(
            monkeypatch, store, status_code=status, text=f'{{"error": "{error}"}}'
        )
        assert not refusal.uncertain
        assert (store.row["status"], store.row["error_kind"]) == ("error", "needs_authorization")
        assert store.row["error_detail"] == f"the token endpoint answered {status} ({error})"
        assert store.released == [1]

    @pytest.mark.parametrize(
        ("status", "text"),
        [
            (503, '{"error": "invalid_grant"}'),
            (429, "slow down"),
            (429, '{"error": "invalid_grant"}'),
            (408, '{"error": "invalid_request"}'),
            (400, "<html>"),
            # The deployment's own client, which no owner can mend.
            (200, '{"error": "incorrect_client_credentials"}'),
        ],
        ids=[
            "outage",
            "rate-limited",
            "rate-limited-with-a-name",
            "timed-out-with-a-name",
            "not-json",
            "github-client",
        ],
    )
    @pytest.mark.asyncio
    async def test_no_other_answer_changes_the_status(
        self, monkeypatch, status: int, text: str
    ) -> None:
        store = FakeStore(_row(token_endpoint=_LOOPBACK_TOKEN_ENDPOINT))
        refusal = await self._refused(monkeypatch, store, status_code=status, text=text)
        assert refusal.uncertain
        assert store.row["status"] == "active"

    @pytest.mark.parametrize(
        "error", ["invalid_request", "invalid_scope", "invalid_target", "unsupported_grant_type"]
    )
    @pytest.mark.asyncio
    async def test_a_refusal_of_the_request_alone_is_not_stored(
        self, monkeypatch, error: str
    ) -> None:
        """It says nothing about the grant. The issuer did refuse it, so the lease is given back."""
        store = FakeStore(_row(token_endpoint=_LOOPBACK_TOKEN_ENDPOINT))
        refusal = await self._refused(
            monkeypatch, store, status_code=400, text=f'{{"error": "{error}"}}'
        )
        assert isinstance(refusal, refresh.RequestRefused)
        assert not refusal.uncertain
        assert store.row["status"] == "active"
        assert store.released == [1]

    @pytest.mark.parametrize(
        "revision",
        ["credential_version", "authorization_epoch", "config_revision", "capability_revision"],
    )
    @pytest.mark.asyncio
    async def test_a_refresh_that_lost_a_race_marks_nothing(
        self, monkeypatch, revision: str
    ) -> None:
        """The credential stored now is not the one the issuer refused."""
        store = FakeStore(_row(token_endpoint=_LOOPBACK_TOKEN_ENDPOINT))
        claim = store.claim_mcp_refresh

        async def claim_then_change(**kwargs: Any) -> dict[str, Any] | None:
            claimed = await claim(**kwargs)
            store.row[revision] += 1
            return claimed

        monkeypatch.setattr(store, "claim_mcp_refresh", claim_then_change)
        await self._refused(monkeypatch, store, status_code=400, text='{"error": "invalid_grant"}')
        assert store.row["status"] == "active"

    @pytest.mark.asyncio
    async def test_a_status_that_cannot_be_stored_hides_no_refusal(
        self, monkeypatch, caplog
    ) -> None:
        store = FakeStore(_row(token_endpoint=_LOOPBACK_TOKEN_ENDPOINT))

        async def fail(**kwargs: Any) -> bool:
            raise ConnectionResetError

        monkeypatch.setattr(store, "set_mcp_connection_status", fail)
        refusal = await self._refused(
            monkeypatch, store, status_code=400, text='{"error": "invalid_grant"}'
        )
        assert "invalid_grant" in str(refusal)
        assert store.released == [1]
        assert "agent_mcp_grant_refused_not_stored" in caplog.messages


class TestATokenItsServerRefused:
    """An issuer need not say when a token ends, so the server's 401 is what shows it."""

    @staticmethod
    async def _renew(store: FakeStore) -> Any:
        return await refresh.renew_refused(store, connection_id=7, credential_version=4)

    @pytest.mark.parametrize(
        ("cause", "refused"),
        [
            (TransportError("rejected", status=401), True),
            (TransportError("rejected", status=403), False),
            (TransportError("the server could not be reached"), False),
            (None, False),
        ],
        ids=["401", "403", "unreachable", "no-cause"],
    )
    def test_only_a_401_is_a_refusal_of_the_token(self, cause: Any, refused: bool) -> None:
        error = HostError("rejected", kind="needs_authorization")
        error.__cause__ = cause
        assert refresh.token_refused(error) is refused

    @pytest.mark.asyncio
    async def test_it_is_renewed_once_for_every_call_it_refused(self, monkeypatch) -> None:
        issuer = RotatingIssuer(monkeypatch)
        issuer.answer.set()
        store = FakeStore(_row(expires_at=None))
        rows = await asyncio.gather(self._renew(store), self._renew(store))
        # A call whose 401 arrives after that finds the renewed token.
        rows.append(await self._renew(store))
        tokens = {mcp_cipher(_KEY).decrypt(row["access_token_ciphertext"]) for row in rows}
        assert tokens == {"new-access-1"}
        assert issuer.presented == ["old-refresh"]

    @pytest.mark.parametrize(
        "overrides",
        [
            {"expires_at": datetime.now(UTC) + timedelta(hours=1)},
            {"refresh_token_ciphertext": None},
            {"auth_kind": "static"},
            {"status": "disabled"},
        ],
        ids=["known-end", "no-refresh-token", "static", "disconnected"],
    )
    @pytest.mark.asyncio
    async def test_nothing_else_is_renewed(self, monkeypatch, overrides: dict[str, Any]) -> None:
        issuer = RotatingIssuer(monkeypatch)
        store = FakeStore(_row(**{"expires_at": None, **overrides}))
        assert await self._renew(store) is None
        assert (issuer.presented, store.claims) == ([], 0)

    @pytest.mark.asyncio
    async def test_a_token_just_renewed_for_a_refusal_is_not_renewed_again(
        self, monkeypatch
    ) -> None:
        """A server that refuses every token must not spend a refresh token on every call."""
        issuer = RotatingIssuer(monkeypatch)
        issuer.answer.set()
        store = FakeStore(_row(expires_at=None))

        async def refused() -> Any:
            version = store.row["credential_version"]
            row = await refresh.renew_refused(store, connection_id=7, credential_version=version)
            store.row["expires_at"] = None  # This issuer never names an end.
            return row

        assert await refused() is not None
        assert [await refused() for _ in range(5)] == [None] * 5
        assert len(issuer.presented) == 1
        # After a while the renewed token may have ended by itself.
        refresh._refused_renewals[7] -= refresh.REFUSED_RENEWAL_SECONDS
        assert await refused() is not None
        assert len(issuer.presented) == 2

    @pytest.mark.asyncio
    async def test_two_processes_do_not_undo_each_others_limit(self, monkeypatch) -> None:
        """Each one renews once, though it finds the other's token and not its own."""
        issuer = RotatingIssuer(monkeypatch)
        issuer.answer.set()
        store = FakeStore(_row(expires_at=None))
        memories: list[dict[int, float]] = [{}, {}]
        for call in range(10):
            monkeypatch.setattr(refresh, "_refused_renewals", memories[call % 2])
            version = store.row["credential_version"]
            await refresh.renew_refused(store, connection_id=7, credential_version=version)
            store.row["expires_at"] = None  # This issuer never names an end.
        assert len(issuer.presented) == 2

    @pytest.mark.asyncio
    async def test_a_refresh_that_fails_returns_no_refused_token(self, monkeypatch) -> None:
        import httpx

        store = FakeStore(_row(expires_at=None, token_endpoint=_LOOPBACK_TOKEN_ENDPOINT))
        monkeypatch.setattr(refresh, "protected_policy", lambda: _ALLOW_LOOPBACK)
        _client_that_fails(monkeypatch, httpx.ConnectError("connection refused"))
        for _ in range(2):
            with pytest.raises(refresh.RefreshRefused) as raised:
                await self._renew(store)
            assert raised.value.may_pass

    @pytest.mark.asyncio
    async def test_a_refresh_that_ended_without_an_answer_is_not_waited_for(
        self, monkeypatch
    ) -> None:
        """Its lease runs on for a minute, but nothing comes of it."""
        store = FakeStore(_row(expires_at=None, token_endpoint=_LOOPBACK_TOKEN_ENDPOINT))
        monkeypatch.setattr(refresh, "protected_policy", lambda: _ALLOW_LOOPBACK)
        _client_that_answers(monkeypatch, status_code=502, text="bad gateway")
        with pytest.raises(refresh.RefreshRefused, match="502"):
            await self._renew(store)
        store.row["refresh_lease_expires_at"] = datetime.now(UTC) + timedelta(minutes=1)
        with pytest.raises(refresh.RefreshRefused, match="try again in a minute") as raised:
            await asyncio.wait_for(self._renew(store), 0.5)
        assert raised.value.may_pass

    @pytest.mark.asyncio
    async def test_another_workers_refresh_is_waited_for(self, monkeypatch) -> None:
        store = FakeStore(
            _row(expires_at=None, refresh_lease_expires_at=datetime.now(UTC) + timedelta(minutes=1))
        )
        store.leased.add(0)
        call = asyncio.create_task(self._renew(store))
        done, _ = await asyncio.wait({call}, timeout=0.05)
        assert not done
        store.row["access_token_ciphertext"] = mcp_cipher(_KEY).encrypt("their-access")
        store.row["credential_version"] += 1
        row = await asyncio.wait_for(call, 30)
        assert mcp_cipher(_KEY).decrypt(row["access_token_ciphertext"]) == "their-access"
