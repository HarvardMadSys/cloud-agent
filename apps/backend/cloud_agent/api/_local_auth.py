"""What the local-account routes share: mode gates, abuse limits, views and refusals."""

from __future__ import annotations

import contextlib
import ipaddress
import math
from typing import TYPE_CHECKING, Any, ClassVar

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from cloud_agent.accounts.config import (
    LocalAuthNotConfigured,
    mail_web_base_url,
    session_cookie_is_secure,
    signup_flag_enabled,
)
from cloud_agent.accounts.delivery import DeliveryMailer
from cloud_agent.accounts.mail import AccountMail
from cloud_agent.accounts.mail_retries import MailRetries
from cloud_agent.accounts.passwords import HasherBusy
from cloud_agent.accounts.policy import (
    admin_emails,
    admin_notify_enabled,
    notify_recipients,
    require_email_verification,
)
from cloud_agent.accounts.sms import configured_sender
from cloud_agent.accounts.tokens import rate_limit_key
from cloud_agent.api._database_unavailable import RETRY_AFTER_SECONDS
from cloud_agent.api._sensitive_routes import SensitiveRoute
from cloud_agent.api.client_address import is_local
from cloud_agent.api.deps import app_storage, get_client_ip, require_store
from cloud_agent.api.errors import AgentConfigurationError, error_response, typed_error
from cloud_agent.application.account_mail import while_due
from cloud_agent.application.account_security import (
    AccountChanged,
    ConfirmationMismatch,
    OwnerProofRequired,
    OwnerProofUnavailable,
    SamePassword,
    WrongPassword,
)
from cloud_agent.application.accounts import (
    AccountDeleted,
    AccountSuspended,
    BlockedEmailDomain,
    EmailCodeLinkOnly,
    EmailNotVerified,
    InvalidCredentials,
    InvalidEmail,
    InvalidEmailCode,
    InvalidLoginName,
    InvalidToken,
    LocalAccountFlows,
    WeakPassword,
)
from cloud_agent.application.phone_accounts import (
    InvalidPhone,
    InvalidPhoneCode,
    PhoneCooldown,
    PhoneSendFailed,
    PhoneUnavailable,
)
from cloud_agent.domain.accounts import (
    AccountNotFound,
    AccountTransitionRefused,
    AccountVersionConflict,
    IdentifierTaken,
    SelfDeleteRefused,
    WaitlistNotResubmittable,
    kept_admin_by_list,
)
from cloud_agent.logging_utils import get_logger
from cloud_agent.ports.accounts import BrowserFull
from cloud_agent.schemas.accounts import (
    AccountEntry,
    AccountIdentity,
    AccountRunningTurns,
    WaitlistEntry,
)
from cloud_agent.schemas.session import SessionUserResponse
from cloud_agent.settings import integer_setting

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterable

    from fastapi import BackgroundTasks, Response

    from cloud_agent.accounts.agent_access import AgentAccess
    from cloud_agent.accounts.mail import AccountMailer
    from cloud_agent.accounts.sms import SmsSender
    from cloud_agent.domain.accounts import AccountRecord
    from cloud_agent.ports.accounts import LocalAccountRepository

logger = get_logger(__name__)

#: ``(bucket, key, window seconds, attempts allowed in the window)``.
RateRule = tuple[str, str, int, int]
#: How much wider than a per-address limit :func:`unresolved_windows` is.
UNRESOLVED_SHARE = 10

