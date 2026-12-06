"""Signing in with the deployment's identity provider: ``/v1/auth/provider/*``.

``POST /start`` (anyone; continuing accepts the Terms) and ``POST /link`` (a
signed-in owner, confirmed as for any change to how the account signs in)
answer the provider's authorization page to send the browser to. ``POST
/finish`` takes the code and the state the provider sent back to the web app's
``/sign-in/provider`` page and, as the state says, signs in, creates the
account, or links it. The flow is
:mod:`~cloud_agent.application.sign_in_provider`; unlinking is ``DELETE
/v1/auth/account/provider`` (:mod:`~cloud_agent.api.auth_account`).

A sign-in's state is bound to the browser that started it by an ``HttpOnly``
cookie set with it: with the cross-site write guard every ``/v1/auth`` route
has, nobody can finish a sign-in in someone else's browser. The code, the
state and the token are never answered or logged.
"""

from __future__ import annotations

import secrets
from typing import TYPE_CHECKING, Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response

from cloud_agent.accounts.config import session_cookie_is_secure, signup_flag_enabled
from cloud_agent.api._local_auth import (
    LocalAuthRoute,
    client_bucket,
    enforce_rate_limits,
    local_accounts,
    local_flows,
    require_json,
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
from cloud_agent.application import account_security, sign_in_provider as provider_flow
from cloud_agent.domain.errors import Refused
from cloud_agent.schemas.accounts import (
    ProviderFinishRequest,
    ProviderLinkRequest,
    ProviderRedirectResponse,
    ProviderStartRequest,
)
from cloud_agent.schemas.session import ProviderFinishResponse

if TYPE_CHECKING:
    from cloud_agent.application.accounts import LocalAccountFlows, SignedIn
    from cloud_agent.domain.accounts import AccountRecord
    from cloud_agent.domain.sign_in_provider import IdentityProvider
    from cloud_agent.ports import SourceControlRepository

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


def _expire_flow_cookie(response: Response) -> None:
    response.delete_cookie(
        _flow_cookie_name(),
        path="/",
        httponly=True,
        samesite="lax",
        secure=session_cookie_is_secure(),
    )


def _states(request: Request) -> SourceControlRepository:
    return require_store(app_storage(request)).source_control


@router.post("/start", response_model=ProviderRedirectResponse, dependencies=_LOCAL_WRITE)
async def start_provider_sign_in(
    body: ProviderStartRequest, request: Request, response: Response
) -> ProviderRedirectResponse:
    """Start signing in with the provider in this browser; nothing is made until it returns.

    Every sign-in this browser starts shares its cookie, so two tabs can each
    finish their own.
    """
    provider, callback = provider_flow.ready_provider()
    require_terms(body.accepted_tos)
    await enforce_rate_limits(
        request, [("provider_start_ip", client_bucket(request), FIFTEEN_MIN, STARTS_PER_WINDOW)]
    )
    value = _flow_cookie(request) or secrets.token_urlsafe(32)
    url = await provider_flow.begin(
        _states(request),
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
    """Start linking the provider to the signed-in account, once its owner confirmed it.

    Linking adds a way into the account, so it asks for the password, or a
    ``link_provider`` code for an account without one, as binding an email
    does: a session alone does not get to add one.
    """
    provider, callback = provider_flow.ready_provider()
    owner = await require_owner(request)
    if owner.account.provider_key is not None:
        raise provider_flow.already_linked(provider)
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
    states = _states(request)
    if await provider_flow.links_started(states, owner.account.id) >= provider_flow.LINKS_PER_HOUR:
        raise typed_error(
            429,
            "provider_link_rate_limited",
            "You started linking too many times in the last hour. Try again later.",
            **{"Retry-After": "3600"},
        )
    url = await provider_flow.begin(
        states, provider, callback=callback, flow="link", binding=owner.account.id
    )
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
        request, [("provider_finish_ip", client_bucket(request), FIFTEEN_MIN, FINISHES_PER_WINDOW)]
    )
    owner = await local_session_owner(request, request.headers.get("authorization"))
    flow, verifier = await provider_flow.consume(
        _states(request),
        state=body.state,
        browser_value=_flow_cookie(request),
        account_id=owner.account.id if owner is not None else None,
    )
    subject = await provider_flow.identify(
        provider, code=body.code, verifier=verifier, callback=callback
    )
    flows = local_flows(request)
    if flow == "link":
        assert owner is not None  # a link's state is bound to the signed-in account
        await provider_flow.link(flows, provider, account_id=owner.account.id, subject=subject)
        await local_accounts(request).record_account_audit(
            action="agent.local_account.link_provider",
            actor_id=f"self:{owner.account.id}",
            admin_ip=get_client_ip(request),
            account_id=owner.account.id,
            details={"provider": provider.name},
        )
        return ProviderFinishResponse(outcome="linked")
    outcome, signed_in = await _sign_in(request, response, flows, provider, subject)
    _expire_flow_cookie(response)
    session = await signed_in_response(request, response, owners, signed_in)
    return ProviderFinishResponse(outcome=outcome, session=session)


async def _sign_in(
    request: Request,
    response: Response,
    flows: LocalAccountFlows,
    provider: IdentityProvider,
    subject: str,
) -> tuple[Literal["signed_in", "created"], SignedIn]:
    """Sign in to the account linked to ``subject``, made first when there is none."""
    identity_key = provider.identity_key(subject)
    identifier = f"provider:{subject}"
    account = await flows.accounts.find_provider_account(identity_key)
    outcome: Literal["signed_in", "created"] = "signed_in"
    try:
        if account is None:
            account, outcome = await _create(request, flows, provider, subject)
        signed_in = await provider_flow.sign_in_linked(flows, account, identity_key)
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
    """Create the account linked to ``subject``, as a sign-up does: while sign-up is open.

    A browser already holding its maximum of accounts is refused before
    anything is made. Should another request link the provider account
    first, that account is the one signed in to.
    """
    if not signup_flag_enabled():
        await record_sign_in(
            request,
            method="provider",
            identifier=f"provider:{subject}",
            account_id=None,
            failure="signup_disabled",
        )
        raise typed_error(403, "signup_disabled", "Sign-up is not open on this deployment.")
    await prepare_sign_in(request, None)
    await enforce_rate_limits(request, signup_rules(request))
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
    await local_accounts(request).record_account_audit(
        action="agent.local_account.signup",
        actor_id="anonymous",
        admin_ip=get_client_ip(request),
        account_id=account.id,
        details={"method": "provider", "applied": False},
    )
    return account, "created"


__all__ = ["FLOW_COOKIE", "FLOW_COOKIE_INSECURE", "router"]
