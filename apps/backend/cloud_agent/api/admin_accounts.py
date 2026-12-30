"""Local account administration: ``/v1/admin/accounts``.

Every action names the version the administrator read, and is refused with 409 when the
account has changed since. One that takes Agent use away then stops the account's work;
the enforcement pass repeats that step if it fails.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request

from cloud_agent import settings
from cloud_agent.accounts.mail import AccountMail
from cloud_agent.accounts.policy import admin_emails, approval_policy
from cloud_agent.api._local_auth import (
    LocalAuthRoute,
    account_entry,
    local_flows,
    require_json,
    required_storage,
)
from cloud_agent.api.deps import (
    app_storage,
    get_client_ip,
    require_store,
    verify_admin_access,
)
from cloud_agent.api.errors import typed_error
from cloud_agent.application.accounts import account_erasure
from cloud_agent.application.accounts.account_credentials import connected_credentials
from cloud_agent.application.accounts.owner_termination import terminate_owner_access
from cloud_agent.application.configuration import use_saved_settings
from cloud_agent.application.running_turn_exceptions import running_turn_exception_saved
from cloud_agent.domain.accounts import AccountNotFound
from cloud_agent.domain.sign_in_provider import MAX_ISSUER_CHARS
from cloud_agent.domain.signup_domains import (
    SIGNUP_DOMAINS,
    domain_entries,
    domain_entry,
    domain_text,
)
from cloud_agent.logging_utils import get_logger
from cloud_agent.schemas._datetimes import (
    AwareUtcDatetime,  # noqa: TC001 — FastAPI resolves annotations at runtime.
)
from cloud_agent.schemas.accounts import (
    AccountActionRequest,
    AccountEntry,
    AccountImpactResponse,
    AccountLookupResponse,
    AccountNotesRequest,
    AccountRunningTurnsRequest,
    AccountTeam,
    AccountValuesRequest,
    AdminAccountsResponse,
    ConnectedCredential,
    ConnectedCredentialsResponse,
    EraseAccountRequest,
    EraseAccountResponse,
    GitHubTokensResponse,
    LeftOnRemovedHost,
    ListedAdministratorsResponse,
    LoginEventEntry,
    LoginEventsBeforeResponse,
    LoginEventsResponse,
    OwnedTeamEntry,
    OwnedTeamsResponse,
    ProviderLinksResponse,
    PurgedResponse,
    SameNameAccounts,
    SignupDomainEntry,
    SignupDomainRequest,
    SignupDomainsResponse,
    TransferTeamRequest,
)

if TYPE_CHECKING:
    from collections.abc import Callable

logger = get_logger(__name__)

router = APIRouter(
    prefix="/v1/admin/accounts",
    tags=["admin-accounts"],
    route_class=LocalAuthRoute,
)

AdmissionFilter = Literal["not_applied", "pending", "approved", "rejected", "revoked"]
StatusFilter = Literal["active", "suspended", "deleted"]

#: How often a change of the domains starts over because another one was saved meanwhile.
_DOMAIN_TRIES = 5


def _actor_account(admin: str) -> str | None:
    return admin.removeprefix("admin:") if admin.startswith("admin:") else None


@router.get("", response_model=AdminAccountsResponse)
async def list_accounts(
    request: Request,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=1_000_000),
    status: AdmissionFilter | None = Query(None),
    account_status: StatusFilter | None = Query(None),
    q: str | None = Query(None, max_length=320),
    sort: Literal["created", "last_login"] = Query("created"),
    team: str | None = Query(None, min_length=1, max_length=128),
    admin: bool | None = Query(None, description="Only administrators, or only the others."),
    _admin: str = Depends(verify_admin_access),
) -> AdminAccountsResponse:
    """One page of accounts, newest first, filtered and searched, with counts per state."""
    accounts = required_storage(request).local_accounts
    records, total = await accounts.list_accounts(
        admission_status=status,
        limit=limit,
        offset=offset,
        account_status=account_status,
        query=q,
        sort=sort,
        team_id=team,
        is_admin=admin,
    )
    return AdminAccountsResponse(
        accounts=await _listed(accounts, records),
        total=total,
        counts=await accounts.account_counts(),
    )


async def _listed(accounts: Any, records: list[Any]) -> list[AccountEntry]:
    """The accounts with their teams, last activity and, while in review, namesakes."""
    ids = [record.id for record in records]
    teams = await accounts.team_memberships(ids)
    active = await accounts.last_activity(ids)
    same_name = await accounts.same_name_accounts(
        [record.id for record in records if record.admission_status == "pending"]
    )
    return [
        account_entry(record).model_copy(
            update={
                "teams": [AccountTeam(**team) for team in teams.get(record.id, [])],
                "last_active_at": active.get(record.id),
                "same_name": (
                    SameNameAccounts(**same_name[record.id]) if record.id in same_name else None
                ),
            }
        )
        for record in records
    ]


LOOKUP_LIMIT = 200
#: How many accounts a search of the console offers at most.
FOUND_LIMIT = 20


@router.get("/lookup", response_model=AccountLookupResponse)
async def lookup_accounts(
    request: Request,
    ids: list[str] | None = Query(None, min_length=1, max_length=LOOKUP_LIMIT, alias="id"),
    q: str | None = Query(None, max_length=320),
    limit: int = Query(FOUND_LIMIT, ge=1, le=FOUND_LIMIT),
    _admin: str = Depends(verify_admin_access),
) -> AccountLookupResponse:
    """The accounts behind ids, in the order asked, or the newest ``limit`` that ``q`` finds.

    ``q`` finds what it finds in the list of accounts. What the list adds to each account is
    left out: teams, last activity, accounts of the same name and the counts.
    """
    words = (q or "").strip()
    if bool(ids) == bool(words):
        raise typed_error(422, "invalid_lookup", "Give either ids or words to search for.")
    if ids is None:
        found = await required_storage(request).local_accounts.find_accounts(
            query=words, limit=limit
        )
        return AccountLookupResponse(accounts=[account_entry(record) for record in found])
    wanted = [
        account_id
        for account_id in dict.fromkeys(_actor_account(value) or value for value in ids)
        if 0 < len(account_id) <= 64
    ]
    records = {
        record.id: record
        for record in await required_storage(request).local_accounts.get_accounts(wanted)
    }
    return AccountLookupResponse(
        accounts=[
            account_entry(records[account_id]) for account_id in wanted if account_id in records
        ]
    )


@router.get("/listed-administrators", response_model=ListedAdministratorsResponse)
async def listed_administrators(
    request: Request, _admin: str = Depends(verify_admin_access)
) -> ListedAdministratorsResponse:
    """The accounts at an address of ``accounts.admin_emails`` that are no administrators yet.

    An address makes its account an administrator only at a sign-in, and only once it is proven,
    which ``admin_by_setting`` says.
    """
    emails = admin_emails()
    records = await required_storage(request).local_accounts.accounts_by_email(emails)
    return ListedAdministratorsResponse(
        accounts=[account_entry(record) for record in records if not record.is_admin],
        without_account=len(emails) - len(records),
    )


@router.get("/provider-links", response_model=ProviderLinksResponse)
async def provider_links(
    request: Request,
    issuer: str = Query(..., min_length=1, max_length=MAX_ISSUER_CHARS),
    admin: str = Depends(verify_admin_access),
) -> ProviderLinksResponse:
    """The accounts linked to the sign-in provider at ``issuer``, read-only."""
    counted = await require_store(app_storage(request)).admin_account_impact.provider_links(
        issuer.strip(), _actor_account(admin)
    )
    return ProviderLinksResponse(issuer=issuer.strip(), **counted)


# Nearly a day: the browser names the start of a day in its own time zone, where one day a year
# has 23 hours, and its clock may be some minutes ahead.
PURGE_KEEPS = timedelta(hours=22)


def _purge_before(before: datetime) -> datetime:
    """``before``, unless sign-in events of the last day are older than it."""
    if before > datetime.now(UTC) - PURGE_KEEPS:
        raise typed_error(
            400, "invalid_purge", "Sign-in records of the last day cannot be deleted by their age."
        )
    return before


@router.get("/login-events", response_model=LoginEventsBeforeResponse)
async def count_login_events(
    request: Request,
    before: AwareUtcDatetime = Query(...),
    _admin: str = Depends(verify_admin_access),
) -> LoginEventsBeforeResponse:
    """How many sign-in events a purge with the same ``before`` deletes, unless some go earlier."""
    count, oldest = await required_storage(request).local_accounts.login_events_before(
        _purge_before(before)
    )
    return LoginEventsBeforeResponse(before=before, count=count, oldest_at=oldest)


@router.get("/github-tokens", response_model=GitHubTokensResponse)
async def github_tokens(
    request: Request, _admin: str = Depends(verify_admin_access)
) -> GitHubTokensResponse:
    """How many users have a GitHub token saved, and connect again after a new API address."""
    users = await require_store(app_storage(request)).admin_account_impact.github_tokens()
    return GitHubTokensResponse(users=users)


@router.delete("/login-events", response_model=PurgedResponse)
async def purge_login_events(
    request: Request,
    before: AwareUtcDatetime | None = Query(None),
    older_than_days: int | None = Query(
        None, ge=1, le=36500, description="Counted back from now. ``before`` names the moment."
    ),
    account_id: str | None = Query(None, min_length=1, max_length=64),
    admin: str = Depends(verify_admin_access),
) -> PurgedResponse:
    """Purge everyone's sign-in events by age, or all of one account; exactly one of the three."""
    if [before, older_than_days, account_id].count(None) != 2:
        raise typed_error(
            400, "invalid_purge", "Give exactly one of before, older_than_days or account_id."
        )
    accounts = required_storage(request).local_accounts
    if account_id is None:
        if older_than_days is not None:
            before = datetime.now(UTC) - timedelta(days=older_than_days)
        assert before is not None
        return PurgedResponse(
            deleted=await accounts.purge_login_events_before(
                _purge_before(before), actor_id=admin, admin_ip=get_client_ip(request)
            )
        )
    deleted = await accounts.purge_login_events(account_id=account_id)
    await accounts.record_account_audit(
        action="agent.local_login_events.purge",
        actor_id=admin,
        admin_ip=get_client_ip(request),
        account_id=account_id,
        details={"deleted": deleted},
    )
    return PurgedResponse(deleted=deleted)


