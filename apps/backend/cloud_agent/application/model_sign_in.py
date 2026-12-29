"""An owner signs in at the configured model provider and comes back with a key.

``start_sign_in`` issues a single-use state bound to the owner, with a PKCE verifier
only this service holds. ``finish_sign_in`` consumes it, exchanges the provider's
one-time code for an API key and saves the configured models an agent can use as an
ordinary connection. Where the provider makes the account itself
(``SignInProvider.creates_account``), ``create_account`` does all of it on one click.

Everything that can be refused without the key is checked first, so a key the
provider issues is lost only when its own verification or the save fails.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import secrets
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol
from urllib.parse import urlencode, urlsplit

import httpx

from cloud_agent.application.growing_connection import ConnectionDeleted, GrowingConnection
from cloud_agent.application.model_connection_check import (
    CHECKS_PER_HOUR,
    CheckStop,
    guard_base_url,
)
from cloud_agent.application.model_connection_save import CheckLimitReached
from cloud_agent.application.model_connections import (
    model_connection_cipher,
    model_connections_enabled,
    new_connection_id,
)
from cloud_agent.application.model_sign_in_secret import secret_headers
from cloud_agent.application.owner_model_connections import OwnerModelConnections
from cloud_agent.domain.errors import Refused, Unavailable
from cloud_agent.domain.model_connections import (
    MAX_NAME_CHARS,
    ModelConnectionConflict,
    ModelConnectionModelTaken,
    taken_model,
)
from cloud_agent.domain.model_sign_in import (
    CALLBACK_PATH,
    MODEL_SIGN_IN_GROUP,
    ModelAccountClaim,
    SignInProvider,
    configured_provider,
)
from cloud_agent.logging_utils import get_logger
from cloud_agent.outbound.clients import AddressPolicy, outbound_client
from cloud_agent.outbound.http_body import (
    IDENTITY_ENCODING_HEADERS,
    iter_response_bytes,
)
from cloud_agent.outbound.tls import shared_tls_context
from cloud_agent.settings import setting_env, text_setting
from cloud_agent.source_control.source_control import (
    OAuthStateError,
    SourceControlCipher,
    SourceControlError,
    consume_oauth_state,
    issue_oauth_state,
)
from cloud_agent_shared.model_connections import valid_api_key

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterable, Mapping

    from cloud_agent.application.model_connection_check import ReportProgress
    from cloud_agent.ports import ModelConnectionRepository, SourceControlRepository

logger = get_logger(__name__)

#: The ``agent_oauth_states.provider`` of a sign-in, apart from every source-control one.
STATE_PROVIDER = "model-sign-in"
#: The verifier's own encryption domain under the user-credential key.
_VERIFIER_DOMAIN = b"cloud-agent/model-sign-in-verifier/v1"
_EXCHANGE_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
#: One request in all: httpx bounds each wait, not a provider answering a byte at a time.
_REQUEST_SECONDS = 60.0
#: Every answer is one short JSON object.
_MAX_ANSWER_BYTES = 64 * 1024
_MAX_CODE_CHARS = 2048
#: How many sign-ins one owner may start in an hour. A provider that limits failed
#: exchanges per client address counts every owner's against this one address.
STARTS_PER_HOUR = 5
_HOUR_SECONDS = 3600
#: How long one account setup may take: the key request and a save's verification
#: (``SAVE_TIMEOUT_S``) fit within it.
SETUP_SECONDS = 420
#: Longer than :data:`SETUP_SECONDS`, so no second setup is issued a key while the first
#: can still save one.
SETUP_CLAIM_SECONDS = 600


class SignInLimitReached(Refused):
    """The owner started :data:`STARTS_PER_HOUR` sign-ins in the last hour; none was issued."""

    def __init__(self) -> None:
        super().__init__(
            "limited",
            "model_sign_in_rate_limited",
            "You started signing in too many times in the last hour. "
            "Try again later, or add the connection by hand.",
            retry_after_seconds=3600,
        )


class AccountLink(Protocol):
    """The owner's link to the provider, where it also signs people in here."""

    async def held(self) -> str | None:
        """The provider account the owner is linked to, or ``None``."""
        ...

    async def named(self, token: str) -> str | None:
        """The account ``token`` names; ``None`` when it cannot be checked now."""
        ...

    async def make(self, identity_key: str) -> None:
        """Link the account to the owner, unless they have a link or someone else has it."""
        ...


