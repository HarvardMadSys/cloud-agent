"""Repo grants, OAuth state, the GitHub account and the stored GitLab connection."""

from __future__ import annotations

from collections import defaultdict
from contextlib import asynccontextmanager, contextmanager
from typing import TYPE_CHECKING

from cloud_agent.storage._sql.advisory import LOCK_KEY_SQL, finish_lock_cleanup

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterator
    from typing import Any

    import asyncpg

    from cloud_agent.source_control.account_sessions import (
        GitHubAccountSession,
        GitLabAccountSession,
    )


#: Account locks this process holds at once for one provider, over all users. Each keeps one pooled
#: connection for its provider calls, which a slow provider can stretch to minutes. Each provider
#: has its own, so that one that hangs does not stop the other's renewals. Two for GitHub, two for
#: GitLab and the three that account terminations may hold leave three of the pool's ten.
ACCOUNT_SESSIONS_PER_PROVIDER = 2


class PostgresSourceControlRepository:
    """Repository authorization and the GitLab credentials behind it."""

    def __init__(
        self, pool: asyncpg.Pool, *, _bound_connection: asyncpg.Connection | None = None
    ) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool
        self._bound_connection = _bound_connection
        #: The users whose account lock this process holds or is trying, by provider.
        self._account_locks: defaultdict[str, set[str]] = defaultdict(set)

    @asynccontextmanager
    async def _acquire(self) -> AsyncIterator[asyncpg.Connection]:
        """Reuse the advisory-lock connection inside a scoped account session."""
        if self._bound_connection is not None:
            yield self._bound_connection
            return
        async with self._pool.acquire() as conn:
            yield conn

    @contextmanager
    def _account_place(self, *, provider: str, user_id: str) -> Iterator[bool]:
        """Whether this process may try this account's lock now, and if so its place meanwhile.

        Decided without a connection, so callers that try again and again cost the pool nothing.
        """
        users = self._account_locks[provider]
        if user_id in users or len(users) >= ACCOUNT_SESSIONS_PER_PROVIDER:
            yield False
            return
        users.add(user_id)
        try:
            yield True
        finally:
            users.discard(user_id)

    @asynccontextmanager
    async def _try_serialize_account(
        self, *, provider: str, user_id: str
    ) -> AsyncIterator[PostgresSourceControlRepository | None]:
        lock_key = f"cloud-agent:{provider}-account:{user_id}"
        with self._account_place(provider=provider, user_id=user_id) as may_try:
            if may_try:
                async with self._pool.acquire() as conn:
                    known_free = False
                    try:
                        held = await conn.fetchval(
                            f"SELECT pg_try_advisory_lock({LOCK_KEY_SQL})", lock_key
                        )
                        known_free = not held
                        if held:
                            yield PostgresSourceControlRepository(
                                self._pool, _bound_connection=conn
                            )
                            return
                    finally:
                        if not known_free:
                            await finish_lock_cleanup(conn, lock_key)
        # The connection is back in the pool first, so a caller waiting for the holder holds none.
        yield None

    async def list_repo_grants(self, *, user_id: str) -> list[dict[str, Any]]:
        """Return the installations this user has connected."""
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT installation_id, account_login FROM agent_repo_grants "
                "WHERE user_id = $1 ORDER BY id",
                user_id,
            )
        return [
            {"installation_id": row["installation_id"], "account_login": row["account_login"]}
            for row in rows
        ]

    async def revoke_repo_grant(self, *, user_id: str, installation_id: int) -> bool:
        """Drop one connection. Uninstalling on GitHub is the other half."""
        async with self._pool.acquire() as conn:
            deleted = await conn.fetchval(
                "DELETE FROM agent_repo_grants WHERE user_id = $1 AND installation_id = $2 "
                "RETURNING id",
                user_id,
                installation_id,
            )
        return deleted is not None

    @asynccontextmanager
    async def try_serialize_github_account(
        self, *, user_id: str
    ) -> AsyncIterator[GitHubAccountSession | None]:
        """Take the lock on one user's GitHub authorization if it is free now, else ``None``.

        GitHub's revoke endpoint withdraws the complete user authorization, not
        merely one access token. The OAuth callback therefore takes this lock
        before exchanging its code, while disconnect holds it until the remote
        revoke finishes. A token renewal holds it across its refresh, so
        disconnect never revokes with a token that refresh has just retired. A
        session advisory lock is shared across every control-plane process while
        each bound database mutation commits before its provider call.

        A session keeps one pooled connection for those provider calls, so a
        process holds only a few at once for each provider. ``None`` means that
        another session holds the lock or that this process holds as many as it
        may. It comes at once and with nothing held: whoever waits for its turn
        (:func:`~cloud_agent.source_control.token_renewal.when_unlocked`) tries
        again and keeps no connection meanwhile. The lock itself keeps no order
        among those who try.

        This orders live callers; it cannot make GitHub's external revoke
        atomic with the database across a process crash, so revocation retains
        the endpoint's documented best-effort failure semantics.
        """
        async with self._try_serialize_account(provider="github", user_id=user_id) as session:
            yield session

    @asynccontextmanager
    async def try_serialize_gitlab_account(
        self, *, user_id: str
    ) -> AsyncIterator[GitLabAccountSession | None]:
        """Take the lock on one user's GitLab connection if it is free now, else ``None``.

        The lock spans token exchange/revocation as well as the local mutation,
        so whichever operation enters first completes before the other starts.
        Refresh rotation takes the same lock for claim, provider I/O and store.
        ``None`` means what it does in :meth:`try_serialize_github_account`.
        """
        async with self._try_serialize_account(provider="gitlab", user_id=user_id) as session:
            yield session

    async def connect_github_account(
        self,
        *,
        user_id: str,
        github_user_id: int,
        login: str,
        installations: list[dict[str, Any]],
        connected_to: str,
        access_token_ciphertext: str | None = None,
        access_expires_at: Any = None,
        refresh_token_ciphertext: str | None = None,
        refresh_expires_at: Any = None,
    ) -> None:
        """Record the GitHub account and make its installation grants exactly ``installations``.

        ``connected_to`` is the address of the API that the token is for.
        """
        # One transaction: GitHub said who this is and what they can reach now, so a reconnect
        # drops the grants of an installation the user has lost.
        grants_by_id = {
            int(item["installation_id"]): item.get("account_login") for item in installations
        }
        installation_ids = list(grants_by_id)
        account_logins = list(grants_by_id.values())
        async with self._acquire() as conn, conn.transaction():
            # The generation moves, so a refresh in flight for the old pair loses its lease.
            await conn.execute(
                """
                INSERT INTO agent_github_accounts
                    (user_id, github_user_id, login, access_token_ciphertext,
                     access_expires_at, refresh_token_ciphertext, refresh_expires_at, connected_to)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
                ON CONFLICT (user_id) DO UPDATE SET
                    github_user_id = EXCLUDED.github_user_id,
                    login = EXCLUDED.login,
                    access_token_ciphertext = EXCLUDED.access_token_ciphertext,
                    access_expires_at = EXCLUDED.access_expires_at,
                    refresh_token_ciphertext = EXCLUDED.refresh_token_ciphertext,
                    refresh_expires_at = EXCLUDED.refresh_expires_at,
                    connected_to = EXCLUDED.connected_to,
                    refresh_generation = agent_github_accounts.refresh_generation + 1,
                    refresh_lease_expires_at = NULL,
                    updated_at = NOW()
                """,
                user_id,
                github_user_id,
                login,
                access_token_ciphertext,
                access_expires_at,
                refresh_token_ciphertext,
                refresh_expires_at,
                connected_to,
            )
            await conn.execute(
                "DELETE FROM agent_repo_grants "
                "WHERE user_id = $1 AND NOT (installation_id = ANY($2::bigint[]))",
                user_id,
                installation_ids,
            )
            await conn.execute(
                """
                INSERT INTO agent_repo_grants (user_id, installation_id, account_login)
                SELECT $1, row.installation_id, row.account_login
                FROM UNNEST($2::bigint[], $3::text[]) WITH ORDINALITY
                     AS row(installation_id, account_login, ordinal)
                ORDER BY row.ordinal
                ON CONFLICT (user_id, installation_id)
                DO UPDATE SET account_login = EXCLUDED.account_login
                """,
                user_id,
                installation_ids,
                account_logins,
            )

    async def get_github_account(self, *, user_id: str) -> dict[str, Any] | None:
        """Return the GitHub account this user connected, if any."""
        async with self._acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT github_user_id, login, access_token_ciphertext, access_expires_at,
                       refresh_token_ciphertext, refresh_expires_at, refresh_generation,
                       refresh_lease_expires_at, connected_to, connected_at, updated_at
                FROM agent_github_accounts WHERE user_id = $1
                """,
                user_id,
            )
        return dict(row) if row else None

    async def claim_github_token_refresh(
        self, *, user_id: str, lease_seconds: int, margin_seconds: int
    ) -> dict[str, Any] | None:
        """Take the lease to refresh an expiring token, or ``None`` if it is not ours."""
        # A caller that lost the race reads the row again: the new token, or one still valid.
        async with self._acquire() as conn, conn.transaction():
            locked = await conn.fetchval(
                "SELECT 1 FROM agent_github_accounts WHERE user_id = $1 FOR UPDATE", user_id
            )
            if locked is None:
                return None
            row = await conn.fetchrow(
                """
                UPDATE agent_github_accounts SET
                    refresh_generation = refresh_generation + 1,
                    refresh_lease_expires_at = clock_timestamp() + make_interval(secs => $2)
                WHERE user_id = $1
                  AND refresh_token_ciphertext IS NOT NULL
                  AND access_expires_at IS NOT NULL
                  AND access_expires_at <= clock_timestamp() + make_interval(secs => $3)
                  AND (refresh_lease_expires_at IS NULL OR refresh_lease_expires_at <= clock_timestamp())
                RETURNING refresh_generation, refresh_token_ciphertext,
                          access_token_ciphertext
                """,
                user_id,
                lease_seconds,
                margin_seconds,
            )
        return dict(row) if row else None

    async def store_github_tokens(
        self,
        *,
        user_id: str,
        refresh_generation: int,
        access_token_ciphertext: str,
        access_expires_at: Any,
        refresh_token_ciphertext: str | None,
        refresh_expires_at: Any,
    ) -> bool:
        """Write only if this generation's lease is still live, then release it.

        Expiry makes the claim eligible for takeover and invalidates even a
        same-generation result that returns late.
        """
        async with self._acquire() as conn, conn.transaction():
            locked = await conn.fetchval(
                "SELECT 1 FROM agent_github_accounts WHERE user_id = $1 FOR UPDATE", user_id
            )
            if locked is None:
                return False
            written = await conn.fetchval(
                """
                UPDATE agent_github_accounts SET
                    access_token_ciphertext = $3,
                    access_expires_at = $4,
                    refresh_token_ciphertext = $5,
                    refresh_expires_at = $6,
                    refresh_lease_expires_at = NULL,
                    updated_at = NOW()
                WHERE user_id = $1 AND refresh_generation = $2
                  AND refresh_lease_expires_at > clock_timestamp()
                RETURNING user_id
                """,
                user_id,
                refresh_generation,
                access_token_ciphertext,
                access_expires_at,
                refresh_token_ciphertext,
                refresh_expires_at,
            )
        return written is not None

    async def clear_github_tokens(self, *, user_id: str, access_token_ciphertext: str) -> bool:
        """Forget a token GitHub no longer honours, unless it was replaced meanwhile."""
        # Matched on the ciphertext that failed: a newer one must survive this.
        async with self._acquire() as conn, conn.transaction():
            cleared = await conn.fetchval(
                """
                UPDATE agent_github_accounts SET
                    access_token_ciphertext = NULL,
                    access_expires_at = NULL,
                    refresh_token_ciphertext = NULL,
                    refresh_expires_at = NULL,
                    refresh_generation = refresh_generation + 1,
                    refresh_lease_expires_at = NULL,
                    updated_at = NOW()
                WHERE user_id = $1 AND access_token_ciphertext = $2
                RETURNING user_id
                """,
                user_id,
                access_token_ciphertext,
            )
        return cleared is not None

    async def disconnect_github_account(
        self,
        *,
        user_id: str,
    ) -> dict[str, Any] | None:
        """Atomically take and forget the current account and all of its grants."""
        async with self._acquire() as conn, conn.transaction():
            account = await conn.fetchrow(
                """
                SELECT github_user_id, login, access_token_ciphertext, access_expires_at,
                       refresh_token_ciphertext, refresh_expires_at, refresh_generation,
                       refresh_lease_expires_at, connected_to, connected_at, updated_at
                FROM agent_github_accounts
                WHERE user_id = $1
                FOR UPDATE
                """,
                user_id,
            )
            if account is None:
                return None
            await conn.execute("DELETE FROM agent_repo_grants WHERE user_id = $1", user_id)
            await conn.execute("DELETE FROM agent_github_accounts WHERE user_id = $1", user_id)
        return dict(account)

    async def create_oauth_state(
        self,
        *,
        state_hash: str,
        user_id: str,
        provider: str,
        code_verifier_ciphertext: str | None,
        expires_at: Any,
    ) -> None:
        """Persist a short-lived state without retaining the bearer value."""
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute(
                "DELETE FROM agent_oauth_states WHERE expires_at < clock_timestamp() - INTERVAL '1 day'"
            )
            await conn.execute(
                """
                INSERT INTO agent_oauth_states
                    (state_hash, user_id, provider, code_verifier_ciphertext, expires_at)
                VALUES ($1, $2, $3, $4, $5)
                """,
                state_hash,
                user_id,
                provider,
                code_verifier_ciphertext,
                expires_at,
            )

    async def count_recent_oauth_states(self, *, user_id: str, provider: str, seconds: int) -> int:
        """How many states the user was issued for ``provider`` in the last ``seconds``.

        Read on the database's clock, which ``created_at`` was written with. A
        state is kept a day past its expiry, so a window of up to a day sees
        every one.
        """
        async with self._pool.acquire() as conn:
            count = await conn.fetchval(
                """
                SELECT COUNT(*) FROM agent_oauth_states
                WHERE user_id = $1 AND provider = $2
                  AND created_at > clock_timestamp() - make_interval(secs => $3)
                """,
                user_id,
                provider,
                float(seconds),
            )
        return int(count or 0)

    async def consume_oauth_state(
        self, *, state_hash: str, user_id: str, provider: str
    ) -> dict[str, Any] | None:
        """Consume one live state exactly once for its owning user/provider."""
        async with self._pool.acquire() as conn, conn.transaction():
            locked = await conn.fetchval(
                """
                SELECT 1 FROM agent_oauth_states
                WHERE state_hash = $1 AND user_id = $2 AND provider = $3
                FOR UPDATE
                """,
                state_hash,
                user_id,
                provider,
            )
            if locked is None:
                return None
            row = await conn.fetchrow(
                """
                UPDATE agent_oauth_states
                SET consumed_at = clock_timestamp()
                WHERE state_hash = $1 AND user_id = $2 AND provider = $3
                  AND consumed_at IS NULL AND expires_at > clock_timestamp()
                RETURNING code_verifier_ciphertext
                """,
                state_hash,
                user_id,
                provider,
            )
        return dict(row) if row else None

    async def mark_oauth_state_saved(self, *, state_hash: str, user_id: str, provider: str) -> None:
        """Note that the connection this state authorized is stored."""
        async with self._pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_oauth_states SET saved_at = clock_timestamp() "
                "WHERE state_hash = $1 AND user_id = $2 AND provider = $3",
                state_hash,
                user_id,
                provider,
            )

    async def oauth_state_saved(self, *, state_hash: str, user_id: str, provider: str) -> bool:
        """Whether the connection this user's state authorized is stored."""
        async with self._pool.acquire() as conn:
            saved = await conn.fetchval(
                "SELECT saved_at IS NOT NULL FROM agent_oauth_states "
                "WHERE state_hash = $1 AND user_id = $2 AND provider = $3",
                state_hash,
                user_id,
                provider,
            )
        return bool(saved)

    async def upsert_gitlab_connection(
        self,
        *,
        user_id: str,
        external_user_id: int,
        username: str,
        display_name: str | None,
        web_url: str | None,
        access_token_ciphertext: str,
        refresh_token_ciphertext: str,
        expires_at: Any,
    ) -> int:
        """Store one GitLab.com identity per platform user."""
        # The generation moves, so a refresh in flight for the previous account loses its lease.
        async with self._acquire() as conn, conn.transaction():
            connection_id = await conn.fetchval(
                """
                INSERT INTO agent_gitlab_connections
                    (user_id, external_user_id, username, display_name, web_url,
                     access_token_ciphertext, refresh_token_ciphertext, expires_at)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
                ON CONFLICT (user_id) DO UPDATE SET
                    external_user_id = EXCLUDED.external_user_id,
                    username = EXCLUDED.username,
                    display_name = EXCLUDED.display_name,
                    web_url = EXCLUDED.web_url,
                    access_token_ciphertext = EXCLUDED.access_token_ciphertext,
                    refresh_token_ciphertext = EXCLUDED.refresh_token_ciphertext,
                    expires_at = EXCLUDED.expires_at,
                    refresh_generation = agent_gitlab_connections.refresh_generation + 1,
                    refresh_lease_expires_at = NULL,
                    updated_at = NOW()
                RETURNING id
                """,
                user_id,
                external_user_id,
                username,
                display_name,
                web_url,
                access_token_ciphertext,
                refresh_token_ciphertext,
                expires_at,
            )
        return int(connection_id)

    async def get_gitlab_connection(self, *, user_id: str) -> dict[str, Any] | None:
        """Return the owning user's current GitLab connection, including encrypted tokens."""
        async with self._acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT id, user_id, external_user_id, username, display_name, web_url,
                       access_token_ciphertext, refresh_token_ciphertext, expires_at,
                       refresh_generation, refresh_lease_expires_at
                FROM agent_gitlab_connections WHERE user_id = $1
                """,
                user_id,
            )
        return dict(row) if row else None

    async def claim_gitlab_token_refresh(
        self,
        *,
        connection_id: int,
        user_id: str,
        lease_seconds: int,
        margin_seconds: int,
    ) -> dict[str, Any] | None:
        """Exclusively claim rotation of the current connection's expiring token."""
        async with self._acquire() as conn, conn.transaction():
            locked = await conn.fetchval(
                "SELECT 1 FROM agent_gitlab_connections WHERE id = $1 AND user_id = $2 FOR UPDATE",
                connection_id,
                user_id,
            )
            if locked is None:
                return None
            row = await conn.fetchrow(
                """
                UPDATE agent_gitlab_connections SET
                    refresh_generation = refresh_generation + 1,
                    refresh_lease_expires_at = clock_timestamp() + make_interval(secs => $3)
                WHERE id = $1 AND user_id = $2
                  AND expires_at <= clock_timestamp() + make_interval(secs => $4)
                  AND (refresh_lease_expires_at IS NULL OR refresh_lease_expires_at <= clock_timestamp())
                RETURNING refresh_generation, refresh_token_ciphertext
                """,
                connection_id,
                user_id,
                lease_seconds,
                margin_seconds,
            )
        return dict(row) if row else None

    async def update_gitlab_tokens(
        self,
        *,
        connection_id: int,
        user_id: str,
        refresh_generation: int,
        access_token_ciphertext: str,
        refresh_token_ciphertext: str,
        expires_at: Any,
    ) -> bool:
        """Rotate only while this owner holds the generation and its live lease."""
        async with self._acquire() as conn, conn.transaction():
            locked = await conn.fetchval(
                "SELECT 1 FROM agent_gitlab_connections WHERE id = $1 AND user_id = $2 FOR UPDATE",
                connection_id,
                user_id,
            )
            if locked is None:
                return False
            updated = await conn.fetchval(
                """
                UPDATE agent_gitlab_connections SET
                    access_token_ciphertext = $4,
                    refresh_token_ciphertext = $5,
                    expires_at = $6,
                    refresh_lease_expires_at = NULL,
                    updated_at = NOW()
                WHERE id = $1 AND user_id = $2 AND refresh_generation = $3
                  AND refresh_lease_expires_at > clock_timestamp()
                RETURNING id
                """,
                connection_id,
                user_id,
                refresh_generation,
                access_token_ciphertext,
                refresh_token_ciphertext,
                expires_at,
            )
        return updated is not None

    async def delete_gitlab_connection(
        self,
        *,
        user_id: str,
        connection_id: int,
    ) -> dict[str, Any] | None:
        """Atomically take and delete the current connection when its id matches."""
        async with self._acquire() as conn, conn.transaction():
            connection = await conn.fetchrow(
                """
                SELECT id, user_id, external_user_id, username, display_name, web_url,
                       access_token_ciphertext, refresh_token_ciphertext, expires_at,
                       refresh_generation, refresh_lease_expires_at
                FROM agent_gitlab_connections
                WHERE user_id = $1 AND id = $2
                FOR UPDATE
                """,
                user_id,
                connection_id,
            )
            if connection is None:
                return None
            await conn.execute("DELETE FROM agent_gitlab_connections WHERE id = $1", connection_id)
            return dict(connection)
