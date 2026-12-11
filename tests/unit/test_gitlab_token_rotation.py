"""Rotating a GitLab token under load: one GitLab call, and the pool left to everyone else.

A GitLab connection's refresh token works once. Every caller due a rotation
used to take a pooled connection and then wait on the account's session lock
while the one that won it called GitLab, so one owner's burst could hold the
whole pool. These pin the single rotation per process, the waits that hold no
connection, and what each caller gets when the rotation fails, is refused, is
stopped, or runs in another process. Shutdown waits, within a bound, for a
rotation in flight.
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

import cloud_agent.source_control.source_control as source_control
from cloud_agent.source_control.source_control import (
    GitLabAuthorizationRevoked,
    GitLabOAuthClient,
    GitLabOAuthConfig,
    GitLabTokenUnavailable,
    SourceControlCipher,
    SourceControlError,
)

_USER = "user-owner"
_OTHER = "user-other"


class _GitLab:
    """GitLab's token endpoint, counted and gated."""

    def __init__(self) -> None:
        self.refreshed_with: list[str] = []
        self.started = asyncio.Event()
        self.gate: asyncio.Event | None = None
        #: What GitLab answers instead of a token: an outage, say.
        self.failure: Exception | None = None

    async def refresh(self, refresh_token: str, *, timeout_s: float | None = None) -> dict:
        self.refreshed_with.append(refresh_token)
        self.started.set()
        if self.gate is not None:
            await self.gate.wait()
        if self.failure is not None:
            raise self.failure
        return {
            "access_token": "access-new",
            "refresh_token": "refresh-new",
            "created_at": datetime.now(UTC).timestamp(),
            "expires_in": 7200,
        }


def _client(gitlab: _GitLab) -> GitLabOAuthClient:
    client = GitLabOAuthClient(
        GitLabOAuthConfig("client-id", "client-secret", "https://example.com/callback"),
        cipher=SourceControlCipher("server-secret"),
        timeout_s=30.0,
    )
    client._refresh = gitlab.refresh  # type: ignore[method-assign]
    return client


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


class _Connections:
    """Owners' GitLab connections behind one pool, with the repository's lease and lock.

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

    def add(self, user_id: str, *, expires_in: timedelta, access: str = "access-old") -> None:
        self.rows[user_id] = {
            "id": len(self.rows) + 7,
            "user_id": user_id,
            "username": user_id,
            "access_token_ciphertext": self.cipher.encrypt(access),
            "refresh_token_ciphertext": self.cipher.encrypt("refresh-old"),
            "expires_at": datetime.now(UTC) + expires_in,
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
    async def serialize_gitlab_account(self, *, user_id: str):
        self._count("lock_attempts")
        async with self.pool.connection(), self.lock(user_id):
            yield _Session(self)

    @asynccontextmanager
    async def try_serialize_gitlab_account(self, *, user_id: str):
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

    async def get_gitlab_connection(self, *, user_id: str) -> dict[str, Any] | None:
        async with self.pool.connection():
            row = self.rows.get(user_id)
            found = dict(row) if row else None
        self._count("reads")
        return found

    def claim(
        self, connection_id: int, user_id: str, lease_seconds: int, margin_seconds: int
    ) -> dict[str, Any] | None:
        row = self.rows.get(user_id)
        now = datetime.now(UTC)
        if (
            row is None
            or row["id"] != connection_id
            or row["expires_at"] > now + timedelta(seconds=margin_seconds)
            or (row["refresh_lease_expires_at"] or now) > now
        ):
            return None
        row["refresh_generation"] += 1
        row["refresh_lease_expires_at"] = now + timedelta(seconds=lease_seconds)
        return {
            "refresh_generation": row["refresh_generation"],
            "refresh_token_ciphertext": row["refresh_token_ciphertext"],
        }

    def update(
        self, connection_id: int, user_id: str, refresh_generation: int, values: dict[str, Any]
    ) -> bool:
        row = self.rows.get(user_id)
        lease = row["refresh_lease_expires_at"] if row else None
        if (
            row is None
            or row["id"] != connection_id
            or row["refresh_generation"] != refresh_generation
            or lease is None
            or lease <= datetime.now(UTC)
        ):
            return False
        row.update(values, refresh_lease_expires_at=None)
        return True

    def rotated_elsewhere(self, user_id: str, access: str) -> None:
        """Another process's rotation wrote its token."""
        self.rows[user_id].update(
            access_token_ciphertext=self.cipher.encrypt(access),
            expires_at=datetime.now(UTC) + timedelta(hours=2),
            refresh_lease_expires_at=None,
        )

    def lease_lapses(self, user_id: str) -> None:
        self.rows[user_id]["refresh_lease_expires_at"] = datetime.now(UTC) - timedelta(seconds=1)


