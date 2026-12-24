"""Sign-in limits over HTTP and real Postgres: one address cannot lock an owner out.

Each request names its client address in ``X-Forwarded-For``, which this
deployment is told to believe, so one client plays many addresses. The
counters are read straight from ``agent_local_auth_rate_limits``.
"""

from __future__ import annotations

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from tests.support.local_accounts import (
    LOCAL_SECRET,
    PASSWORD,
    make_account,
)

from cloud_agent.accounts import config
from cloud_agent.accounts.directory import (
    LocalOwnerDirectory,
)
from cloud_agent.accounts.tokens import rate_limit_key
from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_EMAIL = "owner@example.org"
_OWNER_ADDRESS = "203.0.113.200"
_WRONG = "Wrong1Horse"


@pytest_asyncio.fixture
async def http(pool, monkeypatch):
    monkeypatch.setenv(config.ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    monkeypatch.setenv("AGENT_TRUST_PROXY_HEADERS", "1")
    # The account's window holds two addresses' allowance of five, not the
    # default ten's, so filling it takes a dozen sign-ins rather than seventy.
    monkeypatch.setenv("AGENT_LOCAL_LOGIN_ACCOUNT_RATE_LIMIT_PER_15MIN", "10")
    from cloud_agent.app import create_app

    app = create_app()
    storage = Storage(pool)
    _stretch_windows(monkeypatch, storage)
    app.state.storage = storage
    app.state.owners = LocalOwnerDirectory(storage.local_accounts)
    await make_account(storage, _EMAIL)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="https://test", follow_redirects=False
    ) as client:
        yield client


#: How much longer than configured each counting window is made here.
_WINDOW_STRETCH = 10_000


def _stretch_windows(monkeypatch, storage: Storage) -> None:
    """Make every sign-in window last months, so no slow test straddles one's edge."""
    accounts = storage.local_accounts
    count = accounts.hit_rate_limit

    async def stretched(*, bucket: str, key_hash: bytes, window_s: int, limit: int) -> float:
        return await count(
            bucket=bucket, key_hash=key_hash, window_s=window_s * _WINDOW_STRETCH, limit=limit
        )

    monkeypatch.setattr(accounts, "hit_rate_limit", stretched)


async def _login(http, address: str, password: str = PASSWORD, email: str = _EMAIL) -> int:
    http.cookies.clear()
    response = await http.post(
        "/v1/auth/login",
        json={"identifier": email, "password": password},
        headers={"x-forwarded-for": address},
    )
    return response.status_code


async def _hits(pool, bucket: str, value: str) -> int:
    async with pool.acquire() as conn:
        total = await conn.fetchval(
            "SELECT COALESCE(SUM(hits), 0) FROM agent_local_auth_rate_limits "
            "WHERE bucket = $1 AND key_hash = $2",
            bucket,
            rate_limit_key(bucket, value),
        )
    return int(total)


async def test_one_address_cannot_lock_the_owner_out(http, pool):
    attacker = "198.51.100.7"
    # More attempts than the account's whole window holds.
    statuses = [await _login(http, attacker, _WRONG) for _ in range(11)]
    assert statuses == [401] * 5 + [429] * 6
    assert await _hits(pool, "login_email_ip", f"{_EMAIL}\x00{attacker}") == 11
    # Only the five attempts the address was allowed reached the account's window.
    assert await _hits(pool, "login_email", _EMAIL) == 5
    # The right password from the attacker's address is refused like a wrong one...
    assert await _login(http, attacker) == 429
    # ...and the owner, elsewhere, signs in.
    assert await _login(http, _OWNER_ADDRESS) == 200


async def test_an_address_over_its_hourly_limit_adds_nothing_to_the_account(
    http, pool, monkeypatch
):
    monkeypatch.setenv("AGENT_LOCAL_LOGIN_RATE_LIMIT_PER_HOUR_PER_IP", "3")
    stuffer = "198.51.100.8"
    for index in range(3):
        assert await _login(http, stuffer, _WRONG, email=f"user{index}@example.org") == 401
    assert await _login(http, stuffer, _WRONG) == 429
    assert await _hits(pool, "login_ip", stuffer) == 4
    assert await _hits(pool, "login_email", _EMAIL) == 0
    assert await _login(http, _OWNER_ADDRESS) == 200


