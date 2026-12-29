"""How sign-in attempts are counted, without a database."""

from __future__ import annotations

from collections import Counter
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import BackgroundTasks, HTTPException
from starlette.requests import Request
from starlette.responses import Response

from cloud_agent.accounts import config, device_cookie
from cloud_agent.accounts.tokens import rate_limit_key
from cloud_agent.api import auth, auth_phone
from cloud_agent.schemas.accounts import PhoneCodeRequest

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
    monkeypatch.delenv("AGENT_TRUST_PROXY_HEADERS", raising=False)
    return _Counters()


def _request(counters: _Counters, address: str, cookie: str = "") -> Request:
    app = SimpleNamespace(state=SimpleNamespace(storage=SimpleNamespace(local_accounts=counters)))
    headers = [(b"cookie", cookie.encode())] if cookie else []
    return Request({"type": "http", "headers": headers, "client": (address, 40000), "app": app})


async def _attempt(counters: _Counters, email: str, address: str, cookie: str = "") -> int:
    """The status the limits answer: 200 if the attempt goes on to the password check."""
    try:
        await auth.enforce_login_limits(_request(counters, address, cookie), email)
    except HTTPException as refused:
        return refused.status_code
    return 200


def _recognized(email: str) -> str:
    """The cookie of a browser that has just signed in to ``email``."""
    answer = Response()
    device_cookie.remember_device(answer, [email], None)
    return answer.headers["set-cookie"].split(";", 1)[0]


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
    with pytest.raises(HTTPException) as refused:
        await auth.enforce_login_limits(_request(counters, "198.51.100.9"), composed)
    assert refused.value.status_code == 429
    # A refusal waits for the window that refused.
    assert refused.value.headers["Retry-After"] == str(15 * 60)
    assert counters.count("login_email", composed) == 5


@pytest.mark.parametrize("malformed", ["not-an-email", "owner@example.org."])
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


async def test_a_recognized_browser_has_a_window_nobody_else_fills(counters):
    address, cookie = "198.51.100.12", _recognized(_OWNER)
    assert [await _attempt(counters, _OWNER, address) for _ in range(6)] == [200] * 5 + [429]
    statuses = [await _attempt(counters, _OWNER, address, cookie) for _ in range(6)]
    assert statuses == [200] * 5 + [429]


async def test_an_accounts_recognized_browsers_share_one_window(counters, monkeypatch):
    monkeypatch.setenv("AGENT_LOCAL_LOGIN_ACCOUNT_RATE_LIMIT_PER_15MIN", "8")
    browsers = [_recognized(_OWNER) for _ in range(15)]
    statuses = [await _attempt(counters, _OWNER, "198.51.100.13", one) for one in browsers[:14]]
    # Past the eight they share, they count like any other browser at their address.
    assert statuses == [200] * (8 + 5) + [429]
    assert await _attempt(counters, _OWNER, "198.51.100.14", browsers[14]) == 200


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
    assert auth.signup_rules(request, vouched=True) == rules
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
    }
    monkeypatch.setattr(auth_phone, "integer_setting", settings.__getitem__)
    limit = 10 if address == "10.0.0.7" else 1

    statuses = []
    for _ in range(limit + 1):
        try:
            await auth_phone._send_quota(_request(counters, address))
        except HTTPException as refused:
            statuses.append(refused.status_code)
        else:
            statuses.append(200)

    assert statuses == [200] * limit + [429]
    assert counters.calls[:2] == buckets


@pytest.mark.parametrize(
    ("address", "checked"),
    [
        ("198.51.100.7", 6),
        # A proxy's address, which many clients share, has no window for them to fill.
        ("10.0.0.7", 8),
    ],
)
async def test_an_address_gets_a_few_captcha_checks_for_each_code_it_may_ask_for(
    counters, monkeypatch, address, checked
):
    settings = {
        "accounts.sms_send_per_ip_hour": 2,
        "accounts.sms_send_per_ip_day": 100,
        "accounts.sms_send_cooldown_s": 60,
    }
    monkeypatch.setattr(auth_phone, "integer_setting", settings.__getitem__)
    send = AsyncMock()
    flows = SimpleNamespace(require_enabled=lambda: None, send_code=send)
    monkeypatch.setattr(auth_phone, "phone_flows", lambda request: flows)
    captcha = AsyncMock(return_value=False)
    monkeypatch.setattr(auth_phone, "verify_captcha", captcha)
    body = PhoneCodeRequest(phone="+8613800138000", purpose="login", turnstile_token="token")

    async def ask(client: str) -> int:
        try:
            await auth_phone.send_phone_code(body, _request(counters, client), BackgroundTasks())
        except HTTPException as refused:
            return refused.status_code
        return 200

    statuses = [await ask(address) for _ in range(8)]

    assert statuses == [400] * checked + [429] * (8 - checked)
    assert captcha.await_count == checked
    # A failed captcha uses up none of the codes the address may ask for.
    assert {"phone_send_ip", "phone_send_ip_unresolved"}.isdisjoint(counters.calls)
    send.assert_not_awaited()
    captcha.return_value = True
    assert await ask("198.51.100.8") == 200
    send.assert_awaited_once()
