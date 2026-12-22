"""What one account has connected that holds a credential, for its admin page.

Each statement names its columns: no secret column (a ciphertext, a token, a
private key, a login file or its digest) is ever selected, so none can reach
the route. Every kind is read in one repeatable-read transaction, so the list
is one view of the account. Deleted model connections, deleted MCP
connections, archived SSH servers and forgotten kept sign-ins are left out:
nothing can use them again. A row that stores no credential is left out too:
a GitHub connection whose tokens were cleared, and an MCP connection that
stores no token, client secret or program key.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, override

from cloud_agent.ports.admin_queries import AdminCredentialQueries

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
    # A row whose tokens GitHub refused (``clear_github_tokens``) stays, empty;
    # the owner's page reads it as not connected.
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
    # Only a connection that stores a secret: the ones a disconnect clears (a
    # static key or OAuth token, a refresh token, an OAuth client secret) or a
    # program's sealed keys. One with no authentication, or an OAuth sign-in
    # never completed, stores none, whatever its status.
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

#: The newest turn the account started on each source: a model connection's
#: id, or an agent's subscription. A Fork's copies of its source's turns ran on
#: nothing, so they are left out. One pass over the account's turns
#: (``idx_agent_jobs_user``).
_LAST_TURNS_SQL = """
    SELECT model_connection_id AS source, max(created_at) AS at
    FROM agent_jobs
    WHERE user_id = $1 AND model_connection_id IS NOT NULL AND fork_source_job_id IS NULL
    GROUP BY model_connection_id
"""


class PostgresAdminCredentialQueries(AdminCredentialQueries):
    """The rows behind an account's list of connected credentials."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Use the shared Agent database pool."""
        self._pool = pool

    @override
    async def account_credentials(self, account_id: str) -> dict[str, list[dict[str, Any]]]:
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


__all__ = ["PostgresAdminCredentialQueries"]
