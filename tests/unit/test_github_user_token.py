"""Keeping a user's GitHub token usable: when it is renewed, and by whom.

A GitHub App's refresh token works once. Two callers renewing the same token
would spend it twice, and GitHub would refuse the second — destroying the
connection both were keeping. These pin the lease that prevents that, and what
each caller does when it does not hold it. Shutdown waits, within a bound, for
a renewal in flight.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

import cloud_agent.source_control.github_app as github_app
import cloud_agent.source_control.github_user_token as github_user_token
from cloud_agent.settings import number_setting
from cloud_agent.source_control.github_app import (
    AppConfig,
    GitHubAppCredentials,
    GitHubAppError,
    UserAuthorizationRevoked,
    UserTokens,
)
from cloud_agent.source_control.github_user_token import (
    LiveUserToken,
    UserTokenUnavailable,
    user_access_token,
)
from cloud_agent.source_control.source_control import SourceControlCipher

_USER = "user-owner"
_OTHER = "user-other"


class _App:
    """The App's refresh endpoint, counted."""

    def __init__(self, *, refused: bool = False, request_timeout_s: float = 30.0) -> None:
        self.cipher = SourceControlCipher("test-source-control-key")
        self.refused = refused
        self.request_timeout_s = request_timeout_s
        self.refreshed_with: list[str] = []
        self.refresh_timeouts: list[float] = []
        self.refresh_started = asyncio.Event()
        self.refresh_gate: asyncio.Event | None = None
        #: What GitHub answers instead of a token: an outage, say.
        self.failure: Exception | None = None

    async def refresh_user_token(self, refresh_token: str, *, timeout_s: float) -> UserTokens:
        self.refreshed_with.append(refresh_token)
        self.refresh_timeouts.append(timeout_s)
        self.refresh_started.set()
        if self.refresh_gate is not None:
            await self.refresh_gate.wait()
        if self.failure is not None:
            raise self.failure
        if self.refused:
            raise UserAuthorizationRevoked("bad_refresh_token")
        return UserTokens(
            access_token="ghu_new",
            access_expires_at=datetime.now(UTC) + timedelta(hours=8),
            refresh_token="ghr_new",
            refresh_expires_at=datetime.now(UTC) + timedelta(days=180),
        )


class _Store:
    """One account row, with the lease the real repository keeps."""

    def __init__(self, app: _App, *, expires_in: timedelta | None, lease_held: bool = False):
        self.cipher = app.cipher
        self.row: dict[str, Any] | None = {
            "access_token_ciphertext": app.cipher.encrypt("ghu_old"),
            "access_expires_at": (
                datetime.now(UTC) + expires_in if expires_in is not None else None
            ),
            "refresh_token_ciphertext": app.cipher.encrypt("ghr_old"),
            "refresh_generation": 4,
        }
        self.lease_held = lease_held
        self.written: list[dict[str, Any]] = []
        self.cleared: list[str] = []
        #: Stands in for another caller's renewal landing while this one waits.
        self.on_reread: Any = None
        self.store_result = True
        self.reads = 0
        self.claimed_lease_seconds: int | None = None
        self.after_claim: Any = None
        #: The generation moved under this refresh; the write must not land.
        self.reject_write = False
        #: What the row is once that other caller has moved it.
        self.on_rejected_write: Any = None

    @asynccontextmanager
    async def try_serialize_github_account(self, *, user_id: str):
        assert user_id == _USER
        yield self

    async def get_github_account(self, *, user_id: str) -> dict[str, Any] | None:
        assert user_id == _USER
        self.reads += 1
        if self.reads > 1 and self.on_reread is not None:
            self.on_reread(self)
        return dict(self.row) if self.row else None

    async def claim_github_token_refresh(
        self, *, user_id: str, lease_seconds: int, margin_seconds: int
    ) -> dict[str, Any] | None:
        assert margin_seconds == 300
        self.claimed_lease_seconds = lease_seconds
        if self.lease_held:
            return None
        self.lease_held = True
        self.row["refresh_generation"] += 1
        if self.after_claim is not None:
            self.after_claim()
        return {
            "refresh_generation": self.row["refresh_generation"],
            "refresh_token_ciphertext": self.row["refresh_token_ciphertext"],
            "access_token_ciphertext": self.row["access_token_ciphertext"],
        }

    async def store_github_tokens(self, **written: Any) -> bool:
        self.written.append(written)
        if not self.store_result:
            return False
        if self.reject_write:
            if self.on_rejected_write is not None:
                self.on_rejected_write(self)
            return False
        return True

    async def clear_github_tokens(self, *, user_id: str, access_token_ciphertext: str) -> bool:
        self.cleared.append(access_token_ciphertext)
        return True


