"""Persistence for local accounts, their sessions, emailed tokens and abuse counters.

Every method that changes an account or its admission bumps the account's one version in the same
transaction, and every administrator change writes its audit row there too.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal, Protocol

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from contextlib import AbstractAsyncContextManager
    from datetime import datetime, timedelta
    from typing import Any

    from cloud_agent.domain.accounts import AccountRecord, AccountValues, AdmissionEdit

EmailTokenPurpose = Literal["verify_email", "reset_password", "bind_email"]
#: What one check of a verification code came to: it matched and verified the
#: address; it did not (wrong, or no open code it could match); or the account
#: has entered too many wrong codes in its life to check one at all.
EmailCodeCheck = Literal["matched", "unmatched", "exhausted"]
IdentifierKind = Literal["email", "login_name", "phone"]
#: How a new account's email counts as verified without a link: accepted
#: because verification is off, or set by the deployment's operator.
EmailVerifiedBy = Literal["policy", "operator"]


@dataclass(frozen=True)
class PasswordLogin:
    """An account found by an identifier, with the hash a password is checked against.

    ``password_hash`` is ``None`` for an account without a password (one
    created with a phone code), which no password signs in to.
    """

    account: AccountRecord
    password_hash: str | None = field(repr=False)


@dataclass(frozen=True)
class ImportedIdentity:
    """One normalized sign-in identifier of an account copied from another service.

    ``verified`` means the other service proved it; it is recorded as the
    operator's, who vouched for the copy.
    """

    kind: IdentifierKind
    value: str
    verified: bool


@dataclass(frozen=True)
class SessionOwner:
    """The account a live session belongs to."""

    session_id: str
    account: AccountRecord
    #: When the session was opened: how recently its owner proved who they are.
    session_started_at: datetime | None = None


@dataclass(frozen=True)
class AdminActionResult:
    """An applied administrator action: the account after it, and what changed."""

    account: AccountRecord
    edit: AdmissionEdit


@dataclass(frozen=True)
class BrowserAccount:
    """One account signed in on a browser, through its own session."""

    account: AccountRecord
    session_id: str
    session_live: bool
    session_started_at: datetime | None = None


@dataclass
class BrowserState:
    """A browser the cookie names: its accounts, oldest first, and the active one."""

    id: str
    active_account_id: str | None
    accounts: list[BrowserAccount]

    def member(self, account_id: str | None) -> BrowserAccount | None:
        """The account's place on this browser, or ``None``."""
        return next((m for m in self.accounts if m.account.id == account_id), None)


class BrowserFull(Exception):
    """The browser already holds as many accounts as one browser may."""

    def __init__(self, limit: int) -> None:
        super().__init__(f"this browser already holds {limit} accounts")


@dataclass(frozen=True)
class EmailBinding:
    """An address a link proved, now the account's email, and the one it replaced."""

    account_id: str
    previous_email: str | None
    email: str


@dataclass(frozen=True)
class TerminationAttempt:
    """A cleanup attempt that was just counted on its termination record."""

    revision: int
    #: How the attempt before it ended, ``None`` for the first.
    last_outcome: str | None
    #: Since the record was opened, or opened again after it was closed.
    open_for: timedelta
    #: Since the operator was last told that it stays open, ``None`` for never.
    reported_for: timedelta | None


@dataclass(frozen=True)
class PasswordReset:
    """A password set from a reset link, and whether the link first verified the identity."""

    account_id: str
    verified_identity: bool
    #: The reset proved an address accepted unproven while verification was
    #: off: its holder took the account back from whoever claimed it, with
    #: the phone number and the sign-in provider link the claimant could
    #: still have signed in with, and the vendor sign-ins kept for its chats.
    reclaimed: bool = False


@dataclass(frozen=True)
class ErasureResult:
    """An erased account, the Agent rows deleted per table, and the objects left in the bucket."""

    account: AccountRecord
    deleted: dict[str, int]
    retained_archives: list[str]
    #: Its environment snapshots' objects, which no host learns to delete any more.
    retained_snapshots: list[str] = field(default_factory=list)
    #: What hosts removed from the pool may still hold, which nothing can delete from here: ``host``,
    #: ``sandboxes`` and ``environment_runs`` of each, both with ``id`` and ``container_name``.
    left_on_removed_hosts: list[dict[str, Any]] = field(default_factory=list)
    #: Teams it owned alone, deleted with it, and team environments it made,
    #: now its team owner's.
    deleted_teams: list[str] = field(default_factory=list)
    handed_environments: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class SignupDomain:
    """One allowlist row. A wildcard is stored without ``*.`` and matches subdomains."""

    domain: str
    is_wildcard: bool
    created_at: datetime
    created_by: str


