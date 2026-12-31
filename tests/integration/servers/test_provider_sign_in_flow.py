"""Signing in with an identity provider, end to end: HTTP, real Postgres, a provider in memory.

The application is the real one with the local identity stand-ins the lifespan
installs. The provider's token and keys endpoints are an
``httpx.MockTransport`` the flow dials instead of the network, and the test
plays its authorization page: it reads the request the browser was sent with,
issues a code for its PKCE challenge, and sends the browser back. Each test is
one path a person takes: a first sign-in that creates the account, coming
back, linking from Account settings and unlinking, and what is refused.
"""

from __future__ import annotations

import base64
import hashlib
import itertools
import json
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
import pytest_asyncio
from cryptography.hazmat.primitives.asymmetric import rsa
from httpx import ASGITransport, AsyncClient
from tests.support.local_accounts import (
    LOCAL_SECRET,
    PASSWORD,
    act,
    make_account,
)
from tests.support.services import use_services

from cloud_agent import settings
from cloud_agent.accounts import config
from cloud_agent.application.accounts import sign_in_provider as flow
from cloud_agent.application.models import model_sign_in
from cloud_agent.storage._sql.local_erasure import has_work
from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_ADMIN_TOKEN = "admin-token-for-tests-0123456789abcdef"
_ADMIN = {"authorization": f"Bearer {_ADMIN_TOKEN}"}
_WEB = "https://agents.example/agents"
_CALLBACK = f"{_WEB}/sign-in/provider"
_ISSUER = "https://gateway.example"
_FLOW_COOKIE = "__Host-cloud_agent_provider_flow"
_PROVIDER = {
    "sign_in_provider.name": "Example Inference",
    "sign_in_provider.authorize_url": "https://console.gateway.example/authorize",
    "sign_in_provider.token_url": "https://gateway.example/v1/identity/token",
    "sign_in_provider.jwks_url": "https://gateway.example/v1/identity/jwks",
    "sign_in_provider.issuer": _ISSUER,
    "sign_in_provider.client_id": "cloud-agent",
}
_revisions = itertools.count(1)


def _configure(**overrides: Any) -> None:
    settings.apply_settings(
        next(_revisions),
        settings.encode_changes(
            {
                "web_base_url": _WEB,
                "source_control_encryption_key": "provider-sign-in-flow-test-key-0123456789",
                **_PROVIDER,
                **overrides,
            }
        ),
    )


def _s256(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


class Provider:
    """The identity provider: its page, played by :meth:`authorize`, and its two endpoints."""

    def __init__(self, key: rsa.RSAPrivateKey) -> None:
        self.key = key
        self.codes: dict[str, dict[str, str]] = {}
        self.claims: dict[str, Any] = {}

    def authorize(self, url: str, subject: str) -> tuple[str, str]:
        """Sign ``subject`` in at the provider: the code and state it sends the browser back with."""
        assert url.startswith(f"{_PROVIDER['sign_in_provider.authorize_url']}?")
        query = {name: values[0] for name, values in parse_qs(urlsplit(url).query).items()}
        assert query["client_id"] == "cloud-agent"
        assert query["redirect_uri"] == _CALLBACK
        assert query["code_challenge_method"] == "S256"
        code = secrets.token_urlsafe(24)
        self.codes[code] = {
            "subject": subject,
            "challenge": query["code_challenge"],
            "redirect_uri": query["redirect_uri"],
            "client_id": query["client_id"],
        }
        return code, query["state"]

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/identity/jwks":
            published = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))
            return httpx.Response(200, json={"keys": [{**published, "kid": "k1", "alg": "RS256"}]})
        body = json.loads(request.content)
        claim = self.codes.pop(body["code"], None)
        if (
            claim is None
            or claim["client_id"] != body["client_id"]
            or claim["redirect_uri"] != body["redirect_uri"]
            or claim["challenge"] != _s256(body["code_verifier"])
        ):
            return httpx.Response(400, json={"detail": {"error": {"type": "invalid_grant"}}})
        now = datetime.now(UTC)
        claims = {
            "iss": _ISSUER,
            "aud": "cloud-agent",
            "sub": claim["subject"],
            "iat": now,
            "exp": now + timedelta(minutes=10),
            **self.claims,
        }
        token = jwt.encode(claims, self.key, algorithm="RS256", headers={"kid": "k1"})
        return httpx.Response(200, json={"access_token": token, "token_type": "Bearer"})


