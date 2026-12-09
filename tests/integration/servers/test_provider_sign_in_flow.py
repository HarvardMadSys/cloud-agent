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
    make_account,
    pool as pool,
)

from cloud_agent import settings
from cloud_agent.accounts import config, tokens
from cloud_agent.accounts.directory import LocalOwnerDirectory
from cloud_agent.accounts.passwords import hash_password
from cloud_agent.application import sign_in_provider as flow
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

    monkeypatch.setattr(flow, "guard_base_url", public)
    monkeypatch.setattr(flow, "pinned_transport", lambda: httpx.MockTransport(fake.handler))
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
    app.state.storage = storage
    app.state.owners = LocalOwnerDirectory(storage.local_accounts)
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
    record = await app.state.storage.local_accounts.get_account(account_id)
    assert record is not None
    return await http.patch(
        f"/v1/admin/accounts/{account_id}",
        json={"action": action, "expected_version": record.version},
        headers=_ADMIN,
    )


# ── A first sign-in, and coming back ─────────────────────────────────────


async def test_a_first_sign_in_creates_a_linked_account_that_waits_for_approval(
    env, pool, provider
):
    async with _browser(env) as http:
        options = await http.get("/v1/auth/options")
        assert options.json()["sign_in_provider"] == {"name": "Example Inference"}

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


async def test_coming_back_signs_in_to_the_same_account_from_any_browser(env, provider):
    async with _browser(env) as first:
        created = await _continue_with(first, provider, "gateway-user-2")
    async with _browser(env) as second:
        again = await _continue_with(second, provider, "gateway-user-2")
        assert again.status_code == 200, again.text
        assert again.json()["outcome"] == "signed_in"
        assert again.json()["session"]["id"] == created.json()["session"]["id"]
        assert (await second.get("/v1/auth/account")).status_code == 200


async def test_approve_new_accounts_lets_the_provider_admit_people_at_once(env, pool, provider):
    _configure(**{"sign_in_provider.approve_new_accounts": True})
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


async def test_closed_sign_up_refuses_a_new_account_but_lets_a_linked_one_in(env, pool, provider):
    async with _browser(env) as http:
        await _continue_with(http, provider, "gateway-user-4")
    _configure(**{"accounts.signup_enabled": False})
    async with _browser(env) as http:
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
        returning = await _continue_with(http, provider, "gateway-user-4")
        assert returning.status_code == 200, returning.text
        assert returning.json()["outcome"] == "signed_in"


async def test_sign_up_through_the_provider_needs_no_mail_only_open_sign_up(env, provider):
    """No mail transport is set here, so email sign-up cannot run, yet Continue signs up."""
    async with _browser(env) as http:
        options = (await http.get("/v1/auth/options")).json()
        assert options["signup_enabled"] is False
        assert options["phone_signup_enabled"] is False
        assert options["provider_signup_enabled"] is True
    _configure(**{"accounts.signup_enabled": False})
    async with _browser(env) as http:
        assert (await http.get("/v1/auth/options")).json()["provider_signup_enabled"] is False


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
        assert options["provider_signup_enabled"] is False
        started = await http.post("/v1/auth/provider/start", json={"accepted_tos": True})
        assert started.status_code == 404
        assert started.json()["detail"]["error"]["type"] == "sign_in_provider_unavailable"


async def test_continuing_requires_the_terms(env, provider):
    async with _browser(env) as http:
        refused = await http.post("/v1/auth/provider/start", json={"accepted_tos": False})
        assert refused.status_code == 400
        assert refused.json()["detail"]["error"]["type"] == "tos_required"


# ── What a sign-in may not do ────────────────────────────────────────────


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


# ── Linking from Account settings, and unlinking ──────────────────────────


async def test_an_owner_links_the_provider_after_confirming_and_then_signs_in_with_it(
    env, pool, provider
):
    account_id = await make_account(env.state.storage, "ada@example.org", admission="approved")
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


async def test_a_provider_account_links_to_one_account_here_only(env, provider):
    async with _browser(env) as http:
        await _continue_with(http, provider, "gateway-taken")
    await make_account(env.state.storage, "bea@example.org")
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
    await make_account(env.state.storage, "cy@example.org")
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
    account_id = await make_account(env.state.storage, "dee@example.org")
    async with _browser(env) as http, _browser(env) as elsewhere:
        await http.post(
            "/v1/auth/login", json={"identifier": "dee@example.org", "password": PASSWORD}
        )
        started = await http.post("/v1/auth/provider/link", json={"password": PASSWORD})
        await _finish(http, *provider.authorize(started.json()["authorization_url"], "gateway-dee"))
        assert (await _continue_with(elsewhere, provider, "gateway-dee")).status_code == 200

        unlinked = await http.delete("/v1/auth/account/provider")
        assert unlinked.status_code == 200, unlinked.text
        assert unlinked.json()["provider_linked"] is False
        assert (await http.get("/v1/auth/account")).status_code == 200
        assert (await elsewhere.get("/v1/auth/account")).status_code == 401

        missing = await http.delete("/v1/auth/account/provider")
        assert missing.status_code == 404
        assert missing.json()["detail"]["error"]["type"] == "provider_not_linked"

    async with _browser(env) as http:
        fresh = await _continue_with(http, provider, "gateway-dee")
        assert fresh.json()["outcome"] == "created"
        assert fresh.json()["session"]["id"] != account_id


