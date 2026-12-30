"""Wire models for local accounts, the waiting list and their administration."""

from __future__ import annotations

from datetime import datetime  # noqa: TC003 — Pydantic resolves annotations at runtime.
from typing import Annotated, Literal, Self, override

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cloud_agent.domain.accounts import (
    MAX_PURPOSE_CHARS,
    MAX_REASON_CHARS,
    MAX_RUNNING_TURNS,
    AccountValues,
    AdminAction,
    PhonePurpose,
)
from cloud_agent.schemas._datetimes import (
    UtcDatetime,  # noqa: TC001 — Pydantic resolves annotations at runtime.
)
from cloud_agent_shared.storable_fields import (
    StorableName,
)

#: Longer than any address RFC 5321 allows, and than an emailed token; the password
#: bound limits hashing work.
_EMAIL_MAX_CHARS = 320
_PASSWORD_MAX_CHARS = 1024
_TOKEN_MAX_CHARS = 128
_PHONE_MAX_CHARS = 32
_CODE_PATTERN = r"^[0-9]{6}$"
#: 2-50 characters once trimmed.
_USER_NAME = r"^\S(.{0,48}\S)?$"


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PhoneAuthConfig(BaseModel):
    """Phone sign-in as the forms need it."""

    enabled: bool
    default_country_code: str = ""


class SignInProviderOffer(BaseModel):
    """The identity provider the sign-in pages offer: the name its button shows."""

    name: str


class AuthConfigResponse(BaseModel):
    """Whether this deployment offers sign-up, and its sign-in provider. Public; no secret."""

    signup_enabled: bool
    #: Here too so the web server can render the sign-in page with it.
    sign_in_provider: SignInProviderOffer | None = None


class SignupConfirmation(BaseModel):
    """A statement a new account confirms on its own. ``label`` maps a locale to its text."""

    id: str
    label: dict[str, str]


class AuthOptionsResponse(BaseModel):
    """What this deployment's account pages offer. Public; carries no secret."""

    signup_enabled: bool
    #: Phone sign-up: sign-up is open and phone sign-in can deliver codes.
    phone_signup_enabled: bool = False
    #: Whether account mail can be sent: password reset and email binding need it.
    email_delivery: bool = False
    #: Whether verification mail also shows a six-digit code.
    email_code: bool = False
    require_email_verification: bool = True
    phone: PhoneAuthConfig = Field(default_factory=lambda: PhoneAuthConfig(enabled=False))
    turnstile_site_key: str = ""
    terms_url: str = ""
    terms_text: str = ""
    #: The deployment's own Terms files by locale, which replace the two fields above.
    terms_by_locale: dict[str, str] = Field(default_factory=dict)
    #: Sign-up needs each of these confirmed, besides the Terms.
    signup_confirmations: list[SignupConfirmation] = Field(default_factory=list)
    setup_required: bool = False
    max_accounts_per_browser: int = 5
    sign_in_provider: SignInProviderOffer | None = None
    #: Unlike email sign-up, this needs no mail transport.
    provider_signup_enabled: bool = False


class LoginRequest(_Request):
    """Sign-in with an email or a login name, which ``identifier`` holds."""

    identifier: str = Field(min_length=1, max_length=_EMAIL_MAX_CHARS)
    password: str = Field(min_length=1, max_length=_PASSWORD_MAX_CHARS)


#: The ids of the ``signup_confirmations`` the person confirmed.
_Confirmed = Annotated[list[Annotated[str, Field(max_length=64)]], Field(max_length=20)]


class SignupRequest(_Request):
    """Email sign-up. ``use_case`` present submits the Agent application with it."""

    email: str = Field(min_length=1, max_length=_EMAIL_MAX_CHARS)
    password: str = Field(min_length=1, max_length=_PASSWORD_MAX_CHARS)
    user_name: str | None = Field(default=None, min_length=2, max_length=50, pattern=_USER_NAME)
    use_case: str | None = Field(default=None, max_length=MAX_PURPOSE_CHARS)
    accepted_tos: bool = False
    accepted_confirmations: _Confirmed = Field(default_factory=list)
    turnstile_token: str | None = Field(default=None, max_length=4096)