@pytest.fixture(scope="module")
def signing_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def provider(signing_key, monkeypatch) -> Provider:
    """The flow dials this provider instead of the network; its address check passes."""
    fake = Provider(signing_key)

    async def public(url, *, resolve=None):
        return None

    monkeypatch.setattr(model_sign_in, "guard_base_url", public)
    monkeypatch.setattr(
        "cloud_agent.outbound.clients.pinned_transport",
        lambda **_: httpx.MockTransport(fake.handler),
    )
    monkeypatch.setattr(flow, "PROVIDER_KEYS", flow.ProviderKeys())
    return fake


@pytest_asyncio.fixture
async def env(pool, monkeypatch):
    monkeypatch.setenv(config.ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    monkeypatch.setenv("ADMIN_TOKEN", _ADMIN_TOKEN)
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "settings-root-key-for-provider-flow-0")
    config._derived.cache_clear()
    _configure()
    from cloud_agent.app import create_app

    app = create_app()
    storage = Storage(pool)
    use_services(app, storage=storage)
    yield app
    settings.reset_settings()


def _browser(app) -> AsyncClient:
    return AsyncClient(
        transport=ASGITransport(app=app), base_url="https://test", follow_redirects=False
    )


async def _start(http: AsyncClient) -> str:
    started = await http.post("/v1/auth/provider/start", json={"accepted_tos": True})
    assert started.status_code == 200, started.text
    return started.json()["authorization_url"]


async def _finish(http: AsyncClient, code: str, state: str) -> Any:
    return await http.post("/v1/auth/provider/finish", json={"code": code, "state": state})


async def _continue_with(http: AsyncClient, provider: Provider, subject: str) -> Any:
    """Press Continue, sign in at the provider as ``subject``, and come back."""
    return await _finish(http, *provider.authorize(await _start(http), subject))


async def _rows(pool, sql: str, *args: Any) -> list[dict[str, Any]]:
    async with pool.acquire() as conn:
        return [dict(row) for row in await conn.fetch(sql, *args)]


async def _admin(http: AsyncClient, app, account_id: str, action: str) -> Any:
    record = await app.state.services.storage.local_accounts.get_account(account_id)
    assert record is not None
    return await http.patch(
        f"/v1/admin/accounts/{account_id}",
        json={"action": action, "expected_version": record.version},
        headers=_ADMIN,
    )


