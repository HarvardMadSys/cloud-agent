"""What one account has connected that holds a credential, for its admin page.

No statement selects a secret column (a ciphertext, a token, a private key, a login file or
its digest), so none can reach the route. Rows that are deleted or store no credential are
left out.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import asyncpg

#: Each kind's live rows for one account (``$1``), oldest first.
_KINDS = {
    "model_connections": """
        SELECT id, name, base_url, enabled, created_at
        FROM agent_model_connections
        WHERE user_id = $1 AND deleted_at IS NULL
        ORDER BY created_at, id
    """,
    "kept_sign_ins": """
        SELECT runtime, updated_at
        FROM agent_subscription_logins
        WHERE user_id = $1 AND login_ciphertext IS NOT NULL
        ORDER BY runtime
    """,
    # A row whose tokens GitHub refused (``clear_github_tokens``) stays, empty.
    "github": """
        SELECT github_user_id, login, connected_at
        FROM agent_github_accounts
        WHERE user_id = $1 AND access_token_ciphertext IS NOT NULL
    """,
    "gitlab": """
        SELECT id, username, web_url, created_at
        FROM agent_gitlab_connections
        WHERE user_id = $1
    """,
    # Only a connection that stores a secret, or a program's sealed keys.
    "mcp": """
        SELECT id, label, url, auth_kind, account_label, auth_config->>'hint' AS hint,
               enabled, status, created_at
        FROM agent_mcp_connections
        WHERE user_id = $1 AND deleted_at IS NULL
          AND (access_token_ciphertext IS NOT NULL
               OR refresh_token_ciphertext IS NOT NULL
               OR client_secret_ciphertext IS NOT NULL
               OR (jsonb_typeof(launch_spec -> 'env_secrets') = 'object'
                   AND launch_spec -> 'env_secrets' <> '{}'::jsonb))
        ORDER BY created_at, id
    """,
    "ssh_servers": """
        SELECT id::text AS id, name, address, port, username, public_key, status, created_at
        FROM agent_ssh_servers
        WHERE user_id = $1 AND archived_at IS NULL
        ORDER BY created_at, id
    """,
}

#: The newest turn the account started on each source: a model connection's id, or an
#: agent's subscription. A Fork's copied turns ran on nothing.
_LAST_TURNS_SQL = """
    SELECT model_connection_id AS source, max(created_at) AS at
    FROM agent_jobs
    WHERE user_id = $1 AND model_connection_id IS NOT NULL AND fork_source_job_id IS NULL
    GROUP BY model_connection_id
"""


class PostgresAdminCredentialQueries:
    """What one account has connected that holds a credential, never the credential.

    Nothing here is fenced by ownership: the route that reads it requires an administrator.
    """

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Use the shared Agent database pool."""
        self._pool = pool

    async def account_credentials(self, account_id: str) -> dict[str, list[dict[str, Any]]]:
        """The account's live rows of each kind, oldest first, without a secret column.

        ``model_connections`` (id, name, base_url, enabled, created_at),
        ``kept_sign_ins`` (runtime, updated_at), ``github`` (github_user_id,
        login, connected_at), ``gitlab`` (id, username, web_url, created_at),
        ``mcp`` (id, label, url, auth_kind, account_label, hint, enabled,
        status, created_at) and ``ssh_servers`` (id, name, address, port,
        username, public_key, status, created_at). ``last_turns`` has one row
        per source the account's turns ran on (``source``, ``at``): the newest
        turn it started there, a Fork's copied turns left out.
        """
        async with (
            self._pool.acquire() as conn,
            conn.transaction(isolation="repeatable_read", readonly=True),
        ):
            found = {
                kind: [dict(row) for row in await conn.fetch(sql, account_id)]
                for kind, sql in _KINDS.items()
            }
            found["last_turns"] = [
                dict(row) for row in await conn.fetch(_LAST_TURNS_SQL, account_id)
            ]
        return found