class AccountBroadcasts(Protocol):
    """Administrator mail to accounts: snapshot, claim and outcomes."""

    async def broadcast_audience(self, *, statuses: list[str], admissions: list[str]) -> int:
        """How many accounts a broadcast to these states would reach now."""
        ...

    async def broadcast_audience_counts(self) -> list[dict[str, Any]]:
        """How many it would reach for each ``status`` and ``admission`` that has any."""
        ...

    async def create_broadcast(
        self,
        *,
        broadcast_id: str,
        subject: str,
        body_html: str,
        body_text: str,
        template_key: str | None,
        statuses: list[str],
        admissions: list[str],
        scheduled_at: datetime | None,
        created_by: str,
        admin_ip: str,
        request_key: str | None = None,
    ) -> int | None:
        """Create a scheduled broadcast with its recipients fixed now; how many.

        ``None``, with nothing created, when a broadcast has this ``request_key``.
        """
        ...

    async def broadcast_of_request(self, request_key: str) -> tuple[dict[str, Any], str] | None:
        """The broadcast created with this key and its plain text; ``None`` if there is none."""
        ...

    async def list_broadcasts(self, *, limit: int, offset: int) -> tuple[list[dict[str, Any]], int]:
        """Broadcasts, newest first, and how many there are."""
        ...

    async def broadcast_detail(
        self, *, broadcast_id: str, limit: int, offset: int
    ) -> tuple[dict[str, Any], list[dict[str, Any]], int] | None:
        """One broadcast with its body, a page of its recipients and their total.

        Those it failed for come first. ``None`` if the broadcast is unknown.
        """
        ...

    async def cancel_broadcast(
        self, *, broadcast_id: str, actor_id: str, admin_ip: str
    ) -> str | None:
        """Cancel a scheduled broadcast; its status after, or ``None`` if unknown.

        Only a broadcast still waiting to be sent can be cancelled; the status
        returned says what it is otherwise.
        """
        ...

    async def claim_due_broadcast(self) -> dict[str, Any] | None:
        """Claim one broadcast that is due, or whose sender stopped; ``None`` if none."""
        ...

    async def pending_broadcast_recipients(
        self, *, broadcast_id: str, limit: int
    ) -> list[dict[str, Any]]:
        """The next recipients still pending, with whether each may still be mailed."""
        ...

    async def hold_broadcast_claim(self, *, broadcast_id: str, claim_token: str) -> bool:
        """Refresh the claim if it is still this sender's; ``False`` once another took it."""
        ...

    async def record_broadcast_results(
        self,
        *,
        broadcast_id: str,
        claim_token: str,
        outcomes: list[tuple[str, str, str | None]],
    ) -> bool:
        """Record each handled recipient's ``(account_id, status, error)`` while the claim is this sender's.

        The claim is refreshed as it records; ``False`` (nothing recorded) once
        another sender took it over.
        """
        ...

    async def finish_broadcast(self, *, broadcast_id: str, claim_token: str) -> str | None:
        """Close a fully handled broadcast; its final status, or ``None`` if the claim was lost.

        The status is ``failed`` if nothing was sent and something failed. When
        the claim is no longer this sender's, its new holder closes it.
        """
        ...


