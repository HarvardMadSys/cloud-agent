"""Local sign-up, sign-in, email verification and password recovery.

Adapted from HybridInference (MIT License, Copyright (c) 2026 Harvard SEAS).

- **Identity is not admission.** A verified account signs in whatever its
  application says: the waiting-list page needs a session.
- **No answer says whether an email has an account.** Sign-up, resend and
  forgot-password always answer the same; sign-in says "invalid email or password"
  alike for an unknown identifier, a wrong password and an account without one.
- **Signing up again with a registered address changes nothing.** Its owner is sent a
  password-reset link instead, so only the mailbox can take the account.
- Every emailed credential and session is stored as a keyed hash and never logged.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from email_validator import EmailNotValidError, validate_email

from cloud_agent.accounts import tokens
from cloud_agent.accounts.config import (
    EMAIL_CODE_MAX_ATTEMPTS,
    EMAIL_CODE_MAX_FAILURES,
    RESET_PASSWORD_TTL_S,
    VERIFY_EMAIL_TTL_S,
    local_session_ttl_s,
)
from cloud_agent.accounts.mail import AccountMail
from cloud_agent.accounts.passwords import (
    hash_password,
    needs_rehash,
    validate_password_strength,
    verify_password,
)
from cloud_agent.accounts.policy import (
    POLICY_ACTOR,
    admin_emails,
    approval_policy,
    approves_automatically,
    email_domain,
    is_email_domain_blocked,
    require_email_verification,
)
from cloud_agent.application.account_mail import while_due

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from cloud_agent.accounts.mail import MailKind
    from cloud_agent.domain.accounts import AccountRecord
    from cloud_agent.ports.accounts import (
        IdentifierKind,
        LocalAccountRepository,
        PasswordLogin,
    )

LOGIN_NAME_PATTERN = re.compile(r"[a-z0-9][a-z0-9_.-]{2,31}")


class InvalidEmail(ValueError):
    """The address does not parse."""


class InvalidLoginName(ValueError):
    """The login name breaks the pattern."""


class BlockedEmailDomain(ValueError):
    """A disposable or reserved mail domain."""


class WeakPassword(ValueError):
    """The password breaks the policy; the message says which rule."""


class InvalidCredentials(Exception):
    """Unknown identifier or wrong password; the client is never told which."""

    def __init__(self, account_id: str | None = None) -> None:
        """Remember which account, if any, for the event log."""
        super().__init__("invalid credentials")
        self.account_id = account_id


class _AccountRefusal(Exception):
    """A right proof for an account that cannot sign in; ``account_id`` is for the event log."""

    def __init__(self, message: str = "", *, account_id: str | None = None) -> None:
        """Keep the account the refusal concerns."""
        super().__init__(message)
        self.account_id = account_id


class EmailNotVerified(_AccountRefusal):
    """The right password for an account whose email is unverified."""


class AccountSuspended(_AccountRefusal):
    """The right password for a suspended account; ``message`` is the admin's, if any."""

    def __init__(self, message: str | None = None, *, account_id: str | None = None) -> None:
        """Keep the administrator's message for the sign-in page."""
        super().__init__(message or "This account is suspended.", account_id=account_id)


class AccountDeleted(_AccountRefusal):
    """The right proof for a deleted account."""


class InvalidToken(Exception):
    """An emailed token that is unknown, expired, used or superseded."""


class InvalidEmailCode(Exception):
    """A verification code that is wrong, expired, used or superseded, or checked too often."""


class EmailCodeLinkOnly(Exception):
    """No code proves this address, only its link.

    The address is a listed administrator's or one whose domain the approval
    policy approves automatically, or the account has entered too many wrong
    codes in its life.
    """


@dataclass(frozen=True)
class SignedIn:
    """A new session and the account it belongs to. ``token`` goes in the cookie only."""

    token: str = field(repr=False)
    account: AccountRecord
    session_id: str = ""