async def test_a_first_sign_in_creates_a_linked_account_that_waits_for_approval(
    env, pool, provider
):
    async with _browser(env) as http:
        options = (await http.get("/v1/auth/options")).json()
        assert options["sign_in_provider"] == {"name": "Example Inference"}
        # The settings the web server renders /login from name it too (#1679).
        config = (await http.get("/v1/auth/config")).json()
        assert config["sign_in_provider"] == options["sign_in_provider"]
        # No mail transport is set here, so email sign-up cannot run, yet Continue signs up.
        assert options["signup_enabled"] is False
        assert options["phone_signup_enabled"] is False
        assert options["provider_signup_enabled"] is True

        created = await _continue_with(http, provider, "gateway-user-1")
        assert created.status_code == 200, created.text
        body = created.json()
        assert body["outcome"] == "created"
        assert body["session"]["identity"]["provider_linked"] is True
        assert body["session"]["agent_access"]["allowed"] is False

        account = await http.get("/v1/auth/account")
        assert account.status_code == 200
        assert account.json()["provider_linked"] is True
        assert account.json()["has_password"] is False
        assert account.json()["email"] is None
        account_id = body["session"]["id"]

    [identity] = await _rows(
        pool,
        "SELECT kind, value, value_normalized, verified_by FROM agent_local_login_identities "
        "WHERE account_id = $1",
        account_id,
    )
    assert identity == {
        "kind": "provider",
        "value": "gateway-user-1",
        "value_normalized": f"{_ISSUER} gateway-user-1",
        "verified_by": "provider",
    }
    audit = await _rows(
        pool,
        "SELECT action, actor_id, details FROM agent_admin_audit_log "
        "WHERE target_user_id = $1 ORDER BY id",
        account_id,
    )
    assert [(row["action"], row["actor_id"]) for row in audit] == [
        ("agent.local_account.signup", "anonymous")
    ]
    assert json.loads(audit[0]["details"])["method"] == "provider"
    [event] = await _rows(
        pool,
        "SELECT method, identifier, outcome FROM agent_local_login_events WHERE account_id = $1",
        account_id,
    )
    assert event == {
        "method": "provider",
        "identifier": "provider:gateway-user-1",
        "outcome": "success",
    }


async def _save(pool, **changed: Any) -> None:
    """Save settings as another process does; :func:`_configure` sets what this one has read."""
    await Storage(pool).settings.seed_settings({})
    await Storage(pool).settings.update_settings(
        settings.encode_changes(changed), actor_id="admin:bo", admin_ip="203.0.113.7"
    )


async def test_approve_new_accounts_lets_the_provider_admit_people_at_once(env, pool, provider):
    await _save(pool, **{"sign_in_provider.approve_new_accounts": True})
    async with _browser(env) as http:
        created = await _continue_with(http, provider, "gateway-user-3")
    assert created.json()["outcome"] == "created"
    assert created.json()["session"]["agent_access"]["allowed"] is True
    approvals = await _rows(
        pool,
        "SELECT actor_id FROM agent_admin_audit_log WHERE action = 'agent.local_account.approve' "
        "AND target_user_id = $1",
        created.json()["session"]["id"],
    )
    assert approvals == [{"actor_id": "sign-in-provider"}]


async def test_approve_new_accounts_counts_as_it_is_saved_then(env, pool, provider):
    """Not as this process read it, which may be five seconds ago, or longer in an outage."""
    _configure(**{"sign_in_provider.approve_new_accounts": True})
    await _save(pool, **{"sign_in_provider.approve_new_accounts": False})
    async with _browser(env) as http:
        created = await _continue_with(http, provider, "gateway-user-30")
    assert created.json()["outcome"] == "created"
    assert created.json()["session"]["agent_access"]["allowed"] is False


async def test_closed_sign_up_refuses_a_new_account_but_lets_a_linked_one_in(env, pool, provider):
    async with _browser(env) as http:
        created = await _continue_with(http, provider, "gateway-user-4")
    _configure(**{"accounts.signup_enabled": False})
    async with _browser(env) as http:
        assert (await http.get("/v1/auth/options")).json()["provider_signup_enabled"] is False
        refused = await _continue_with(http, provider, "gateway-user-5")
        assert refused.status_code == 403
        assert refused.json()["detail"]["error"]["type"] == "signup_disabled"
        assert (
            await _rows(
                pool,
                "SELECT 1 FROM agent_local_login_identities WHERE value = 'gateway-user-5'",
            )
            == []
        )
        # Coming back from another browser signs in to the same account.
        returning = await _continue_with(http, provider, "gateway-user-4")
        assert returning.status_code == 200, returning.text
        assert returning.json()["outcome"] == "signed_in"
        assert returning.json()["session"]["id"] == created.json()["session"]["id"]
        assert (await http.get("/v1/auth/account")).status_code == 200