#: The fixed answer for each refusal a flow raises; without a message, the refusal's own.
_REFUSALS: dict[type[Exception], tuple[int, str, str | None]] = {
    InvalidEmail: (400, "invalid_email", "Enter a valid email address."),
    InvalidLoginName: (400, "invalid_login_name", None),
    BlockedEmailDomain: (400, "email_domain_blocked", "This email domain is not allowed."),
    WeakPassword: (400, "weak_password", None),
    InvalidCredentials: (401, "invalid_credentials", "Invalid email or password."),
    EmailNotVerified: (
        403,
        "email_not_verified",
        "Email not verified. Please check your email for the verification link.",
    ),
    AccountSuspended: (403, "account_suspended", None),
    AccountDeleted: (403, "account_deleted", "This account has been deleted."),
    InvalidToken: (400, "invalid_token", "This link is invalid or has expired."),
    InvalidEmailCode: (
        400,
        "invalid_code",
        "That code is not valid. Enter the code from the latest email, or open its link.",
    ),
    EmailCodeLinkOnly: (
        403,
        "email_link_required",
        "A code cannot verify this address. Open the link in the latest verification email.",
    ),
    IdentifierTaken: (409, "identifier_taken", "That cannot be used for this account."),
    SelfDeleteRefused: (403, "self_delete_refused", None),
    BrowserFull: (
        409,
        "browser_full",
        "This browser is already signed in to 5 accounts. Sign one of them out first.",
    ),
    InvalidPhone: (400, "invalid_phone", None),
    PhoneUnavailable: (503, "phone_unavailable", "Phone sign-in is currently unavailable."),
    PhoneSendFailed: (
        503,
        "sms_failed",
        "Could not send the verification code. Please try again later.",
    ),
    InvalidPhoneCode: (400, "invalid_code", "Invalid or expired verification code."),
    WrongPassword: (400, "wrong_password", "Current password is incorrect."),
    OwnerProofRequired: (400, "proof_required", None),
    OwnerProofUnavailable: (
        503,
        "phone_unavailable",
        "Phone verification is currently unavailable. Please contact the administrator.",
    ),
    SamePassword: (400, "same_password", None),
    AccountChanged: (
        409,
        "account_changed",
        "The account changed while this was being saved. Reload and try again.",
    ),
    ConfirmationMismatch: (400, "confirmation_mismatch", None),
    AccountNotFound: (404, "not_found", "No such account."),
    HasherBusy: (503, "unavailable", "Sign-in is busy. Please try again shortly."),
    AccountVersionConflict: (
        409,
        "version_conflict",
        "The account changed since it was read. Reload it and try again.",
    ),
    WaitlistNotResubmittable: (
        409,
        "waitlist_not_resubmittable",
        "This account is already approved.",
    ),
}


class LocalAuthRoute(SensitiveRoute):
    """No caching, input-free validation errors, and the flows' refusals typed.

    Its bodies are a person's, never a machine's such as a webhook's.
    """

    #: Read by ``api/_parameters.py`` from this class itself, not a subclass: it refuses NUL
    #: and half a surrogate pair in these bodies.
    body_written_by_a_person: ClassVar[bool] = True

    def domain_response(self, exc: Exception) -> Response | None:
        """Translate a flow's refusal into its fixed envelope."""
        if isinstance(exc, AccountTransitionRefused):
            return error_response(403 if exc.code == "actor_not_admin" else 409, exc.code, str(exc))
        if isinstance(exc, PhoneCooldown):
            return error_response(
                429, "rate_limited", str(exc), **{"Retry-After": str(exc.retry_after)}
            )
        if isinstance(exc, LocalAuthNotConfigured):
            logger.warning(
                "agent_local_auth_unconfigured", extra={"event": "agent_local_auth_unconfigured"}
            )
            error = AgentConfigurationError()
            return JSONResponse(status_code=error.status_code, content={"detail": error.detail})
        return refusal_response(exc)


def refusal_response(exc: Exception) -> JSONResponse | None:
    """The fixed answer to a flow's refusal, or ``None`` for any other exception."""
    for kind, (status, code, message) in _REFUSALS.items():
        if isinstance(exc, kind):
            return error_response(status, code, message or str(exc))
    return None


async def _access_ended(store: Any, user_id: str) -> bool:
    from cloud_agent.domain.accounts import permissions_for

    record = await store.local_accounts.get_account(user_id)
    return record is None or "agent.use" not in permissions_for(record)


async def _keep_cleanup_open(store: Any, user_id: str) -> None:
    try:
        await store.local_accounts.reopen_termination(user_id)
    except Exception:
        logger.error(
            "agent_late_terminal_cleanup_unrecorded",
            exc_info=True,
            extra={"event": "agent_late_terminal_cleanup_unrecorded", "user_id": user_id},
        )


@contextlib.asynccontextmanager
async def terminal_open_fence(
    store: Any, user_id: str, manager: Any, workspace_id: str
) -> AsyncIterator[dict[str, Any]]:
    """Fence a terminal opened by a request admitted before its owner's access ended.

    The caller puts the opened terminal in the yielded dict under ``"terminal"``. If access
    has ended by now, a termination record is reopened first, so the enforcement pass kills
    the terminal even if the kill below fails; so too when the open's outcome is unknown.
    A revocation after this check is followed by its own pass.
    """
    opened: dict[str, Any] = {}
    try:
        yield opened
    except BaseException:
        if await _access_ended(store, user_id):
            await _keep_cleanup_open(store, user_id)
        raise
    terminal = opened.get("terminal")
    if terminal is None or not await _access_ended(store, user_id):
        return
    await _keep_cleanup_open(store, user_id)
    with contextlib.suppress(Exception):
        await manager.delete_terminal(workspace_id, str(terminal.get("id") or ""))
    raise HTTPException(
        status_code=403, detail="Agent access has not been granted for this account."
    )