class EmailRequest(_Request):
    """Resend verification, and forgot password."""

    email: str = Field(min_length=1, max_length=_EMAIL_MAX_CHARS)


class TokenRequest(_Request):
    """Follow a verification or address-binding link.

    ``password`` is asked for when the browser neither signed the account up nor is
    signed in to it: the link proves only the mailbox.
    """

    token: str = Field(min_length=1, max_length=_TOKEN_MAX_CHARS)
    password: str | None = Field(default=None, min_length=1, max_length=_PASSWORD_MAX_CHARS)


class EmailCodeRequest(_Request):
    """Verify an address with the code its mail showed; ``password`` as in :class:`TokenRequest`."""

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
    purpose: PhonePurpose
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
    """Bind a number, confirmed with the password or, without one, a recent provider sign-in."""

    password: str | None = Field(default=None, min_length=1, max_length=_PASSWORD_MAX_CHARS)


class PhoneSignupRequest(PhoneVerifyRequest):
    """Sign up with a phone code."""

    user_name: str | None = Field(default=None, min_length=2, max_length=50, pattern=_USER_NAME)
    use_case: str | None = Field(default=None, max_length=MAX_PURPOSE_CHARS)
    accepted_tos: bool = False
    accepted_confirmations: _Confirmed = Field(default_factory=list)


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


class ProviderAccountResponse(BaseModel):
    """What the linked provider account is for, besides signing in."""

    #: ``given``: it serves the owner's models. ``needed``: they have yet to allow that.
    #: ``off``: linking says nothing about models here.
    models: Literal["given", "needed", "off"]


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
    """How an account signs in. ``label`` is its email, else login name, else phone.

    The session answers leave out a field with no value, so each of those has a default.
    """

    locale: str | None = None
    #: So a browser's newer choice can be carried in.
    locale_chosen_at: datetime | None = None
    email: str | None = None
    email_verified: bool
    login_name: str | None = None
    phone: str | None = None
    has_password: bool
    identity_verified: bool
    user_name: str | None = None
    label: str
    #: It signs in with the deployment's identity provider.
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
    """The new password is set; ``reclaimed`` when it took an unproven address back."""

    reclaimed: Literal[True] | None = None


class WaitlistEntry(BaseModel):
    """An account's Agent application and review; ``version`` is its one edit version.

    The session answers leave out a field with no value, so each of those has a default.
    """

    status: Literal["not_applied", "pending", "approved", "rejected", "revoked"]
    purpose: str
    review_reason: str | None = None
    version: int
    submitted_at: datetime | None = None
    reviewed_at: datetime | None = None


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

    #: ``default`` is the deployment's cap; the other two replace it.
    mode: RunningTurnsMode
    limit: int | None
    #: ``None`` when the deployment sets no limit.
    default_limit: int | None


class AccountEntry(BaseModel):
    """One account as the administration page lists it."""

    id: str
    email: str | None
    email_verified: bool
    status: Literal["active", "suspended", "deleted"]
    is_admin: bool
    #: Its proven email is in ``accounts.admin_emails``: each sign-in makes it an administrator.
    admin_by_setting: bool = False
    waitlist: WaitlistEntry
    created_at: datetime
    identity: AccountIdentity | None = None
    admin_note: str | None = None
    suspension_message: str | None = None
    last_login_at: datetime | None = None
    deleted_at: datetime | None = None
    erased_at: datetime | None = None
    reviewed_by: str | None = None
    #: ``None`` where it was not read.
    teams: list[AccountTeam] | None = None
    #: The last sign-in, turn the owner started or audited change; ``None`` where not read.
    last_active_at: datetime | None = None
    #: Other accounts with a waiting application's name; ``None`` where not read.
    same_name: SameNameAccounts | None = None
    running_turns: AccountRunningTurns


class AdminAccountsResponse(BaseModel):
    """One page of accounts, the filtered total and the counts per state."""

    accounts: list[AccountEntry]
    total: int
    counts: dict[str, int] = Field(default_factory=dict)


class ListedAdministratorsResponse(BaseModel):
    """Who is in ``accounts.admin_emails`` and is no administrator yet."""

    accounts: list[AccountEntry]
    without_account: int = Field(description="How many of the addresses no account has.")


