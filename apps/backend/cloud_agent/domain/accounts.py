"""Local accounts and the Agent waiting list: states, decisions and admin transitions.

Identity (who signs in) and admission (whether they may use Agent) are separate. An identity is
verified when it has no unverified email and at least one verified sign-in identity; the database
computes that in ``agent_local_account_access``, never derive it again here.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, TypedDict, get_args

if TYPE_CHECKING:
    from datetime import datetime

AccountStatus = Literal["active", "suspended", "deleted"]
AdmissionStatus = Literal["not_applied", "pending", "approved", "rejected", "revoked"]
#: Whether an account may use Agent and, when not, the first reason an administrator acts on.
AccountStanding = Literal["active", "suspended", "deleted", "access_withdrawn", "no_access"]
AdminAction = Literal[
    "approve",
    "reject",
    "revoke",
    "suspend",
    "restore",
    "grant_admin",
    "revoke_admin",
    "delete",
    "resume",
]

#: Changes a signed-in owner confirms with a code, sent only to the account's own number.
PhoneOwnerPurpose = Literal[
    "delete_account",
    "bind_email",
    "set_password",
    "link_provider",
    "unlink_provider",
    "remove_phone",
]
#: What a phone code may be asked for.
PhonePurpose = Literal["signup", "login", "bind", PhoneOwnerPurpose]
PHONE_OWNER_PURPOSES: frozenset[str] = frozenset(get_args(PhoneOwnerPurpose))
#: Purposes only a signed-in account may spend a code on, which must still be active then.
PHONE_ACCOUNT_PURPOSES = PHONE_OWNER_PURPOSES | {"bind"}

#: The columns enforce these.
MAX_PURPOSE_CHARS = 2000
MAX_REASON_CHARS = 2000

#: The highest cap on one account's running turns, as the ``turns.max_running_per_user`` setting's.
MAX_RUNNING_TURNS = 10_000

#: Refused while an earlier revocation's cleanup is still open.
ACCESS_GRANTING_ACTIONS = frozenset({"approve", "grant_admin"})


class AccountNotFound(LookupError):
    """No local account has that id."""


class AccountVersionConflict(Exception):
    """The account changed after the administrator read it."""

    def __init__(self, current_version: int) -> None:
        super().__init__(f"account is at version {current_version}")


class AccountTransitionRefused(Exception):
    """The action does not apply to the account in its current state."""

    def __init__(self, message: str, *, code: str = "invalid_transition") -> None:
        super().__init__(message)
        self.code = code


#: How many names a refusal gives before it only counts the rest.
_LISTED_MAX = 5


def listed(values: list[str]) -> str:
    """The first few of ``values`` in words, and how many more there are."""
    shown = ", ".join(values[:_LISTED_MAX])
    more = len(values) - _LISTED_MAX
    return shown + (f" and {more} more" if more > 0 else "")


class SandboxCopiesHeld(AccountTransitionRefused):
    """Servers in the pool may still hold containers of the account's sandboxes."""

    def __init__(self, copies: dict[str, list[str]], closed_at: datetime) -> None:
        #: The sandboxes each server is to be asked about.
        self.copies = copies
        #: When the account was closed. No sandbox moves while it stays closed.
        self.closed_at = closed_at
        super().__init__(
            f"Servers may still hold files of the account: {', '.join(sorted(copies))}.",
            code="host_cleanup_pending",
        )


class WaitlistNotResubmittable(Exception):
    """An approved account has nothing to apply for."""


class IdentifierTaken(Exception):
    """An email, login name or phone number already signs in to another account."""


#: ``until_deleted``: its owner frees it by deleting the account. ``in_use``: by unlinking it there.
#: ``not_accepted``: its last review turned it down, so its owner cannot unlink it there either.
#: ``out_of_use``: the account is closed or suspended, and only an administrator can help.
ProviderLinkKept = Literal["until_deleted", "in_use", "not_accepted", "out_of_use"]