def require_json(request: Request) -> None:
    """Accept only a JSON body: a cross-site form post cannot send one without preflight."""
    media = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media != "application/json":
        raise typed_error(415, "unsupported_media_type", "Send this request as application/json.")


def account_mailer(request: Request) -> AccountMailer:
    """The application's mailer: a test's substitute, or the transport the settings select."""
    mailer = getattr(request.app.state, "account_mailer", None)
    if mailer is None:
        mailer = DeliveryMailer()
        request.app.state.account_mailer = mailer
    return mailer


def _mail_retries(request: Request) -> MailRetries:
    """The application's further attempts at mail, which its shutdown drops."""
    retries = getattr(request.app.state, "mail_retries", None)
    if retries is None:
        retries = MailRetries()
        request.app.state.mail_retries = retries
    return retries


def sms_sender(request: Request) -> SmsSender | None:
    """The application's text message provider: a test's substitute, or the configured one."""
    return getattr(request.app.state, "sms_sender", None) or configured_sender()


def local_accounts(request: Request) -> LocalAccountRepository:
    """The local-account repository, or 503 without a database."""
    return require_store(app_storage(request)).local_accounts


def _web_base_or_none() -> str | None:
    try:
        return mail_web_base_url(allow_http=not session_cookie_is_secure())
    except LocalAuthNotConfigured:
        return None


def mail_available(request: Request) -> bool:
    """Whether this deployment can send account mail: SMTP and a web base for links."""
    return account_mailer(request).configured and _web_base_or_none() is not None


def email_codes_available(request: Request) -> bool:
    """Whether verification mail shows its code; one nobody was shown is never accepted."""
    return mail_available(request) and account_mailer(request).carries_codes


def signup_enabled(request: Request) -> bool:
    """Whether email sign-up is offered: switched on, and able to verify what it creates."""
    return signup_flag_enabled() and (not require_email_verification() or mail_available(request))


def _admin_notifier(
    request: Request, accounts: LocalAccountRepository, send: Any, base: str
) -> Any:
    async def notify(record: AccountRecord) -> None:
        if not (admin_notify_enabled() and base and account_mailer(request).configured):
            return
        recipients = notify_recipients() or await accounts.admin_emails()
        for recipient in recipients:
            mail = AccountMail(
                kind="new_application",
                to=recipient,
                link=f"{base}/admin/users?status=pending",
                details={
                    "account": record.label,
                    "user_name": record.user_name or "",
                    "purpose": record.purpose,
                },
            )
            send(while_due(accounts, mail, record.id))

    return notify


def local_flows(
    request: Request, background: BackgroundTasks | None = None, *, mails: bool = False
) -> LocalAccountFlows:
    """The flows for one request; mail is sent after the response.

    With ``mails``, a deployment that cannot mail refuses before the database is touched, so
    every address is refused the same way; any other flow drops its mail silently.
    """
    mailer = account_mailer(request)
    base = _web_base_or_none()
    if mails and (base is None or not mailer.configured):
        raise AgentConfigurationError()

    def send(mail: Any) -> None:
        if background is not None and base is not None and mailer.configured:
            background.add_task(_mail_retries(request).send, mailer, mail)

    accounts = local_accounts(request)
    return LocalAccountFlows(
        accounts,
        web_base_url=lambda: base or "",
        send=send,
        notify_admins=_admin_notifier(request, accounts, send, base or ""),
    )


_collapse_reported = False


def _report_collapsed(address: str) -> None:
    """Say once that client addresses collapse into a proxy's, and what that turns off."""
    global _collapse_reported
    if _collapse_reported:
        return
    _collapse_reported = True
    logger.warning(
        "agent_client_addresses_collapsed",
        extra={
            "event": "agent_client_addresses_collapsed",
            "client_ip": address,
            "detail": (
                "Requests arrive from a loopback, private or link-local address, which is a "
                "proxy's or a local network's: they have no per-address abuse windows of their "
                "own. Sign-in attempts, mail and phone-code sends from all of them share one "
                "window per limit, at ten times it, beside the per-account and per-number "
                "windows, device cookies and the captcha. Put the shipped edge in front, or set "
                "AGENT_TRUST_PROXY_HEADERS when your own proxy is the only way to the API."
            ),
        },
    )


def client_bucket(request: Request) -> str | None:
    """The client address as abuse limits key it: IPv6 by its /64.

    ``None`` for a loopback, private or link-local address: every client behind that proxy
    would share its windows, and anyone could fill them.
    """
    address = get_client_ip(request)
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return address
    if is_local(address):
        _report_collapsed(address)
        return None
    if parsed.version == 6:
        mapped = parsed.ipv4_mapped
        if mapped is not None:
            return str(mapped)
        return str(ipaddress.ip_network(f"{parsed}/64", strict=False))
    return str(parsed)