def _domains_response(rows: list[Any]) -> SignupDomainsResponse:
    return SignupDomainsResponse(
        domains=[
            SignupDomainEntry(
                domain=row.domain,
                is_wildcard=row.is_wildcard,
                created_at=row.created_at,
                created_by=row.created_by,
            )
            for row in rows
        ],
        approval_policy=approval_policy(),
    )


# COMPAT(remove-after=2027-01-31): no page from before the domains became a setting is open. The
# table these three routes answer from, which follows the setting, goes in a later migration.


async def _save_domains(
    request: Request, admin: str, change: Callable[[list[str]], list[str] | None]
) -> SignupDomainsResponse | None:
    """Save the entries ``change`` makes of the saved ones; ``None`` when it makes none."""
    store = require_store(app_storage(request))
    for _ in range(_DOMAIN_TRIES):
        revision, encoded = await store.settings.read_settings()
        entries = change(domain_entries(encoded.get(SIGNUP_DOMAINS) or ""))
        if entries is None:
            return None
        try:
            saved = await store.settings.update_settings(
                settings.encode_changes({SIGNUP_DOMAINS: domain_text(entries)}),
                actor_id=admin,
                admin_ip=get_client_ip(request),
                expected_revision=revision,
            )
        except settings.SettingsRevisionConflict:
            continue
        except settings.InvalidSetting as exc:
            raise typed_error(400, "invalid_setting", str(exc)) from None
        except settings.SettingsEncryptionError as exc:
            raise typed_error(503, "settings_unavailable", str(exc)) from None
        use_saved_settings(*saved)
        return _domains_response(await store.local_accounts.list_signup_domains())
    raise typed_error(409, "domains_changed", "Someone else is changing the list. Try again.")