class _Session:
    """What a held account lock runs, on the connection that holds it."""

    def __init__(self, connections: _Connections) -> None:
        self._connections = connections

    async def claim_gitlab_token_refresh(
        self, *, connection_id: int, user_id: str, lease_seconds: int, margin_seconds: int
    ) -> dict[str, Any] | None:
        await asyncio.sleep(0)
        return self._connections.claim(connection_id, user_id, lease_seconds, margin_seconds)

    async def update_gitlab_tokens(
        self, *, connection_id: int, user_id: str, refresh_generation: int, **values: Any
    ) -> bool:
        await asyncio.sleep(0)
        return self._connections.update(connection_id, user_id, refresh_generation, values)

    async def delete_gitlab_connection(
        self, *, user_id: str, connection_id: int
    ) -> dict[str, Any] | None:
        await asyncio.sleep(0)
        row = self._connections.rows.get(user_id)
        if row is None or row["id"] != connection_id:
            return None
        return dict(self._connections.rows.pop(user_id))


def _requests(
    connections: _Connections, client: GitLabOAuthClient, count: int, user_id: str = _USER
) -> list[asyncio.Task[str]]:
    """Requests that read the connection and take its token, as the integrations page does."""

    async def request() -> str:
        connection = await connections.get_gitlab_connection(user_id=user_id)
        assert connection is not None
        return await client.access_token_for_connection(connections, connection)

    return [asyncio.create_task(request()) for _ in range(count)]