class _Pool:
    """A fixed number of connections, as the control plane's pool has."""

    def __init__(self, size: int) -> None:
        self._free = asyncio.Semaphore(size)
        self.in_use = 0

    @asynccontextmanager
    async def connection(self):
        async with self._free:
            self.in_use += 1
            try:
                await asyncio.sleep(0)  # a round trip: other callers run meanwhile
                yield
            finally:
                self.in_use -= 1


class _Accounts:
    """Several owners' rows behind one pool, with the repository's lease and lock.

    Every call holds a connection while it runs. The account lock lives on the
    connection that took it, as a session advisory lock does, and the calls a
    session makes reuse that connection. Both ways of taking the lock are here:
    waiting for it, and trying it.
    """

    def __init__(self, cipher: SourceControlCipher, *, pool_size: int = 10) -> None:
        self.cipher = cipher
        self.pool = _Pool(pool_size)
        self.rows: dict[str, dict[str, Any]] = {}
        self.locks: dict[str, asyncio.Lock] = {}
        #: Times anyone went for an account lock, either way.
        self.lock_attempts = 0
        self.reads = 0
        #: Raised by the next try of the lock, as a lost connection would be.
        self.fail_next_try: Exception | None = None
        self._waiters: list[tuple[str, int, asyncio.Event]] = []

    def add(self, user_id: str, *, expires_in: timedelta, access: str = "ghu_old") -> None:
        self.rows[user_id] = {
            "access_token_ciphertext": self.cipher.encrypt(access),
            "access_expires_at": datetime.now(UTC) + expires_in,
            "refresh_token_ciphertext": self.cipher.encrypt("ghr_old"),
            "refresh_expires_at": None,
            "refresh_generation": 0,
            "refresh_lease_expires_at": None,
        }

    def lock(self, user_id: str) -> asyncio.Lock:
        return self.locks.setdefault(user_id, asyncio.Lock())

    async def read_count(self, count: int) -> None:
        """Return once ``count`` reads have finished and given their connections back."""
        await self._reached("reads", count)

    async def lock_attempt_count(self, count: int) -> None:
        """Return once the account lock has been gone for ``count`` times."""
        await self._reached("lock_attempts", count)

    async def _reached(self, counter: str, count: int) -> None:
        if getattr(self, counter) < count:
            reached = asyncio.Event()
            self._waiters.append((counter, count, reached))
            await reached.wait()

    def _count(self, counter: str) -> None:
        setattr(self, counter, getattr(self, counter) + 1)
        for waited, count, reached in self._waiters:
            if waited == counter and getattr(self, counter) >= count:
                reached.set()

    @asynccontextmanager
    async def serialize_github_account(self, *, user_id: str):
        self._count("lock_attempts")
        async with self.pool.connection(), self.lock(user_id):
            yield _Session(self)

    @asynccontextmanager
    async def try_serialize_github_account(self, *, user_id: str):
        self._count("lock_attempts")
        if self.fail_next_try is not None:
            failure, self.fail_next_try = self.fail_next_try, None
            raise failure
        lock = self.lock(user_id)
        async with self.pool.connection():
            if not lock.locked():
                async with lock:
                    yield _Session(self)
                    return
        yield None

    async def get_github_account(self, *, user_id: str) -> dict[str, Any] | None:
        async with self.pool.connection():
            row = self.rows.get(user_id)
            found = dict(row) if row else None
        self._count("reads")
        return found

    async def clear_github_tokens(self, *, user_id: str, access_token_ciphertext: str) -> bool:
        async with self.pool.connection():
            return self.clear(user_id, access_token_ciphertext)

    def claim(self, user_id: str, lease_seconds: int, margin_seconds: int) -> dict[str, Any] | None:
        row = self.rows.get(user_id)
        now = datetime.now(UTC)
        if (
            row is None
            or not row["refresh_token_ciphertext"]
            or row["access_expires_at"] > now + timedelta(seconds=margin_seconds)
            or (row["refresh_lease_expires_at"] or now) > now
        ):
            return None
        row["refresh_generation"] += 1
        row["refresh_lease_expires_at"] = now + timedelta(seconds=lease_seconds)
        return {
            key: row[key]
            for key in ("refresh_generation", "refresh_token_ciphertext", "access_token_ciphertext")
        }

    def store(self, user_id: str, refresh_generation: int, values: dict[str, Any]) -> bool:
        row = self.rows.get(user_id)
        if (
            row is None
            or row["refresh_generation"] != refresh_generation
            or (row["refresh_lease_expires_at"] or datetime.min.replace(tzinfo=UTC))
            <= datetime.now(UTC)
        ):
            return False
        row.update(values, refresh_lease_expires_at=None)
        return True

    def clear(self, user_id: str, access_token_ciphertext: str) -> bool:
        row = self.rows.get(user_id)
        if row is None or row["access_token_ciphertext"] != access_token_ciphertext:
            return False
        row.update(
            access_token_ciphertext=None,
            access_expires_at=None,
            refresh_token_ciphertext=None,
            refresh_lease_expires_at=None,
        )
        row["refresh_generation"] += 1
        return True

    def renewed_elsewhere(self, user_id: str, access: str) -> None:
        """Another process's renewal wrote its token."""
        self.rows[user_id].update(
            access_token_ciphertext=self.cipher.encrypt(access),
            access_expires_at=datetime.now(UTC) + timedelta(hours=8),
            refresh_lease_expires_at=None,
        )

    def lease_lapses(self, user_id: str) -> None:
        self.rows[user_id]["refresh_lease_expires_at"] = datetime.now(UTC) - timedelta(seconds=1)