@router.get("/signup-domains", response_model=SignupDomainsResponse)
async def list_signup_domains(
    request: Request, _admin: str = Depends(verify_admin_access)
) -> SignupDomainsResponse:
    """The signup domain allowlist, and the approval policy that uses it."""
    return _domains_response(await required_storage(request).local_accounts.list_signup_domains())


@router.post(
    "/signup-domains",
    response_model=SignupDomainsResponse,
    status_code=201,
    dependencies=[Depends(require_json)],
)
async def add_signup_domain(
    body: SignupDomainRequest, request: Request, admin: str = Depends(verify_admin_access)
) -> SignupDomainsResponse:
    """Allow a domain, or a ``*.`` wildcard of its subdomains."""
    try:
        entry = domain_entry(body.domain)
    except ValueError as exc:
        raise typed_error(400, "invalid_domain", str(exc)) from None
    saved = await _save_domains(
        request, admin, lambda entries: None if entry in entries else [*entries, entry]
    )
    if saved is None:
        raise typed_error(409, "domain_listed", "That domain is already on the list.")
    return saved


@router.delete("/signup-domains/{domain}", response_model=SignupDomainsResponse)
async def remove_signup_domain(
    domain: str,
    request: Request,
    wildcard: bool = Query(False),
    admin: str = Depends(verify_admin_access),
) -> SignupDomainsResponse:
    """Remove a domain (``wildcard=true`` for its ``*.`` entry)."""
    entry = ("*." if wildcard else "") + domain.strip().lower()
    saved = await _save_domains(
        request,
        admin,
        lambda entries: [one for one in entries if one != entry] if entry in entries else None,
    )
    if saved is None:
        raise typed_error(404, "not_found", "That domain is not on the list.")
    return saved


