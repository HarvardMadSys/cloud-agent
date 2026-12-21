"""What an administrator's action on an account would reach, counted before it is taken.

Withdrawing access, suspending and closing an account (the stored ``delete``)
end its work through :func:`cloud_agent.application.owner_termination.terminate_owner_access`;
each count of :meth:`PostgresAdminAccountImpactQueries.account_impact` is a
row that pass changes: a turn it cancels or stops, a waiting message or goal
it pauses, an environment run it cancels, a sandbox group whose terminals it
kills, a session suspending or closing revokes. Erasing counts what its
pre-checks refuse on and what it settles, read with the statements erasure
itself runs (:mod:`cloud_agent.storage._sql.local_erasure`). Everything is
read in one read-only, repeatable-read transaction, so the counts are one view
of the account; nothing is locked or changed.

:meth:`~PostgresAdminAccountImpactQueries.provider_links` counts the accounts
linked to the sign-in provider at one issuer: a link is stored as the issuer
and the subject together, so changing the issuer setting leaves those links
matching nothing.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.storage._sql.local_accounts import TERMINATION_OPEN_SQL
from cloud_agent.storage._sql.local_erasure import (
    HOST_UNSETTLED_RUNS_SQL,
    LIVE_ACTION_RUNS_SQL,
    OWNED_TEAMS_SQL,
    RETAINED_ARCHIVES_SQL,
    UNDELETED_SANDBOXES_SQL,
)
from cloud_agent.storage.repositories.owner_work import OWNED_LIVE_GROUPS_SQL

if TYPE_CHECKING:
    import asyncpg


def _count(statement: str) -> str:
    return f"SELECT count(*) FROM ({statement}) AS counted"


#: Each count, for one account (``$1``).
_COUNTS = {
    "running_turns": "SELECT count(*) FROM agent_jobs WHERE user_id = $1 AND state = 'running'",
    "queued_turns": "SELECT count(*) FROM agent_jobs WHERE user_id = $1 AND state = 'queued'",
    # Messages in a queue not paused already: ending access pauses those queues.
    "waiting_messages": (
        "SELECT count(*) FROM agent_pending_messages p "
        "JOIN agent_threads t ON t.id = p.thread_id "
        "WHERE p.user_id = $1 AND t.queue_paused_reason IS NULL"
    ),
    "active_goals": (
        "SELECT count(*) FROM agent_threads WHERE user_id = $1 AND goal_state = 'active'"
    ),
    "live_sandboxes": _count(OWNED_LIVE_GROUPS_SQL),
    "resident_chats": (
        "SELECT count(*) FROM agent_thread_sandbox_memberships m "
        "JOIN agent_threads t ON t.id = m.thread_id "
        "WHERE t.user_id = $1 AND m.residency_status <> 'none'"
    ),
    "environment_runs": (
        "SELECT count(*) FROM agent_environment_runs "
        "WHERE user_id = $1 AND state IN ('queued', 'running')"
    ),
    # Erasure's host check (``require_hosts_clean``) refuses on these as on
    # ``unsettled_environment_runs``, so the Erase panel lists them too.
    "environment_actions": _count(LIVE_ACTION_RUNS_SQL),
    "sessions": (
        "SELECT count(*) FROM agent_local_sessions "
        "WHERE account_id = $1 AND revoked_at IS NULL AND expires_at > NOW()"
    ),
    "sandboxes": _count(UNDELETED_SANDBOXES_SQL),
    "unsettled_environment_runs": _count(HOST_UNSETTLED_RUNS_SQL),
    "retained_archives": _count(RETAINED_ARCHIVES_SQL),
    # What erasure hands to each team (``settle_teams``): an environment the
    # account made in a team still active.
    "team_environments": (
        "SELECT count(*) FROM agent_environments e JOIN agent_teams t ON t.id = e.team_id "
        "WHERE e.user_id = $1 AND t.state = 'active'"
    ),
}

_TEAMS_SQL = (
    "SELECT count(*) FILTER (WHERE NOT shared) AS teams_alone, "
    f"count(*) FILTER (WHERE shared) AS teams_shared FROM ({OWNED_TEAMS_SQL}) AS owned"
)

#: Accounts linked at issuer ``$1``; ``$2`` is the acting administrator's
#: account, or NULL for the deployment's token. ``provider_only`` counts those
#: with no other way in (``keeps_a_way_in``): no phone, and no password with a
#: login name or a verified email.
_PROVIDER_LINKS_SQL = """
SELECT count(*) AS accounts,
       count(*) FILTER (WHERE a.is_admin) AS administrators,
       count(*) FILTER (WHERE p.account_id IS NULL AND NOT (
           c.account_id IS NOT NULL AND (n.account_id IS NOT NULL OR e.verified_at IS NOT NULL)
       )) AS provider_only,
       coalesce(bool_or(a.id = $2), FALSE) AS includes_you
FROM agent_local_login_identities v
JOIN agent_local_accounts a ON a.id = v.account_id
LEFT JOIN agent_local_login_identities e ON e.account_id = a.id AND e.kind = 'email'
LEFT JOIN agent_local_login_identities n ON n.account_id = a.id AND n.kind = 'login_name'
LEFT JOIN agent_local_login_identities p ON p.account_id = a.id AND p.kind = 'phone'
LEFT JOIN agent_local_password_credentials c ON c.account_id = a.id
WHERE v.kind = 'provider' AND starts_with(v.value_normalized, $1 || ' ')
  AND a.erased_at IS NULL
"""


class PostgresAdminAccountImpactQueries:
    """Counts behind an administrator's confirmation of an account action or an issuer change."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Use the shared Agent database pool."""
        self._pool = pool

    async def account_impact(self, account_id: str) -> dict[str, Any]:
        """Each count for the account, and whether its earlier termination is still open."""
        async with (
            self._pool.acquire() as conn,
            conn.transaction(isolation="repeatable_read", readonly=True),
        ):
            found: dict[str, Any] = {
                name: int(await conn.fetchval(sql, account_id)) for name, sql in _COUNTS.items()
            }
            teams = await conn.fetchrow(_TEAMS_SQL, account_id)
            found["teams_alone"] = int(teams["teams_alone"])
            found["teams_shared"] = int(teams["teams_shared"])
            found["termination_open"] = bool(await conn.fetchval(TERMINATION_OPEN_SQL, account_id))
        return found

    async def provider_links(self, issuer: str, actor_account_id: str | None) -> dict[str, Any]:
        """The accounts linked at ``issuer``: how many, administrators, without another way in."""
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(_PROVIDER_LINKS_SQL, issuer, actor_account_id)
        return {
            "accounts": int(row["accounts"]),
            "administrators": int(row["administrators"]),
            "provider_only": int(row["provider_only"]),
            "includes_you": bool(row["includes_you"]),
        }


__all__ = ["PostgresAdminAccountImpactQueries"]
