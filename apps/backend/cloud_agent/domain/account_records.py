"""What the account store answers with, and the words its arguments take.

The account itself, its states and the decisions on it are in :mod:`cloud_agent.domain.accounts`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from datetime import datetime, timedelta

    from cloud_agent.domain.accounts import AccountRecord, AdmissionEdit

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
