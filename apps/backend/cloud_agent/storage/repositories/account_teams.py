"""Each account's teams, and handing a deleted account's teams to one of their members.

Erasing an owner never deletes a team others still use
(:func:`cloud_agent.storage._sql.local_erasure.settle_teams`), so an administrator first
hands each such team to an active member whose account may use Agent. Lock order: the
account row, the team, then its members.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.domain.accounts import AccountTransitionRefused
from cloud_agent.storage._sql.local_accounts import locked_account, write_audit
from cloud_agent.storage._sql.teams import hand_over

if TYPE_CHECKING:
    import asyncpg

_OWNED_SQL = """
SELECT t.id, t.name, t.revision FROM agent_teams t
WHERE t.owner_user_id = $1 AND t.state = 'active'
ORDER BY t.id
"""

#: Each active member but the owner, with the identifier their account shows and whether it
#: may use Agent, without which it could not act for the team.
_MEMBERS_SQL = """
SELECT m.team_id, m.user_id, m.role,
       coalesce(e.value, n.value, p.value) AS label, coalesce(x.has_use, FALSE) AS eligible
FROM agent_team_members m
LEFT JOIN agent_local_account_access x ON x.account_id = m.user_id
LEFT JOIN agent_local_login_identities e ON e.account_id = m.user_id AND e.kind = 'email'
LEFT JOIN agent_local_login_identities n ON n.account_id = m.user_id AND n.kind = 'login_name'
LEFT JOIN agent_local_login_identities p ON p.account_id = m.user_id AND p.kind = 'phone'
WHERE m.team_id = ANY($1::text[]) AND m.user_id <> $2 AND m.state = 'active'
ORDER BY m.team_id, (m.role = 'admin') DESC, m.joined_at, m.user_id
"""

_MEMBERSHIPS_SQL = """
SELECT m.user_id, t.id, t.name,
       CASE WHEN t.owner_user_id = m.user_id THEN 'owner' ELSE m.role END AS role
FROM agent_team_members m
JOIN agent_teams t ON t.id = m.team_id
WHERE m.user_id = ANY($1::text[]) AND m.state = 'active' AND t.state = 'active'
ORDER BY m.user_id, (t.owner_user_id = m.user_id) DESC, (m.role = 'admin') DESC, t.name, t.id
"""


class TeamsMixin:
    """Teams of an account; mixed into the local-account repository."""

    _pool: asyncpg.Pool

    async def team_memberships(self, account_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
        """The active teams each listed account is in, owned ones first, with its role."""
        if not account_ids:
            return {}
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(_MEMBERSHIPS_SQL, list(account_ids))
        teams: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            teams.setdefault(row["user_id"], []).append(
                {"id": row["id"], "name": row["name"], "role": row["role"]}
            )
        return teams

    async def owned_teams(self, account_id: str) -> list[dict[str, Any]]:
        """The active teams the account owns, each with the members it can be handed to.

        Those are its other active members whose account may use Agent; the rest are counted.
        """
        async with self._pool.acquire() as conn, conn.transaction(isolation="repeatable_read"):
            return await _owned(conn, account_id)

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
        async with self._pool.acquire() as conn, conn.transaction():
            current = await locked_account(conn, account_id)
            if current.status != "deleted" or current.erased_at is not None:
                raise AccountTransitionRefused(
                    "Only a closed account's teams are handed over by an administrator; an "
                    "active owner transfers its own teams."
                )
            team = await conn.fetchrow(
                "SELECT id FROM agent_teams WHERE id = $1 AND owner_user_id = $2 "
                "AND state = 'active' FOR UPDATE",
                team_id,
                account_id,
            )
            if team is None:
                raise AccountTransitionRefused(
                    "The account does not own this team.", code="team_not_owned"
                )
            if user_id == account_id or not await conn.fetchval(
                "SELECT TRUE FROM agent_team_members "
                "WHERE team_id = $1 AND user_id = $2 AND state = 'active' FOR UPDATE",
                team_id,
                user_id,
            ):
                raise AccountTransitionRefused(
                    "Choose an active member of the team.", code="not_a_member"
                )
            if not await conn.fetchval(
                "SELECT has_use FROM agent_local_account_access WHERE account_id = $1", user_id
            ):
                raise AccountTransitionRefused(
                    "This member cannot use Agent right now, so they cannot own the team.",
                    code="owner_not_admitted",
                )
            await hand_over(conn, team_id, account_id, user_id)
            await conn.execute(
                "INSERT INTO agent_team_audit_events "
                "(team_id, actor_user_id, action, target_user_id, details) "
                "VALUES ($1, $2, 'ownership_transferred', $3, $4::jsonb)",
                team_id,
                actor_id,
                user_id,
                '{"previous_owner_deleted": true}',
            )
            await write_audit(
                conn,
                action="agent.local_account.transfer_team",
                actor_id=actor_id,
                admin_ip=admin_ip,
                account_id=account_id,
                details={"team_id": team_id, "new_owner": user_id},
            )
            return await _owned(conn, account_id)


async def _owned(conn: Any, account_id: str) -> list[dict[str, Any]]:
    teams = [
        dict(row) | {"members": [], "ineligible_members": 0}
        for row in await conn.fetch(_OWNED_SQL, account_id)
    ]
    by_id = {team["id"]: team for team in teams}
    for row in await conn.fetch(_MEMBERS_SQL, list(by_id), account_id):
        team = by_id[row["team_id"]]
        if row["eligible"]:
            team["members"].append(
                {"user_id": row["user_id"], "role": row["role"], "label": row["label"]}
            )
        else:
            team["ineligible_members"] += 1
    return teams
