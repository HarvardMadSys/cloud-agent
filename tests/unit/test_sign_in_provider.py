"""Signing in with an identity provider: its settings, its answers, its keys, and the proof."""

from __future__ import annotations

import asyncio
import base64
import dataclasses
import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from tests.support.owners import account_record
from tests.support.storage import partial_storage

from cloud_agent import settings
from cloud_agent.application.accounts import account_security, sign_in_provider as flow
from cloud_agent.application.models.model_sign_in import NoAnswer
from cloud_agent.domain.errors import Refused, Unavailable
from cloud_agent.domain.sign_in_provider import (
    IdentityProvider,
    configured_provider,
)

_VALUES = {
    "sign_in_provider.name": "  Example   Inference ",
    "sign_in_provider.authorize_url": "https://console.provider.example/authorize",
    "sign_in_provider.token_url": "https://api.provider.example/v1/identity/token",
    "sign_in_provider.jwks_url": "https://api.provider.example/v1/identity/jwks",
    "sign_in_provider.issuer": "https://api.provider.example",
    "sign_in_provider.client_id": "cloud-agent",
}
PROVIDER = IdentityProvider(
    name="Example Inference",
    authorize_url="https://console.provider.example/authorize",
    token_url="https://api.provider.example/v1/identity/token",
    jwks_url="https://api.provider.example/v1/identity/jwks",
    issuer="https://api.provider.example",
    client_id="cloud-agent",
)
CALLBACK = "https://agents.example.org/sign-in/provider"
_CIPHER_SECRET = "provider-sign-in-test-encryption-key-0123456789"


async def public(host: str, port: int) -> list[str]:
    return ["93.184.216.34"]


@pytest.fixture(scope="module")
def signing_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def jwk(key: rsa.RSAPrivateKey, kid: str = "key-1", **extra: Any) -> dict[str, Any]:
    published = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    return {**published, "kid": kid, "use": "sig", "alg": "RS256", **extra}


def token(key: Any, *, kid: str = "key-1", algorithm: str = "RS256", **claims: Any) -> str:
    now = datetime.now(UTC)
    body = {
        "iss": PROVIDER.issuer,
        "aud": PROVIDER.client_id,
        "sub": "user-42",
        "iat": now,
        "exp": now + timedelta(minutes=10),
        **claims,
    }
    return jwt.encode(
        {name: value for name, value in body.items() if value is not None},
        key,
        algorithm=algorithm,
        headers={"kid": kid},
    )


class Provider:
    """The provider's token and keys endpoints, answering as a test tells them."""

    def __init__(self, key: rsa.RSAPrivateKey) -> None:
        self.key = key
        self.kid = "key-1"
        self.claims: dict[str, Any] = {}
        self.token_status = 200
        self.token_body: Any = None
        self.keys_status = 200
        self.keys_body: Any = None
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path.endswith("/token"):
            body = self.token_body
            if body is None:
                body = {"access_token": token(self.key, kid=self.kid, **self.claims)}
            if isinstance(body, bytes):
                return httpx.Response(self.token_status, content=body)
            return httpx.Response(self.token_status, json=body)
        keys = self.keys_body if self.keys_body is not None else {"keys": [jwk(self.key, self.kid)]}
        return httpx.Response(self.keys_status, json=keys)

    def fetches(self, path: str) -> int:
        return sum(1 for request in self.requests if request.url.path.endswith(path))

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)


@pytest.fixture
def provider(signing_key) -> Provider:
    return Provider(signing_key)


async def identify(provider: Provider, keys: flow.ProviderKeys | None = None) -> str:
    return (await identity(provider, keys)).subject


async def identity(
    provider: Provider, keys: flow.ProviderKeys | None = None
) -> flow.ProviderIdentity:
    named, _token = await flow.identify(
        PROVIDER,
        code="one-time-code",
        verifier="v" * 64,
        callback=CALLBACK,
        keys=keys or flow.ProviderKeys(),
        resolve=public,
        transport=provider.transport,
    )
    return named


# ── Settings ─────────────────────────────────────────────────────────────


def test_a_complete_configuration_is_read_as_the_flow_uses_it():
    assert configured_provider(_VALUES) == PROVIDER