class AccountLookupResponse(BaseModel):
    """The accounts that exist among the ids asked for, or that a search found."""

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

    def values(self) -> AccountValues:
        """What it sets. An omitted field stays as it is; ``null`` or an empty text clears it."""
        values: AccountValues = {}
        if "admin_note" in self.model_fields_set:
            values["admin_note"] = (self.admin_note or "").strip() or None
        if "suspension_message" in self.model_fields_set:
            values["suspension_message"] = (self.suspension_message or "").strip() or None
        return values


class RunningTurnsCap(_Request):
    """An account's cap on running turns: the deployment's, none, or a number of its own."""

    mode: RunningTurnsMode
    limit: int | None = Field(default=None, ge=1, le=MAX_RUNNING_TURNS)

    @model_validator(mode="after")
    def _limit_belongs_to_limited(self) -> Self:
        if (self.mode == "limited") != (self.limit is not None):
            raise ValueError("limit is required with mode 'limited' and refused with any other")
        return self

    def values(self) -> AccountValues:
        """The cap as the account keeps it."""
        return {
            "max_running_turns": {"default": None, "unlimited": 0, "limited": self.limit}[self.mode]
        }


class AccountRunningTurnsRequest(RunningTurnsCap):
    """A new cap on running turns, at the version the administrator read."""

    expected_version: int = Field(ge=1, le=2**62)


class AccountValuesRequest(AccountNotesRequest):
    """An account's limit and notes, saved together or not at all.

    One left out stays. ``null`` clears it, which for the limit is the deployment's.
    """

    running_turns: RunningTurnsCap | None = None
    note: StorableName | None = Field(None, max_length=300, description="Why, for the audit record")

    @override
    def values(self) -> AccountValues:
        values = super().values()
        if "running_turns" in self.model_fields_set:
            cap = self.running_turns or RunningTurnsCap(mode="default")
            values.update(cap.values())
        return values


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
    """One thing an account connected that holds a credential; never the credential."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["model_key", "kept_sign_in", "github", "gitlab", "mcp", "ssh_server"]
    id: str
    #: What the account calls it, or who or what it signed in as.
    name: str
    #: Where it is used: a Base URL, a vendor account, a server URL or an SSH address.
    provider: str | None = None
    #: What tells it apart without being it, such as a key hint or a fingerprint.
    identifier: str | None = None
    #: False when its owner, or the deployment, turned it off.
    enabled: bool = True
    added_at: datetime | None = None
    #: ``None`` where nothing records use.
    last_used_at: datetime | None = None


class ConnectedCredentialsResponse(BaseModel):
    """What one account has connected, by kind, oldest first."""

    credentials: list[ConnectedCredential]


class LeftContainer(BaseModel):
    """A sandbox or an environment run left on a removed server, and its container there."""

    id: str
    container_name: str
    generation: int


class LeftOnRemovedHost(BaseModel):
    """What a server removed from the pool may still hold, which cannot be deleted from here."""

    host: str
    sandboxes: list[LeftContainer]
    environment_runs: list[LeftContainer]


class AccountImpactResponse(BaseModel):
    """What ending the account's access, or erasing it, would reach now; it changes nothing."""

    running_turns: int = Field(description="Turns running now; ending access asks them to stop.")
    queued_turns: int = Field(description="Turns waiting to start; ending access cancels them.")
    waiting_messages: int = Field(description="Messages waiting in a conversation's queue.")
    active_goals: int = Field(description="Active goals; ending access pauses them.")
    live_sandboxes: int = Field(description="Running sandboxes whose every chat is its own.")
    resident_chats: int = Field(description="Chats whose agent process is still held in a sandbox.")
    environment_runs: int = Field(description="Environment tests and prebuilds queued or running.")
    environment_actions: int = Field(description="Environment actions running.")
    sessions: int = Field(description="Live sign-ins, which withdrawing access does not end.")
    teams_alone: int = Field(description="Active teams it owns with no other active member.")
    teams_shared: int = Field(description="Active teams it owns that other members use.")
    sandboxes: int = Field(description="Its sandboxes not yet deleted; erasure waits for them.")
    unsettled_environment_runs: int = Field(description="Runs a host has yet to clean up.")
    retained_archives: int = Field(description="Archives that stay in storage after erasure.")
    retained_snapshots: int = Field(
        description="Environment snapshots that stay in storage after erasure."
    )
    hosts_to_clear: list[str] = Field(
        description="Servers erasure asks to delete any containers moved sandboxes left there."
    )
    left_on_removed_hosts: list[LeftOnRemovedHost] = Field(
        description="What removed servers may still hold, which erasure does not wait for."
    )
    team_environments: int = Field(description="Team environments it made, which erasure keeps.")
    termination_open: bool = Field(description="An earlier action is still stopping its work.")


