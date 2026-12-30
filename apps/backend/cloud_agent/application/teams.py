"""Team flows that need more than the team store: link tokens and account checks.

Approving a request and handing over ownership ask the account directory whether
that account may use Agent now: holding a link or having once signed in is not
admission. A directory that does not answer fails closed.
"""

from __future__ import annotations

import hashlib
import secrets
from typing import TYPE_CHECKING, NamedTuple

from cloud_agent.accounts.directory import OwnerDirectoryError
from cloud_agent.application.conversation_access import Denied, account_access, require_allowed
from cloud_agent.domain.accounts import account_standing
from cloud_agent.domain.teams import INVITATION_TTL, TeamConflict, TeamForbidden, TeamNotFound
from cloud_agent.profile.user_avatar import generate_user_avatar
from cloud_agent.schemas.teams import (
    AdminTeamAuditEvent,
    AdminTeamDetailResponse,
    AdminTeamInvitationCounts,
    AdminTeamMember,
    AdminTeamSummary,
    InvitationCreatedResponse,
    InvitationResponse,
    JoinRequestResponse,
    OwnJoinRequestResponse,
    TeamMemberResponse,
    TeamPerson,
)

if TYPE_CHECKING:
    from collections.abc import Iterable
    from typing import Any

    from cloud_agent.domain.accounts import AccountRecord, AccountStanding
    from cloud_agent.domain.teams import (
        AdminAuditRecord,
        AdminTeamDetail,
        AdminTeamRecord,
        ApplicantRecord,
        InvitationRecord,
        MemberRecord,
        OwnJoinRequestRecord,
        TeamRecord,
    )
    from cloud_agent.schemas.user_profile import CompanionSpecies
    from cloud_agent.storage.assembly import Storage


def new_invitation_token() -> tuple[str, bytes]:
    """Return a fresh 256-bit link token and the hash the store keeps of it."""
    token = secrets.token_urlsafe(32)
    return token, hash_invitation_token(token)


def hash_invitation_token(token: str) -> bytes:
    """Hash a link token for lookup; the token itself is never stored."""
    return hashlib.sha256(token.encode("ascii")).digest()


class _People(NamedTuple):
    """The accounts of the people on one page, read per request and never stored."""

    #: Without an account that could not be read.
    accounts: dict[str, AccountRecord]
    #: Of those who chose one.
    companions: dict[str, CompanionSpecies]

    def display_name(self, user_id: str, first_name: str, last_name: str) -> str:
        """The name of their profile, else their email, else their account's name.

        Never a phone number: a roster shows this to teammates.
        """
        name = " ".join(part for part in (first_name, last_name) if part)
        account = self.accounts.get(user_id)
        if name or account is None:
            return name
        return account.email or account.user_name or account.login_name or ""

    def person(self, user_id: str, first_name: str, last_name: str) -> dict[str, Any]:
        """The fields every row about a person shares."""
        account = self.accounts.get(user_id)
        return {
            "user_id": user_id,
            "display_name": self.display_name(user_id, first_name, last_name),
            "email": account and (account.email or ""),
            "avatar_data_url": generate_user_avatar(
                user_id, companion=self.companions.get(user_id)
            ).data_url,
        }

    def standing(self, user_id: str) -> AccountStanding | None:
        """Whether the account may use Agent and, if not, why, for the admin team pages."""
        account = self.accounts.get(user_id)
        return account_standing(account) if account else None


async def _accounts(owners: Any, user_ids: Iterable[str]) -> dict[str, AccountRecord]:
    """The accounts that can be read: none while the directory does not answer."""
    try:
        return await owners.accounts(dict.fromkeys(user_ids))
    except OwnerDirectoryError:
        return {}


async def _people(store: Storage, owners: Any, user_ids: Iterable[str]) -> _People:
    ids = dict.fromkeys(user_ids)
    return _People(await _accounts(owners, ids), await store.user_profile.companions(ids))


async def _require_admitted(owners: Any, user_id: str, *, message: str, code: str) -> None:
    access = await account_access(owners, user_id)
    if isinstance(access, Denied):
        raise TeamConflict(message, code=code)
    require_allowed(access)


async def member_responses(
    store: Storage, owners: Any, actor: str, members: list[MemberRecord]
) -> list[TeamMemberResponse]:
    """Attach display names, emails and companions to the roster."""
    people = await _people(store, owners, (member.user_id for member in members))
    return [
        TeamMemberResponse(
            **people.person(member.user_id, member.first_name, member.last_name),
            role=member.role,
            joined_at=member.joined_at,
            you=member.user_id == actor,
        )
        for member in members
    ]


async def applicant_responses(
    store: Storage, owners: Any, applicants: list[ApplicantRecord]
) -> list[JoinRequestResponse]:
    """Show each applicant the way the owner needs to recognize them."""
    people = await _people(store, owners, (applicant.user_id for applicant in applicants))
    return [
        JoinRequestResponse(
            **people.person(applicant.user_id, applicant.first_name, applicant.last_name),
            id=applicant.id,
            state=applicant.state,
            created_at=applicant.created_at,
            expires_at=applicant.expires_at,
        )
        for applicant in applicants
    ]


async def own_request_responses(
    owners: Any, requests: list[OwnJoinRequestRecord]
) -> list[OwnJoinRequestResponse]:
    """Name each request's team and inviter, and nothing else of the team."""
    unnamed = (
        request.inviter_user_id
        for request in requests
        if not (request.inviter_first_name or request.inviter_last_name)
    )
    people = _People(await _accounts(owners, unnamed), {})
    return [
        OwnJoinRequestResponse(
            id=request.id,
            team_id=request.team_id,
            team_name=request.team_name,
            inviter_display_name=people.display_name(
                request.inviter_user_id, request.inviter_first_name, request.inviter_last_name
            ),
            state=request.state,
            created_at=request.created_at,
            expires_at=request.expires_at,
        )
        for request in requests
    ]


