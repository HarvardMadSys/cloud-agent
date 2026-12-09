"""Signing in, and linking an account, with the configured identity provider.

:func:`begin` issues a single-use state with a PKCE verifier only this service
holds (encrypted in ``agent_oauth_states``, ten minutes) and answers the
provider's authorization page, with the callback, the state and the S256
challenge. A sign-in's state is bound to the browser that asked, through a
random value in an ``HttpOnly`` cookie (:func:`browser_binding`), so a code
cannot be finished in another browser and nobody can sign a victim's browser
in to an account of their own. A link's state is bound to the account that
asked, once its owner confirmed it. :func:`consume` spends the state for that
browser or that account, and :func:`identify` exchanges the code and the
verifier for the provider's identity token, checks it with the keys the
provider publishes and keeps the subject alone: the token is never stored or
logged.

:func:`sign_in_linked`, :func:`create_linked_account` and :func:`link` then
use that subject. A link is made only by signing in with the provider account
it names, never by matching an email or any other attribute
(``docs/agents/specs/2026-12-06-provider-sign-in.md``).

The exchange and the key fetch are the only calls to the provider, made from
the control plane to the address the egress policy checked, without
redirects, and bounded in time and size. Nothing here runs during a turn.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import urlencode

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey

from cloud_agent.accounts import tokens
from cloud_agent.accounts.config import (
    LocalAuthNotConfigured,
    local_session_ttl_s,
    mail_web_base_url,
    session_cookie_is_secure,
)
from cloud_agent.application.accounts import SignedIn, refuse_unusable_account
from cloud_agent.application.model_connection_check import CheckStop, guard_base_url
from cloud_agent.application.model_sign_in import pkce_pair
from cloud_agent.domain.accounts import IdentifierTaken
from cloud_agent.domain.errors import Refused, Unavailable
from cloud_agent.domain.sign_in_provider import (
    CALLBACK_PATH,
    KEY_APPROVE,
    LINK_STATE_PROVIDER,
    MAX_SUBJECT_CHARS,
    SIGN_IN_PROVIDER_SETTINGS,
    IdentityProvider,
    configured_provider,
)
from cloud_agent.logging_utils import get_logger
from cloud_agent.mcp.http_body import IDENTITY_ENCODING_HEADERS, iter_response_bytes
from cloud_agent.mcp.transports import pinned_transport
from cloud_agent.settings import boolean_setting, text_setting
from cloud_agent.source_control.source_control import (
    OAuthStateError,
    SourceControlCipher,
    SourceControlError,
    consume_oauth_state,
    issue_oauth_state,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterable

    from cloud_agent.application.accounts import LocalAccountFlows
    from cloud_agent.domain.accounts import AccountRecord
    from cloud_agent.ports import SourceControlRepository

logger = get_logger(__name__)

Flow = Literal["sign_in", "link"]

#: The ``agent_oauth_states.provider`` of each flow, apart from every other flow's.
STATE_PROVIDERS: dict[Flow, str] = {"sign_in": "provider-sign-in", "link": LINK_STATE_PROVIDER}
#: The audit actor of an approval that ``approve_new_accounts`` gives.
PROVIDER_ACTOR = "sign-in-provider"
#: How many links one account may start in an hour. Each that comes back makes
#: this service exchange a code, so one account cannot spend the provider's
#: patience with this address for everyone.
LINKS_PER_HOUR = 5
#: Seconds the provider's keys are kept, and the least between two fetches
#: for a kid the kept keys lack.
KEYS_TTL_S = 300.0
KEYS_REFETCH_S = 30.0
#: Seconds of clock difference allowed with the provider on ``iat`` and ``exp``.
LEEWAY_S = 60

_VERIFIER_DOMAIN = b"cloud-agent/provider-sign-in-verifier/v1"
_BROWSER_PREFIX = "browser:"
_TIMEOUT = httpx.Timeout(15.0, connect=10.0)
#: A token answer and a key set are each one short JSON object.
_MAX_ANSWER_BYTES = 64 * 1024
_MAX_TOKEN_CHARS = 8 * 1024
_MAX_CODE_CHARS = 2048
_MAX_KID_CHARS = 256
_MIN_KEY_BITS = 2048
_HOUR_SECONDS = 3600


# ── Configuration ────────────────────────────────────────────────────────


def sign_in_provider() -> IdentityProvider | None:
    """The provider as the settings configure it now, or ``None`` while one is missing."""
    return configured_provider(
        {
            setting.key: text_setting(setting.key)
            for setting in SIGN_IN_PROVIDER_SETTINGS
            if setting.key != KEY_APPROVE
        }
    )


def callback_url() -> str | None:
    """The web app's page the provider sends the browser back to, or ``None`` without one."""
    try:
        base = mail_web_base_url(allow_http=not session_cookie_is_secure())
    except LocalAuthNotConfigured:
        return None
    return f"{base}{CALLBACK_PATH}"