class AccountTeams(Protocol):
    """Each account's teams, and a deleted account's teams handed on before erasure."""

    async def team_memberships(self, account_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
        """The active teams each listed account is in, owned ones first, with its role."""
        ...

    async def owned_teams(self, account_id: str) -> list[dict[str, Any]]:
        """The active teams the account owns, each with the members it can be handed to.

        Those are its other active members whose account may use Agent; the rest are counted.
        """
        ...

    async def transfer_owned_team(
        self, *, account_id: str, team_id: str, user_id: str, actor_id: str, admin_ip: str
    ) -> list[dict[str, Any]]:
        """Hand a deleted account's team to a member who may use Agent; the teams it still owns.

        The new owner takes the team as from the owner's own transfer: the
        team's pending links and requests are closed, its revision moves on,
        and the team's audit records the administrator who did it. The old
        owner stays a member until the account is erased.

        Raises:
            AccountTransitionRefused: ``invalid_transition`` for an account
                that is not deleted (or already erased), ``team_not_owned``
                for a team it does not own, ``not_a_member`` for someone not
                an active member of it, ``owner_not_admitted`` for a member
                whose account may not use Agent now.
        """
        ...


class LocalAccountRepository(AccountBroadcasts, AccountTeams, Protocol):
    """Accounts, sign-in credentials, sessions, browsers and the waiting list."""

    async def create_account(
        self,
        *,
        account_id: str,
        email: str,
        email_normalized: str,
        password_hash: str,
        user_name: str | None = None,
        email_verified_by: EmailVerifiedBy | None = None,
        tos_accepted: bool = False,
        purpose: str | None = None,
    ) -> bool:
        """Create an email-and-password account; ``False`` if the email is taken.

        The email starts unverified, or verified by ``policy`` (verification
        is off: accepted, not proven) or ``operator`` (made on the command
        line). ``purpose`` submits the Agent application at once, as a
        signup that waits for approval does; otherwise the account has not
        applied yet.
        """
        ...

    async def create_login_name_account(
        self, *, account_id: str, login_name: str, password_hash: str, user_name: str | None = None
    ) -> bool:
        """Create an account that signs in by login name; ``False`` if the name is taken."""
        ...

    async def create_phone_account(
        self,
        *,
        account_id: str,
        phone: str,
        user_name: str | None,
        tos_accepted: bool,
        purpose: str | None,
    ) -> bool:
        """Create an account proven by a phone code, without a password; ``False`` if taken."""
        ...

    async def import_account(
        self,
        *,
        account_id: str,
        identities: list[ImportedIdentity],
        password_hash: str | None,
        user_name: str | None,
        actor_id: str,
    ) -> bool:
        """Create an approved, imported account; ``False`` if any of its identifiers is taken.

        Created and approved in one audited transaction, so a run that stops
        part way leaves each account either absent or approved, never waiting.
        """
        ...

    async def create_provider_account(
        self, *, account_id: str, subject: str, identity_key: str
    ) -> bool:
        """Create an account proven by the identity provider, without a password.

        The identity is verified by ``provider``, so the account may sign in at
        once. The Terms are recorded as accepted: the button that starts the
        sign-in says that continuing accepts them. It has not applied for Agent
        use; approving it is the caller's choice. ``False`` if the provider
        account is linked to an account already.
        """
        ...

    async def find_provider_account(self, identity_key: str) -> AccountRecord | None:
        """The account linked to an identity provider account, deleted or not, or ``None``."""
        ...

    async def find_login(self, kind: IdentifierKind, normalized: str) -> PasswordLogin | None:
        """The account an identifier signs in to, with its password hash if it has one."""
        ...

    async def get_account(self, account_id: str) -> AccountRecord | None:
        """Return one account, or ``None``."""
        ...

    async def get_accounts(self, account_ids: list[str]) -> list[AccountRecord]:
        """Return the listed accounts that exist, in one read, in no set order."""
        ...

    async def accounts_by_email(self, emails: set[str]) -> list[AccountRecord]:
        """Return the accounts, closed ones too, that hold one of these lowercased addresses."""
        ...

    async def account_emails(self, account_ids: list[str]) -> dict[str, str]:
        """Return the email of each listed account that has one."""
        ...

    async def list_accounts(
        self,
        *,
        admission_status: str | None,
        limit: int,
        offset: int,
        account_status: str | None = None,
        query: str | None = None,
        sort: str = "created",
        team_id: str | None = None,
        is_admin: bool | None = None,
    ) -> tuple[list[AccountRecord], int]:
        """Return one page of accounts and the filtered total.

        ``sort`` is ``created`` (newest first, the default) or ``last_login``
        (most recently signed in first, never-signed-in last), as
        HybridInference's account list sorts. ``team_id`` keeps the team's
        active members only, ``is_admin`` the administrators or the others.
        """
        ...

    async def find_accounts(self, *, query: str, limit: int) -> list[AccountRecord]:
        """Return the newest accounts ``list_accounts`` finds for ``query``, without the total."""
        ...

    async def promote_listed_admin(self, *, account_id: str, actor_id: str) -> AccountRecord | None:
        """Make an account whose verified email is a configured admin address an administrator.

        HybridInference's ``ADMIN_EMAILS`` seed: the account is approved (when
        it is not yet) and granted administration, each audited as
        ``actor_id``, in one transaction. ``None`` when nothing changed: not
        active, no proven email (one accepted because verification is off
        does not count), already an administrator, or an earlier
        revocation's cleanup is still open.
        """
        ...

    async def set_locale(
        self, *, account_id: str, locale: str, chosen_at: datetime
    ) -> tuple[str | None, datetime | None]:
        """Store the interface language if it is the most recent choice; the one kept.

        A choice made earlier than the stored one (on another browser
        meanwhile) is not written, in the same statement as the comparison,
        so overlapping requests cannot leave the older choice.
        """
        ...

    async def account_counts(self) -> dict[str, int]:
        """Accounts per ``status:<s>``, ``admission:<a>`` and their pairs, and ``all``.

        A pair is keyed ``admission:<a>,status:<s>``: access withdrawn from an
        account that is still active is one, which no single state counts.
        """
        ...

    async def last_activity(self, account_ids: list[str]) -> dict[str, datetime]:
        """When each listed account last signed in, started a turn or made an audited change.

        An account with none of the three is left out.
        """
        ...

    async def same_name_accounts(self, account_ids: list[str]) -> dict[str, dict[str, Any]]:
        """The other accounts that have each listed account's name, for its review.

        Names are compared without case and with white space collapsed. Each
        listed account that shares its name maps to ``total``, how many others
        have it, and ``accounts``, the first :data:`SAME_NAME_LISTED` of them
        (administrators first) with the identifier each signs in with. An
        account without a name, or whose name no other account has, is left out.
        """
        ...

    async def issue_email_token(
        self,
        *,
        account_id: str,
        purpose: EmailTokenPurpose,
        token_hash: bytes,
        ttl_s: float,
        pending_email: str | None = None,
        pending_email_normalized: str | None = None,
        code_hash: bytes | None = None,
    ) -> None:
        """Store a new token, consuming every earlier open one of the same purpose.

        A ``bind_email`` token carries the address it will bind, which is what
        a link sent to that address proves. A ``verify_email`` token may carry
        ``code_hash``, the hash of the code its mail shows
        (:meth:`verify_email_code`).
        """
        ...

    async def consume_email_tokens(self, *, account_id: str, purpose: EmailTokenPurpose) -> None:
        """Consume every open token of one purpose: no link already sent for it works any more."""
        ...

    async def open_email_token(self, *, token_hash: bytes) -> tuple[EmailTokenPurpose, str] | None:
        """The purpose and account of an open token, or ``None``; nothing is consumed.

        Read before a link is redeemed, to ask who redeems it first; the
        redemption still decides single use.
        """
        ...

    async def verify_email(self, *, token_hash: bytes) -> str | None:
        """Consume a verification token and mark its email verified; its account id."""
        ...

    async def verify_email_code(
        self, *, account_id: str, code_hash: bytes, max_attempts: int, max_failures: int
    ) -> EmailCodeCheck:
        """Spend one check of the code of the account's open verification link; what it came to.

        A match consumes the link, and so its code, and marks the email
        verified, as following the link does. Every check counts, right or
        wrong, committed with it, and a code checked ``max_attempts`` times
        matches nothing more: its link still works. Only the link mailed last
        is open, so only its code can match.

        A wrong code also counts against the account, on its own row, where it
        outlasts the link and the sweep of expired links. Once the account has
        entered ``max_failures`` wrong codes, ``exhausted`` answers every check
        and no code is compared: a resend and a new day give no more guesses,
        and only a link proves the address.
        """
        ...

    async def bind_email(self, *, token_hash: bytes) -> EmailBinding | None:
        """Make a proven address the account's email; ``None`` for an unusable link.

        The address the token carries replaces the current email, verified,
        or becomes the account's first one. Reset links sent to the old
        address are consumed with it: the notice tells that address so.

        Raises:
            IdentifierTaken: Another account signs in with the address now.
                Nothing is consumed: the link stays usable once it is free.
        """
        ...

    async def reset_password(
        self, *, token_hash: bytes, password_hash: str
    ) -> PasswordReset | None:
        """Consume a reset token, set the password and end every session.

        The link proves control of the mailbox, so it verifies the email too;
        :attr:`PasswordReset.verified_identity` says whether that made the
        identity verified only now.

        An email accepted unproven while verification was off may have been
        claimed by someone other than its holder. The reset is the holder
        taking the account back (:attr:`PasswordReset.reclaimed`): what the
        claimant wrote goes with the claimant's password and sessions (the
        display name, language, Terms acceptance and application text), as do
        the phone number and the sign-in provider link, which would otherwise
        still sign the claimant in, and the vendor sign-ins kept for the
        account's chats, which would sign the holder's chats in to the
        claimant's vendor accounts. A pending application returns to not
        applied for the holder to make, and the reclaim is audited with the
        kinds of identity it removed and the agents whose kept sign-in it
        forgot. Decisions an administrator already made stay, as does the
        sign-in history, which records the claimant. A reset of an address
        already proven takes nothing: its phone, link and kept sign-ins are
        the holder's own.
        """
        ...

    async def rehash_password(self, *, account_id: str, old_hash: str, new_hash: str) -> bool:
        """Replace a hash made with older parameters, if it is still the stored one.

        Returns whether this call replaced it. ``False`` means another sign-in
        (or a password change) already did; the caller re-reads the stored hash.
        """
        ...

    async def stored_password_hash(self, account_id: str) -> str | None:
        """The account's current password hash, or ``None`` if it has no password."""
        ...

    async def change_password(
        self,
        *,
        account_id: str,
        expected_hash: str | None,
        new_hash: str,
        keep_session_id: str | None,
    ) -> bool:
        """Set a new password if the stored one is still the one the owner proved.

        ``expected_hash`` is the hash the current password was verified
        against, or ``None`` when the account had no password (a phone account
        confirming with a code). Every other session ends, as with a reset;
        ``keep_session_id`` stays signed in. Open reset links are consumed,
        and so are links to change the email, which whoever held the old
        password could have requested to an address of their own: each would
        be another way back in. ``False`` when the password changed meanwhile,
        or the account is no longer active.
        """
        ...

    async def bind_phone(self, *, account_id: str, phone: str) -> bool:
        """Bind a phone number proven by a code, to an active account without one.

        As HybridInference, binding never replaces or merges: an account that
        already has a different number keeps it (``False``), and so does one
        that is not active. The caller confirmed the owner: a number is
        another way into the account.

        Raises:
            IdentifierTaken: Another account signs in with the number.
        """
        ...

    async def link_provider(
        self, *, account_id: str, subject: str, identity_key: str, proven: bool = True
    ) -> bool:
        """Link an identity provider account its token proved to an active account without one.

        As a phone binding, linking never replaces or merges: an account linked
        to another provider account keeps it (``False``), and so does one that
        is not active. An account the same person closed gives its link up
        where ``domain.accounts.keeps_provider_link`` allows it.

        Raises:
            ProviderLinkTaken: Another account is linked to the provider
                account and keeps it.
            IdentifierTaken: Another account was linked to it meanwhile.
        """
        ...

    async def unlink_provider(self, *, account_id: str, keep_session_id: str | None) -> str:
        """Remove the account's identity provider link; what happened, as one word.

        ``unlinked``; ``not_linked`` when it has none; ``not_accepted`` when
        its last review turned it down or withdrew it, so that its owner
        cannot start over with the link; ``last_method`` when it
        would be left with no other way to sign in (a phone, or a password with
        a login name or a verified email); ``unavailable`` when it is not
        active. Every other session ends, as with a password change: a session
        the provider opened cannot be told from the rest, and unlinking is
        what an owner does when that account is no longer theirs alone.
        ``keep_session_id`` stays signed in. The caller confirmed the owner.
        """
        ...

    async def remove_phone(self, *, account_id: str, keep_session_id: str | None) -> str:
        """Remove the account's phone number; what happened, as one word.

        ``removed``; ``not_bound`` when it has none; ``not_accepted`` as for
        unlinking; ``last_method`` when it
        would be left with no other way to sign in (the provider link, or a
        password with a login name or a verified email); ``unavailable`` when
        it is not active. Every other session ends, as when the provider is
        unlinked: a session the number's codes opened cannot be told from the
        rest, and an owner removes a number that may no longer be theirs
        alone. ``keep_session_id`` stays signed in. The caller confirmed the
        owner.
        """
        ...

    async def identifier_owner(self, kind: str, normalized: str) -> str | None:
        """The account an identifier belongs to, or ``None``."""
        ...

    async def create_session(
        self,
        *,
        session_id: str,
        account_id: str,
        token_hash: bytes,
        ttl_s: float,
        password_hash: str | None = None,
        phone: str | None = None,
        provider_key: str | None = None,
    ) -> AccountRecord | None:
        """Open a session if the account may still sign in with the proof it gave.

        The proof is exactly one of: the password hash the sign-in verified
        (still the stored one), the phone number whose code it spent (still
        the account's), or the identity provider link its token named (still
        linked to it). The account row is share-locked, so a suspension,
        deletion, password change or unlinking that commits first is seen
        here, and one that starts later waits for this session to exist before
        it revokes every session.
        """
        ...

    async def revoke_session(self, token_hash: bytes, *, reason: str) -> None:
        """End one session."""
        ...

    async def browser_state(self, token_hash: bytes) -> BrowserState | None:
        """The live browser a cookie names, with every account signed in on it."""
        ...

    async def create_browser(self, *, browser_id: str, token_hash: bytes, ttl_s: float) -> None:
        """Start a browser with no account yet."""
        ...

    async def attach_browser_account(
        self,
        *,
        browser_id: str,
        account_id: str,
        session_id: str,
        max_accounts: int,
        new_token_hash: bytes,
        ttl_s: float,
    ) -> bool:
        """Add a fresh session to a live browser, make its account active and rotate the cookie.

        A session the account already held here is revoked: its place is
        taken. ``False`` when the browser has ended meanwhile; the caller then
        starts a new one.

        Raises:
            BrowserFull: The browser already holds ``max_accounts`` other accounts.
        """
        ...

    async def set_browser_active(self, *, browser_id: str, account_id: str) -> bool:
        """Make a signed-in account the browser's active one; ``False`` if it is not here."""
        ...

    async def detach_browser_account(self, *, browser_id: str, account_id: str) -> int | None:
        """Sign one account out of a browser; how many remain, or ``None`` if it was not here.

        The browser itself ends with its last account, in the same
        transaction, so a sign-in in another tab cannot land in between.
        """
        ...

    async def revoke_browser(self, *, browser_id: str) -> None:
        """Sign every account out of a browser and end it.

        The browser row first, then its sessions: the order a sign-in and a
        deletion take (each after its account row, which this never waits
        for), so signing out everywhere cannot deadlock against either.
        """
        ...

    async def submit_application(
        self, *, account_id: str, purpose: str
    ) -> tuple[AccountRecord, bool]:
        """Apply, or resubmit after a rejection or revocation; repeating pending is a no-op.

        Resubmitting keeps who decided before (``reviewed_by``). The flag says whether
        this call made the application pending.
        """
        ...

    async def apply_admin_action(
        self,
        *,
        account_id: str,
        action: str,
        reason: str | None,
        expected_version: int,
        actor_id: str,
        actor_account_id: str | None,
        admin_ip: str,
    ) -> AdminActionResult:
        """Apply one administrator action and audit it, at the version the admin read.

        Refused (``listed_admin_address``) for what the configured
        administrator address list would grant back, checked on the locked
        account, so every caller is held to it.
        """
        ...

    async def approve_by_policy(self, *, account_id: str, actor_id: str) -> AccountRecord | None:
        """Approve a verified, active account the signup policy admits; ``None`` if it may not.

        The automatic counterpart of an administrator's approval, in its own
        audited transaction: refused (``None``) unless the account is active,
        verified, never decided on before and has no open termination.
        """
        ...

    async def set_account_values(
        self,
        *,
        account_id: str,
        values: AccountValues,
        expected_version: int,
        actor_id: str,
        actor_account_id: str | None,
        admin_ip: str,
        note: str | None = None,
    ) -> AccountRecord:
        """Set the values that are in ``values``, together; ``note`` says why in the audit record.

        Only those that differ are changed and recorded; where none does, the account and its
        version stay as they are. A deleted account keeps its values in case it is resumed; an
        erased one keeps nothing, so every value is refused.
        """
        ...

    async def running_turn_exceptions_exist(self) -> bool:
        """Whether any account has a cap on running turns of its own."""
        ...

    async def delete_own_account(
        self, *, account_id: str, expected_version: int, admin_ip: str
    ) -> AccountRecord:
        """Delete the caller's account at the version its owner confirmed.

        Raises:
            AccountVersionConflict: It changed after the owner confirmed.
            SelfDeleteRefused: An administrator, or not active.
        """
        ...

    async def erase_account(
        self,
        *,
        account_id: str,
        actor_id: str,
        actor_account_id: str | None,
        admin_ip: str,
    ) -> ErasureResult:
        """Erase a deleted account and all its Agent data; its id stays as a tombstone.

        Refused (``erase_blocked``) until the account is deleted, its
        termination is acknowledged, none of its turns is queued, running or
        resident and every sandbox it owns is deleted, or left on a host that
        was removed from the pool, or when erasing would
        touch another owner's row; (``host_cleanup_pending``) while a host
        still has to clean up one of its environment runs, or may hold a
        container one of its sandboxes left there when it moved
        (:func:`cloud_agent.application.account_erasure.erase_account` asks it); and
        (``team_transfer_required``) while it owns a team other members use.
        Then, in one transaction, its teams are settled and every row of its
        Agent data goes (:mod:`cloud_agent.storage._sql.local_erasure`), with
        its identifiers (freed for new accounts), password, sessions,
        browsers, links, codes, sign-in events and mail recipients. The
        account row stays, erased: it signs in nowhere and cannot be resumed,
        and its id never names anything again. The admin audit trail keeps
        every row about it, with the names they were written with, and a
        fresh row records the erasure.

        Raises:
            SandboxCopiesHeld: Only containers that moved sandboxes left are in the way: every
                row could be erased, and none was.
            AccountTransitionRefused: The codes above.
        """
        ...

    async def record_no_copies(
        self, *, account_id: str, closed_at: datetime, host: str, sandboxes: Collection[str]
    ) -> None:
        """Note that ``host`` confirmed holding no container of the account's ``sandboxes``.

        Erasure does not ask it about them again until they were on it again. Does nothing once the
        account was reopened after ``closed_at``: a sandbox may have moved there after the answer.
        """
        ...

    async def hit_rate_limit(
        self, *, bucket: str, key_hash: bytes, window_s: int, limit: int
    ) -> float:
        """Count one attempt; seconds until the window reopens if over ``limit``, else 0."""
        ...

    def termination_lock(self, account_id: str) -> AbstractAsyncContextManager[bool]:
        """Hold the account's termination lock for a whole pass; ``False`` if another holds it.

        Session-level, on a connection kept for the pass, so it spans the host
        calls between the pass's transactions. At most
        :data:`TERMINATION_CONCURRENCY` passes hold one at a time, so the
        queries a pass makes on other connections always find one free. The
        lock is released however the pass ends, cancellation included, and a
        connection whose release is uncertain is reset or closed rather than
        returned to the pool holding it.
        """
        ...

    async def reopen_termination(self, account_id: str) -> bool:
        """Open (or reopen) a termination at the account's version, if it has no access.

        For work that outlived a pass: a terminal opened by a request admitted
        before the revocation. The open record is what the enforcement pass
        retries, and what keeps re-approval waiting until it is cleaned up.
        Each reopen bumps the record's revision, so a pass already under way,
        which read the earlier revision, cannot close it.
        """
        ...

    async def open_terminations(self, *, limit: int) -> list[tuple[str, int]]:
        """Cleanups not yet acknowledged that are due again, as ``(account, generation)``.

        One open for more than ten minutes is due less and less often, down to every ten
        minutes; reopening it makes it due at once. Never attempted first, then the longest
        since their last attempt, so one that keeps failing takes its turn behind the others.
        """
        ...

    async def begin_termination_attempt(
        self, *, account_id: str, generation: int
    ) -> TerminationAttempt | None:
        """Count one cleanup attempt before it starts; ``None`` without such a record.

        Counted at the start, so an attempt that hangs, fails or is cut off counts too.
        """
        ...

    async def note_termination_reported(self, *, account_id: str, generation: int) -> None:
        """Note that the operator was told now that this record stays open."""
        ...

    async def record_termination_attempt(
        self, *, account_id: str, generation: int, revision: int, complete: bool, outcome: str
    ) -> bool:
        """Record how an attempt ended; close the record only at the revision the pass read.

        The comparison is made under the row's lock in the UPDATE itself, so a
        reopen that commits first is seen here and a later one reopens a
        closed record. Returns whether the record is now closed.
        """
        ...

    async def accounts_with_ended_access(self, *, limit: int) -> list[str]:
        """Accounts without Agent use that still have queued, running or resident work."""
        ...

    async def reserve_phone_code(
        self,
        *,
        phone_hash: bytes,
        purpose: str,
        account_id: str | None,
        challenge_id: str,
        code_hash: bytes,
        expire_s: int,
        cooldown_s: int,
        limits: Sequence[tuple[str, int, int]],
    ) -> int | None:
        """Reserve an inactive code; seconds to wait if the number may not be sent one yet.

        ``limits`` are the number's own ``(bucket, window_s, limit)`` counters. Only a
        request past the cooldown counts, in the reservation's transaction, and it counts
        whether or not the code will be sent, so a limit never tells who has an account.
        One over a limit leaves the open code usable.

        ``None`` refuses the request outright: the account it names is gone,
        deleted or (for an account purpose) not active. Any earlier open code
        for the same (number, purpose, account) is replaced.
        """
        ...

    async def activate_phone_code(self, challenge_id: str) -> bool:
        """Activate only the code whose message the provider accepted."""
        ...

    async def invalidate_phone_code(self, challenge_id: str) -> None:
        """Make a code that was not sent, or not eligible, unusable, without touching a newer one.

        The row stays, inactive and spent, so it still counts toward the
        number's cooldown: a request answers the same whether or not the
        number has an account, as HybridInference's attempts table makes it.
        """
        ...

    async def phone_code_requested(self, phone_hash: bytes) -> bool:
        """Whether a code asked for this number, sent or not, has not expired yet."""
        ...

    async def consume_phone_code(
        self,
        *,
        phone_hash: bytes,
        purpose: str,
        account_id: str | None,
        code_hash: bytes,
        max_attempts: int,
    ) -> bool:
        """Spend one check of the open code; whether it matched (and is now consumed).

        The attempt counts whether or not it matches, committed with the check.
        """
        ...

    async def record_account_audit(
        self,
        *,
        action: str,
        actor_id: str,
        admin_ip: str,
        account_id: str | None,
        details: dict[str, Any],
    ) -> None:
        """One audit row for an account event that is not an administrator action."""
        ...

    async def admin_emails(self) -> list[str]:
        """The verified emails of every active local administrator."""
        ...

    async def record_login_event(
        self,
        *,
        account_id: str | None,
        method: str,
        identifier: str,
        outcome: str,
        failure_reason: str | None,
        ip: str,
        user_agent: str | None,
    ) -> None:
        """Record one sign-in attempt. The identifier is as normalized, never a password."""
        ...

    async def login_events(self, *, account_id: str, limit: int) -> list[dict[str, Any]]:
        """An account's most recent sign-in events, newest first."""
        ...

    async def login_events_before(self, before: datetime) -> tuple[int, datetime | None]:
        """How many sign-in events are older than ``before``, and when the oldest of all was."""
        ...

    async def purge_login_events_before(
        self, before: datetime, *, actor_id: str, admin_ip: str
    ) -> int:
        """Delete everyone's sign-in events older than ``before``; how many were deleted."""
        ...

    async def purge_login_events(self, *, account_id: str) -> int:
        """Delete the sign-in events of one account; how many were deleted.

        Also those recorded under one of its identifiers alone.
        """
        ...

    async def list_signup_domains(self) -> list[SignupDomain]:
        """Every allowed domain, alphabetically."""
        ...

    async def add_signup_domain(
        self, *, domain: str, is_wildcard: bool, actor_id: str, admin_ip: str
    ) -> bool:
        """Allow a domain; ``False`` if it is already listed."""
        ...

    async def remove_signup_domain(
        self, *, domain: str, is_wildcard: bool, actor_id: str, admin_ip: str
    ) -> bool:
        """Remove a domain; ``False`` if it was not listed."""
        ...

    async def signup_domain_policy(self, domain: str) -> tuple[bool, bool]:
        """``(allowlist is empty, domain is allowed)`` in one read.

        Exact rows match the domain; wildcard rows match any subdomain of
        theirs, never the bare domain itself.
        """
        ...

    async def setup_code(self, candidate: str) -> str | None:
        """The pending setup code, created from ``candidate`` on first sight; ``None`` once done.

        Setup creates the first administrator. A database that already has
        one is set up: the marker is written on sight, so an upgrade, or an
        administrator the operator made with the command line, never shows
        the setup page. Unlike HybridInference, sign-up is not refused while
        setup is pending: a signed-up account is never an administrator here,
        so it cannot take the deployment, and it does not close setup either.
        """
        ...

    async def setup_pending(self) -> bool:
        """Whether first-run setup is still open, without writing anything."""
        ...

    async def complete_setup(
        self,
        *,
        account_id: str,
        login_name: str,
        password_hash: str,
        user_name: str | None,
        admin_ip: str,
    ) -> AccountRecord | None:
        """Create the first administrator and close setup, atomically; ``None`` if already done.

        Raises:
            IdentifierTaken: The login name already signs in to an account.

        The account signs in by login name and is verified, approved and an
        administrator. Of two concurrent requests with the right code exactly
        one succeeds: both take the setup lock and re-check it is pending.
        """
        ...
