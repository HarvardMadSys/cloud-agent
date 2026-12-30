"""Signing in, and linking an account, with the configured identity provider.

:func:`begin` issues a single-use state with a PKCE verifier only this service holds.
A sign-in's state is bound to the browser that asked, through an ``HttpOnly`` cookie,
so nobody can sign a victim's browser in to an account of their own; a link's is bound
to the account that asked. :func:`identify` exchanges the code for the provider's
identity token, checks it with the keys the provider publishes and answers the subject.
The token is never stored or logged; a link hands it back to the provider once, to allow
the owner's models there (:mod:`~cloud_agent.application.accounts.model_account_link`).

A link is made only by signing in with the provider account it names, never by matching
an email or any other attribute.
"""

from __future__ import annotations

import asyncio
import hashlib
import time
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import urlencode

import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey

from cloud_agent.accounts import tokens
from cloud_agent.accounts.config import (
    LocalAuthNotConfigured,
    local_session_ttl_s,
    mail_web_base_url,
    session_cookie_is_secure,
)
from cloud_agent.application.accounts.accounts import SignedIn, refuse_unusable_account
from cloud_agent.application.models.model_sign_in import NoAnswer, bounded_request, pkce_pair
from cloud_agent.domain.accounts import IdentifierTaken, ProviderLinkKept, ProviderLinkTaken
from cloud_agent.domain.errors import Refused, Unavailable
from cloud_agent.domain.sign_in_provider import (
    CALLBACK_PATH,
    KEY_APPROVE,
    KEY_CREATE,
    MAX_EMAIL_CHARS,
    MAX_SUBJECT_CHARS,
    SIGN_IN_PROVIDER_GROUP,
    IdentityProvider,
    configured_provider,
)
from cloud_agent.logging_utils import get_logger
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

    import httpx

    from cloud_agent.application.accounts.accounts import LocalAccountFlows
    from cloud_agent.domain.accounts import AccountRecord
    from cloud_agent.storage.assembly import Storage

logger = get_logger("cloud_agent.application.sign_in_provider")

Flow = Literal["sign_in", "link"]

#: The ``agent_oauth_states.provider`` of each flow, apart from every other flow's.
STATE_PROVIDERS: dict[Flow, str] = {"sign_in": "provider-sign-in", "link": "provider-link"}
#: How many links one account may start in an hour, so that it cannot spend the
#: provider's patience with this address for everyone.
LINKS_PER_HOUR = 5
#: How long the provider's keys are kept, and the least between two fetches for an
#: unknown kid or after a failed one.
KEYS_TTL_S = 300.0
KEYS_REFETCH_S = 30.0
#: How old the kept keys may be when they stand in for a fetch that failed.
KEYS_OUTAGE_S = 3600.0
#: Answers that mean the provider could not serve a request now, not that it declined it.
_BUSY = (408, 429)
#: Seconds of clock difference allowed with the provider on ``iat`` and ``exp``.
LEEWAY_S = 60

_VERIFIER_DOMAIN = b"cloud-agent/provider-sign-in-verifier/v1"
_BROWSER_PREFIX = "browser:"
_MAX_TOKEN_CHARS = 8 * 1024
_MAX_CODE_CHARS = 2048
_MAX_KID_CHARS = 256
_MIN_KEY_BITS = 2048
_HOUR_SECONDS = 3600