class ProviderLinkTaken(IdentifierTaken):
    """The provider account is linked to another account, which keeps it for ``reason``."""

    def __init__(self, reason: ProviderLinkKept) -> None:
        """Keep the reason, which says how the person gets the link free."""
        super().__init__(reason)
        self.reason = reason


class SelfDeleteRefused(Exception):
    """The account may not delete itself (an administrator), or changed meanwhile."""


@dataclass(frozen=True)
class AccountRecord:
    """One local account with its sign-in and admission state, never its hash."""

    id: str
    email: str | None
    email_verified: bool
    status: AccountStatus
    is_admin: bool
    version: int
    created_at: datetime
    admission_status: AdmissionStatus
    purpose: str
    review_reason: str | None
    submitted_at: datetime | None
    reviewed_at: datetime | None
    identity_verified: bool = False
    login_name: str | None = None
    phone: str | None = None
    has_password: bool = False
    user_name: str | None = None
    admin_note: str | None = None
    suspension_message: str | None = None
    last_login_at: datetime | None = None
    deleted_at: datetime | None = None
    erased_at: datetime | None = None
    locale: str | None = None
    locale_chosen_at: datetime | None = None
    reviewed_by: str | None = None
    #: Proven by a link sent to it, or set by the operator, not merely accepted because email
    #: verification is off.
    email_proven: bool = False
    #: ``<issuer> <subject>`` of the linked identity provider account.
    provider_key: str | None = None
    #: The verified email the provider named at the last successful sign-in. Shown to
    #: administrators; it proves nothing here, and nothing is matched by it.
    provider_email: str | None = None
    #: Its owner signed in with it. Not so for one a model setup made, until they first do.
    provider_proven: bool = True
    #: ``None`` applies the deployment's cap; ``0`` is no limit.
    max_running_turns: int | None = None

    @property
    def label(self) -> str:
        """The name the account signs in with: its email, else login name, else phone."""
        return self.email or self.login_name or self.phone or self.id

    @property
    def admin_label(self) -> str:
        """:attr:`label` for administrators, who read the provider's email, marked, not an id."""
        if self.label == self.id and self.provider_email:
            return f"{self.provider_email} (via sign-in provider)"
        return self.label


class AccountValues(TypedDict, total=False):
    """What administrators set on an account besides its access. In a change, one left out stays."""

    admin_note: str | None
    #: Shown to a suspended account at sign-in.
    suspension_message: str | None
    #: As ``AccountRecord.max_running_turns``.
    max_running_turns: int | None


@dataclass(frozen=True)
class AdmissionEdit:
    """What one admin action writes."""

    account_status: AccountStatus
    is_admin: bool
    admission_status: AdmissionStatus
    review_reason: str | None
    reviewed: bool
    ends_access: bool


def permissions_for(record: AccountRecord) -> list[str]:
    """The Agent permissions an account currently holds.

    The admin flag alone grants nothing: a revoked or suspended admin loses the console too.
    """
    if not (
        record.identity_verified
        and record.status == "active"
        and record.admission_status == "approved"
    ):
        return []
    return ["agent.use", "agent.admin"] if record.is_admin else ["agent.use"]


def may_sign_in(record: AccountRecord) -> bool:
    """Whether the account may hold a session: verified, and neither suspended nor deleted."""
    return record.identity_verified and record.status == "active"


def account_standing(record: AccountRecord) -> AccountStanding:
    """Whether the account may use Agent now, and if not, why."""
    if record.status != "active":
        return record.status
    if permissions_for(record):
        return "active"
    return "access_withdrawn" if record.admission_status == "revoked" else "no_access"


def keeps_a_way_in(record: AccountRecord, *, without: Literal["phone", "provider"]) -> bool:
    """Whether the account could still sign in once its phone, or its provider link, is gone."""
    if record.has_password and (
        record.login_name is not None or (record.email is not None and record.email_verified)
    ):
        return True
    if without == "phone":
        return record.provider_key is not None and record.provider_proven
    return record.phone is not None