@pytest.mark.parametrize("window", ["hour", "day"])
async def test_people_behind_one_address_sign_up_past_the_email_limit_up_to_their_own(
    env, provider, pool, window
):
    _configure(**{"accounts.signup_per_hour": 1, f"accounts.provider_signup_per_{window}": 2})
    transport = ASGITransport(app=env, client=("203.0.113.9", 4000))

    async def sign_up(subject: str) -> Any:
        async with AsyncClient(transport=transport, base_url="https://test") as http:
            return await _continue_with(http, provider, subject)

    assert [(await sign_up(f"class-{n}")).status_code for n in range(3)] == [200, 200, 429]
    # The limit is on new accounts: someone who has one still signs in.
    assert (await sign_up("class-0")).json()["outcome"] == "signed_in"
    # Nor did they use up what email sign-up has left at this address.
    counted = await _rows(pool, "SELECT DISTINCT bucket FROM agent_local_auth_rate_limits")
    assert {row["bucket"] for row in counted}.isdisjoint({"signup_ip", "signup_ip_day"})


async def test_two_sign_ins_started_in_one_browser_each_finish(env, provider):
    """Two tabs share the browser's cookie: finishing one leaves it to the other."""
    async with _browser(env) as http:
        first = provider.authorize(await _start(http), "gateway-user-11")
        second = provider.authorize(await _start(http), "gateway-user-11")
        created = await _finish(http, *first)
        assert created.status_code == 200, created.text
        assert created.json()["outcome"] == "created"
        assert http.cookies.get(_FLOW_COOKIE) is not None
        again = await _finish(http, *second)
        assert again.status_code == 200, again.text
        assert again.json()["outcome"] == "signed_in"
        assert again.json()["session"]["id"] == created.json()["session"]["id"]


async def test_without_a_provider_nothing_is_offered_and_every_route_refuses(env, provider):
    _configure(**{"sign_in_provider.jwks_url": ""})
    async with _browser(env) as http:
        options = (await http.get("/v1/auth/options")).json()
        assert options.get("sign_in_provider") is None
        assert (await http.get("/v1/auth/config")).json()["sign_in_provider"] is None
        assert options["provider_signup_enabled"] is False
        started = await http.post("/v1/auth/provider/start", json={"accepted_tos": True})
        assert started.status_code == 404
        assert started.json()["detail"]["error"]["type"] == "sign_in_provider_unavailable"


async def test_continuing_requires_the_terms(env, provider):
    async with _browser(env) as http:
        refused = await http.post("/v1/auth/provider/start", json={"accepted_tos": False})
        assert refused.status_code == 400
        assert refused.json()["detail"]["error"]["type"] == "tos_required"


async def test_a_sign_in_finishes_only_in_the_browser_that_started_it(env, provider):
    async with _browser(env) as victim, _browser(env) as attacker:
        code, state = provider.authorize(await _start(attacker), "attacker-account")
        planted = await _finish(victim, code, state)
        assert planted.status_code == 400
        assert planted.json()["detail"]["error"]["type"] == "provider_sign_in_expired"
        assert (await victim.get("/v1/auth/account")).status_code == 401
        # The attempt spent neither the state nor the code.
        own = await _finish(attacker, code, state)
        assert own.status_code == 200, own.text
        replayed = await _finish(attacker, code, state)
        assert replayed.status_code == 400
        assert replayed.json()["detail"]["error"]["type"] == "provider_sign_in_expired"


async def test_a_token_for_another_service_is_refused_and_creates_nothing(env, pool, provider):
    provider.claims = {"aud": "another-service"}
    async with _browser(env) as http:
        refused = await _continue_with(http, provider, "gateway-user-6")
        assert refused.status_code == 400
        assert refused.json()["detail"]["error"]["type"] == "provider_sign_in_refused"
    assert await _rows(pool, "SELECT 1 FROM agent_local_accounts") == []


