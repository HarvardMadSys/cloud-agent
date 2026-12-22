"""Wire models for local accounts, the waiting list and their administration.

Request models forbid unknown fields: a body cannot carry a status, an admin
flag or a version the route did not ask for.
"""

from __future__ import annotations

from datetime import datetime  # noqa: TC003 — Pydantic resolves annotations at runtime.
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cloud_agent.domain.accounts import (
    MAX_PURPOSE_CHARS,
    MAX_REASON_CHARS,
    MAX_RUNNING_TURNS,
    AdminAction,
)
from cloud_agent.schemas._datetimes import (
    UtcDatetime,  # noqa: TC001 — Pydantic resolves annotations at runtime.
)

#: Longer than any address RFC 5321 allows; the validator decides the rest.
_EMAIL_MAX_CHARS = 320
#: Bounds hashing work before the policy runs.
_PASSWORD_MAX_CHARS = 1024
#: An emailed token is 43 characters; anything far longer is not one.
_TOKEN_MAX_CHARS = 128
#: A phone number as typed, before it is normalized.
_PHONE_MAX_CHARS = 32
_CODE_PATTERN = r"^[0-9]{6}$"
#: HybridInference's display name: 2-50 characters once trimmed.
_USER_NAME = r"^\S(.{0,48}\S)?$"


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PhoneAuthConfig(BaseModel):
    """Phone sign-in as the forms need it."""

    enabled: bool
    default_country_code: str = ""
    allowed_prefixes: list[str] = Field(default_factory=list)


class SignInProviderOffer(BaseModel):
    """The identity provider the sign-in pages offer: the name its button shows."""

    name: str


class AuthConfigResponse(BaseModel):
    """Whether this deployment offers sign-up, and its sign-in provider. Public; no secret."""

    signup_enabled: bool
    #: The provider the sign-in page offers, as in ``AuthOptionsResponse``. It is
    #: here too so the web server can render the sign-in page with it, instead of
    #: the page growing a line once the browser reads the options (#1679).
    sign_in_provider: SignInProviderOffer | None = None


class AuthOptionsResponse(BaseModel):
    """What this deployment's account pages offer. Public; carries no secret."""

    signup_enabled: bool
    #: Phone sign-up: sign-up is open and phone sign-in can deliver codes.
    phone_signup_enabled: bool = False
    #: Whether account mail can be sent: password reset and email binding need it.
    email_delivery: bool = False
    #: Whether verification mail shows a six-digit code, which
    #: ``/v1/auth/verify-email/code`` takes in place of the link.
    email_code: bool = False
    require_email_verification: bool = True
    phone: PhoneAuthConfig = Field(default_factory=lambda: PhoneAuthConfig(enabled=False))
    turnstile_site_key: str = ""
    terms_url: str = ""
    terms_text: str = ""
    #: The deployment's own Terms files by locale. When given, they replace
    #: ``terms_url`` and the Admin text, which are then both empty.
    terms_by_locale: dict[str, str] = Field(default_factory=dict)
    #: True while the first administrator has not been created.
    setup_required: bool = False
    max_accounts_per_browser: int = 5
    #: The identity provider people may sign in with (``/v1/auth/provider``),
    #: when one is configured; ``None`` otherwise.
    sign_in_provider: SignInProviderOffer | None = None
    #: Sign-up through that provider: one is offered and sign-up is open. It
    #: mails nothing, so unlike email sign-up it needs no mail transport.
    provider_signup_enabled: bool = False


class LoginRequest(_Request):
    """Sign-in with an email or a login name, which ``identifier`` holds."""

    identifier: str = Field(min_length=1, max_length=_EMAIL_MAX_CHARS)
    password: str = Field(min_length=1, max_length=_PASSWORD_MAX_CHARS)