@router.get("/{account_id}", response_model=AccountEntry)
async def read_account(
    account_id: str, request: Request, _admin: str = Depends(verify_admin_access)
) -> AccountEntry:
    """One account as the list shows it, for its own page; 404 for an id no account has."""
    accounts = required_storage(request).local_accounts
    record = await accounts.get_account(account_id)
    if record is None:
        raise AccountNotFound(account_id)
    (entry,) = await _listed(accounts, [record])
    return entry


@router.patch("/{account_id}", response_model=AccountEntry, dependencies=[Depends(require_json)])
async def change_account(
    account_id: str,
    body: AccountActionRequest,
    request: Request,
    background: BackgroundTasks,
    admin: str = Depends(verify_admin_access),
) -> AccountEntry:
    """Apply one action at the version the administrator read."""
    reason = (body.reason or "").strip() or None
    result = await required_storage(request).local_accounts.apply_admin_action(
        account_id=account_id,
        action=body.action,
        reason=reason,
        expected_version=body.expected_version,
        actor_id=admin,
        actor_account_id=_actor_account(admin),
        admin_ip=get_client_ip(request),
    )
    if result.edit.ends_access:
        # Committed already; the enforcement pass repeats whatever this leaves undone.
        background.add_task(
            _terminate,
            require_store(app_storage(request)),
            account_id,
            result.account.version,
        )
    _notify(request, background, body.action, result.account, reason)
    return account_entry(result.account)


def _notify(
    request: Request, background: BackgroundTasks, action: str, account: Any, reason: str | None
) -> None:
    """Mail the outcome of an application to the account, as HybridInference does."""
    if action not in ("approve", "reject") or not account.email:
        return
    flows = local_flows(request, background)
    if action == "approve":
        flows.send(
            AccountMail(kind="approved", to=account.email, link=flows.link("/login")), account.id
        )
    else:
        flows.send(
            AccountMail(kind="rejected", to=account.email, details={"reason": reason or ""}),
            account.id,
        )


async def _set_values(
    request: Request,
    admin: str,
    account_id: str,
    body: AccountNotesRequest | AccountRunningTurnsRequest,
    *,
    note: str | None = None,
) -> AccountEntry:
    values = body.values()
    record = await required_storage(request).local_accounts.set_account_values(
        account_id=account_id,
        values=values,
        expected_version=body.expected_version,
        actor_id=admin,
        actor_account_id=_actor_account(admin),
        admin_ip=get_client_ip(request),
        note=note,
    )
    if values.get("max_running_turns") is not None:
        running_turn_exception_saved()
    return account_entry(record)


@router.patch(
    "/{account_id}/values", response_model=AccountEntry, dependencies=[Depends(require_json)]
)
async def change_account_values(
    account_id: str,
    body: AccountValuesRequest,
    request: Request,
    admin: str = Depends(verify_admin_access),
) -> AccountEntry:
    """Set the limit on running turns, the administrator note and the suspension message.

    All of them or none, at the version the administrator read. A lower limit stops no
    running turn.
    """
    if not body.values():
        message = "Give running_turns, admin_note or suspension_message."
        raise typed_error(422, "nothing_to_change", message)
    note = (body.note or "").strip() or None
    return await _set_values(request, admin, account_id, body, note=note)


@router.patch(
    "/{account_id}/notes", response_model=AccountEntry, dependencies=[Depends(require_json)]
)
async def annotate_account(
    account_id: str,
    body: AccountNotesRequest,
    request: Request,
    admin: str = Depends(verify_admin_access),
) -> AccountEntry:
    """Set the administrator note and the suspension message; an omitted field is unchanged."""
    if not body.values():
        raise typed_error(422, "nothing_to_change", "Give admin_note or suspension_message.")
    return await _set_values(request, admin, account_id, body)


@router.patch(
    "/{account_id}/running-turns",
    response_model=AccountEntry,
    dependencies=[Depends(require_json)],
)
async def set_account_running_turns(
    account_id: str,
    body: AccountRunningTurnsRequest,
    request: Request,
    admin: str = Depends(verify_admin_access),
) -> AccountEntry:
    """Set the account's own cap on running turns; a lower one stops no running turn."""
    return await _set_values(request, admin, account_id, body)