def offered_provider() -> IdentityProvider | None:
    """The provider the sign-in pages offer: configured, with a page to come back to."""
    provider = sign_in_provider()
    return provider if provider is not None and callback_url() is not None else None


def ready_provider() -> tuple[IdentityProvider, str]:
    """The provider and the callback, when this deployment offers signing in with it."""
    provider = sign_in_provider()
    callback = callback_url()
    if provider is None or callback is None:
        raise Refused(
            "not_found",
            "sign_in_provider_unavailable",
            "This deployment does not offer signing in with another service.",
        )
    return provider, callback


def approves_new_accounts() -> bool:
    """Whether an account the provider's sign-in creates is approved at once."""
    return boolean_setting(KEY_APPROVE)


# ── The authorization request ────────────────────────────────────────────


def browser_binding(value: str) -> str:
    """The ``user_id`` a sign-in's state is bound to: the browser's cookie value, hashed."""
    return _BROWSER_PREFIX + hashlib.sha256(value.encode("utf-8")).hexdigest()


def _unconfigured() -> Unavailable:
    return Unavailable(
        "sign_in_provider_unconfigured",
        "Signing in with another service needs the deployment's credential encryption key.",
    )


def _verifier_cipher() -> SourceControlCipher:
    try:
        return SourceControlCipher(domain=_VERIFIER_DOMAIN)
    except SourceControlError:
        raise _unconfigured() from None


def _expired() -> Refused:
    return Refused(
        "invalid",
        "provider_sign_in_expired",
        "This sign-in expired, was already used, or was started in another browser. Start again.",
    )


def _refused(provider: IdentityProvider) -> Refused:
    return Refused(
        "invalid",
        "provider_sign_in_refused",
        f"{provider.name} did not confirm who you are. Start again.",
    )


def _down(provider: IdentityProvider) -> Unavailable:
    return Unavailable(
        "provider_sign_in_unavailable",
        f"{provider.name} could not be reached. Try again in a few minutes.",
    )