class ProviderLinksResponse(BaseModel):
    """The accounts linked to the sign-in provider at one issuer, which changing it unlinks."""

    issuer: str
    accounts: int
    administrators: int
    provider_only: int = Field(description="Accounts with no other way to sign in.")
    includes_you: bool = Field(description="The administrator asking is one of the accounts.")


class LoginEventsBeforeResponse(BaseModel):
    """What a purge of everyone's sign-in events up to one moment would delete."""

    before: datetime = Field(description="The moment asked about: events older than it count.")
    count: int
    oldest_at: datetime | None = Field(
        description="The oldest sign-in event of all, whether or not it is among the counted."
    )


class GitHubTokensResponse(BaseModel):
    """The users with a saved GitHub token, who connect again after a new GitHub API address."""

    users: int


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


#: A deleted account receives no mail.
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
    #: The address it would come from now; ``None`` while none is configured.
    sender: str | None = None
    #: Whether a create takes ``request_key``. A server before this field refuses the key.
    takes_request_key: Literal[True] = True


class AudienceCount(BaseModel):
    """How many accounts an announcement to this one state and access would reach now."""

    status: AudienceState
    admission: AdmissionState
    count: int


class AudienceResponse(BaseModel):
    """The accounts with a verified address, by state and access; a pair without any is left out."""

    counts: list[AudienceCount]


class CreateBroadcastRequest(BroadcastPreviewRequest):
    """Send now, or at ``scheduled_at``."""

    scheduled_at: UtcDatetime | None = Field(
        default=None, description="Omitted sends within the next pass. Without an offset, UTC."
    )
    request_key: str | None = Field(
        default=None,
        min_length=16,
        max_length=64,
        pattern=r"^[A-Za-z0-9_-]+$",
        description=(
            "Chosen by the caller for one message and repeated when it tries again: a create "
            "whose key is known answers with the message that exists and sends nothing."
        ),
    )
    repeat_only: bool = Field(
        default=False,
        description=(
            "Answer with the message that ``request_key`` stands for, or refuse with "
            "``not_created`` where there is none; never create one."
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
    #: How many of its messages the mail server accepted, how many it did not confirm (of which some
    #: may have arrived), and how many were not sent since the address was no longer in use.
    sent_count: int
    failed_count: int
    skipped_count: int
    #: Recipients whose account was erased before their outcome was counted.
    erased_count: int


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
    """One broadcast, its text as every recipient reads it, and a page of its recipients."""

    broadcast: BroadcastEntry
    html: str
    text: str
    recipients: list[BroadcastRecipientEntry]
    total_recipients: int


class EraseAccountResponse(BaseModel):
    """An erased account, the Agent rows removed per table, and what is left in storage and on servers."""

    account: AccountEntry
    deleted: dict[str, int]
    retained_archives: list[str]
    retained_snapshots: list[str]
    left_on_removed_hosts: list[LeftOnRemovedHost] = []
    deleted_teams: list[str] = []
    handed_environments: list[str] = []


class OwnedTeamMember(BaseModel):
    """An active member a deleted owner's team can be handed to."""

    user_id: str
    role: str
    label: str | None = None


class OwnedTeamEntry(BaseModel):
    """A team the account owns, with the members it can be handed to."""

    id: str
    name: str
    revision: int
    members: list[OwnedTeamMember]
    ineligible_members: int = Field(
        description="Other active members, whose account may not use Agent now."
    )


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
        description="For a choice made signed out: the latest wins. Without an offset, UTC.",
    )


class LocaleResponse(BaseModel):
    """The language the account keeps: the most recent choice wins."""

    locale: str | None
    chosen_at: datetime | None


class EraseAccountRequest(_Request):
    """Permanently erase a deleted account: its id typed out again."""

    confirm: str = Field(min_length=1, max_length=64)
