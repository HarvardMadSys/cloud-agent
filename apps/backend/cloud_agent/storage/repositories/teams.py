"""Postgres storage for teams, memberships, invitations and join requests.

**One lock order.** Every write locks the team row first (``FOR UPDATE``), then the invitation, the
request and the memberships. Claiming starts from a link token, so it reads the invitation's team
without a lock, locks that team, and only then the invitation.

**The caller's membership is read where the write commits**, inside the transaction holding the team
lock, so a membership that ended a moment earlier cannot authorize anything.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import asyncpg

from cloud_agent.domain.ids import new_team_id, new_team_invitation_id, new_team_join_request_id
from cloud_agent.domain.teams import (
    LISTING_LIMIT,
    MAX_OPEN_INVITATIONS,
    MAX_OWNED_TEAMS,
    MAX_TEAM_MEMBERS,
    ApplicantRecord,
    AuditRecord,
    InvitationRecord,
    InvitationUnavailable,
    MemberRecord,
    MemberRole,
    OwnJoinRequestRecord,
    TeamConflict,
    TeamForbidden,
    TeamNotFound,
    TeamRecord,
)
from cloud_agent.storage._sql.teams import (
    APPLICANT_VIEW,
    TEAM_NOT_FOUND,
    applicant_from_row,
    close_pending,
    hand_over,
)

if TYPE_CHECKING:
    from datetime import timedelta

_TEAM_VIEW = """
    SELECT t.id, t.name, t.owner_user_id, t.revision, t.created_at, m.role AS member_role,
           (SELECT count(*) FROM agent_team_members AS active
             WHERE active.team_id = t.id AND active.state = 'active') AS member_count
      FROM agent_teams AS t
      JOIN agent_team_members AS m
        ON m.team_id = t.id AND m.user_id = $1 AND m.state = 'active'
     WHERE t.state = 'active'
"""

_INVITATION_VIEW = """
    SELECT i.id, i.created_by_user_id, i.expires_at, i.created_at,
           CASE WHEN i.state = 'open' AND i.expires_at <= NOW() THEN 'expired'
                ELSE i.state END AS status,
           r.user_id AS claimed_by_user_id,
           CASE WHEN r.state = 'pending' AND i.expires_at <= NOW() THEN 'expired'
                ELSE r.state END AS request_state
      FROM agent_team_invitations AS i
      LEFT JOIN agent_team_join_requests AS r ON r.invitation_id = i.id
"""

_OWN_REQUEST_VIEW = """
    SELECT r.id, r.team_id, t.name AS team_name, i.created_by_user_id AS inviter_user_id,
           COALESCE(p.first_name, '') AS inviter_first_name,
           COALESCE(p.last_name, '') AS inviter_last_name, r.created_at, i.expires_at,
           CASE WHEN r.state = 'pending' AND i.expires_at <= NOW() THEN 'expired'
                ELSE r.state END AS state
      FROM agent_team_join_requests AS r
      JOIN agent_team_invitations AS i ON i.id = r.invitation_id
      JOIN agent_teams AS t ON t.id = r.team_id
      LEFT JOIN agent_user_profiles AS p ON p.user_id = i.created_by_user_id
