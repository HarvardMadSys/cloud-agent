"""An owner signs in at the configured model provider and comes back with a key.

``start_sign_in`` issues a single-use state bound to the owner, with a PKCE
verifier only this service holds (encrypted in ``agent_oauth_states``, ten
minutes), and answers the provider's authorization page with the callback and
the S256 challenge. The provider signs the owner up or in, asks them to approve
a key, and sends the browser back to the web app's callback page with a
one-time code beside the state. ``finish_sign_in`` consumes that state for the
same owner, exchanges the code and the verifier at the provider's key URL for
an API key on the owner's provider account, verifies the configured models
with it and saves the ones an agent can use as a new connection of the owner's
own. From then on it is an ordinary connection: the key is write-only, and the
claim, residency and invalidation paths are the ones every connection takes.

Everything that can be refused without the key is checked before the code is
exchanged: the state, the feature switch, the owner's existing connections, the
models still free to list and the owner's hourly checks, which are reserved
first. A key the provider issues is therefore lost only when its own
verification or the save fails, and the refusal says so.

The key exchange is the only call to the provider's account side, made from
the control plane, to the address the egress policy checked, without
redirects, and bounded in time and size. Nothing here runs during a turn.

Where the provider makes the account itself (``SignInProvider.creates_account``),
``create_account`` does all of it on the owner's one click: the same checks and
reservation, then one call to the provider's account URL with the application
secret, this deployment's host and the owner's random handle, answered with a
key on the account that handle stands for, which is verified and saved the
same way. The trip's routes refuse there, and ``create_account`` refuses where
the trip is what is configured.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import secrets
from typing import TYPE_CHECKING, Any, Protocol
from urllib.parse import urlencode, urlsplit

import httpx

from cloud_agent.application.model_connection_check import (
    CHECKS_PER_HOUR,
    CheckStop,
    guard_base_url,
)
from cloud_agent.application.model_connection_save import CheckLimitReached, verify_endpoint
from cloud_agent.application.model_connection_status import verification_status
from cloud_agent.application.model_connections import (
    model_connection_cipher,
    model_connections_enabled,
    new_connection_id,
)
from cloud_agent.application.model_sign_in_secret import secret_headers
from cloud_agent.crypto.credential_cipher import CredentialCipherError
from cloud_agent.domain.errors import Refused, Unavailable
from cloud_agent.domain.model_connections import (
    MAX_NAME_CHARS,
    ModelConnectionConflict,
    taken_model,
)
from cloud_agent.domain.model_sign_in import (
    CALLBACK_PATH,
    MODEL_SIGN_IN_SETTINGS,
    SignInProvider,
    configured_provider,
)
from cloud_agent.logging_utils import get_logger
from cloud_agent.mcp.http_body import IDENTITY_ENCODING_HEADERS, iter_response_bytes
from cloud_agent.mcp.transports import pinned_transport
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

    from cloud_agent.ports import ModelConnectionRepository, SourceControlRepository

logger = get_logger(__name__)

#: The ``agent_oauth_states.provider`` of a sign-in, apart from every source-control one.
STATE_PROVIDER = "model-sign-in"
#: The verifier's own encryption domain under the user-credential key.
_VERIFIER_DOMAIN = b"cloud-agent/model-sign-in-verifier/v1"
_EXCHANGE_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
#: How long one request to the provider may take in all, its answer read.
#: httpx bounds each wait, not the whole: without this, a provider answering a
#: byte at a time could hold the request open as long as it liked.
_REQUEST_SECONDS = 60.0
#: A key exchange answers one short JSON object.
_MAX_EXCHANGE_BYTES = 64 * 1024
_MAX_CODE_CHARS = 2048
#: How many sign-ins one owner may start in an hour. Every one that comes back
#: makes this service exchange a code, and a provider that limits failed
#: exchanges per client address counts all of them against this one address:
#: without a cap per owner, one account sending back made-up codes could spend
#: that allowance for every owner. One or two is what a real sign-in takes.
STARTS_PER_HOUR = 5
_HOUR_SECONDS = 3600
#: How long one setup at a provider that makes accounts may take in all: the
#: key request (:data:`_REQUEST_SECONDS`) and a save's verification
#: (``SAVE_TIMEOUT_S``) fit within it, with room for the database.
SETUP_SECONDS = 420
#: How long a setup holds the owner's claim at most. Longer than
#: :data:`SETUP_SECONDS`, so that a setup always ends while it holds its claim
#: and no second one is issued a key while the first can still save one. A
#: setup gives the claim back when done; this bounds only a process that
#: stopped in the middle.
SETUP_CLAIM_SECONDS = 600


class SignInLimitReached(Exception):
    """The owner started :data:`STARTS_PER_HOUR` sign-ins in the last hour; none was issued."""


class SignInStorage(Protocol):
    """What a sign-in reads and writes: the flow's state, and the owner's connections."""

    #: Only its OAuth states: the flow's single-use state and verifier.
    source_control: SourceControlRepository
    model_connections: ModelConnectionRepository


def sign_in_provider() -> SignInProvider | None:
    """The provider as the settings configure it now, or ``None`` while one is missing."""
    return configured_provider(
        {setting.key: text_setting(setting.key) for setting in MODEL_SIGN_IN_SETTINGS}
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
    """The provider to offer an owner with these live connections, or ``None``.

    Offered while the feature is configured and on, the web app's address is
    known (the callback lives there), and the owner has no connection that
    already uses the provider's Base URL.
    """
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
    return Unavailable(
        "model_connections_unconfigured",
        "Model connections need the deployment's credential encryption key.",
    )


def _ready() -> SignInProvider:
    """The provider, when owners may sign in now; otherwise the refusal."""
    provider = sign_in_provider()
    if provider is None or not _web_base_url():
        raise Refused(
            "not_found",
            "model_sign_in_unavailable",
            "This deployment does not offer signing in at a model provider.",
        )
    if not model_connections_enabled():
        raise Refused(
            "forbidden",
            "model_connections_disabled",
            "This deployment has not turned on model connections.",
        )
    try:
        model_connection_cipher()
    except CredentialCipherError:
        raise _unconfigured() from None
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


def _already_connected(provider: SignInProvider, row: dict[str, Any]) -> Refused:
    return Refused(
        "conflict",
        "model_sign_in_connected",
        f"Your connection {row['name']} already uses {provider.name}. Edit it to change its key.",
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
    rows = await store.model_connections.list_model_connections(user_id=user_id)
    existing = connected_to(provider, rows)
    if existing is not None:
        raise _already_connected(provider, existing)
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


class SignInSaved:
    """The connection a sign-in saved, and the configured models it left off."""

    def __init__(self, row: dict[str, Any], skipped: list[str]) -> None:
        """Keep the saved row and the models that were not added to it."""
        self.row = row
        self.skipped = skipped


async def finish_sign_in(
    store: SignInStorage,
    *,
    user_id: str,
    code: str,
    state: str,
    resolve: Callable[[str, int], Awaitable[Iterable[str]]] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> SignInSaved:
    """Consume the owner's state, exchange the code and save the verified connection.

    Raises ``Refused`` or ``Unavailable``; ``CheckLimitReached``,
    ``VerificationTimedOut`` and ``VerificationRefused`` as a save does, which
    the route answers the same way.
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
    rows = await store.model_connections.list_model_connections(user_id=user_id)
    existing = connected_to(provider, rows)
    if existing is not None:
        raise _already_connected(provider, existing)
    name = _unique_name(provider.name, rows)
    models = _free_models(provider, rows)
    if not await store.model_connections.reserve_model_connection_checks(
        user_id=user_id, count=len(models), limit=CHECKS_PER_HOUR, seconds=3600
    ):
        raise CheckLimitReached
    key = await exchange_code(
        provider, code=code, verifier=verifier, resolve=resolve, transport=transport
    )
    return await _save_verified(store, provider, user_id=user_id, name=name, models=models, key=key)


