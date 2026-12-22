"""Port: repository authorization and the GitLab credentials behind it.

Repo grants, OAuth state, and the stored GitLab connection. Declared here
because the entitlement check needs it without the whole store.

Declared here, beside the code that calls it, so a caller depends on the
operations it needs rather than on the whole persistence surface.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from contextlib import AbstractAsyncContextManager


class GitHubAccountSession(Protocol):
    """GitHub account operations bound to one serialized database connection."""

    async def connect_github_account(
        self,
        *,
        user_id: str,
        github_user_id: int,
        login: str,
        installations: list[dict[str, Any]],
        access_token_ciphertext: str | None = None,
        access_expires_at: Any = None,
        refresh_token_ciphertext: str | None = None,
        refresh_expires_at: Any = None,
    ) -> None:
        """Record the GitHub account and make its installation grants exactly ``installations``."""
        ...

    async def get_github_account(self, *, user_id: str) -> dict[str, Any] | None:
        """Return the GitHub account this user connected, if any."""
        ...

    async def claim_github_token_refresh(
        self, *, user_id: str, lease_seconds: int, margin_seconds: int
    ) -> dict[str, Any] | None:
        """Take the lease to refresh an expiring token, or ``None`` if it is not ours."""
        ...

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
        ...

    async def clear_github_tokens(self, *, user_id: str, access_token_ciphertext: str) -> bool:
        """Forget a token GitHub no longer honours, unless it was replaced meanwhile."""
        ...

    async def disconnect_github_account(
        self,
        *,
        user_id: str,
    ) -> dict[str, Any] | None:
        """Atomically take and forget the current account and all of its grants."""
        ...


class GitLabAccountSession(Protocol):
    """GitLab account operations bound to one serialized database connection."""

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
        ...

    async def get_gitlab_connection(self, *, user_id: str) -> dict[str, Any] | None:
        """Return the owning user's current GitLab connection, including encrypted tokens."""
        ...

    async def claim_gitlab_token_refresh(
        self,
        *,
        connection_id: int,
        user_id: str,
        lease_seconds: int,
        margin_seconds: int,
    ) -> dict[str, Any] | None:
        """Exclusively claim rotation of the current connection's expiring token."""
        ...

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
        ...

    async def delete_gitlab_connection(
        self, *, user_id: str, connection_id: int
    ) -> dict[str, Any] | None:
        """Atomically take and delete the current connection when its id matches."""
        ...


class SourceControlRepository(Protocol):
    """Port: repository authorization and the GitLab credentials behind it."""

    async def list_repo_grants(self, *, user_id: str) -> list[dict[str, Any]]:
        """Return the installations this user has connected."""
        ...

    async def revoke_repo_grant(self, *, user_id: str, installation_id: int) -> bool:
        """Drop one connection. Uninstalling on GitHub is the other half."""
        ...

    def serialize_github_account(
        self, *, user_id: str
    ) -> AbstractAsyncContextManager[GitHubAccountSession]:
        """Serialize whole-grant GitHub authorization changes for one user.

        GitHub's revoke endpoint withdraws the complete user authorization, not
        merely one access token. The OAuth callback therefore takes this lock
        before exchanging its code, while disconnect holds it until the remote
        revoke finishes. A token renewal takes it through
        :meth:`try_serialize_github_account` and holds it across its refresh, so
        disconnect never revokes with a token that refresh has just retired. A
        session advisory lock is shared across every control-plane process while
        each bound database mutation commits before its provider call.

        This orders live callers; it cannot make GitHub's external revoke
        atomic with the database across a process crash, so revocation retains
        the endpoint's documented best-effort failure semantics.
        """
        ...

    def try_serialize_github_account(
        self, *, user_id: str
    ) -> AbstractAsyncContextManager[GitHubAccountSession | None]:
        """Take that same lock only if it is free; ``None``, holding nothing, if not.

        Yields ``None`` at once, holding no connection, while another session
        holds it: a renewal waiting for the one in flight elsewhere must not
        keep a pooled connection for that whole GitHub call.
        """
        ...

    def serialize_gitlab_account(
        self, *, user_id: str
    ) -> AbstractAsyncContextManager[GitLabAccountSession]:
        """Serialize GitLab connect and disconnect for one user.

        The lock spans token exchange/revocation as well as the local mutation,
        so whichever operation enters first completes before the other starts.
        Refresh rotation takes the same lock, through
        :meth:`try_serialize_gitlab_account`, for claim, provider I/O and store.
        """
        ...

    def try_serialize_gitlab_account(
        self, *, user_id: str
    ) -> AbstractAsyncContextManager[GitLabAccountSession | None]:
        """Take that same lock only if it is free; ``None``, holding nothing, if not.

        Yields ``None`` at once, holding no connection, while another session
        holds it: a rotation waiting for the one in flight elsewhere must not
        keep a pooled connection for that whole GitLab call.
        """
        ...

    async def connect_github_account(
        self,
        *,
        user_id: str,
        github_user_id: int,
        login: str,
        installations: list[dict[str, Any]],
        access_token_ciphertext: str | None = None,
        access_expires_at: Any = None,
        refresh_token_ciphertext: str | None = None,
        refresh_expires_at: Any = None,
    ) -> None:
        """Record the GitHub account and make its installation grants exactly ``installations``."""
        ...

    async def get_github_account(self, *, user_id: str) -> dict[str, Any] | None:
        """Return the GitHub account this user connected, if any."""
        ...

    async def claim_github_token_refresh(
        self, *, user_id: str, lease_seconds: int, margin_seconds: int
    ) -> dict[str, Any] | None:
        """Take the lease to refresh an expiring token, or ``None`` if it is not ours."""
        ...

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
        ...

    async def clear_github_tokens(self, *, user_id: str, access_token_ciphertext: str) -> bool:
        """Forget a token GitHub no longer honours, unless it was replaced meanwhile."""
        ...

    async def disconnect_github_account(
        self,
        *,
        user_id: str,
    ) -> dict[str, Any] | None:
        """Atomically take and forget the current account and all of its grants."""
        ...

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
        ...

    async def consume_oauth_state(
        self, *, state_hash: str, user_id: str, provider: str
    ) -> dict[str, Any] | None:
        """Consume one live state exactly once for its owning user/provider."""
        ...

    async def count_recent_oauth_states(self, *, user_id: str, provider: str, seconds: int) -> int:
        """How many states the user was issued for ``provider`` in the last ``seconds``.

        Read on the database's clock, which ``created_at`` was written with. A
        state is kept a day past its expiry, so a window of up to a day sees
        every one.
        """
        ...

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
        ...

    async def get_gitlab_connection(self, *, user_id: str) -> dict[str, Any] | None:
        """Return the owning user's current GitLab connection, including encrypted tokens."""
        ...

    async def claim_gitlab_token_refresh(
        self,
        *,
        connection_id: int,
        user_id: str,
        lease_seconds: int,
        margin_seconds: int,
    ) -> dict[str, Any] | None:
        """Exclusively claim rotation of the current connection's expiring token."""
        ...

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
        ...

    async def delete_gitlab_connection(
        self, *, user_id: str, connection_id: int
    ) -> dict[str, Any] | None:
        """Atomically take and delete the current connection when its id matches."""
        ...