class _Clock:
    """Monotonic seconds that move only when the test moves them."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


async def test_a_burst_during_a_rotation_makes_one_gitlab_call_on_one_connection():
    """Twelve requests in the rotation window: one GitLab call, and one connection held for it."""
    gitlab = _GitLab()
    gitlab.gate = asyncio.Event()
    client = _client(gitlab)
    connections = _Connections(client.cipher, pool_size=20)
    connections.add(_USER, expires_in=timedelta(minutes=2))

    burst = _requests(connections, client, 12)
    await asyncio.wait_for(gitlab.started.wait(), timeout=1)
    await asyncio.wait_for(connections.read_count(12), timeout=1)

    # The rotation's own, holding the account lock across the GitLab call. The
    # other eleven await its outcome, without a connection and without each
    # going for the lock themselves.
    assert connections.pool.in_use == 1
    assert connections.lock_attempts == 1
    gitlab.gate.set()
    assert set(await asyncio.gather(*burst)) == {"access-new"}
    assert gitlab.refreshed_with == ["refresh-old"]
    assert connections.lock_attempts == 1
    # A finished rotation, and the token it holds, is not kept around.
    assert _USER not in source_control._gitlab_rotations


async def test_other_owners_do_not_wait_for_one_owners_rotation():
    """Requests waiting on a rotation used to hold the pool until GitLab answered."""
    gitlab = _GitLab()
    gitlab.gate = asyncio.Event()
    client = _client(gitlab)
    connections = _Connections(client.cipher, pool_size=3)
    connections.add(_USER, expires_in=timedelta(minutes=2))
    connections.add(_OTHER, expires_in=timedelta(hours=6), access="access-other")

    burst = _requests(connections, client, 6)
    await asyncio.wait_for(gitlab.started.wait(), timeout=1)
    [other] = _requests(connections, client, 1, user_id=_OTHER)

    assert await asyncio.wait_for(other, timeout=1) == "access-other"
    gitlab.gate.set()
    assert set(await asyncio.gather(*burst)) == {"access-new"}


async def test_a_failed_rotation_is_retried_after_its_lease_without_a_pile_up(monkeypatch):
    """As before: the starter sees GitLab's failure, the rest a retryable one until the lease lapses."""
    monkeypatch.setattr(source_control, "_GITLAB_REFRESH_WAIT_INTERVAL_S", 0)
    gitlab = _GitLab()
    gitlab.failure = SourceControlError("GitLab token refresh failed (502)")
    gitlab.gate = asyncio.Event()
    client = _client(gitlab)
    connections = _Connections(client.cipher, pool_size=20)
    connections.add(_USER, expires_in=timedelta(minutes=2))

    [first] = _requests(connections, client, 1)
    await asyncio.wait_for(gitlab.started.wait(), timeout=1)
    rest = _requests(connections, client, 7)
    await asyncio.wait_for(connections.read_count(8), timeout=1)
    assert connections.pool.in_use == 1
    gitlab.gate.set()

    with pytest.raises(SourceControlError, match=r"\(502\)"):
        await first
    outcomes = await asyncio.gather(*rest, return_exceptions=True)
    assert all(isinstance(outcome, GitLabTokenUnavailable) for outcome in outcomes), outcomes
    # The failed attempt keeps its lease, so nobody calls GitLab until it lapses...
    during_lease = await asyncio.gather(*_requests(connections, client, 8), return_exceptions=True)
    assert all(isinstance(outcome, GitLabTokenUnavailable) for outcome in during_lease)
    assert gitlab.refreshed_with == ["refresh-old"]

    # ...and then the next burst tries once.
    gitlab.failure = None
    connections.lease_lapses(_USER)
    retried = await asyncio.gather(*_requests(connections, client, 8))
    assert set(retried) == {"access-new"}
    assert gitlab.refreshed_with == ["refresh-old", "refresh-old"]


async def test_a_rotation_in_another_process_is_awaited_holding_no_connection(monkeypatch):
    """The current token is not handed out while a rotation runs elsewhere."""
    monkeypatch.setattr(source_control, "_GITLAB_LOCK_POLL_INTERVAL_S", 0)
    gitlab = _GitLab()
    client = _client(gitlab)
    connections = _Connections(client.cipher, pool_size=1)
    connections.add(_USER, expires_in=timedelta(minutes=2))
    connections.add(_OTHER, expires_in=timedelta(hours=6), access="access-other")
    # Another process's rotation holds the account lock, on a connection of its own.
    elsewhere = connections.lock(_USER)
    await elsewhere.acquire()

    [waiting] = _requests(connections, client, 1)
    await asyncio.wait_for(connections.lock_attempt_count(3), timeout=1)
    # Between its tries it holds nothing: the only connection serves another owner.
    [other] = _requests(connections, client, 1, user_id=_OTHER)
    assert await asyncio.wait_for(other, timeout=1) == "access-other"
    assert not waiting.done()

    connections.rotated_elsewhere(_USER, "access-from-elsewhere")
    elsewhere.release()
    assert await asyncio.wait_for(waiting, timeout=1) == "access-from-elsewhere"
    assert gitlab.refreshed_with == []


async def test_a_waiter_is_never_handed_the_token_another_rotation_is_retiring(monkeypatch):
    """The lock held past a lease, then passed straight to a rotation: try again, not the old token."""
    clock = _Clock()
    monkeypatch.setattr(source_control, "_clock", clock)
    monkeypatch.setattr(source_control, "_GITLAB_LOCK_POLL_INTERVAL_S", 0)
    gitlab = _GitLab()
    client = _client(gitlab)
    connections = _Connections(client.cipher)
    connections.add(_USER, expires_in=timedelta(minutes=2))
    held = connections.lock(_USER)
    await held.acquire()  # a connect or disconnect elsewhere, for most of a lease

    [waiting] = _requests(connections, client, 1)
    await asyncio.wait_for(connections.lock_attempt_count(2), timeout=1)
    # The lock passes to another process's rotation without ever being free,
    # and that rotation claims and goes to GitLab as the wait runs out.
    row = connections.rows[_USER]
    assert connections.claim(row["id"], _USER, lease_seconds=60, margin_seconds=300)
    clock.now += 61

    with pytest.raises(GitLabTokenUnavailable):
        await asyncio.wait_for(waiting, timeout=1)
    assert gitlab.refreshed_with == []
    held.release()