class SignupRequest(_Request):
    """Email sign-up. ``use_case`` present submits the Agent application with it."""

    email: str = Field(min_length=1, max_length=_EMAIL_MAX_CHARS)
    password: str = Field(min_length=1, max_length=_PASSWORD_MAX_CHARS)
    user_name: str | None = Field(default=None, min_length=2, max_length=50, pattern=_USER_NAME)
    use_case: str | None = Field(default=None, max_length=MAX_PURPOSE_CHARS)
    accepted_tos: bool = False
    turnstile_token: str | None = Field(default=None, max_length=4096)


class EmailRequest(_Request):
    """Resend verification, and forgot password."""

    email: str = Field(min_length=1, max_length=_EMAIL_MAX_CHARS)


class TokenRequest(_Request):
    """Follow a verification or address-binding link.

    ``password`` is the account's, asked for when the browser neither signed
    the account up nor is signed in to it: the link proves the mailbox, the
    password that its follower is the account's own.
    """

    token: str = Field(min_length=1, max_length=_TOKEN_MAX_CHARS)
    password: str | None = Field(default=None, min_length=1, max_length=_PASSWORD_MAX_CHARS)


class EmailCodeRequest(_Request):
    """Verify an address with the code its verification mail showed.

    ``password`` is asked for as with a link (:class:`TokenRequest`): the code
    proves the mailbox, the password that whoever typed it is the account's
    own.
    """

    email: str = Field(min_length=1, max_length=_EMAIL_MAX_CHARS)
    code: str = Field(pattern=_CODE_PATTERN)
    password: str | None = Field(default=None, min_length=1, max_length=_PASSWORD_MAX_CHARS)


class ResetPasswordRequest(_Request):
    """Choose a new password from a reset link."""

    token: str = Field(min_length=1, max_length=_TOKEN_MAX_CHARS)
    password: str = Field(min_length=1, max_length=_PASSWORD_MAX_CHARS)


class PhoneCodeRequest(_Request):
    """Ask for a code for one purpose."""

    phone: str = Field(min_length=1, max_length=_PHONE_MAX_CHARS)
    purpose: Literal[
        "signup",
        "login",
        "bind",
        "delete_account",
        "bind_email",
        "set_password",
        "link_provider",
        "unlink_provider",
        "remove_phone",
    ]
    turnstile_token: str | None = Field(default=None, max_length=4096)


class PhoneCodeResponse(BaseModel):
    """The same answer whatever the number; how long until another may be asked for."""

    ok: Literal[True] = True
    retry_after: int


class PhoneVerifyRequest(_Request):
    """A number and the code sent to it: phone sign-in and binding."""

    phone: str = Field(min_length=1, max_length=_PHONE_MAX_CHARS)
    code: str = Field(pattern=_CODE_PATTERN)


class BindPhoneRequest(PhoneVerifyRequest):
    """Bind a number with the ``bind`` code sent to it, confirmed with the password.

    The account has no number yet, so no code to it can confirm the change: an
    account without a password confirms it by a recent sign-in with the
    identity provider instead.
    """

    password: str | None = Field(default=None, min_length=1, max_length=_PASSWORD_MAX_CHARS)


class PhoneSignupRequest(PhoneVerifyRequest):
    """Sign up with a phone code."""

    user_name: str | None = Field(default=None, min_length=2, max_length=50, pattern=_USER_NAME)
    use_case: str | None = Field(default=None, max_length=MAX_PURPOSE_CHARS)
    accepted_tos: bool = False


class SignupResponse(BaseModel):
    """A sign-up's answer. The same for a taken address, so it reveals nothing."""

    ok: Literal[True] = True
    requires_approval: bool | None = None


class ChangePasswordRequest(_Request):
    """Change the password (``old_password``), or set a first one (``phone_code``)."""

    old_password: str | None = Field(default=None, min_length=1, max_length=_PASSWORD_MAX_CHARS)
    phone_code: str | None = Field(default=None, pattern=_CODE_PATTERN)
    new_password: str = Field(min_length=1, max_length=_PASSWORD_MAX_CHARS)