@pytest.mark.parametrize("key", ["sign_in_provider.issuer"])
def test_any_empty_connection_setting_turns_the_feature_off(key):
    assert configured_provider({**_VALUES, key: "  "}) is None


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("sign_in_provider.authorize_url", "http://console.provider.example/authorize"),
        ("sign_in_provider.jwks_url", "https:///no-host"),
        ("sign_in_provider.issuer", "https://api.provider.example with space"),
        ("sign_in_provider.name", "x" * 65),
    ],
)
def test_an_unusable_value_turns_the_feature_off_rather_than_failing_later(key, value):
    assert configured_provider({**_VALUES, key: value}) is None


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("sign_in_provider.name", "x" * 65),
        ("sign_in_provider.authorize_url", "https://console.provider.example/authorize?x=1"),
        ("sign_in_provider.token_url", "http://api.provider.example/v1/identity/token"),
        ("sign_in_provider.issuer", "two words"),
    ],
)
def test_the_settings_refuse_what_the_flow_would_refuse(key, value):
    with pytest.raises(ValueError):
        settings.SETTINGS_BY_KEY[key].validate(value)


def test_a_link_names_the_issuer_and_the_subject_together():
    assert PROVIDER.identity_key("user 42") == "https://api.provider.example user 42"


# ── The code exchange ────────────────────────────────────────────────────


async def test_the_exchange_posts_the_code_the_verifier_the_client_and_the_callback(provider):
    assert await identify(provider) == "user-42"
    exchange = next(r for r in provider.requests if r.url.path.endswith("/token"))
    assert exchange.method == "POST"
    assert str(exchange.url) == PROVIDER.token_url
    assert json.loads(exchange.content) == {
        "code": "one-time-code",
        "code_verifier": "v" * 64,
        "client_id": "cloud-agent",
        "redirect_uri": CALLBACK,
    }


@pytest.mark.parametrize("status", [400])
async def test_a_client_error_is_the_provider_declining_the_code(provider, status):
    provider.token_status = status
    provider.token_body = {"detail": {"error": {"type": "invalid_grant"}}}
    with pytest.raises(Refused) as refused:
        await identify(provider)
    assert refused.value.type == "provider_sign_in_refused"
    assert provider.fetches("/jwks") == 0


async def test_an_account_the_provider_does_not_let_in_is_told_apart_from_a_declined_code(
    provider, caplog
):
    caplog.set_level("INFO", logger=flow.logger.name)
    provider.token_status = 403
    provider.token_body = {"detail": {"error": {"type": "account_unavailable"}}}
    with pytest.raises(Refused) as refused:
        await identify(provider)
    assert refused.value.type == "provider_account_unavailable"
    assert [getattr(record, "refusal", None) for record in caplog.records] == [
        "provider_account_unavailable"
    ]


@pytest.mark.parametrize("body", [{"detail": "Forbidden"}, b"<html>blocked</html>", {"error": []}])
async def test_a_403_that_does_not_name_the_account_is_a_declined_code(provider, body):
    provider.token_status = 403
    provider.token_body = body
    with pytest.raises(Refused) as refused:
        await identify(provider)
    assert refused.value.type == "provider_sign_in_refused"


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (429, {"detail": "slow down"}),
        (200, b"<html>not json</html>"),
        (200, {"token_type": "Bearer"}),
        (200, {"access_token": "x" * (8 * 1024 + 1)}),
        (200, b"[" + b"0," * 40_000 + b"0]"),
    ],
)
async def test_an_answer_without_a_token_is_an_outage(provider, status, body):
    provider.token_status = status
    provider.token_body = body
    with pytest.raises(Unavailable) as down:
        await identify(provider)
    assert down.value.type == "provider_sign_in_unavailable"


async def test_the_exchange_never_dials_an_address_the_egress_policy_refuses(provider):
    async def private(host: str, port: int) -> list[str]:
        return ["10.0.0.5"]

    with pytest.raises(Unavailable):
        await flow.identify(
            PROVIDER,
            code="code",
            verifier="verifier",
            callback=CALLBACK,
            keys=flow.ProviderKeys(),
            resolve=private,
            transport=provider.transport,
        )
    assert provider.requests == []