class _Session:
    """What a held account lock runs, on the connection that holds it."""

    def __init__(self, accounts: _Accounts) -> None:
        self._accounts = accounts

    async def claim_github_token_refresh(
        self, *, user_id: str, lease_seconds: int, margin_seconds: int
    ) -> dict[str, Any] | None:
        await asyncio.sleep(0)
        return self._accounts.claim(user_id, lease_seconds, margin_seconds)

    async def store_github_tokens(
        self, *, user_id: str, refresh_generation: int, **values: Any
    ) -> bool:
        await asyncio.sleep(0)
        return self._accounts.store(user_id, refresh_generation, values)

    async def clear_github_tokens(self, *, user_id: str, access_token_ciphertext: str) -> bool:
        await asyncio.sleep(0)
        return self._accounts.clear(user_id, access_token_ciphertext)


async def test_a_token_far_from_expiry_is_used_as_it_is():
    app = _App()
    store = _Store(app, expires_in=timedelta(hours=2))

    token = await user_access_token(_USER, store=store, app_credentials=app)

    assert token is not None and token.value == "ghu_old"
    assert app.refreshed_with == [] and not store.lease_held


async def test_a_token_that_never_expires_is_used_as_it_is():
    """An App that does not expire user tokens gives no expiry and no refresh token."""
    app = _App()
    store = _Store(app, expires_in=None)

    token = await user_access_token(_USER, store=store, app_credentials=app)

    assert token is not None and token.value == "ghu_old"
    assert app.refreshed_with == []


async def test_an_expiring_token_is_renewed_under_the_lease_and_written_back():
    app = _App()
    store = _Store(app, expires_in=timedelta(minutes=2))

    token = await user_access_token(_USER, store=store, app_credentials=app)

    assert token is not None and token.value == "ghu_new"
    assert app.refreshed_with == ["ghr_old"]
    assert store.claimed_lease_seconds == 60
    [written] = store.written
    # Written only while the generation it claimed is still the row's.
    assert written["refresh_generation"] == 5
    assert app.cipher.decrypt(written["access_token_ciphertext"]) == "ghu_new"
    assert app.cipher.decrypt(written["refresh_token_ciphertext"]) == "ghr_new"
    assert token.ciphertext == written["access_token_ciphertext"]


async def test_refresh_lease_outlasts_a_delayed_provider_timeout_override():
    app = _App(request_timeout_s=300)
    app.refresh_gate = asyncio.Event()
    store = _Store(app, expires_in=timedelta(minutes=2))

    pending = asyncio.create_task(user_access_token(_USER, store=store, app_credentials=app))
    await asyncio.wait_for(app.refresh_started.wait(), timeout=1)

    assert store.claimed_lease_seconds == 330
    assert not pending.done(), "the provider call should still hold the serialized account lock"

    app.refresh_gate.set()
    token = await pending
    assert token is not None and token.value == "ghu_new"