async def begin(
    store: SourceControlRepository,
    provider: IdentityProvider,
    *,
    callback: str,
    flow: Flow,
    binding: str,
) -> str:
    """Issue the flow's state and verifier, bound to ``binding``; answer where to send the browser."""
    verifier, challenge = pkce_pair()
    state = await issue_oauth_state(
        store,
        user_id=binding,
        provider=STATE_PROVIDERS[flow],
        cipher=_verifier_cipher(),
        code_verifier=verifier,
    )
    query = urlencode(
        {
            "client_id": provider.client_id,
            "redirect_uri": callback,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    logger.info(
        "agent_provider_sign_in_started",
        extra={"event": "agent_provider_sign_in_started", "flow": flow},
    )
    return f"{provider.authorize_url}?{query}"


async def links_started(store: SourceControlRepository, account_id: str) -> int:
    """How many links the account started in the last hour, finished or not."""
    return await store.count_recent_oauth_states(
        user_id=account_id, provider=STATE_PROVIDERS["link"], seconds=_HOUR_SECONDS
    )


async def consume(
    store: SourceControlRepository,
    *,
    state: str,
    browser_value: str | None,
    account_id: str | None,
) -> tuple[Flow, str]:
    """Spend the state of this browser's sign-in or this account's link: which, and its verifier.

    A state that belongs to neither is left as it was and refused as an
    expired one is, so the answer never tells which part did not match.
    """
    cipher = _verifier_cipher()
    bindings: list[tuple[Flow, str]] = []
    if browser_value:
        bindings.append(("sign_in", browser_binding(browser_value)))
    if account_id:
        bindings.append(("link", account_id))
    for flow, binding in bindings:
        try:
            verifier = await consume_oauth_state(
                store,
                state=state,
                user_id=binding,
                provider=STATE_PROVIDERS[flow],
                cipher=cipher,
            )
        except OAuthStateError:
            continue
        except SourceControlError:
            raise _unconfigured() from None
        if not verifier:
            break
        return flow, verifier
    raise _expired()


# ── The provider's answer ────────────────────────────────────────────────


async def _request(
    provider: IdentityProvider,
    method: str,
    url: str,
    *,
    body: dict[str, str] | None = None,
    resolve: Callable[[str, int], Awaitable[Iterable[str]]] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[int, Any]:
    """One request to the provider, dialled to the address the egress policy checked.

    Its status and its JSON body (``None`` when it is not JSON). No redirect is
    followed and the body is read up to a bound; anything that fails on the
    way is an outage.
    """
    try:
        await guard_base_url(url, resolve=resolve)
    except CheckStop:
        raise _down(provider) from None
    chunks: list[bytes] = []
    try:
        async with (
            httpx.AsyncClient(
                transport=transport or pinned_transport(),
                follow_redirects=False,
                trust_env=False,
                timeout=_TIMEOUT,
                headers=IDENTITY_ENCODING_HEADERS,
            ) as client,
            client.stream(method, url, json=body) as response,
        ):
            status = response.status_code
            total = 0
            async for chunk in iter_response_bytes(response):
                total += len(chunk)
                if total > _MAX_ANSWER_BYTES:
                    raise _down(provider)
                chunks.append(chunk)
    except (httpx.HTTPError, OSError):
        raise _down(provider) from None
    try:
        return status, json.loads(b"".join(chunks))
    except ValueError:
        return status, None


async def exchange_code(
    provider: IdentityProvider,
    *,
    code: str,
    verifier: str,
    callback: str,
    resolve: Callable[[str, int], Awaitable[Iterable[str]]] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> str:
    """The identity token the provider issues for this code and verifier.

    A 4xx is the provider declining this code (``Refused``); any other answer
    that carries no token is an outage (``Unavailable``).
    """
    if not code or len(code) > _MAX_CODE_CHARS:
        raise _refused(provider)
    status, answer = await _request(
        provider,
        "POST",
        provider.token_url,
        body={
            "code": code,
            "code_verifier": verifier,
            "client_id": provider.client_id,
            "redirect_uri": callback,
        },
        resolve=resolve,
        transport=transport,
    )
    if 400 <= status < 500 and status not in (408, 429):
        logger.info(
            "agent_provider_sign_in_refused",
            extra={"event": "agent_provider_sign_in_refused", "http_status": status},
        )
        raise _refused(provider)
    token = answer.get("access_token") if isinstance(answer, dict) else None
    if status != 200 or not isinstance(token, str) or not 0 < len(token) <= _MAX_TOKEN_CHARS:
        logger.warning(
            "agent_provider_sign_in_exchange_failed",
            extra={"event": "agent_provider_sign_in_exchange_failed", "http_status": status},
        )
        raise _down(provider)
    return token


def public_keys(answer: Any) -> dict[str, RSAPublicKey]:
    """The RS256 verification keys of a JWKS answer, by kid; what is not one is left out.

    Only RSA public keys of at least 2048 bits, published for signatures,
    count: a private key, another algorithm or a weak key verifies nothing.
    """
    entries = answer.get("keys") if isinstance(answer, dict) else None
    keys: dict[str, RSAPublicKey] = {}
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict) or entry.get("kty") != "RSA":
            continue
        kid = entry.get("kid")
        if not isinstance(kid, str) or not 0 < len(kid) <= _MAX_KID_CHARS:
            continue
        if entry.get("use", "sig") != "sig" or entry.get("alg", "RS256") != "RS256":
            continue
        try:
            key = jwt.PyJWK(entry, algorithm="RS256").key
        except (jwt.PyJWTError, ValueError, TypeError):
            continue
        if isinstance(key, RSAPublicKey) and key.key_size >= _MIN_KEY_BITS:
            keys[kid] = key
    return keys


@dataclass(frozen=True)
class _KeySet:
    url: str
    fetched_at: float
    keys: dict[str, RSAPublicKey]


class ProviderKeys:
    """The provider's published keys, kept :data:`KEYS_TTL_S` seconds.

    A rotation is seen at once: a token whose kid the kept keys lack fetches
    them again, though at most once every :data:`KEYS_REFETCH_S` seconds, so a
    run of made-up kids costs the provider one request each half minute.
    """

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        """Start empty; ``clock`` is for tests."""
        self._clock = clock
        self._held: _KeySet | None = None
        self._lock = asyncio.Lock()

    def _current(self, provider: IdentityProvider) -> _KeySet | None:
        held = self._held
        if held is None or held.url != provider.jwks_url:
            return None
        return held if self._clock() - held.fetched_at < KEYS_TTL_S else None

    async def key(
        self,
        provider: IdentityProvider,
        kid: str,
        *,
        resolve: Callable[[str, int], Awaitable[Iterable[str]]] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> RSAPublicKey:
        """The key ``kid`` names, fetching the keys when they are stale or lack it."""
        held = self._current(provider)
        if held is None or kid not in held.keys:
            async with self._lock:
                held = self._current(provider)
                if held is None or (
                    kid not in held.keys and self._clock() - held.fetched_at >= KEYS_REFETCH_S
                ):
                    held = await self._fetch(provider, resolve=resolve, transport=transport)
        key = held.keys.get(kid)
        if key is None:
            logger.info(
                "agent_provider_sign_in_unknown_key",
                extra={"event": "agent_provider_sign_in_unknown_key"},
            )
            raise _refused(provider)
        return key

    async def _fetch(
        self,
        provider: IdentityProvider,
        *,
        resolve: Callable[[str, int], Awaitable[Iterable[str]]] | None,
        transport: httpx.AsyncBaseTransport | None,
    ) -> _KeySet:
        status, answer = await _request(
            provider, "GET", provider.jwks_url, resolve=resolve, transport=transport
        )
        keys = public_keys(answer) if status == 200 else {}
        if not keys:
            logger.warning(
                "agent_provider_sign_in_keys_failed",
                extra={"event": "agent_provider_sign_in_keys_failed", "http_status": status},
            )
            raise _down(provider)
        held = _KeySet(provider.jwks_url, self._clock(), keys)
        self._held = held
        return held


#: The keys every request shares.
PROVIDER_KEYS = ProviderKeys()


def _key_id(provider: IdentityProvider, token: str) -> str:
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError:
        raise _refused(provider) from None
    kid = header.get("kid")
    if (
        header.get("alg") != "RS256"
        or not isinstance(kid, str)
        or not 0 < len(kid) <= _MAX_KID_CHARS
    ):
        raise _refused(provider)
    return kid


def _usable_subject(value: Any) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= MAX_SUBJECT_CHARS
        and value == value.strip()
        and value.isprintable()
    )


def subject_of(provider: IdentityProvider, token: str, key: RSAPublicKey) -> str:
    """The subject of an identity token ``key`` signed for this deployment, or the refusal.

    RS256 only, with the configured issuer, the client id as audience, and
    ``sub``, ``iat`` and ``exp`` present, allowing :data:`LEEWAY_S` seconds of
    clock difference.
    """
    try:
        claims = jwt.decode(
            token,
            key=key,
            algorithms=["RS256"],
            audience=provider.client_id,
            issuer=provider.issuer,
            leeway=LEEWAY_S,
            options={"require": ["iss", "aud", "sub", "iat", "exp"]},
        )
    except jwt.PyJWTError as exc:
        logger.info(
            "agent_provider_sign_in_token_refused",
            extra={"event": "agent_provider_sign_in_token_refused", "reason": type(exc).__name__},
        )
        raise _refused(provider) from None
    subject = claims.get("sub")
    if not _usable_subject(subject):
        raise _refused(provider)
    return str(subject)


async def identify(
    provider: IdentityProvider,
    *,
    code: str,
    verifier: str,
    callback: str,
    keys: ProviderKeys | None = None,
    resolve: Callable[[str, int], Awaitable[Iterable[str]]] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> str:
    """Who the provider says signed in: exchange the code, check the token, keep its subject."""
    token = await exchange_code(
        provider,
        code=code,
        verifier=verifier,
        callback=callback,
        resolve=resolve,
        transport=transport,
    )
    key = await (keys or PROVIDER_KEYS).key(
        provider, _key_id(provider, token), resolve=resolve, transport=transport
    )
    return subject_of(provider, token, key)


# ── Accounts ─────────────────────────────────────────────────────────────


def _changed() -> Refused:
    return Refused(
        "conflict",
        "account_changed",
        "The account changed while you were signing in. Start again.",
    )


async def sign_in_linked(
    flows: LocalAccountFlows, account: AccountRecord, identity_key: str
) -> SignedIn:
    """Open a session on the account linked to the provider account.

    The session is opened only while the account is still linked to it: the
    link is the proof, re-read under the account's lock as a password is.

    Raises:
        AccountDeleted, AccountSuspended: The account cannot sign in.
        Refused: ``account_changed`` when the account or its link changed.
    """
    refuse_unusable_account(account)
    token = tokens.new_session_token()
    session_id = tokens.new_session_id()
    opened = await flows.accounts.create_session(
        session_id=session_id,
        account_id=account.id,
        token_hash=tokens.session_hash(token),
        ttl_s=local_session_ttl_s(),
        provider_key=identity_key,
    )
    if opened is None:
        raise _changed()
    return SignedIn(
        token=token, account=await flows.promote_if_listed(opened), session_id=session_id
    )


async def create_linked_account(
    flows: LocalAccountFlows, provider: IdentityProvider, subject: str
) -> AccountRecord | None:
    """Create an account linked to the provider account, admitted as the settings say.

    Approved at once, by :data:`PROVIDER_ACTOR`, while ``approve_new_accounts``
    is on; otherwise as the sign-up policy approves an account without an
    email. ``None`` when another request linked the provider account first.
    """
    account_id = tokens.new_account_id()
    if not await flows.accounts.create_provider_account(
        account_id=account_id, subject=subject, identity_key=provider.identity_key(subject)
    ):
        return None
    if approves_new_accounts():
        approved = await flows.accounts.approve_by_policy(
            account_id=account_id, actor_id=PROVIDER_ACTOR
        )
        if approved is not None:
            return approved
    return (await flows.after_verified_identity(account_id, applied=False)).account


async def link(
    flows: LocalAccountFlows, provider: IdentityProvider, *, account_id: str, subject: str
) -> None:
    """Link the provider account to the signed-in account.

    Raises:
        Refused: ``provider_identity_linked`` when another account here is
            linked to it; ``provider_already_linked`` when this account is
            linked to another; ``account_changed`` when it is not active.
    """
    try:
        linked = await flows.accounts.link_provider(
            account_id=account_id, subject=subject, identity_key=provider.identity_key(subject)
        )
    except IdentifierTaken:
        raise Refused(
            "conflict",
            "provider_identity_linked",
            f"That {provider.name} account is already linked to another account here. "
            "Sign in with it, or unlink it from that account first.",
        ) from None
    if linked:
        return
    current = await flows.accounts.get_account(account_id)
    if current is not None and current.status == "active" and current.provider_key is not None:
        raise already_linked(provider)
    raise _changed()


def already_linked(provider: IdentityProvider) -> Refused:
    """The refusal for an account that is linked to a provider account already."""
    return Refused(
        "conflict",
        "provider_already_linked",
        f"This account is already linked to a {provider.name} account. Unlink it first.",
    )


__all__ = [
    "KEYS_REFETCH_S",
    "KEYS_TTL_S",
    "LEEWAY_S",
    "LINKS_PER_HOUR",
    "PROVIDER_ACTOR",
    "PROVIDER_KEYS",
    "STATE_PROVIDERS",
    "Flow",
    "ProviderKeys",
    "already_linked",
    "approves_new_accounts",
    "begin",
    "browser_binding",
    "callback_url",
    "consume",
    "create_linked_account",
    "exchange_code",
    "identify",
    "link",
    "links_started",
    "offered_provider",
    "public_keys",
    "ready_provider",
    "sign_in_linked",
    "sign_in_provider",
    "subject_of",
]