class BindEmailRequest(_Request):
    """Bind or change the account's email, confirmed as the account signs in."""

    email: str = Field(min_length=1, max_length=_EMAIL_MAX_CHARS)
    password: str | None = Field(default=None, min_length=1, max_length=_PASSWORD_MAX_CHARS)
    phone_code: str | None = Field(default=None, pattern=_CODE_PATTERN)


class ProviderStartRequest(_Request):
    """Start signing in with the identity provider; continuing accepts the Terms."""

    accepted_tos: bool = False


class ProviderLinkRequest(_Request):
    """Link the identity provider, confirmed with the password or a ``link_provider`` code."""

    password: str | None = Field(default=None, min_length=1, max_length=_PASSWORD_MAX_CHARS)
    phone_code: str | None = Field(default=None, pattern=_CODE_PATTERN)


class UnlinkProviderRequest(_Request):
    """Unlink the identity provider, confirmed with the password or an ``unlink_provider`` code."""

    password: str | None = Field(default=None, min_length=1, max_length=_PASSWORD_MAX_CHARS)
    phone_code: str | None = Field(default=None, pattern=_CODE_PATTERN)


class RemovePhoneRequest(_Request):
    """Remove the phone number, confirmed with the password or a ``remove_phone`` code."""

    password: str | None = Field(default=None, min_length=1, max_length=_PASSWORD_MAX_CHARS)
    phone_code: str | None = Field(default=None, pattern=_CODE_PATTERN)


class ProviderFinishRequest(_Request):
    """What the provider sent back to the web app's callback page."""

    code: str = Field(min_length=1, max_length=2048, repr=False)
    state: str = Field(min_length=1, max_length=512, repr=False)


class ProviderRedirectResponse(BaseModel):
    """Where to send the browser: the provider's page, with this flow's challenge."""

    authorization_url: str


class BindEmailResponse(BaseModel):
    """Whether a link was sent, or the address is already the account's."""

    email: str
    email_verified: bool


class DeleteAccountRequest(_Request):
    """Delete the signed-in account: its identifier typed out, and its proof."""

    confirm: str = Field(min_length=1, max_length=_EMAIL_MAX_CHARS)
    password: str | None = Field(default=None, min_length=1, max_length=_PASSWORD_MAX_CHARS)
    phone_code: str | None = Field(default=None, pattern=_CODE_PATTERN)


class AccountIdentity(BaseModel):
    """How an account signs in. ``label`` is its email, else login name, else phone."""

    locale: str | None = None
    #: When ``locale`` was chosen, so a browser's newer choice can be carried in.
    locale_chosen_at: datetime | None = None
    email: str | None
    email_verified: bool
    login_name: str | None
    phone: str | None
    has_password: bool
    identity_verified: bool
    user_name: str | None
    label: str
    #: Linked to the deployment's identity provider, so it signs in with it.
    provider_linked: bool = False


class BrowserAccountEntry(BaseModel):
    """One account signed in on this browser, for the account chooser. No credential."""

    id: str
    label: str
    user_name: str | None
    active: bool
    signed_in: bool
    agent_access: bool | None


class BrowserAccountsResponse(BaseModel):
    """The accounts signed in on this browser."""

    active_account_id: str | None
    accounts: list[BrowserAccountEntry]
    max_accounts: int


class SwitchAccountRequest(_Request):
    """Make another account signed in on this browser the active one."""

    account_id: str = Field(min_length=1, max_length=64)


class SetupAdminRequest(_Request):
    """First-run setup: the code from the startup log and the administrator to create."""

    setup_code: str = Field(min_length=1, max_length=64)
    login_name: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=_PASSWORD_MAX_CHARS)
    display_name: str | None = Field(default=None, min_length=2, max_length=50, pattern=_USER_NAME)


class OkResponse(BaseModel):
    """The same answer whatever happened, where saying more would leak."""

    ok: Literal[True] = True