def invitation_response(invitation: InvitationRecord) -> InvitationResponse:
    """The invitation's metadata, identical whether or not its token is shown."""
    return InvitationResponse(
        id=invitation.id,
        status=invitation.status,
        created_by_user_id=invitation.created_by_user_id,
        created_at=invitation.created_at,
        expires_at=invitation.expires_at,
        claimed_by_user_id=invitation.claimed_by_user_id,
        request_state=invitation.request_state,
    )


async def create_invitation(
    store: Storage, actor: str, team_id: str, *, request_key: str
) -> InvitationCreatedResponse:
    """Mint a link; a replayed key returns the earlier invitation without one."""
    token, token_hash = new_invitation_token()
    invitation, created = await store.teams.create_invitation(
        actor, team_id, request_key=request_key, token_hash=token_hash, ttl=INVITATION_TTL
    )
    return InvitationCreatedResponse(
        invitation=invitation_response(invitation), token=token if created else None
    )


async def decide_join_request(
    store: Storage,
    owners: Any,
    actor: str,
    team_id: str,
    request_id: str,
    *,
    approve: bool,
) -> JoinRequestResponse:
    """Approve only an applicant whose account is admitted now; declining asks nothing."""
    if approve:
        request = await store.teams.get_join_request(actor, team_id, request_id)
        if request.state == "pending":
            await _require_admitted(
                owners,
                request.user_id,
                message="This account cannot use Agent right now, so it cannot join.",
                code="applicant_not_admitted",
            )
    decided = await store.teams.decide_join_request(actor, team_id, request_id, approve=approve)
    (response,) = await applicant_responses(store, owners, [decided])
    return response


async def transfer_ownership(
    store: Storage,
    owners: Any,
    actor: str,
    team_id: str,
    *,
    user_id: str,
    expected_revision: int,
) -> TeamRecord:
    """Hand the team only to a member whose account is admitted now."""
    team = await store.teams.get_team(actor, team_id)
    if team.role != "owner":
        raise TeamForbidden("Only the team owner can do this.")
    if user_id != actor:
        # Before the directory: an owner must not learn a non-member's standing.
        members = await store.teams.list_members(actor, team_id)
        if not any(member.user_id == user_id for member in members):
            raise TeamNotFound("No such member.")
        await _require_admitted(
            owners,
            user_id,
            message="This member cannot use Agent right now, so they cannot own the team.",
            code="owner_not_admitted",
        )
    return await store.teams.transfer_ownership(
        actor, team_id, user_id=user_id, expected_revision=expected_revision
    )


def _summary(team: AdminTeamRecord, people: _People) -> AdminTeamSummary:
    return AdminTeamSummary(
        id=team.id,
        name=team.name,
        state=team.state,
        owner=TeamPerson(
            **people.person(team.owner_user_id, team.owner_first_name, team.owner_last_name)
        ),
        owner_standing=people.standing(team.owner_user_id),
        member_count=team.member_count,
        admin_count=team.admin_count,
        pending_request_count=team.pending_request_count,
        created_at=team.created_at,
        deleted_at=team.deleted_at,
    )


async def admin_team_summaries(
    store: Storage, owners: Any, teams: list[AdminTeamRecord]
) -> list[AdminTeamSummary]:
    """Name each team's owner and say whether it may use Agent; what cannot be read is left out."""
    people = await _people(store, owners, (team.owner_user_id for team in teams))
    return [_summary(team, people) for team in teams]


async def admin_team_detail(
    store: Storage, owners: Any, detail: AdminTeamDetail
) -> AdminTeamDetailResponse:
    """The roster in every membership state, open requests and link counts."""
    people = await _people(
        store,
        owners,
        [
            detail.team.owner_user_id,
            *(member.user_id for member in detail.members),
            *(request.user_id for request in detail.join_requests),
        ],
    )
    return AdminTeamDetailResponse(
        team=_summary(detail.team, people),
        members=[
            AdminTeamMember(
                **people.person(member.user_id, member.first_name, member.last_name),
                role=member.role,
                state=member.state,
                standing=people.standing(member.user_id) if member.state == "active" else None,
                joined_at=member.joined_at,
                departed_at=member.departed_at,
            )
            for member in detail.members
        ],
        join_requests=[
            JoinRequestResponse(
                **people.person(request.user_id, request.first_name, request.last_name),
                id=request.id,
                state=request.state,
                created_at=request.created_at,
                expires_at=request.expires_at,
            )
            for request in detail.join_requests
        ],
        invitations=AdminTeamInvitationCounts(**detail.invitations),
        departed_member_count=detail.departed_count,
    )


async def admin_audit_events(
    store: Storage, owners: Any, events: list[AdminAuditRecord]
) -> list[AdminTeamAuditEvent]:
    """Name each event's actor and target the way the roster names them."""
    people = await _people(
        store,
        owners,
        [
            *(event.actor_user_id for event in events),
            *(event.target_user_id for event in events if event.target_user_id),
        ],
    )
    return [
        AdminTeamAuditEvent(
            id=event.id,
            action=event.action,  # type: ignore[arg-type]
            actor=TeamPerson(
                **people.person(event.actor_user_id, event.actor_first_name, event.actor_last_name)
            ),
            target_user=(
                TeamPerson(
                    **people.person(
                        event.target_user_id, event.target_first_name, event.target_last_name
                    )
                )
                if event.target_user_id
                else None
            ),
            target_id=event.target_id,
            created_at=event.created_at,
        )
        for event in events
    ]