async def _save_verified(
    store: SignInStorage,
    provider: SignInProvider,
    *,
    user_id: str,
    name: str,
    models: list[str],
    key: str,
) -> SignInSaved:
    """Verify the configured models with the provider's new key and save the usable ones."""
    results = await verify_endpoint(
        base_url=provider.base_url, api_key=key, models=models, every=False
    )
    usable = [model for model in models if verification_status(model, results[model])["runtimes"]]
    try:
        row = await store.model_connections.create_model_connection(
            user_id=user_id,
            values={
                "id": new_connection_id(),
                "name": name,
                "base_url": provider.base_url,
                "models": usable,
                "api_key_ciphertext": model_connection_cipher().encrypt(key),
                "model_checks": {model: results[model] for model in usable},
            },
        )
    except ModelConnectionConflict:
        raise Refused(
            "conflict",
            "model_connection_name_taken",
            f"You already have a connection named {name}. Nothing was saved; try again.",
        ) from None
    logger.info(
        "agent_model_sign_in_saved",
        extra={"event": "agent_model_sign_in_saved", "models": len(usable)},
    )
    return SignInSaved(row, [model for model in provider.models if model not in usable])


def _exchange_refused(provider: SignInProvider) -> Refused:
    return Refused(
        "invalid",
        "model_sign_in_refused",
        f"{provider.name} did not accept this sign-in, so no key was issued. Start again.",
    )