async def test_a_redirect_is_never_followed():
    seen: list[httpx.Request] = []

    def redirect(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(307, headers={"Location": "https://elsewhere.example/token"})

    with pytest.raises(Unavailable):
        await flow.exchange_code(
            PROVIDER,
            code="code",
            verifier="verifier",
            callback=CALLBACK,
            resolve=public,
            transport=httpx.MockTransport(redirect),
        )
    assert [str(request.url) for request in seen] == [PROVIDER.token_url]


async def test_an_oversized_code_is_refused_before_anything_is_dialled(provider):
    with pytest.raises(Refused):
        await flow.exchange_code(
            PROVIDER,
            code="c" * 2049,
            verifier="verifier",
            callback=CALLBACK,
            resolve=public,
            transport=provider.transport,
        )
    assert provider.requests == []


# ── The identity token ───────────────────────────────────────────────────


def _other_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.mark.parametrize(
    "claims",
    [
        {"aud": "another-client"},
        {"iss": "https://elsewhere.example"},
        {"exp": timedelta(minutes=-5)},
        {"iat": timedelta(minutes=5)},
        {"sub": None},
        {"sub": "user\n42"},
    ],
)
async def test_a_token_that_is_not_for_this_deployment_now_is_refused(provider, claims):
    # A time is an offset from when the test runs. A datetime made at
    # collection ages with the session: a future ``iat`` stops being refused
    # once the test runs more than four minutes after collection.
    now = datetime.now(UTC)
    provider.claims = {
        name: now + value if isinstance(value, timedelta) else value
        for name, value in claims.items()
    }
    with pytest.raises(Refused) as refused:
        await identify(provider)
    assert refused.value.type == "provider_sign_in_refused"


@pytest.mark.parametrize(
    ("claims", "email"),
    [
        ({}, None),
        ({"email": "Ada@example.org", "email_verified": True}, "Ada@example.org"),
        ({"email": "ada@example.org"}, None),
        ({"email": "ada@example.org", "email_verified": False}, None),
        ({"email": "ada@example.org", "email_verified": "true"}, None),
        ({"email": "not an@address", "email_verified": True}, None),
        ({"email": "ada\n@example.org", "email_verified": True}, None),
        ({"email": "ada", "email_verified": True}, None),
        ({"email": f"{'a' * 320}@example.org", "email_verified": True}, None),
        ({"email": ["ada@example.org"], "email_verified": True}, None),
    ],
)
async def test_the_token_may_name_a_verified_email_and_a_bad_one_refuses_nobody(
    provider, claims, email
):
    provider.claims = claims
    assert await identity(provider) == flow.ProviderIdentity("user-42", email)


async def test_a_minute_of_clock_difference_is_allowed(provider):
    provider.claims = {"exp": datetime.now(UTC) - timedelta(seconds=30)}
    assert await identify(provider) == "user-42"


async def test_a_token_another_key_signed_under_a_published_kid_is_refused(provider):
    provider.token_body = {"access_token": token(_other_key(), kid="key-1")}
    with pytest.raises(Refused):
        await identify(provider)


async def test_only_rs256_is_accepted(provider):
    provider.token_body = {
        "access_token": token("a-shared-secret-of-32-bytes-0123", algorithm="HS256")
    }
    with pytest.raises(Refused):
        await identify(provider)
    assert provider.fetches("/jwks") == 0


def test_only_published_rsa_signing_keys_of_2048_bits_or_more_count(signing_key):
    weak = rsa.generate_private_key(public_exponent=65537, key_size=1024)
    private = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(signing_key))
    curve = json.loads(
        jwt.algorithms.ECAlgorithm.to_jwk(ec.generate_private_key(ec.SECP256R1()).public_key())
    )
    keys = flow.public_keys(
        {
            "keys": [
                jwk(signing_key, "good"),
                {
                    name: value
                    for name, value in jwk(signing_key, "plain").items()
                    if name not in ("use", "alg")
                },
                jwk(signing_key, "encryption", use="enc"),
                jwk(signing_key, "other-algorithm", alg="RS512"),
                {**private, "kid": "private", "use": "sig"},
                jwk(weak, "weak"),
                {**curve, "kid": "curve", "use": "sig"},
                {key: value for key, value in jwk(signing_key).items() if key != "kid"},
                "not a key",
            ]
        }
    )
    assert sorted(keys) == ["good", "plain"]
    assert flow.public_keys({"keys": "nope"}) == {}
    assert flow.public_keys(["keys"]) == {}


