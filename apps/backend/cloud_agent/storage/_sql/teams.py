"""Shared team applicant projection and row decoding."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.domain.teams import ApplicantRecord

if TYPE_CHECKING:
    import asyncpg

APPLICANT_VIEW = """
    SELECT r.id, r.user_id, COALESCE(p.first_name, '') AS first_name,
           COALESCE(p.last_name, '') AS last_name, r.created_at, i.expires_at,
           CASE WHEN r.state = 'pending' AND i.expires_at <= NOW() THEN 'expired'
                ELSE r.state END AS state
      FROM agent_team_join_requests AS r
      JOIN agent_team_invitations AS i ON i.id = r.invitation_id
      LEFT JOIN agent_user_profiles AS p ON p.user_id = r.user_id
"""

TEAM_NOT_FOUND = "No such team."


def applicant_from_row(row: asyncpg.Record) -> ApplicantRecord:
    """Decode the applicant projection shared by member and admin views."""
    return ApplicantRecord(
        id=row["id"],
        user_id=row["user_id"],
        first_name=row["first_name"],
        last_name=row["last_name"],
        state=row["state"],
        created_at=row["created_at"],
        expires_at=row["expires_at"],
    )


async def close_pending(
    conn: asyncpg.Connection, team_id: str, actor: str, *, inviter: str | None = None
) -> None:
    """Cancel undecided requests and revoke every invitation that could still be used."""
    await conn.execute(
        """
        WITH cancelled AS (
            UPDATE agent_team_join_requests
               SET state = 'cancelled', decided_at = NOW(), decided_by_user_id = $2
             WHERE team_id = $1 AND state = 'pending'
               AND invitation_id IN (
                   SELECT id FROM agent_team_invitations
                    WHERE team_id = $1 AND ($3::text IS NULL OR created_by_user_id = $3)
               )
         RETURNING invitation_id
        )
        UPDATE agent_team_invitations
           SET state = 'revoked', revoked_at = NOW()
         WHERE team_id = $1
           AND ($3::text IS NULL OR created_by_user_id = $3)
           AND (state = 'open' OR id IN (SELECT invitation_id FROM cancelled))
        """,
        team_id,
        actor,
        inviter,
    )


async def hand_over(conn: asyncpg.Connection, team_id: str, previous: str, owner: str) -> None:
    """Make an active member the owner of a team the caller has locked."""
    await conn.execute(
        "UPDATE agent_team_members SET role = 'member', updated_at = NOW() "
        "WHERE team_id = $1 AND user_id IN ($2, $3)",
        team_id,
        previous,
        owner,
    )
    await conn.execute(
        "UPDATE agent_teams SET owner_user_id = $2, revision = revision + 1, "
        "updated_at = NOW() WHERE id = $1",
        team_id,
        owner,
    )
    # The previous owner's links and requests are not the new owner's to vouch for.
    await close_pending(conn, team_id, previous)