class ResetPasswordResponse(OkResponse):
    """The new password is set; ``reclaimed`` when it took an unproven address back.

    Present only then, so an ordinary reset answers exactly ``{ok: true}``.
    """

    reclaimed: Literal[True] | None = None


class WaitlistEntry(BaseModel):
    """An account's Agent application and its review.

    ``version`` is the account's one edit version, the value an
    administrator's ``expected_version`` must match.
    """

    status: Literal["not_applied", "pending", "approved", "rejected", "revoked"]
    purpose: str
    review_reason: str | None
    version: int
    submitted_at: datetime | None
    reviewed_at: datetime | None


class WaitlistSubmitRequest(_Request):
    """Apply for Agent use, or apply again after a rejection or revocation."""

    purpose: str = Field(default="", max_length=MAX_PURPOSE_CHARS)


class AccountTeam(BaseModel):
    """An active team the account is an active member of, with its role there."""

    id: str
    name: str
    role: Literal["owner", "admin", "member"]


class SameNameAccount(BaseModel):
    """Another account with the name an application gave."""

    id: str
    label: str = Field(description="How it signs in: its email, else login name or phone, else id.")
    is_admin: bool


class SameNameAccounts(BaseModel):
    """The other accounts that have an application's name, compared without case."""

    total: int = Field(description="How many other accounts have the name.")
    accounts: list[SameNameAccount] = Field(
        description="The first few of them, administrators first."
    )


RunningTurnsMode = Literal["default", "unlimited", "limited"]


class AccountRunningTurns(BaseModel):
    """How many turns the account may run at once, and who says so."""

    #: ``default``: the deployment's cap applies. ``unlimited`` and
    #: ``limited`` are the account's own and replace it.
    mode: RunningTurnsMode
    #: The account's own cap; ``None`` unless ``mode`` is ``limited``.
    limit: int | None
    #: The deployment's cap; ``None`` when it sets no limit.
    default_limit: int | None


class AccountEntry(BaseModel):
    """One account as the administration page lists it."""

    id: str
    email: str | None
    email_verified: bool
    status: Literal["active", "suspended", "deleted"]
    is_admin: bool
    waitlist: WaitlistEntry
    created_at: datetime
    identity: AccountIdentity | None = None
    admin_note: str | None = None
    suspension_message: str | None = None
    last_login_at: datetime | None = None
    deleted_at: datetime | None = None
    erased_at: datetime | None = None
    reviewed_by: str | None = None
    #: Named by the administration list only; ``None`` where it was not read.
    teams: list[AccountTeam] | None = None
    #: When the account last signed in, started a turn (not a goal's automatic
    #: round) or made a change the audit log records. Read by the
    #: administration list and the one-account read only; ``None`` elsewhere,
    #: and for an account that has done none of the three.
    last_active_at: datetime | None = None
    #: The other accounts with this name, for an application waiting for
    #: review. Read by the administration list and the one-account read only;
    #: ``None`` elsewhere, and when no other account has the name.
    same_name: SameNameAccounts | None = None
    running_turns: AccountRunningTurns


class AdminAccountsResponse(BaseModel):
    """One page of accounts, the filtered total and the counts per state."""

    accounts: list[AccountEntry]
    total: int
    counts: dict[str, int] = Field(default_factory=dict)


class AccountLookupResponse(BaseModel):
    """The accounts that exist among the ids asked for, so a page can name them."""

    accounts: list[AccountEntry]


class AccountActionRequest(_Request):
    """One administrator action, at the version the administrator read."""

    action: AdminAction
    reason: str | None = Field(default=None, max_length=MAX_REASON_CHARS)
    expected_version: int = Field(ge=1, le=2**62)


class AccountNotesRequest(_Request):
    """The administrator's note and the message a suspended account is shown."""

    admin_note: str | None = Field(default=None, max_length=MAX_REASON_CHARS)
    suspension_message: str | None = Field(default=None, max_length=MAX_REASON_CHARS)
    expected_version: int = Field(ge=1, le=2**62)