"""

_OWNER_ONLY = "Only the team owner can do this."


def _team(row: asyncpg.Record, actor: str) -> TeamRecord:
    return TeamRecord(
        id=row["id"],
        name=row["name"],
        owner_user_id=row["owner_user_id"],
        revision=row["revision"],
        member_count=row["member_count"],
        created_at=row["created_at"],
        role="owner" if row["owner_user_id"] == actor else row["member_role"],
    )


def _invitation(row: asyncpg.Record) -> InvitationRecord:
    return InvitationRecord(**row)


def _own_request(row: asyncpg.Record) -> OwnJoinRequestRecord:
    return OwnJoinRequestRecord(**row)


def _revision_conflict() -> TeamConflict:
    return TeamConflict("This team changed. Reload it and try again.", code="revision_conflict")


class PostgresTeamRepository:
    """Teams and the invitation flow over the assembled pool, fenced per acting account.

    Every operation takes the acting account and decides inside its own transaction whether that
    account may act: a caller who is not an active member of an active team gets
    :class:`~cloud_agent.domain.teams.TeamNotFound`, and a member whose role does not allow the
    requested change gets :class:`~cloud_agent.domain.teams.TeamForbidden`. Agent access and any
    other outside check are decided before the call; the store re-reads membership where it
    commits, so a decision made a moment earlier cannot outlive it.
    """

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Reuse the assembled persistence pool."""
        self._pool = pool

    async def _lock_team(
        self,
        conn: asyncpg.Connection,
        actor: str,
        team_id: str,
        *,
        owner: bool = False,
        manager: bool = False,
        lock: bool = True,
    ) -> asyncpg.Record:
        """Lock an active team and optionally require owner or management rights.

        Reads pass ``lock=False``: they check the same membership without
        queueing behind the team's writers.
        """
        team = await conn.fetchrow(
            "SELECT id, name, owner_user_id, revision FROM agent_teams "
            "WHERE id = $1 AND state = 'active'" + (" FOR UPDATE" if lock else ""),
            team_id,
        )
        member_role = team is not None and await conn.fetchval(
            "SELECT role FROM agent_team_members "
            "WHERE team_id = $1 AND user_id = $2 AND state = 'active'",
            team_id,
            actor,
        )
        if team is None or not member_role:
            raise TeamNotFound(TEAM_NOT_FOUND)
        if owner and team["owner_user_id"] != actor:
            raise TeamForbidden(_OWNER_ONLY)
        if manager and team["owner_user_id"] != actor and member_role != "admin":
            raise TeamForbidden("Only a team owner or admin can do this.")
        return team

    async def _team_view(self, conn: asyncpg.Connection, actor: str, team_id: str) -> TeamRecord:
        row = await conn.fetchrow(_TEAM_VIEW + " AND t.id = $2", actor, team_id)
        if row is None:
            raise TeamNotFound(TEAM_NOT_FOUND)
        return _team(row, actor)

    @staticmethod
    async def _audit(
        conn: asyncpg.Connection,
        team_id: str,
        actor: str,
        action: str,
        *,
        target_user_id: str | None = None,
        target_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        await conn.execute(
            "INSERT INTO agent_team_audit_events "
            "(team_id, actor_user_id, action, target_user_id, target_id, details) "
            "VALUES ($1, $2, $3, $4, $5, $6::jsonb)",
            team_id,
            actor,
            action,
            target_user_id,
            target_id,
            json.dumps(details or {}),
        )

    async def _applicant_view(
        self, conn: asyncpg.Connection, team_id: str, request_id: str
    ) -> ApplicantRecord:
        row = await conn.fetchrow(
            APPLICANT_VIEW + " WHERE r.team_id = $1 AND r.id = $2", team_id, request_id
        )
        if row is None:
            raise TeamNotFound("No such join request.")
        return applicant_from_row(row)

    async def create_team(self, actor: str, *, name: str, request_key: str) -> TeamRecord:
        """Create a team owned by ``actor``, with its owner's membership, in one transaction; a repeated key returns the same team."""
        async with self._pool.acquire() as conn, conn.transaction():
            # One account's creates in turn, so the owned-team limit holds and a replayed key
            # finds the first create.
            await conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended('agent-team-owner:' || $1, 0))",
                actor,
            )
            existing = await conn.fetchval(
                "SELECT id FROM agent_teams WHERE created_by_user_id = $1 AND create_request_key = $2",
                actor,
                request_key,
            )
            if existing is not None:
                return await self._team_view(conn, actor, existing)
            owned = await conn.fetchval(
                "SELECT count(*) FROM agent_teams WHERE owner_user_id = $1 AND state = 'active'",
                actor,
            )
            if owned >= MAX_OWNED_TEAMS:
                raise TeamConflict(
                    f"You can own at most {MAX_OWNED_TEAMS} teams.", code="team_limit_reached"
                )
            team_id = new_team_id()
            await conn.execute(
                "INSERT INTO agent_teams "
                "(id, name, owner_user_id, created_by_user_id, create_request_key) "
                "VALUES ($1, $2, $3, $3, $4)",
                team_id,
                name,
                actor,
                request_key,
            )
            await conn.execute(
                "INSERT INTO agent_team_members (team_id, user_id) VALUES ($1, $2)",
                team_id,
                actor,
            )
            await self._audit(conn, team_id, actor, "team_created")
            return await self._team_view(conn, actor, team_id)

    async def list_teams(self, actor: str) -> list[TeamRecord]:
        """Return the active teams ``actor`` is an active member of, by name, then id, so equal names keep a stable order."""
        rows = await self._pool.fetch(_TEAM_VIEW + " ORDER BY t.name, t.id", actor)
        return [_team(row, actor) for row in rows]

    async def get_team(self, actor: str, team_id: str) -> TeamRecord:
        """Return one team ``actor`` is an active member of."""
        async with self._pool.acquire() as conn:
            return await self._team_view(conn, actor, team_id)

    async def rename_team(
        self, actor: str, team_id: str, *, name: str, expected_revision: int
    ) -> TeamRecord:
        """Rename at the revision the owner or admin read; the same name changes nothing."""
        async with self._pool.acquire() as conn, conn.transaction():
            team = await self._lock_team(conn, actor, team_id, manager=True)
            if team["revision"] != expected_revision:
                raise _revision_conflict()
            if team["name"] != name:
                await conn.execute(
                    "UPDATE agent_teams SET name = $2, revision = revision + 1, "
                    "updated_at = NOW() WHERE id = $1",
                    team_id,
                    name,
                )
                await self._audit(conn, team_id, actor, "team_renamed", details={"name": name})
            return await self._team_view(conn, actor, team_id)

    async def delete_team(self, actor: str, team_id: str, *, expected_revision: int) -> None:
        """Delete a team at the revision the owner read, closing its invitations.

        Nobody can read it or claim its links afterwards.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            team = await self._lock_team(conn, actor, team_id, owner=True)
            if team["revision"] != expected_revision:
                raise _revision_conflict()
            await close_pending(conn, team_id, actor)
            await conn.execute(
                "UPDATE agent_teams SET state = 'deleted', deleted_at = NOW(), "
                "revision = revision + 1, updated_at = NOW() WHERE id = $1",
                team_id,
            )
            await self._audit(conn, team_id, actor, "team_deleted")

    async def list_members(self, actor: str, team_id: str) -> list[MemberRecord]:
        """Return the team's active members, owner first, read in the transaction that confirms ``actor`` is on it."""
        async with self._pool.acquire() as conn, conn.transaction(isolation="repeatable_read"):
            team = await self._team_view(conn, actor, team_id)
            rows = await conn.fetch(
                """
                SELECT m.user_id, m.role, m.joined_at, COALESCE(p.first_name, '') AS first_name,
                       COALESCE(p.last_name, '') AS last_name
                  FROM agent_team_members AS m
                  LEFT JOIN agent_user_profiles AS p ON p.user_id = m.user_id
                 WHERE m.team_id = $1 AND m.state = 'active'
                 ORDER BY (m.user_id = $2) DESC, (m.role = 'admin') DESC, m.joined_at, m.user_id
                """,
                team_id,
                team.owner_user_id,
            )
        return [
            MemberRecord(
                user_id=row["user_id"],
                first_name=row["first_name"],
                last_name=row["last_name"],
                joined_at=row["joined_at"],
                role="owner" if row["user_id"] == team.owner_user_id else row["role"],
            )
            for row in rows
        ]

    @staticmethod
    async def _depart(conn: asyncpg.Connection, team_id: str, user_id: str, state: str) -> bool:
        """End an active membership and advance its access generation."""
        ended = await conn.fetchval(
            "UPDATE agent_team_members SET state = $3, departed_at = NOW(), "
            "access_generation = access_generation + 1, updated_at = NOW() "
            "WHERE team_id = $1 AND user_id = $2 AND state = 'active' RETURNING TRUE",
            team_id,
            user_id,
            state,
        )
        return bool(ended)

    async def leave_team(self, actor: str, team_id: str) -> None:
        """End ``actor``'s own membership; the owner must transfer or delete first."""
        async with self._pool.acquire() as conn, conn.transaction():
            team = await self._lock_team(conn, actor, team_id)
            if team["owner_user_id"] == actor:
                raise TeamConflict(
                    "Transfer ownership or delete the team before leaving.",
                    code="owner_cannot_leave",
                )
            await self._depart(conn, team_id, actor, "left")
            await close_pending(conn, team_id, actor, inviter=actor)
            await self._audit(conn, team_id, actor, "member_left", target_user_id=actor)

    async def remove_member(self, actor: str, team_id: str, user_id: str) -> None:
        """Owners remove non-owners; admins may only remove ordinary members."""
        async with self._pool.acquire() as conn, conn.transaction():
            team = await self._lock_team(conn, actor, team_id, manager=True)
            if user_id == team["owner_user_id"]:
                if user_id != actor:
                    raise TeamForbidden(_OWNER_ONLY)
                raise TeamConflict(
                    "Transfer ownership or delete the team before leaving.",
                    code="owner_cannot_leave",
                )
            target_role = await conn.fetchval(
                "SELECT role FROM agent_team_members "
                "WHERE team_id = $1 AND user_id = $2 AND state = 'active'",
                team_id,
                user_id,
            )
            if target_role is None:
                raise TeamNotFound("No such member.")
            if team["owner_user_id"] != actor and target_role != "member":
                raise TeamForbidden("Admins may only remove ordinary members.")
            if not await self._depart(conn, team_id, user_id, "removed"):
                raise TeamNotFound("No such member.")
            await close_pending(conn, team_id, actor, inviter=user_id)
            await self._audit(conn, team_id, actor, "member_removed", target_user_id=user_id)

    async def set_member_role(
        self, actor: str, team_id: str, user_id: str, *, role: MemberRole, expected_revision: int
    ) -> TeamRecord:
        """Grant or revoke admin as the owner, checked under the team lock; ownership uses its own transfer flow."""
        async with self._pool.acquire() as conn, conn.transaction():
            team = await self._lock_team(conn, actor, team_id, owner=True)
            if team["revision"] != expected_revision:
                raise _revision_conflict()
            if user_id == team["owner_user_id"]:
                raise TeamConflict(
                    "Use ownership transfer to change the owner.", code="already_owner"
                )
            previous = await conn.fetchval(
                "SELECT role FROM agent_team_members "
                "WHERE team_id = $1 AND user_id = $2 AND state = 'active'",
                team_id,
                user_id,
            )
            if previous is None:
                raise TeamNotFound("No such member.")
            if previous != role:
                await conn.execute(
                    "UPDATE agent_team_members SET role = $3, updated_at = NOW() "
                    "WHERE team_id = $1 AND user_id = $2",
                    team_id,
                    user_id,
                    role,
                )
                await conn.execute(
                    "UPDATE agent_teams SET revision = revision + 1, updated_at = NOW() WHERE id = $1",
                    team_id,
                )
                if role == "member":
                    await close_pending(conn, team_id, actor, inviter=user_id)
                await self._audit(
                    conn,
                    team_id,
                    actor,
                    "member_role_changed",
                    target_user_id=user_id,
                    details={"from": previous, "to": role},
                )
            return await self._team_view(conn, actor, team_id)

    async def transfer_ownership(
        self, actor: str, team_id: str, *, user_id: str, expected_revision: int
    ) -> TeamRecord:
        """Make an active member the owner and close pending invitations; the old owner stays as a member."""
        async with self._pool.acquire() as conn, conn.transaction():
            team = await self._lock_team(conn, actor, team_id, owner=True)
            if team["revision"] != expected_revision:
                raise _revision_conflict()
            if user_id == actor:
                raise TeamConflict("You already own this team.", code="already_owner")
            target = await conn.fetchval(
                "SELECT TRUE FROM agent_team_members "
                "WHERE team_id = $1 AND user_id = $2 AND state = 'active' FOR UPDATE",
                team_id,
                user_id,
            )
            if not target:
                raise TeamNotFound("No such member.")
            await hand_over(conn, team_id, actor, user_id)
            await self._audit(conn, team_id, actor, "ownership_transferred", target_user_id=user_id)
            return await self._team_view(conn, actor, team_id)

    async def create_invitation(
        self,
        actor: str,
        team_id: str,
        *,
        request_key: str,
        token_hash: bytes,
        ttl: timedelta,
    ) -> tuple[InvitationRecord, bool]:
        """Store a new invitation, or return the one this key already made.

        The flag is ``True`` only when this call stored ``token_hash``; a replay
        returns the earlier invitation and ``False``, whose token is gone.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            await self._lock_team(conn, actor, team_id, manager=True)
            existing = await conn.fetchrow(
                _INVITATION_VIEW
                + " WHERE i.team_id = $1 AND i.created_by_user_id = $2 AND i.request_key = $3",
                team_id,
                actor,
                request_key,
            )
            if existing is not None:
                return _invitation(existing), False
            outstanding = await conn.fetchval(
                "SELECT count(*) FROM agent_team_invitations "
                "WHERE team_id = $1 AND state = 'open' AND expires_at > NOW()",
                team_id,
            )
            if outstanding >= MAX_OPEN_INVITATIONS:
                raise TeamConflict(
                    f"This team already has {MAX_OPEN_INVITATIONS} open invitations. "
                    "Revoke one before creating another.",
                    code="invitation_limit_reached",
                )
            invitation_id = new_team_invitation_id()
            await conn.execute(
                "INSERT INTO agent_team_invitations "
                "(id, team_id, created_by_user_id, request_key, token_hash, expires_at) "
                "VALUES ($1, $2, $3, $4, $5, NOW() + $6::interval)",
                invitation_id,
                team_id,
                actor,
                request_key,
                token_hash,
                ttl,
            )
            await self._audit(conn, team_id, actor, "invitation_created", target_id=invitation_id)
            row = await conn.fetchrow(_INVITATION_VIEW + " WHERE i.id = $1", invitation_id)
            return _invitation(row), True

    async def list_invitations(self, actor: str, team_id: str) -> list[InvitationRecord]:
        """Return all actionable invitations and bounded recent history; owner or admin."""
        async with self._pool.acquire() as conn, conn.transaction():
            await self._lock_team(conn, actor, team_id, manager=True, lock=False)
            rows = await conn.fetch(
                _INVITATION_VIEW
                + """ WHERE i.team_id = $1 AND (
                    (i.expires_at > NOW() AND (i.state = 'open' OR
                        (i.state = 'claimed' AND r.state = 'pending')))
                    OR i.id IN (SELECT id FROM agent_team_invitations WHERE team_id = $1
                                ORDER BY created_at DESC, id LIMIT $2)
                ) ORDER BY i.created_at DESC, i.id""",
                team_id,
                LISTING_LIMIT,
            )
        return [_invitation(row) for row in rows]

    async def revoke_invitation(self, actor: str, team_id: str, invitation_id: str) -> None:
        """Revoke an invitation and cancel a pending request made with it."""
        async with self._pool.acquire() as conn, conn.transaction():
            await self._lock_team(conn, actor, team_id, manager=True)
            state = await conn.fetchval(
                "SELECT state FROM agent_team_invitations WHERE team_id = $1 AND id = $2 FOR UPDATE",
                team_id,
                invitation_id,
            )
            if state is None:
                raise TeamNotFound("No such invitation.")
            if state == "revoked":
                return
            if state == "claimed":
                request_state = await conn.fetchval(
                    "SELECT state FROM agent_team_join_requests WHERE invitation_id = $1 FOR UPDATE",
                    invitation_id,
                )
                if request_state != "pending":
                    raise TeamConflict(
                        "This invitation has already been used.", code="invitation_closed"
                    )
                await conn.execute(
                    "UPDATE agent_team_join_requests SET state = 'cancelled', "
                    "decided_at = NOW(), decided_by_user_id = $2 WHERE invitation_id = $1",
                    invitation_id,
                    actor,
                )
            await conn.execute(
                "UPDATE agent_team_invitations SET state = 'revoked', revoked_at = NOW() WHERE id = $1",
                invitation_id,
            )
            await self._audit(conn, team_id, actor, "invitation_revoked", target_id=invitation_id)

    async def claim_invitation(self, actor: str, *, token_hash: bytes) -> OwnJoinRequestRecord:
        """Turn a valid link into ``actor``'s join request; repeating returns it.

        A claimed link becomes the claimant's alone.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            team_id = await conn.fetchval(
                "SELECT team_id FROM agent_team_invitations WHERE token_hash = $1", token_hash
            )
            if team_id is None:
                raise InvitationUnavailable("This invitation link is no longer valid.")
            team_active = await conn.fetchval(
                "SELECT state = 'active' FROM agent_teams WHERE id = $1 FOR UPDATE", team_id
            )
            invitation = await conn.fetchrow(
                "SELECT id, state, expires_at <= NOW() AS expired "
                "FROM agent_team_invitations WHERE token_hash = $1 FOR UPDATE",
                token_hash,
            )
            if not team_active or invitation is None:
                raise InvitationUnavailable("This invitation link is no longer valid.")
            member = await conn.fetchval(
                "SELECT TRUE FROM agent_team_members "
                "WHERE team_id = $1 AND user_id = $2 AND state = 'active'",
                team_id,
                actor,
            )
            if invitation["state"] == "claimed":
                own = await conn.fetchrow(
                    _OWN_REQUEST_VIEW + " WHERE r.invitation_id = $1 AND r.user_id = $2",
                    invitation["id"],
                    actor,
                )
                if own is None:
                    raise InvitationUnavailable("This invitation link is no longer valid.")
                # Claiming again returns the same request. An approval stands only while its
                # membership does: a spent link cannot bring back someone who left.
                if own["state"] == "approved" and not member:
                    raise TeamConflict(
                        "You are no longer a member of this team. "
                        "Ask an owner or admin for a new invitation link.",
                        code="no_longer_member",
                    )
                return _own_request(own)
            if invitation["state"] == "revoked" or invitation["expired"]:
                raise InvitationUnavailable("This invitation link is no longer valid.")
            if member:
                raise TeamConflict("You are already a member of this team.", code="already_member")
            # A request whose link expired can no longer be approved: free its pending slot.
            await conn.execute(
                """
                UPDATE agent_team_join_requests AS r SET state = 'expired', decided_at = NOW()
                  FROM agent_team_invitations AS i
                 WHERE i.id = r.invitation_id AND r.team_id = $1 AND r.user_id = $2
                   AND r.state = 'pending' AND i.expires_at <= NOW()
                """,
                team_id,
                actor,
            )
            request_id = new_team_join_request_id()
            try:
                async with conn.transaction():
                    await conn.execute(
                        "INSERT INTO agent_team_join_requests "
                        "(id, team_id, invitation_id, user_id) VALUES ($1, $2, $3, $4)",
                        request_id,
                        team_id,
                        invitation["id"],
                        actor,
                    )
            except asyncpg.UniqueViolationError:
                raise TeamConflict(
                    "You already asked to join this team. Wait for an owner or admin to decide.",
                    code="request_pending",
                ) from None
            await conn.execute(
                "UPDATE agent_team_invitations SET state = 'claimed' WHERE id = $1",
                invitation["id"],
            )
            await self._audit(conn, team_id, actor, "join_requested", target_id=request_id)
            row = await conn.fetchrow(_OWN_REQUEST_VIEW + " WHERE r.id = $1", request_id)
            return _own_request(row)

    async def list_own_join_requests(self, actor: str) -> list[OwnJoinRequestRecord]:
        """Return ``actor``'s join requests of the last 30 days across teams, newest first."""
        rows = await self._pool.fetch(
            _OWN_REQUEST_VIEW
            + " WHERE r.user_id = $1 AND r.created_at > NOW() - INTERVAL '30 days'"
            " ORDER BY r.created_at DESC, r.id LIMIT $2",
            actor,
            LISTING_LIMIT,
        )
        return [_own_request(row) for row in rows]

    async def list_join_requests(self, actor: str, team_id: str) -> list[ApplicantRecord]:
        """Return the team's pending, unexpired requests, oldest first; owner or admin."""
        async with self._pool.acquire() as conn, conn.transaction():
            await self._lock_team(conn, actor, team_id, manager=True, lock=False)
            rows = await conn.fetch(
                APPLICANT_VIEW
                + " WHERE r.team_id = $1 AND r.state = 'pending' AND i.expires_at > NOW()"
                " ORDER BY r.created_at, r.id LIMIT $2",
                team_id,
                LISTING_LIMIT,
            )
        return [applicant_from_row(row) for row in rows]

    async def get_join_request(self, actor: str, team_id: str, request_id: str) -> ApplicantRecord:
        """Return one of the team's requests; owner or admin."""
        async with self._pool.acquire() as conn, conn.transaction():
            await self._lock_team(conn, actor, team_id, manager=True, lock=False)
            return await self._applicant_view(conn, team_id, request_id)

    async def decide_join_request(
        self, actor: str, team_id: str, request_id: str, *, approve: bool
    ) -> ApplicantRecord:
        """Approve or decline a pending request within the link's lifetime; repeating the decision returns it."""
        async with self._pool.acquire() as conn, conn.transaction():
            await self._lock_team(conn, actor, team_id, manager=True)
            request = await conn.fetchrow(
                "SELECT r.user_id, r.state, i.expires_at <= NOW() AS expired "
                "FROM agent_team_join_requests AS r "
                "JOIN agent_team_invitations AS i ON i.id = r.invitation_id "
                "WHERE r.team_id = $1 AND r.id = $2 FOR UPDATE OF r",
                team_id,
                request_id,
            )
            if request is None:
                raise TeamNotFound("No such join request.")
            decided = "approved" if approve else "declined"
            if request["state"] == decided:
                return await self._applicant_view(conn, team_id, request_id)
            if request["state"] != "pending":
                raise TeamConflict(
                    "This request was already decided or withdrawn.", code="request_closed"
                )
            if request["expired"]:
                raise TeamConflict(
                    "This request expired with its invitation. Send a new invitation.",
                    code="request_expired",
                )
            applicant = request["user_id"]
            if approve:
                members = await conn.fetchval(
                    "SELECT count(*) FROM agent_team_members WHERE team_id = $1 AND state = 'active'",
                    team_id,
                )
                if members >= MAX_TEAM_MEMBERS:
                    raise TeamConflict(
                        f"A team can have at most {MAX_TEAM_MEMBERS} members.", code="team_full"
                    )
                # A returning member moves to a new access generation, so nothing fenced to the
                # old one comes back.
                await conn.execute(
                    """
                    INSERT INTO agent_team_members (team_id, user_id) VALUES ($1, $2)
                    ON CONFLICT (team_id, user_id) DO UPDATE
                       SET state = 'active', role = 'member', departed_at = NULL, joined_at = NOW(),
                           access_generation = agent_team_members.access_generation + 1,
                           updated_at = NOW()
                     WHERE agent_team_members.state <> 'active'
                    """,
                    team_id,
                    applicant,
                )
            await conn.execute(
                "UPDATE agent_team_join_requests SET state = $2, decided_at = NOW(), "
                "decided_by_user_id = $3 WHERE id = $1",
                request_id,
                decided,
                actor,
            )
            await self._audit(
                conn,
                team_id,
                actor,
                "join_approved" if approve else "join_declined",
                target_user_id=applicant,
                target_id=request_id,
            )
            return await self._applicant_view(conn, team_id, request_id)

    async def list_audit_events(
        self, actor: str, team_id: str, *, before: int | None, limit: int
    ) -> list[AuditRecord]:
        """Return administrative history newest first, paging backwards from ``before`` (exclusive); owner only."""
        async with self._pool.acquire() as conn, conn.transaction():
            await self._lock_team(conn, actor, team_id, owner=True, lock=False)
            rows = await conn.fetch(
                "SELECT id, actor_user_id, action, target_user_id, target_id, created_at "
                "FROM agent_team_audit_events "
                "WHERE team_id = $1 AND ($2::bigint IS NULL OR id < $2) "
                "ORDER BY id DESC LIMIT $3",
                team_id,
                before,
                limit,
            )
        return [AuditRecord(**row) for row in rows]