async def test_a_suspended_account_is_refused_as_a_password_sign_in_is(env, provider):
    async with _browser(env) as http:
        created = await _continue_with(http, provider, "gateway-user-7")
        account_id = created.json()["session"]["id"]
        assert (await _admin(http, env, account_id, "suspend")).status_code == 200
        refused = await _continue_with(http, provider, "gateway-user-7")
        assert refused.status_code == 403
        assert refused.json()["detail"]["error"]["type"] == "account_suspended"
        events = await http.get(f"/v1/admin/accounts/{account_id}/login-events", headers=_ADMIN)
        assert events.json()["events"][0]["failure_reason"] == "account_inactive"


async def test_an_owner_links_the_provider_after_confirming_and_then_signs_in_with_it(
    env, pool, provider
):
    account_id = await make_account(
        env.state.services.storage, "ada@example.org", admission="approved"
    )
    async with _browser(env) as http:
        signed_in = await http.post(
            "/v1/auth/login", json={"identifier": "ada@example.org", "password": PASSWORD}
        )
        assert signed_in.status_code == 200, signed_in.text
        unconfirmed = await http.post("/v1/auth/provider/link", json={})
        assert unconfirmed.status_code == 400
        assert unconfirmed.json()["detail"]["error"]["type"] == "wrong_password"

        started = await http.post("/v1/auth/provider/link", json={"password": PASSWORD})
        assert started.status_code == 200, started.text
        code, state = provider.authorize(started.json()["authorization_url"], "gateway-ada")
        linked = await _finish(http, code, state)
        assert linked.status_code == 200, linked.text
        assert linked.json() == {"outcome": "linked"}
        assert (await http.get("/v1/auth/account")).json()["provider_linked"] is True

        again = await http.post("/v1/auth/provider/link", json={"password": PASSWORD})
        assert again.status_code == 409
        assert again.json()["detail"]["error"]["type"] == "provider_already_linked"

    async with _browser(env) as other:
        returning = await _continue_with(other, provider, "gateway-ada")
        assert returning.json()["outcome"] == "signed_in"
        assert returning.json()["session"]["id"] == account_id
        assert returning.json()["session"]["agent_access"]["allowed"] is True
    assert await _rows(
        pool,
        "SELECT action FROM agent_admin_audit_log WHERE target_user_id = $1 "
        "AND action = 'agent.local_account.link_provider'",
        account_id,
    ) == [{"action": "agent.local_account.link_provider"}]


async def test_administrators_read_the_email_the_provider_named_last(env, provider):
    async def entry(http) -> dict[str, Any]:
        found = await http.get("/v1/admin/accounts", params={"q": "ADA@"}, headers=_ADMIN)
        assert found.status_code == 200, found.text
        (account,) = found.json()["accounts"]
        return account

    async with _browser(env) as http:
        provider.claims = {"email": "Ada@example.org", "email_verified": True}
        created = await _continue_with(http, provider, "gateway-ada")
        account = await entry(http)
        assert account["id"] == created.json()["session"]["id"]
        assert account["provider_email"] == "Ada@example.org"
        # It is no identity: the account has no email, and waits as any other does.
        assert account["email"] is None
        assert account["waitlist"]["status"] != "approved"

        provider.claims = {"email": "ada@new.example", "email_verified": True}
        await _continue_with(http, provider, "gateway-ada")
        assert (await entry(http))["provider_email"] == "ada@new.example"

        provider.claims = {}
        await _continue_with(http, provider, "gateway-ada")
        gone = await http.get("/v1/admin/accounts", params={"q": "ada@"}, headers=_ADMIN)
        assert gone.json()["accounts"] == []