class AccountRunningTurnsRequest(_Request):
    """The account's cap on running turns: the deployment's, none, or a number of its own."""

    mode: RunningTurnsMode
    limit: int | None = Field(default=None, ge=1, le=MAX_RUNNING_TURNS)
    expected_version: int = Field(ge=1, le=2**62)

    @model_validator(mode="after")
    def _limit_belongs_to_limited(self) -> Self:
        if (self.mode == "limited") != (self.limit is not None):
            raise ValueError("limit is required with mode 'limited' and refused with any other")
        return self


class LoginEventEntry(BaseModel):
    """One sign-in attempt of an account."""

    method: str
    outcome: str
    failure_reason: str | None
    ip: str
    user_agent: str | None
    created_at: datetime


class LoginEventsResponse(BaseModel):
    """An account's most recent sign-in attempts."""

    events: list[LoginEventEntry]


class ConnectedCredential(BaseModel):
    """One thing an account connected that holds a credential; never the credential.

    ``kind`` says what it is: a model API key (``model_key``), a vendor sign-in
    kept for the account's chats (``kept_sign_in``), a GitHub or GitLab
    connection, an MCP connection (``mcp``) or an SSH server's platform key
    (``ssh_server``).
    """

    model_config = ConfigDict(extra="forbid")

    kind: Literal["model_key", "kept_sign_in", "github", "gitlab", "mcp", "ssh_server"]
    id: str
    #: What the account calls it, or the agent of a kept sign-in, or the
    #: GitHub or GitLab user it connected as.
    name: str
    #: Where it is used: a model key's Base URL, a kept sign-in's vendor
    #: account, a GitLab profile, an MCP server's URL (none for one that runs
    #: in the sandbox) or an SSH server's ``user@address:port``.
    provider: str | None = None
    #: What tells it apart without being it: an MCP key's hint (``ab****yz``),
    #: the account an MCP OAuth sign-in signed in as, or an SSH key's
    #: ``SHA256:`` fingerprint. Nothing records one for a model key.
    identifier: str | None = None
    #: False for a model key or MCP connection its owner turned off, and for a
    #: kept sign-in whose agent the deployment no longer keeps sign-ins for.
    enabled: bool = True
    #: When it was added; for a kept sign-in, when its current copy was stored.
    added_at: datetime | None = None
    #: The newest turn started on a model key, or on the agent's subscription
    #: for a kept sign-in; ``None`` where nothing records use.
    last_used_at: datetime | None = None


class ConnectedCredentialsResponse(BaseModel):
    """What one account has connected, by kind, oldest first."""

    credentials: list[ConnectedCredential]


class AccountImpactResponse(BaseModel):
    """What withdrawing access, suspending, closing or erasing the account would reach, now.

    Read before the administrator confirms; nothing is changed or locked. The
    first group is what ending its access stops, the second what erasure
    checks before it runs and what it settles.
    """

    running_turns: int = Field(description="Turns running now; ending access asks them to stop.")
    queued_turns: int = Field(description="Turns waiting to start; ending access cancels them.")
    waiting_messages: int = Field(
        description="Messages waiting in a conversation's queue; ending access pauses the queue."
    )
    active_goals: int = Field(description="Active goals; ending access pauses them.")
    live_sandboxes: int = Field(
        description="Running sandboxes whose every chat is the account's; ending access closes "
        "their agents and terminals and keeps their files."
    )
    resident_chats: int = Field(description="Chats whose agent process is still held in a sandbox.")
    environment_runs: int = Field(
        description="Environment tests and prebuilds queued or running; ending access cancels them."
    )
    environment_actions: int = Field(
        description="Environment actions running; ending access stops them, and erasure waits "
        "for them to stop."
    )
    sessions: int = Field(
        description="Live sign-ins; suspending or closing the account ends them, withdrawing "
        "access does not."
    )
    teams_alone: int = Field(description="Active teams it owns with no other active member.")
    teams_shared: int = Field(description="Active teams it owns that other members use.")
    sandboxes: int = Field(description="Its sandboxes not yet deleted; erasure waits for them.")
    unsettled_environment_runs: int = Field(
        description="Environment runs a host has yet to clean up; erasure waits for them."
    )
    retained_archives: int = Field(
        description="Sandbox deletion archives that stay in object storage after erasure."
    )
    team_environments: int = Field(
        description="Team environments it made, which stay with their teams after erasure."
    )
    termination_open: bool = Field(
        description="Its work is still being stopped after an earlier action; erasure, approval "
        "and reopening wait for it."
    )