async def test_an_account_that_signs_in_only_with_the_provider_cannot_unlink_it(env, provider):
    async with _browser(env) as http:
        await _continue_with(http, provider, "gateway-only")
        refused = await http.delete("/v1/auth/account/provider")
        assert refused.status_code == 409
        assert refused.json()["detail"]["error"]["type"] == "last_sign_in_method"


# ── Confirming changes on an account without a password ──────────────────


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


class _Texts:
    configured = True

    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    def send_code(self, phone: str, code: str) -> bool:
        self.sent.append((phone, code))
        return True

    def code_for(self, phone: str) -> str:
        return next(code for number, code in reversed(self.sent) if number == phone)


async def test_a_provider_only_account_binds_a_phone_after_a_fresh_sign_in(env, pool, provider):
    """AUTH-2: a number is a way in, confirmed as any; here by signing in with the provider."""
    _configure(**{"accounts.sms_enabled": True})
    texts = _Texts()
    env.state.sms_sender = texts
    phone = "+8613800138555"
    async with _browser(env) as http:
        created = await _continue_with(http, provider, "gateway-user-11")
        await _rows(
            pool,
            "UPDATE agent_local_sessions SET created_at = NOW() - INTERVAL '1 hour' "
            "WHERE account_id = $1",
            created.json()["session"]["id"],
        )
        sent = await http.post("/v1/auth/phone/code", json={"phone": phone, "purpose": "bind"})
        assert sent.status_code == 200, sent.text
        stale = await http.post(
            "/v1/auth/account/phone", json={"phone": phone, "code": texts.code_for(phone)}
        )
        assert stale.status_code == 400
        assert stale.json()["detail"]["error"]["type"] == "proof_required"
        renewed = await _continue_with(http, provider, "gateway-user-11")
        assert renewed.json()["outcome"] == "signed_in"
        bound = await http.post(
            "/v1/auth/account/phone", json={"phone": phone, "code": texts.code_for(phone)}
        )
        assert bound.status_code == 200, bound.text
        assert bound.json()["phone"] == phone


async def test_a_reclaiming_reset_unlinks_the_claimants_provider_account(env, pool, provider):
    """AUTH-1: a claimant's provider link outlived the holder's reset of an unproven address.

    Whoever signed up first with an address accepted unproven linked their own
    provider account; after the holder's reset it still signed in to the
    holder's account. The reset now unlinks it, and continuing with it makes a
    new account of its own.
    """
    storage = env.state.storage
    account_id = tokens.new_account_id()
    assert await storage.local_accounts.create_account(
        account_id=account_id,
        email="held@example.org",
        email_normalized="held@example.org",
        password_hash=await hash_password(PASSWORD),
        email_verified_by="policy",
    )
    async with _browser(env) as claimant:
        signed_in = await claimant.post(
            "/v1/auth/login", json={"identifier": "held@example.org", "password": PASSWORD}
        )
        assert signed_in.status_code == 200, signed_in.text
        started = await claimant.post("/v1/auth/provider/link", json={"password": PASSWORD})
        authorization = started.json()["authorization_url"]
        await _finish(claimant, *provider.authorize(authorization, "gateway-claimant"))
        assert (await claimant.get("/v1/auth/account")).json()["provider_linked"] is True

    token = tokens.new_email_token()
    await storage.local_accounts.issue_email_token(
        account_id=account_id,
        purpose="reset_password",
        token_hash=tokens.email_token_hash(token),
        ttl_s=3600,
    )
    async with _browser(env) as holder:
        reset = await holder.post(
            "/v1/auth/reset-password", json={"token": token, "password": "Holder1Pass"}
        )
        assert reset.json() == {"ok": True, "reclaimed": True}
        await holder.post(
            "/v1/auth/login", json={"identifier": "held@example.org", "password": "Holder1Pass"}
        )
        assert (await holder.get("/v1/auth/account")).json()["provider_linked"] is False

    async with _browser(env) as claimant:
        again = await _continue_with(claimant, provider, "gateway-claimant")
        assert again.json()["outcome"] == "created"
        assert again.json()["session"]["id"] != account_id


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