async def test_a_sign_in_and_a_link_outlive_an_email_that_cannot_be_kept(
    env, pool, provider, monkeypatch
):
    accounts = env.state.services.storage.local_accounts

    async def broken(*_args: Any) -> None:
        raise ConnectionError

    monkeypatch.setattr(type(accounts), "record_provider_email", broken)
    provider.claims = {"email": "ada@example.org", "email_verified": True}
    account_id = await make_account(env.state.services.storage, "fay@example.org")
    async with _browser(env) as http:
        assert (await _continue_with(http, provider, "gateway-ada")).status_code == 200
    async with _browser(env) as http:
        await http.post(
            "/v1/auth/login", json={"identifier": "fay@example.org", "password": PASSWORD}
        )
        started = await http.post("/v1/auth/provider/link", json={"password": PASSWORD})
        linked = await _finish(
            http, *provider.authorize(started.json()["authorization_url"], "gateway-fay")
        )
        assert linked.json() == {"outcome": "linked"}
    assert await _rows(
        pool,
        "SELECT target_user_id FROM agent_admin_audit_log "
        "WHERE action = 'agent.local_account.link_provider'",
    ) == [{"target_user_id": account_id}]


async def test_a_provider_email_finds_and_promotes_no_account(env, provider):
    settings_email = "root@example.org"
    _configure(**{"accounts.admin_emails": settings_email})
    existing = await make_account(env.state.services.storage, settings_email)
    provider.claims = {"email": settings_email, "email_verified": True}
    async with _browser(env) as http:
        created = await _continue_with(http, provider, "gateway-root")
        assert created.json()["outcome"] == "created"
        session = created.json()["session"]
        assert session["id"] != existing
        assert session["agent_access"]["allowed"] is False


async def test_linking_keeps_the_email_and_unlinking_removes_it(env, provider):
    account_id = await make_account(env.state.services.storage, "eve@example.org")
    provider.claims = {"email": "eve@provider.example", "email_verified": True}
    async with _browser(env) as http:
        await http.post(
            "/v1/auth/login", json={"identifier": "eve@example.org", "password": PASSWORD}
        )
        started = await http.post("/v1/auth/provider/link", json={"password": PASSWORD})
        await _finish(http, *provider.authorize(started.json()["authorization_url"], "gateway-eve"))
        accounts = env.state.services.storage.local_accounts
        assert (await accounts.get_account(account_id)).provider_email == "eve@provider.example"
        await http.request("DELETE", "/v1/auth/account/provider", json={"password": PASSWORD})
        assert (await accounts.get_account(account_id)).provider_email is None


async def test_a_provider_account_links_to_one_account_here_only(env, provider):
    async with _browser(env) as http:
        await _continue_with(http, provider, "gateway-taken")
    await make_account(env.state.services.storage, "bea@example.org")
    async with _browser(env) as http:
        await http.post(
            "/v1/auth/login", json={"identifier": "bea@example.org", "password": PASSWORD}
        )
        started = await http.post("/v1/auth/provider/link", json={"password": PASSWORD})
        code, state = provider.authorize(started.json()["authorization_url"], "gateway-taken")
        refused = await _finish(http, code, state)
        assert refused.status_code == 409
        assert refused.json()["detail"]["error"]["type"] == "provider_identity_linked"
        assert (await http.get("/v1/auth/account")).json()["provider_linked"] is False


async def test_a_link_is_finished_only_by_the_account_that_started_it(env, provider):
    await make_account(env.state.services.storage, "cy@example.org")
    async with _browser(env) as http:
        await http.post(
            "/v1/auth/login", json={"identifier": "cy@example.org", "password": PASSWORD}
        )
        started = await http.post("/v1/auth/provider/link", json={"password": PASSWORD})
        code, state = provider.authorize(started.json()["authorization_url"], "gateway-cy")
    async with _browser(env) as stranger:
        refused = await _finish(stranger, code, state)
        assert refused.status_code == 400
        assert refused.json()["detail"]["error"]["type"] == "provider_sign_in_expired"


