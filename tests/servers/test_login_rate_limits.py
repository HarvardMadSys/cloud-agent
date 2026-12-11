"""How sign-in attempts are counted, without a database.

The counters are an in-memory stand-in for ``hit_rate_limit`` that counts the
way the Postgres one does: every call adds one, refused or not. Which windows
an attempt reaches, so that one address cannot lock an account's owner out of
every other address, is tested over HTTP and real Postgres in
``tests/integration/servers/test_login_lockout.py``; these cases cover how
addresses are keyed, a counter that cannot be read, and sign-ups.
"""

from __future__ import annotations

from collections import Counter
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from cloud_agent.accounts import config
from cloud_agent.accounts.tokens import rate_limit_key
from cloud_agent.api import auth, auth_phone
from cloud_agent.api.deps import ENV_TRUST_PROXY_HEADERS

pytestmark = pytest.mark.asyncio

_OWNER = "owner@example.org"


class _Counters:
    """``hit_rate_limit`` over a dict: one more hit per call, over once past ``limit``."""

    def __init__(self) -> None:
        self.hits: Counter[tuple[str, bytes]] = Counter()
        self.calls: list[str] = []
        self.fail_bucket: str | None = None

    async def hit_rate_limit(
        self, *, bucket: str, key_hash: bytes, window_s: int, limit: int
    ) -> float:
        self.calls.append(bucket)
        if bucket == self.fail_bucket:
            raise ConnectionError("database away")
        self.hits[(bucket, key_hash)] += 1
        return 0.0 if self.hits[(bucket, key_hash)] <= limit else float(window_s)

    def count(self, bucket: str, value: str) -> int:
        return self.hits[(bucket, rate_limit_key(bucket, value))]


@pytest.fixture()
def counters(monkeypatch):
    monkeypatch.setenv(config.ENV_LOCAL_SESSION_SECRET, "local-session-secret-for-tests-0123456789")
    monkeypatch.delenv(ENV_TRUST_PROXY_HEADERS, raising=False)
    return _Counters()


def _request(counters: _Counters, address: str) -> Request:
    app = SimpleNamespace(state=SimpleNamespace(storage=SimpleNamespace(local_accounts=counters)))
    return Request({"type": "http", "headers": [], "client": (address, 40000), "app": app})


async def _attempt(counters: _Counters, email: str, address: str) -> int:
    """The status the limits answer: 200 if the attempt goes on to the password check."""
    try:
        await auth.enforce_login_limits(_request(counters, address), email)
    except HTTPException as refused:
        return refused.status_code
    return 200


async def test_unicode_spellings_of_one_mailbox_share_its_windows(counters):
    composed = "jos\u00e9@ex\u00e4mple.org"
    spellings = [
        composed,
        "jose\u0301@exa\u0308mple.org",
        "jos\u00e9@xn--exmple-cua.org",
        "JOS\u00c9@EX\u00c4MPLE.ORG",
        "jos\u00e9@EXA\u0308MPLE.org",
    ]
    assert [await _attempt(counters, spelling, "198.51.100.9") for spelling in spellings] == [
        200
    ] * 5
    assert await _attempt(counters, composed, "198.51.100.9") == 429
    assert counters.count("login_email", composed) == 5


@pytest.mark.parametrize(
    "malformed", ["not-an-email", "owner@example.org.", '"owner"@example.org', "owner@\u200b"]
)
async def test_a_malformed_address_is_counted_apart_from_every_real_one(counters, malformed):
    statuses = [await _attempt(counters, malformed, "198.51.100.10") for _ in range(6)]
    assert statuses == [200] * 5 + [429]
    raw = f"raw:{malformed.strip().lower()}"
    assert counters.count("login_email_ip", f"{raw}\x00198.51.100.10") == 6
    assert counters.count("login_email", raw) == 5
    # It spends nothing of the real account's windows.
    assert counters.count("login_email", _OWNER) == 0
    assert await _attempt(counters, _OWNER, "198.51.100.10") == 200


async def test_an_address_that_cannot_be_counted_is_refused(counters):
    counters.fail_bucket = "login_email"
    assert await _attempt(counters, _OWNER, "198.51.100.11") == 503
    counters.fail_bucket = "login_email_ip"
    assert await _attempt(counters, _OWNER, "198.51.100.11") == 503
    assert counters.calls[-1] == "login_email_ip"


async def test_a_refusal_waits_for_the_window_that_refused(counters):
    for _ in range(5):
        await _attempt(counters, _OWNER, "198.51.100.12")
    with pytest.raises(HTTPException) as refused:
        await auth.enforce_login_limits(_request(counters, "198.51.100.12"), _OWNER)
    assert refused.value.headers["Retry-After"] == str(15 * 60)


# ── Sign-ups whose client address cannot be told (scope review G11) ──────


def _unresolved_request(counters: _Counters) -> Request:
    app = SimpleNamespace(state=SimpleNamespace(storage=SimpleNamespace(local_accounts=counters)))
    return Request({"type": "http", "headers": [], "client": None, "app": app})