def _exchange_unavailable(provider: SignInProvider) -> Unavailable:
    return Unavailable(
        "model_sign_in_unavailable_upstream",
        f"{provider.name} could not be reached to issue the key. Try again later.",
    )


class _NoAnswer(Exception):
    """The provider could not be dialled safely, did not answer, or answered too much."""


async def _post(
    url: str,
    body: dict[str, str],
    *,
    headers: Mapping[str, str],
    resolve: Callable[[str, int], Awaitable[Iterable[str]]] | None,
    transport: httpx.AsyncBaseTransport | None,
) -> tuple[int, Any]:
    """One JSON POST to the provider's account side: its status and decoded answer.

    Dialled to the address the egress policy checked, with no redirect followed,
    over within :data:`_REQUEST_SECONDS` in all and with the answer read up to
    a bound. An answer that is not JSON decodes to ``None``.
    """
    try:
        async with asyncio.timeout(_REQUEST_SECONDS):
            await guard_base_url(url, resolve=resolve)
            async with (
                httpx.AsyncClient(
                    transport=transport or pinned_transport(),
                    follow_redirects=False,
                    trust_env=False,
                    timeout=_EXCHANGE_TIMEOUT,
                    headers={**IDENTITY_ENCODING_HEADERS, **headers},
                ) as client,
                client.stream("POST", url, json=body) as response,
            ):
                status = response.status_code
                chunks: list[bytes] = []
                total = 0
                async for chunk in iter_response_bytes(response):
                    total += len(chunk)
                    if total > _MAX_EXCHANGE_BYTES:
                        raise _NoAnswer
                    chunks.append(chunk)
    # The whole request outlasting _REQUEST_SECONDS raises TimeoutError, an OSError.
    except (CheckStop, httpx.HTTPError, OSError):
        raise _NoAnswer from None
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

    One JSON POST to the key URL (:func:`_post`). A 4xx is the provider
    declining this code (``Refused``); anything else that does not carry a key
    is an outage (``Unavailable``).
    """
    body = {"code": code, "code_verifier": verifier, "code_challenge_method": "S256"}
    try:
        status, answer = await _post(
            provider.key_url, body, headers={}, resolve=resolve, transport=transport
        )
    except _NoAnswer:
        raise _exchange_unavailable(provider) from None
    if 400 <= status < 500 and status not in (408, 429):
        logger.info(
            "agent_model_sign_in_refused",
            extra={"event": "agent_model_sign_in_refused", "http_status": status},
        )
        raise _exchange_refused(provider)
    key = _answered_key(answer) if status == 200 else None
    if key is None:
        logger.warning(
            "agent_model_sign_in_exchange_failed",
            extra={"event": "agent_model_sign_in_exchange_failed", "http_status": status},
        )
        raise _exchange_unavailable(provider)
    return key


def _application() -> str:
    """This deployment's name at the provider: its web app's host, as a callback would name it."""
    return (urlsplit(_web_base_url()).hostname or "").lower()


def _account_unavailable(provider: SignInProvider) -> Unavailable:
    return Unavailable(
        "model_sign_in_unavailable_upstream",
        f"{provider.name} could not set up your account just now. Nothing was saved; "
        "try again later.",
    )


async def request_account_key(
    provider: SignInProvider,
    *,
    handle: str,
    resolve: Callable[[str, int], Awaitable[Iterable[str]]] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> str:
    """A key on the owner's account at the provider, which makes it the first time.

    One JSON POST of this deployment's host and the owner's handle to the
    account URL (:func:`_post`), with the application secret, which is what
    lets the provider trust the request; the URL is on the Base URL's origin,
    the only place the secret goes. Any answer without a key is ``Unavailable``:
    a refusal here is the deployment's configuration or the provider's limit,
    never something the owner can change.
    """
    headers = secret_headers(provider.account_url)
    if not headers:
        raise _account_unavailable(provider)
    body = {"application": _application(), "handle": handle}
    try:
        status, answer = await _post(
            provider.account_url, body, headers=headers, resolve=resolve, transport=transport
        )
    except _NoAnswer:
        raise _account_unavailable(provider) from None
    key = _answered_key(answer) if status in (200, 201) else None
    if key is None:
        logger.warning(
            "agent_model_account_failed",
            extra={"event": "agent_model_account_failed", "http_status": status},
        )
        raise _account_unavailable(provider)
    return key


def new_account_handle() -> str:
    """A handle for an owner at a provider that makes accounts: random, made for this alone."""
    return secrets.token_urlsafe(32)


def _setup_running() -> Refused:
    return Refused(
        "conflict",
        "model_sign_in_in_progress",
        "Your models are already being set up. Refresh the page in a minute.",
    )


async def create_account(
    store: SignInStorage,
    *,
    user_id: str,
    resolve: Callable[[str, int], Awaitable[Iterable[str]]] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> SignInSaved:
    """Have the provider make the owner's account there, and save the verified connection.

    The owner's click is the action a save verifies on (AGENTS.md § 7). The
    owner's setup claim comes first (:data:`SETUP_CLAIM_SECONDS`), so that two
    setups at once cannot each be issued a key; the provider keeps one key per
    account, and the later key would revoke the one the earlier setup saves.
    Then, as in :func:`finish_sign_in`, everything that can be refused without
    a key: the owner's connections, the models still free and the hourly
    checks, which are reserved. The provider is sent this deployment's host,
    the secret and the owner's handle, made on the first setup and the same
    after, so that it comes back to the account it made; never an email or an
    account id. The setup ends within :data:`SETUP_SECONDS`, before its claim
    does, and gives back only its own claim. Raises as :func:`finish_sign_in` does.
    """
    provider = _ready()
    if not provider.creates_account:
        raise Refused(
            "not_found",
            "model_sign_in_unavailable",
            f"Here you sign in at {provider.name} for a key. Start again from the Models page.",
        )
    claim = await store.model_connections.claim_model_account(
        user_id=user_id, handle=new_account_handle(), seconds=SETUP_CLAIM_SECONDS
    )
    if claim is None:
        raise _setup_running()
    try:
        async with asyncio.timeout(SETUP_SECONDS):
            rows = await store.model_connections.list_model_connections(user_id=user_id)
            existing = connected_to(provider, rows)
            if existing is not None:
                raise _already_connected(provider, existing)
            name = _unique_name(provider.name, rows)
            models = _free_models(provider, rows)
            if not await store.model_connections.reserve_model_connection_checks(
                user_id=user_id, count=len(models), limit=CHECKS_PER_HOUR, seconds=3600
            ):
                raise CheckLimitReached
            key = await request_account_key(
                provider, handle=claim.handle, resolve=resolve, transport=transport
            )
            logger.info("agent_model_account_issued", extra={"event": "agent_model_account_issued"})
            return await _save_verified(
                store, provider, user_id=user_id, name=name, models=models, key=key
            )
    except TimeoutError:
        raise _account_unavailable(provider) from None
    finally:
        await store.model_connections.release_model_account(user_id=user_id, until=claim.until)


__all__ = [
    "SETUP_CLAIM_SECONDS",
    "SETUP_SECONDS",
    "STARTS_PER_HOUR",
    "STATE_PROVIDER",
    "SignInLimitReached",
    "SignInSaved",
    "SignInStorage",
    "connected_to",
    "create_account",
    "exchange_code",
    "finish_sign_in",
    "new_account_handle",
    "pkce_pair",
    "request_account_key",
    "sign_in_offer",
    "sign_in_provider",
    "start_sign_in",
]