async def test_github_setting_flip_keeps_one_timeout_for_lease_and_http(monkeypatch):
    """A setting increase during claim applies only to the next refresh."""
    values = {"github_request_timeout_s": 20.0}
    monkeypatch.setattr(
        github_app, "number_setting", lambda name: values.get(name, number_setting(name))
    )
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "test-source-control-key")
    request_timeouts: list[float] = []

    def respond(request: httpx.Request) -> httpx.Response:
        request_timeouts.append(request.extensions["timeout"]["read"])
        return httpx.Response(
            200,
            json={
                "access_token": "ghu_new",
                "expires_in": 28800,
                "refresh_token": "ghr_new",
                "refresh_token_expires_in": 15897600,
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        app = GitHubAppCredentials(
            AppConfig(
                "app",
                "unused-key",
                client_id="Iv1.client",
                client_secret="secret",
            ),
            client=client,
        )
        store = _Store(app, expires_in=timedelta(minutes=2))
        store.after_claim = lambda: values.update(github_request_timeout_s=300.0)
        token = await user_access_token(_USER, store=store, app_credentials=app)

    assert token is not None and token.value == "ghu_new"
    assert store.claimed_lease_seconds == 50
    assert request_timeouts == [20.0]


async def test_a_refresh_that_outlives_its_lease_falls_back_to_the_still_live_token():
    app = _App()
    store = _Store(app, expires_in=timedelta(minutes=2))
    store.store_result = False

    token = await user_access_token(_USER, store=store, app_credentials=app)

    assert token is not None and token.value == "ghu_old"
    [rejected] = store.written
    assert app.cipher.decrypt(rejected["access_token_ciphertext"]) == "ghu_new"


@pytest.mark.parametrize("outcome", ["reconnect", "no-ciphertext", "no-row"])
async def test_a_refresh_the_fence_rejects_is_not_returned(outcome: str):
    """Reconnect or disconnect moved the generation. The minted token stays unused."""
    app = _App()
    store = _Store(app, expires_in=timedelta(minutes=2))
    store.reject_write = True
    current = app.cipher.encrypt("ghu_reconnected")

    def moved(store: _Store) -> None:
        if outcome == "no-row":
            store.row = None
            return
        assert store.row is not None
        if outcome == "no-ciphertext":
            store.row["access_token_ciphertext"] = None
            return
        store.row["access_token_ciphertext"] = current
        store.row["access_expires_at"] = datetime.now(UTC) + timedelta(hours=8)

    store.on_rejected_write = moved

    token = await user_access_token(_USER, store=store, app_credentials=app)

    rejected = app.cipher.decrypt(store.written[0]["access_token_ciphertext"])
    assert rejected == "ghu_new"
    assert app.refreshed_with == ["ghr_old"]
    if outcome == "reconnect":
        assert token is not None
        assert token.value == "ghu_reconnected"
        assert token.ciphertext == current
    else:
        assert token is None


async def test_a_caller_without_the_lease_uses_the_old_token_while_it_still_works():
    """Renewal starts five minutes early, so the loser has a token that works."""
    app = _App()
    store = _Store(app, expires_in=timedelta(minutes=2), lease_held=True)

    token = await user_access_token(_USER, store=store, app_credentials=app)

    assert token is not None and token.value == "ghu_old"
    assert app.refreshed_with == [], "only the lease holder spends the refresh token"


async def test_a_caller_without_the_lease_waits_for_a_lapsed_token_to_be_renewed(monkeypatch):
    monkeypatch.setattr(github_user_token, "_WAIT_INTERVAL_S", 0)
    app = _App()
    store = _Store(app, expires_in=-timedelta(minutes=1), lease_held=True)
    renewed = app.cipher.encrypt("ghu_from_the_other_caller")

    def other_caller_lands(store: _Store) -> None:
        if store.reads == 3:
            store.row["access_token_ciphertext"] = renewed
            store.row["access_expires_at"] = datetime.now(UTC) + timedelta(hours=8)

    store.on_reread = other_caller_lands

    token = await user_access_token(_USER, store=store, app_credentials=app)

    assert token is not None and token.value == "ghu_from_the_other_caller"
    assert app.refreshed_with == []


async def test_a_renewal_that_never_lands_is_a_passing_failure(monkeypatch):
    """Not a reconnect: the lease will lapse and the next caller renews it."""
    monkeypatch.setattr(github_user_token, "_WAIT_INTERVAL_S", 0)
    app = _App()
    store = _Store(app, expires_in=-timedelta(minutes=1), lease_held=True)

    with pytest.raises(UserTokenUnavailable):
        await user_access_token(_USER, store=store, app_credentials=app)
    assert store.cleared == []


async def test_a_refused_renewal_forgets_the_token_the_user_had():
    app = _App(refused=True)
    store = _Store(app, expires_in=timedelta(minutes=2))
    stored = store.row["access_token_ciphertext"]

    assert await user_access_token(_USER, store=store, app_credentials=app) is None
    # Exactly the token that failed: a newer one written meanwhile survives.
    assert store.cleared == [stored]
    assert store.written == []


async def test_no_stored_token_means_connect_again():
    app = _App()
    store = _Store(app, expires_in=timedelta(hours=2))
    store.row["access_token_ciphertext"] = None

    assert await user_access_token(_USER, store=store, app_credentials=app) is None
    store.row = None
    assert await user_access_token(_USER, store=store, app_credentials=app) is None


# ── Renewal under load: one GitHub call, and the pool left to everyone else ──


def _requests(accounts: _Accounts, app: _App, count: int) -> list[asyncio.Task[Any]]:
    return [
        asyncio.create_task(user_access_token(_USER, store=accounts, app_credentials=app))
        for _ in range(count)
    ]


async def test_a_burst_during_a_renewal_makes_one_refresh_call_on_one_connection():
    """Twelve requests in the renewal window: one GitHub call, and one connection held for it."""
    app = _App()
    app.refresh_gate = asyncio.Event()
    accounts = _Accounts(app.cipher, pool_size=20)
    accounts.add(_USER, expires_in=timedelta(minutes=2))

    burst = _requests(accounts, app, 12)
    await asyncio.wait_for(app.refresh_started.wait(), timeout=1)
    await asyncio.wait_for(accounts.read_count(12), timeout=1)

    # The renewal's own, holding the account lock across the GitHub call. The
    # other eleven await its outcome, without a connection and without each
    # going for the lock themselves.
    assert accounts.pool.in_use == 1
    assert accounts.lock_attempts == 1
    app.refresh_gate.set()
    tokens = await asyncio.gather(*burst)
    assert {token.value for token in tokens} == {"ghu_new"}
    assert app.refreshed_with == ["ghr_old"]
    assert accounts.lock_attempts == 1


async def test_other_owners_do_not_wait_for_one_owners_renewal():
    """Requests waiting on a renewal used to hold the pool until GitHub answered."""
    app = _App()
    app.refresh_gate = asyncio.Event()
    accounts = _Accounts(app.cipher, pool_size=3)
    accounts.add(_USER, expires_in=timedelta(minutes=2))
    accounts.add(_OTHER, expires_in=timedelta(hours=6), access="ghu_other")

    burst = _requests(accounts, app, 6)
    await asyncio.wait_for(app.refresh_started.wait(), timeout=1)
    other = await asyncio.wait_for(
        user_access_token(_OTHER, store=accounts, app_credentials=app), timeout=1
    )

    assert other is not None and other.value == "ghu_other"
    app.refresh_gate.set()
    assert {token.value for token in await asyncio.gather(*burst)} == {"ghu_new"}


async def test_a_disconnect_waits_for_the_renewal_and_revokes_the_renewed_token():
    """The refresh retires the old token, so a revoke sent with it would leave the grant."""
    app = _App()
    app.refresh_gate = asyncio.Event()
    accounts = _Accounts(app.cipher)
    accounts.add(_USER, expires_in=timedelta(minutes=2))

    [renewing] = _requests(accounts, app, 1)
    await asyncio.wait_for(app.refresh_started.wait(), timeout=1)
    # Held across the GitHub call, where disconnect and connect wait for it.
    assert accounts.lock(_USER).locked()

    async def disconnect() -> str:
        async with accounts.serialize_github_account(user_id=_USER):
            return app.cipher.decrypt(accounts.rows[_USER]["access_token_ciphertext"])

    disconnecting = asyncio.create_task(disconnect())
    app.refresh_gate.set()
    assert await asyncio.wait_for(disconnecting, timeout=1) == "ghu_new"
    token = await renewing
    assert token is not None and token.value == "ghu_new"


async def test_a_failed_renewal_is_retried_after_its_lease_without_a_pile_up():
    """As before: the caller whose refresh failed sees why, the rest use the token that works."""
    app = _App()
    app.failure = GitHubAppError("GitHub could not refresh the user token (502)", status=502)
    app.refresh_gate = asyncio.Event()
    accounts = _Accounts(app.cipher, pool_size=20)
    accounts.add(_USER, expires_in=timedelta(minutes=2))

    [first] = _requests(accounts, app, 1)
    await asyncio.wait_for(app.refresh_started.wait(), timeout=1)
    rest = _requests(accounts, app, 7)
    await asyncio.wait_for(accounts.read_count(8), timeout=1)
    assert accounts.pool.in_use == 1
    app.refresh_gate.set()

    with pytest.raises(GitHubAppError):
        await first
    assert {token.value for token in await asyncio.gather(*rest)} == {"ghu_old"}
    # The failed attempt keeps its lease, so nobody tries again until it lapses...
    during_lease = await asyncio.gather(*_requests(accounts, app, 8))
    assert {token.value for token in during_lease} == {"ghu_old"}
    assert app.refreshed_with == ["ghr_old"]

    # ...and then the next burst tries once.
    app.failure = None
    accounts.lease_lapses(_USER)
    retried = await asyncio.gather(*_requests(accounts, app, 8))
    assert {token.value for token in retried} == {"ghu_new"}
    assert app.refreshed_with == ["ghr_old", "ghr_old"]


async def test_a_renewal_in_another_process_is_awaited_holding_no_connection(monkeypatch):
    """Refreshing retires the current token, so it is not handed out while that runs elsewhere."""
    monkeypatch.setattr(github_user_token, "_LOCK_POLL_INTERVAL_S", 0)
    app = _App()
    accounts = _Accounts(app.cipher, pool_size=1)
    accounts.add(_USER, expires_in=timedelta(minutes=2))
    accounts.add(_OTHER, expires_in=timedelta(hours=6), access="ghu_other")
    # Another process's renewal holds the account lock, on a connection of its own.
    elsewhere = accounts.lock(_USER)
    await elsewhere.acquire()

    waiting = asyncio.create_task(user_access_token(_USER, store=accounts, app_credentials=app))
    await asyncio.wait_for(accounts.lock_attempt_count(3), timeout=1)
    # Between its tries it holds nothing: the only connection serves another owner.
    other = await asyncio.wait_for(
        user_access_token(_OTHER, store=accounts, app_credentials=app), timeout=1
    )
    assert other is not None and other.value == "ghu_other"
    assert not waiting.done()

    accounts.renewed_elsewhere(_USER, "ghu_from_elsewhere")
    elsewhere.release()
    token = await asyncio.wait_for(waiting, timeout=1)
    assert token is not None and token.value == "ghu_from_elsewhere"
    assert app.refreshed_with == []


@pytest.mark.parametrize("where", ["here", "elsewhere"])
async def test_an_expired_token_is_never_handed_out_when_its_renewal_fails(monkeypatch, where):
    monkeypatch.setattr(github_user_token, "_WAIT_INTERVAL_S", 0)
    monkeypatch.setattr(github_user_token, "_LOCK_POLL_INTERVAL_S", 0)
    app = _App()
    app.refresh_gate = asyncio.Event()
    accounts = _Accounts(app.cipher)
    accounts.add(_USER, expires_in=-timedelta(minutes=1))
    if where == "here":
        app.failure = GitHubAppError("GitHub could not refresh the user token (502)", status=502)
        [first] = _requests(accounts, app, 1)
        await asyncio.wait_for(app.refresh_started.wait(), timeout=1)
        waiting = _requests(accounts, app, 5)
        await asyncio.wait_for(accounts.read_count(6), timeout=1)
        app.refresh_gate.set()
        with pytest.raises(GitHubAppError):
            await first
    else:
        # Another process claimed the renewal; its attempt fails and its lease stays.
        elsewhere = accounts.lock(_USER)
        await elsewhere.acquire()
        assert accounts.claim(_USER, lease_seconds=60, margin_seconds=300) is not None
        waiting = _requests(accounts, app, 5)
        await asyncio.wait_for(accounts.read_count(5), timeout=1)
        elsewhere.release()

    outcomes = await asyncio.gather(*waiting, return_exceptions=True)
    assert all(isinstance(outcome, UserTokenUnavailable) for outcome in outcomes), outcomes
    assert len(app.refreshed_with) == (1 if where == "here" else 0)


async def test_a_caller_that_goes_away_does_not_cancel_the_renewal():
    """Its refresh token may be spent already: only the renewal's write can keep the connection."""
    app = _App()
    app.refresh_gate = asyncio.Event()
    accounts = _Accounts(app.cipher)
    accounts.add(_USER, expires_in=timedelta(minutes=2))

    [leaving] = _requests(accounts, app, 1)
    await asyncio.wait_for(app.refresh_started.wait(), timeout=1)
    leaving.cancel()
    with pytest.raises(asyncio.CancelledError):
        await leaving
    [staying] = _requests(accounts, app, 1)
    await asyncio.wait_for(accounts.read_count(2), timeout=1)
    app.refresh_gate.set()

    token = await asyncio.wait_for(staying, timeout=1)
    assert token is not None and token.value == "ghu_new"
    assert app.refreshed_with == ["ghr_old"]
    assert app.cipher.decrypt(accounts.rows[_USER]["access_token_ciphertext"]) == "ghu_new"


class _Clock:
    """Monotonic seconds that move only when the test moves them."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


async def test_a_waiter_is_never_handed_the_token_another_renewal_is_retiring(monkeypatch):
    """The lock held past a lease, then passed straight to a renewal: try again, not the old token."""
    clock = _Clock()
    monkeypatch.setattr(github_user_token, "_clock", clock)
    monkeypatch.setattr(github_user_token, "_LOCK_POLL_INTERVAL_S", 0)
    app = _App()
    accounts = _Accounts(app.cipher)
    accounts.add(_USER, expires_in=timedelta(minutes=2))
    held = accounts.lock(_USER)
    await held.acquire()  # a connect or disconnect elsewhere, for most of a lease

    waiting = asyncio.create_task(user_access_token(_USER, store=accounts, app_credentials=app))
    await asyncio.wait_for(accounts.lock_attempt_count(2), timeout=1)
    # The lock passes to another process's renewal without ever being free,
    # and that renewal claims and goes to GitHub as the wait runs out.
    assert accounts.claim(_USER, lease_seconds=60, margin_seconds=300) is not None
    clock.now += 61

    with pytest.raises(UserTokenUnavailable):
        await asyncio.wait_for(waiting, timeout=1)
    assert app.refreshed_with == []
    held.release()


async def test_a_renewal_stopped_from_outside_is_a_retryable_failure_for_its_callers():
    """Shutdown cancelling the shared renewal is not a cancellation of the requests awaiting it."""
    app = _App()
    app.refresh_gate = asyncio.Event()
    accounts = _Accounts(app.cipher)
    accounts.add(_USER, expires_in=timedelta(minutes=2))

    [first] = _requests(accounts, app, 1)
    await asyncio.wait_for(app.refresh_started.wait(), timeout=1)
    rest = _requests(accounts, app, 3)
    await asyncio.wait_for(accounts.read_count(4), timeout=1)
    github_user_token._renewals[_USER].cancel()

    outcomes = await asyncio.gather(first, *rest, return_exceptions=True)
    assert all(isinstance(outcome, UserTokenUnavailable) for outcome in outcomes), outcomes
    assert not accounts.lock(_USER).locked()


async def test_callers_of_a_renewal_that_failed_while_waiting_never_get_the_old_token(
    monkeypatch,
):
    """Only a renewal under its own lock may settle for the current token; its joiners retry."""
    monkeypatch.setattr(github_user_token, "_LOCK_POLL_INTERVAL_S", 0)
    app = _App()
    accounts = _Accounts(app.cipher)
    accounts.add(_USER, expires_in=timedelta(minutes=2))
    elsewhere = accounts.lock(_USER)
    await elsewhere.acquire()  # another process's renewal, mid-refresh

    [first] = _requests(accounts, app, 1)
    await asyncio.wait_for(accounts.lock_attempt_count(1), timeout=1)
    rest = _requests(accounts, app, 3)
    await asyncio.wait_for(accounts.read_count(4), timeout=1)
    # The renewal they share loses its connection while it waits.
    accounts.fail_next_try = OSError("connection lost")
    tried = accounts.lock_attempts
    await asyncio.wait_for(accounts.lock_attempt_count(tried + 2), timeout=1)
    with pytest.raises(OSError):
        await first  # as before, the caller that started it sees why
    assert not any(task.done() for task in rest)

    accounts.renewed_elsewhere(_USER, "ghu_from_elsewhere")
    elsewhere.release()
    tokens = await asyncio.wait_for(asyncio.gather(*rest), timeout=1)
    assert {token.value for token in tokens} == {"ghu_from_elsewhere"}
    assert app.refreshed_with == []


async def test_a_caller_logs_the_failure_of_the_renewal_it_joined_before_the_next(caplog):
    """It takes part in the next renewal, but why the one it awaited failed is no longer lost."""
    caplog.set_level(logging.DEBUG, logger=github_user_token.__name__)
    app = _App()
    app.failure = GitHubAppError("GitHub could not refresh the user token (502)", status=502)
    app.refresh_gate = asyncio.Event()
    accounts = _Accounts(app.cipher)
    accounts.add(_USER, expires_in=timedelta(minutes=2))

    [first] = _requests(accounts, app, 1)
    await asyncio.wait_for(app.refresh_started.wait(), timeout=1)
    rest = _requests(accounts, app, 3)
    await asyncio.wait_for(accounts.read_count(4), timeout=1)
    app.refresh_gate.set()

    with pytest.raises(GitHubAppError):
        await first
    await asyncio.wait_for(asyncio.gather(*rest), timeout=1)
    rejoined = [
        record
        for record in caplog.records
        if getattr(record, "event", None) == "agent_github_user_token_renewal_rejoined"
    ]
    # One for each caller that joined. The caller that started it raised it instead.
    assert len(rejoined) == 3
    for record in rejoined:
        assert record.levelno == logging.DEBUG
        assert record.error_type == "GitHubAppError"
        assert record.exc_info is not None and record.exc_info[1] is app.failure


class _TokenEndpoint:
    """GitHub's token endpoint over HTTP, so the App reads GitHub's answer itself.

    Counted and gated as :class:`_App` is. A ``status`` of ``None`` is a
    request that never reaches GitHub.
    """

    def __init__(self, status: int | None, body: Any = None) -> None:
        self.status = status
        self.body = body
        #: The refresh tokens GitHub was handed, in order.
        self.spent: list[str] = []
        self.started = asyncio.Event()
        self.gate = asyncio.Event()

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.spent.append(parse_qs(request.content.decode())["refresh_token"][0])
        self.started.set()
        await self.gate.wait()
        if self.status is None:
            raise httpx.ConnectError("connection refused", request=request)
        if isinstance(self.body, str):
            return httpx.Response(self.status, text=self.body)
        return httpx.Response(self.status, json=self.body)


async def _callers_of_one_renewal(
    endpoint: _TokenEndpoint, monkeypatch: pytest.MonkeyPatch
) -> tuple[list[Any], _Accounts]:
    """One caller starts a renewal and three join it before GitHub answers.

    Returns what each caller got, the starter's first.
    """
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "test-source-control-key")
    async with httpx.AsyncClient(transport=httpx.MockTransport(endpoint)) as client:
        app = GitHubAppCredentials(
            AppConfig("app", "unused-key", client_id="Iv1.client", client_secret="secret"),
            timeout_s=30.0,
            client=client,
        )
        accounts = _Accounts(app.cipher)
        accounts.add(_USER, expires_in=timedelta(minutes=2))

        def request() -> asyncio.Task[Any]:
            return asyncio.create_task(
                user_access_token(_USER, store=accounts, app_credentials=app)
            )

        first = request()
        await asyncio.wait_for(endpoint.started.wait(), timeout=1)
        joined = [request() for _ in range(3)]
        await asyncio.wait_for(accounts.read_count(4), timeout=1)
        endpoint.gate.set()
        outcomes = await asyncio.wait_for(
            asyncio.gather(first, *joined, return_exceptions=True), timeout=1
        )
    return outcomes, accounts


@pytest.mark.parametrize(("status", "error"), [(200, "bad_refresh_token"), (400, "invalid_grant")])
async def test_a_refused_refresh_token_reaches_every_caller_without_another_github_call(
    monkeypatch, status, error
):
    """Settled: every caller of the renewal shares its ``None``, and the tokens are forgotten."""
    endpoint = _TokenEndpoint(
        status, {"error": error, "error_description": "The refresh token passed is incorrect."}
    )

    outcomes, accounts = await _callers_of_one_renewal(endpoint, monkeypatch)

    assert outcomes == [None] * 4
    assert endpoint.spent == ["ghr_old"]
    assert accounts.lock_attempts == 1
    row = accounts.rows[_USER]
    assert row["access_token_ciphertext"] is None and row["refresh_token_ciphertext"] is None


@pytest.mark.parametrize(
    ("status", "body"),
    [
        pytest.param(502, "Bad Gateway", id="outage"),
        pytest.param(429, {"message": "API rate limit exceeded"}, id="rate-limited"),
        pytest.param(200, {"error": "incorrect_client_credentials"}, id="application-refused"),
        pytest.param(400, "<html>Bad Request</html>", id="no-json"),
        pytest.param(None, None, id="unreachable"),
    ],
)
async def test_any_other_refresh_failure_is_retried_by_the_callers_that_joined(
    monkeypatch, status, body
):
    """Unchanged: the starter sees the failure, and the rest take part in the next renewal."""
    endpoint = _TokenEndpoint(status, body)

    outcomes, accounts = await _callers_of_one_renewal(endpoint, monkeypatch)

    starter, *joined = outcomes
    assert isinstance(starter, (GitHubAppError, httpx.HTTPError)), starter
    assert not isinstance(starter, UserAuthorizationRevoked)
    # The next renewal finds the failed attempt's lease, and the token that still works.
    assert all(isinstance(token, LiveUserToken) for token in joined), joined
    assert {token.value for token in joined} == {"ghu_old"}
    assert accounts.lock_attempts == 2
    assert endpoint.spent == ["ghr_old"]
    assert accounts.rows[_USER]["refresh_token_ciphertext"] is not None


async def test_shutdown_waits_for_a_renewal_in_flight_to_store_its_token():
    """Its refresh token may be spent already: only the renewal's write keeps the connection."""
    app = _App()
    app.refresh_gate = asyncio.Event()
    accounts = _Accounts(app.cipher)
    accounts.add(_USER, expires_in=timedelta(minutes=2))

    [request] = _requests(accounts, app, 1)
    await asyncio.wait_for(app.refresh_started.wait(), timeout=1)
    draining = asyncio.create_task(github_user_token.drain_github_renewals(timeout_s=30))
    done, _ = await asyncio.wait({draining}, timeout=0.05)
    assert not done, "the drain returned while GitHub still held the refresh"
    app.refresh_gate.set()

    assert await asyncio.wait_for(draining, timeout=1) == (1, 0)
    # Stored by the time the drain returns, while the App's client and the pool are open.
    assert app.cipher.decrypt(accounts.rows[_USER]["access_token_ciphertext"]) == "ghu_new"
    token = await request
    assert token is not None and token.value == "ghu_new"
    assert await github_user_token.drain_github_renewals(timeout_s=30) == (0, 0)


async def test_shutdown_stops_waiting_for_a_renewal_that_hangs():
    """Bounded: a renewal GitHub never answers is left running, to be cancelled as before."""
    app = _App()
    app.refresh_gate = asyncio.Event()  # never set: GitHub does not answer
    accounts = _Accounts(app.cipher)
    accounts.add(_USER, expires_in=timedelta(minutes=2))

    [request] = _requests(accounts, app, 1)
    await asyncio.wait_for(app.refresh_started.wait(), timeout=1)
    renewal = github_user_token._renewals[_USER]

    drained = await asyncio.wait_for(
        github_user_token.drain_github_renewals(timeout_s=0.05), timeout=1
    )

    assert drained == (0, 1)
    # Only waited: the renewal runs on, and its caller still awaits it.
    assert not renewal.done() and not request.done()
    assert github_user_token._renewals[_USER] is renewal
    renewal.cancel()
    with pytest.raises(UserTokenUnavailable):
        await request
    assert not accounts.lock(_USER).locked()
    # Its lease stays, and lapses into the next attempt.
    assert accounts.rows[_USER]["refresh_lease_expires_at"] is not None
