"""Phone sign-up, sign-in and codes: ``/v1/auth/phone/*``.

Adapted from HybridInference ``phone_auth_routes.py`` at
``8b49872d1dcbed5c4bc8132b026b6740c3437aa7`` (MIT License, Copyright (c)
2026 Harvard SEAS). While phone sign-in is off, every route answers 503
``phone_unavailable`` before it counts or sends anything.

Sends are limited per address first, so one address refused at its own limit does not
use up a number's allowance.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response

from cloud_agent.accounts.captcha import verify_captcha
from cloud_agent.accounts.config import signup_flag_enabled
from cloud_agent.accounts.tokens import phone_hash
from cloud_agent.api._local_auth import (
    LocalAuthRoute,
    address_windows,
    enforce_rate_limits,
    local_flows,
    require_json,
    required_storage,
    sms_sender,
)
from cloud_agent.api._local_browser import complete_sign_in, joinable_browser
from cloud_agent.api.auth import (
    DAY,
    FAILURE_REASONS,
    FIFTEEN_MIN,
    HOUR,
    record_sign_in,
    require_confirmations,
    require_terms,
    signed_in_response,
    signup_rules,
)
from cloud_agent.api.deps import get_client_ip, get_owner_directory, local_session_owner
from cloud_agent.api.errors import typed_error
from cloud_agent.application.accounts.accounts import InvalidCredentials
from cloud_agent.application.accounts.phone_accounts import (
    InvalidPhoneCode,
    PhoneFlows,
    normalize_phone,
)
from cloud_agent.domain.accounts import PHONE_ACCOUNT_PURPOSES
from cloud_agent.schemas.accounts import (
    PhoneCodeRequest,
    PhoneCodeResponse,
    PhoneSignupRequest,
    PhoneVerifyRequest,
    SignupResponse,
)
from cloud_agent.schemas.session import SessionUserResponse
from cloud_agent.settings import integer_setting

if TYPE_CHECKING:
    from cloud_agent.domain.accounts import AccountRecord

router = APIRouter(
    prefix="/v1/auth/phone",
    tags=["auth"],
    route_class=LocalAuthRoute,
    dependencies=[Depends(require_json)],
)


#: Captcha checks an address gets for each code it may ask for: some fail before one passes.
_CAPTCHA_CHECKS_PER_CODE = 3

#: Why a phone sign-in failed, as the event log records it.
_FAILURES: dict[type[Exception], str] = {
    InvalidPhoneCode: "invalid_code",
    InvalidCredentials: "user_not_found",
    **FAILURE_REASONS,
}
_REFUSALS: tuple[type[Exception], ...] = (HTTPException, *_FAILURES)


def phone_flows(request: Request, background: BackgroundTasks | None = None) -> PhoneFlows:
    """The phone flows for one request: a test's provider, or the configured one."""
    return PhoneFlows(local_flows(request, background), sms_sender(request))


async def enforce_code_checks(request: Request, phone: str) -> bool:
    """Count one code check, per address and then per number; 429 if over.

    Returns whether the number's window counted it, which it does only while a code asked for
    the number is unexpired: otherwise anyone could fill the window before its owner asks for
    one. Whether that code was sent makes no difference, as it would tell who has an account.
    """
    await enforce_rate_limits(
        request,
        address_windows(
            request, ("phone_verify_ip", HOUR, integer_setting("accounts.sms_verify_per_ip_hour"))
        ),
    )
    if not await required_storage(request).local_accounts.phone_code_requested(phone_hash(phone)):
        return False
    await enforce_rate_limits(
        request,
        [
            (
                "phone_verify_phone",
                phone,
                FIFTEEN_MIN,
                integer_setting("accounts.sms_verify_per_phone_15min"),
            )
        ],
    )
    return True


async def _captcha_quota(request: Request) -> None:
    """Count one captcha check per address, apart from the codes so that a failed one costs none.

    A request without an address of its own is not counted: in a shared window, one caller could
    keep everyone from a code without ever passing the captcha.
    """
    checks = _CAPTCHA_CHECKS_PER_CODE * integer_setting("accounts.sms_send_per_ip_hour")
    await enforce_rate_limits(request, address_windows(request, ("phone_captcha_ip", HOUR, checks)))


