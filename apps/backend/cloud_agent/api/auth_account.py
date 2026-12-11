"""The signed-in owner's own account: ``/v1/auth/account/*``.

Changing or setting the password, binding or changing the email, binding or
removing a phone number, unlinking the identity provider and deleting the
account, each as HybridInference allows where it has them (see
:mod:`cloud_agent.application.account_security`). Each of these is confirmed
by the owner again, not by the session alone. Identity only: an account
without Agent use manages itself too. Under ``/v1/auth`` so the cross-site
write guard checks every request and the device cookie is sent with it.

Every proof of the owner counts against the same limits as signing in: a
password against the sign-in windows (with the device cookie's own window),
a phone code against the code windows. Deleting an account then stops its
work through the durable termination record its transaction opened, in the
background and again from the enforcement pass until acknowledged.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response

from cloud_agent.accounts.session_cookie import expire_local_session_cookies
from cloud_agent.api._local_auth import (
    LocalAuthRoute,
    account_identity,
    local_accounts,
    mail_available,
    require_json,
)
from cloud_agent.api._local_browser import current_browser
from cloud_agent.api.auth import enforce_login_limits
from cloud_agent.api.auth_phone import enforce_code_checks, phone_flows
from cloud_agent.api.deps import (
    app_storage,
    get_client_ip,
    local_session_owner,
    require_store,
)
from cloud_agent.api.errors import typed_error
from cloud_agent.application import account_security
from cloud_agent.application.owner_termination import terminate_owner_access
from cloud_agent.application.phone_accounts import normalize_phone
from cloud_agent.domain.accounts import keeps_a_way_in
from cloud_agent.logging_utils import get_logger
from cloud_agent.schemas.accounts import (
    AccountIdentity,
    BindEmailRequest,
    BindEmailResponse,
    BindPhoneRequest,
    ChangePasswordRequest,
    DeleteAccountRequest,
    LocaleRequest,
    LocaleResponse,
    OkResponse,
    RemovePhoneRequest,
    UnlinkProviderRequest,
)

if TYPE_CHECKING:
    from cloud_agent.application.phone_accounts import PhoneFlows
    from cloud_agent.ports.accounts import SessionOwner

logger = get_logger(__name__)

router = APIRouter(
    prefix="/v1/auth/account",
    tags=["auth"],
    route_class=LocalAuthRoute,
)


async def require_owner(request: Request) -> SessionOwner:
    """The signed-in owner the request acts as; 401 without one."""
    owner = await local_session_owner(request, request.headers.get("authorization"))
    if owner is None:
        raise HTTPException(status_code=401, detail="Missing authentication token.")
    return owner


async def count_owner_proof(request: Request, owner: SessionOwner) -> None:
    """Count the proof the request gives against the limits signing in uses."""
    account = owner.account
    if account.has_password:
        await enforce_login_limits(request, account.email or account.login_name or account.id)
    elif account.phone:
        await enforce_code_checks(request, account.phone)


async def _confirm_owner(
    request: Request,
    flows: PhoneFlows,
    owner: SessionOwner,
    *,
    password: str | None,
    phone_code: str | None,
    purpose: str,
) -> None:
    """Count the owner's proof against the sign-in limits, then check it."""
    await count_owner_proof(request, owner)
    await account_security.confirm_owner(
        flows.account_flows,
        flows,
        owner.account,
        password=password,
        phone_code=phone_code,
        purpose=purpose,
        session_started_at=owner.session_started_at,
    )


def _last_method(kept: str) -> HTTPException:
    return typed_error(
        409,
        "last_sign_in_method",
        f"Add {kept} first: without them this account could not sign in.",
    )


def _no_provider() -> HTTPException:
    return typed_error(404, "provider_not_linked", "This account is not linked to another service.")


def _no_phone() -> HTTPException:
    return typed_error(404, "phone_not_bound", "This account has no phone number.")


#: What to add before the last way in can go, for each way.
_ADD_FIRST = {
    "provider": "a phone number, or an email address and a password,",
    "phone": "an email address and a password, or link another service,",
}


async def _removed(
    request: Request, owner: SessionOwner, result: str, way: Literal["phone", "provider"]
) -> AccountIdentity:
    """Answer the store's word for a removal: the account as it is now, or why not."""
    if result in ("not_linked", "not_bound"):
        raise _no_phone() if way == "phone" else _no_provider()
    if result == "last_method":
        raise _last_method(_ADD_FIRST[way])
    if result not in ("removed", "unlinked"):
        raise typed_error(403, "account_inactive", "This account is not active.")
    accounts = local_accounts(request)
    await accounts.record_account_audit(
        action="agent.local_account.remove_phone"
        if way == "phone"
        else "agent.local_account.unlink_provider",
        actor_id=f"self:{owner.account.id}",
        admin_ip=get_client_ip(request),
        account_id=owner.account.id,
        details={},
    )
    updated = await accounts.get_account(owner.account.id)
    assert updated is not None
    return account_identity(updated)