@router.get("/{account_id}/login-events", response_model=LoginEventsResponse)
async def account_login_events(
    account_id: str,
    request: Request,
    limit: int = Query(50, ge=1, le=200),
    _admin: str = Depends(verify_admin_access),
) -> LoginEventsResponse:
    """The account's most recent sign-in attempts, newest first."""
    rows = await required_storage(request).local_accounts.login_events(
        account_id=account_id, limit=limit
    )
    return LoginEventsResponse(events=[LoginEventEntry(**row) for row in rows])


@router.get("/{account_id}/credentials", response_model=ConnectedCredentialsResponse)
async def account_credentials(
    account_id: str, request: Request, _admin: str = Depends(verify_admin_access)
) -> ConnectedCredentialsResponse:
    """What the account has connected that holds a credential, never the credential."""
    if await required_storage(request).local_accounts.get_account(account_id) is None:
        raise AccountNotFound(account_id)
    listed = await connected_credentials(require_store(app_storage(request)), account_id=account_id)
    return ConnectedCredentialsResponse(
        credentials=[ConnectedCredential(**item) for item in listed]
    )


@router.get("/{account_id}/impact", response_model=AccountImpactResponse)
async def account_impact(
    account_id: str, request: Request, _admin: str = Depends(verify_admin_access)
) -> AccountImpactResponse:
    """What withdrawing access, suspending, closing or erasing the account would reach now."""
    if await required_storage(request).local_accounts.get_account(account_id) is None:
        raise AccountNotFound(account_id)
    counted = await require_store(app_storage(request)).admin_account_impact.account_impact(
        account_id
    )
    return AccountImpactResponse(**counted)


@router.post(
    "/{account_id}/erase",
    response_model=EraseAccountResponse,
    dependencies=[Depends(require_json)],
)
async def erase_account(
    account_id: str,
    body: EraseAccountRequest,
    request: Request,
    admin: str = Depends(verify_admin_access),
) -> EraseAccountResponse:
    """Erase a deleted account and all its Agent data; its id typed out again confirms it.

    Sandbox deletion archives and environment snapshots stay in the bucket; their keys come
    back for the operator, with what servers removed from the pool may still hold.
    """
    if body.confirm.strip() != account_id:
        raise typed_error(400, "confirmation_mismatch", "Type the account id to confirm.")
    result = await account_erasure.erase_account(
        require_store(app_storage(request)),
        account_id=account_id,
        actor_id=admin,
        actor_account_id=_actor_account(admin),
        admin_ip=get_client_ip(request),
    )
    return EraseAccountResponse(
        account=account_entry(result.account),
        deleted=result.deleted,
        retained_archives=result.retained_archives,
        retained_snapshots=result.retained_snapshots,
        left_on_removed_hosts=[LeftOnRemovedHost(**held) for held in result.left_on_removed_hosts],
        deleted_teams=result.deleted_teams,
        handed_environments=result.handed_environments,
    )


@router.get("/{account_id}/teams", response_model=OwnedTeamsResponse)
async def owned_teams(
    account_id: str, request: Request, _admin: str = Depends(verify_admin_access)
) -> OwnedTeamsResponse:
    """The active teams the account owns, each with the members it can be handed to."""
    teams = await required_storage(request).local_accounts.owned_teams(account_id)
    return OwnedTeamsResponse(teams=[OwnedTeamEntry(**team) for team in teams])


@router.post(
    "/{account_id}/teams/{team_id}/transfer",
    response_model=OwnedTeamsResponse,
    dependencies=[Depends(require_json)],
)
async def transfer_team(
    account_id: str,
    team_id: str,
    body: TransferTeamRequest,
    request: Request,
    admin: str = Depends(verify_admin_access),
) -> OwnedTeamsResponse:
    """Hand a deleted account's team to one of its members, so erasure leaves the team intact."""
    teams = await required_storage(request).local_accounts.transfer_owned_team(
        account_id=account_id,
        team_id=team_id,
        user_id=body.user_id,
        actor_id=admin,
        admin_ip=get_client_ip(request),
    )
    return OwnedTeamsResponse(teams=[OwnedTeamEntry(**team) for team in teams])


async def _terminate(storage: Any, account_id: str, generation: int) -> None:
    try:
        await terminate_owner_access(storage, account_id, generation=generation)
    except Exception:
        logger.warning(
            "agent_owner_access_termination_deferred",
            exc_info=True,
            extra={"event": "agent_owner_access_termination_deferred", "user_id": account_id},
        )
