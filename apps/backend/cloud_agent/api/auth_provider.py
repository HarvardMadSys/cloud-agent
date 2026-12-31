"""Signing in with the deployment's identity provider: ``/v1/auth/provider/*``.

``/start`` and ``/link`` answer the provider's authorization page; ``/finish`` takes the
code and state it sent back to the web app. A state is bound to the browser that started
it by an ``HttpOnly`` cookie, so nobody can finish a sign-in in someone else's browser.
The code, the state and the token are never answered or logged.
"""

from __future__ import annotations

import secrets
from typing import TYPE_CHECKING, Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response

from cloud_agent.accounts.config import session_cookie_is_secure, signup_flag_enabled
from cloud_agent.api._local_auth import (
    LocalAuthRoute,
    address_windows,
    enforce_rate_limits,
    local_flows,
    require_json,
    required_storage,
)
from cloud_agent.api._local_browser import complete_sign_in, joinable_browser, prepare_sign_in
from cloud_agent.api.auth import (
    FAILURE_REASONS,
    FIFTEEN_MIN,
    record_sign_in,
    require_terms,
    signed_in_response,
    signup_rules,
)
from cloud_agent.api.auth_account import count_owner_proof, require_owner
from cloud_agent.api.auth_phone import phone_flows
from cloud_agent.api.deps import (
    app_storage,
    get_client_ip,
    get_owner_directory,
    local_session_owner,
    require_store,
)
from cloud_agent.api.errors import typed_error
from cloud_agent.application.accounts import account_security, sign_in_provider as provider_flow
from cloud_agent.application.accounts.model_account_link import (
    KEY_SCOPE,
    models_of,
    open_account,
    shared_provider,
    use_linked_account,
)
from cloud_agent.domain.errors import Refused
from cloud_agent.schemas.accounts import (
    ProviderAccountResponse,
    ProviderFinishRequest,
    ProviderLinkRequest,
    ProviderRedirectResponse,
    ProviderStartRequest,
)
from cloud_agent.schemas.session import ProviderFinishResponse

if TYPE_CHECKING:
    from cloud_agent.application.accounts.accounts import LocalAccountFlows, SignedIn
    from cloud_agent.application.accounts.model_account_link import Models
    from cloud_agent.application.accounts.sign_in_provider import ProviderIdentity
    from cloud_agent.domain.account_records import SessionOwner
    from cloud_agent.domain.accounts import AccountRecord
    from cloud_agent.domain.sign_in_provider import IdentityProvider
    from cloud_agent.storage.assembly import Storage

router = APIRouter(prefix="/v1/auth/provider", tags=["auth"], route_class=LocalAuthRoute)

#: The cookie that binds a sign-in's state to the browser that started it.
FLOW_COOKIE = "__Host-cloud_agent_provider_flow"
#: Its name where cookies are not ``Secure`` (local development).
FLOW_COOKIE_INSECURE = "cloud_agent_provider_flow"
#: As long as the state it binds lives.
_FLOW_COOKIE_TTL_S = 600
_FLOW_COOKIE_MAX_CHARS = 128
#: Sign-ins started, and returns finished, per address in fifteen minutes.
STARTS_PER_WINDOW = 20
FINISHES_PER_WINDOW = 20
_LOCAL_WRITE = [Depends(require_json)]


def _flow_cookie_name() -> str:
    return FLOW_COOKIE if session_cookie_is_secure() else FLOW_COOKIE_INSECURE


def _flow_cookie(request: Request) -> str | None:
    value = request.cookies.get(_flow_cookie_name())
    return value if value and len(value) <= _FLOW_COOKIE_MAX_CHARS else None


def _set_flow_cookie(response: Response, value: str) -> None:
    response.set_cookie(
        _flow_cookie_name(),
        value,
        max_age=_FLOW_COOKIE_TTL_S,
        httponly=True,
        samesite="lax",
        secure=session_cookie_is_secure(),
        path="/",
    )


def _storage(request: Request) -> Storage:
    return require_store(app_storage(request))