@router.get("", response_model=AccountIdentity)
async def read_account(request: Request) -> AccountIdentity:
    """How the signed-in account signs in."""
    return account_identity((await require_owner(request)).account)


@router.put("/locale", response_model=LocaleResponse, dependencies=[Depends(require_json)])
async def save_locale(body: LocaleRequest, request: Request) -> LocaleResponse:
    """Keep the interface language with the account; the most recent choice wins.

    As HybridInference's ``PUT /user/preferences/locale``: a choice carried in
    from a signed-out browser keeps the time it was made, never later than
    now, and one older than the account's stored choice is not written; the
    answer is the language the account keeps, which the page then shows.
    """
    owner = await require_owner(request)
    now = datetime.now(UTC)
    # LocaleRequest's type holds ``chosen_at`` in UTC already.
    chosen = now if body.chosen_at is None else min(body.chosen_at, now)
    locale, chosen_at = await local_accounts(request).set_locale(
        account_id=owner.account.id, locale=body.locale, chosen_at=chosen
    )
    return LocaleResponse(locale=locale, chosen_at=chosen_at)


@router.post("/password", response_model=OkResponse, dependencies=[Depends(require_json)])
async def change_password(
    body: ChangePasswordRequest, request: Request, background: BackgroundTasks
) -> OkResponse:
    """Change the password, or set a first one; every other session is signed out."""
    owner = await require_owner(request)
    await count_owner_proof(request, owner)
    flows = phone_flows(request, background)
    first = await account_security.change_password(
        flows.account_flows,
        flows,
        owner.account,
        session_id=owner.session_id,
        old_password=body.old_password,
        phone_code=body.phone_code,
        new_password=body.new_password,
        session_started_at=owner.session_started_at,
    )
    await local_accounts(request).record_account_audit(
        action="agent.local_account.password_set"
        if first
        else "agent.local_account.password_change",
        actor_id=f"self:{owner.account.id}",
        admin_ip=get_client_ip(request),
        account_id=owner.account.id,
        details={},
    )
    return OkResponse()


@router.post("/email", response_model=BindEmailResponse, dependencies=[Depends(require_json)])
async def bind_email(
    body: BindEmailRequest, request: Request, background: BackgroundTasks
) -> BindEmailResponse:
    """Mail a link that makes the address the account's email once it is followed.

    The new address is always proven by that link, whatever the sign-up
    verification setting: an address nobody proved is never recorded as
    verified. The current address stays until then, and is told.
    """
    owner = await require_owner(request)
    if owner.account.status != "active":
        raise typed_error(403, "account_inactive", "This account is not active.")
    if not mail_available(request):
        raise typed_error(503, "email_unavailable", "Email verification is currently unavailable.")
    await count_owner_proof(request, owner)
    flows = phone_flows(request, background)
    result = await account_security.request_email_bind(
        flows.account_flows,
        flows,
        owner.account,
        email=body.email,
        password=body.password,
        phone_code=body.phone_code,
        session_started_at=owner.session_started_at,
    )
    if not result.already_bound:
        await local_accounts(request).record_account_audit(
            action="agent.local_account.request_bind_email",
            actor_id=f"self:{owner.account.id}",
            admin_ip=get_client_ip(request),
            account_id=owner.account.id,
            details={},
        )
    return BindEmailResponse(email=result.email, email_verified=result.already_bound)


@router.post("/phone", response_model=AccountIdentity, dependencies=[Depends(require_json)])
async def bind_phone(
    body: BindPhoneRequest, request: Request, background: BackgroundTasks
) -> AccountIdentity:
    """Bind a phone number to an account that has none, with a ``bind`` code.

    A number is another way into the account, so binding one is confirmed as
    linking the identity provider is: with the password, or for an account
    that signs in only with the provider a recent sign-in with it. A session
    alone does not get to add one. The owner is confirmed before the code is
    spent, and an account that has a number removes it first.
    """
    owner = await require_owner(request)
    flows = phone_flows(request, background)
    flows.require_enabled()
    if owner.account.phone is not None:
        raise typed_error(
            409,
            "phone_already_bound",
            "This account already has a phone number. Remove it first to add another.",
        )
    phone = normalize_phone(body.phone)
    await _confirm_owner(
        request, flows, owner, password=body.password, phone_code=None, purpose="bind"
    )
    await enforce_code_checks(request, phone)
    await flows.bind(owner.account.id, phone, body.code)
    await local_accounts(request).record_account_audit(
        action="agent.local_account.bind_phone",
        actor_id=f"self:{owner.account.id}",
        admin_ip=get_client_ip(request),
        account_id=owner.account.id,
        details={},
    )
    updated = await local_accounts(request).get_account(owner.account.id)
    assert updated is not None
    return account_identity(updated)