async def test_a_rotation_stopped_from_outside_is_a_retryable_failure_for_its_callers():
    """Shutdown cancelling the shared rotation is not a cancellation of the requests awaiting it."""
    gitlab = _GitLab()
    gitlab.gate = asyncio.Event()
    client = _client(gitlab)
    connections = _Connections(client.cipher)
    connections.add(_USER, expires_in=timedelta(minutes=2))

    [first] = _requests(connections, client, 1)
    await asyncio.wait_for(gitlab.started.wait(), timeout=1)
    rest = _requests(connections, client, 3)
    await asyncio.wait_for(connections.read_count(4), timeout=1)
    source_control._gitlab_rotations[_USER].cancel()

    outcomes = await asyncio.gather(first, *rest, return_exceptions=True)
    assert all(isinstance(outcome, GitLabTokenUnavailable) for outcome in outcomes), outcomes
    assert not connections.lock(_USER).locked()


async def test_a_caller_that_goes_away_does_not_cancel_the_rotation():
    """Its refresh token may be spent already: only the rotation's write keeps the connection."""
    gitlab = _GitLab()
    gitlab.gate = asyncio.Event()
    client = _client(gitlab)
    connections = _Connections(client.cipher)
    connections.add(_USER, expires_in=timedelta(minutes=2))

    [leaving] = _requests(connections, client, 1)
    await asyncio.wait_for(gitlab.started.wait(), timeout=1)
    leaving.cancel()
    with pytest.raises(asyncio.CancelledError):
        await leaving
    [staying] = _requests(connections, client, 1)
    await asyncio.wait_for(connections.read_count(2), timeout=1)
    gitlab.gate.set()

    assert await asyncio.wait_for(staying, timeout=1) == "access-new"
    assert gitlab.refreshed_with == ["refresh-old"]
    stored = connections.rows[_USER]["access_token_ciphertext"]
    assert client.cipher.decrypt(stored) == "access-new"


async def test_callers_of_a_rotation_that_failed_while_waiting_never_get_the_old_token(
    monkeypatch,
):
    """Only a rotation under its own lock may settle on a stored token; its joiners retry."""
    monkeypatch.setattr(source_control, "_GITLAB_LOCK_POLL_INTERVAL_S", 0)
    gitlab = _GitLab()
    client = _client(gitlab)
    connections = _Connections(client.cipher)
    connections.add(_USER, expires_in=timedelta(minutes=2))
    elsewhere = connections.lock(_USER)
    await elsewhere.acquire()  # another process's rotation, mid-refresh

    [first] = _requests(connections, client, 1)
    await asyncio.wait_for(connections.lock_attempt_count(1), timeout=1)
    rest = _requests(connections, client, 3)
    await asyncio.wait_for(connections.read_count(4), timeout=1)
    # The rotation they share loses its connection while it waits.
    connections.fail_next_try = OSError("connection lost")
    tried = connections.lock_attempts
    await asyncio.wait_for(connections.lock_attempt_count(tried + 2), timeout=1)
    with pytest.raises(OSError):
        await first  # as before, the caller that started it sees why
    assert not any(task.done() for task in rest)

    connections.rotated_elsewhere(_USER, "access-from-elsewhere")
    elsewhere.release()
    tokens = await asyncio.wait_for(asyncio.gather(*rest), timeout=1)
    assert set(tokens) == {"access-from-elsewhere"}
    assert gitlab.refreshed_with == []