@dataclass(frozen=True)
class SignUpOutcome:
    """What a sign-up did: the new account, or nothing for a taken identifier."""

    account: AccountRecord | None
    waits_for_approval: bool


@dataclass(frozen=True)
class EmailLink:
    """An emailed link not yet followed: what following it does, and for which account."""

    purpose: Literal["verify_email", "bind_email"]
    account_id: str


def normalize_email(raw: str) -> tuple[str, str]:
    """Return ``(display, normalized)`` for an address, or raise :class:`InvalidEmail`."""
    try:
        valid = validate_email(raw.strip(), check_deliverability=False)
    except EmailNotValidError:
        raise InvalidEmail("Enter a valid email address.") from None
    display = valid.normalized
    return display, display.lower()


def normalize_login_name(raw: str) -> str:
    """A login name, trimmed and lowercased, or :class:`InvalidLoginName`."""
    name = raw.strip().lower()
    if not LOGIN_NAME_PATTERN.fullmatch(name):
        raise InvalidLoginName(
            "A login name is 3-32 letters, digits, '.', '_' or '-', starting with a letter or digit."
        )
    return name


def parse_identifier(raw: str) -> tuple[IdentifierKind, str] | None:
    """What a password sign-in names: an email (it has ``@``) or a login name; else ``None``."""
    try:
        if "@" in raw:
            return "email", normalize_email(raw)[1]
        return "login_name", normalize_login_name(raw)
    except (InvalidEmail, InvalidLoginName):
        return None


def identifier_key(raw: str) -> str:
    """The abuse-counter key of what a client signs in or asks mail for.

    Anything but an email is ``raw:<value>``, which no email key starts with.
    """
    parsed = parse_identifier(raw)
    if parsed is not None and parsed[0] == "email":
        return parsed[1]
    return f"raw:{raw.strip().lower()}"


def require_strong_password(password: str) -> None:
    """Raise :class:`WeakPassword` with the first rule the password breaks."""
    ok, message = validate_password_strength(password)
    if not ok:
        raise WeakPassword(message or "Password does not meet security requirements")


def require_usable_signup(email: str, password: str) -> tuple[str, str]:
    """:func:`normalize_email` of a sign-up's address; refuses one or a password it cannot have."""
    display, normalized = normalize_email(email)
    if is_email_domain_blocked(normalized):
        raise BlockedEmailDomain("This email domain is not allowed.")
    require_strong_password(password)
    return display, normalized


def refuse_unusable_account(account: AccountRecord) -> None:
    """Refuse a sign-in whose proof was right but whose account cannot sign in."""
    if account.status == "deleted":
        raise AccountDeleted(account_id=account.id)
    if account.status != "active":
        raise AccountSuspended(account.suspension_message, account_id=account.id)
    if not account.identity_verified:
        raise EmailNotVerified(account_id=account.id)