@router.post("/start", response_model=ProviderRedirectResponse, dependencies=_LOCAL_WRITE)
async def start_provider_sign_in(
    body: ProviderStartRequest, request: Request, response: Response
) -> ProviderRedirectResponse:
    """Start signing in with the provider in this browser; nothing is made until it returns.

    Every sign-in this browser starts shares its cookie, so two tabs can each finish theirs.
    """
    provider, callback = provider_flow.ready_provider()
    require_terms(body.accepted_tos)
    await enforce_rate_limits(
        request, address_windows(request, ("provider_start_ip", FIFTEEN_MIN, STARTS_PER_WINDOW))
    )
    value = _flow_cookie(request) or secrets.token_urlsafe(32)
    url = await provider_flow.begin(
        _storage(request),
        provider,
        callback=callback,
        flow="sign_in",
        binding=provider_flow.browser_binding(value),
    )
    _set_flow_cookie(response, value)
    return ProviderRedirectResponse(authorization_url=url)


@router.post(
    "/link",
    response_model=ProviderRedirectResponse,
    dependencies=_LOCAL_WRITE,
    responses={429: {"description": "The owner started too many links in the last hour."}},
)
async def start_provider_link(
    body: ProviderLinkRequest, request: Request, background: BackgroundTasks
) -> ProviderRedirectResponse:
    """Start linking the provider to the signed-in account, once its owner confirmed it."""
    provider, callback = provider_flow.ready_provider()
    owner = await require_owner(request)
    if owner.account.provider_key is not None and await _models(request, owner) != "needed":
        raise provider_flow.already_linked(provider)
    await _confirm_link(body, request, background, owner)
    store = _storage(request)
    if await provider_flow.links_started(store, owner.account.id) >= provider_flow.LINKS_PER_HOUR:
        raise typed_error(
            429,
            "provider_link_rate_limited",
            "You started linking too many times in the last hour. Try again later.",
            **{"Retry-After": "3600"},
        )
    url = await provider_flow.begin(
        store,
        provider,
        callback=callback,
        flow="link",
        binding=owner.account.id,
        scope=KEY_SCOPE if shared_provider() is not None else None,
    )
    return ProviderRedirectResponse(authorization_url=url)


async def _models(request: Request, owner: SessionOwner) -> Models:
    return await models_of(
        _storage(request),
        user_id=owner.account.id,
        held=owner.account.provider_key,
    )


async def _confirm_link(
    body: ProviderLinkRequest, request: Request, background: BackgroundTasks, owner: SessionOwner
) -> None:
    """Confirm the owner of the account, for a change to how it can be signed in to."""
    await count_owner_proof(request, owner)
    phone = phone_flows(request, background)
    await account_security.confirm_owner(
        phone.account_flows,
        phone,
        owner.account,
        password=body.password,
        phone_code=body.phone_code,
        purpose="link_provider",
        session_started_at=owner.session_started_at,
    )


@router.get("/account", response_model=ProviderAccountResponse)
async def provider_account(request: Request) -> ProviderAccountResponse:
    """What the signed-in account's linked provider account is for."""
    return ProviderAccountResponse(models=await _models(request, await require_owner(request)))


@router.post("/open", response_model=ProviderRedirectResponse, dependencies=_LOCAL_WRITE)
async def open_provider_account(
    body: ProviderLinkRequest, request: Request, background: BackgroundTasks
) -> ProviderRedirectResponse:
    """Answer where the owner opens their account at the provider, once they confirmed it.

    Whoever opens an account a setup made can sign in with it here, so the proof is the one
    linking needs.
    """
    owner = await require_owner(request)
    if await _models(request, owner) != "given":
        raise typed_error(
            409, "provider_not_linked", "No account at the provider is set up for your models."
        )
    await _confirm_link(body, request, background, owner)
    url = await open_account(require_store(app_storage(request)), user_id=owner.account.id)
    return ProviderRedirectResponse(authorization_url=url)