async def test_refused_attempts_leave_one_event_per_address(http, pool, monkeypatch):
    """Otherwise anyone could grow the sign-in history without end, one row a request."""
    monkeypatch.setenv("AGENT_LOCAL_LOGIN_RATE_LIMIT_PER_HOUR_PER_IP", "2")
    for address in ("198.51.100.20", "198.51.100.21"):
        statuses = [
            await _login(http, address, _WRONG, email=f"user{index}@example.org")
            for index in range(6)
        ]
        assert statuses == [401] * 2 + [429] * 4
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT ip, failure_reason, count(*) AS n FROM agent_local_login_events "
            "GROUP BY ip, failure_reason"
        )
    assert {(row["ip"], row["failure_reason"]): row["n"] for row in rows} == {
        ("198.51.100.20", "user_not_found"): 2,
        ("198.51.100.20", "rate_limited"): 1,
        ("198.51.100.21", "user_not_found"): 2,
        ("198.51.100.21", "rate_limited"): 1,
    }


async def test_two_addresses_fill_the_account_window(http, pool):
    first = [await _login(http, "198.51.100.1", _WRONG) for _ in range(7)]
    assert first == [401] * 5 + [429] * 2
    assert await _hits(pool, "login_email", _EMAIL) == 5
    # One address is not enough: a second still has its five attempts.
    second = [await _login(http, "198.51.100.2", _WRONG) for _ in range(7)]
    assert second == [401] * 5 + [429] * 2
    assert await _hits(pool, "login_email", _EMAIL) == 10
    # Two are: the account's window is full for every address, the owner's too.
    assert await _login(http, _OWNER_ADDRESS) == 429


async def test_a_successful_sign_in_counts_like_any_other_attempt(http, pool):
    assert [await _login(http, _OWNER_ADDRESS) for _ in range(5)] == [200] * 5
    assert await _login(http, _OWNER_ADDRESS) == 429
    assert await _hits(pool, "login_email_ip", f"{_EMAIL}\x00{_OWNER_ADDRESS}") == 6
    assert await _hits(pool, "login_email", _EMAIL) == 5


async def test_a_recognized_browser_counts_toward_the_accounts_own_window(http, pool, monkeypatch):
    monkeypatch.setenv("AGENT_LOCAL_LOGIN_ACCOUNT_RATE_LIMIT_PER_15MIN", "2")
    body = {"identifier": _EMAIL, "password": PASSWORD}
    headers = {"x-forwarded-for": _OWNER_ADDRESS}
    statuses = [
        (await http.post("/v1/auth/login", json=body, headers=headers)).status_code
        for _ in range(5)
    ]
    # Two sign-ins count as the recognized browser's, the others like any browser's.
    assert statuses == [200] * 4 + [429]
    assert await _hits(pool, "login_devices", _EMAIL) == 4
    assert await _hits(pool, "login_email", _EMAIL) == 3


async def test_spellings_of_the_address_share_its_windows(http, pool):
    address = "198.51.100.9"
    spellings = [
        "OWNER@EXAMPLE.ORG",
        "  owner@example.org\t",
        "owner@\uff45\uff58\uff41\uff4d\uff50\uff4c\uff45.org",
        "Owner@Example.Org",
        _EMAIL,
    ]
    assert [await _login(http, address, _WRONG, email=s) for s in spellings] == [401] * 5
    assert await _login(http, address, email=spellings[2]) == 429
    async with pool.acquire() as conn:
        rows = await conn.fetchval(
            "SELECT count(*) FROM agent_local_auth_rate_limits WHERE bucket = 'login_email'"
        )
    assert rows == 1
    assert await _hits(pool, "login_email", _EMAIL) == 5


async def test_a_malformed_address_is_counted_and_spends_nothing_of_the_account(http, pool):
    address = "198.51.100.10"
    malformed = f"{_EMAIL}."
    statuses = [await _login(http, address, _WRONG, email=malformed) for _ in range(6)]
    assert statuses == [401] * 5 + [429]
    assert await _hits(pool, "login_email_ip", f"raw:{malformed}\x00{address}") == 6
    assert await _hits(pool, "login_email", _EMAIL) == 0
    assert await _login(http, address) == 200