# ── The provider's keys ──────────────────────────────────────────────────


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


async def test_keys_are_kept_five_minutes(provider):
    clock = Clock()
    keys = flow.ProviderKeys(clock=clock)
    await identify(provider, keys)
    clock.now += flow.KEYS_TTL_S - 1
    await identify(provider, keys)
    assert provider.fetches("/jwks") == 1
    clock.now += 1
    await identify(provider, keys)
    assert provider.fetches("/jwks") == 2


async def test_a_rotated_key_is_fetched_at_once_and_a_made_up_kid_at_most_twice_a_minute(
    provider,
):
    clock = Clock()
    keys = flow.ProviderKeys(clock=clock)
    await identify(provider, keys)
    clock.now += flow.KEYS_REFETCH_S
    provider.key = _other_key()
    provider.kid = "key-2"
    assert await identify(provider, keys) == "user-42"
    assert provider.fetches("/jwks") == 2

    provider.token_body = {"access_token": token(provider.key, kid="made-up")}
    for _ in range(3):
        with pytest.raises(Refused):
            await identify(provider, keys)
    assert provider.fetches("/jwks") == 2
    clock.now += flow.KEYS_REFETCH_S
    with pytest.raises(Refused):
        await identify(provider, keys)
    assert provider.fetches("/jwks") == 3


@pytest.mark.parametrize(("status", "body"), [(500, {"keys": []}), (200, {})])
async def test_keys_that_cannot_be_read_are_an_outage(provider, status, body):
    provider.keys_status = status
    provider.keys_body = body
    with pytest.raises(Unavailable) as down:
        await identify(provider)
    assert down.value.type == "provider_sign_in_unavailable"


def _unreachable_keys(provider: Provider, monkeypatch) -> None:
    answers = provider.handler

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/jwks"):
            raise httpx.ConnectTimeout("no answer")
        return answers(request)

    monkeypatch.setattr(provider, "handler", handler)


@pytest.mark.parametrize("status", [None, 502])
async def test_kept_keys_serve_for_an_hour_while_the_provider_cannot_be_asked(
    provider, monkeypatch, status
):
    clock = Clock()
    keys = flow.ProviderKeys(clock=clock)
    await identify(provider, keys)
    if status is None:
        _unreachable_keys(provider, monkeypatch)
    else:
        provider.keys_status = status
    clock.now += flow.KEYS_OUTAGE_S - 1
    assert await identify(provider, keys) == "user-42"
    clock.now += 1
    with pytest.raises(Unavailable):
        await identify(provider, keys)


def _answer_keys(provider: Provider, status: int, body: Any) -> None:
    provider.keys_status = status
    provider.keys_body = body


@pytest.mark.parametrize(
    ("status", "body"),
    [(200, {"keys": []}), (404, {}), (200, {"keys": [], "padding": "x" * (64 * 1024)})],
)
async def test_an_answer_without_keys_drops_the_kept_ones(provider, status, body):
    """The provider withdrew them: an outage that follows does not bring them back."""
    clock = Clock()
    keys = flow.ProviderKeys(clock=clock)
    await identify(provider, keys)
    _answer_keys(provider, status, body)
    clock.now += flow.KEYS_TTL_S
    with pytest.raises(Unavailable):
        await identify(provider, keys)
    _answer_keys(provider, 502, None)
    with pytest.raises(Unavailable):
        await identify(provider, keys)


async def test_a_key_missing_from_the_new_ones_is_refused_in_an_outage_too(provider):
    clock = Clock()
    keys = flow.ProviderKeys(clock=clock)
    old = token(provider.key)
    await identify(provider, keys)
    provider.key = _other_key()
    provider.kid = "key-2"
    provider.token_body = {"access_token": old}
    clock.now += flow.KEYS_TTL_S
    with pytest.raises(Refused):
        await identify(provider, keys)
    _answer_keys(provider, 502, None)
    clock.now += flow.KEYS_TTL_S
    with pytest.raises(Unavailable):
        await identify(provider, keys)