async def test_unlinking_keeps_another_way_in_and_ends_the_other_sessions(env, provider):
    account_id = await make_account(env.state.services.storage, "dee@example.org")
    async with _browser(env) as http, _browser(env) as elsewhere:
        await http.post(
            "/v1/auth/login", json={"identifier": "dee@example.org", "password": PASSWORD}
        )
        started = await http.post("/v1/auth/provider/link", json={"password": PASSWORD})
        await _finish(http, *provider.authorize(started.json()["authorization_url"], "gateway-dee"))
        assert (await _continue_with(elsewhere, provider, "gateway-dee")).status_code == 200

        # A session alone does not take a way in away: the owner confirms it.
        unproven = await http.request("DELETE", "/v1/auth/account/provider", json={})
        assert unproven.status_code == 400
        assert unproven.json()["detail"]["error"]["type"] == "wrong_password"
        assert (await http.get("/v1/auth/account")).json()["provider_linked"] is True

        unlinked = await http.request(
            "DELETE", "/v1/auth/account/provider", json={"password": PASSWORD}
        )
        assert unlinked.status_code == 200, unlinked.text
        assert unlinked.json()["provider_linked"] is False
        assert (await http.get("/v1/auth/account")).status_code == 200
        assert (await elsewhere.get("/v1/auth/account")).status_code == 401

        missing = await http.request(
            "DELETE", "/v1/auth/account/provider", json={"password": PASSWORD}
        )
        assert missing.status_code == 404
        assert missing.json()["detail"]["error"]["type"] == "provider_not_linked"

    async with _browser(env) as http:
        fresh = await _continue_with(http, provider, "gateway-dee")
        assert fresh.json()["outcome"] == "created"
        assert fresh.json()["session"]["id"] != account_id


async def test_an_account_that_signs_in_only_with_the_provider_cannot_unlink_it(env, provider):
    async with _browser(env) as http:
        await _continue_with(http, provider, "gateway-only")
        refused = await http.request("DELETE", "/v1/auth/account/provider", json={})
        assert refused.status_code == 409
        assert refused.json()["detail"]["error"]["type"] == "last_sign_in_method"


async def test_a_fresh_provider_sign_in_confirms_a_first_password(env, pool, provider):
    async with _browser(env) as http:
        created = await _continue_with(http, provider, "gateway-user-8")
        chosen = await http.post(
            "/v1/auth/account/password", json={"new_password": "Another1Horse"}
        )
        assert chosen.status_code == 200, chosen.text
        assert (await http.get("/v1/auth/account")).json()["has_password"] is True

        await _rows(
            pool,
            "UPDATE agent_local_sessions SET created_at = NOW() - INTERVAL '1 hour' "
            "WHERE account_id = $1",
            created.json()["session"]["id"],
        )
        stale = await http.post(
            "/v1/auth/account/delete",
            json={"confirm": created.json()["session"]["identity"]["label"]},
        )
        assert stale.status_code == 400
        assert stale.json()["detail"]["error"]["type"] == "wrong_password"


async def test_a_stale_session_of_a_provider_only_account_is_asked_to_sign_in_again(
    env, pool, provider
):
    async with _browser(env) as http:
        created = await _continue_with(http, provider, "gateway-user-9")
        await _rows(
            pool,
            "UPDATE agent_local_sessions SET created_at = NOW() - INTERVAL '1 hour' "
            "WHERE account_id = $1",
            created.json()["session"]["id"],
        )
        stale = await http.post("/v1/auth/account/password", json={"new_password": "Another1Horse"})
        assert stale.status_code == 400
        assert stale.json()["detail"]["error"]["type"] == "proof_required"
        assert "sign in again" in stale.json()["detail"]["error"]["message"]
        renewed = await _continue_with(http, provider, "gateway-user-9")
        assert renewed.json()["outcome"] == "signed_in"
        chosen = await http.post(
            "/v1/auth/account/password", json={"new_password": "Another1Horse"}
        )
        assert chosen.status_code == 200, chosen.text