@router.delete("/phone", response_model=AccountIdentity, dependencies=[Depends(require_json)])
async def remove_phone(
    body: RemovePhoneRequest, request: Request, background: BackgroundTasks
) -> AccountIdentity:
    """Remove the phone number while another way to sign in remains.

    Confirmed as any change of how the account signs in: with the password,
    or for an account without one a ``remove_phone`` code sent to the number
    itself. Every other session of the account ends, as when the provider is
    unlinked: a session the number's codes opened cannot be told from the
    others. An account with a password removes its number even while phone
    sign-in is off.
    """
    owner = await require_owner(request)
    if owner.account.phone is None:
        raise _no_phone()
    if not keeps_a_way_in(owner.account, without="phone"):
        raise _last_method(_ADD_FIRST["phone"])
    await _confirm_owner(
        request,
        phone_flows(request, background),
        owner,
        password=body.password,
        phone_code=body.phone_code,
        purpose="remove_phone",
    )
    result = await local_accounts(request).remove_phone(
        account_id=owner.account.id, keep_session_id=owner.session_id
    )
    return await _removed(request, owner, result, "phone")


@router.delete("/provider", response_model=AccountIdentity, dependencies=[Depends(require_json)])
async def unlink_provider(
    body: UnlinkProviderRequest, request: Request, background: BackgroundTasks
) -> AccountIdentity:
    """Unlink the identity provider while another way to sign in remains.

    Confirmed as linking it is: with the password, or for an account without
    one an ``unlink_provider`` code sent to its number. A session alone does
    not get to take a way in away from the owner. Every other session of the
    account ends, as when the password changes: a session the provider opened
    cannot be told from the others, and an owner unlinks when that provider
    account may no longer be theirs alone.
    """
    owner = await require_owner(request)
    if owner.account.provider_key is None:
        raise _no_provider()
    if not keeps_a_way_in(owner.account, without="provider"):
        raise _last_method(_ADD_FIRST["provider"])
    await _confirm_owner(
        request,
        phone_flows(request, background),
        owner,
        password=body.password,
        phone_code=body.phone_code,
        purpose="unlink_provider",
    )
    result = await local_accounts(request).unlink_provider(
        account_id=owner.account.id, keep_session_id=owner.session_id
    )
    return await _removed(request, owner, result, "provider")


@router.post("/delete", response_model=OkResponse, dependencies=[Depends(require_json)])
async def delete_account(
    body: DeleteAccountRequest,
    request: Request,
    response: Response,
    background: BackgroundTasks,
) -> OkResponse:
    """Delete the signed-in account at its owner's request.

    The same soft delete an administrator performs: the account signs in
    nowhere, it is taken off every browser, its links stop working and its
    work stops, while its data is kept and an administrator can resume it.
    """
    owner = await require_owner(request)
    await count_owner_proof(request, owner)
    flows = phone_flows(request, background)
    deleted = await account_security.delete_own_account(
        flows.account_flows,
        flows,
        owner.account,
        confirm=body.confirm,
        password=body.password,
        phone_code=body.phone_code,
        admin_ip=get_client_ip(request),
        session_started_at=owner.session_started_at,
    )
    background.add_task(
        _terminate,
        require_store(app_storage(request)),
        deleted.id,
        deleted.version,
    )
    request.state.local_browser = None
    browser = await current_browser(request)
    if browser is None or not browser.accounts:
        expire_local_session_cookies(response)
    logger.info(
        "agent_local_account_self_deleted",
        extra={"event": "agent_local_account_self_deleted", "user_id": deleted.id},
    )
    return OkResponse()


async def _terminate(storage: Any, account_id: str, generation: int) -> None:
    try:
        await terminate_owner_access(storage, account_id, generation=generation)
    except Exception:
        logger.warning(
            "agent_owner_access_termination_deferred",
            exc_info=True,
            extra={"event": "agent_owner_access_termination_deferred", "user_id": account_id},
        )


__all__ = ["count_owner_proof", "require_owner", "router"]