async def _send_quota(request: Request) -> None:
    """Count one code request per address; a number's own limits count when it is reserved."""
    await enforce_rate_limits(
        request,
        address_windows(
            request,
            ("phone_send_ip", HOUR, integer_setting("accounts.sms_send_per_ip_hour")),
            ("phone_send_ip_day", DAY, integer_setting("accounts.sms_send_per_ip_day")),
            # Each text costs money, and per-number windows cannot see one spread over many.
            shared=True,
        ),
    )


async def _code_account(request: Request, purpose: str) -> AccountRecord | None:
    if purpose not in PHONE_ACCOUNT_PURPOSES:
        return None
    owner = await local_session_owner(request, request.headers.get("authorization"))
    if owner is None:
        raise HTTPException(status_code=401, detail="Missing authentication token.")
    return owner.account


@router.post("/code", response_model=PhoneCodeResponse)
async def send_phone_code(
    body: PhoneCodeRequest, request: Request, background: BackgroundTasks
) -> PhoneCodeResponse:
    """Send a purpose-bound code where it can be used; the same answer for any number."""
    flows = phone_flows(request)
    flows.require_enabled()
    if body.purpose == "signup" and not signup_flag_enabled():
        raise typed_error(403, "signup_disabled", "Sign-up is not open on this deployment.")
    account = await _code_account(request, body.purpose)
    phone = normalize_phone(body.phone)
    await _captcha_quota(request)
    if not await verify_captcha(body.turnstile_token, get_client_ip(request)):
        raise typed_error(400, "captcha_failed", "Captcha verification failed.")
    await _send_quota(request)
    account_id = account.id if account else None
    await flows.send_code(phone, body.purpose, account_id, background.add_task)
    return PhoneCodeResponse(retry_after=integer_setting("accounts.sms_send_cooldown_s"))


@router.post("/signup", response_model=SignupResponse, status_code=201)
async def phone_sign_up(
    body: PhoneSignupRequest, request: Request, background: BackgroundTasks
) -> SignupResponse:
    """Create a verified phone account from a sign-up code."""
    flows = phone_flows(request, background)
    flows.require_enabled()
    if not signup_flag_enabled():
        raise typed_error(403, "signup_disabled", "Sign-up is not open on this deployment.")
    await enforce_rate_limits(request, signup_rules(request))
    require_terms(body.accepted_tos)
    require_confirmations(body.accepted_confirmations)
    phone = normalize_phone(body.phone)
    await enforce_code_checks(request, phone)
    outcome = await flows.sign_up(
        phone, body.code, user_name=body.user_name, use_case=body.use_case
    )
    if outcome.account is not None:
        await required_storage(request).local_accounts.record_account_audit(
            action="agent.local_account.signup",
            actor_id="anonymous",
            admin_ip=get_client_ip(request),
            account_id=outcome.account.id,
            details={"method": "phone", "applied": True},
        )
    return SignupResponse(requires_approval=outcome.waits_for_approval)


@router.post("/login", response_model=SessionUserResponse, response_model_exclude_none=True)
async def phone_sign_in(
    body: PhoneVerifyRequest,
    request: Request,
    response: Response,
    owners: Any = Depends(get_owner_directory),
) -> SessionUserResponse:
    """Spend a login code and add the account to this browser."""
    flows = phone_flows(request)
    flows.require_enabled()
    phone = normalize_phone(body.phone)
    key = f"phone:{phone}"
    account_id = None
    limited = False
    try:
        limited = await enforce_code_checks(request, phone)
        signed_in = await flows.sign_in(phone, body.code)
        account_id = signed_in.account.id
        browser = await joinable_browser(request, signed_in)
        await complete_sign_in(request, response, browser, signed_in)
    except _REFUSALS as exc:
        failure = _FAILURES.get(type(exc))
        if isinstance(exc, HTTPException) and exc.status_code == 429:
            failure = "rate_limited"
        if failure is not None:
            await record_sign_in(
                request,
                method="phone",
                identifier=key,
                account_id=getattr(exc, "account_id", None) or account_id,
                failure=failure,
                limited=limited,
            )
        raise
    await record_sign_in(
        request, method="phone", identifier=key, account_id=signed_in.account.id, failure=None
    )
    return await signed_in_response(request, response, owners, signed_in)