async def test_a_provider_only_account_deletes_itself_by_its_id_and_stays_deleted(
    env, pool, provider
):
    async with _browser(env) as http:
        created = await _continue_with(http, provider, "gateway-user-10")
        session = created.json()["session"]
        # It has no email, login name or phone: it is known, and confirmed, by its id.
        assert session["identity"]["label"] == session["id"]
        deleted = await http.post("/v1/auth/account/delete", json={"confirm": session["id"]})
        assert deleted.status_code == 200, deleted.text
        assert (await http.get("/v1/session/me")).status_code == 401
        # As any identifier, the link stays with the deleted account until it is erased.
        again = await _continue_with(http, provider, "gateway-user-10")
        assert again.json()["detail"]["error"]["type"] == "account_deleted"
    assert await _rows(pool, "SELECT count(*) AS n FROM agent_local_accounts") == [{"n": 1}]


async def test_an_owner_who_continued_first_deletes_that_account_and_links_the_real_one(
    env, provider
):
    account_id = await make_account(
        env.state.services.storage, "eve@example.org", admission="approved"
    )
    async with _browser(env) as http:
        extra = (await _continue_with(http, provider, "gateway-eve")).json()["session"]["id"]
        gone = await http.post("/v1/auth/account/delete", json={"confirm": extra})
        assert gone.status_code == 200, gone.text
        await http.post(
            "/v1/auth/login", json={"identifier": "eve@example.org", "password": PASSWORD}
        )
        started = await http.post("/v1/auth/provider/link", json={"password": PASSWORD})
        linked = await _finish(
            http, *provider.authorize(started.json()["authorization_url"], "gateway-eve")
        )
        assert linked.status_code == 200, linked.text
    async with _browser(env) as http:
        returning = await _continue_with(http, provider, "gateway-eve")
        assert returning.json()["session"]["id"] == account_id


async def test_the_refusal_of_a_closed_account_s_link_names_who_can_help(env, provider):
    await make_account(env.state.services.storage, "eve@example.org")
    async with _browser(env) as http:
        extra = (await _continue_with(http, provider, "gateway-eve")).json()["session"]["id"]
        await act(env.state.services.storage, extra, "delete")
        await http.post(
            "/v1/auth/login", json={"identifier": "eve@example.org", "password": PASSWORD}
        )
        started = await http.post("/v1/auth/provider/link", json={"password": PASSWORD})
        refused = await _finish(
            http, *provider.authorize(started.json()["authorization_url"], "gateway-eve")
        )
    assert refused.status_code == 409
    error = refused.json()["detail"]["error"]
    assert error["type"] == "provider_identity_out_of_use"
    assert "An administrator can restore it, or erase it" in error["message"]


#: What the web app reads when a new account opens New task, Usage and each settings page.
_READ_BY_THE_PAGES = (
    "/v1/config",
    "/v1/search/tasks",
    "/v1/read-receipts",
    "/v1/environment-globals",
    "/v1/environments",
    "/v1/insights",
    "/v1/integrations",
    "/v1/mcp/connections",
    "/v1/memories",
    "/v1/memories/projects",
    "/v1/model-connections",
    "/v1/model-connections/kept-models",
    "/v1/profile",
    "/v1/task-groups",
    "/v1/tasks",
    "/v1/skills",
    "/v1/ssh-servers",
    "/v1/subscription-logins",
    "/v1/team-join-requests",
    "/v1/teams",
    "/v1/auth/account",
    "/v1/session/me",
)


async def test_looking_around_leaves_a_new_account_without_work(env, pool, provider):
    """Or the extra account of someone who only looked could not give its link up."""
    await _save(pool, **{"sign_in_provider.approve_new_accounts": True})
    async with _browser(env) as http:
        created = (await _continue_with(http, provider, "gateway-eve")).json()["session"]
        assert created["agent_access"]["allowed"] is True
        answers = {path: (await http.get(path)).status_code for path in _READ_BY_THE_PAGES}
    assert set(answers.values()) == {200}, answers
    async with pool.acquire() as conn:
        assert not await has_work(conn, created["id"])