async def test_a_keys_address_that_is_no_longer_allowed_is_no_outage(provider):
    clock = Clock()
    keys = flow.ProviderKeys(clock=clock)
    await identify(provider, keys)
    clock.now += flow.KEYS_TTL_S

    async def private(_host: str, _port: int) -> list[str]:
        return ["10.0.0.8"]

    with pytest.raises(Unavailable):
        await keys.key(PROVIDER, "key-1", resolve=private, transport=provider.transport)


async def test_sign_ins_in_an_outage_share_one_failed_fetch(provider, monkeypatch):
    clock = Clock()
    keys = flow.ProviderKeys(clock=clock)
    await identify(provider, keys)
    clock.now += flow.KEYS_TTL_S
    asked = 0
    both_wait = asyncio.Event()

    async def no_answer(*_args: Any, **_kwargs: Any) -> tuple[int, Any]:
        nonlocal asked
        asked += 1
        await both_wait.wait()
        raise NoAnswer

    monkeypatch.setattr(flow, "bounded_request", no_answer)
    signing_in = [asyncio.create_task(keys.key(PROVIDER, "key-1")) for _ in range(2)]
    for _ in range(5):
        await asyncio.sleep(0)
    both_wait.set()
    first, second = await asyncio.gather(*signing_in)
    assert first is second
    clock.now += flow.KEYS_REFETCH_S - 1
    await keys.key(PROVIDER, "key-1")
    assert asked == 1
    clock.now += 1
    await keys.key(PROVIDER, "key-1")
    assert asked == 2


async def test_an_outage_does_not_accept_a_key_that_was_never_kept(provider):
    clock = Clock()
    keys = flow.ProviderKeys(clock=clock)
    await identify(provider, keys)
    provider.keys_status = 502
    provider.token_body = {"access_token": token(provider.key, kid="made-up")}
    clock.now += flow.KEYS_TTL_S
    with pytest.raises(Unavailable):
        await identify(provider, keys)


# ── The state ────────────────────────────────────────────────────────────


class FakeStates:
    """``agent_oauth_states`` in memory: hashed, bound, single use, kept on a mismatch."""

    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}

    async def create_oauth_state(
        self, *, state_hash, user_id, provider, code_verifier_ciphertext, expires_at
    ):
        self.rows[state_hash] = {
            "user_id": user_id,
            "provider": provider,
            "code_verifier_ciphertext": code_verifier_ciphertext,
            "expires_at": expires_at,
            "consumed_at": None,
            "created_at": datetime.now(UTC),
        }

    async def count_recent_oauth_states(self, *, user_id, provider, seconds):
        cutoff = datetime.now(UTC) - timedelta(seconds=seconds)
        return sum(
            1
            for row in self.rows.values()
            if row["user_id"] == user_id
            and row["provider"] == provider
            and row["created_at"] > cutoff
        )

    async def consume_oauth_state(self, *, state_hash, user_id, provider):
        row = self.rows.get(state_hash)
        if row is None or row["user_id"] != user_id or row["provider"] != provider:
            return None
        if row["consumed_at"] is not None or row["expires_at"] <= datetime.now(UTC):
            return None
        row["consumed_at"] = datetime.now(UTC)
        return dict(row)


@pytest.fixture
def cipher_key(monkeypatch):
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "settings-root-key-for-provider-tests-01")
    settings.apply_settings(
        1, settings.encode_changes({"source_control_encryption_key": _CIPHER_SECRET})
    )
    yield
    settings.reset_settings()


def _query(url: str) -> dict[str, str]:
    return {name: values[0] for name, values in parse_qs(urlsplit(url).query).items()}


async def test_the_authorization_request_carries_the_client_the_callback_and_an_s256_challenge(
    cipher_key,
):
    states = FakeStates()
    store = partial_storage(source_control=states)
    url = await flow.begin(
        store, PROVIDER, callback=CALLBACK, flow="sign_in", binding=flow.browser_binding("b1")
    )
    assert url.startswith(f"{PROVIDER.authorize_url}?")
    query = _query(url)
    assert query["client_id"] == "cloud-agent"
    assert query["redirect_uri"] == CALLBACK
    assert query["code_challenge_method"] == "S256"
    kind, verifier = await flow.consume(
        store, state=query["state"], browser_value="b1", account_id=None
    )
    assert kind == "sign_in"
    digest = hashlib.sha256(verifier.encode()).digest()
    assert query["code_challenge"] == base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    [row] = states.rows.values()
    assert row["provider"] == "provider-sign-in"
    assert row["user_id"] == flow.browser_binding("b1") != "b1"
    assert verifier not in row["code_verifier_ciphertext"]