async def test_a_caller_logs_the_failure_of_the_rotation_it_joined_before_the_next(
    monkeypatch, caplog
):
    """It takes part in the next rotation, but why the one it awaited failed is no longer lost."""
    monkeypatch.setattr(source_control, "_GITLAB_REFRESH_WAIT_INTERVAL_S", 0)
    caplog.set_level(logging.DEBUG, logger=source_control.__name__)
    gitlab = _GitLab()
    gitlab.failure = SourceControlError("GitLab token refresh failed (502)")
    gitlab.gate = asyncio.Event()
    client = _client(gitlab)
    connections = _Connections(client.cipher)
    connections.add(_USER, expires_in=timedelta(minutes=2))

    [first] = _requests(connections, client, 1)
    await asyncio.wait_for(gitlab.started.wait(), timeout=1)
    rest = _requests(connections, client, 3)
    await asyncio.wait_for(connections.read_count(4), timeout=1)
    gitlab.gate.set()

    with pytest.raises(SourceControlError, match=r"\(502\)"):
        await first
    await asyncio.wait_for(asyncio.gather(*rest, return_exceptions=True), timeout=1)
    rejoined = [
        record
        for record in caplog.records
        if getattr(record, "event", None) == "agent_gitlab_token_rotation_rejoined"
    ]
    # One for each caller that joined. The caller that started it raised it instead.
    assert len(rejoined) == 3
    for record in rejoined:
        assert record.levelno == logging.DEBUG
        assert record.error_type == "SourceControlError"
        assert record.exc_info is not None and record.exc_info[1] is gitlab.failure


class _TokenEndpoint:
    """GitLab's token endpoint over HTTP, so the client reads GitLab's answer itself.

    Counted and gated as :class:`_GitLab` is. A ``status`` of ``None`` is a
    request that never reaches GitLab.
    """

    def __init__(self, status: int | None, body: Any = None) -> None:
        self.status = status
        self.body = body
        #: The refresh tokens GitLab was handed, in order.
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

    def client(self) -> GitLabOAuthClient:
        return GitLabOAuthClient(
            GitLabOAuthConfig("client-id", "client-secret", "https://example.com/callback"),
            cipher=SourceControlCipher("server-secret"),
            timeout_s=30.0,
            transport=httpx.MockTransport(self),
        )


async def _callers_of_one_rotation(
    endpoint: _TokenEndpoint, *, lease_lapses: bool = False
) -> tuple[list[Any], _Connections]:
    """One caller starts a rotation and three join it before GitLab answers.

    Returns what each caller got, the starter's first.
    """
    client = endpoint.client()
    connections = _Connections(client.cipher)
    connections.add(_USER, expires_in=timedelta(minutes=2))
    [first] = _requests(connections, client, 1)
    await asyncio.wait_for(endpoint.started.wait(), timeout=1)
    joined = _requests(connections, client, 3)
    await asyncio.wait_for(connections.read_count(4), timeout=1)
    if lease_lapses:
        connections.lease_lapses(_USER)  # GitLab took longer than the lease to answer
    endpoint.gate.set()
    outcomes = await asyncio.wait_for(
        asyncio.gather(first, *joined, return_exceptions=True), timeout=1
    )
    return outcomes, connections


@pytest.mark.parametrize("lease", ["live", "lapsed"])
async def test_a_refused_refresh_token_reaches_every_caller_without_another_gitlab_call(
    monkeypatch, lease
):
    """Settled, as GitHub's refusal is: the callers that joined share it.

    They used to take part in the next rotation instead: with the lease lapsed,
    one more GitLab call spending the token GitLab had just refused; with it
    live, a wait that ended in a retryable failure.
    """
    monkeypatch.setattr(source_control, "_GITLAB_REFRESH_WAIT_INTERVAL_S", 0)
    endpoint = _TokenEndpoint(
        400,
        {
            "error": "invalid_grant",
            "error_description": "The provided authorization grant is invalid, expired, "
            "revoked, does not match the redirection URI used in the authorization "
            "request, or was issued to another client.",
        },
    )

    outcomes, connections = await _callers_of_one_rotation(endpoint, lease_lapses=lease == "lapsed")

    assert all(isinstance(outcome, GitLabAuthorizationRevoked) for outcome in outcomes), outcomes
    assert endpoint.spent == ["refresh-old"]
    assert connections.lock_attempts == 1