class ProviderLinksResponse(BaseModel):
    """The accounts linked to the sign-in provider at one issuer, which changing it unlinks."""

    issuer: str
    accounts: int
    administrators: int
    provider_only: int = Field(description="Accounts with no other way to sign in.")
    includes_you: bool = Field(description="The administrator asking is one of the accounts.")


class PurgedResponse(BaseModel):
    """How many rows a purge deleted."""

    deleted: int


class SignupDomainEntry(BaseModel):
    """One allowed sign-up domain."""

    domain: str
    is_wildcard: bool
    created_at: datetime
    created_by: str


class SignupDomainsResponse(BaseModel):
    """The allowlist and the approval policy it serves."""

    domains: list[SignupDomainEntry]
    approval_policy: str


class SignupDomainRequest(_Request):
    """A domain to allow: ``example.edu``, or ``*.example.edu`` for its subdomains."""

    domain: str = Field(min_length=1, max_length=256)


#: A deleted account receives no mail, so it is no audience.
AudienceState = Literal["active", "suspended"]
AdmissionState = Literal["not_applied", "pending", "approved", "rejected", "revoked"]


class BroadcastPreviewRequest(_Request):
    """A message (a template with its values, or a subject and Markdown) and its audience."""

    template_key: Literal["maintenance", "announcement"] | None = None
    template_vars: dict[str, str] = Field(default_factory=dict, max_length=20)
    subject: str = Field(default="", max_length=300)
    body_markdown: str = Field(default="", max_length=100_000)
    target_statuses: list[AudienceState] = Field(min_length=1, max_length=2)
    target_admissions: list[AdmissionState] = Field(min_length=1, max_length=5)


class BroadcastPreviewResponse(BaseModel):
    """How many accounts it would reach, and the message as they would read it."""

    recipient_count: int
    subject: str
    html: str
    text: str
    #: Why the selected mail transport would refuse it (sending is refused too).
    delivery_problem: str | None = None


class CreateBroadcastRequest(BroadcastPreviewRequest):
    """Send now, or at ``scheduled_at``."""

    scheduled_at: UtcDatetime | None = Field(
        default=None,
        description=(
            "When to send. Leave it out to send within the next pass. A time without an "
            "offset is read as UTC."
        ),
    )


class BroadcastEntry(BaseModel):
    """One broadcast as the administration page lists it."""

    id: str
    subject: str
    status: Literal["scheduled", "sending", "sent", "failed", "cancelled"]
    recipient_count: int
    scheduled_at: datetime | None
    sent_at: datetime | None
    created_by: str
    created_at: datetime
    template_key: str | None
    target_statuses: list[str]
    target_admissions: list[str]


class BroadcastsResponse(BaseModel):
    """A page of broadcasts, newest first, and how many there are."""

    broadcasts: list[BroadcastEntry]
    total: int


class BroadcastRecipientEntry(BaseModel):
    """One recipient's outcome."""

    account_id: str
    email: str
    status: Literal["pending", "sent", "failed", "skipped"]
    error: str | None
    sent_at: datetime | None