class SignInStorage(Protocol):
    """What a sign-in reads and writes: the flow's state, and the owner's connections."""

    #: Only its OAuth states: the flow's single-use state and verifier.
    source_control: SourceControlRepository
    model_connections: ModelConnectionRepository


def sign_in_provider() -> SignInProvider | None:
    """The provider as the settings configure it now, or ``None`` while one is missing."""
    return configured_provider(
        {setting.key: text_setting(setting.key) for setting in MODEL_SIGN_IN_GROUP.settings}
    )


def _web_base_url() -> str:
    return (setting_env("AGENT_WEB_BASE_URL") or "").strip().rstrip("/")


def connected_to(provider: SignInProvider, rows: Iterable[dict[str, Any]]) -> dict[str, Any] | None:
    """The owner's live connection that already uses the provider's Base URL, if any."""
    for row in rows:
        if row.get("deleted_at") is None and row.get("base_url") == provider.base_url:
            return row
    return None


def sign_in_offer(rows: Iterable[dict[str, Any]]) -> SignInProvider | None:
    """The provider to offer an owner with these live connections, or ``None``."""
    provider = sign_in_provider()
    if provider is None or not model_connections_enabled() or not _web_base_url():
        return None
    return None if connected_to(provider, rows) is not None else provider


def _verifier_cipher() -> SourceControlCipher:
    try:
        return SourceControlCipher(domain=_VERIFIER_DOMAIN)
    except SourceControlError:
        raise _unconfigured() from None


def _unconfigured() -> Unavailable:
    return Unavailable(*OwnerModelConnections.words.unconfigured)


def _ready() -> SignInProvider:
    """The provider, when owners may sign in now; otherwise the refusal."""
    provider = sign_in_provider()
    if provider is None or not _web_base_url():
        raise Refused(
            "not_found",
            "model_sign_in_unavailable",
            "This deployment does not offer signing in at a model provider.",
        )
    OwnerModelConnections.require_enabled()
    OwnerModelConnections.cipher()
    return provider


def _trip_ready() -> SignInProvider:
    """The provider, when owners sign in at its page; refused where it makes the account itself."""
    provider = _ready()
    if provider.creates_account:
        raise Refused(
            "not_found",
            "model_sign_in_unavailable",
            f"Here {provider.name} is set up in one click, without signing in there. "
            "Start again from the Models page.",
        )
    return provider


def _require_unconnected(provider: SignInProvider, rows: Iterable[dict[str, Any]]) -> None:
    row = connected_to(provider, rows)
    if row is not None:
        raise Refused(
            "conflict",
            "model_sign_in_connected",
            f"Your connection {row['name']} already uses {provider.name}. "
            "Edit it to change its key.",
        )


def pkce_pair() -> tuple[str, str]:
    """A PKCE verifier and its S256 challenge."""
    verifier = secrets.token_urlsafe(64)[:128]
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