class LocalAccountFlows:
    """The flows, over one repository, a web base for links and a mail sink."""

    def __init__(
        self,
        accounts: LocalAccountRepository,
        *,
        web_base_url: Callable[[], str],
        send: Callable[[AccountMail], None],
        notify_admins: Callable[[AccountRecord], Awaitable[None]] | None = None,
    ) -> None:
        """Bind the store, the link base, where outgoing mail goes and the admin notice."""
        self._accounts = accounts
        self._web_base_url = web_base_url
        self._send = send
        self._notify_admins = notify_admins

    @property
    def accounts(self) -> LocalAccountRepository:
        """The repository the flows run over."""
        return self._accounts

    def link(self, page: str) -> str:
        """An absolute link to a page of the web app."""
        return f"{self._web_base_url()}{page}"

    def send(self, mail: AccountMail, account_id: str) -> None:
        """Queue one message about ``account_id``."""
        self._send(while_due(self._accounts, mail, account_id))

    async def mail_token(
        self,
        account_id: str,
        email: str,
        kind: MailKind,
        *,
        pending_normalized: str | None = None,
    ) -> None:
        """Issue a single-use token and mail its link to ``email``."""
        token = tokens.new_email_token()
        purpose = {
            "verify_email": "verify_email",
            "bind_email": "bind_email",
        }.get(kind, "reset_password")
        # No code for an address only its link proves, so its mail shows none.
        code = (
            tokens.new_email_code()
            if purpose == "verify_email" and not await self._proven_by_link_alone(email)
            else ""
        )
        await self._accounts.issue_email_token(
            account_id=account_id,
            purpose=purpose,  # type: ignore[arg-type]
            token_hash=tokens.email_token_hash(token),
            ttl_s=RESET_PASSWORD_TTL_S if purpose == "reset_password" else VERIFY_EMAIL_TTL_S,
            pending_email=email if purpose == "bind_email" else None,
            pending_email_normalized=pending_normalized,
            code_hash=tokens.email_code_hash(account_id, code) if code else None,
        )
        page = "/reset-password" if purpose == "reset_password" else "/verify-email"
        self.send(
            AccountMail(kind=kind, to=email, link=self.link(f"{page}#token={token}"), code=code),
            account_id,
        )

    async def _proven_by_link_alone(self, email: str) -> bool:
        """Whether no code may prove ``email``, only its link.

        Proving a listed administrator address makes an administrator, and one on a
        domain the ``domains`` policy lists approves the account: whoever signs up many
        such addresses must not get guesses at each one's code. An empty list approves
        every account unproven, so proving an address there grants nothing.
        """
        if email.lower() in admin_emails():
            return True
        if approval_policy() != "domains":
            return False
        empty, allowed = await self._accounts.signup_domain_policy(email_domain(email))
        return allowed and not empty

    async def sign_up(
        self,
        email: str,
        password: str,
        *,
        user_name: str | None = None,
        use_case: str | None = None,
        tos_accepted: bool = False,
    ) -> SignUpOutcome:
        """Create an account and mail its verification link, or notify the existing owner.

        ``use_case`` submits the Agent application with the sign-up; without one the
        account applies later from the waiting list.
        """
        display, normalized = require_usable_signup(email, password)
        # Hashed before the lookup, so a taken address costs the same time.
        hashed = await hash_password(password)
        verified_now = not require_email_verification()
        account_id = tokens.new_account_id()
        created = await self._accounts.create_account(
            account_id=account_id,
            email=display,
            email_normalized=normalized,
            password_hash=hashed,
            user_name=user_name,
            email_verified_by="policy" if verified_now else None,
            tos_accepted=tos_accepted,
            purpose=None if use_case is None else use_case.strip(),
        )
        if not created:
            existing = await self._accounts.find_login("email", normalized)
            if existing is not None:
                await self._answer_taken_address(existing.account)
            return SignUpOutcome(account=None, waits_for_approval=False)
        if not verified_now:
            await self.mail_token(account_id, display, "verify_email")
        return await self.after_verified_identity(account_id, applied=use_case is not None)

    async def _answer_taken_address(self, account: AccountRecord) -> None:
        """Mail the address a reset link rather than make a second account.

        While the address is unproven, whoever signed up with it first chose the password,
        and a verification link they had sent would prove the address for it: that link
        stops working.
        """
        if not account.email_proven:
            await self._accounts.consume_email_tokens(account_id=account.id, purpose="verify_email")
        if account.status != "deleted" and account.email:
            await self.mail_token(account.id, account.email, "account_exists")

    async def notify_admins(self, account: AccountRecord) -> None:
        """Tell the administrators that this account's application waits for them."""
        if self._notify_admins is not None:
            await self._notify_admins(account)

    async def after_verified_identity(self, account_id: str, *, applied: bool) -> SignUpOutcome:
        """Apply the approval policy once an identity is (or may be) verified.

        A waiting application tells the administrators once, when its identity becomes
        verified. ``applied`` is false for a re-check that must not notify again.
        """
        account = await self._accounts.get_account(account_id)
        if account is None:
            return SignUpOutcome(account=None, waits_for_approval=False)
        if account.identity_verified and await approves_automatically(
            self._accounts, account.email, proven=account.email_proven
        ):
            approved = await self._accounts.approve_by_policy(
                account_id=account_id, actor_id=POLICY_ACTOR
            )
            if approved is not None:
                return SignUpOutcome(account=approved, waits_for_approval=False)
        waits = account.admission_status == "pending"
        if waits and applied and account.identity_verified:
            await self.notify_admins(account)
        return SignUpOutcome(account=account, waits_for_approval=waits)

    async def sign_in(self, identifier: str, password: str) -> SignedIn:
        """Check the password and open a server-side session.

        Raises:
            InvalidCredentials: Unknown identifier, wrong password, or an account
                without one.
            EmailNotVerified, AccountSuspended, AccountDeleted: The right password,
                an account that cannot sign in.
        """
        parsed = parse_identifier(identifier)
        login = await self._accounts.find_login(*parsed) if parsed is not None else None
        stored_hash = login.password_hash if login is not None else None
        if not await verify_password(password, stored_hash):
            raise InvalidCredentials(login.account.id if login is not None else None)
        assert login is not None and stored_hash is not None
        refuse_unusable_account(login.account)
        stored_hash = await self._current_hash(login, password, stored_hash)
        token = tokens.new_session_token()
        session_id = tokens.new_session_id()
        account = await self._accounts.create_session(
            session_id=session_id,
            account_id=login.account.id,
            token_hash=tokens.session_hash(token),
            ttl_s=local_session_ttl_s(),
            password_hash=stored_hash,
        )
        if account is None:
            # Suspended, or the password changed, between the check and now.
            raise InvalidCredentials(login.account.id)
        return SignedIn(
            token=token, account=await self.promote_if_listed(account), session_id=session_id
        )

    async def promote_if_listed(self, account: AccountRecord) -> AccountRecord:
        """Make an account administrator when its proven email is a configured admin address.

        An address accepted unproven, because email verification is off, does not count, so
        listing one cannot hand the console to whoever signs up with it first.
        """
        if not (account.email and account.email_proven) or account.is_admin:
            return account
        if account.email.lower() not in admin_emails():
            return account
        promoted = await self._accounts.promote_listed_admin(
            account_id=account.id, actor_id="admin-emails"
        )
        return promoted or account

    async def _current_hash(self, login: PasswordLogin, password: str, stored_hash: str) -> str:
        """The hash to open the session against, upgrading an outdated one.

        When a racing sign-in upgraded it first, the password is checked against the hash
        that one stored.
        """
        if not needs_rehash(stored_hash):
            return stored_hash
        new_hash = await hash_password(password)
        if await self._accounts.rehash_password(
            account_id=login.account.id, old_hash=stored_hash, new_hash=new_hash
        ):
            return new_hash
        current = await self._accounts.stored_password_hash(login.account.id)
        if current is None or not await verify_password(password, current):
            raise InvalidCredentials(login.account.id)
        return current

    async def open_email_link(self, token: str) -> EmailLink:
        """The verification or address-binding link a token is, spending nothing.

        The caller asks who follows it before :meth:`redeem_email_link`: the link proves
        the mailbox, not that its follower is the account's own.
        """
        if not tokens.looks_like_email_token(token):
            raise InvalidToken
        found = await self._accounts.open_email_token(token_hash=tokens.email_token_hash(token))
        if found is None:
            raise InvalidToken
        purpose, account_id = found
        if purpose == "reset_password":
            raise InvalidToken
        return EmailLink(purpose=purpose, account_id=account_id)

    async def password_matches(self, account_id: str, password: str) -> bool:
        """Whether ``password`` is the account's; ``False`` for an account without one."""
        return await verify_password(
            password, await self._accounts.stored_password_hash(account_id)
        )

    async def redeem_email_link(self, token: str) -> None:
        """Redeem a verification or address-binding link. Raises :class:`InvalidToken`."""
        if not tokens.looks_like_email_token(token):
            raise InvalidToken
        token_hash = tokens.email_token_hash(token)
        account_id = await self._accounts.verify_email(token_hash=token_hash)
        if account_id is not None:
            await self.after_verified_identity(account_id, applied=True)
            return
        binding = await self._accounts.bind_email(token_hash=token_hash)
        if binding is None:
            raise InvalidToken
        previous = binding.previous_email
        if previous and previous.lower() != binding.email.lower():
            self.send(
                AccountMail(
                    kind="email_changed", to=previous, details={"new_email": binding.email}
                ),
                binding.account_id,
            )
        await self.after_verified_identity(binding.account_id, applied=False)

    async def code_account(self, email: str) -> str | None:
        """The account a verification code typed with ``email`` would be for, or ``None``.

        The caller answers the same for an address that names no account.
        """
        login = await self._find(email)
        if login is None or login.account.status == "deleted":
            return None
        return login.account.id

    async def redeem_email_code(self, account_id: str, code: str) -> None:
        """Verify the account's address with the code its verification mail showed.

        The code is spent, superseded and expires with its link. After
        ``EMAIL_CODE_MAX_ATTEMPTS`` checks it matches nothing more, and after
        ``EMAIL_CODE_MAX_FAILURES`` wrong codes the account has none checked again.

        Raises:
            InvalidEmailCode: Wrong, expired, used or superseded, or checked too often.
            EmailCodeLinkOnly: Only the link proves the address
                (:meth:`_proven_by_link_alone`), or too many wrong codes.
        """
        if not tokens.looks_like_email_code(code):
            raise InvalidEmailCode
        account = await self._accounts.get_account(account_id)
        if (
            account is not None
            and account.email
            and await self._proven_by_link_alone(account.email)
        ):
            raise EmailCodeLinkOnly
        checked = await self._accounts.verify_email_code(
            account_id=account_id,
            code_hash=tokens.email_code_hash(account_id, code),
            max_attempts=EMAIL_CODE_MAX_ATTEMPTS,
            max_failures=EMAIL_CODE_MAX_FAILURES,
        )
        if checked == "exhausted":
            raise EmailCodeLinkOnly
        if checked != "matched":
            raise InvalidEmailCode
        await self.after_verified_identity(account_id, applied=True)

    async def resend_verification(self, email: str) -> None:
        """Mail a fresh verification link if the address has an unverified account."""
        login = await self._find(email)
        if (
            login is not None
            and login.account.status != "deleted"
            and login.account.email
            and not login.account.email_verified
        ):
            await self.mail_token(login.account.id, login.account.email, "verify_email")

    async def forgot_password(self, email: str) -> None:
        """Mail a reset link if the address has an account that is not deleted."""
        login = await self._find(email)
        if login is not None and login.account.status != "deleted" and login.account.email:
            await self.mail_token(login.account.id, login.account.email, "reset_password")

    async def reset_password(self, token: str, password: str) -> bool:
        """Set a new password from a reset link and end every session.

        Returns whether the address's holder took the account back
        (``PasswordReset.reclaimed``).
        """
        require_strong_password(password)
        if not tokens.looks_like_email_token(token):
            raise InvalidToken
        hashed = await hash_password(password)
        reset = await self._accounts.reset_password(
            token_hash=tokens.email_token_hash(token), password_hash=hashed
        )
        if reset is None:
            raise InvalidToken
        # The administrators hear of an application only when this reset verified it.
        await self.after_verified_identity(reset.account_id, applied=reset.verified_identity)
        if reset.reclaimed:
            account = await self._accounts.get_account(reset.account_id)
            if account is not None and account.email:
                self.send(AccountMail(kind="account_reclaimed", to=account.email), account.id)
        return reset.reclaimed

    async def _find(self, email: str) -> PasswordLogin | None:
        try:
            _display, normalized = normalize_email(email)
        except InvalidEmail:
            return None
        return await self._accounts.find_login("email", normalized)
