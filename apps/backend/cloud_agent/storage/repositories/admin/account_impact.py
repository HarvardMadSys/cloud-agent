"""What an administrator's action on an account would reach, counted before it is taken.

Ending an account's work is
:func:`cloud_agent.application.accounts.owner_termination.terminate_owner_access`; each count is a
row that pass changes. Erasure's counts are read with the statements erasure itself runs
(:mod:`cloud_agent.storage._sql.local_erasure`).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.storage._sql.erasure_leftovers import (
    UNDELETED_SANDBOXES_SQL,
    account_holders,
)
from cloud_agent.storage._sql.local_accounts import TERMINATION_OPEN_SQL
from cloud_agent.storage._sql.local_erasure import (
    HOST_UNSETTLED_RUNS_SQL,
    LIVE_ACTION_RUNS_SQL,
    OWNED_TEAMS_SQL,
    RETAINED_ARCHIVES_SQL,
    RETAINED_SNAPSHOTS_SQL,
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
    # Erasure's host check refuses on these as on ``unsettled_environment_runs``.
    "environment_actions": _count(LIVE_ACTION_RUNS_SQL),
    "sessions": (
        "SELECT count(*) FROM agent_local_sessions "
        "WHERE account_id = $1 AND revoked_at IS NULL AND expires_at > NOW()"
    ),
    "sandboxes": _count(UNDELETED_SANDBOXES_SQL),
    "unsettled_environment_runs": _count(HOST_UNSETTLED_RUNS_SQL),
    "retained_archives": _count(RETAINED_ARCHIVES_SQL),
    "retained_snapshots": _count(RETAINED_SNAPSHOTS_SQL),
    # Environments the account made in a team still active, which erasure hands over.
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

#: A row whose tokens GitHub refused (``clear_github_tokens``) stays, empty. A deleted account's
#: stays until it is erased.
_GITHUB_TOKENS_SQL = """
SELECT count(*) FROM agent_github_accounts g
WHERE g.access_token_ciphertext IS NOT NULL
  AND NOT EXISTS (
      SELECT 1 FROM agent_local_accounts a WHERE a.id = g.user_id AND a.status = 'deleted'
  )
"""


class PostgresAdminAccountImpactQueries:
    """Counts behind an administrator's confirmation of an account action or a changed address.

    Nothing here is fenced by ownership: the routes that read it require an administrator.
    """

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Use the shared Agent database pool."""
        self._pool = pool

    async def account_impact(self, account_id: str) -> dict[str, Any]:
        """The account's counts, and ``termination_open``.

        What ending its access stops: ``running_turns``, ``queued_turns``,
        ``waiting_messages`` (in queues not paused yet), ``active_goals``,
        ``live_sandboxes`` (running groups whose every member is its own),
        ``resident_chats``, ``environment_runs`` (tests and prebuilds queued
        or running), ``environment_actions`` and ``sessions`` (live sign-ins).
        What erasure checks and settles: ``sandboxes`` not yet deleted,
        ``unsettled_environment_runs`` a host has yet to clean up,
        ``hosts_to_clear``, asked to delete what moved sandboxes left there,
        ``left_on_removed_hosts`` with what removed hosts may still hold,
        ``retained_archives`` and ``retained_snapshots`` left in the bucket,
        ``team_environments`` it made in active teams, and the active teams it
        owns, ``teams_alone`` and ``teams_shared``.
        """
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
            holders = await account_holders(conn, account_id)
            found["hosts_to_clear"] = list(holders.asked)
            found["left_on_removed_hosts"] = holders.left
            found["termination_open"] = bool(await conn.fetchval(TERMINATION_OPEN_SQL, account_id))
        return found

    async def provider_links(self, issuer: str, actor_account_id: str | None) -> dict[str, Any]:
        """Accounts linked to the sign-in provider at ``issuer``.

        ``accounts``, ``administrators``, ``provider_only`` (no other way to
        sign in) and ``includes_you`` (``actor_account_id`` is one of them).
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(_PROVIDER_LINKS_SQL, issuer, actor_account_id)
        return {
            "accounts": int(row["accounts"]),
            "administrators": int(row["administrators"]),
            "provider_only": int(row["provider_only"]),
            "includes_you": bool(row["includes_you"]),
        }

    async def github_tokens(self) -> int:
        """The users with a saved GitHub token, whatever address it is for."""
        async with self._pool.acquire() as conn:
            return int(await conn.fetchval(_GITHUB_TOKENS_SQL))