async def test_sign_ups_without_an_address_share_one_budget(counters, monkeypatch):
    """As HybridInference: no per-proxy bucket, one coarse budget for all of them."""
    monkeypatch.setenv("AGENT_LOCAL_UNRESOLVED_SIGNUP_RATE_LIMIT_PER_HOUR", "2")
    request = _unresolved_request(counters)
    rules = auth.signup_rules(request)
    assert [rule[0] for rule in rules] == ["signup_unresolved", "signup_unresolved_day"]
    assert rules[0][3] == 2
    for _ in range(2):
        await auth.enforce_rate_limits(_unresolved_request(counters), rules)
    with pytest.raises(HTTPException) as refused:
        await auth.enforce_rate_limits(_unresolved_request(counters), rules)
    assert refused.value.status_code == 429
    # An address that can be told keeps its own windows.
    assert [rule[0] for rule in auth.signup_rules(_request(counters, "198.51.100.7"))] == [
        "signup_ip",
        "signup_ip_day",
    ]


async def test_a_deployment_may_refuse_sign_ups_without_an_address(counters, monkeypatch):
    monkeypatch.setenv("AGENT_LOCAL_SIGNUP_REQUIRE_RESOLVED_CLIENT_IP", "true")
    with pytest.raises(HTTPException) as refused:
        auth.signup_rules(_unresolved_request(counters))
    assert refused.value.status_code == 503
    assert counters.calls == []


# ── Behind a proxy the control plane does not believe (finding 7) ─────────


async def test_junk_sign_ins_behind_a_proxy_lock_nobody_out(counters):
    """Every client there arrives from the proxy's address: a window on it would be everyone's."""
    statuses = [await _attempt(counters, f"junk{n}@example.org", "172.18.0.5") for n in range(30)]

    assert statuses == [200] * 30
    assert await _attempt(counters, _OWNER, "172.18.0.5") == 200
    assert {"login_ip", "login_email_ip"}.isdisjoint(counters.calls)


async def test_behind_a_proxy_the_accounts_own_window_still_counts(counters, monkeypatch):
    monkeypatch.setenv("AGENT_LOCAL_LOGIN_ACCOUNT_RATE_LIMIT_PER_15MIN", "3")

    statuses = [await _attempt(counters, _OWNER, "10.0.0.7") for _ in range(4)]

    assert statuses == [200, 200, 200, 429]
    assert counters.count("login_email", _OWNER) == 4


async def test_sign_ins_behind_a_proxy_share_one_wide_window(counters, monkeypatch):
    """Guesses spread over many accounts stay capped, at ten times one address's limit."""
    monkeypatch.setenv("AGENT_LOCAL_LOGIN_RATE_LIMIT_PER_HOUR_PER_IP", "2")

    statuses = [await _attempt(counters, f"guess{n}@example.org", "172.18.0.5") for n in range(21)]

    assert statuses == [200] * 20 + [429]
    assert counters.count("login_ip_unresolved", "") == 21
    # Every request without an address of its own shares it, from any proxy.
    assert await _attempt(counters, _OWNER, "10.0.0.7") == 429
    # A refused attempt never reaches the account's own window.
    assert counters.count("login_email", _OWNER) == 0
    # A client whose address can be told keeps its own windows.
    assert await _attempt(counters, _OWNER, "198.51.100.7") == 200


async def test_behind_a_proxy_mail_shares_one_wide_window_and_sign_up_its_budget(counters):
    request = _request(counters, "192.168.1.20")

    assert auth.mail_rules(request, _OWNER)[0] == ("mail_ip_unresolved", "", 3600, 100)
    assert [rule[0] for rule in auth.mail_rules(request, _OWNER)[1:]] == [
        "mail_email",
        "mail_email_day",
    ]
    # Sign-up treats such a client as one whose address it cannot tell.
    assert [rule[0] for rule in auth.signup_rules(request)] == [
        "signup_unresolved",
        "signup_unresolved_day",
    ]


@pytest.mark.parametrize(
    ("address", "buckets"),
    [
        ("10.0.0.7", ["phone_send_ip_unresolved", "phone_send_ip_day_unresolved"]),
        ("198.51.100.7", ["phone_send_ip", "phone_send_ip_day"]),
    ],
)
async def test_text_messages_sent_are_capped_with_or_without_an_address(
    counters, monkeypatch, address, buckets
):
    """Each text costs money, and the per-number windows cannot see many numbers."""
    settings = {
        "accounts.sms_send_per_ip_hour": 1,
        "accounts.sms_send_per_ip_day": 100,
        "accounts.sms_send_per_phone_hour": 5,
        "accounts.sms_send_per_phone_day": 10,
    }
    monkeypatch.setattr(auth_phone, "integer_setting", settings.__getitem__)
    limit = 10 if address == "10.0.0.7" else 1
    sent = [f"+1555000{n:04d}" for n in range(limit + 1)]

    statuses = []
    for phone in sent:
        try:
            await auth_phone._send_quota(_request(counters, address), phone)
        except HTTPException as refused:
            statuses.append(refused.status_code)
        else:
            statuses.append(200)

    assert statuses == [200] * limit + [429]
    assert counters.calls[:2] == buckets