@router.post(
    "/finish",
    response_model=ProviderFinishResponse,
    response_model_exclude_none=True,
    dependencies=_LOCAL_WRITE,
)
async def finish_provider_sign_in(
    body: ProviderFinishRequest,
    request: Request,
    response: Response,
    owners: Any = Depends(get_owner_directory),
) -> ProviderFinishResponse:
    """Finish what ``/start`` or ``/link`` began: sign in, create the account, or link it."""
    provider, callback = provider_flow.ready_provider()
    await enforce_rate_limits(
        request, address_windows(request, ("provider_finish_ip", FIFTEEN_MIN, FINISHES_PER_WINDOW))
    )
    owner = await local_session_owner(request, request.headers.get("authorization"))
    flow, verifier = await provider_flow.consume(
        _storage(request),
        state=body.state,
        browser_value=_flow_cookie(request),
        account_id=owner.account.id if owner is not None else None,
    )
    identity, token = await provider_flow.identify(
        provider, code=body.code, verifier=verifier, callback=callback
    )
    flows = local_flows(request)
    if flow == "link":
        assert owner is not None  # a link's state is bound to the signed-in account
        await provider_flow.link(flows, provider, account_id=owner.account.id, identity=identity)
        await required_storage(request).local_accounts.record_account_audit(
            action="agent.local_account.link_provider",
            actor_id=f"self:{owner.account.id}",
            admin_ip=get_client_ip(request),
            account_id=owner.account.id,
            details={"provider": provider.name},
        )
        shared = shared_provider()
        if shared is not None:
            # The link stands without it: Account settings then offers to allow it again.
            await use_linked_account(
                require_store(app_storage(request)),
                shared,
                user_id=owner.account.id,
                identity_key=provider.identity_key(identity.subject),
                token=token,
            )
        return ProviderFinishResponse(outcome="linked")
    outcome, signed_in = await _sign_in(request, response, flows, provider, identity)
    session = await signed_in_response(request, response, owners, signed_in)
    return ProviderFinishResponse(outcome=outcome, session=session)


async def _sign_in(
    request: Request,
    response: Response,
    flows: LocalAccountFlows,
    provider: IdentityProvider,
    identity: ProviderIdentity,
) -> tuple[Literal["signed_in", "created"], SignedIn]:
    """Sign in to the account linked to ``identity``, made first when there is none."""
    identity_key = provider.identity_key(identity.subject)
    identifier = f"provider:{identity.subject}"
    account = await flows.accounts.find_provider_account(identity_key)
    outcome: Literal["signed_in", "created"] = "signed_in"
    try:
        if account is None:
            account, outcome = await _create(request, flows, provider, identity.subject)
        signed_in = await provider_flow.sign_in_linked(flows, account, identity_key)
        await provider_flow.keep_email(flows, provider, identity)
        browser = await joinable_browser(request, signed_in)
        await complete_sign_in(request, response, browser, signed_in)
    except tuple(FAILURE_REASONS) as exc:
        await record_sign_in(
            request,
            method="provider",
            identifier=identifier,
            account_id=getattr(exc, "account_id", None) or (account.id if account else None),
            failure=FAILURE_REASONS[type(exc)],
        )
        raise
    await record_sign_in(
        request, method="provider", identifier=identifier, account_id=account.id, failure=None
    )
    return outcome, signed_in


async def _create(
    request: Request, flows: LocalAccountFlows, provider: IdentityProvider, subject: str
) -> tuple[AccountRecord, Literal["signed_in", "created"]]:
    """Create the account linked to ``subject``, as a sign-up does: while sign-up is open."""
    if not signup_flag_enabled():
        await record_sign_in(
            request,
            method="provider",
            identifier=f"provider:{subject}",
            account_id=None,
            failure="signup_disabled",
        )
        raise typed_error(403, "signup_disabled", "Sign-up is not open on this deployment.")
    if not provider_flow.creates_accounts():
        await record_sign_in(
            request,
            method="provider",
            identifier=f"provider:{subject}",
            account_id=None,
            failure="signup_disabled",
        )
        raise typed_error(
            403,
            "provider_not_linked_here",
            f"No account here is linked to that {provider.name} account. Sign up here first, "
            "then link it under Settings → Account.",
        )
    await prepare_sign_in(request, None)
    await enforce_rate_limits(request, signup_rules(request, vouched=True))
    account = await provider_flow.create_linked_account(flows, provider, subject)
    if account is None:
        existing = await flows.accounts.find_provider_account(provider.identity_key(subject))
        if existing is None:
            raise Refused(
                "conflict",
                "account_changed",
                "The account changed while you were signing in. Start again.",
            )
        return existing, "signed_in"
    await required_storage(request).local_accounts.record_account_audit(
        action="agent.local_account.signup",
        actor_id="anonymous",
        admin_ip=get_client_ip(request),
        account_id=account.id,
        details={"method": "provider", "applied": False},
    )
    return account, "created"