class BroadcastDetailResponse(BaseModel):
    """One broadcast and a page of its recipients."""

    broadcast: BroadcastEntry
    recipients: list[BroadcastRecipientEntry]
    total_recipients: int


class EraseAccountResponse(BaseModel):
    """An erased account, the Agent rows removed per table, and archives left in storage."""

    account: AccountEntry
    deleted: dict[str, int]
    retained_archives: list[str]
    deleted_teams: list[str] = []
    handed_environments: list[str] = []


class OwnedTeamMember(BaseModel):
    """An active member a deleted owner's team can be handed to."""

    user_id: str
    role: str
    label: str | None = None


class OwnedTeamEntry(BaseModel):
    """A team the account owns, with its other active members."""

    id: str
    name: str
    revision: int
    members: list[OwnedTeamMember]


class OwnedTeamsResponse(BaseModel):
    """The active teams an account owns."""

    teams: list[OwnedTeamEntry]


class TransferTeamRequest(_Request):
    """The member who takes the team."""

    user_id: str = Field(min_length=1, max_length=128)


class LocaleRequest(_Request):
    """The interface language the owner chose, and when (a choice made signed out)."""

    locale: Literal["en", "zh-CN"]
    chosen_at: UtcDatetime | None = Field(
        default=None,
        description=(
            "When the language was chosen, for a choice made signed out: the latest choice "
            "wins. Leave it out for now; a later time counts as now. A time without an "
            "offset is read as UTC."
        ),
    )


class LocaleResponse(BaseModel):
    """The language the account keeps: the most recent choice wins."""

    locale: str | None
    chosen_at: datetime | None


class EraseAccountRequest(_Request):
    """Permanently erase a deleted account: its id typed out again."""

    confirm: str = Field(min_length=1, max_length=64)


__all__ = [
    "AccountActionRequest",
    "AccountEntry",
    "AccountIdentity",
    "AccountImpactResponse",
    "AccountNotesRequest",
    "AccountTeam",
    "AdminAccountsResponse",
    "AuthConfigResponse",
    "AuthOptionsResponse",
    "BindEmailRequest",
    "BindEmailResponse",
    "BindPhoneRequest",
    "BroadcastDetailResponse",
    "BroadcastEntry",
    "BroadcastPreviewRequest",
    "BroadcastPreviewResponse",
    "BroadcastRecipientEntry",
    "BroadcastsResponse",
    "BrowserAccountEntry",
    "BrowserAccountsResponse",
    "ChangePasswordRequest",
    "ConnectedCredential",
    "ConnectedCredentialsResponse",
    "CreateBroadcastRequest",
    "DeleteAccountRequest",
    "EmailCodeRequest",
    "EmailRequest",
    "EraseAccountRequest",
    "EraseAccountResponse",
    "LocaleRequest",
    "LocaleResponse",
    "LoginEventEntry",
    "LoginEventsResponse",
    "LoginRequest",
    "OkResponse",
    "OwnedTeamEntry",
    "OwnedTeamMember",
    "OwnedTeamsResponse",
    "PhoneAuthConfig",
    "PhoneCodeRequest",
    "PhoneCodeResponse",
    "PhoneSignupRequest",
    "PhoneVerifyRequest",
    "ProviderFinishRequest",
    "ProviderLinkRequest",
    "ProviderLinksResponse",
    "ProviderRedirectResponse",
    "ProviderStartRequest",
    "PurgedResponse",
    "RemovePhoneRequest",
    "ResetPasswordRequest",
    "ResetPasswordResponse",
    "SameNameAccount",
    "SameNameAccounts",
    "SetupAdminRequest",
    "SignInProviderOffer",
    "SignupDomainEntry",
    "SignupDomainRequest",
    "SignupDomainsResponse",
    "SignupRequest",
    "SignupResponse",
    "SwitchAccountRequest",
    "TokenRequest",
    "TransferTeamRequest",
    "UnlinkProviderRequest",
    "WaitlistEntry",
    "WaitlistSubmitRequest",
]