def unresolved_windows(*windows: tuple[str, int, int]) -> list[RateRule]:
    """Each ``(bucket, window_s, limit)`` as the one window requests without an address share."""
    return [
        (f"{bucket}_unresolved", "", window_s, limit * UNRESOLVED_SHARE)
        for bucket, window_s, limit in windows
    ]


def address_windows(
    request: Request, *windows: tuple[str, int, int], shared: bool = False
) -> list[RateRule]:
    """Each ``(bucket, window_s, limit)`` keyed by this request's client.

    A request with no address of its own counts, with ``shared``, in one common window: for
    limits on what can be spread across many accounts, mailboxes or numbers. Without it, in
    none: a shared window would only let one caller lock everyone out.
    """
    address = client_bucket(request)
    if address is None:
        return unresolved_windows(*windows) if shared else []
    return [(bucket, address, window_s, limit) for bucket, window_s, limit in windows]


async def rate_limit_wait(request: Request, rules: Iterable[RateRule]) -> float:
    """Count one attempt in every rule's window; the longest wait of those over, else 0.

    503 if it cannot count.
    """
    accounts = local_accounts(request)
    wait = 0.0
    try:
        for bucket, key, window_s, limit in rules:
            wait = max(
                wait,
                await accounts.hit_rate_limit(
                    bucket=bucket,
                    key_hash=rate_limit_key(bucket, key),
                    window_s=window_s,
                    limit=limit,
                ),
            )
    except LocalAuthNotConfigured:
        raise
    except Exception:
        logger.warning(
            "agent_local_rate_limit_unavailable",
            exc_info=True,
            extra={"event": "agent_local_rate_limit_unavailable"},
        )
        raise typed_error(
            503,
            "unavailable",
            "Sign-in is temporarily unavailable.",
            **{"Retry-After": str(RETRY_AFTER_SECONDS)},
        ) from None
    return wait


async def enforce_rate_limits(request: Request, rules: Iterable[RateRule]) -> None:
    """Count one attempt in every rule's window; 429 if any is over, 503 if it cannot count."""
    wait = await rate_limit_wait(request, rules)
    if wait > 0:
        raise typed_error(
            429,
            "rate_limited",
            "Too many attempts. Please try again later.",
            **{"Retry-After": str(math.ceil(wait))},
        )


def waitlist_entry(record: AccountRecord) -> WaitlistEntry:
    """The application as its owner and administrators read it."""
    return WaitlistEntry(
        status=record.admission_status,
        purpose=record.purpose,
        review_reason=record.review_reason,
        version=record.version,
        submitted_at=record.submitted_at,
        reviewed_at=record.reviewed_at,
    )


def account_identity(record: AccountRecord) -> AccountIdentity:
    """How an account signs in, as its owner and administrators read it."""
    return AccountIdentity(
        locale=record.locale,
        locale_chosen_at=record.locale_chosen_at,
        email=record.email,
        email_verified=record.email_verified,
        login_name=record.login_name,
        phone=record.phone,
        has_password=record.has_password,
        identity_verified=record.identity_verified,
        user_name=record.user_name,
        label=record.label,
        provider_linked=record.provider_key is not None,
    )


def account_entry(record: AccountRecord) -> AccountEntry:
    """One account for the administration page."""
    return AccountEntry(
        id=record.id,
        email=record.email,
        email_verified=record.email_verified,
        status=record.status,
        is_admin=record.is_admin,
        admin_by_setting=record.is_admin and kept_admin_by_list(record, admin_emails()),
        waitlist=waitlist_entry(record),
        created_at=record.created_at,
        identity=account_identity(record),
        admin_note=record.admin_note,
        suspension_message=record.suspension_message,
        last_login_at=record.last_login_at,
        deleted_at=record.deleted_at,
        erased_at=record.erased_at,
        reviewed_by=record.reviewed_by,
        running_turns=_running_turns(record.max_running_turns),
    )


def _running_turns(own: int | None) -> AccountRunningTurns:
    """The stored cap, where ``0`` is no limit."""
    return AccountRunningTurns(
        mode="default" if own is None else "limited" if own else "unlimited",
        limit=own or None,
        default_limit=integer_setting("turns.max_running_per_user") or None,
    )


def local_session_user(record: AccountRecord, access: AgentAccess) -> SessionUserResponse:
    """The session body for a local account: identity, current access and application."""
    return SessionUserResponse(
        id=record.id,
        agent_access=access,
        email=record.email,
        waitlist=waitlist_entry(record),
        identity=account_identity(record),
        is_local_admin=record.is_admin,
    )