def accepted_at_review(record: AccountRecord) -> bool:
    """Whether no administrator turned the account down, or withdrew it, at its last review.

    One that was keeps its phone number and its provider link: freed, either could open a new
    account, which the deployment may approve on its own.
    """
    # A review outlasts applying again. Closing an approved account writes one in its owner's name.
    return record.admission_status == "approved" or record.reviewed_by in (
        None,
        f"self:{record.id}",
    )


def keeps_provider_link(
    record: AccountRecord, *, self_closed: bool, has_work: bool
) -> ProviderLinkKept | None:
    """Why the account keeps its provider link when another account of the same person asks for it.

    ``None`` lets the link move: the owner closed the account, only the link can sign in to it, and
    it holds no work that would be out of reach afterwards. An account an administrator closed, or
    did not accept at its last review (:func:`accepted_at_review`), keeps its link, so that its
    owner cannot start over with it.
    """
    accepted = accepted_at_review(record)
    only_the_link = not (record.email or record.login_name or record.phone)
    can_go = accepted and only_the_link and not has_work
    if record.status == "active":
        if not accepted:
            return "not_accepted"
        # An administrator cannot delete their own account.
        return "until_deleted" if can_go and not record.is_admin else "in_use"
    return None if can_go and self_closed and record.status == "deleted" else "out_of_use"


def _refuse(message: str, code: str = "invalid_transition") -> AccountTransitionRefused:
    return AccountTransitionRefused(message, code=code)


def _approve(record: AccountRecord, _reason: str | None) -> AdmissionEdit:
    if not record.identity_verified:
        raise _refuse("Only an account with a verified sign-in identity can be approved.")
    if record.status != "active":
        raise _refuse("Restore the account before approving it.")
    if record.admission_status == "approved":
        raise _refuse("The account is already approved.")
    return AdmissionEdit("active", record.is_admin, "approved", None, True, False)


def _reject(record: AccountRecord, reason: str | None) -> AdmissionEdit:
    if record.admission_status != "pending":
        raise _refuse("Only a pending application can be rejected.")
    return AdmissionEdit(record.status, False, "rejected", reason, True, False)


def _revoke(record: AccountRecord, reason: str | None) -> AdmissionEdit:
    if record.admission_status != "approved":
        raise _refuse("Only approved access can be revoked.")
    return AdmissionEdit(record.status, False, "revoked", reason, True, True)


def _suspend(record: AccountRecord, reason: str | None) -> AdmissionEdit:
    # Approved access becomes revoked, so restoring the account never brings Agent use back without
    # a fresh approval.
    if record.status == "deleted":
        raise _refuse("A closed account cannot be suspended.")
    if record.status != "active":
        raise _refuse("The account is already suspended.")
    if record.admission_status == "approved":
        return AdmissionEdit("suspended", False, "revoked", reason, True, True)
    return AdmissionEdit("suspended", False, record.admission_status, None, False, True)


def _restore(record: AccountRecord, _reason: str | None) -> AdmissionEdit:
    if record.status != "suspended":
        raise _refuse("Only a suspended account can be restored.")
    return AdmissionEdit("active", False, record.admission_status, None, False, False)


def _grant_admin(record: AccountRecord, _reason: str | None) -> AdmissionEdit:
    if record.is_admin:
        raise _refuse("The account is already an administrator.")
    if not (
        record.identity_verified
        and record.status == "active"
        and record.admission_status == "approved"
    ):
        raise _refuse("Administration can be granted only to a verified, active, approved account.")
    return AdmissionEdit("active", True, "approved", None, False, False)


def _revoke_admin(record: AccountRecord, _reason: str | None) -> AdmissionEdit:
    if not record.is_admin:
        raise _refuse("The account is not an administrator.")
    return AdmissionEdit(record.status, False, record.admission_status, None, False, False)