async def start_sign_in(store: SignInStorage, *, user_id: str) -> str:
    """Issue the owner's state and verifier; answer where to send the browser.

    Raises ``SignInLimitReached`` once the owner started :data:`STARTS_PER_HOUR`
    sign-ins in the last hour, finished or not.
    """
    provider = _trip_ready()
    _require_unconnected(
        provider, await store.model_connections.list_model_connections(user_id=user_id)
    )
    started = await store.source_control.count_recent_oauth_states(
        user_id=user_id, provider=STATE_PROVIDER, seconds=_HOUR_SECONDS
    )
    if started >= STARTS_PER_HOUR:
        raise SignInLimitReached
    verifier, challenge = pkce_pair()
    state = await issue_oauth_state(
        store.source_control,
        user_id=user_id,
        provider=STATE_PROVIDER,
        cipher=_verifier_cipher(),
        code_verifier=verifier,
    )
    callback = f"{_web_base_url()}{CALLBACK_PATH}?{urlencode({'state': state})}"
    query = urlencode(
        {
            "callback_url": callback,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    logger.info("agent_model_sign_in_started", extra={"event": "agent_model_sign_in_started"})
    return f"{provider.authorize_url}?{query}"


def _unique_name(name: str, rows: list[dict[str, Any]]) -> str:
    """``name``, or the first ``name 2``, ``name 3``… no live connection of the owner has."""
    taken = {str(row["name"]).lower() for row in rows}
    if name.lower() not in taken:
        return name
    for number in range(2, 100):
        suffix = f" {number}"
        candidate = f"{name[: MAX_NAME_CHARS - len(suffix)]}{suffix}"
        if candidate.lower() not in taken:
            return candidate
    raise Refused(
        "conflict",
        "model_connection_name_taken",
        f"You already have connections named {name}. Rename one and try again.",
    )


def _free_models(provider: SignInProvider, rows: list[dict[str, Any]]) -> list[str]:
    """The configured models no other connection of the owner lists, or the refusal."""
    models = [model for model in provider.models if taken_model([model], rows) is None]
    if not models:
        raise Refused(
            "conflict",
            "model_sign_in_models_taken",
            f"Every model {provider.name} would add is already on another of your "
            "connections. Nothing was saved.",
        )
    return models


@dataclass(frozen=True)
class SignInSaved:
    """The connection a sign-in saved, and the configured models it left off."""

    row: dict[str, Any]
    skipped: list[str]


async def _reserve(
    store: SignInStorage, provider: SignInProvider, *, user_id: str
) -> tuple[str, list[str]]:
    """The new connection's name and models, with their hourly checks reserved, or refuse."""
    rows = await store.model_connections.list_model_connections(user_id=user_id)
    _require_unconnected(provider, rows)
    name = _unique_name(provider.name, rows)
    models = _free_models(provider, rows)
    if not await store.model_connections.reserve_model_connection_checks(
        user_id=user_id, count=len(models), limit=CHECKS_PER_HOUR, seconds=_HOUR_SECONDS
    ):
        raise CheckLimitReached
    return name, models


async def finish_sign_in(
    store: SignInStorage,
    *,
    user_id: str,
    code: str,
    state: str,
    report: ReportProgress | None = None,
) -> SignInSaved:
    """Consume the owner's state, exchange the code and save the verified connection.

    Raises ``Refused`` or ``Unavailable``; ``CheckLimitReached``,
    ``VerificationTimedOut`` and ``VerificationRefused`` as a save does, which
    the route answers the same way. ``report`` is told each step from the key request on.
    """
    provider = _trip_ready()
    try:
        verifier = await consume_oauth_state(
            store.source_control,
            state=state,
            user_id=user_id,
            provider=STATE_PROVIDER,
            cipher=_verifier_cipher(),
        )
    except OAuthStateError:
        verifier = None
    except SourceControlError:
        raise _unconfigured() from None
    if not verifier:
        raise Refused(
            "invalid",
            "model_sign_in_expired",
            "This sign-in expired or was already used. Start again from the Models page.",
        )
    if not code or len(code) > _MAX_CODE_CHARS:
        raise Refused(
            "invalid",
            "model_sign_in_refused",
            f"{provider.name} did not return a usable code. Start again.",
        )
    name, models = await _reserve(store, provider, user_id=user_id)
    _tell_key_stage(report)
    key = await exchange_code(provider, code=code, verifier=verifier)
    return await _save_verified(
        store, provider, user_id=user_id, name=name, models=models, key=key, report=report
    )


def _tell_key_stage(report: ReportProgress | None) -> None:
    """Report that the provider is being asked for the key."""
    if report is not None:
        report({"stage": "key"})


async def _save_verified(
    store: SignInStorage,
    provider: SignInProvider,
    *,
    user_id: str,
    name: str,
    models: list[str],
    key: str,
    report: ReportProgress | None,
    connection_id: str | None = None,
) -> SignInSaved:
    """Verify the configured models with the provider's new key and save the usable ones.

    The connection is there from the first of them on (``GrowingConnection``).
    """
    started = time.monotonic()
    connection = GrowingConnection(
        store.model_connections,
        user_id=user_id,
        values={
            "id": connection_id or new_connection_id(),
            "name": name,
            "base_url": provider.base_url,
            "api_key_ciphertext": model_connection_cipher().encrypt(key),
        },
        models=models,
        report=report,
    )
    try:
        row = await connection.fill(base_url=provider.base_url, api_key=key)
    except ModelConnectionConflict:
        raise Refused(
            "conflict",
            "model_connection_name_taken",
            f"You already have a connection named {name}. Nothing was saved; try again.",
        ) from None
    except ModelConnectionModelTaken as taken:
        raise Refused(
            "conflict",
            "model_connection_model_taken",
            f"{taken.model} is already on your connection {taken.name}. "
            "Nothing was saved; try again.",
        ) from None
    except ConnectionDeleted:
        raise Refused(
            "conflict",
            "model_sign_in_connection_deleted",
            f"The {provider.name} connection was deleted while its models were being set up.",
        ) from None
    logger.info(
        "agent_model_sign_in_saved",
        extra={
            "event": "agent_model_sign_in_saved",
            "models": len(row["models"]),
            "first_model_ms": connection.first_saved_ms(started),
            "all_models_ms": round((time.monotonic() - started) * 1000),
        },
    )
    return SignInSaved(row, [model for model in provider.models if model not in row["models"]])


class NoAnswer(Exception):
    """The provider could not be dialled safely, did not answer, or answered too much.

    ``reason`` is ``unreachable`` for an outage, ``too_large``, or what refused the address.
    """

    def __init__(self, reason: str = "unreachable") -> None:
        """Keep the reason."""
        super().__init__(reason)
        self.reason = reason


async def bounded_request(
    method: str,
    url: str,
    *,
    body: Mapping[str, Any] | None = None,
    headers: Mapping[str, str] | None = None,
    resolve: Callable[[str, int], Awaitable[Iterable[str]]] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[int, Any]:
    """One request to a sign-in provider: its status and JSON answer, ``None`` if not JSON.

    Dialled to the address the egress policy checked, with no redirect followed, and
    bounded in time and size.
    """
    try:
        async with asyncio.timeout(_REQUEST_SECONDS):
            await guard_base_url(url, resolve=resolve)
            async with (
                outbound_client(
                    AddressPolicy.USER_NAMED,
                    transport=transport,
                    verify=shared_tls_context(),
                    trust_env=False,
                    timeout=_EXCHANGE_TIMEOUT,
                    headers={**IDENTITY_ENCODING_HEADERS, **(headers or {})},
                ) as client,
                client.stream(method, url, json=body) as response,
            ):
                status = response.status_code
                chunks: list[bytes] = []
                total = 0
                async for chunk in iter_response_bytes(response):
                    total += len(chunk)
                    if total > _MAX_ANSWER_BYTES:
                        raise NoAnswer("too_large")
                    chunks.append(chunk)
    except CheckStop as stop:
        raise NoAnswer(stop.category) from None
    except (httpx.HTTPError, OSError):
        raise NoAnswer from None
    try:
        return status, json.loads(b"".join(chunks))
    except ValueError:
        return status, None


def _answered_key(answer: Any) -> str | None:
    """The API key an answer carries as ``key``, or ``None`` when it carries no usable one."""
    key = answer.get("key") if isinstance(answer, dict) else None
    if not isinstance(key, str) or not valid_api_key(key.strip()):
        return None
    return key.strip()


async def exchange_code(
    provider: SignInProvider,
    *,
    code: str,
    verifier: str,
    resolve: Callable[[str, int], Awaitable[Iterable[str]]] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> str:
    """The API key the provider issues for this code and verifier, or the refusal.

    A 4xx is the provider declining this code (``Refused``); anything else that does not
    carry a key is an outage (``Unavailable``).
    """
    unavailable = Unavailable(
        "model_sign_in_unavailable_upstream",
        f"{provider.name} could not be reached to issue the key. Try again later.",
    )
    body = {"code": code, "code_verifier": verifier, "code_challenge_method": "S256"}
    try:
        status, answer = await bounded_request(
            "POST", provider.key_url, body=body, resolve=resolve, transport=transport
        )
    except NoAnswer:
        raise unavailable from None
    if 400 <= status < 500 and status not in (408, 429):
        logger.info(
            "agent_model_sign_in_refused",
            extra={"event": "agent_model_sign_in_refused", "http_status": status},
        )
        raise Refused(
            "invalid",
            "model_sign_in_refused",
            f"{provider.name} did not accept this sign-in, so no key was issued. Start again.",
        )
    key = _answered_key(answer) if status == 200 else None
    if key is None:
        logger.warning(
            "agent_model_sign_in_exchange_failed",
            extra={"event": "agent_model_sign_in_exchange_failed", "http_status": status},
        )
        raise unavailable
    return key


def _account_unavailable(provider: SignInProvider) -> Unavailable:
    return Unavailable(
        "model_sign_in_unavailable_upstream",
        f"{provider.name} could not set up your account just now. Nothing was saved; "
        "try again later.",
    )


@dataclass(frozen=True)
class IssuedKey:
    """A key on the owner's account at the provider, and the token that names the account."""

    key: str
    identity_token: str | None


async def ask_account(
    provider: SignInProvider,
    action: str = "",
    *,
    handle: str,
    fields: Mapping[str, Any] | None = None,
    resolve: Callable[[str, int], Awaitable[Iterable[str]]] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[int, Any]:
    """One request about the owner's account to the account URL, or to ``action`` under it.

    The application secret goes only there, on the Base URL's origin.
    """
    url = f"{provider.account_url}/{action}" if action else provider.account_url
    headers = secret_headers(url)
    if not headers:
        raise _account_unavailable(provider)
    body = {
        "application": (urlsplit(_web_base_url()).hostname or "").lower(),
        "handle": handle,
        **(fields or {}),
    }
    try:
        return await bounded_request(
            "POST", url, body=body, headers=headers, resolve=resolve, transport=transport
        )
    except NoAnswer:
        raise _account_unavailable(provider) from None


async def request_account_key(
    provider: SignInProvider,
    *,
    handle: str,
    unlinked: bool = False,
    resolve: Callable[[str, int], Awaitable[Iterable[str]]] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> IssuedKey:
    """A key on the owner's account at the provider, which makes it the first time.

    With ``unlinked`` the owner has no linked account, so the provider forgets one linked
    earlier and answers for the account it made. A refusal here is the deployment's
    configuration or the provider's limit, never something the owner can change, so any
    answer without a key is ``Unavailable``.
    """
    status, answer = await ask_account(
        provider,
        handle=handle,
        fields={"unlink": True} if unlinked else None,
        resolve=resolve,
        transport=transport,
    )
    key = _answered_key(answer) if status in (200, 201) else None
    if key is None:
        logger.warning(
            "agent_model_account_failed",
            extra={"event": "agent_model_account_failed", "http_status": status},
        )
        raise _account_unavailable(provider)
    token = answer.get("identity_token")
    return IssuedKey(key, token if isinstance(token, str) and token else None)


def permission_needed(provider: SignInProvider) -> Refused:
    """An owner's linked account serves their models only once they allowed it."""
    return Refused(
        "conflict",
        "model_account_permission_needed",
        f"Your linked {provider.name} account has not been allowed to serve your models here. "
        "Allow it under Settings → Account, then set up your models again.",
    )


async def _links_accounts(provider: SignInProvider, handle: str) -> bool:
    """Whether the provider can put an owner's models on an account they linked.

    One that cannot has no such address. One that can refuses the empty token.
    """
    status, _ = await ask_account(provider, "link", handle=handle, fields={"identity_token": ""})
    return status not in (404, 405)


async def _account_key(
    store: SignInStorage,
    provider: SignInProvider,
    claim: ModelAccountClaim,
    link: AccountLink | None,
    *,
    user_id: str,
    connection_id: str,
) -> str:
    """The claim's key, once the account it is on is the owner's linked one or becomes it."""
    held = await link.held() if link is not None else None
    if held is not None and claim.identity_key != held:
        if await _links_accounts(provider, claim.handle):
            raise permission_needed(provider)
        link = held = None
    issued = await request_account_key(
        provider, handle=claim.handle, unlinked=link is not None and held is None
    )
    named = held
    if link is not None and issued.identity_token:
        named = await link.named(issued.identity_token)
        if held is not None and named is None:
            # The recorded account stays: only a checked token says it is another.
            raise _account_unavailable(provider)
    # Before the link, so that a link made here is never one whose account is not known.
    await store.model_connections.record_model_account(
        user_id=user_id, until=claim.until, identity_key=named, connection_id=connection_id
    )
    if link is not None:
        if named is not None:
            await link.make(named)
        # Read again: the owner may have linked an account meanwhile, or the linked one may be
        # gone at the provider, which then answered for another.
        held = await link.held()
        if held is not None and held != named:
            raise permission_needed(provider)
    return issued.key


async def create_account(
    store: SignInStorage,
    *,
    user_id: str,
    report: ReportProgress | None = None,
    link: AccountLink | None = None,
) -> SignInSaved:
    """Have the provider make the owner's account there, and save the verified connection.

    With ``link``, the provider also signs people in here: the account it makes becomes the
    owner's linked one, and an owner already linked to another is set up on that one, once
    they allowed it (``application.model_account_link``).

    The owner's setup claim comes first, so that two setups at once cannot each be issued
    a key: the provider keeps one per account, and the later would revoke the earlier. The
    provider is sent a random handle made on the first setup, never an email or an account
    id. Raises as :func:`finish_sign_in` does.
    """
    provider = _ready()
    if not provider.creates_account:
        raise Refused(
            "not_found",
            "model_sign_in_unavailable",
            f"Here you sign in at {provider.name} for a key. Start again from the Models page.",
        )
    claim = await store.model_connections.claim_model_account(
        user_id=user_id, handle=secrets.token_urlsafe(32), seconds=SETUP_CLAIM_SECONDS
    )
    if claim is None:
        raise Refused(
            "conflict",
            "model_sign_in_in_progress",
            "Your models are already being set up. Refresh the page in a minute.",
        )
    try:
        async with asyncio.timeout(SETUP_SECONDS):
            name, models = await _reserve(store, provider, user_id=user_id)
            _tell_key_stage(report)
            connection_id = new_connection_id()
            key = await _account_key(
                store, provider, claim, link, user_id=user_id, connection_id=connection_id
            )
            logger.info("agent_model_account_issued", extra={"event": "agent_model_account_issued"})
            return await _save_verified(
                store,
                provider,
                user_id=user_id,
                name=name,
                models=models,
                key=key,
                report=report,
                connection_id=connection_id,
            )
    except TimeoutError:
        raise _account_unavailable(provider) from None
    finally:
        await store.model_connections.release_model_account(user_id=user_id, until=claim.until)