async def test_a_sign_in_finishes_only_in_the_browser_that_started_it(cipher_key):
    states = FakeStates()
    store = partial_storage(source_control=states)
    url = await flow.begin(
        store, PROVIDER, callback=CALLBACK, flow="sign_in", binding=flow.browser_binding("b1")
    )
    state = _query(url)["state"]
    for browser_value, account_id in ((None, None), ("b2", None), (None, "account-1")):
        with pytest.raises(Refused) as refused:
            await flow.consume(
                store, state=state, browser_value=browser_value, account_id=account_id
            )
        assert refused.value.type == "provider_sign_in_expired"
    # Nothing above spent it: the browser that started it still can, once.
    assert (await flow.consume(store, state=state, browser_value="b1", account_id=None))[
        0
    ] == "sign_in"
    with pytest.raises(Refused):
        await flow.consume(store, state=state, browser_value="b1", account_id=None)


async def test_a_link_finishes_only_for_the_account_that_started_it(cipher_key):
    """The browser's own sign-in is tried first; not matching it does not end the search."""
    states = FakeStates()
    store = partial_storage(source_control=states)
    # The browser still holds a sign-in it left before starting the link.
    await flow.begin(
        store, PROVIDER, callback=CALLBACK, flow="sign_in", binding=flow.browser_binding("b1")
    )
    url = await flow.begin(store, PROVIDER, callback=CALLBACK, flow="link", binding="account-1")
    state = _query(url)["state"]
    with pytest.raises(Refused):
        await flow.consume(store, state=state, browser_value="b1", account_id="account-2")
    kind, _ = await flow.consume(store, state=state, browser_value="b1", account_id="account-1")
    assert kind == "link"
    assert await flow.links_started(store, "account-1") == 1
    assert await flow.links_started(store, "account-2") == 0


# ── Confirming the owner of an account without a password or phone ───────


class _Accounts:
    def __init__(self, stored: str | None) -> None:
        self.stored = stored

    async def stored_password_hash(self, account_id: str) -> str | None:
        return self.stored


class _Flows:
    def __init__(self, stored: str | None = None) -> None:
        self.accounts = _Accounts(stored)


def _provider_only(**changes: Any):
    return dataclasses.replace(
        account_record("acct-1", email=None),
        email=None,
        email_verified=False,
        provider_key=PROVIDER.identity_key("user-42"),
        **changes,
    )


async def test_a_fresh_provider_sign_in_confirms_an_account_with_nothing_else():
    started = datetime.now(UTC) - account_security.PROVIDER_PROOF_WINDOW + timedelta(seconds=5)
    assert (
        await account_security.confirm_owner(
            _Flows(),  # type: ignore[arg-type]
            None,
            _provider_only(),
            password=None,
            phone_code=None,
            purpose="set_password",
            session_started_at=started,
        )
        is None
    )


@pytest.mark.parametrize(
    "started", [None, datetime.now(UTC) - timedelta(minutes=11)], ids=["unknown", "stale"]
)
async def test_an_older_session_asks_the_owner_to_sign_in_with_the_provider_again(started):
    with pytest.raises(account_security.OwnerProofRequired, match="sign in again"):
        await account_security.confirm_owner(
            _Flows(),  # type: ignore[arg-type]
            None,
            _provider_only(),
            password=None,
            phone_code=None,
            purpose="delete_account",
            session_started_at=started,
        )


async def test_an_account_with_a_password_is_still_asked_for_it_however_fresh_its_session():
    with pytest.raises(account_security.WrongPassword):
        await account_security.confirm_owner(
            _Flows(stored="$argon2id$stored"),  # type: ignore[arg-type]
            None,
            _provider_only(has_password=True),
            password=None,
            phone_code=None,
            purpose="bind_email",
            session_started_at=datetime.now(UTC),
        )