@pytest.mark.parametrize(
    ("status", "body"),
    [
        pytest.param(502, "Bad Gateway", id="outage"),
        pytest.param(429, "Retry later", id="rate-limited"),
        pytest.param(401, {"error": "invalid_client"}, id="application-refused"),
        pytest.param(400, {"error": "invalid_request"}, id="request-refused"),
        pytest.param(400, "<html>Bad Request</html>", id="no-json"),
        pytest.param(None, None, id="unreachable"),
    ],
)
async def test_any_other_refresh_failure_is_retried_by_the_callers_that_joined(
    monkeypatch, status, body
):
    """Unchanged: the starter sees the failure, and the rest take part in the next rotation."""
    monkeypatch.setattr(source_control, "_GITLAB_REFRESH_WAIT_INTERVAL_S", 0)
    endpoint = _TokenEndpoint(status, body)

    outcomes, connections = await _callers_of_one_rotation(endpoint)

    starter, *joined = outcomes
    assert type(starter) is SourceControlError, starter
    # The next rotation finds the failed attempt's lease, and waits on it.
    assert all(isinstance(outcome, GitLabTokenUnavailable) for outcome in joined), joined
    assert connections.lock_attempts == 2
    assert endpoint.spent == ["refresh-old"]


async def test_shutdown_waits_for_a_rotation_in_flight_to_store_its_token():
    """Its refresh token may be spent already: only the rotation's write keeps the connection."""
    gitlab = _GitLab()
    gitlab.gate = asyncio.Event()
    client = _client(gitlab)
    connections = _Connections(client.cipher)
    connections.add(_USER, expires_in=timedelta(minutes=2))

    [request] = _requests(connections, client, 1)
    await asyncio.wait_for(gitlab.started.wait(), timeout=1)
    draining = asyncio.create_task(source_control.drain_gitlab_rotations(timeout_s=30))
    done, _ = await asyncio.wait({draining}, timeout=0.05)
    assert not done, "the drain returned while GitLab still held the refresh"
    gitlab.gate.set()

    assert await asyncio.wait_for(draining, timeout=1) == (1, 0)
    # Stored by the time the drain returns, while the pool is still open.
    stored = connections.rows[_USER]["access_token_ciphertext"]
    assert client.cipher.decrypt(stored) == "access-new"
    assert await request == "access-new"
    assert await source_control.drain_gitlab_rotations(timeout_s=30) == (0, 0)


async def test_shutdown_stops_waiting_for_a_rotation_that_hangs():
    """Bounded: a rotation GitLab never answers is left running, to be cancelled as before."""
    gitlab = _GitLab()
    gitlab.gate = asyncio.Event()  # never set: GitLab does not answer
    client = _client(gitlab)
    connections = _Connections(client.cipher)
    connections.add(_USER, expires_in=timedelta(minutes=2))

    [request] = _requests(connections, client, 1)
    await asyncio.wait_for(gitlab.started.wait(), timeout=1)
    rotation = source_control._gitlab_rotations[_USER]

    drained = await asyncio.wait_for(
        source_control.drain_gitlab_rotations(timeout_s=0.05), timeout=1
    )

    assert drained == (0, 1)
    # Only waited: the rotation runs on, and its caller still awaits it.
    assert not rotation.done() and not request.done()
    assert source_control._gitlab_rotations[_USER] is rotation
    rotation.cancel()
    with pytest.raises(GitLabTokenUnavailable):
        await request
    assert not connections.lock(_USER).locked()
    # Its lease stays, and lapses into the next attempt.
    assert connections.rows[_USER]["refresh_lease_expires_at"] is not None