def deletion_edit(record: AccountRecord) -> AdmissionEdit:
    """What deleting an active or suspended account writes, by its owner or an admin.

    The account keeps its data, and an administrator can resume it. Approved access becomes revoked,
    so resuming never brings Agent use back without a fresh approval.
    """
    if record.status == "deleted":
        raise _refuse("The account is already closed.")
    admission = "revoked" if record.admission_status == "approved" else record.admission_status
    reviewed = record.admission_status == "approved"
    return AdmissionEdit("deleted", False, admission, None, reviewed, True)


def _delete(record: AccountRecord, _reason: str | None) -> AdmissionEdit:
    return deletion_edit(record)


def _resume(record: AccountRecord, _reason: str | None) -> AdmissionEdit:
    if record.status != "deleted":
        raise _refuse("Only a closed account can be reopened.")
    if record.erased_at is not None:
        raise _refuse("An erased account cannot be reopened. Create a new account instead.")
    if not (record.email or record.login_name or record.phone or record.provider_key):
        raise _refuse(
            "This account has no way to sign in any more: its owner linked its sign-in "
            "provider to another account."
        )
    return AdmissionEdit("active", False, record.admission_status, None, False, False)


_TRANSITIONS = {
    "approve": _approve,
    "reject": _reject,
    "revoke": _revoke,
    "suspend": _suspend,
    "restore": _restore,
    "grant_admin": _grant_admin,
    "revoke_admin": _revoke_admin,
    "delete": _delete,
    "resume": _resume,
}

#: What an administrator may not do to their own account; the deployment's ADMIN_TOKEN can.
_SELF_LOCKOUT = frozenset({"suspend", "revoke", "revoke_admin", "delete"})


def require_actor_admin(actor: AccountRecord | None) -> None:
    """Refuse an action whose acting account is no longer an administrator.

    Checked under the actor's row lock in the action's own transaction, so an administrator demoted
    while their request was in flight changes nothing.
    """
    if actor is None or "agent.admin" not in permissions_for(actor):
        raise _refuse("Your administrator access has ended.", code="actor_not_admin")


def plan_admin_action(
    record: AccountRecord, action: str, *, reason: str | None, actor_account_id: str | None
) -> AdmissionEdit:
    """Decide what ``action`` does to ``record`` (read under its row lock), or refuse it.

    ``actor_account_id`` is ``None`` for the deployment's infrastructure token.
    """
    transition = _TRANSITIONS.get(action)
    if transition is None:
        raise _refuse(f"Unknown action {action!r}.")
    if actor_account_id == record.id and action in _SELF_LOCKOUT:
        raise _refuse("Administrators cannot take their own access away.", code="self_lockout")
    return transition(record, reason)


def plan_self_deletion(record: AccountRecord) -> AdmissionEdit:
    """What an owner deleting their own account writes, or the refusal.

    An administrator cannot: the deployment must not lose its last one this way.
    """
    if record.is_admin:
        raise SelfDeleteRefused("An administrator account cannot delete itself.")
    if record.status != "active":
        raise SelfDeleteRefused("Only an active account can be deleted by its owner.")
    return deletion_edit(record)


def plan_waitlist_submission(record: AccountRecord) -> bool:
    """Whether submitting changes the application; ``False`` for an idempotent repeat."""
    if record.admission_status == "approved":
        raise WaitlistNotResubmittable
    return record.admission_status != "pending"


UNDONE_BY_ADMIN_LIST = frozenset({"revoke_admin", "revoke", "reject"})


def kept_admin_by_list(record: AccountRecord, listed: set[str]) -> bool:
    """Whether the administrator address list makes the account one at each sign-in."""
    return bool(record.email_proven and record.email and record.email.lower() in listed)


def refuse_undone_by_admin_list(record: AccountRecord, action: str, listed: set[str]) -> None:
    """Refuse withdrawing what the administrator address list would grant back at sign-in."""
    if action in UNDONE_BY_ADMIN_LIST and kept_admin_by_list(record, listed):
        raise AccountTransitionRefused(
            "This account's email is under Always administrators (Admin → Settings → "
            "Sign-in), which makes it an administrator again when it signs in. Remove the "
            "address from that list first, or suspend the account.",
            code="listed_admin_address",
        )