def sign_in_provider() -> IdentityProvider | None:
    """The provider as the settings configure it now, or ``None`` while one is missing."""
    return configured_provider(
        {
            setting.key: text_setting(setting.key)
            for setting in SIGN_IN_PROVIDER_GROUP.settings
            if setting.key not in (KEY_APPROVE, KEY_CREATE)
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
    """Whether an account the provider's sign-in creates is approved at once.

    As this process has read it: for display alone. The creation reads what is saved.
    """
    return boolean_setting(KEY_APPROVE)


def creates_accounts() -> bool:
    """Whether the provider's sign-in may create accounts, while sign-up is open."""
    return boolean_setting(KEY_CREATE)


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


def _account_unavailable(provider: IdentityProvider) -> Refused:
    return Refused(
        "forbidden",
        "provider_account_unavailable",
        f"{provider.name} does not let your account there sign in. Ask {provider.name} about it.",
    )


def _down(provider: IdentityProvider) -> Unavailable:
    return Unavailable(
        "provider_sign_in_unavailable",
        f"{provider.name} could not be reached. Try again in a few minutes.",
    )


async def begin(
    store: Storage,
    provider: IdentityProvider,
    *,
    callback: str,
    flow: Flow,
    binding: str,
    scope: str | None = None,
) -> str:
    """Issue the flow's state and verifier, bound to ``binding``; answer where to send the browser.

    ``scope`` is what the provider's page asks the person to allow besides signing in.
    """
    verifier, challenge = pkce_pair()
    state = await issue_oauth_state(
        store.source_control,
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
            **({"scope": scope} if scope else {}),
        }
    )
    logger.info(
        "agent_provider_sign_in_started",
        extra={"event": "agent_provider_sign_in_started", "flow": flow},
    )
    return f"{provider.authorize_url}?{query}"


async def links_started(store: Storage, account_id: str) -> int:
    """How many links the account started in the last hour, finished or not."""
    return await store.source_control.count_recent_oauth_states(
        user_id=account_id, provider=STATE_PROVIDERS["link"], seconds=_HOUR_SECONDS
    )


async def consume(
    store: Storage,
    *,
    state: str,
    browser_value: str | None,
    account_id: str | None,
) -> tuple[Flow, str]:
    """Spend the state of this browser's sign-in or this account's link: which, and its verifier.

    A state that belongs to neither is refused as an expired one is, so the answer never
    tells which part did not match.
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
                store.source_control,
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


async def _request(
    provider: IdentityProvider,
    method: str,
    url: str,
    *,
    body: dict[str, str] | None = None,
    resolve: Callable[[str, int], Awaitable[Iterable[str]]] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[int, Any]:
    try:
        return await bounded_request(method, url, body=body, resolve=resolve, transport=transport)
    except NoAnswer:
        raise _down(provider) from None


def _error_type(answer: Any) -> Any:
    """The ``detail.error.type`` of a provider's refusal, or ``None``."""
    for name in ("detail", "error", "type"):
        answer = answer.get(name) if isinstance(answer, dict) else None
    return answer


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

    A 4xx is the provider declining this code, or the person's account there
    (``Refused``); any other answer that carries no token is an outage
    (``Unavailable``).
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
    if 400 <= status < 500 and status not in _BUSY:
        unavailable = status == 403 and _error_type(answer) == "account_unavailable"
        refusal = _account_unavailable(provider) if unavailable else _refused(provider)
        logger.info(
            "agent_provider_sign_in_refused",
            extra={
                "event": "agent_provider_sign_in_refused",
                "http_status": status,
                "refusal": refusal.type,
            },
        )
        raise refusal
    token = answer.get("access_token") if isinstance(answer, dict) else None
    if status != 200 or not isinstance(token, str) or not 0 < len(token) <= _MAX_TOKEN_CHARS:
        logger.warning(
            "agent_provider_sign_in_exchange_failed",
            extra={"event": "agent_provider_sign_in_exchange_failed", "http_status": status},
        )
        raise _down(provider)
    return token


def public_keys(answer: Any) -> dict[str, RSAPublicKey]:
    """The RS256 verification keys of a JWKS answer, by kid; what is not one is left out."""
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
    #: When the provider last could not be asked for them since.
    failed_at: float | None = None


class ProviderKeys:
    """The provider's published keys, kept :data:`KEYS_TTL_S` seconds.

    An unknown kid fetches them again, so a rotation is seen at once, but at most once
    every :data:`KEYS_REFETCH_S` seconds. In an outage of the keys URL the kept keys serve
    until they are :data:`KEYS_OUTAGE_S` old, and it is asked again only every
    :data:`KEYS_REFETCH_S` seconds, so that sign-ins do not wait for one another. Any other
    answer without keys drops the kept ones, so that a later outage does not bring a
    withdrawn key back.
    """

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._held: _KeySet | None = None
        self._lock = asyncio.Lock()

    def _settled(self, provider: IdentityProvider, kid: str) -> _KeySet | None:
        """The kept keys, where they decide about ``kid`` without asking the provider."""
        held = self._held
        if held is None or held.url != provider.jwks_url:
            return None
        now = self._clock()
        age = now - held.fetched_at
        if held.failed_at is not None and now - held.failed_at < KEYS_REFETCH_S:
            return held if age < KEYS_OUTAGE_S else None
        return held if age < (KEYS_TTL_S if kid in held.keys else KEYS_REFETCH_S) else None

    async def key(
        self,
        provider: IdentityProvider,
        kid: str,
        *,
        resolve: Callable[[str, int], Awaitable[Iterable[str]]] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> RSAPublicKey:
        """The key ``kid`` names, fetching the keys when they are stale or lack it."""
        held = self._settled(provider, kid)
        if held is None:
            async with self._lock:
                held = self._settled(provider, kid)
                if held is None:
                    held = await self._fetch(provider, resolve=resolve, transport=transport)
        key = held.keys.get(kid)
        if key is None:
            if held.failed_at is not None:
                raise _down(provider)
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
        status: int | None = None
        answer = None
        reason: str | None = None
        try:
            status, answer = await bounded_request(
                "GET", provider.jwks_url, resolve=resolve, transport=transport
            )
        except NoAnswer as none:
            reason = none.reason
        keys = public_keys(answer) if status == 200 else {}
        if keys:
            self._held = _KeySet(provider.jwks_url, self._clock(), keys)
            return self._held
        logger.warning(
            "agent_provider_sign_in_keys_failed",
            extra={
                "event": "agent_provider_sign_in_keys_failed",
                "http_status": status,
                "reason": reason,
            },
        )
        outage = reason == "unreachable" if status is None else status >= 500 or status in _BUSY
        held, now = self._held, self._clock()
        self._held = None
        if (
            outage
            and held is not None
            and held.url == provider.jwks_url
            and now - held.fetched_at < KEYS_OUTAGE_S
        ):
            self._held = replace(held, failed_at=now)
            return self._held
        raise _down(provider)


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


@dataclass(frozen=True)
class ProviderIdentity:
    """Who signed in at the provider: its subject, and the verified email it named, if any."""

    subject: str
    email: str | None = None


def _named_email(claims: dict[str, Any]) -> str | None:
    """The email the token names, if it is usable and the token says it is verified.

    It is only shown, so an unusable one is left out rather than refusing the sign-in.
    """
    email = claims.get("email")
    if (
        not isinstance(email, str)
        or not 3 <= len(email) <= MAX_EMAIL_CHARS
        or "@" not in email
        or not email.isprintable()
        or any(char.isspace() for char in email)
        or claims.get("email_verified") is not True
    ):
        return None
    return email


def identity_of(provider: IdentityProvider, token: str, key: RSAPublicKey) -> ProviderIdentity:
    """Who an identity token ``key`` signed for this deployment names, or the refusal."""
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
    return ProviderIdentity(str(subject), _named_email(claims))


async def verified_identity(
    provider: IdentityProvider,
    token: str,
    *,
    keys: ProviderKeys | None = None,
    resolve: Callable[[str, int], Awaitable[Iterable[str]]] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> ProviderIdentity:
    """Who a token names, checked with the keys the provider publishes, or the refusal."""
    if len(token) > _MAX_TOKEN_CHARS:
        raise _refused(provider)
    key = await (keys or PROVIDER_KEYS).key(
        provider, _key_id(provider, token), resolve=resolve, transport=transport
    )
    return identity_of(provider, token, key)


async def verified_subject(provider: IdentityProvider, token: str) -> str:
    """The subject of a token, as :func:`verified_identity` checks it."""
    return (await verified_identity(provider, token)).subject


async def identify(
    provider: IdentityProvider,
    *,
    code: str,
    verifier: str,
    callback: str,
    keys: ProviderKeys | None = None,
    resolve: Callable[[str, int], Awaitable[Iterable[str]]] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[ProviderIdentity, str]:
    """Who the provider says signed in, and the checked token that names them."""
    token = await exchange_code(
        provider,
        code=code,
        verifier=verifier,
        callback=callback,
        resolve=resolve,
        transport=transport,
    )
    identity = await verified_identity(
        provider, token, keys=keys, resolve=resolve, transport=transport
    )
    return identity, token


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

    The link is the proof, re-read under the account's lock as a password is.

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


async def keep_email(
    flows: LocalAccountFlows, provider: IdentityProvider, identity: ProviderIdentity
) -> None:
    """Keep the email the provider named; a failure is logged, since it is only shown."""
    try:
        await flows.accounts.record_provider_email(
            provider.identity_key(identity.subject), identity.email
        )
    except Exception as exc:
        logger.warning(
            "agent_provider_email_unrecorded",
            extra={"event": "agent_provider_email_unrecorded", "reason": type(exc).__name__},
        )


async def create_linked_account(
    flows: LocalAccountFlows, provider: IdentityProvider, subject: str
) -> AccountRecord | None:
    """Create an account linked to the provider account, admitted as the settings say.

    ``None`` when another request linked the provider account first.
    """
    account_id = tokens.new_account_id()
    created = await flows.accounts.create_provider_account(
        account_id=account_id, subject=subject, identity_key=provider.identity_key(subject)
    )
    return await flows.accounts.get_account(account_id) if created else None


#: Why another account keeps the link: the refusal code, and how the person gets it free. They have
#: just signed in at the provider, so the words may say what state their own other account is in.
_LINK_KEPT: dict[ProviderLinkKept, tuple[str, str]] = {
    "in_use": (
        "provider_identity_in_use",
        "Sign in with it, or unlink it there first. If that account has no other way to sign in, "
        "add one before you unlink, or ask an administrator.",
    ),
    "until_deleted": (
        "provider_identity_linked",
        "Sign in with it, or delete that account first and then link again.",
    ),
    "not_accepted": (
        "provider_identity_not_accepted",
        "That account's access was turned down or withdrawn, so it keeps the link. Sign in with it "
        "to apply again, or ask an administrator.",
    ),
    "out_of_use": (
        "provider_identity_out_of_use",
        "That account is closed or suspended. An administrator can restore it, or erase it so "
        "that you can link here.",
    ),
}


async def link(
    flows: LocalAccountFlows,
    provider: IdentityProvider,
    *,
    account_id: str,
    identity: ProviderIdentity,
) -> None:
    """Link the provider account to the signed-in account.

    Raises:
        Refused: A code of :data:`_LINK_KEPT` when another account here is
            linked to it; ``provider_already_linked`` when this account is
            linked to another; ``account_changed`` when it is not active.
    """
    try:
        linked = await flows.accounts.link_provider(
            account_id=account_id,
            subject=identity.subject,
            identity_key=provider.identity_key(identity.subject),
        )
    except ProviderLinkTaken as taken:
        code, way_out = _LINK_KEPT[taken.reason]
        raise Refused(
            "conflict",
            code,
            f"That {provider.name} account is already linked to another account here. {way_out}",
        ) from None
    except IdentifierTaken:
        raise _changed() from None
    if linked:
        await keep_email(flows, provider, identity)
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
        f"This account is already linked to an account at {provider.name}. Unlink it first.",
    )
